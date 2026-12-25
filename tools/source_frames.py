"""Stable lens samples for X5 selections and prepared rigs.

Old extractions have no source fingerprint. Backfill trusts the explicitly
supplied INSV as their original, verifies file naming, stream layout, indices
and synchronized presentation clocks, and never rewrites the prepared rig.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import re

from insv import _run, stream_info, time_base


MAX_METADATA = 64 << 20


def read_metadata(path):
    """Bound individual JSON documents, regardless of the number of exposures."""
    if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_METADATA:
        raise ValueError(f"Expected a regular metadata file up to 64 MiB: {path.name}")
    return path.read_bytes()


def write_metadata(path, data):
    if len(data) > MAX_METADATA:
        raise ValueError(f"{path.name} exceeds the 64 MiB metadata budget")
    with path.open("xb") as stream:
        stream.write(data)


def _digest(value):
    data = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode()).hexdigest()


def _source(video):
    # A relocation-stable identifier, not a full integrity check. Bound reads
    # to 320 KiB even for multi-gigabyte videos and repeated small selections.
    size = video.stat().st_size
    digest = hashlib.sha256(f"insv/v1/{size}/".encode())
    block = 65536
    with video.open("rb") as stream:
        for i in range(5):
            stream.seek(max(0, size - block) * i // 4)
            digest.update(stream.read(block))
    return digest.hexdigest()


def _index(frame):
    name = frame["name"]
    match = re.fullmatch(r"frame-([0-9]{8,})", name)
    if not match or frame["images"] != [f"{name}-0.png", f"{name}-1.png"]:
        raise ValueError("Expected INSV frame names and images in encoded lens order")
    return int(match[1])


_tables = ContextVar("video_packet_tables", default=None)


@contextmanager
def packet_cache():
    """Reuse the demuxer's sample index only inside one walk command."""
    token = _tables.set({})
    try:
        yield
    finally:
        _tables.reset(token)


def _packet_table(video):
    cache = _tables.get()
    if cache is None:
        return _read_packets(video)

    def identity():
        st = video.stat()
        return video, st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns

    key = identity()
    if key not in cache:
        table = _read_packets(video)
        if identity() != key:
            raise ValueError("Video changed during demux")
        cache[key] = table
    return cache[key]


def _read_packets(video):
    # A MOV video sample is a packet. Decode order can differ from display
    # order, e.g. with B-frames. Never use DTS, packet index or nominal FPS.
    streams = stream_info(video)
    bases = {s["index"]: time_base(s["time_base"]) for s in streams}
    data = _run(["ffprobe", "-v", "error", "-protocol_whitelist", "file", "-f", "mov",
                 "-select_streams", "v", "-show_entries", "packet=stream_index,pts,flags",
                 "-of", "json", str(video)])
    ticks = {key: [] for key in bases}
    for packet in json.loads(data).get("packets", []):
        key = packet["stream_index"]
        flags = packet.get("flags", "")
        if key not in ticks or "D" in flags:
            continue
        if "C" in flags or type(packet.get("pts")) is not int:
            raise ValueError("Missing INSV presentation timestamp or corrupt video packet")
        ticks[key].append(packet["pts"])
    for times in ticks.values():
        times.sort()
        if not times or len(set(times)) != len(times):
            raise ValueError("Missing or ambiguous source frame in INSV")
    return bases, ticks


def frame_count(video):
    """Count display samples without decoding images or assuming a frame rate."""
    _, ticks = _packet_table(video.resolve(strict=True))
    counts = {len(times) for times in ticks.values()}
    if len(counts) != 1:
        raise ValueError("Mismatched lens stream lengths")
    return counts.pop()


def _probe(video, indices):
    bases, ticks = _packet_table(video)
    if any(len(times) <= max(indices) for times in ticks.values()):
        raise ValueError("Missing or ambiguous source frame in INSV")
    lenses = list(bases) if len(bases) == 2 else list(bases) * 2
    return [[[key, ticks[key][i], list(bases[key])] for key in lenses] for i in indices]


def _video_records(spec, source, rows):
    if (len(spec["sensors"]) != 2 or spec.get("layout", "separate") != "separate"
            or not isinstance(source, str) or not re.fullmatch("[0-9a-f]{64}", source)):
        raise ValueError("Missing source identity or incompatible INSV layout")
    result = []
    instants = {}
    streams = None
    for frame, pair in zip(spec["frames"], rows, strict=True):
        index = _index(frame)
        samples = []
        if not isinstance(pair, list) or len(pair) != 2:
            raise ValueError("Expected a clock for each lens")
        for sensor, (stream, pts, base) in enumerate(pair):
            if (type(stream) is not int or stream < 0 or type(pts) is not int
                    or not -(1 << 63) < pts < (1 << 63) - 1 or not isinstance(base, list)
                    or len(base) != 2 or any(type(v) is not int or v <= 0 for v in base)):
                raise ValueError("Invalid INSV source clock")
            t = pts * Fraction(*base)
            if sensor == 0:
                if index in instants:
                    raise ValueError("Duplicate INSV source frame")
                instants[index] = t
            elif instants[index] != t:
                raise ValueError("INSV lens streams are not synchronized")
            identity = _digest(["insv/v1", source, index, stream, sensor])
            samples.append(dict(id=identity, sensor=sensor, frame=index, stream=stream, pts=pts,
                                time_base=base, source=source, image=frame["images"][sensor]))
        keys = [s["stream"] for s in samples]
        if keys != sorted(keys) or (streams is not None and keys != streams):
            raise ValueError("Inconsistent INSV stream order")
        streams = keys
        result.append(samples)
    times = [instants[i] for i in sorted(instants)]
    if any(a >= b for a, b in zip(times, times[1:])):
        raise ValueError("Non-increasing INSV source timestamps")
    return result


def write_sidecar(path: Path, spec: dict, video: Path, clocks: list):
    """Persist the clocks captured during decoding alongside the prepared rig."""
    source = _source(video)
    _video_records(spec, source, clocks)
    data = dict(version=1, source=source,
                clocks={f["name"]: c for f, c in zip(spec["frames"], clocks, strict=True)})
    data["sha256"] = _digest(data)
    write_metadata(path, json.dumps(data, separators=(",", ":")).encode())


def records(spec: dict, video: Path | None = None, *, sidecar: Path | None = None) -> list[list[dict]]:
    """Return samples in rig order with stable IDs independent of solver slots.

    The sidecar may cover a superset of this selection. Untimed rigs use
    names scoped to the prepared project and leave absent source clocks null.
    """
    frames = spec["frames"]
    if sidecar is not None:
        data = json.loads(read_metadata(sidecar))
        if not isinstance(data, dict) or data.get("version") != 1 or data.pop("sha256", None) != _digest(data):
            raise ValueError("Invalid or damaged source frame sidecar")
        try:
            rows = [data["clocks"][f["name"]] for f in frames]
            result = _video_records(spec, data["source"], rows)
        except (KeyError, TypeError) as exc:
            raise ValueError("Missing or invalid sample in source frame sidecar") from exc
        if video is not None and result != records(spec, video):
            raise ValueError("Original INSV disagrees with the prepared source frames")
        return result
    if video is not None:
        video = video.resolve(strict=True)
        if video.suffix.lower() != ".insv" or not video.is_file():
            raise ValueError("Expected an original INSV video")
        rows = _probe(video, [_index(frame) for frame in frames])
        return _video_records(spec, _source(video), rows)

    result = []
    for frame in frames:
        samples = []
        for sensor in range(len(spec["sensors"])):
            image = frame["images"][sensor if len(frame["images"]) > 1 else 0]
            # Split 72 MP stills have disposable selection-relative PNG names.
            name = frame["name"] if frame["name"].lower().endswith(".insp") else image
            source = _digest(["image/v1", name])
            samples.append(dict(id=_digest([source, sensor]), source=source, sensor=sensor,
                                frame=None, stream=None, pts=None, time_base=None, image=image))
        result.append(samples)
    return result

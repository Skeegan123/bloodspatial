"""Immutable rig archives. Only the returned index digest belongs in project history.

The JSON index binds the schema 2 pose table and stable lens identities to
ordered, independently compressed blocks. Each measurement is (lens slot,
frame-wide feature, x, y) in combined preview pixels. A geometry block stores
(xyz, RGB, track length) followed by one (u, v, error in degrees) per link.
Version 2 permits a single track larger than a normal block and stores its
length as u32. Other blocks keep the v1 layout, even in a v2 archive.
All disk floats are little-endian doubles. Studio alone rounds for display.
"""
from bisect import bisect_right
import hashlib
import json
import math
import os
from pathlib import Path
import re
import struct
import tempfile
import zlib

from buffers import MAX_METADATA_BYTES, _header, _points, from_points, read, regular


_POINT = struct.Struct("<3d3BH")
_WIDE_POINT = struct.Struct("<3d3BI")
_PROJECTION = struct.Struct("<3d")
_MEASUREMENT = struct.Struct("<IQ2d")
# Same record sizes, skipping the fields unused by the track reader.
_LENGTH = struct.Struct(f"<{_POINT.size-2}xH")
_WIDE_LENGTH = struct.Struct(f"<{_WIDE_POINT.size-4}xI")
_SLOT = struct.Struct(f"<I{_MEASUREMENT.size-4}x")
# Preserve both a missing feature and the old explicit u64.MAX default.
_MISSING = 1 << 32
_UNKNOWN = (1 << 64) - 1
_MAX_POINTS = 1024
_MAX_OBS = 16384


def _check(ok, message):
    if not ok:
        raise ValueError(message)


def _digest(key):
    _check(isinstance(key, str) and re.fullmatch("[a-f0-9]{64}", key), "Invalid archive digest")
    return key


def _get(folder, key, limit):
    raw = read(folder / _digest(key), limit)
    _check(hashlib.sha256(raw).hexdigest() == key, f"Damaged archive object {key}")
    return raw


def _put(folder, raw):
    """Publish only complete files. A shared object is never replaced, even on a retry."""
    key = hashlib.sha256(raw).hexdigest()
    path = folder / key
    if path.exists():
        _get(folder, key, len(raw))
        return key
    with tempfile.NamedTemporaryFile(dir=folder, delete=False) as tmp:
        try:
            tmp.write(raw)
            tmp.flush()
            os.fsync(tmp.fileno())
            try:
                os.link(tmp.name, path)
            except FileExistsError:
                _get(folder, key, len(raw))
        finally:
            os.unlink(tmp.name)
    return key


def _inflate(folder, key, size):
    # Bound deflate overhead even for a large, incompressible singleton.
    compressed = _get(folder, key, size + max(4096, size//1000))
    stream = zlib.decompressobj()
    try:
        data = stream.decompress(compressed, size+1)
    except zlib.error as exc:
        raise ValueError(f"Invalid geometry block {key}") from exc
    _check(stream.eof and not stream.unused_data and len(data) == size, "Incorrect archive block length")
    return data


def _index(n, limit):
    return type(n) is int and 0 <= n < limit


def _vector(seq, length):
    return (isinstance(seq, list) and len(seq) == length
            and all(type(v) in (float, int) and math.isfinite(v) for v in seq))


def _pose(view):
    # Match the native rig reader's proper-rotation tolerance for world-to-rig poses.
    r = view["r"]
    if not (_vector(r, 9) and _vector(view["t"], 3)):
        return False
    a, b, c, d, e, f, g, h, i = r
    return (abs(math.hypot(a, b, c)-1) < 1e-6 and abs(math.hypot(d, e, f)-1) < 1e-6
            and abs(a*d+b*e+c*f) < 1e-6 and math.hypot(b*f-c*e-g, c*d-a*f-h, a*e-b*d-i) < 1e-6)


def _validate_header(report, identities):
    _check(report["model"] == "rig" and report["schema"] == 2 and "points" not in report,
           "Expected a schema 2 rig header")
    views, sensors = report["views"], report["sensors"]
    _check(isinstance(views, list) and isinstance(sensors, list)
           and all(isinstance(s, dict) for s in sensors), "Malformed rig tables")
    n, lenses = len(views), len(sensors)
    _check(n >= 2 and lenses and _index(report["width"], 65536)
           and _index(report["height"], 65536) and report["height"] > 0
           and report["width"] > 0 and report["width"] % lenses == 0, "Invalid rig dimensions")
    _check(n < 1 << 32 and n*lenses <= 1 << 32, "Archive lens slots and track counts must fit in 32 bits")
    _check(isinstance(identities, list) and len(identities) == n and
           all(isinstance(row, list) and len(row) == lenses and
               all(isinstance(k, str) and k for k in row) for row in identities) and
           len({k for row in identities for k in row}) == n*lenses, "Invalid or duplicate lens identities")
    _check(len({v["name"] for v in views}) == n, "Duplicate frame names")
    for v in views:
        _check(type(v["registered"]) is bool and (not v["registered"] or _pose(v)),
               "Malformed camera pose")
        if "features" in v:
            _check(_index(v["features"], _MISSING), "Invalid feature count")
        if "features_per_sensor" in v:
            counts = v["features_per_sensor"]
            _check(len(counts) == lenses and all(_index(c, 1 << 32) for c in counts)
                   and sum(counts) == v["features"], "Invalid detector counts")
    registered = sum(v["registered"] for v in views)
    _check(report.get("registered", registered) == registered, "Mismatched registered count")
    for pair in report.get("pairs", []):
        _check(_index(pair["a"], n) and _index(pair["b"], n) and pair["a"] < pair["b"],
               "Invalid frame pair")


def _validated(report, points):
    """Check source and track consistency in one pass, without retaining the cloud."""
    views = report["views"]
    lenses = len(report["sensors"])
    width, height = report["width"]//lenses, report["height"]
    counts = [[0]*lenses for _ in views]
    ranges = []
    seen = {}
    for v in views:
        bounds = [0]
        for size in v.get("features_per_sensor", []):
            bounds.append(bounds[-1]+size)
        ranges.append(bounds)
    tracks3 = 0
    for point in points:
        _check(isinstance(point, dict) and point.keys() == {"xyz", "rgb", "obs"}
               and _vector(point["xyz"], 3) and isinstance(point["rgb"], list)
               and len(point["rgb"]) == 3 and all(_index(c, 256) for c in point["rgb"]),
               "Invalid landmark coordinates or color")
        observations = point["obs"]
        _check(isinstance(observations, list) and 2 <= len(observations) <= len(views),
               "Invalid landmark track length")
        tracks3 += len(observations) >= 3
        previous = -1
        for o in observations:
            i, s = o["i"], o["sensor"]
            _check(_index(i, len(views)) and _index(s, lenses) and views[i]["registered"],
                   "Observation outside registered views")
            _check(i > previous, "Track positions must strictly increase")
            previous = i
            x, y, u, v, error = o["x"], o["y"], o["u"], o["v"], o["error_deg"]
            _check(len(o) == 7 + ("feature" in o) and all(type(a) in (int, float) for a in (x,y,u,v,error))
                   and s*width <= x < (s+1)*width and 0 <= y < height
                   and s*width <= u <= (s+1)*width and 0 <= v <= height and 0 <= error <= 180,
                   "Invalid observation coordinates or residual")
            feature = o.get("feature", _UNKNOWN)
            if feature != _UNKNOWN:
                bounds = ranges[i]
                _check(_index(feature, views[i].get("features", _MISSING))
                       and (len(bounds) == 1 or bounds[s] <= feature < bounds[s+1]),
                       "Out-of-range feature")
                # One bit per claimed feature. Never allocate from an untrusted maximum ID.
                bucket = i, feature >> 10
                bit = 1 << (feature & 1023)
                mask = seen.get(bucket, 0)
                _check(not mask & bit, "Feature claimed by multiple tracks")
                seen[bucket] = mask | bit
            counts[i][s] += 1
        yield point
    _check(report.get("tracks3", tracks3) == tracks3, "Inconsistent track count")
    for view, observed in zip(views, counts):
        _check(view.get("observations_per_sensor", observed) == observed, "Inconsistent observation count")


def _encode(folder, lenses, points, chunks):
    geometry, measured = bytearray(), bytearray()
    n = 0

    def publish():
        chunks.append(dict(count=n, observations=len(measured)//_MEASUREMENT.size,
                           geometry=_put(folder, zlib.compress(geometry, 1)),
                           measurements=_put(folder, zlib.compress(measured, 1))))
        geometry.clear()
        measured.clear()

    for point in points:
        obs = point["obs"]
        if n and (n == _MAX_POINTS or len(measured)//_MEASUREMENT.size + len(obs) > _MAX_OBS):
            publish()
            n = 0
        record = _WIDE_POINT if len(obs) > _MAX_OBS else _POINT
        geometry += record.pack(*point["xyz"], *point["rgb"], len(obs))
        for o in obs:
            slot = o["i"]*lenses + o["sensor"]
            measured += _MEASUREMENT.pack(slot, o.get("feature", _MISSING), o["x"], o["y"])
            geometry += _PROJECTION.pack(o["u"], o["v"], o["error_deg"])
        n += 1
        yield point
    if n:
        publish()


def save(root: Path, run_json: Path, identities: list[list[str]]) -> str:
    """Stream a solver report to immutable objects before committing a revision."""
    with regular(run_json) as stream:
        return save_stream(root, _header(stream), _points(stream), identities)


def _sample_chunks(chunks):
    n = len(chunks)
    size = min(24, n)
    for i in range(size):
        yield chunks[i*(n-1)//max(1, size-1)]


def _geometry(folder, chunk):
    n, size = chunk["count"], chunk["observations"]
    record = _WIDE_POINT if size > _MAX_OBS else _POINT
    return _inflate(folder, chunk["geometry"], n*record.size + size*_PROJECTION.size), record


def _ground(folder, header, chunks):
    """Use the same blocks as Studio's preview. No observation arrays or second cloud."""
    if len(header["views"]) < 3 or sum(c["count"] for c in chunks) < 96:
        return None
    import ground
    if ground.np is None:
        return None
    sample = []
    for chunk in _sample_chunks(chunks):
        data, record = _geometry(folder, chunk)
        pos = 0
        for _ in range(chunk["count"]):
            _check(pos+record.size <= len(data), "Truncated point record")
            x, y, z, _, _, _, n = record.unpack_from(data, pos)
            pos += record.size + n*_PROJECTION.size
            if n >= 3:
                sample.append((x, y, z))
        _check(pos == len(data), "Incorrect geometry block length")
    return ground.estimate(header, sample)


def save_stream(root, header, records, identities):
    """Accept one ordered stream across files. Validate ownership across all blocks."""
    folder = Path(root).absolute() / "objects"
    _check(folder.resolve() == folder, "Refusing a linked archive directory")
    folder.mkdir(mode=0o700, exist_ok=True)
    _validate_header(header, identities)
    chunks = []
    points = _encode(folder, len(header["sensors"]), _validated(header, records), chunks)
    crossing, _, summary = from_points(header, points, summary_only=True)
    version = 2 if any(chunk["observations"] > _MAX_OBS for chunk in chunks) else 1
    index = dict(version=version, header=header, identities=identities, chunks=chunks,
                 crossing=crossing.hex(), summary=summary)
    # A project made without NumPy can still be levelled on another machine.
    frame = _ground(folder, header, chunks)
    if frame is not None:
        index["ground"] = frame
    encoded = json.dumps(index, allow_nan=False, separators=(",", ":")).encode()
    _check(len(encoded) <= MAX_METADATA_BYTES, f"Archive index exceeds {MAX_METADATA_BYTES} bytes")
    digest = _put(folder, encoded)
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    return digest


class Archive:
    """Read only the index on open. Verify each referenced object before using it."""

    def __init__(self, root: Path, digest: str):
        self.folder = Path(root).absolute() / "objects"
        self.digest = digest
        index = json.loads(_get(self.folder, digest, MAX_METADATA_BYTES))
        _check(index["version"] in (1, 2), "Unsupported archive version")
        self.header = index["header"]
        self.identities = index["identities"]
        _validate_header(self.header, self.identities)
        self.chunks = index["chunks"]
        self.ends = []
        self.count = 0
        for chunk in self.chunks:
            _digest(chunk["geometry"])
            _digest(chunk["measurements"])
            n, links = chunk["count"], chunk["observations"]
            # At most one measurement per position in a track. Never use
            # an unchecked link count as a decompression allocation size.
            limit = len(self.identities) if index["version"] == 2 and n == 1 else _MAX_OBS
            _check(_index(n, _MAX_POINTS+1) and n and _index(links, limit+1) and links >= 2*n,
                   "Invalid block counts")
            self.count += n
            self.ends.append(self.count)
        self._summary = index["summary"]
        if "ground" in index:
            self._ground = index["ground"]
            _check(_pose(dict(r=self._ground["r"], t=self._ground["origin"])), "Invalid floor frame")
        self._crossing = bytes.fromhex(index["crossing"])
        _check(self.count == self._summary["points"] and len(self._crossing) == 4*len(self.header["views"]),
               "Invalid archive summary")

    @property
    def ground(self):
        """Older projects can be levelled in memory without changing any revision."""
        if not hasattr(self, "_ground"):
            self._ground = _ground(self.folder, self.header, self.chunks)
        return self._ground

    def block_bytes(self, chunk):
        """Inflate a checked index entry with its exact point and sample layout."""
        geometry, record = _geometry(self.folder, chunk)
        measured = _inflate(self.folder, chunk["measurements"], chunk["observations"]*_MEASUREMENT.size)
        return geometry, measured, record

    def _block(self, chunk, *, positions_only=False):
        n, size = chunk["count"], chunk["observations"]
        geometry, measured, record = self.block_bytes(chunk)
        if positions_only:
            record = _WIDE_LENGTH if size > _MAX_OBS else _LENGTH
            sample = _SLOT
        else:
            sample = _MEASUREMENT
        lenses = len(self.header["sensors"])
        limit = len(self.identities)
        pos = offset = 0
        for _ in range(n):
            xyz_rgb = record.unpack_from(geometry, pos)
            pos += record.size
            length = xyz_rgb[-1]
            _check(2 <= length <= limit and offset + length <= size, "Invalid track links")
            obs = []
            previous = -1
            for j in range(offset, offset+length):
                row = sample.unpack_from(measured, j*sample.size)
                i = row[0]//lenses
                _check(i < limit, "Invalid lens slot")
                _check(i > previous, "Track positions must strictly increase")
                previous = i
                if positions_only:
                    obs.append(i)
                else:
                    slot, feature, x, y = row
                    u, v, error = _PROJECTION.unpack_from(geometry, pos)
                    link = dict(i=i, feature=feature, sensor=slot%lenses, x=x, y=y, u=u, v=v, error_deg=error)
                    if feature == _MISSING:
                        del link["feature"]
                    obs.append(link)
                pos += _PROJECTION.size
            offset += length
            yield obs if positions_only else dict(xyz=list(xyz_rgb[:3]), rgb=list(xyz_rgb[3:6]), obs=obs)
        _check(offset == size, "Unclaimed measurements in archive")

    def points(self):
        for chunk in self.chunks:
            yield from self._block(chunk)

    def track_positions(self):
        """Yield one increasing list of zero-based rig positions per landmark.

        Both blocks and their framing are checked. Use verify() for full
        validation of values skipped here, such as pixel and feature ownership.
        """
        for chunk in self.chunks:
            yield from self._block(chunk, positions_only=True)

    def point(self, i: int):
        """Decode at most one pair of blocks to recover all observations of a landmark."""
        _check(_index(i, self.count), "Unknown point")
        k = bisect_right(self.ends, i)
        first = self.ends[k-1] if k else 0
        return next(p for j, p in enumerate(self._block(self.chunks[k]), first) if i == j)

    def preview(self):
        """Read up to 24 spread-out blocks. These display-only IDs are not archive IDs."""
        points = (point for block in _sample_chunks(self.chunks) for point in self._block(block))
        cloud, _, _ = from_points(self.header, points)
        # Timeline and camera support always describe the complete solution.
        cloud[:len(self._crossing)] = self._crossing
        return cloud

    def buffers(self, summary_only=False):
        if summary_only:
            return bytearray(self._crossing), [bytearray() for _ in self.identities], self._summary
        return from_points(self.header, self.points())

    def verify(self):
        """Check the complete accepted solution, including every track and the saved summary."""
        _get(self.folder, self.digest, MAX_METADATA_BYTES)
        crossing, _, metrics = from_points(self.header, _validated(self.header, self.points()), summary_only=True)
        _check(metrics == self._summary and crossing == self._crossing, "Inconsistent archive summary")

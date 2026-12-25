"""Decode sparse retry windows, verifying both lens timestamps before publication."""
from bisect import bisect_left
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from insv import DECODERS, _run, _timestamps, stream_info
from insv_selection import VIDEOTOOLBOX_INPUT, _predicate, extract_indices
from source_frames import _probe


def _time(clock):
    _, pts, base = clock
    return pts*Fraction(*base)


def _windows(clocks):
    # The seek must still decode from an earlier keyframe. Coalesce short
    # skips to amortize this cost and the creation of two hardware decoders.
    start = 0
    for i in range(1, len(clocks)):
        if _time(clocks[i][0])-_time(clocks[i-1][0]) > 5:
            yield start, i
            start = i
    yield start, len(clocks)


def _decode(source, work, indices, clocks, size, decoder, png_threads=4):
    # Ask for the preceding keyframe. Accurate seeking can trim valid
    # samples with -copyts and nonzero start times. The end PTS bounds a
    # failed seek even when no timestamp in the window matches.
    start = max(0, int(_time(clocks[0][0])*1_000_000)-200_000)
    inputs = ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-n", "-copyts",
              "-protocol_whitelist", "file", "-f", "mov", "-seek_timestamp", "1",
              "-ss", f"{start}us", "-noaccurate_seek"]
    hardware = decoder == "videotoolbox"
    if hardware:
        inputs.extend(VIDEOTOOLBOX_INPUT)
    inputs += ["-noautorotate", "-i", str(source)]
    streams = [clock[0] for clock in clocks[0]]
    separate = streams[0] != streams[1]
    filters = []
    for i, stream in enumerate(streams if separate else streams[:1]):
        ticks = [pair[i][1] for pair in clocks]
        predicate = _predicate(ticks, 0, len(ticks)).replace("(n,", "(pts,")
        operation = f"[0:{stream}]trim=end_pts={ticks[-1]+1},select='{predicate}'"
        if hardware:
            operation += ",hwdownload,format=nv12"
        if separate:
            filters.append(operation+f"[lens{i}]")
        else:
            filters += [operation+",split=2[left][right]", "[left]crop=ih:ih:0:0:exact=1[lens0]",
                        "[right]crop=ih:ih:ih:0:exact=1[lens1]"]
    outputs = []
    for i in range(2):
        filters.append(f"[lens{i}]scale={size}:{size}:flags=lanczos,format=rgb24[out{i}]")
        outputs += ["-map", f"[out{i}]", "-fps_mode", "passthrough", "-frames:v", str(len(indices)),
                    "-threads:v", str(png_threads) if hardware else "1", "-stats_enc_pre", f"{i}.txt",
                    "-stats_enc_pre_fmt", "{ni} {ptsi} {tbi}", "-start_number", "0", f"{i}-%08d.png"]
    (work/"graph").write_text(";".join(filters), encoding="ascii")
    try:
        _run([*inputs, "-/filter_complex", "graph", *outputs], cwd=work)
    except ValueError as exc:
        if "Unrecognized option '/filter_complex'" not in str(exc):
            raise
        _run([*inputs, "-filter_complex_script", "graph", *outputs], cwd=work)

    for i, stream in enumerate(streams):
        log = work/f"{i}.txt"
        # Input frame numbers restart at a seek-dependent origin. Their
        # differences must match the requested display frame differences.
        with log.open() as f:
            first = f.readline().split()
        if not first:
            raise ValueError("Seek did not return the requested exposure")
        relative = [int(first[0])+index-indices[0] for index in indices]
        if _timestamps(log, relative, stream) != [pair[i] for pair in clocks]:
            raise ValueError("Seek returned a different INSV presentation timestamp")


def extract_extra(source: Path, out: Path, indices: list[int], size: int, decoder: str, *, parallel=False):
    """Write verified pairs in encoded order. Long hardware reads may use two independent seeks."""
    source = source.resolve(strict=True)
    if source.suffix.lower() != ".insv" or not source.is_file():
        raise ValueError("Expected an original INSV video")
    if (decoder not in DECODERS or type(size) is not int or size <= 0
            or any(type(i) is not int or not 0 <= i < 2**53 for i in indices)
            or any(a >= b for a, b in zip(indices, indices[1:]))):
        raise ValueError("Expected valid decoder, lens size and increasing INSV indices")
    if out.exists() or out.is_symlink():
        raise ValueError("Choose a new frame directory")
    if not indices:
        out.mkdir(mode=0o700)
        return [], []
    clocks = _probe(source, indices)
    if any(_time(a) != _time(b) for a, b in clocks):
        raise ValueError("Unsynchronized lens streams")
    windows = list(_windows(clocks))
    # Seek pre-roll outweighs a second reader for short spans. Split by
    # source frame count, including inter-coded pictures between samples.
    dual = (parallel and decoder == "videotoolbox" and len(windows) == 1
            and indices[-1] - indices[0] >= 1024)
    if dual:
        mid = bisect_left(indices, (indices[0]+indices[-1])//2)
        windows = [(0, mid), (mid, len(indices))]
    # Sequential decoding is cheaper for dense requests starting near the
    # beginning. Also use frame numbers if PTS cannot be represented exactly.
    sequential = ((len(windows) == 1 and indices[0] < 64)
                  or any(not 0 <= pts < 2**53 for pair in clocks for _, pts, _ in pair))
    with TemporaryDirectory(dir=out.parent) as temp:
        root = Path(temp)
        result = root/"frames"
        if not sequential:
            if decoder == "videotoolbox":
                stream_info(source, decoder)

            def decode(window):
                a, b = window
                work = root/str(a)
                work.mkdir(mode=0o700)
                _decode(source, work, indices[a:b], clocks[a:b], size, decoder, 2 if dual else 4)

            try:
                if dual:
                    # Join both writers before any retry or temporary directory
                    # cleanup, even on cancellation. Publish only in source order.
                    with ThreadPoolExecutor(max_workers=2) as pool:
                        list(pool.map(decode, windows))
                else:
                    for window in windows:
                        decode(window)
            except ValueError as exc:
                # Frame counters after a keyframe seek can be unreliable.
                # Discard this whole batch and check both clocks again
                # against the display-order index from the start.
                print(f"Retrying batch sequentially after seek failure: {exc}", file=sys.stderr)
                sequential = True
        if sequential:
            frames, actual = extract_indices(source, result, indices, size, decoder)
            if actual != clocks:
                raise ValueError("Unexpected sequential INSV presentation timestamp")
        else:
            result.mkdir(mode=0o700)
            frames = []
            for a, b in windows:
                work = root/str(a)
                for j, index in enumerate(indices[a:b]):
                    name = f"frame-{index:08d}"
                    names = [f"{name}-{k}.png" for k in range(2)]
                    for k, filename in enumerate(names):
                        (work/f"{k}-{j:08d}.png").rename(result/filename)
                    frames.append(dict(name=name, images=names))
        result.rename(out)
    return frames, clocks

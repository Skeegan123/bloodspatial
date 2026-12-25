"""Select nonuniform source exposures in one decode, including sparse infill."""
from fractions import Fraction
from tempfile import TemporaryDirectory
from pathlib import Path

from insv import _run, _timestamps, stream_info


# The hardware does the decoding. FFmpeg's automatic frame threading holds
# extra full-resolution surfaces for each stream without increasing throughput.
# Keep the PNG encoder threads independent of this input limit.
VIDEOTOOLBOX_INPUT = ("-threads:v", "1", "-filter_complex_threads", "4",
                      "-hwaccel", "videotoolbox", "-hwaccel_output_format", "videotoolbox_vld")


def _predicate(indices, start, end):
    # FFmpeg's if() evaluates only the selected branch. A balanced tree keeps
    # both parser depth and work per decoded frame logarithmic for long lists.
    if end == start + 1:
        return f"eq(n,{indices[start]})"
    if indices[end-1] - indices[start] == end-start-1:
        return f"between(n,{indices[start]},{indices[end-1]})"
    mid = (start+end)//2
    return (f"if(lt(n,{indices[mid]}),{_predicate(indices, start, mid)},"
            f"{_predicate(indices, mid, end)})")


def extract_indices(source, out, indices, size, decoder):
    """Decode only missing outputs. Match insv.extract's orientation, scale and encoding."""
    source = source.resolve(strict=True)
    if source.suffix.lower() != ".insv" or not source.is_file():
        raise ValueError("Expected an X5 .insv video file")
    out.mkdir()
    if not indices:
        return [], []
    streams = [s["index"] for s in stream_info(source, decoder)]
    select = f"trim=end_frame={indices[-1]+1},select='{_predicate(indices, 0, len(indices))}'"
    acceleration = []
    if decoder == "videotoolbox":
        acceleration = VIDEOTOOLBOX_INPUT
        select += ",hwdownload,format=nv12"
    if len(streams) == 2:
        filters = [f"[0:{stream}]{select}[lens{i}]" for i, stream in enumerate(streams)]
    else:
        filters = [f"[0:{streams[0]}]{select},split=2[left][right]",
                   "[left]crop=ih:ih:0:0:exact=1[lens0]",
                   "[right]crop=ih:ih:ih:0:exact=1[lens1]"]
    inputs = ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-n", "-copyts",
              "-protocol_whitelist", "file", "-f", "mov", *acceleration, "-noautorotate", "-i", str(source)]
    outputs = []
    for i in range(2):
        filters.append(f"[lens{i}]scale={size}:{size}:flags=lanczos,format=rgb24[out{i}]")
        outputs += ["-map", f"[out{i}]", "-fps_mode", "passthrough", "-frames:v", str(len(indices)),
                    "-threads:v", "4" if acceleration else "1", "-stats_enc_pre", f"{i}.txt",
                    "-stats_enc_pre_fmt", "{ni} {ptsi} {tbi}", "-start_number", "0", f"{i}-%08d.png"]
    with TemporaryDirectory(dir=out) as tmp:
        work = Path(tmp)
        # A file avoids OS argument-length limits. Older FFmpeg builds use
        # a dedicated option for filter scripts instead of -/filter_complex.
        (work / "graph").write_text(";".join(filters), encoding="ascii")
        try:
            _run([*inputs, "-/filter_complex", "graph", *outputs], cwd=work)
        except ValueError as exc:
            if "Unrecognized option '/filter_complex'" not in str(exc):
                raise
            _run([*inputs, "-filter_complex_script", "graph", *outputs], cwd=work)
        clocks = [_timestamps(work / f"{i}.txt", indices, streams[i % len(streams)]) for i in range(2)]
        if any(len(lens) != len(indices) for lens in clocks):
            raise ValueError("Requested frame index is outside the recording")
        frames, rows = [], []
        for j, (index, a, b) in enumerate(zip(indices, *clocks, strict=True)):
            if a[1]*Fraction(*a[2]) != b[1]*Fraction(*b[2]):
                raise ValueError("INSV lens streams are not synchronized at the selected frame indices")
            name = f"frame-{index:08d}"
            names = [f"{name}-{i}.png" for i in range(2)]
            for i, filename in enumerate(names):
                (work / f"{i}-{j:08d}.png").rename(out / filename)
            frames.append(dict(name=name, images=names))
            rows.append([a, b])
    return frames, rows

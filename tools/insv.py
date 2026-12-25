"""Extract synchronized X5 fisheye frames in encoded lens order with FFmpeg 6+."""
from fractions import Fraction
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory


DECODERS = ("cpu", "videotoolbox")


def _run(args, cwd=None):
    try:
        return subprocess.run(args, cwd=cwd, capture_output=True, check=True,
                              text=True, errors="replace").stdout
    except FileNotFoundError as exc:
        raise ValueError(f"Install FFmpeg 6 or newer with {args[0]} on PATH") from exc
    except subprocess.CalledProcessError as exc:
        raise ValueError(f"{args[0]} failed while reading INSV: {exc.stderr.strip()[-800:]}") from exc


def stream_info(source, decoder="cpu"):
    probe = _run(["ffprobe", "-v", "error", "-protocol_whitelist", "file", "-f", "mov",
                  "-select_streams", "v", "-show_entries",
                  "stream=index,width,height,pix_fmt,time_base:stream_disposition=attached_pic",
                  "-of", "json", str(source)])
    streams = [s for s in json.loads(probe).get("streams", [])
               if not s.get("disposition", {}).get("attached_pic")]
    if decoder == "videotoolbox" and any(
            s.get("pix_fmt") not in ("yuv420p", "yuvj420p") for s in streams):
        raise ValueError("VideoToolbox import expects 8-bit 4:2:0 streams. Try --decoder cpu.")
    shapes = [(s.get("width", 0), s.get("height", 0)) for s in streams]
    if shapes:
        size = shapes[0][1]
        if size > 0 and shapes in ([(size, size)] * 2, [(2 * size, size)]):
            return streams
    raise ValueError(f"Expected two equal square video streams or one side-by-side INSV, got {shapes}")


def time_base(value):
    n, d = map(int, value.split("/"))
    if min(n, d) <= 0:
        raise ValueError("Invalid INSV time base")
    return [n, d]


def _timestamps(log, indices, stream):
    # FFmpeg reports input frame number, original presentation timestamp and
    # input time base. Compare these before any encoder timestamp rounding.
    clocks = []
    previous = None
    for i, line in enumerate(log.read_text().splitlines()):
        number, pts, base = line.split()
        pts, base = int(pts), time_base(base)
        if i >= len(indices) or int(number) != indices[i] or not -(1 << 63) < pts < (1 << 63) - 1:
            raise ValueError("Missing source frame index or timestamp in INSV")
        t = pts * Fraction(*base)
        if previous is not None and t <= previous:
            raise ValueError("Non-increasing INSV presentation timestamps")
        clocks.append([stream, pts, base])
        previous = t
    return clocks


def extract(source: Path, out: Path, *, every: int, limit: int, size: int,
            start: int = 0, decoder: str = "cpu", clocks: list | None = None,
            skip: range = range(0)) -> list[dict]:
    """Write up to limit synchronized PNG pairs, sampling zero-based frame indices.

    Stream 0 is the first square video or the left half of the combined video.
    The caller applies calibration and sensor ordering. No display transform,
    stitching, mirroring or temporal resampling is applied. Optional clocks
    receives [stream index, PTS, [numerator, denominator]] for each frame/lens.
    Skip already prepared source indices without extending the requested span.
    """
    if min(every, limit, size) <= 0 or start < 0:
        raise ValueError("Frame interval, limit and lens size must be positive and start nonnegative")
    source = source.resolve(strict=True)
    if source.suffix.lower() != ".insv" or not source.is_file():
        raise ValueError("Expected an X5 .insv video file")
    if decoder not in DECODERS:
        raise ValueError(f"Unknown INSV decoder: {decoder}")
    streams = [s["index"] for s in stream_info(source, decoder)]
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        raise ValueError(f"Choose an empty frame directory: {out}")

    indices = range(start, start + limit*every, every)
    select = f"gte(n,{start})*not(mod(n-{start},{every}))"
    if skip:
        if skip.start < 0 or skip.step < 1:
            raise ValueError("Expected increasing nonnegative frame indices")
        indices = [i for i in indices if i not in skip]
        if not indices:
            return []
        # Inter-coded video still needs its reference pictures decoded.
        # Filter reused frames before GPU download, resizing and PNG encoding.
        select += f"*not(between(n,{skip.start},{skip[-1]})*not(mod(n-{skip.start},{skip.step})))"
    limit = len(indices)
    select = f"select='{select}',trim=end_frame={limit}"
    acceleration = []
    if decoder == "videotoolbox":
        # Keep the decoded surfaces on device while dropping unused frames.
        # An explicit download also prevents an unnoticed software fallback.
        acceleration = ["-hwaccel", "videotoolbox", "-hwaccel_output_format", "videotoolbox_vld"]
        select += ",hwdownload,format=nv12"
    if len(streams) == 2:
        filters = [f"[0:{idx}]{select}[lens{i}]" for i, idx in enumerate(streams)]
    else:
        filters = [f"[0:{streams[0]}]{select},split=2[left][right]",
                   "[left]crop=ih:ih:0:0:exact=1[lens0]",
                   "[right]crop=ih:ih:ih:0:exact=1[lens1]"]
    for i in range(2):
        filters.append(f"[lens{i}]scale={size}:{size}:flags=lanczos,format=rgb24[out{i}]")
    command = ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-n", "-copyts",
               "-protocol_whitelist", "file", "-f", "mov", *acceleration, "-noautorotate", "-i", str(source),
               "-filter_complex", ";".join(filters)]
    for i in range(2):
        command += ["-map", f"[out{i}]", "-fps_mode", "passthrough", "-frames:v", str(limit),
                    "-threads:v", "4" if acceleration else "1", "-stats_enc_pre", f"{i}.txt",
                    "-stats_enc_pre_fmt", "{ni} {ptsi} {tbi}",
                    "-start_number", "0", f"{i}-%08d.png"]

    # Publish images only after verifying both sides, even when EOF arrives early.
    with TemporaryDirectory(dir=out) as tmp:
        _run(command, cwd=tmp)
        work = Path(tmp)
        lenses = [_timestamps(work / f"{i}.txt", indices, streams[i % len(streams)]) for i in range(2)]
        times = [[pts * Fraction(*base) for _, pts, base in rows] for rows in lenses]
        if times[0] != times[1]:
            raise ValueError("INSV lens streams are not synchronized at the selected frame indices")
        if not times[0] and not skip:
            raise ValueError("No INSV frames at or after the requested start")
        frames = []
        for j in range(len(times[0])):
            name = f"frame-{indices[j]:08d}"
            images = [f"{name}-{i}.png" for i in range(2)]
            for i, filename in enumerate(images):
                (work / f"{i}-{j:08d}.png").rename(out / filename)
            frames.append({"name": name, "images": images})
        if clocks is not None:
            clocks.extend([a, b] for a, b in zip(*lenses, strict=True))
    return frames


def split_stills(files, out, size):
    """The Blood JPEG decoder checks its 67 MP input cap before scaled IDCT.
    Decode 72 MP photos in reduced resolution and retain the two lens planes.
    """
    out.mkdir(mode=0o700)
    lowres = next(n for n in (3, 2, 1, 0) if 5952 >> n >= size)
    filters = ["[0:v]split=2[l][r]"]
    for i, name in enumerate(("l", "r")):
        x = "ih" if i else "0"
        filters.append(f"[{name}]crop=ih:ih:{x}:0:exact=1,"
                       f"scale={size}:{size}:flags=lanczos,format=rgb24[out{i}]")
    frames = []
    for index, source in enumerate(files):
        names = [f"photo-{index:04d}-{i}.png" for i in range(2)]
        command = ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-n", "-protocol_whitelist", "file",
                   "-f", "mjpeg", "-lowres", str(lowres), "-noautorotate", "-i", str(source.resolve()),
                   "-filter_complex", ";".join(filters)]
        for i, name in enumerate(names):
            command += ["-map", f"[out{i}]", "-frames:v", "1", "-threads:v", "1", "-update", "1", name]
        _run(command, cwd=out)
        frames.append({"name": source.name, "images": names})
    return frames

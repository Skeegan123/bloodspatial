"""Exercise both X5 decoder paths on generated, calibrated MOV fixtures."""

import argparse
import base64
import json
import os
from pathlib import Path
import struct
import subprocess

import numpy as np
from PIL import Image

from room_video import _trailer


def make(root):
    pair = root / "pair.insv"
    packed = root / "packed.insv"
    ff = ["ffmpeg", "-nostdin", "-v", "error", "-n"]
    subprocess.run([
        *ff, "-f", "lavfi", "-i", "testsrc2=s=512x512:r=24:d=4",
        "-f", "lavfi", "-i", "sine=frequency=400:duration=4",
        "-filter_complex", "[0:v]split[l][r];[r]hflip,negate[b]",
        "-map", "[l]", "-map", "1:a", "-map", "[b]",
        "-c:v", "libx265", "-preset", "ultrafast", "-x265-params",
        "pools=4:frame-threads=2:bframes=4:keyint=24:min-keyint=24:scenecut=0:open-gop=1:log-level=error",
        "-pix_fmt", "yuv420p", "-c:a", "aac", "-video_track_timescale", "24000",
        "-movie_timescale", "1000", "-output_ts_offset", "0.25", "-f", "mp4", pair,
    ], check=True)
    subprocess.run([
        *ff, "-i", pair, "-filter_complex", "[0:0][0:2]hstack[out]", "-map", "[out]",
        "-c:v", "libx264", "-threads:v", "4", "-preset", "ultrafast", "-f", "mov", packed,
    ], check=True)
    for path in (pair, packed):
        with path.open("ab") as f:
            f.write(_trailer())

    data = bytearray(pair.read_bytes())
    (root / "cut.insv").write_bytes(data[:-5500])
    # Lengthen only the last lens's leading empty edit by one movie tick.
    at = data.rindex(b"elst")
    assert data[at+4] == 0 and struct.unpack_from(">II", data, at+8) == (2, 250)
    struct.pack_into(">I", data, at+12, 251)
    (root / "mismatch.insv").write_bytes(data)
    # Break a late packet so earlier output callbacks have already run.
    packets = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-select_streams", "v:1", "-show_packets",
        "-show_entries", "packet=pos", "-of", "json", pair,
    ]))["packets"]
    data = bytearray(pair.read_bytes())
    struct.pack_into(">I", data, int(packets[75]["pos"]), 0x7fffffff)
    (root / "bad.insv").write_bytes(data)


def check(cli, root, decoder):
    ids = [0, 1, 23, 24, 67, 75, 94, 95]
    selection = root / "ids.json"
    selection.write_text(json.dumps(ids))
    native = dict(os.environ, PATH=str(root / "no-tools"))

    def prepare(src, name, backend, *extra, reject=False, size=384):
        dest = root / name
        cmd = [cli, "x5", "prepare", root / (src+".insv"), dest, "--indices", selection,
               "--imu", "off", "--size", str(size), "--decoder", backend, *extra]
        result = subprocess.run(cmd, capture_output=True, env=None if backend == "cpu" else native)
        if reject:
            assert result.returncode in (1, 2) and not dest.exists(), (cmd, result)
            print(name, result.stderr.decode().strip().splitlines()[-1])
            return
        assert result.returncode == 0, (cmd, result.stderr)
        info = json.loads(result.stdout)
        assert info["frames"] == len(json.loads(selection.read_text())) and info["decoder"] == backend
        return dest

    ref = prepare("pair", "reference", "cpu")
    new = prepare("pair", "native", decoder)
    for name in ("source-frames.json", "motion.json", "rig.json"):
        assert (ref / name).read_bytes() == (new / name).read_bytes()
    clocks = json.loads((new / "source-frames.json").read_bytes())["clocks"]
    assert clocks == {f"frame-{i:08}": [[k, 6000+i*1000, [1, 24000]] for k in (0, 2)] for i in ids}
    for i in ids:
        for k in range(2):
            path = f"frames/frame-{i:08}-{k}.png"
            with Image.open(ref / path) as a, Image.open(new / path) as b:
                assert a.size == b.size == (384, 384) and a.mode == b.mode == "RGB"
                assert np.array_equal(np.asarray(a), np.asarray(b)), path
    selection.write_text(json.dumps(ids[-2:]))
    # A 1:1 conversion uses the native RGB24 rounding convention. Compare
    # decoded pixels because PNG row filters and compression may differ.
    original = prepare("pair", "original", "cpu", size=512)
    candidate = prepare("pair", "original-native", decoder, size=512)
    for path in sorted((original / "frames").glob("*.png")):
        with Image.open(path) as a, Image.open(candidate / "frames" / path.name) as b:
            assert a.mode == b.mode == "RGB" and a.size == b.size == (512, 512)
            assert np.array_equal(np.asarray(a), np.asarray(b)), path.name
    late = prepare("pair", "late", decoder)
    late_images = list((late / "frames").glob("*.png"))
    assert len(late_images) == 4
    for image in late_images:
        assert image.read_bytes() == (new / "frames" / image.name).read_bytes()
    reused = prepare("pair", "reused", decoder, "--reuse", new)
    assert json.loads((reused / "preparation.json").read_bytes())["reused_frames"] == 2
    prepare("pair", "mixed", decoder, "--reuse", ref, reject=True)
    if os.name == "nt":
        prepare("pair", "no-apple", "smear-videotoolbox", reject=True)
    prepare("packed", "packed-reference", "cpu")
    selection.write_text(json.dumps(ids))
    for kind in ("packed", "mismatch", "cut", "bad"):
        prepare(kind, "reject-"+kind, decoder, reject=True)

    def preview(name, backend):
        dest = root / name
        subprocess.run([
            cli, "walk", root / "pair.insv", dest, "--decoder", backend, "--backend", "cpu",
            "--slam", "--keyframes", "--preview-only", "--step", "1", "--imu", "off",
            "--mask", "none", "--limit", "12", "--live",
        ], check=True, env=None if backend == "cpu" else native)
        tracking = json.loads((dest / "tracking-preview.json").read_bytes())
        assert tracking["processed"] == 12 and tracking["sample"] == 11
        rgb = [base64.b64decode(x, validate=True) for x in tracking["rgb"]]
        assert len(rgb) == 2 and rgb[0] != rgb[1] and all(len(x) == 192*192*3 for x in rgb)
        frames = json.loads((dest / "keyframes.json").read_bytes())
        return rgb, frames["views"], frames["selected"]

    assert preview("preview-reference", "cpu") == preview("preview", decoder)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--decoder", choices=("smear", "smear-videotoolbox"), default="smear")
    args = parser.parse_args()
    root = args.output.resolve()
    root.mkdir()
    make(root)
    check(args.binary.resolve(), root, args.decoder)

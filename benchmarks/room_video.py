"""Encode only the synthetic room, with the two calibrated X5 video lenses."""
import struct
import subprocess

import numpy as np
from PIL import Image

import room


def _trailer():
    # Mirror the video lens order, window and crop in calibration_tests.blood.
    # Project the room's focal lengths back to factory units. No motion data.
    blocks = []
    for lens in (1, 0):
        f = room.FOCALS[lens]*5312/room.SIDE
        blocks.extend([2, f, f, 2688 if lens else 8064, 2688, 0, 0, 90, 0, 0, 0 if lens else -2*room.HALF]
                      + [0]*13 + [10752, 5376, 113])
    profile = "_".join(map(str, [2]+blocks+[394240])).encode()
    assert 128 < len(profile) < 16384
    camera = b"\x12\x0bInsta360 X5\x80\x05\x01\xda\x01\x0c\x08\x80\x2a\x10\x80\x2a\x18\xc0\x29\x20\xc0\x29"
    camera += b"\xfa\x06"+bytes([len(profile) % 128+128, len(profile)//128])+profile
    record = camera+struct.pack("<BBI", 1, 1, len(camera))
    return record+bytes(32)+struct.pack("<II", len(record)+72, 3)+b"8db42d694ccc418790edff439fe026bf"


def make(path, frames, route, *, tagged=True, fps=30):
    side = room.SIDE
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-n", "-f", "rawvideo", "-pixel_format", "gray",
           "-video_size", f"{2*side}x{side}", "-framerate", str(fps), "-i", "-"]
    if tagged:
        cmd += ["-filter_complex", f"[0:v]split=2[a][b];[a]crop={side}:{side}:0:0[l];[b]crop={side}:{side}:{side}:0[r]",
                "-map", "[l]", "-map", "[r]", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "13",
                "-pix_fmt", "yuv420p", "-x264-params", "colorprim=bt709:transfer=bt709:colormatrix=bt709:fullrange=on",
                "-movflags", "+write_colr", "-aspect", "1:1", "-color_range", "pc", "-colorspace", "bt709",
                "-color_primaries", "bt709", "-color_trc", "bt709"]
    else:
        # Side-by-side stream without the RGB handoff's color metadata.
        cmd += ["-c:v", "mjpeg", "-q:v", "2"]
    cmd += ["-an", "-threads:v", "2", "-video_track_timescale", "60000", "-f", "mov", str(path)]
    with subprocess.Popen(cmd, stdin=subprocess.PIPE) as encoder:
        for index in route:
            pair = []
            for name in room.frame("loop", index, clock=True)["images"]:
                with Image.open(frames/name) as im:
                    pair.append(np.asarray(im.convert("L")))
            encoder.stdin.write(np.hstack(pair).tobytes())
    if encoder.returncode:
        raise subprocess.CalledProcessError(encoder.returncode, cmd)
    with path.open("ab") as out:
        out.write(_trailer())

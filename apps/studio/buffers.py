"""Bounded-memory reader for the CLI's rig reports (points are the last field)."""
from bisect import bisect_left
import json
import math
import os
from pathlib import Path
import re
import stat
import struct

# Guard individual resident JSON objects, independent of capture length.
MAX_METADATA_BYTES = 64 << 20


def regular(path):
    """Open a local input, refusing symlinks and special files."""
    path = Path(path).absolute()
    if path.resolve() != path:
        raise ValueError(f"Refusing linked path {path.name}")
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise ValueError(f"Expected a regular file at {path.name}")
    return os.fdopen(fd, "rb")


def read(path, limit=4 << 20):
    with regular(path) as file:
        data = file.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"{path.name} exceeds {limit} bytes")
    return data


def _header(file):
    marker = re.compile(rb',\s*"points"\s*:\s*\[')
    prefix = bytearray()
    while len(prefix) < MAX_METADATA_BYTES:
        chunk = file.read(1 << 17)
        if not chunk:
            break
        offset = max(0, len(prefix) - 32)
        prefix.extend(chunk)
        match = marker.search(prefix, offset)
        if match:
            report = json.loads(prefix[:match.start()] + b"}")
            if report.get("model") != "rig" or report.get("schema") != 2:
                raise ValueError("Live Studio requires a schema 2 rig report")
            file.seek(match.end())
            return report
    if len(prefix) >= MAX_METADATA_BYTES:
        raise ValueError(f"Rig header exceeds {MAX_METADATA_BYTES} bytes")
    raise ValueError("Expected a Blood SfM rig run.json with points after the view and pair tables")


def header(path):
    with regular(path) as file:
        return _header(file)


def _points(file, *, suffix="}"):
    # Only the point array remains. Its records contain numbers and ASCII keys.
    # Retain a partially read record when a chunk ends between observations.
    decode = json.JSONDecoder().raw_decode
    text = ""
    cursor = 0
    first = True
    while True:
        # Double the read size on a split track, so re-parsing a long
        # observation array takes linear work in the size of the record.
        tail = text[cursor:]
        chunk = file.read(min(max(1 << 18, len(tail)), MAX_METADATA_BYTES - len(tail)))
        text = tail + chunk.decode("ascii")
        cursor = 0
        while True:
            start = cursor
            while start < len(text) and text[start].isspace():
                start += 1
            if start == len(text):
                break
            if text[start] == "]":
                if (text[start+1:] + file.read(1024).decode("ascii")).strip() != suffix or file.read(1):
                    raise ValueError("Unexpected content after points")
                return
            if not first:
                if text[start] != ",":
                    raise ValueError("Expected another point")
                start += 1
                while start < len(text) and text[start].isspace():
                    start += 1
            try:
                point, cursor = decode(text, start)
            except json.JSONDecodeError:
                break
            first = False
            yield point
        if not chunk or len(text) - cursor >= MAX_METADATA_BYTES:
            raise ValueError("Incomplete or oversized point record")


def lens_centers(report):
    """Invert world-to-rig and rig-to-sensor poses, preserving the lens offset."""
    def inverse(pose, p):
        r = pose.get("r", [1, 0, 0, 0, 1, 0, 0, 0, 1])
        x, y, z = (a-b for a, b in zip(p, pose.get("t", [0, 0, 0]), strict=True))
        return tuple(x*r[i]+y*r[i+3]+z*r[i+6] for i in range(3))

    offsets = [inverse(s, (0, 0, 0)) for s in report["sensors"]]
    return [[inverse(v, off) for off in offsets] if v["registered"] else [] for v in report["views"]]


_COS_SQUARED = math.cos(math.radians(2))**2


def strict_track(point, centers, count):
    """Same geometric gate as the 0.15° benchmark, using reported residuals."""
    rows = point["obs"]
    if count < 3 or any(not 0 <= o["error_deg"] <= .15 for o in rows):
        return False
    def slot(o):
        return o["i"], o["sensor"]

    first, last = min(rows, key=slot), max(rows, key=slot)
    x, y, z = point["xyz"]
    a, b, c = centers[first["i"]][first["sensor"]]
    d, e, f = centers[last["i"]][last["sensor"]]
    a, b, c = x-a, y-b, z-c
    d, e, f = x-d, y-e, z-f
    product = (a*a+b*b+c*c)*(d*d+e*e+f*f)
    return product > 0 and (a*d+b*e+c*f)**2 <= _COS_SQUARED*product


# The browser reads little-endian arrays. Send coordinates, RGB, strict flag,
# RMS angle, distinct views and inclusive endpoints once. Keep the original
# 24-byte records for small runs. For walks exceeding u16 counts, widen
# both the count and the endpoints in lockstep with cloudStride in cloud.js.
_POINT = struct.Struct("<fffBBBBfHBB")
_LONG_POINT = struct.Struct("<fffBBBBfHHH")
_WIDE_POINT = struct.Struct("<fffBBBBfIII")
_SAMPLE = struct.Struct("<ffffHHIf")
_WIDE_SAMPLE = struct.Struct("<ffffIIIf")
_MAX_FLOAT32 = float.fromhex("0x1.fffffep+127")


def track(samples, index):
    """Read one track without duplicating the run's observation table."""
    found = []
    sample = _WIDE_SAMPLE if len(samples) > 65535 else _SAMPLE
    for frame, rows in enumerate(samples):
        # Each frame's records arrive in point order, including any repeats.
        def point(row):
            return struct.unpack_from("<I", rows, (row+1)*sample.size - 8)[0]

        count = len(rows) // sample.size
        row = bisect_left(range(count), index, key=point)
        while row < count and point(row) == index:
            x, y, u, v, lens, _, _, error = sample.unpack_from(rows, row * sample.size)
            found.append(dict(i=frame, x=x, y=y, u=u, v=v, sensor=lens, error_deg=error))
            row += 1
    if not found:
        raise ValueError("Unknown point")
    return found


def buffers(path, *, summary_only=False):
    with regular(path) as file:
        return from_points(_header(file), _points(file), summary_only=summary_only)


def from_points(report, records, *, summary_only=False):
    """Construct the same browser arrays from a JSON stream or an accepted solution."""
    n = len(report["views"])
    if n >= 1 << 32:
        raise ValueError("Studio track counts must fit in 32 bits")
    record = _POINT if n <= 256 else _LONG_POINT if n <= 65535 else _WIDE_POINT
    sample = _WIDE_SAMPLE if n > 65535 else _SAMPLE
    crossing = [0] * n
    crossing3 = [0] * n
    observed3 = [0] * n
    centers = lens_centers(report)
    points = tracks3 = strict = 0
    # One bit per 32 px cell in each observed image. Bound the shift even
    # for legacy reports that have not gone through archive validation.
    occupied = {}
    lenses = len(report["sensors"])
    height = report["height"]
    if not (lenses and type(report["width"]) is int and type(height) is int
            and 0 < height <= 65535 and 0 < report["width"] <= 65535
            and report["width"] % lenses == 0 and report["width"]*height <= 32 << 20):
        raise ValueError("Invalid Studio image dimensions")
    width = report["width"] // lenses
    columns = (width+31)//32
    per_lens = columns*((height+31)//32)
    samples = [bytearray() for _ in range(n)]
    cloud = bytearray(n * 4)
    for point in records:
        if not summary_only and not all(abs(x) <= _MAX_FLOAT32 for x in point["xyz"]):
            raise ValueError("Point outside display range")
        observations = point["obs"]
        indices = {o["i"] for o in observations}
        first, last = min(indices), max(indices)
        if not 0 <= first <= last < n:
            raise ValueError("Observation outside view table")
        crossing[first] += 1
        crossing[last] -= 1
        points += 1
        passes = strict_track(point, centers, len(indices))
        strict += passes
        if len(indices) >= 3:
            tracks3 += 1
            crossing3[first] += 1
            crossing3[last] -= 1
            for i in indices:
                observed3[i] += 1
            for o in observations:
                # Pixel coordinates use the combined preview. A cell
                # never straddles the seam between adjacent lenses.
                sensor = o["sensor"]
                if type(sensor) is not int or not 0 <= sensor < lenses:
                    raise ValueError("Invalid observation sensor")
                x, y = o["x"] - sensor*width, o["y"]
                if not (0 <= x < width and 0 <= y < height):
                    raise ValueError("Invalid observation pixel")
                cell = int(y)//32*columns + int(x)//32
                if not 0 <= cell < per_lens:
                    raise ValueError("Invalid coverage cell")
                image = o["i"]*lenses + sensor
                occupied[image] = occupied.get(image, 0) | (1 << cell)
        if summary_only:
            continue
        squared = 0
        for o in observations:
            squared += o["error_deg"] ** 2
            samples[o["i"]] += sample.pack(o["x"], o["y"], o["u"], o["v"], o["sensor"],
                                            len(indices), points-1, o["error_deg"])
        rms = math.sqrt(squared / len(observations))
        cloud += record.pack(*point["xyz"], *point["rgb"], passes, rms, len(indices), first, last)
    # Each track crosses every cut from first to last exactly once.
    count = count3 = 0
    for i, delta in enumerate(crossing):
        count += delta
        count3 += crossing3[i]
        crossing3[i] = count3
        struct.pack_into("<i", cloud, i * 4, count)
    poses = [dict(name=v["name"], registered=v["registered"], r=v.get("r"), t=v.get("t"))
             for v in report["views"]]
    metrics = dict(points=points, tracks3=tracks3, crossing3=crossing3[:-1], observed3=observed3, poses=poses,
                   strict=strict, grid3=sum(bits.bit_count() for bits in occupied.values()),
                   registered=sum(bool(v["registered"]) for v in report["views"]),
                   median=report.get("median_deg"), p95=report.get("p95_deg"),
                   suspect=report.get("suspect_scale", False), raw=report.get("raw_tracks", False))
    return cloud, samples, metrics

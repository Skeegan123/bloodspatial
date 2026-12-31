"""Pack an immutable rig archive in blocks without constructing per-observation Python objects."""
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from arrays import _LENGTH, _WIDE_LENGTH, _POINT, _PROJECTION, _MEASUREMENT, _check
from buffers import _COS_SQUARED, _LONG_POINT, _MAX_FLOAT32, _SAMPLE, lens_centers


# On disk each point is immediately followed by its projections. Browser
# buffers instead group samples by frame and store the point ID on each one.
_INPUT = np.dtype([("slot","<u4"), ("feature","<u8"), ("xy","<f8",2)])
_POINT_OUT = np.dtype([("xyz","<f4",3), ("rgb","u1",3), ("strict","u1"), ("rms","<f4"),
                       ("count","<u2"), ("first","<u2"), ("last","<u2")])
_SAMPLE_OUT = np.dtype([("xy","<f4",2), ("uv","<f4",2), ("lens","<u2"), ("count","<u2"),
                        ("id","<u4"), ("error","<f4")])


def _records(data, dtype, offsets):
    # Variable-length records are addressed by byte offset, including
    # unaligned doubles. Build one bounded view and gather at known starts.
    size = np.dtype(dtype).itemsize
    return np.ndarray(len(data)-size+1, dtype=dtype, buffer=data, strides=(1,))[offsets]


def _pack(archive, block, n, centers, base, samples):
    data, raw, record = block
    measured = np.frombuffer(raw, _INPUT)
    read_length = _LENGTH if record is _POINT else _WIDE_LENGTH
    lenses = len(archive.header["sensors"])
    frames = len(samples)
    lengths = []
    used = 0
    for i in range(n):
        offset = i*record.size + used*_PROJECTION.size
        length = read_length.unpack_from(data, offset)[0]
        used += length
        _check(2 <= length <= frames and used <= len(measured), "Invalid track links")
        lengths.append(length)
    _check(used == len(measured), "Unclaimed measurements in archive")
    lengths = np.asarray(lengths)
    end = lengths.cumsum()
    start = end-lengths
    point = np.repeat(np.arange(n), lengths)
    slots = measured["slot"]
    frame, lens = np.divmod(slots, lenses)
    _check(np.all(frame < frames) and np.isfinite(centers[slots,0]).all(), "Invalid lens slot")
    _check(np.all((frame[1:] > frame[:-1]) | (point[1:] != point[:-1])), "Unordered track")
    width = archive.header["width"]//lenses
    x, y = measured["xy"].T
    _check(np.all((x >= lens*width) & (x < (lens+1)*width) & (y >= 0) & (y < archive.header["height"])),
           "Invalid observation pixel")
    positions = np.arange(n)*record.size + start*_PROJECTION.size
    xyz = _records(data, ("<f8",3), positions)
    projections = _records(data, ("<f8",3), (point+1)*record.size + np.arange(used)*_PROJECTION.size)
    error = projections[:,2]
    _check(np.all(np.abs(xyz) <= _MAX_FLOAT32), "Point outside display range")
    _check(np.all(np.abs(projections) <= _MAX_FLOAT32) and np.all((error >= 0) & (error <= 180)),
           "Invalid coordinates or residuals")
    # Same endpoints and double-precision parallax gate as strict_track().
    a, b = xyz-centers[slots[start]], xyz-centers[slots[end-1]]
    product = (a*a).sum(axis=1)*(b*b).sum(axis=1)
    strict = ((lengths >= 3) & (np.maximum.reduceat(error,start) <= .15) & (product > 0)
              & ((a*b).sum(axis=1)**2 <= _COS_SQUARED*product))
    out = np.empty(n, _POINT_OUT)
    out["xyz"], out["rgb"] = xyz, _records(data, ("u1",3), positions+24)
    out["strict"] = strict
    out["rms"] = np.sqrt(np.add.reduceat(error*error,start)/lengths)
    out["count"], out["first"], out["last"] = lengths, frame[start], frame[end-1]

    rows = np.empty(used, _SAMPLE_OUT)
    rows["xy"], rows["uv"], rows["error"] = measured["xy"], projections[:,:2], error
    rows["lens"], rows["count"], rows["id"] = lens, lengths[point], point+base
    order = frame.argsort(kind="stable")
    ordered = frame[order]
    stops = np.r_[np.flatnonzero(ordered[:-1] != ordered[1:])+1, used]
    packed = rows[order].tobytes()
    previous = 0
    for key, stop in zip(ordered[stops-1].tolist(), (stops*_SAMPLE.size).tolist()):
        samples[key].extend(packed[previous:stop])
        previous = stop
    return out.tobytes()


def display(archive):
    """Accelerate the 16-bit walk layout. Hash and size checks still precede every decode."""
    _check((_POINT_OUT.itemsize, _SAMPLE_OUT.itemsize, _INPUT.itemsize) ==
           (_LONG_POINT.size, _SAMPLE.size, _MEASUREMENT.size), "Inconsistent display record layout")
    cloud, samples, summary = archive.buffers(summary_only=True)
    _check(256 < len(samples) <= 65535 and archive.count < 1 << 32, "Invalid display size")
    _check(archive.header["width"] * archive.header["height"] <= 32 << 20, "Invalid Studio image dimensions")
    lenses = len(archive.header["sensors"])
    centers = np.asarray([row or [(np.nan,)*3]*lenses for row in lens_centers(archive.header)]).reshape(-1,3)
    # Overlap hashing and inflation with display packing. Keep at most
    # one pending block regardless of the size of the project.
    if archive.chunks:
        with ThreadPoolExecutor(max_workers=1) as worker:
            pending = worker.submit(archive.block_bytes, archive.chunks[0])
            base = 0
            for i, chunk in enumerate(archive.chunks):
                block = pending.result()
                if i+1 < len(archive.chunks):
                    pending = worker.submit(archive.block_bytes, archive.chunks[i+1])
                cloud.extend(_pack(archive, block, chunk["count"], centers, base, samples))
                base += chunk["count"]
    return cloud, samples, summary

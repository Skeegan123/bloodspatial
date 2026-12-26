"""Measured X5 exposure attitudes and triangular inertial factors.

Camera transforms are world-to-rig in right/down/forward axes. The IMU world
has an arbitrary orientation. Only relative attitudes have a physical meaning.
"""
from pathlib import Path
import struct

import numpy as np
from scipy.spatial.transform import Rotation

from insta360 import fields, metadata


# Fixed X5 calibration from a separate training walk. Timing in seconds,
# sensor-to-rig rotation, rig-origin-to-IMU lever in metres and rig bias in
# m/s². Treat these estimates as priors, never as surveyed calibration.
_OFFSET = .00011486255576277765
_MOUNT = np.array([[-.000454937262, .000454912500, .999999793043],
                   [.999999479719, .000913220805, .000454521684],
                   [-.000913013848, .999999479541, -.000455327721]])
_LEVER = [-.014482517969, .010314517481, .007757405773]
_BIAS = np.array([-.088281284171, -.022381449018, .086976514658])
_EXPOSURE = np.dtype([("us", "<i8"), ("duration", "<f8")])
_IMU = np.dtype([("us", "<i8"), ("sample", "<u2", 6)])


def _records(stream):
    # metadata() checks the magic and version. Bound the two raw records to
    # the trailer directory and verify their trailing headers before use.
    end = stream.seek(0, 2)
    stream.seek(end-40)
    start = end-struct.unpack("<I", stream.read(4))[0]
    stream.seek(end-78)
    fmt, kind, length = struct.unpack("<BBI", stream.read(6))
    pos = end-78-length
    if (fmt, kind) != (0, 0) or pos < start or not 0 < length <= 10000 or length % 10:
        raise ValueError("Missing X5 record directory")
    stream.seek(pos)
    result = {}
    for key, fmt, size, offset in struct.iter_unpack("<BBII", stream.read(length)):
        if key not in (3, 4):
            continue
        stop = start+offset+size
        if key in result or fmt != 0 or not size or stop+6 > pos:
            raise ValueError("Invalid X5 motion directory entry")
        stream.seek(stop)
        if struct.unpack("<BBI", stream.read(6)) != (fmt, key, size):
            raise ValueError("Inconsistent X5 motion record")
        result[key] = (start+offset, size)
    if len(result) != 2:
        raise ValueError("Missing raw X5 motion or exposure record")
    (a, n), (b, _) = sorted(result.values())
    if a+n+6 > b:
        raise ValueError("Overlapping X5 motion records")
    return result[3], result[4]


def _clocks(stream, record, first, count, fps):
    start, size = record
    if size % _EXPOSURE.itemsize or not count <= size//_EXPOSURE.itemsize <= count+64:
        raise ValueError("X5 exposure count differs from video")
    stream.seek(start)
    samples = np.frombuffer(stream.read(size), _EXPOSURE)
    ticks = samples["us"]
    if np.any(ticks < 0) or np.any(ticks[1:] <= ticks[:-1]):
        raise ValueError("Non-monotone X5 exposure clock")
    # X5 can include extra shutter timestamps before and after the video.
    i = int(ticks.searchsorted(first))
    if i+count > len(ticks) or ticks[i] != first:
        raise ValueError("Unaligned X5 exposure clock")
    times = (ticks[i:i+count]-first)*1e-6
    shutter = samples["duration"][i:i+count]
    if (not np.all(np.abs(np.diff(times)*fps-1) < .02)
            or not np.all((shutter > 0) & (shutter*fps <= 1.02))):
        raise ValueError("Invalid X5 exposure timing")
    return times, times+_OFFSET-shutter*.5


def exposure_clocks(path: Path, count: int):
    """Raw shutter ticks and calibrated shutter centres in seconds, in display order."""
    m = metadata(path)
    first = m.get(24)
    if (m.get(2) != b"Insta360 X5" or m.get(20) not in (30, 60) or type(first) is not int
            or not 0 <= first < 2**63 or type(count) is not int or not 2 <= count <= 1_000_000):
        raise ValueError("Unsupported X5 exposure clock")
    with path.open("rb") as stream:
        _, exposure = _records(stream)
        return _clocks(stream, exposure, first, count, m[20])


def _integrate(stream, record, first, delay, times):
    start, size = record
    if size % _IMU.itemsize or not 2 <= size//_IMU.itemsize <= (times[-1]+2)*2000:
        raise ValueError("Invalid X5 sample count")
    # Retain only per-exposure attitudes and the zeroth and first time
    # moments of integrated specific force, independent of the selected set.
    rotations = np.empty((len(times), 3, 3))
    moments = np.zeros((len(times), 2, 3))
    orientation = np.eye(3)
    reached = 0
    for index in range(0, size//_IMU.itemsize-1, 32768):
        stream.seek(start+index*_IMU.itemsize)
        data = stream.read(min(size-index*_IMU.itemsize, 32769*_IMU.itemsize))
        packet = np.frombuffer(data, _IMU)
        ticks = packet["us"]
        if np.any(ticks < 0) or np.any(ticks[1:] <= ticks[:-1]):
            raise ValueError("Non-monotone X5 IMU clock")
        t = (ticks-first)*1e-6-delay
        dt = np.diff(t)
        if not np.all((dt > .0005) & (dt < .0015)):
            raise ValueError("Discontinuous X5 IMU clock")
        if index == 0 and t[0] > times[0]:
            raise ValueError("X5 IMU begins after first exposure")
        values = packet["sample"]
        if values.min() == 0 or values.max() == 65535:
            raise ValueError("Clipped X5 IMU sample")
        values = (values.astype(float)-32768)/32768
        gyro = values[:, 3:]*np.deg2rad(2000)
        acceleration = values[:, :3]*(32*9.80665)

        # Negative body-rate increments multiply on the left. Parallel
        # prefix products preserve temporal order even during coupled turns.
        delta = Rotation.from_rotvec((gyro[1:]+gyro[:-1])*(-.5*dt[:, None])).as_matrix()
        stride = 1
        while stride < len(delta):
            delta[stride:] = delta[stride:] @ delta[:-stride]
            stride *= 2
        attitude = np.concatenate((orientation[None], delta @ orientation))
        orientation = Rotation.from_matrix(attitude[-1]).as_matrix()
        stop = times.searchsorted(t[-1], side="right")
        if stop > reached:
            x = times[reached:stop]
            j = np.maximum(1, t.searchsorted(x))
            alpha = ((x-t[j-1])/dt[j-1])[:, None]
            # Adjacent samples are under 1.5 ms apart.
            interp = attitude[j-1]*(1-alpha[:, :, None])+attitude[j]*alpha[:, :, None]
            rotations[reached:stop] = _MOUNT @ Rotation.from_matrix(interp).as_matrix()
            reached = stop

        force = np.einsum("nji,nj->ni", attitude, acceleration)
        impulse = (force[1:]+force[:-1])*(.5*dt[:, None])
        mid = (t[1:]+t[:-1])*.5
        slots = times.searchsorted(mid, side="right")
        valid = (slots > 0) & (slots < len(times))
        np.add.at(moments[:, 0], slots[valid], impulse[valid])
        np.add.at(moments[:, 1], slots[valid], impulse[valid]*mid[valid, None])
    if reached != len(times):
        raise ValueError("X5 IMU ends before last exposure")
    return rotations, moments.cumsum(axis=0)


class Motion:
    def __init__(self, times, rotations, moments, summary):
        self.times = times
        self.rotations = rotations
        self._moments = moments
        self.summary = summary

    def frames(self, indices):
        """Get gyro attitudes and bias-corrected specific force in each middle rig.

        For nonuniform exposure times, integrate each interval with rising
        and falling linear weights. The triangular average has the same time
        support as a difference of two successive average velocities.
        """
        if (len(indices) < 2 or any(type(i) is not int or not 0 <= i < len(self.times) for i in indices)
                or any(b <= a for a, b in zip(indices, indices[1:]))):
            raise ValueError("Expected increasing X5 exposure indices")
        ids = list(indices)
        t = self.times[ids]
        r = self.rotations[ids]
        dt = np.diff(t)[:, None]
        delta = np.diff(self._moments[ids], axis=0)
        rising = (delta[:, 1]-t[:-1, None]*delta[:, 0])/dt
        falling = delta[:, 0]-rising
        mean = 2*(rising[:-1]+falling[1:])/(dt[:-1]+dt[1:])
        forces = np.einsum("nij,nj->ni", r[1:-1], mean)-_BIAS
        return dict(times=t.tolist(), rotations=r.tolist(), forces=forces.tolist(), lever=_LEVER.copy())

    def select(self, step=19):
        """Keep regular anchors and add exposures during turns or changing acceleration."""
        if type(step) is not int or step < 1:
            raise ValueError("Expected positive frame interval")
        r = self.rotations
        angle = Rotation.from_matrix(r[1:] @ r[:-1].transpose(0, 2, 1)).magnitude()
        turn = np.r_[0, np.rad2deg(angle).cumsum()]
        force = np.diff(self._moments[:, 0], axis=0)/np.diff(self.times)[:, None]
        selected = [0]
        last = len(turn)-1
        for left in range(0, last, step):
            right = min(left+step, last)
            change = turn[right]-turn[left]
            rms = np.sqrt(np.var(force[left:right], axis=0).sum())
            parts = min(right-left, 1+max(int(change/30), int(rms >= 1.75)))
            if parts > 1:
                progress = np.linspace(0, 1, right-left+1)
                if change > 0:
                    progress = .5*progress+.5*(turn[left:right+1]-turn[left])/change
                for j in range(1, parts):
                    index = int(np.argmin(np.abs(progress-j/parts)))
                    selected.append(max(selected[-1]+1, min(left+index, right-(parts-j))))
            selected.append(right)
        return selected


def read_motion(path: Path, count: int) -> Motion:
    """Read original X5 v3 raw 1 kHz IMU data for a full display frame count."""
    if type(count) is not int or not 2 <= count <= 1_000_000:
        raise ValueError("Invalid X5 video frame count")
    try:
        m = metadata(path)
        if (m.get(2) != b"Insta360 X5" or m.get(80) != 1 or m.get(68, 0)
                or m.get(29) != 1 or m.get(62) != 1 or m.get(20) not in (30, 60)
                or not isinstance(m.get(65), bytes) or fields(m[65]) != {1: 32, 2: 2000}):
            raise ValueError("Unsupported X5 motion profile")
        first = m.get(24)
        delay = struct.unpack("<d", m.get(28, b""))[0]*.001
        if type(first) is not int or not 0 <= first < 2**63 or not abs(delay) <= .1:
            raise ValueError("Invalid X5 motion clock origin")
        with path.open("rb") as stream:
            imu, exposure = _records(stream)
            _, times = _clocks(stream, exposure, first, count, m[20])
            rotations, moments = _integrate(stream, imu, first, delay, times)
    except (OSError, struct.error, TypeError, OverflowError) as exc:
        raise ValueError("Unreadable X5 motion data") from exc
    return Motion(times, rotations, moments, dict(profile="x5-raw/v1", frames=count,
                  samples=imu[1]//_IMU.itemsize, fps=m[20], delay_s=delay,
                  duration_s=float(times[-1]-times[0])))

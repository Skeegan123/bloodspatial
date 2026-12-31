"""Read saved Blood projects and rig reports independently of the solver.

Only the standard library is used. Nothing here writes to a project. A shared
lock keeps the native CLI and Studio from changing it during a measurement.
Combined preview pixels, lens slots and world-to-rig poses keep the report's
conventions. Use Archive.audit() to recompute the saved totals from the tracks.
"""
import fcntl
import hashlib
from itertools import accumulate
import json
import math
import os
from pathlib import Path
import re
import stat
import struct
import zlib

ROOT = Path(__file__).resolve().parents[1]
BINARY = ROOT/"bin/bsfm"

BLOCK_POINTS = 1024
BLOCK_LINKS = 16384
NO_FEATURE = 1 << 32
UNKNOWN_FEATURE = (1 << 64)-1
MAX_OBJECT = 256 << 20


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    h = hashlib.sha256()
    with open(path, "rb") as stream:
        while block := stream.read(1 << 20):
            h.update(block)
    return h.hexdigest()


def _nonfinite(token):
    raise ValueError(f"Nonfinite number {token}")


_decode = json.JSONDecoder(parse_constant=_nonfinite).raw_decode


class _Json:
    """Pull one JSON value at a time from a file that may not fit in memory."""

    def __init__(self, stream):
        self.stream, self.text, self.at = stream, "", 0

    def _more(self):
        # Doubling keeps repeated attempts at one long record linear overall.
        chunk = self.stream.read(max(1 << 18, len(self.text)-self.at))
        if chunk:
            self.text, self.at = self.text[self.at:]+chunk, 0
        return bool(chunk)

    def peek(self):
        while True:
            while self.at < len(self.text) and self.text[self.at] in " \t\r\n":
                self.at += 1
            if self.at < len(self.text):
                return self.text[self.at]
            if not self._more():
                return ""

    def take(self, char):
        require(self.peek() == char, f"Malformed JSON, expected {char or 'the end of the file'!r}")
        self.at += 1

    def value(self):
        self.peek()
        while True:
            try:
                result, end = _decode(self.text, self.at)
            except json.JSONDecodeError:
                end = None
            # raw_decode can also stop before a split decimal or exponent (e.g. "1e-").
            if (end is None or end == len(self.text)
                    or end+2 >= len(self.text) and self.text[end] in ".eE") and self._more():
                continue
            require(end is not None, "Incomplete or malformed JSON")
            self.at = end
            return result

    def array(self):
        self.take("[")
        if self.peek() != "]":
            while True:
                yield self.value()
                if self.peek() == "]":
                    break
                self.take(",")
        self.take("]")


def fusion_points(path):
    """Yield landmarks from one bare points-N.json array written by bsfm fuse."""
    with path.open(encoding="utf-8") as stream:
        source = _Json(stream)
        yield from source.array()
        require(not source.peek(), "Trailing data after landmarks")


class Report:
    """A schema 2 rig run.json. The large points array must be its last field."""

    def __init__(self, path):
        self.path = path
        with path.open(encoding="utf-8") as stream:
            self.header = self._header(_Json(stream))

    @staticmethod
    def _header(source):
        header = {}
        source.take("{")
        while True:
            key = source.value()
            require(isinstance(key, str) and key not in header, "Invalid or repeated report field")
            source.take(":")
            if key == "points":
                break
            header[key] = source.value()
            require(source.peek() == ",", "Expected landmarks after the camera tables")
            source.take(",")
        require(header.get("model") == "rig" and header.get("schema") == 2, "Expected a schema 2 rig report")
        return header

    def points(self):
        with self.path.open(encoding="utf-8") as stream:
            source = _Json(stream)
            self._header(source)
            yield from source.array()
            source.take("}")
            require(not source.peek(), "Trailing data after the report")


def _object(path, key):
    require(isinstance(key, str) and re.fullmatch("[0-9a-f]{64}", key), "Invalid object digest")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        require(stat.S_ISREG(os.fstat(fd).st_mode), "Expected a regular project object")
        data = stream.read(MAX_OBJECT+1)
    require(len(data) <= MAX_OBJECT and hashlib.sha256(data).hexdigest() == key, f"Damaged project object {key}")
    return data


def _rotation(r):
    if len(r) != 9 or not all(math.isfinite(x) for x in r):
        return False
    a, b, c = r[:3], r[3:6], r[6:]
    cross = (a[1]*b[2]-a[2]*b[1], a[2]*b[0]-a[0]*b[2], a[0]*b[1]-a[1]*b[0])
    return (abs(math.hypot(*a)-1) < 1e-6 and abs(math.hypot(*b)-1) < 1e-6
            and abs(sum(x*y for x, y in zip(a, b))) < 1e-6 and math.dist(cross, c) < 1e-6)


class Archive:
    """An accepted solution. Opening checks its index. Each block is checked when read."""

    def __init__(self, root, key, identities):
        self.folder = root/"objects"
        index = json.loads(_object(self.folder/key, key), parse_constant=_nonfinite)
        require(index["version"] in (1, 2), "Unsupported archive version")
        require(index["identities"] == identities, "Solution belongs to different exposures")
        self.header, self.chunks, self.summary = index["header"], index["chunks"], index["summary"]
        self.crossing = [n for n, in struct.iter_unpack("<i", bytes.fromhex(index["crossing"]))]
        self.count = sum(c["count"] for c in self.chunks)
        self.observations = sum(c["observations"] for c in self.chunks)
        h = self.header
        self.lenses, views = len(h["sensors"]), h["views"]
        for chunk in self.chunks:
            count, links = chunk["count"], chunk["observations"]
            limit = len(views) if index["version"] == 2 and count == 1 else BLOCK_LINKS
            require(1 <= count <= BLOCK_POINTS and 2*count <= links <= min(limit, len(views)*count),
                    "Invalid archive block counts")
        require(h["model"] == "rig" and h["schema"] == 2 and self.lenses and h["width"] % self.lenses == 0
                and len(views) == len(identities) == len({v["name"] for v in views}), "Invalid camera table")
        require(all(not v["registered"] or _rotation(v["r"]) and len(v["t"]) == 3
                    and all(map(math.isfinite, v["t"])) for v in views), "Invalid rig pose")
        require(self.summary["points"] == self.count and len(self.crossing) == len(views)
                and h["registered"] == sum(v["registered"] for v in views), "Inconsistent archive index")

    def _inflate(self, key, size):
        z = zlib.decompressobj()
        try:
            data = z.decompress(_object(self.folder/key, key), size+1)
        except zlib.error as exc:
            raise ValueError(f"Invalid archive block {key}") from exc
        require(len(data) == size and z.eof and not z.unused_data, "Unexpected archive block length")
        return data

    def _tracks(self):
        """Yield xyz, rgb, measurements and projections. Only a lone long track has a u32 length."""
        for chunk in self.chunks:
            links = chunk["observations"]
            record = struct.Struct("<3d3BI" if links > BLOCK_LINKS else "<3d3BH")
            geometry = self._inflate(chunk["geometry"], chunk["count"]*record.size + 24*links)
            measured = list(struct.iter_unpack("<IQ2d", self._inflate(chunk["measurements"], 28*links)))
            at = first = 0
            for _ in range(chunk["count"]):
                require(at+record.size <= len(geometry), "Truncated landmark")
                *xyz, r, g, b, n = record.unpack_from(geometry, at)
                at += record.size
                require(2 <= n <= min(len(self.header["views"]), links-first) and at+24*n <= len(geometry),
                        "Invalid track length")
                require(all(map(math.isfinite, xyz)), "Nonfinite landmark")
                yield xyz, [r, g, b], measured[first:first+n], struct.iter_unpack("<3d", geometry[at:at+24*n])
                at += 24*n
                first += n
            require(first == links and at == len(geometry), "Unclaimed measurements")

    def positions(self):
        """Yield each landmark's strictly increasing rig positions."""
        for _, _, rows, _ in self._tracks():
            slots = [row[0]//self.lenses for row in rows]
            require(slots[-1] < len(self.header["views"]) and all(a < b for a, b in zip(slots, slots[1:])),
                    "Unordered or repeated rig position")
            yield slots

    def points(self):
        """Yield landmarks with the same fields and doubles as the native report."""
        for xyz, rgb, rows, projections in self._tracks():
            obs = []
            for (slot, feature, x, y), (u, v, error) in zip(rows, projections, strict=True):
                i, sensor = divmod(slot, self.lenses)
                require(i < len(self.header["views"]) and (not obs or obs[-1]["i"] < i),
                        "Unordered or repeated rig position")
                row = dict(i=i, sensor=sensor, x=x, y=y, u=u, v=v, error_deg=error)
                if feature != NO_FEATURE:
                    row["feature"] = feature
                obs.append(row)
            yield dict(xyz=xyz, rgb=rgb, obs=obs)

    def audit(self):
        """Recompute support from every observation and reject shared detections."""
        h, views = self.header, self.header["views"]
        width, height = h["width"]//self.lenses, h["height"]
        n = len(views)
        crossing, crossing3, observed3 = [0]*n, [0]*n, [0]*n
        counts = [[0]*self.lenses for _ in views]
        starts = [[0, *accumulate(v.get("features_per_sensor", []))] for v in views]
        owned, cells = set(), set()
        tracks3 = 0
        for point in self.points():
            obs = point["obs"]
            require(all(map(math.isfinite, point["xyz"])), "Nonfinite landmark")
            first, last, three = obs[0]["i"], obs[-1]["i"], len(obs) >= 3
            tracks3 += three
            for support in (crossing, crossing3) if three else (crossing,):
                support[first] += 1
                support[last] -= 1
            for o in obs:
                i, s, x, feature = o["i"], o["sensor"], o["x"]-o["sensor"]*width, o.get("feature", UNKNOWN_FEATURE)
                require(views[i]["registered"] and 0 <= x < width and 0 <= o["y"] < height
                        and 0 <= o["error_deg"] <= 180, "Invalid observation")
                if feature != UNKNOWN_FEATURE:
                    bounds = starts[i]
                    require(feature < NO_FEATURE and feature < views[i].get("features", NO_FEATURE)
                            and (len(bounds) == 1 or bounds[s] <= feature < bounds[s+1]),
                            "Detection outside its lens")
                    key = i << 32 | feature
                    require(key not in owned, "Detection claimed by two landmarks")
                    owned.add(key)
                counts[i][s] += 1
                if three:
                    observed3[i] += 1
                    cells.add((i, s, int(x)//32, int(o["y"])//32))
        actual = dict(tracks3=tracks3, crossing3=list(accumulate(crossing3))[:-1], observed3=observed3,
                      grid3=len(cells))
        require(all(self.summary[k] == v for k, v in actual.items()) and h.get("tracks3", tracks3) == tracks3
                and list(accumulate(crossing)) == self.crossing, "Saved support differs from the tracks")
        require(all(v.get("observations_per_sensor", c) == c for v, c in zip(views, counts)),
                "Saved view support differs from the tracks")
        return dict(points=self.count, observations=self.observations, tracks3=tracks3,
                    registered=h["registered"])


class Project:
    """Read-only view of a versioned spatial project."""

    def __init__(self, path):
        self.root = Path(path).resolve(strict=True)
        self.masks, self.cache = self.root/"masks", self.root/"cache"
        self.fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            try:
                fcntl.flock(self.fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise ValueError("This project is open in the CLI or Studio") from exc
            info = json.loads((self.root/"project.json").read_bytes())
            require(info.get("format") == "bloodspatial" and info.get("version") == 1 and info["history"],
                    "Unsupported project format")
            self.history = info["history"]
        except BaseException:
            os.close(self.fd)
            raise

    def __enter__(self):
        return self

    def __exit__(self, *_):
        os.close(self.fd)

    @property
    def latest(self):
        return len(self.history)-1

    def _record(self, key):
        return json.loads(_object(self.root/"records"/f"{key}.json", key), parse_constant=_nonfinite)

    def revision(self, number):
        require(type(number) is int and 0 <= number <= self.latest, "Unknown revision")
        rev = self._record(self.history[number])
        require(rev["id"] == number and rev["previous"] == (self.history[number-1] if number else None),
                "Broken revision chain")
        return rev

    def capture(self, rev):
        return self._record(rev["capture"])

    def spec(self, rev):
        """Return the rig with the masks in effect. Mask names are content digests."""
        capture, masks = self.capture(rev), self._record(rev["constraints"])
        for frame, row in zip(capture["spec"]["frames"], capture["lenses"], strict=True):
            keys = [masks[s["id"]] for s in row if s["id"] in masks]
            require(len(keys) in (0, len(row)), "Incomplete frame masks")
            if keys:
                frame["masks"] = [f"{key}.png" for key in keys]
        return capture["spec"]

    def check_masks(self, rev):
        for key in set(self._record(rev["constraints"]).values()):
            _object(self.masks/f"{key}.png", key)

    def archive(self, number):
        rev = self.revision(number)
        require(rev["solution"], f"Revision {number} has no solution")
        ids = [[s["id"] for s in row] for row in self.capture(rev)["lenses"]]
        return Archive(self.root, rev["solution"], ids)

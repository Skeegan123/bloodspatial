"""Versioned rig projects shared by the command line and local Studio.

Only project.json is mutable. An entry points to immutable capture, constraint
and optional solution records. Scratch files and feature/link caches are never
required to interpret an entry.
"""
from bisect import bisect_left
from copy import deepcopy
from contextlib import contextmanager
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

import arrays
from buffers import MAX_METADATA_BYTES, header, read, regular
from project import MAX_THREADS, basename, bounded, directory, manifest, require, same_cameras, same_frames

TOOLS = Path(__file__).resolve().parents[2] / "tools"
sys.path.insert(0, str(TOOLS))
from source_frames import records

BINARY = TOOLS.parent / "bin/bsfm"
KEY = re.compile("[0-9a-f]{64}")
MAX_IMAGE = 256 << 20


def encode(value):
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def file_hash(path):
    h = hashlib.sha256()
    with regular(path) as source:
        for block in iter(lambda: source.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def publish(path, data):
    directory(path.parent)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
        try:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
            os.replace(file.name, path)
        finally:
            Path(file.name).unlink(missing_ok=True)
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def mask_pixels(data, size):
    try:
        from PIL import Image
    except ImportError as exc:
        raise ValueError("Install Pillow for working-resolution mask edits") from exc
    with Image.open(io.BytesIO(data)) as image:
        require(image.size == size and image.format == "PNG" and image.mode in ("1", "L", "RGB"),
                "Expected an opaque working-resolution PNG mask")
        if image.mode == "RGB":
            # Match the native detector and Studio brush at the cutoff of 128.
            return image.convert("L", (77/256, 150/256, 29/256, 0)).tobytes()
        return image.convert("L").tobytes()


def mask_png(size, pixels):
    from project import png
    width, height = size
    require(len(pixels) == width * height, "Incorrect mask dimensions")
    return png(width, height, (pixels[i:i+width] for i in range(0, len(pixels), width)))


def ids(capture):
    return [[item["id"] for item in row] for row in capture["lenses"]]


def reuse(report):
    local = len(report["pairs"]) - report.get("revisit_pairs", 0)
    sensors = len(report["sensors"])
    return dict(features=report.get("lens_features_reused"), feature_total=len(report["views"])*sensors,
                matches=report.get("lens_pairs_reused"), match_total=local*sensors,
                frames=report["features_reused"], pairs=report["pairs_reused"],
                returns=report.get("revisit_pairs", 0), write_failures=report["cache_write_failures"])


def solver_input(spec, detector):
    require(detector in ("default", "standard", "adaptive", "detail"), "Invalid detector")
    detail = spec.get("high_detail", False) if detector == "default" else detector == "detail"
    adaptive = spec.get("adaptive") if detector == "default" else detector == "adaptive"
    return dict(spec, high_detail=detail, adaptive=not detail and not spec.get("raw_tracks") and
                (len(spec["frames"]) > 64 if adaptive is None else adaptive))


def _retry_cache_order(entries, budget):
    """Give compact lens links up to one eighth of the budget before ordinary recency."""
    allowance = budget // 8
    recent = []
    for entry in entries:
        size = entry[1]
        # A v1 link list has a 32-byte digest and up to 12,300 u16 pairs.
        # Leave possible feature records (digest, dimensions, 144 bytes per
        # detection) in recency order. The native reader still validates each hit.
        if 32 <= size <= 32+4*12300 and size % 4 == 0 and (size-48) % 144 and size <= allowance:
            allowance -= size
            yield entry
        else:
            recent.append(entry)
    yield from recent


class Workspace:
    def __init__(self, path, *, create=False, budget=512, reuse_images=False):
        self.root = directory(Path(path), create=create)
        self._images = {} if reuse_images and create else None
        self.index = self.root / "project.json"
        self.cache = self.root / "cache"
        self.masks = self.root / "masks"
        self.meta = self.root / "records"
        self.scratch = self.root / "scratch"
        self.fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            try:
                fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise ValueError("This project is already open") from exc
            if create:
                require(not any(self.root.iterdir()), "Initialize a new or empty project directory")
                self.info = dict(format="bloodspatial", version=1, cache_mib=budget, history=[])
                directory(self.meta, create=True)
                directory(self.masks, create=True)
            else:
                self.info = json.loads(read(self.index))
                require(isinstance(self.info, dict) and self.info.get("format") == "bloodspatial"
                        and self.info.get("version") == 1, "Unsupported project format")
                history = self.info["history"]
                require(isinstance(history, list) and history and all(isinstance(h, str) and KEY.fullmatch(h)
                        for h in history), "Invalid revision index")
            bounded(self.info["cache_mib"], 0, 1 << 20, "Cache budget in MiB")
        except BaseException:
            self.close()
            raise

    def close(self):
        os.close(self.fd)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    @property
    def latest(self):
        return len(self.info["history"]) - 1

    def _file(self, key, mask):
        require(isinstance(key, str) and KEY.fullmatch(key), "Invalid object ID")
        return self.masks / (key + ".png") if mask else self.meta / (key + ".json")

    def _get(self, key, mask=False):
        data = read(self._file(key, mask), MAX_IMAGE if mask else MAX_METADATA_BYTES)
        require(digest(data) == key, f"Changed project object {key}")
        return data if mask else json.loads(data)

    def _put(self, value, mask=False):
        data = value if mask else encode(value)
        key = digest(data)
        path = self._file(key, mask)
        if path.exists() or path.is_symlink():
            self._get(key, mask)
        else:
            limit = MAX_IMAGE if mask else MAX_METADATA_BYTES
            require(len(data) <= limit, f"Project object exceeds {limit} bytes")
            publish(path, data)
        return key

    def revision(self, number):
        history = self.info["history"]
        bounded(number, 0, self.latest, "Revision")
        rev = self._get(history[number])
        require(rev["id"] == number and rev["previous"] == (history[number-1] if number else None),
                "Invalid revision chain")
        if number:
            bounded(rev["parent"], 0, number-1, "Parent")
        return rev

    def _append(self, kind, parent, capture, constraints, *, solution=None, **lineage):
        history = self.info["history"]
        if history:
            self.revision(parent)
            require(json.loads(read(self.index)) == self.info, "Project changed during update")
        else:
            require(not self.index.exists(), "Project already initialized")
        rev = dict(kind=kind, id=len(history), parent=parent, previous=history[-1] if history else None,
                   capture=capture, constraints=constraints, solution=solution, created_ns=time.time_ns(),
                   **lineage)
        updated = dict(self.info, history=[*history, self._put(rev)])
        data = encode(updated)
        require(len(data) <= 4 << 20, "Project history is full")
        publish(self.index, data)
        self.info = updated
        return rev

    def capture(self, rev):
        return self._get(rev["capture"])

    def spec(self, rev):
        capture = self.capture(rev)
        constraints = self._get(rev["constraints"])
        for frame, row in zip(capture["spec"]["frames"], ids(capture), strict=True):
            names = [constraints[key] for key in row if key in constraints]
            require(len(names) in (0, len(row)), "Incomplete frame masks")
            if names:
                frame["masks"] = [self._file(key, True).name for key in names]
        return capture["spec"]

    def _image_digest(self, path):
        # Only the single-invocation walk driver can reuse checks of its
        # own prepared images. Rehash all bytes before accepting a solution.
        if self._images is None:
            return file_hash(path)
        s = path.lstat()
        identity = s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns
        previous = self._images.get(path)
        if previous and previous[0] == identity:
            return previous[1]
        result = file_hash(path)
        self._images[path] = identity, result
        return result

    def import_rig(self, rig, images, *, video=None, run=None, parent=None):
        """Import a prepared rig or insert new exposures into a previous ordering."""
        images = directory(images)
        require(self.root != images and self.root not in images.parents and images not in self.root.parents,
                "Keep the prepared images outside the project")
        rig_bytes = read(rig, MAX_METADATA_BYTES)
        spec = json.loads(rig_bytes)
        manifest(spec, images, max_frames=None)
        require(spec.get("layout", "separate") == "separate", "Prepare separate lens images for a spatial project")
        sidecar = rig.parent / "source-frames.json"
        if not sidecar.exists():
            sidecar = None
        if video is not None:
            video = video.absolute()
            with regular(video):
                pass
        lenses = records(spec, video, sidecar=sidecar)
        capture = dict(spec=deepcopy(spec), images=str(images), lenses=lenses,
                       video=str(video) if video else None, hashes={})
        rows = ids(capture)
        all_ids = {key for row in rows for key in row}
        require(len(all_ids) == len(rows)*len(spec["sensors"]), "Repeated exposure ID")
        constraints, inherited = {}, set()
        if parent is not None:
            require(run is None, "Solve inserted frames against the inherited masks")
            base = self.revision(parent)
            self.check_inputs(base, images=False)
            old = self.capture(base)
            before = ids(old)
            inherited = {key for row in before for key in row}
            require(len(rows) > len(before) and [r for r in rows if r[0] in inherited] == before,
                    "Insertion must preserve the existing lens IDs and order")
            for key in ("width", "height", "sensors"):
                require(old["spec"][key] == spec[key], "Insertion changed calibration")
            constraints = self._get(base["constraints"])
        for frame, row in zip(capture["spec"]["frames"], rows, strict=True):
            for name in frame["images"]:
                capture["hashes"][name] = self._image_digest(images / name)
            names = frame.pop("masks", [])
            if names and row[0] not in inherited:
                for key, name in zip(row, names, strict=True):
                    data = read(images / "masks" / name, MAX_IMAGE)
                    mask_pixels(data, (spec["width"], spec["height"]))
                    constraints[key] = self._put(data, True)
        origin = dict(rig_sha256=digest(rig_bytes))
        if parent is not None:
            by_id = {s["id"]: s for row in lenses for s in row}
            for row in old["lenses"]:
                for sample in row:
                    current = by_id[sample["id"]]
                    require(all(sample[k] == current[k] for k in ("pts", "time_base")),
                            "Insertion changed an existing source timestamp")
                    require(old["hashes"][sample["image"]] == capture["hashes"][current["image"]],
                            "Insertion changed existing pixels")
            if capture["video"] is None:
                capture["video"] = old["video"]
            return self._append("insert", parent, self._put(capture), self._put(constraints),
                                origin=origin, added=len(rows)-len(before))
        require(self.latest == -1, "Use insert to extend a project")
        solution = None
        if run is not None:
            path = directory(run) / "run.json"
            report = header(path)
            require(same_frames(report["views"], spec["frames"]) and same_cameras(report, spec),
                    "Saved run differs from rig calibration, order or mask names")
            origin.update(report_sha256=file_hash(path), schema=report["schema"], binary_sha256=None,
                          pixel_provenance="unverified legacy inputs, matched calibration and filenames only")
            solution = arrays.save(self.root, path, rows)
            require(file_hash(path) == origin["report_sha256"], "Input report changed while importing")
        return self._append("import", None, self._put(capture), self._put(constraints), solution=solution,
                            origin=origin)

    def archive(self, number):
        rev = self.revision(number)
        require(rev["solution"], f"Revision {number} has no solution")
        archive = arrays.Archive(self.root, rev["solution"])
        require(archive.identities == ids(self.capture(rev)), "Mismatched solution exposure IDs")
        return archive

    def check_inputs(self, rev, *, images=True, reuse=False):
        cap = self.capture(rev)
        if images:
            root = directory(Path(cap["images"]))
            check = self._image_digest if reuse else file_hash
            for name, key in cap["hashes"].items():
                require(check(root / basename(name)) == key, f"Source image changed: {name}")
        for key in set(self._get(rev["constraints"]).values()):
            self._get(key, True)

    def verify(self, number, *, images=True):
        rev = self.revision(number)
        self.check_inputs(rev, images=images)
        cap = self.capture(rev)
        if images and cap["video"]:
            require(records(cap["spec"], Path(cap["video"])) == cap["lenses"],
                    "Source video or sample clocks changed")
        if rev["solution"]:
            archive = self.archive(number)
            archive.verify()
            registered = sum(v["registered"] for v in archive.header["views"])
            return dict(revision=number, registered=registered, points=archive.count)
        return dict(revision=number, constraints=len(self._get(rev["constraints"])))

    def mask(self, rev, frame, sensor):
        cap = self.capture(rev)
        size = (cap["spec"]["width"], cap["spec"]["height"])
        key = ids(cap)[frame][sensor]
        previous = self._get(rev["constraints"]).get(key)
        return mask_pixels(self._get(previous, True), size) if previous else b"\xff" * (size[0]*size[1])

    def edit(self, parent, frame, updates):
        """One-based rig frame for Studio, zero-based sensors. Store edits by exposure ID."""
        rev = self.revision(parent)
        self.check_inputs(rev, images=False)
        cap = self.capture(rev)
        size = (cap["spec"]["width"], cap["spec"]["height"])
        row = ids(cap)[bounded(frame, 1, len(cap["lenses"]), "Frame")-1]
        masks = self._get(rev["constraints"])
        changed = []
        for sensor, pixels in updates.items():
            key = row[bounded(sensor, 0, len(row)-1, "Sensor")]
            if pixels != self.mask(rev, frame-1, sensor):
                masks[key] = self._put(mask_png(size, pixels), True)
                changed.append(key)
        require(changed, "No mask pixels changed")
        # The native rig accepts either one mask per lens or no masks on a frame.
        for key in row:
            if key not in masks:
                masks[key] = self._put(mask_png(size, b"\xff" * (size[0]*size[1])), True)
        return self._append("brush", parent, rev["capture"], self._put(masks), frame=frame, changed=changed)

    def trim(self, *, clear=False, prefer_links=False):
        """Evict only native cache entries. Never walk the records, masks or geometry."""
        if not self.cache.exists():
            return 0
        directory(self.cache)
        remaining = 0 if clear else self.info["cache_mib"] << 20
        entries = []
        with os.scandir(self.cache) as files:
            for file in files:
                if re.fullmatch(r"[0-9a-f]{64}\.bin", file.name) and file.is_file(follow_symlinks=False):
                    st = file.stat(follow_symlinks=False)
                    entries.append((st.st_mtime_ns, st.st_size, file.path))
        total = sum(row[1] for row in entries)
        if total <= remaining and not clear:
            return total
        retained = 0
        entries.sort(reverse=True)
        order = _retry_cache_order(entries, remaining) if prefer_links else entries
        for _, size, file in order:
            if size + retained <= remaining:
                retained += size
            else:
                os.unlink(file)
        return retained

    @contextmanager
    def _trim_schedule(self, adaptive):
        # Small exhaustive visits can issue hundreds of short commands.
        # Bound the untrimmed batch to about one local section, including
        # the last partial batch when a solver or a validation check fails.
        pending = 0
        def account(config):
            nonlocal pending
            if adaptive is None:
                self.trim()
                return
            pending += len(json.loads(read(config, MAX_METADATA_BYTES))["frames"])
            if pending >= 128:
                self.trim(prefer_links=True)
                pending = 0
        try:
            yield account
        finally:
            if pending:
                self.trim(prefer_links=True)

    def omit(self, parent, omitted):
        """Keep an explicit revision including the evidence behind each omitted exposure."""
        rev = self.revision(parent)
        cap = self.capture(rev)
        drop = {entry["frame"] for entry in omitted}
        rows = cap["lenses"]
        slots = [i for i,row in enumerate(rows) if row[0]["frame"] in drop]
        require(len(slots) == len(omitted) > 0 and slots[0] > 0 and slots[-1] < len(rows)-1
                and all(b-a > 2 for a,b in zip(slots,slots[1:])), "Can only omit isolated interior exposures")
        masks = self._get(rev["constraints"])
        for i in reversed(slots):
            for sample in rows.pop(i):
                masks.pop(sample["id"], None)
                del cap["hashes"][sample["image"]]
            del cap["spec"]["frames"][i]
        return self._append("omit", parent, self._put(cap), self._put(masks), omitted=omitted)

    def _check_omissions(self, rev, lenses, archive):
        """Require direct measured support even after reopening or changing the selected frames."""
        omitted = set()
        while rev["id"]:
            if rev["kind"] == "omit":
                omitted.update(row["frame"] for row in rev["omitted"])
            rev = self.revision(rev["parent"])
        if not omitted:
            return

        # An insertion can replace either neighbor or restore the exposure itself.
        slots = {row[0]["frame"]: i for i, row in enumerate(lenses)}
        require(None not in slots and len(slots) == len(lenses), "Missing or repeated source frame after omission")
        omitted.difference_update(slots)
        if not omitted:
            return
        frames = sorted(slots)
        right = {}
        for frame in omitted:
            k = bisect_left(frames, frame)
            require(0 < k < len(frames), "Omission outside measured range")
            right[slots[frames[k-1]]] = slots[frames[k]]
        required = {tuple(sorted(pair)) for pair in right.items()}
        for pair in archive.header.get("pairs", ()):
            count = pair.get("shared_tracks")
            if type(count) is int and count >= 20:
                required.discard((pair["a"], pair["b"]))
        require(not required, "Omission lacks a directly supported bridge")

        # Count each landmark once per gap, independently of the reported totals.
        remaining = dict.fromkeys(right, 20)
        for track in archive.track_positions():
            observed = set(track)
            for left in observed:
                if left in remaining and right[left] in observed:
                    remaining[left] -= 1
                    if not remaining[left]:
                        del remaining[left]
            if not remaining:
                return
        raise ValueError("Not enough measured tracks across an omission")

    def _runner(self, binary, images, settings, cached, account, execute=None):
        """Use the same command and cache policy before and after import."""
        def invoke(config, out, rig, budget=settings["window"]):
            if rig:
                command = [binary, "rig", config, images, out, "--project-masks",
                           self.masks, "--window", str(budget), "--backend", settings["backend"]]
                if cached:
                    command.extend(["--cache", directory(self.cache, create=True)])
            else:
                command = [binary, "fuse", config, out]
            try:
                if execute:
                    code = execute(command)
                else:
                    code = subprocess.run(command, env=dict(os.environ, BLOOD_THREADS=str(settings["threads"])),
                                          stdout=sys.stderr, stdin=subprocess.DEVNULL).returncode
                if code and not (rig and code == 3 and (out/"run.json").is_file()):
                    raise subprocess.CalledProcessError(code, command)
                return code
            finally:
                if cached and rig:
                    account(config)

        return invoke

    def solve(self, parent, binary, settings, *, fresh=False, execute=None, commit=None, evidence=None,
              all_sections=False, previous=None, adaptive=None):
        """Run bsfm in disposable space. Only complete, checked solutions enter history."""
        rev = self.revision(parent)
        cap = self.capture(rev)
        spec = solver_input(self.spec(rev), settings["detector"])
        revisit = settings.get("loops", False)
        require(not revisit or (len(spec["frames"]) > 256 and len(spec["sensors"]) == 2),
                "Loop search requires a dual-lens walk with more than 256 positions")
        if previous is not None:
            require(len(spec["frames"]) > 256, "Only long walks have section windows")
            settings = dict(settings, windows_from_sha256=digest(encode(previous)))
        threads = bounded(settings["threads"], 1, MAX_THREADS, "Threads")
        window = bounded(settings["window"], 1, 63, "Window")
        backend = settings["backend"]
        require(backend in ("cpu", "auto", "metal", "vulkan"), "Invalid matcher backend")
        binary = binary.absolute()
        solver = file_hash(binary)
        self.check_inputs(rev, reuse=adaptive is not None)
        directory(self.masks)
        directory(self.scratch, create=True)
        with tempfile.TemporaryDirectory(dir=self.scratch) as tmp, self._trim_schedule(adaptive) as account:
            work = Path(tmp)
            cached = not fresh and self.info["cache_mib"] > 0
            invoke = self._runner(binary, Path(cap["images"]), settings, cached, account, execute)
            if len(spec["frames"]) > 256:
                from long_walk import solve
                report, points, hits = solve(work, spec, cap["lenses"], window, invoke,
                                             evidence if evidence is not None else {}, all_sections=all_sections,
                                             loop_inputs=(Path(cap["images"]), self.masks) if revisit else None,
                                             previous=previous, adaptive=adaptive, threads=threads,
                                             feature_cache=self.cache if cached else None)
                solution = arrays.save_stream(self.root, report, points, ids(cap))
            else:
                (work/"rig.json").write_bytes(encode(spec))
                code = invoke(work/"rig.json", work/"result", True)
                path = work/"result"/"run.json"
                if code == 3 and len(spec["frames"]) > 64 and not spec.get("raw_tracks"):
                    # The same small section can be opened on its own. Keep the
                    # requested pair budget and retry only a geometric failure.
                    print("Retrying stalled rig with roll matching", file=sys.stderr)
                    (work/"roll.json").write_bytes(encode(dict(spec, walk_roll=True)))
                    code = invoke(work/"roll.json", work/"retry", True)
                    path = work/"retry"/"run.json"
                    settings = dict(settings, roll_retry=True)
                require(code == 0, "Incomplete reconstruction")
                report = header(path)
                if adaptive and adaptive.omitted:
                    adaptive.validate(report)
                hits = reuse(report)
                solution = arrays.save(self.root, path, ids(cap))
            require(same_frames(report["views"], spec["frames"]) and same_cameras(report, spec)
                    and report["registered"] == len(spec["frames"]) and not report.get("suspect_scale")
                    and report["pair_window"] == window and report["cache_enabled"] == cached,
                    "Rejected incomplete or incompatible solver output")
            self.check_inputs(rev)
            require(file_hash(binary) == solver, "Solver changed during reconstruction")
            archive = arrays.Archive(self.root, solution)
            require(archive.count > 0, "No points in reconstruction")
            self._check_omissions(rev, cap["lenses"], archive)
            lineage = dict(settings=settings, binary_sha256=solver, detector_schema="rig-features/v1",
                           pair_schema="lens-links/v1", seed=report["seed"], backend=report["backend"],
                           reused=hits, cached=cached, points=archive.count, registered=report["registered"])
            if "walk" in report:
                lineage.update(algorithm=report["walk"]["algorithm"], algorithm_sha256=report["walk"]["algorithm_sha256"])
            def accept():
                return self._append("rig", parent, rev["capture"], rev["constraints"],
                                    solution=solution, **lineage)
            return commit(accept) if commit else accept()

    def export(self, number, path, *, align_floor=False):
        """Regenerate a schema 2 report on request. Never overwrite an existing export."""
        archive = self.archive(number)
        path = path.absolute()
        require(self.root not in path.resolve().parents, "Export outside the project")
        report, points = archive.header, archive.points()
        if align_floor:
            from ground import aligned
            require(archive.ground is not None, "No reliable floor alignment for this revision")
            report, points = aligned(report, points, archive.ground)
        with tempfile.NamedTemporaryFile(dir=directory(path.parent), delete=False) as out:
            try:
                out.write(encode(report)[:-1] + b',"points":[')
                for i, point in enumerate(points):
                    if i:
                        out.write(b",")
                    out.write(encode(point))
                out.write(b"]}")
                out.flush()
                os.fsync(out.fileno())
                os.link(out.name, path)
            finally:
                Path(out.name).unlink(missing_ok=True)

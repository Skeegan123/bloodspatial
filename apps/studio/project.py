"""One private, local Studio project. All filesystem roots come from the CLI."""
from copy import deepcopy
import errno
import fcntl
import hashlib
from itertools import count
import json
import os
from pathlib import Path
import re
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
from threading import Event, RLock, Thread, Timer
import time
import zlib

from buffers import buffers, header, read, regular

MASK_TOOL = Path(__file__).resolve().parents[2] / "tools/masking/prepare.py"
MAX_THREADS = min(64, os.cpu_count() or 1)
MAX_PIXELS = 32 << 20


def available_devices(binary):
    """Use the executable's driver self-test. Older binaries can lack this command."""
    try:
        probe = subprocess.run([binary, "--devices"], stdin=subprocess.DEVNULL, capture_output=True,
                               timeout=10, check=True)
        info = json.loads(probe.stdout)
        if (isinstance(info, dict) and info.get("cpu") is True
                and all(type(info.get(gpu)) is bool for gpu in ("metal", "vulkan"))
                and info.get("preferred") in ("cpu", "metal", "vulkan") and info[info["preferred"]]):
            return info
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return None


def available_masks(spec):
    if not MASK_TOOL.is_file():
        return []
    sys.path.insert(0, str(MASK_TOOL.parents[1]))
    try:
        from masking.prepare import MODES, check_backend
    finally:
        sys.path.pop(0)
    modes = []
    for mode in MODES:
        if mode == "x5" and not all(s["model"] == "mei" and len(s.get("r", [])) == 9
                                     for s in spec["sensors"]):
            continue
        try:
            check_backend(mode, None)
        except ValueError:
            continue
        modes.append(mode)
    return modes


def require(condition, message):
    if not condition:
        raise ValueError(message)


def bounded(value, low, high, label):
    require(type(value) is int and low <= value <= high, f"{label} must be an integer from {low} to {high}")
    return value


def directory(path, create=False):
    path = path.absolute()
    require(path.resolve() == path, f"Refusing linked directory {path.name}")
    if create:
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
    require(path.is_dir(), f"Expected a directory at {path}")
    return path


def basename(name):
    require(isinstance(name, str) and name and name not in (".", "..")
            and not re.search(r"[/\\:\x00-\x1f]", name), "Expected a simple image or mask filename")
    return name


def write_json(path, data):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(data, stream, allow_nan=False, separators=(",", ":"))


def manifest(spec, images, *, max_frames=256):
    """Check all user-controlled names before any links, reads or subprocesses."""
    require(isinstance(spec, dict), "Expected a calibrated rig manifest")
    w, h = spec["width"], spec["height"]
    bounded(w, 32, 65535, "Lens width")
    bounded(h, 32, 65535, "Lens height")
    sensors, frames = spec["sensors"], spec["frames"]
    require(isinstance(sensors, list) and all(isinstance(s, dict) and "model" in s for s in sensors)
            and isinstance(frames, list), "Expected lists of sensors and frames")
    layout = spec.get("layout", "separate")
    if max_frames is None:
        require(len(frames) >= 2, "Expected at least two rig positions")
    else:
        bounded(len(frames), 2, max_frames, "Frame count")
    require(layout in ("separate", "insp") and (layout != "insp" or len(sensors) == 2),
            "Use separate lenses or dual-fisheye INSP")
    require(sensors and len(sensors)*w <= 65535 and len(sensors)*w*h <= MAX_PIXELS,
            "Frame exceeds Studio's combined pixel limit")
    files = 1 if layout == "insp" else len(sensors)
    digest = hashlib.sha256(json.dumps(spec, sort_keys=True, allow_nan=False).encode())
    names, seen = set(), set()
    for frame in frames:
        name = frame["name"]
        require(isinstance(name, str) and name and name not in names, "Expected unique frame names")
        names.add(name)
        require(isinstance(frame["images"], list) and isinstance(frame.get("masks", []), list)
                and len(frame["images"]) == files and len(frame.get("masks", ())) in (0, len(sensors)),
                "Expected one image per lens or one INSP, and optionally a mask for each lens")
        for key, parent in (("images", images), ("masks", images / "masks")):
            for leaf in frame.get(key, ()):
                path = parent / basename(leaf)
                if key == "images":
                    require(leaf not in seen, "Image filenames must be unique")
                    seen.add(leaf)
                with regular(path) as stream:
                    st = os.fstat(stream.fileno())
                    require(0 < st.st_size <= 256 << 20, "Expected a nonempty image or mask up to 256 MiB")
                    digest.update(str((st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)).encode())
    return digest.hexdigest()


def same_frames(a, b, masks=True):
    return len(a) == len(b) and all(
        x["name"] == y["name"] and x["images"] == y["images"]
        and (not masks or x.get("masks", []) == y.get("masks", []))
        for x, y in zip(a, b))


def same_cameras(report, spec):
    # SensorSpec in panorama.blood expands omitted fields when publishing.
    defaults = dict(fx=0, fy=0, xi=-1, d=[], f=0, cx=0, cy=0, max_angle_deg=0,
                    r=[1,0,0,0,1,0,0,0,1], t=[0,0,0])
    return (report.get("layout") == spec.get("layout", "separate")
            and report["height"] == spec["height"] and report["width"] == spec["width"]*len(spec["sensors"])
            and len(report["sensors"]) == len(spec["sensors"])
            and all({**defaults, **saved} == {**defaults, **sensor}
                    for saved, sensor in zip(report["sensors"], spec["sensors"])))


def solver_input(spec, detector, *, frame_count=None):
    require(detector in ("default", "standard", "adaptive", "detail"), "Invalid detector")
    detail = spec.get("high_detail", False) if detector == "default" else detector == "detail"
    adaptive = spec.get("adaptive") if detector == "default" else detector == "adaptive"
    if detail or spec.get("raw_tracks"):
        adaptive = False
    elif adaptive is None:
        adaptive = (len(spec["frames"]) if frame_count is None else frame_count) > 64
    return dict(spec, high_detail=detail, adaptive=adaptive)


def compatible(report, spec, frames):
    # The solver revalidates calibration, features, geometry and boundary pixels.
    return ("geometry_masks_sha256" not in report
            and report["registered"] == len(frames) and not report.get("suspect_scale")
            and not report.get("raw_tracks") and same_frames(report["views"], frames)
            and report.get("high_detail") == spec["high_detail"] and report.get("adaptive") == spec["adaptive"]
            and same_cameras(report, spec)
            and report["threshold_deg"] == spec.get("threshold_deg", 0.5)
            and all(view["registered"] and len(view.get("feature_key", "")) == 64 for view in report["views"]))


def png(width, height, rows):
    def chunk(key, data):
        return struct.pack(">I", len(data)) + key + data + struct.pack(">I", zlib.crc32(key + data))
    info = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    pixels = zlib.compress(b"".join(b"\0" + row for row in rows))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", info) + chunk(b"IDAT", pixels) + chunk(b"IEND", b"")


def link_media(source, target):
    # Never open linked files for writing. A brush revision supplies a new PNG
    # name for each edited lens, so the solver's component identity changes.
    with regular(source):
        try:
            os.link(source, target, follow_symlinks=False)
        except OSError as exc:
            if exc.errno not in (errno.EXDEV, errno.EPERM, errno.EMLINK, errno.ENOTSUP):
                raise
            with regular(source) as src, target.open("xb") as dst:
                shutil.copyfileobj(src, dst)


class Project:
    def __init__(self, args):
        self.binary = args.binary.absolute()
        with regular(self.binary):
            require(os.access(self.binary, os.X_OK), "Select an executable bsfm binary")
        self.spec = json.loads(read(args.spec))
        self.images = directory(args.images)
        self.fingerprint = manifest(self.spec, self.images)
        self.count = len(self.spec["frames"])
        self.width = self.spec["width"] * len(self.spec["sensors"])
        self.height = self.spec["height"]
        self.initial = directory(args.run) if args.run else None
        self.components = {key: directory(path) for key, path in [("left", args.left), ("right", args.right)] if path}
        self.default_gap = self._gap()
        self.name = getattr(args, "name", None)
        self.backend = getattr(args, "backend", "auto")
        self.window = getattr(args, "window", None)
        maskable = (len(self.spec["sensors"]) == 2 and self.spec["width"] == self.height
                         and 256 <= self.height <= 3840
                         and self.spec.get("layout", "separate") == "separate"
                         and all(name.lower().endswith(".png") for frame in self.spec["frames"]
                                 for name in frame["images"]))
        self.modes = available_masks(self.spec) if maskable else []
        self.devices = available_devices(self.binary)
        self.root = args.project.absolute()
        self.cache = args.cache.absolute() if args.cache else self.root / "cache"
        for source in [self.images, *self.components.values(), *([self.initial] if self.initial else [])]:
            for output in self.root, self.cache:
                require(output != source and source not in output.parents and output not in source.parents,
                        "Keep project, cache, input images and saved runs separate")
        require((self.cache != self.root and self.root not in self.cache.parents and self.cache not in self.root.parents)
                or self.cache == self.root / "cache",
                "Use the default cache or a separate directory")
        require(self.cache.resolve() == self.cache, "Refusing a linked cache path")
        directory(self.root, create=True)
        self.lock = RLock()
        self.closed = False
        self.worker = self.process = None
        self.stop = Event()
        self.revisions = {0: (self.spec, self.images)}
        self._fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            try:
                fcntl.flock(self._fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise ValueError("Project is already open in another Studio process") from exc
            self._open()
        except BaseException:
            os.close(self._fd)
            raise

    def _gap(self):
        n = self.count
        first, last = None, None
        if self.initial:
            report = header(self.initial / "run.json")
            require(same_frames(report["views"], self.spec["frames"]) and same_cameras(report, self.spec),
                    "Initial run must match calibration, frames and masks in order")
            if repair := report.get("repair"):
                first = repair["left_frames"] + 1
                last = first + repair["inserted_frames"] - 1
        if "left" in self.components:
            first = len(header(self.components["left"] / "run.json")["views"]) + 1
        if "right" in self.components:
            last = n - len(header(self.components["right"] / "run.json")["views"])
        if first and not last:
            last = min(n-3, first+7)
        elif last and not first:
            first = max(4, last-7)
        if not (first and last and 4 <= first <= last <= n-3 and last-first < 58):
            first = max(4, (n - 8) // 2 + 1)
            last = min(first + 7, n - 3)
        return dict(first=first, last=last, overlap=max(3, min(5, first-1, n-last, (63+first-last)//2)))

    def _open(self):
        self.index = self.root / "studio.json"
        self.jobs = []
        if self.index.exists():
            info = json.loads(read(self.index, 32 << 20))
            require(info["version"] == 1 and info["source"] == self.fingerprint,
                    "Source changed or incompatible project. Use a new project directory.")
            self.jobs = info["jobs"]
            self.name = self.name or info.get("name")
            for i, job in enumerate(self.jobs, 1):
                require(type(job["id"]) is int and job["id"] == i, "Invalid job history")
                directory(self._path(i))
                if job["status"] == "running":
                    job.update(status="interrupted", stage="Studio stopped before completion")
        else:
            require(not any(self.root.iterdir()), "Select an empty directory or a Studio project")
        self.name = self.name or self.root.name
        require(isinstance(self.name, str) and len(self.name) <= 160, "Project name is too long")
        self._save()

    def _save(self):
        state = dict(version=1, name=self.name, source=self.fingerprint, jobs=self.jobs)
        stream = tempfile.NamedTemporaryFile(mode="w", dir=self.root, delete=False)
        try:
            with stream:
                json.dump(state, stream, allow_nan=False, separators=(",", ":"))
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(stream.name, self.index)
        except BaseException:
            Path(stream.name).unlink(missing_ok=True)
            raise

    def _path(self, number):
        return self.root / f"job-{number:04}"

    def _job(self, number):
        return self.jobs[bounded(number, 1, len(self.jobs), "Job") - 1]

    def source(self, number):
        with self.lock:
            bounded(number, 0, len(self.jobs), "Mask revision")
            if number not in self.revisions:
                job = self._job(number)
                require(job.get("revision"), "No such mask revision")
                path = directory(self._path(number) / "masked")
                images = directory(path / "frames")
                spec = json.loads(read(path / "rig.json"))
                require(manifest(spec, images) == job["fingerprint"], "Mask revision changed on disk")
                self.revisions[number] = spec, images
            return self.revisions[number]

    def _checked_source(self, number):
        spec, images = self.source(number)
        fingerprint = self._job(number)["fingerprint"] if number else self.fingerprint
        require(manifest(spec, images) == fingerprint, "Source changed on disk. Start a new project.")
        return spec, images

    def run(self, number):
        with self.lock:
            if number == 0 and self.initial:
                return self.initial
            require(self._job(number).get("run"), "No such run")
            return directory(self._path(number) / "output")

    def report(self, number):
        return header(self.run(number) / "run.json")

    def geometry(self, number, *, summary_only=False):
        return buffers(self.run(number) / "run.json", summary_only=summary_only)

    def media(self, number, frame, lens, kind):
        spec, images = self.source(number)
        name = spec["frames"][frame][kind][lens]
        return (images / "masks" if kind == "masks" else images) / name

    def state(self):
        with self.lock:
            jobs = deepcopy(self.jobs)
            if jobs and jobs[-1]["status"] == "running":
                jobs[-1]["elapsed"] = round(time.monotonic() - self.started, 2)
            return dict(name=self.name, initial=bool(self.initial), jobs=jobs, gap=self.default_gap,
                        maxThreads=MAX_THREADS, repair=self.count >= 7 and not self.spec.get("raw_tracks"),
                        modes=self.modes, devices=self.devices, components=bool(self.components),
                        backend=self.backend, window=self.window)

    def _begin(self, settings):
        require(not self.closed, "Studio is closing")
        require(not self.jobs or self.jobs[-1]["status"] != "running", "Wait for the current job or cancel it")
        self.source(settings["source"])
        number = len(self.jobs) + 1
        directory(self.root)
        path = self._path(number)
        if path.exists():
            # A crash between mkdir and saving the index can leave an unlisted job.
            directory(path)
            backup = Path(tempfile.mkdtemp(prefix="interrupted-", dir=self.root))
            path.rename(backup / path.name)
        path.mkdir(mode=0o700)
        self.stop.clear()
        self.started = time.monotonic()
        job = dict(id=number, settings=settings, status="running", started=time.time(), log=[], sides={},
                   stage="Preparing", progress={})
        self.jobs.append(job)
        try:
            self._save()
        except BaseException:
            self.jobs.pop()
            path.rmdir()
            raise
        return job

    def start(self, settings):
        require(isinstance(settings, dict), "Expected job settings")
        kind = settings.get("kind")
        keys = {"kind", "source"}
        require(kind in ("rig", "repair", "mask"), "Choose reconstruction, repair or masking")
        if kind == "mask":
            keys |= {"mode", "padding"}
            require(settings.get("mode") in self.state()["modes"], "Masking mode unavailable")
            if settings.get("padding") is not None:
                bounded(settings["padding"], 0, 128, "Padding")
        else:
            keys |= {"window", "backend", "detector", "threads"}
            require(settings.get("backend") in ("cpu", "metal", "vulkan", "auto"), "Invalid compute backend")
            if self.devices and settings["backend"] != "auto":
                require(self.devices[settings["backend"]], "This compute backend failed its device check")
            require(settings.get("detector") in ("default", "standard", "adaptive", "detail"), "Invalid detector")
            bounded(settings.get("window"), 1, 63, "Match window")
            bounded(settings.get("threads"), 1, MAX_THREADS, "CPU threads")
        if kind == "repair":
            keys |= {"first", "last", "overlap", "reuse"}
            require(type(settings.get("reuse")) is bool, "Choose whether to reuse matching components")
            require(not self.spec.get("raw_tracks"), "Repair requires refined tracks")
            k = bounded(settings.get("overlap"), 3, 31, "Overlap")
            first = bounded(settings.get("first"), k+1, self.count-k, "First frame")
            last = bounded(settings.get("last"), first, self.count-k, "Last frame")
            require(last-first+1 + 2*k <= 64, "Gap plus both overlaps must fit within 64 frames")
        require(set(settings) == keys, "Incorrect job fields")
        with self.lock:
            job = self._begin(settings)
            self.worker = Thread(target=self._work, args=(job,), name="studio-job", daemon=False)
            self.worker.start()
            return job["id"]

    def _revision(self, job):
        path = directory(self._path(job["id"]) / "masked")
        spec = json.loads(read(path / "rig.json"))
        images = directory(path / "frames")
        require(same_frames(self.spec["frames"], spec["frames"], masks=False)
                and all(self.spec[k] == spec[k] for k in ("sensors", "width", "height")),
                "Mask generation changed frame order or calibration")
        return dict(revision=True, fingerprint=manifest(spec, images))

    def paint(self, source, frame, pixels):
        """Save one whole frame of working-resolution mask pixels, split by lens."""
        bounded(frame, 1, self.count, "Frame")
        require(len(pixels) == self.width*self.height, "Expected one grayscale byte per pixel")
        with self.lock:
            spec, images = self._checked_source(source)
            spec = deepcopy(spec)
            job = self._begin(dict(kind="brush", source=source, frame=frame))
            target = self._path(job["id"]) / "masked"
            output = target / "frames"
            masks = output / "masks"
            inherited = {}
            alternates = count(1)

            def available(name):
                # Distinct source names may alias on the destination filesystem.
                while (masks / name).exists():
                    name = f"brush-{job['id']}-alt-{next(alternates)}{Path(name).suffix}"
                return name

            try:
                masks.mkdir(parents=True, mode=0o700)
                for i, view in enumerate(spec["frames"], 1):
                    for name in view["images"]:
                        link_media(images / name, output / name)
                    if i != frame:
                        for j, name in enumerate(view.get("masks", ())):
                            if name not in inherited:
                                inherited[name] = available(name)
                                link_media(images / "masks" / name, masks / inherited[name])
                            view["masks"][j] = inherited[name]
                w = spec["width"]
                names = []
                for j in range(len(spec["sensors"])):
                    name = available(f"brush-{job['id']}-{frame}-{j}.png")
                    start = w*j
                    rows = (pixels[x:x+w] for x in range(start, len(pixels), self.width))
                    with (masks / name).open("xb") as stream:
                        stream.write(png(w, self.height, rows))
                    names.append(name)
                spec["frames"][frame - 1]["masks"] = names
                write_json(target / "rig.json", spec)
                revision = self._revision(job)
                self._checked_source(source)
                self._finish(job, "done", "Mask saved", **revision)
                return job["id"]
            except Exception as error:
                self._finish(job, "failed", str(error))
                raise

    def _finish(self, job, status, stage, **result):
        with self.lock:
            if self.stop.is_set():
                status, stage, result = "cancelled", "Cancelled", {}
            job.update(status=status, stage=stage, elapsed=round(time.monotonic()-self.started, 2), **result)
            try:
                self._save()
            except BaseException:
                for key in result:
                    job.pop(key, None)
                job.update(status="failed", stage="Could not save job")
                raise

    def _work(self, job):
        try:
            self._execute(job)
        except Exception as error:
            self._finish(job, "failed", str(error))

    def _execute(self, job):
        settings = job["settings"]
        kind = settings["kind"]
        work = directory(self._path(job["id"]))
        spec, images = self._checked_source(settings["source"])
        spec = deepcopy(spec)
        if kind == "mask":
            write_json(work / "rig.json", spec)
            command = [sys.executable, MASK_TOOL, work / "rig.json", images, work / "masked", "--mode", settings["mode"]]
            if settings["padding"] is not None:
                command += ["--padding", str(settings["padding"])]
            self._process(job, command, "Masking")
            self._finish(job, "done", "Masks ready", **self._revision(job))
            return
        spec = solver_input(spec, settings["detector"], frame_count=self.count)
        write_json(work / "rig.json", spec)
        directory(self.cache, create=True)
        flags = ["--window", str(settings["window"]), "--cache", self.cache]
        if settings["backend"] != "auto":
            flags += ["--backend", settings["backend"]]
        command = [self.binary, kind, work / "rig.json", images, work / "output", *flags]
        frames = self.count
        if kind == "repair":
            k = settings["overlap"]
            command += ["--overlap", str(k)]
            frames = settings["last"] - settings["first"] + 1 + k*2
            for side, group in (("left", spec["frames"][:settings["first"]-1]),
                                ("right", spec["frames"][settings["last"]:])):
                path = self._component(job, side, spec, images, group) if settings["reuse"] else None
                mode = "saved"
                if not path:
                    path = work / side
                    file = work / (side + ".json")
                    write_json(file, dict(spec, frames=group))
                    self._process(job, [self.binary, "rig", file, images, path, *flags],
                                  f"Build {side} section", len(group))
                    mode = "computed"
                with self.lock:
                    job["sides"][side] = mode
                command += ["--" + side, path]
        code = self._process(job, command, "Repair" if kind == "repair" else "Reconstruct", frames, kind == "rig")
        report = header(work / "output" / "run.json")
        require(same_frames(report["views"], spec["frames"]), "Published run differs from input")
        status = "partial" if code else "done"
        stage = "Check scale" if report.get("suspect_scale") else "Partial reconstruction" if code else "Complete"
        self._finish(job, status, stage, run=True, registered=report["registered"], backend=report.get("backend"))

    def _component(self, job, side, spec, images, frames):
        # A regenerated mask may have the same basename but different pixels.
        # Require the very same files before reusing a section.
        candidates = [(self._path(old["id"]) / side, old["settings"]["source"]) for old in reversed(self.jobs[:-1])
                      if old["sides"].get(side) == "computed"]
        if side in self.components:
            candidates.append((self.components[side], 0))
        for path, revision in candidates:
            if not (path / "run.json").is_file():
                continue
            report = header(directory(path) / "run.json")
            if not compatible(report, spec, frames):
                continue
            if revision != job["settings"]["source"]:
                _, previous = self.source(revision)
                if not all(os.path.samefile(images / "masks" / name, previous / "masks" / name)
                           for frame in frames for name in frame.get("masks", ())):
                    continue
            if all((path / f"view-{i}.jpg").is_file() and not (path / f"view-{i}.jpg").is_symlink()
                   for i in range(len(frames))):
                return path
        return None

    def _process(self, job, command, phase, frames=0, allow_partial=False):
        env = os.environ.copy()
        if frames:
            env["BLOOD_THREADS"] = str(job["settings"]["threads"])
        with self.lock:
            require(not self.stop.is_set(), "Cancelled")
            job.update(stage=phase, progress={})
            self.process = child = subprocess.Popen(command, stdin=subprocess.DEVNULL, env=env,
                                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                                   text=True, errors="replace", start_new_session=True)
        rays = 0
        try:
            filename = phase.lower().replace(" ", "-") + ".log"
            with child, (self._path(job["id"]) / filename).open("x", encoding="utf-8") as log:
                for raw in child.stdout:
                    log.write(raw)
                    line = raw.strip()
                    with self.lock:
                        progress = re.fullmatch(r"Progress (\w+) (\d+)/(\d+)", line)
                        masking = re.fullmatch(r"Masking (\d+)/(\d+)", line)
                        if progress:
                            job["stage"] = phase + " · " + progress[1]
                            job["progress"][progress[1]] = [int(progress[2]), int(progress[3])]
                        elif masking:
                            job["progress"]["masking"] = [int(masking[1]), int(masking[2])]
                        elif frames and re.search(r"\d+ calibrated rays$", line):
                            rays += 1
                            if "prepare" not in job["progress"]:
                                job["stage"] = phase + " · features"
                                job["progress"]["features"] = [rays, frames]
                        elif line:
                            job["log"] = [*job["log"][-11:], line[:1000]]
            require(not self.stop.is_set(), "Cancelled")
            if child.returncode and not (allow_partial and child.returncode == 3 and
                                         (Path(command[4]) / "run.json").is_file()):
                raise ValueError(f"{phase} failed (exit {child.returncode})")
            return child.returncode
        finally:
            with self.lock:
                self.process = None

    def cancel(self, number):
        with self.lock:
            require(self._job(number)["status"] == "running", "Job is no longer active")
            self.stop.set()
            process = self.process
            if process:
                def stop_group(sig):
                    # A helper may still own the output pipe after its parent
                    # exits. Stop that group only while this exact job owns it.
                    with self.lock:
                        if self.process is process:
                            try:
                                os.killpg(process.pid, sig)
                            except ProcessLookupError:
                                pass
                stop_group(signal.SIGTERM)
                timer = Timer(2, stop_group, (signal.SIGKILL,))
                timer.daemon = True
                timer.start()

    def close(self):
        with self.lock:
            self.closed = True
            if self.jobs and self.jobs[-1]["status"] == "running":
                self.cancel(self.jobs[-1]["id"])
        if self.worker:
            self.worker.join()
        os.close(self._fd)

"""Present one ordered frame set from a versioned project to the Studio job UI."""
from pathlib import Path
import tempfile
from threading import Event, RLock

from project import Project, available_devices, basename, bounded, directory, require
from workspace import Workspace, file_hash


class SpatialSession(Project):
    """Reuse the legacy job scheduler. Only committed revisions survive a session."""

    def __init__(self, args):
        self.store = Workspace(args.spec)
        self._fd = self.store.fd
        try:
            self.binary = args.binary.absolute()
            self.devices = available_devices(self.binary)
            self.backend, self.window = args.backend, args.window
            self.name = args.name or self.store.root.name
            self.lock, self.stop = RLock(), Event()
            self.closed = False
            self.worker = self.process = None
            self.modes, self.components = [], {}
            self.jobs, self.revisions = [], {}
            self._archive = None
            number = self.store.latest if args.revision is None else args.revision
            selected = self.store.revision(number)
            self.capture = self.store.capture(selected)
            self.images = Path(self.capture["images"])
            self.spec = self.capture["spec"]
            self.count = len(self.spec["frames"])
            self.height = self.spec["height"]
            self.width = self.spec["width"] * len(self.spec["sensors"])
            self.initial = False
            self.default_gap = self._gap()
            self._history(selected)
            directory(self.store.scratch, create=True)
            self.logs = tempfile.TemporaryDirectory(dir=self.store.scratch)
            self.root = Path(self.logs.name)
        except BaseException:
            self.store.close()
            raise

    def _history(self, selected):
        # Browser job numbers are session-local. Map each durable parent to
        # the mask selection used for that solution, including on branches.
        # Insertions and omissions each change the frame set. Only one
        # branch with that frame set can be browser source zero.
        base = selected
        while base["kind"] not in ("import", "insert", "omit"):
            base = self.store.revision(base["parent"])
        self.base = base["id"]
        self.initial = bool(base["solution"])
        inputs = {self.base: 0}
        runs = {self.base: 0 if self.initial else -1}
        for i in range(self.base + 1, self.store.latest + 1):
            rev = self.store.revision(i)
            if rev["kind"] in ("insert", "omit") or rev["parent"] not in inputs:
                continue
            require(rev["capture"] == selected["capture"], "Unexpected frame selection change")
            parent = inputs[rev["parent"]]
            number = len(self.jobs)+1
            job = dict(id=number, status="done", version=i, stage=f"Saved revision {i}",
                       log=[], progress={}, sides={})
            if rev["kind"] == "brush":
                job.update(revision=True, settings=dict(kind="brush", source=parent, frame=rev["frame"]))
                inputs[i] = number
                runs[i] = runs[rev["parent"]]
            else:
                job.update(run=True, backend=rev["backend"], registered=rev["registered"], reused=rev["reused"],
                           settings=dict(kind="rig", source=parent, **rev["settings"]))
                inputs[i] = parent
                runs[i] = number
            self.jobs.append(job)
        self.selection = inputs[selected["id"]]
        self.start_run = runs[selected["id"]]

    def _save(self):
        """Workspace publishes the edit or solve atomically. Pending jobs live in memory."""

    def state(self):
        return dict(super().state(), spatial=True, repair=False, selection=self.selection, startRun=self.start_run,
                    preview=self.count > 256)

    def _version(self, number, field):
        if number == 0:
            return self.base
        job = self._job(number)
        require(job.get(field), f"No such {field}")
        return job["version"]

    def source(self, number):
        with self.lock:
            bounded(number, 0, len(self.jobs), "Source")
            if number not in self.revisions:
                version = self._version(number, "revision")
                spec = self.store.spec(self.store.revision(version))
                for frame, row in zip(spec["frames"], self.capture["lenses"], strict=True):
                    # A JSON number can lose 64-bit timestamp precision in the browser.
                    frame["samples"] = [dict(sample, pts=str(sample["pts"]) if sample["pts"] is not None else None)
                                        for sample in row]
                self.revisions[number] = spec, self.images
            return self.revisions[number]

    def media(self, number, frame, lens, kind):
        spec, images = self.source(number)
        name = basename(spec["frames"][frame][kind][lens])
        if kind == "masks":
            path, key = self.store.masks / name, Path(name).stem
        else:
            path, key = images / name, self.capture["hashes"][name]
        require(file_hash(path) == key, "Image or mask changed on disk")
        return path

    def run(self, number):
        raise ValueError("Use the project's individual lens images")

    def archive(self, number):
        with self.lock:
            version = self._version(number, "run")
            if self._archive is None or self._archive[0] != version:
                self._archive = version, self.store.archive(version)
            return self._archive[1]

    def report(self, number):
        archive = self.archive(number)
        return dict(archive.header, point_count=archive.count, ground=archive.ground)

    def geometry(self, number, *, summary_only=False):
        archive = self.archive(number)
        if not summary_only and 256 < self.count <= 65535:
            try:
                from archive_view import display
            except ModuleNotFoundError as error:
                if error.name != "numpy":
                    raise
            else:
                return display(archive)
        return archive.buffers(summary_only=summary_only)

    def paint(self, source, frame, pixels):
        bounded(frame, 1, self.count, "Frame")
        require(len(pixels) == self.width*self.height, "Expected a full mask")
        w = self.spec["width"]
        updates = {i: b"".join(pixels[j:j+w] for j in range(w*i, len(pixels), self.width))
                   for i in range(len(self.spec["sensors"]))}
        with self.lock:
            job = self._begin(dict(kind="brush", source=source, frame=frame))
            try:
                rev = self.store.edit(self._version(source, "revision"), frame, updates)
                self.selection = job["id"]
                self._finish(job, "done", f"Saved revision {rev['id']}", revision=True, version=rev["id"])
            except Exception as exc:
                self._finish(job, "failed", str(exc))
                raise
            return job["id"]

    def start(self, settings):
        require(isinstance(settings, dict) and settings.get("kind") == "rig", "Choose Reconstruct all")
        return super().start(settings)

    def _execute(self, job):
        settings = job["settings"]
        parent = self._version(settings["source"], "revision")
        params = {k: settings[k] for k in ("window", "threads", "backend", "detector")}

        def execute(command):
            phase = "Reconstruct" if self.count <= 256 else Path(command[2]).stem
            status = self._process(job, command, phase, self.count, allow_partial=command[1] == "rig")
            with self.lock:
                require(not self.stop.is_set(), "Cancelled")
                job["stage"] = "Saving geometry"
            return status

        def commit(accept):
            with self.lock:
                require(not self.stop.is_set(), "Cancelled")
                rev = accept()
                self.selection = settings["source"]
                self.start_run = job["id"]
                self._finish(job, "done", f"Saved revision {rev['id']}", run=True, version=rev["id"],
                             registered=rev["registered"], backend=rev["backend"], reused=rev["reused"])

        self.store.solve(parent, self.binary, params, execute=execute, commit=commit)

    def close(self):
        try:
            super().close()
        finally:
            self.logs.cleanup()

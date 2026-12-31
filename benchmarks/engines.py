"""Adapt one ordered dual-Mei capture to three reconstruction CLIs."""

import hashlib
import json
from pathlib import Path
import re
import sqlite3

import numpy as np
from PIL import Image

if __package__:
    from .lenses import fit_camera
else:
    from lenses import fit_camera


def write_json(path, value):
    data = json.dumps(value, indent=2, allow_nan=False)
    with path.open("x") as out:
        out.write(data+"\n")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def basename(value):
    if not value or Path(value).name != value or value in (".", "..") or "\\" in value:
        raise ValueError("Expected a plain filename in the rig manifest")
    return value


def calibration_digest(spec):
    model = [spec[k] for k in ("width", "height", "sensors")]
    return hashlib.sha256(json.dumps(model, sort_keys=True, allow_nan=False).encode()).hexdigest()


def matches_calibration(spec, archived):
    if np.array_equal(archived, calibration_digest(spec)):
        return True
    # The X5 importers wrote integral lens limits as JSON integers and floats.
    # Try the other spelling only when the conversion is exact on every lens.
    sensors = []
    for sensor in spec["sensors"]:
        angle = sensor.get("max_angle_deg")
        if type(angle) not in (float, int) or not 0 < angle <= 180 or angle != int(angle):
            return False
        value = int(angle) if isinstance(angle, float) else float(angle)
        sensors.append(dict(sensor, max_angle_deg=value))
    return np.array_equal(archived, calibration_digest(dict(spec, sensors=sensors)))


class Fixture:
    def __init__(self, args, *, pair_schedule=None):
        self.root = args.output / "inputs"
        self.root.mkdir()
        self.images = args.images
        self.window = args.window
        self.matched = args.protocol == "matched"
        self.spec = json.loads(args.spec.read_bytes())
        self.all_frames = self.spec["frames"]
        self.n = args.count if args.count is not None else len(self.all_frames)-args.start
        frames = self.all_frames[args.start:args.start+self.n]
        sensors = self.spec["sensors"]
        if (not 3 <= self.n <= 256 or len(frames) != self.n or self.spec.get("layout", "separate") != "separate"
                or len(sensors) != 2 or any(s["model"] != "mei" for s in sensors)
                or self.spec.get("raw_tracks")):
            raise ValueError("Expected 3–256 ordered frames of two separate calibrated Mei lenses")
        self.spec["frames"] = frames
        source = dict(self.spec)
        # The matched protocol changes only the revisit policy. Keep other
        # settings, including adaptive detection, identical across Blood builds.
        if self.matched:
            self.spec["revisits"] = False
        self.masked = bool(frames[0].get("masks"))
        if (len({basename(f["name"]) for f in frames}) != self.n
                or len({name for f in frames for name in f["images"]}) != self.n*2):
            raise ValueError("Duplicate frame or image name")
        self.max_size = max(self.spec["width"], self.spec["height"])
        self.slots = {f"cam{s}/{i:08d}.png": 2*i+s for i in range(self.n) for s in range(2)}
        self.local = {(i, j) for i in range(self.n) for j in range(i+1, min(i+self.window+1, self.n))}
        self.files = {}
        external = any(e != "blood" for e in args.engines)
        for name, slot in self.slots.items():
            i, s = divmod(slot, 2)
            frame = frames[i]
            if len(frame["images"]) != 2 or len(frame.get("masks", [])) != 2*int(self.masked):
                raise ValueError("Supply both images and either all masks or none")
            self.add_file(self.images / basename(frame["images"][s]), False,
                          self.root / "images" / name if external else None)
            if self.masked:
                self.add_file(self.images / "masks" / basename(frame["masks"][s]), True,
                              self.root / "masks" / name if external else None)
                if "colmap" in args.engines:
                    # COLMAP appends the mask extension. Link only our private copy.
                    dst = self.root / "colmap-masks" / (name+".png")
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    dst.hardlink_to(self.root / "masks" / name)
        write_json(self.root / "rig.json", self.spec)
        ordered = [h for p, h in self.files.items() if self.root not in p.parents]
        self.fingerprint = hashlib.sha256(json.dumps(
            [source, ordered], sort_keys=True, allow_nan=False).encode()).hexdigest()
        self.fits = calibrate(self.spec, self.root, self.masked) if external else []
        if "colmap" in args.engines and self.matched:
            names = list(self.slots)
            rows = pair_schedule(self.n) if pair_schedule else (
                (2*a+s, 2*b+s) for a, b in sorted(self.local) for s in range(2))
            with (self.root / "pairs.txt").open("x") as f:
                for i, j in rows:
                    print(names[i], names[j], file=f)
        self.files.update({p: digest(p) for p in self.root.iterdir() if p.is_file()})

    def add_file(self, path, mask, copy):
        data = path.read_bytes()
        self.files[path] = hashlib.sha256(data).hexdigest()
        with Image.open(path) as image:
            if image.format != "PNG" or image.size != (self.spec["width"], self.spec["height"]):
                raise ValueError(f"Expected a native-size PNG for {path}")
            if mask:
                if image.mode != "L" or any(image.histogram()[1:255]):
                    raise ValueError(f"Expected a grayscale, binary 0/255 mask for {path}")
            else:
                image.verify()
        if copy:
            copy.parent.mkdir(parents=True, exist_ok=True)
            with copy.open("xb") as f:
                f.write(data)
            self.files[copy] = self.files[path]

    def verify(self):
        if any(digest(p) != expected for p, expected in self.files.items()):
            raise ValueError("Benchmark inputs changed during the comparison")

    def image_hashes(self):
        # The same bearing archive may score different mask revisions, but
        # it must always describe the same images and calibration.
        return np.array([[self.files[self.images / name] for name in frame["images"]]
                         for frame in self.spec["frames"]])

    def calibration_hash(self):
        return calibration_digest(self.spec)


def calibrate(spec, root, masked, *, dual_fisheye=False):
    """Write external camera manifests for calibrated X5 lenses."""
    from scipy.spatial.transform import Rotation

    sensors = spec["sensors"]
    r0 = np.reshape(sensors[0]["r"], (3, 3))
    cameras, lenses, members, fits = [], [], [], []
    for i, sensor in enumerate(sensors):
        k, fit = fit_camera(sensor, spec["width"], spec["height"])
        fits.append(fit)
        prefix = f"cam{i}"
        camera = dict(image_prefix=prefix+"/", camera_model_name="THIN_PRISM_FISHEYE", camera_params=k)
        if i == 0:
            camera["ref_sensor"] = True
        else:
            rel = np.reshape(sensor["r"], (3, 3)) @ r0.T
            camera["cam_from_rig_rotation"] = np.roll(Rotation.from_matrix(rel).as_quat(), 1).tolist()
            camera["cam_from_rig_translation"] = (sensor["t"] - rel @ sensors[0]["t"]).tolist()
        cameras.append(camera)
        lenses.append(dict(prefix=prefix, model="thin-prism-fisheye", params=k))
        # Spirula's axial rig starts at zero separation and estimates the
        # offset in the reconstruction gauge. Its scale is not metric.
        members.append(dict(prefix=prefix, rotation=camera.get("cam_from_rig_rotation", [1, 0, 0, 0]),
                            translation=[0., 0., 0.], fixed=i == 0, refine="axial" if i else "none"))
    write_json(root / "colmap.json", [dict(cameras=cameras)])
    manifest = dict(image_dir="images", cameras=lenses, rigs=[dict(members=members)],
                    sequences=[dict(members=["cam0", "cam1"])])
    if dual_fisheye:
        manifest["rigs"][0]["kind"] = "dual-fisheye"
    if masked:
        manifest["mask_dir"] = "masks"
    write_json(root / "spirula.json", manifest)
    return fits


def commands(variant, fixture, args, dest):
    engine, binary, backend = variant["engine"], variant["binary"], variant["backend"]
    src = fixture.root
    threads = args.threads
    if engine == "blood":
        cli = [binary, "rig", src / "rig.json", fixture.images, dest / "result", "--window", fixture.window]
        if backend:
            cli.extend(["--backend", backend])
        return [("rig", [*cli, *args.extra_arg])]
    if engine == "spirula":
        cli = [binary, "sfm", "auto", src / "images", "-o", dest / "result",
               "--manifest", src / "spirula.json", "--quality", "high",
               "--max-image-size", fixture.max_size, "--threads", threads, "--decode-threads", threads]
        if variant["video_option"]:
            cli.extend(["--data-type", "video"])
        cli.extend(["--masks", src / "masks"] if fixture.masked else ["--no-masks"])
        if fixture.matched:
            cli.extend(["--pairs", "sequential", "--overlap", fixture.window, "--no-loop-closure",
                        "--no-rig-pairs", "--no-final-principal-point", "--no-refine-extra-params",
                        "--no-final-extra-params"])
        elif variant["pairing"] == "sequential":
            cli.extend(["--pairs", "sequential"])
        return [("auto", cli)]

    sparse = dest / "result" / "sparse"
    sparse.mkdir(parents=True)
    masks = ["--ImageReader.mask_path", src / "colmap-masks"] if fixture.masked else []
    matching = (["matches_importer", "--match_list_path", src / "pairs.txt", "--match_type", "pairs"]
                if fixture.matched else ["sequential_matcher", "--SequentialMatching.num_threads", threads])
    stages = [
        ["feature_extractor", "--image_path", src / "images", *masks, "--ImageReader.single_camera_per_folder", 1,
         "--ImageReader.camera_model", "THIN_PRISM_FISHEYE", "--FeatureExtraction.max_image_size", fixture.max_size,
         "--FeatureExtraction.num_threads", threads, "--FeatureExtraction.use_gpu", 0],
        ["rig_configurator", "--rig_config_path", src / "colmap.json"],
        [*matching, "--FeatureMatching.use_gpu", 0, "--FeatureMatching.num_threads", threads,
         "--TwoViewGeometry.random_seed", 3571],
        ["mapper", "--image_path", src / "images", "--output_path", sparse, "--Mapper.num_threads", threads,
         "--Mapper.random_seed", 3571, "--Mapper.ba_use_gpu", 0, "--Mapper.ba_refine_focal_length", 0,
         "--Mapper.ba_refine_principal_point", 0, "--Mapper.ba_refine_extra_params", 0,
         "--Mapper.ba_refine_sensor_from_rig", int(variant["rig"] == "refine")],
    ]
    common = ["--database_path", dest / "database.db", "--default_random_seed", 3571, "--log_target", "stderr"]
    return [(s[0], [binary, *s, *common]) for s in stages]


def colmap_pairs(fixture, dest):
    import pycolmap

    with sqlite3.connect((dest / "database.db").as_uri()+"?mode=ro", uri=True) as db:
        slots = {i: fixture.slots[name] for i, name in db.execute("SELECT image_id, name FROM images")}
        if len(slots) != len(fixture.slots) or db.execute("SELECT count(*) FROM frames").fetchone()[0] != fixture.n:
            raise ValueError("COLMAP database contains a partial or incorrectly grouped rig")
        pairs = set()
        for (pid,) in db.execute("SELECT pair_id FROM matches UNION SELECT pair_id FROM two_view_geometries"):
            a, b = pycolmap.pair_id_to_image_pair(pid)
            pairs.add(tuple(sorted((slots[a], slots[b]))))
    if not pairs or (fixture.matched and pairs != {
            (2*a+s, 2*b+s) for a, b in fixture.local for s in range(2)}):
        raise ValueError("COLMAP pair list is empty or differs from the schedule")
    return {(a//2, b//2) for a, b in pairs if a//2 != b//2}, dict(sensor_pairs=len(pairs))


def spirula_pairs(fixture, dest):
    log = (dest / "auto.log").read_text(errors="replace")
    if fixture.masked and not re.search(rf"Masks(?: matched)?:\s*{2*fixture.n}/{2*fixture.n}\b", log):
        raise ValueError("Spirula did not confirm a mask for each lens image")
    found = re.search(r"Images:\s*(\d+)\s+Pairs:\s*(\d+)\s+Pairing:\s*([^\r\n]+)", log)
    if not found or int(found[1]) != 2*fixture.n:
        raise ValueError("Could not verify Spirula pairing")
    count, pairing = int(found[2]), found[3].strip()
    if not count or fixture.matched and (count != 2*len(fixture.local) or pairing != "sequential"):
        raise ValueError("Spirula pairing or pair count differs from the schedule")
    # Automatic selection does not expose a complete list of rejected attempts.
    # Never label a comparison using that policy as held-out.
    return (fixture.local if fixture.matched else set()), dict(sensor_pairs=count, pairing=pairing)

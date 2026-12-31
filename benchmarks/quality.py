"""Score all sparse models in the same camera, pixel, frame and angle conventions."""

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path

import numpy as np
from PIL import Image

if __package__:
    from . import room
    from .engines import matches_calibration
    from .geometry import check_bearings, pair_error, sensor_poses
    from .lenses import bearings, LensInversionError, mask_pixels
else:
    import room
    from engines import matches_calibration
    from geometry import check_bearings, pair_error, sensor_poses
    from lenses import bearings, LensInversionError, mask_pixels


@dataclass
class Cloud:
    # World-to-sensor rotations and world centers ordered by time, then lens.
    rotations: np.ndarray
    centers: np.ndarray
    cameras: list
    xyz: np.ndarray
    # Each row holds a point index, flattened lens-image index and local x, y.
    observations: np.ndarray


def blood_model(path, spec, window, backend):
    run = json.loads(path.read_bytes())
    frames, sensors = spec["frames"], spec["sensors"]
    count = len(sensors)
    if (run["model"] != "rig" or run["registered"] != len(frames) or run["suspect_scale"]
            or run["width"] != count*spec["width"] or run["height"] != spec["height"]
            or run["pair_window"] != window or run.get("cache_enabled") or run["raw_tracks"]):
        raise ValueError("Incomplete, cached, uncalibrated or mismatched Blood run")
    for view, frame in zip(run["views"], frames, strict=True):
        if not view["registered"] or any(view[k] != frame.get(k, []) for k in ("name", "images", "masks")):
            raise ValueError("Blood registration, image order or masks differ from the fixture")
    for actual, expected in zip(run["sensors"], sensors, strict=True):
        if any(actual[k] != v for k, v in expected.items()):
            raise ValueError("Blood calibration differs from the fixture")
    if backend is not None:
        if (run.get("backend_requested") != backend or run.get("backend") not in ("cpu", "metal", "vulkan")
                or (backend != "auto" and run["backend"] != backend)
                or (run["backend"] != "cpu" and not run.get("gpu_pairs", 0) > 0)
                or (backend in ("metal", "vulkan") and run.get("gpu_fallbacks", 0))):
            raise ValueError(f"Requested backend {backend} was not verified in the report")
    pairs = {tuple(sorted((p["a"], p["b"]))) for p in run["pairs"]}
    if any(not 0 <= a < b < len(frames) for a, b in pairs):
        raise ValueError("Invalid frame pair in Blood report")
    metadata = {k: v for k, v in run.items() if not isinstance(v, (dict, list))}
    rotations, centers = sensor_poses(run)
    points = run["points"]
    xyz = np.array([p["xyz"] for p in points])
    obs = np.empty((sum(len(p["obs"]) for p in points), 4))
    row = 0
    for j, p in enumerate(points):
        for o in p["obs"]:
            i, s = o["i"], o["sensor"]
            if not (0 <= i < len(frames) and 0 <= s < count):
                raise ValueError("Unknown lens image in Blood report")
            obs[row] = j, i*count+s, o["x"]-s*spec["width"], o["y"]
            row += 1
    # Preserve order and IEEE bits. A permutation or a single moved
    # observation matters when comparing deterministic matcher backends.
    geometry = hashlib.sha256()
    poses = np.array([view["r"] + view["t"] for view in run["views"]])
    for values in (poses, xyz, obs):
        geometry.update(np.asarray(values.shape, dtype="<u8"))
        geometry.update(np.ascontiguousarray(values, dtype="<f8"))
    metadata["geometry_sha256"] = geometry.hexdigest()
    return Cloud(np.array(rotations), np.array(centers), sensors, xyz, obs), pairs, metadata


def sparse_model(directory, spec, slots, *, component=None):
    """Use each exported image pose, including Spirula's refined extrinsics."""
    import pycolmap

    folders = [p for p in directory.iterdir() if p.is_dir() and p.name.isdecimal()
               and (component is None or p.name == str(component))]
    if len(folders) != 1:
        raise ValueError(f"Expected one sparse model, got {len(folders)}")
    model = pycolmap.Reconstruction(folders[0])
    count = len(spec["sensors"])
    if (model.num_reg_images() != len(slots) or model.num_images() != len(slots)
            or {i.name for i in model.images.values()} != slots.keys()):
        raise ValueError(f"Partial or mismatched model with {model.num_reg_images()}/{len(slots)} images")
    rotations, centers = np.empty((len(slots), 3, 3)), np.empty((len(slots), 3))
    cameras = [None] * count
    indices = {pid: j for j, pid in enumerate(model.points3D)}
    xyz = np.array([model.point3D(pid).xyz for pid in indices])
    obs = np.empty((model.compute_num_observations(), 4))
    row = 0
    for image in model.images.values():
        slot = slots[image.name]
        lens = slot % count
        cam = image.camera
        if (cam.width, cam.height, cam.model_name) != (spec["width"], spec["height"], "THIN_PRISM_FISHEYE"):
            raise ValueError("Exported camera model or dimensions differ from the fitted calibration")
        params = dict(model=cam.model_name, params=cam.params.tolist())
        if cameras[lens] not in (None, params):
            raise ValueError("Expected one calibration per lens")
        cameras[lens] = params
        pose = image.cam_from_world()
        rotations[slot] = pose.rotation.matrix()
        centers[slot] = -rotations[slot].T @ pose.translation
        for p in image.get_observation_points2D():
            obs[row] = indices[p.point3D_id], slot, *p.xy
            row += 1
    if row != len(obs):
        raise ValueError("Sparse tracks disagree with observation count")
    return Cloud(rotations, centers, cameras, xyz, obs)


def angle(a, b):
    return np.degrees(np.arctan2(np.linalg.norm(np.cross(a, b), axis=1), (a*b).sum(axis=1)))


def angular_errors(camera, pixels, predicted, *, penalize_invalid):
    """Preserve every observation in the denominator, including unprojectable rim pixels."""
    try:
        return angle(predicted, bearings(camera, pixels)), 0
    except LensInversionError:
        if not penalize_invalid:
            raise
    if len(pixels) == 1:
        return np.array([180.]), 1
    mid = len(pixels)//2
    left, n = angular_errors(camera, pixels[:mid], predicted[:mid], penalize_invalid=True)
    right, m = angular_errors(camera, pixels[mid:], predicted[mid:], penalize_invalid=True)
    return np.concatenate((left, right)), n+m


def score(cloud, spec, images, truth=None, *, feature_gray=False, penalize_invalid=False,
          support_report=None):
    xyz, obs, r, c = cloud.xyz, cloud.observations, cloud.rotations, cloud.centers
    n, count = len(spec["frames"]), len(cloud.cameras)
    w, h = spec["width"], spec["height"]
    if (not len(xyz) or not len(obs) or not all(np.isfinite(a).all() for a in (xyz, obs, r, c))
            or not np.allclose(r @ r.transpose(0, 2, 1), np.eye(3), atol=1e-6, rtol=0)
            or not np.all(np.linalg.det(r) > 0)):
        raise ValueError("Empty or nonfinite model or invalid pose")
    j, slots = obs[:, :2].astype(np.int64).T
    uv = obs[:, 2:]
    if (not np.array_equal(obs[:, :2], np.column_stack((j, slots))) or
            np.any((j < 0) | (j >= len(xyz)) | (slots < 0) | (slots >= n*count))):
        raise ValueError("Unknown point or image in observation")
    by_image = np.bincount(slots, minlength=n*count)
    # A valid rig pose can have one temporarily featureless lens. Do not
    # accept an unsupported time or a lens missing for the entire sequence.
    support_map = by_image.reshape(n, count) > 0
    if not support_map.any(axis=1).all() or not support_map.any(axis=0).all():
        raise ValueError("At least one rig frame or entire lens has no observations")
    if not ((uv >= 0) & (uv < [w, h])).all() or np.any(np.bincount(j, minlength=len(xyz)) < 2):
        raise ValueError("Out-of-bounds observations or unsupported sparse points")
    # Both external engines can assign several nearby features in a single
    # lens image to one landmark. Keep their residuals but count that image,
    # and then that time, just once when measuring support.
    images_per_point = np.unique(j*(n*count) + slots)
    times = np.unique(images_per_point//count)
    support = np.bincount(times//n, minlength=len(xyz))
    if not np.any(support >= 3):
        raise ValueError("No tracks span three distinct frames")

    errors = np.empty(len(obs))
    invalid = 0
    for lens, camera in enumerate(cloud.cameras):
        rows = np.flatnonzero(slots % count == lens)
        # Keep the working arrays of the iterative inverse projection bounded.
        for start in range(0, len(rows), 131072):
            block = rows[start:start+131072]
            index = slots[block]
            directions = xyz[j[block]] - c[index]
            if np.any(np.linalg.norm(directions, axis=1) < 1e-12):
                raise ValueError("Point coincides with its sensor center")
            predicted = np.einsum("ijk,ik->ij", r[index], directions)
            errors[block], bad = angular_errors(camera, uv[block], predicted,
                                                penalize_invalid=penalize_invalid)
            invalid += bad
    if not np.isfinite(errors).all():
        raise ValueError("Nonfinite angular residual")

    masked = np.zeros(len(obs), dtype=bool)
    if any(frame.get("masks") for frame in spec["frames"]):
        order = np.argsort(slots)
        start = 0
        for index, size in enumerate(by_image):
            i, lens = divmod(index, count)
            ids = order[start:start+size]
            start += size
            masks = spec["frames"][i].get("masks")
            if not masks:
                continue
            if len(masks) != count:
                raise ValueError("Expected one mask per lens on masked frames")
            path = images / "masks" / masks[lens]
            x, y = uv[ids].astype(int).T
            with Image.open(path) as mask:
                pixels = mask_pixels(mask, x, y)
                # Spirula can reserve 128 for training only, e.g. sky.
                masked[ids] = pixels <= 128 if feature_gray else pixels < 128

    first = np.full(len(xyz), n*count)
    last = np.full(len(xyz), -1)
    worst = np.zeros(len(xyz))
    np.minimum.at(first, j, slots)
    np.maximum.at(last, j, slots)
    np.maximum.at(worst, j, errors)
    spread = angle(xyz - c[first], xyz - c[last])
    x, y = (uv//32).astype(int).T
    cells = (slots*((h+31)//32)+y)*((w+31)//32)+x
    valid = support >= 3
    mask_hits = np.bincount(j[masked], minlength=len(xyz))
    median, p95 = np.percentile(errors[valid[j]], [50, 95]).tolist()
    strict = {}
    selections = {}
    for limit in (0.15, 0.30):
        keep = valid & (spread >= 2) & (spread <= 178) & (worst <= limit)
        selections[f"{limit:.2f}"] = keep
        strict[f"{limit:.2f}"] = dict(points=int(keep.sum()), cells=len(np.unique(cells[keep[j]])),
                                       unmasked=int((keep & (mask_hits == 0)).sum()),
                                       point_positions=int(support[keep & (mask_hits == 0)].sum()))
    result = dict(frames=n, registered=n, observed_lenses=int(support_map.sum()),
                extra_lens_observations=len(obs)-len(images_per_point),
                unsupported_lens_images=int((~support_map).sum()), points=len(xyz), obs=len(obs),
                masked=int(masked.sum()), one=int((support == 1).sum()), two=int((support == 2).sum()),
                tracks3=int(valid.sum()), tracks5=int((support >= 5).sum()), grid3=len(np.unique(cells[valid[j]])),
                median3_deg=median, p95_3_deg=p95, strict=strict)
    if support_report is not None:
        result["support_0.15"] = support_report(cloud, j, slots, cells, ~masked & (errors <= .15))
    if penalize_invalid:
        result["unprojectable_observations"] = invalid
    if truth:
        result["truth"] = truth.score(cloud, support, selections["0.15"])
    return result


class Truth:
    """Independent world-to-sensor rotations and sensor centers in meters."""

    def __init__(self, path, frames, start, count, *, source_frames=None):
        with np.load(path, allow_pickle=False) as source:
            images = source["images"]
            if not np.array_equal(images, [f["images"] for f in frames]):
                raise ValueError("Reference images or sensor order differ from the fixture")
            r, c = source["rotations"], source["centers_m"]
            self.box = source.get("room_half_extent_m")
            if "room_source" in source:
                room.check_recording(source_frames, source["room_source"].item(), frames)
            elif self.box is not None and np.array_equal(
                    images, [room.frame("loop", i, clock=True)["images"] for i in range(len(frames))]):
                raise ValueError("Regenerate clocked room truth with recording identity")
        if (r.shape != (*images.shape, 3, 3) or c.shape != (*images.shape, 3)
                or not np.isfinite(c).all() or not np.isfinite(r).all()
                or not np.allclose(r @ r.swapaxes(-1, -2), np.eye(3), atol=1e-6, rtol=0)
                or not np.allclose(np.linalg.det(r), 1, atol=1e-6, rtol=0)):
            raise ValueError("Invalid reference sensor poses")
        if self.box is not None and (self.box.shape != (3,) or not np.isfinite(self.box).all()
                                     or np.any(self.box <= 0)):
            raise ValueError("Expected three positive room half extents in meters")
        self.rotations = r[start:start+count].reshape(-1, 3, 3)
        self.centers = c[start:start+count].reshape(-1, 3)
        self.lenses = images.shape[1]

    def score(self, cloud, support, strict=None):
        # Fit a single orientation-preserving similarity to the centers.
        # Point positions and camera rotations never contribute to the fit.
        source, target = cloud.centers.mean(0), self.centers.mean(0)
        x = cloud.centers-source
        u, s, vt = np.linalg.svd(x.T @ (self.centers-target))
        if s[1] <= 1e-10*s[0]:
            raise ValueError("Collinear trajectory cannot determine reference orientation")
        signs = np.array([1., 1., np.linalg.det(u @ vt)])
        rotation = (u*signs) @ vt
        scale = (s @ signs)/(x*x).sum()
        residual = x @ rotation*scale + target - self.centers
        # Mean center at each time removes the offset between the lenses.
        drift = residual.reshape(-1, self.lenses, 3).mean(1)
        trace = np.sum((cloud.rotations @ rotation)*self.rotations, axis=(1, 2))
        angles = np.degrees(np.arccos(np.clip((trace-1)*.5, -1, 1)))
        result = dict(meters_per_unit=float(scale),
                      sensor_rmse_mm=float(1000*np.sqrt(np.mean(np.sum(residual**2, axis=1)))),
                      center_rmse_mm=float(1000*np.sqrt(np.mean(np.sum(drift**2, axis=1)))),
                      endpoint_error_mm=float(1000*np.linalg.norm(drift[-1]-drift[0])),
                      median_rotation_deg=float(np.median(angles)), p95_rotation_deg=float(np.percentile(angles, 95)))
        if self.box is not None:
            xyz = (cloud.xyz-source) @ rotation*scale + target
            excess = np.abs(xyz)-self.box
            distances = np.where(excess.max(1) <= 0, -excess.max(1), np.linalg.norm(np.maximum(excess, 0), axis=1))
            populations = {"surface2": support == 2, "surface3": support >= 3, "surface5": support >= 5}
            if strict is not None:
                populations["surface_strict"] = strict
            for key, selected in populations.items():
                d = distances[selected]
                result[key] = dict(points=len(d), within_1cm=int((d <= .01).sum()),
                                   within_10cm=int((d <= .1).sum()),
                                   median_cm=float(100*np.median(d)) if len(d) else None,
                                   p90_cm=float(100*np.percentile(d, 90)) if len(d) else None)
        return result


class PoseArchive:
    """Fixed, separately matched sensor rays. No solver sees this file."""

    def __init__(self, path, frames, start, count, *, fixture=None):
        self.binding = "filenames"
        with np.load(path, allow_pickle=False) as src:
            images = src["images"]
            if not np.array_equal(images, [f["images"] for f in frames]):
                raise ValueError("Bearing archive differs in images or sensor order")
            if "image_sha256" in src or "calibration_sha256" in src:
                if (not fixture or "image_sha256" not in src or "calibration_sha256" not in src
                        or not matches_calibration(fixture.spec, src["calibration_sha256"])
                        or not np.array_equal(src["image_sha256"][start:start+count], fixture.image_hashes())):
                    raise ValueError("Bearing archive differs in calibration or image contents")
                self.binding = "images_and_calibration"
            pairs, offsets = src["pairs"], src["offsets"]
            self.left, self.right = src["left"], src["right"]
        check_bearings(images, pairs, offsets, self.left, self.right)
        self.count = images.shape[1]
        self.pairs = pairs.astype(int) - start*self.count
        self.offsets = offsets.astype(int)
        self.gaps = np.abs(np.diff(self.pairs//self.count, axis=1)).ravel()
        self.selected = ((self.pairs >= 0) & (self.pairs < count*self.count)).all(axis=1)

    def evaluation_rows(self, excluded):
        # Exclude every lens combination for a frame pair used by ANY measured trial.
        rows = self.selected & (((self.gaps >= 7) & (self.gaps <= 12)) | (self.gaps >= 24))
        for i in np.flatnonzero(rows):
            a, b = self.pairs[i] // self.count
            if (min(a, b), max(a, b)) in excluded:
                rows[i] = False
        return np.flatnonzero(rows)

    def score(self, rotations, centers, excluded):
        # The same archive rows must be measurable in every model.
        errors = np.full(len(self.pairs), np.nan)
        for i in self.evaluation_rows(excluded):
            a, b = self.pairs[i]
            baseline = centers[b] - centers[a]
            if np.linalg.norm(baseline) < 1e-10:
                raise ValueError(f"Degenerate baseline for pose pair {i}")
            rows = slice(self.offsets[i], self.offsets[i+1])
            errors[i] = pair_error(self.left[rows] @ rotations[a], self.right[rows] @ rotations[b], baseline)
            if not np.isfinite(errors[i]):
                raise ValueError("Nonfinite pose score")
        result = {}
        gaps = self.gaps
        for key, group in (("short", (7 <= gaps) & (gaps <= 12)), ("long", gaps >= 24),
                           ("gap_24_127", (24 <= gaps) & (gaps < 128)), ("gap_128_plus", gaps >= 128)):
            group &= self.selected
            keep = group & np.isfinite(errors)
            median, p90 = np.percentile(errors[keep], [50, 90]).tolist() if keep.any() else (None, None)
            result[key] = dict(available=int(group.sum()), excluded=int((group & ~keep).sum()),
                               evaluated=int(keep.sum()), matches=int(np.diff(self.offsets)[keep].sum()),
                               median_deg=median, p90_deg=p90)
        if not result["short"]["evaluated"] + result["long"]["evaluated"]:
            raise ValueError("No remaining pose pairs in the selected frames and evaluation bands")
        return result

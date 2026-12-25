"""Optional CPU comparison on the same calibrated EPFL photos as Blood SfM."""
import argparse
import json
from pathlib import Path

import numpy as np
import pycolmap

import score


def score_model(model, dataset=score.DEFAULT):
    """Convert one COLMAP component to working pixels and score against every expected view."""
    source = score.manifest(dataset)
    k = source["calibration"]
    scale = source["working_scale"]
    intrinsics = [k[f] for f in ("fx", "fy", "cx", "cy")]
    run = {key: scale * value for key, value in k.items()}
    views = []
    indices = {}
    for image_id in sorted(model.reg_image_ids()):
        image = model.images[image_id]
        camera = image.camera
        if (camera.model_name != "PINHOLE" or camera.width != k["width"] or camera.height != k["height"]
                or not np.allclose(camera.params, intrinsics, rtol=0, atol=1e-8)):
            raise ValueError(f"Unexpected COLMAP calibration for {image.name}")
        pose = image.cam_from_world()
        indices[image_id] = len(views)
        views.append(dict(name=image.name, registered=True,
                          r=pose.rotation.matrix(), t=pose.translation))

    points = []
    for point in model.points3D.values():
        obs = []
        for element in point.track.elements:
            image = model.images[element.image_id]
            x, y = image.points2D[element.point2D_idx].xy
            obs.append(dict(i=indices[element.image_id], x=x * scale, y=y * scale))
        points.append(dict(xyz=point.xyz, obs=obs))
    run.update(views=views, points=points, pairs=[])
    return score.measure(run, score.references(dataset), dataset)


def compare(target, dataset=score.DEFAULT):
    target.mkdir(parents=True, exist_ok=False)
    database = target / "pairs.db"
    photos = score.local(dataset) / "images"
    source = score.manifest(dataset)
    k = source["calibration"]
    reader = pycolmap.ImageReaderOptions()
    reader.camera_model = "PINHOLE"
    reader.camera_params = ",".join(str(k[x]) for x in ("fx", "fy", "cx", "cy"))
    extract = pycolmap.FeatureExtractionOptions()
    extract.max_image_size = int(k["width"] * source["working_scale"])
    extract.num_threads = 1
    extract.use_gpu = False
    matching = pycolmap.FeatureMatchingOptions()
    matching.num_threads = 1
    matching.use_gpu = False
    opts = pycolmap.IncrementalPipelineOptions()
    opts.min_model_size = 2
    opts.ba_refine_focal_length = False
    opts.ba_refine_extra_params = False
    opts.ba_refine_principal_point = False
    opts.random_seed = 3571
    opts.num_threads = 1
    pycolmap.extract_features(database, photos, image_names=sorted(source["images"]),
                              camera_mode=pycolmap.CameraMode.SINGLE, reader_options=reader,
                              extraction_options=extract, device=pycolmap.Device.cpu)
    pycolmap.match_exhaustive(database, matching_options=matching, device=pycolmap.Device.cpu)
    models = pycolmap.incremental_mapping(database, photos, target, options=opts)
    if not models:
        raise ValueError("No model reconstructed")
    model = max(models.values(), key=lambda m: m.num_reg_images())
    names = sorted(model.images[i].name for i in model.reg_image_ids())
    return dict(version=pycolmap.__version__, images=names, **score_model(model, dataset))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New directory for the database and model")
    parser.add_argument("--dataset", choices=score.SCENES, default=score.DEFAULT, help="EPFL reference set")
    args = parser.parse_args()
    result = json.dumps(compare(args.output, args.dataset), indent=2, allow_nan=False)
    (args.output / "result.json").write_text(result + "\n")
    print(result)

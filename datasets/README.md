# EPFL reconstruction fixtures

Run `python3 datasets/fetch.py` from the repository root with curl available for the original five photos. Add a fixture name for a longer sequence or a separate scene.

| Fixture | EPFL sequence and views | Image directory |
| --- | --- | --- |
| [fountain-p11](fountain-p11.json) (default) | fountain-P11, 0003–0007 | `datasets/local/images` |
| [fountain-11](fountain-11.json) | fountain-P11, 0000–0010 | `datasets/local/fountain-11/images` |
| [herzjesu-8](herzjesu-8.json) | Herz-Jesu-P8, 0000–0007 | `datasets/local/herzjesu-8/images` |

Both fountain fixtures use the same 70 MB archive. The full sequence includes the original five photos, so use Herz-Jesu-P8 (about 51 MB) to evaluate generalization. The script verifies archive and PNG SHA-256 hashes against each manifest and refuses to overwrite changed files. Keep the photos and camera files in the ignored cache. This repository grants no redistribution rights for the [EPFL data](https://documents.epfl.ch/groups/c/cv/cvlab-unit/www/data/multiview/denseMVS.html).

For publications, use the exact sequence names in the table and cite C. Strecha, W. von Hansen, L. Van Gool, P. Fua and U. Thoennessen, *On Benchmarking Camera Calibration and Multi-View Stereo for High Resolution Imagery*, CVPR 2008.

## Solver inputs

Supply only the radially corrected PNGs and shared intrinsics. All three fixtures use 3072 × 2048 images and the same camera calibration. The working images are half the original width and height. Treat the EPFL principal point as corner-relative with the first pixel center at (0.5, 0.5), and scale both focal lengths and principal coordinates by 0.5. EPFL's page does not explicitly specify the half-pixel convention.

For example, with the [release CLI](../README.md#reproduce-the-five-photo-run) built and NumPy available, run the following in a fresh output directory. Substitute `herzjesu-8` for `fountain-11` to change scenes.

```sh
dataset=fountain-11
python3 datasets/fetch.py "$dataset"
bin/bsfm "datasets/$dataset.json" "datasets/local/$dataset/images" "runs/$dataset"
python3 tools/evaluate/score.py "runs/$dataset/run.json" --dataset "$dataset" -o "runs/$dataset/scores.json"
```

## Independent pose check

Omit `--dataset` to score the original five photos. Omit `-o` for stdout only. The command returns 0 when the [project targets](../docs/plan.md#get-a-result-we-can-check) pass, 1 for a missed target and 2 for invalid data or command options.

Only the evaluator reads the `reference/` directory beside each image directory. It transposes each stored camera rotation to obtain world-to-camera rotation, uses the stored center to derive translation and checks projections against EPFL's published matrices. It measures rotation and translation direction for each valid initial pair and every registered final pair. Camera centers receive one shared proper similarity alignment. The error is RMSE divided by the largest reference baseline. Missing cameras fail the check. The evaluator recounts tracks and independently reprojects the saved 3D points against the measured pixels. It rejects contradictory observations and inconsistent track counts.

## 360° inputs

- [AIST Living Lab 1](https://stella-cv.readthedocs.io/en/stable/simple_tutorial.html) is a RICOH THETA S indoor walk distributed with the stella_vslam examples. Run `python3 datasets/walk.py` with curl and FFmpeg installed. It checks the original archive hash, selects video indices 630–714 in steps of 12 at 1920 × 960 and writes an ordered manifest under `local/walk/`. No pose labels are used.
- The original [Bennetts BikeSocial X5 video sample](https://www.bennetts.co.uk/bikesocial/reviews/products/motorcycle-technology/insta360-x5-review-honest-unbiased-best) by John Milbank is a separate optional test. The [Phase 4 notes](../docs/phase-4.md) give the checksum and selected indices. Neither capture nor extracted frames are distributed with this repository. Keep both under the ignored `datasets/local/` and `runs/` directories. Refer to the publishers for terms.
- [Synthetic INSP walk](../tools/evaluate/insp.py) generates its own room textures and calibration. Its photos exercise JPEG geometry, metadata parsing and scene recovery. They do not establish compatibility with any specific camera firmware.

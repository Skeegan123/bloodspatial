"""Count landmark support restricted to identical rig exposures, images and masks."""
import argparse
import json
from pathlib import Path

from project_reader import Project, require


def selection(work, revision):
    cap = work.capture(revision)
    spec = work.spec(revision)
    model = [spec[k] for k in ("width", "height", "sensors")]
    keys = []
    for row, frame in zip(cap["lenses"], spec["frames"], strict=True):
        # The mask basenames in a project are content digests. Read the
        # effective revision so that edits participate in the comparison.
        samples = tuple((o["id"], o["pts"], tuple(o["time_base"] or ()), cap["hashes"][o["image"]])
                        for o in row)
        keys.append((samples, tuple(frame.get("masks", ()))))
    require(len(keys) == len(set(keys)), "Duplicated rig exposure")
    return model, keys


def density(project, original):
    model, keys = original
    with Project(project) as work:
        revision = work.revision(work.latest)
        camera, samples = selection(work, revision)
        require(model == camera, "Different camera calibration")
        archive = work.archive(work.latest)
        require(archive.header["registered"] == len(samples), "Incomplete trajectory")
    wanted = set(keys)
    keep = [sample in wanted for sample in samples]
    require([s for s in samples if s in wanted] == keys, "Original samples, pixels, masks or order changed")
    two = three = links = links3 = 0
    for positions in archive.positions():
        count = sum(keep[i] for i in positions)
        if count >= 2:
            two += 1
            links += count
        if count >= 3:
            three += 1
            links3 += count
    return dict(positions=len(samples), points=archive.count, tracks3=archive.header["tracks3"],
                original_positions=len(keys), original_tracks2plus=two, original_tracks3plus=three,
                original_observations2plus=links, original_observations3plus=links3,
                tracks3_per_position=archive.header["tracks3"]/len(samples),
                original_tracks3_per_position=three/len(keys), original_observations3_per_position=links3/len(keys))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("original", type=Path, help="Project defining the common selection, even if unsolved")
    parser.add_argument("projects", type=Path, nargs="+", help="Solved projects containing every common exposure")
    args = parser.parse_args()
    with Project(args.original) as work:
        common = selection(work, work.revision(work.latest))
    print(json.dumps([density(p, common) for p in args.projects], indent=2, allow_nan=False))


if __name__ == "__main__":
    main()

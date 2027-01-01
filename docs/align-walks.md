# Experimental multi-video reconstruction

Record the same distinctive area from several positions in both videos.
For an outdoor and an indoor walk, continue each walk through the entrance
so both see the doorway, nearby walls and the same fixed details. A single
glimpse or a row of identical doors may leave too little reliable overlap.

## One reconstruction per visit

Use a fresh output folder, separate from all source projects and photos.
Add one argument per recording, in order. A saved input must be a solved
single walk with its prepared photographs and masks available.

```sh
bsfm reconstruct first --outdoor outside.insv --video inside.insv
bsfm reconstruct second --project outside-walk/project --video showroom.insv --video upstairs.insv
```

Use `--video` for ordinary footage and `--outdoor` for
[sky exclusion during reconstruction](workflows.md#exclude-sky-from-one-reconstruction).
Each new video gets a separate `walk-N` folder. The recordings need compatible
X5 calibration and lens resolution. Add recordings from a single date in
the same command. A regular perspective drone camera requires a separate
calibrated workflow.

The first recording defines the world frame and scale. Each additional walk
must connect to the growing set through an automatic similarity fit with
independent checks. Studio transforms the camera poses into that frame and
holds them fixed while fitting shared landmarks. The original exposure
identities and clocks stay separate. The combined project stores copies of
the prepared images, so allow extra disk space. Look for `project`, `frames`
and `reconstruction.json` under the output folder. A failed join keeps the
individual solves for inspection or reuse with `--project`.

Combined projects support inspection and training. Their recording clocks
can repeat frame indices, so a single-walk solve or plan cannot rebuild
them. Apply corrections to the individual recordings, then run
`reconstruct` again into a fresh folder. Do not use a combined project as
a single saved walk or align it against one of its own recordings.

## Inspect the alignment of two individual walks

Put the reference first and choose a new private folder outside any saved
project and its photographs. No manual landmarks are needed.

```sh
bsfm align-walks "outside.insv" "inside.insv" "entrance"
```

Each video gets an independent [SLAM walk](slam.md), one at a time.
The projects are saved in `entrance/reference/project` and
`entrance/current/project`. Optional `--threads`, `--size`, `--step`,
`--backend`, `--decoder` and `--mask` settings apply to both new walks.
Defaults follow [the ordinary walk command](workflows.md#longer-x5-walks).
Keep both videos in place until comparison begins. Each walk must match
the recording fingerprint checked at startup. The command pins each solved
revision by number and SHA-256. Later edits can append revisions, but a
replacement at the same number stops the comparison.

To reuse an earlier solve, pass the directory containing `project.json`.
Only the new video is solved.

```sh
bsfm align-walks "earlier walk/project" "inside.insv" "new visit"
```

The earlier project needs its saved images and masks. The original reference
video can be offline. If possible use the earlier lens resolution for the
new video. The command saves the latest reference revision number and hash
before solving and leaves the project unchanged. If another project replaces
that revision, comparison stops before writing the cloud or report.
If edits are pending, find a solved revision with
`bsfm spatial history "earlier walk/project"` and add
`--reference-revision N` to select it explicitly.

On success, open `aligned.ply` in a point cloud viewer to inspect the alignment
in reference scene units. Reference points have `visit` 0 and current points
have `visit` 1. The command saves the comparison report as
`alignment.json` and prints it to stdout. Keep the projects and reports
private. See [Compare two visits](compare-visits.md) for the checks and
how to interpret the transform. Confirm matched details in both projects.
An identical landing on a different floor can look convincing.

## Recover a completed walk

If the second solve fails, reuse the first project as the reference in a
new folder. If comparison fails, both solved projects remain available.
Check the diagnostic before retrying. To repeat only the comparison, use
the current project first. Substitute the printed reference and current
revision numbers for `4` and `2` below and use fresh output filenames.
Copy both hash options from the printed retry command so the comparison
uses exactly the original solutions. In the example, set `REFERENCE_HASH`
and `CURRENT_HASH` to those revision hashes.

```sh
bsfm spatial compare-visits "entrance/current/project" "entrance/reference/project" --auto --cloud "entrance/retry.ply" --reference-revision 4 --revision 2 \
  --reference-sha256 "$REFERENCE_HASH" --current-sha256 "$CURRENT_HASH" > "entrance/retry.json"
```

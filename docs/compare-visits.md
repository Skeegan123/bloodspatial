# Compare two visits to a site

Use `bsfm spatial compare-visits` to align two solved [projects](project-storage.md).
Both projects and their revision histories stay intact. The first argument is
the **current** walk. The second is the **reference** whose axes and units you
want to keep. Neither walk needs to start at a particular frame.

## Try automatic alignment

For outdoor and indoor videos, carry the camera through the doorway on both
walks. Include several steps on each side. Aim for fixed details at different
heights and depths, such as the corner of a stair, a window frame and a
column. A single shared camera position or a featureless threshold gives
little evidence. For repeat visits, include another shared area farther along
the route so you can check for drift.

Use a new private output directory outside both projects. The original video
can be offline. The saved lens images and any masks must be available.

~~~sh
bin/bsfm spatial compare-visits "$current" "$earlier" --auto --cloud "$out/aligned.ply" > "$out/report.json"
~~~

Omit `--cloud` for the JSON report alone. By default each project must have
a solved latest revision. To use another, add `--revision N` for the current
project or `--reference-revision N` for the reference. Use
`bsfm spatial history PROJECT` to find the numbers.

1. The matcher looks at up to 48 rig positions per walk, including both ends
   and samples along the route. It reads up to 1,024 Strict observations per
   lens and position. It checks the saved photograph and mask hashes for the
   sampled images. Use prepared images with one or two lenses, each side
   40–4,096 pixels. Similar resolutions and lighting help.
2. The matcher ranks landmark pairs by the sum of their best two scores,
   or their only score for a single match. Each pair gets one vote. The
   matcher holds out one pair per complete group of three before fitting
   a rotation, translation and uniform scale.
3. The initial tolerance is 2% of the lower quartile of distances between
   candidate reference controls. After each fit, the matcher recalculates
   the tolerance from the supporting controls and refits only if it shrinks.
   If the tolerance still needs to shrink after eight rounds, alignment
   fails. Held-out checks cannot change the fit or tolerance. At least six
   controls and three separated checks must agree. Each group must span a
   patch and retain at least a third of its candidates.
4. A competing placement can veto the result, even if its distinguishing
   matches were held out. Repeated floors and corridors, construction
   changes, limited overlap or drift can prevent alignment. On refusal,
   inspect the two projects and try manual landmarks below. No cloud is
   written for a refused alignment.

Read the `automatic` section alongside the errors. Of `distinct_pairs`, up to
512 become `candidates`. Compare `controls` with `candidates - held_out` and
`checks` with `held_out`. The RMS errors cover accepted pairs only. The two
`*_positions` counts and `*_span` distances describe the supporting camera
positions. All qualifying observations of accepted pairs count toward
the spans. Each walk needs a span greater than twice the tolerance in
reference units.

Up to 512 more pairs (`extra_pairs_tested`) can reveal competing placements.
`rival` counts conflicting matches for the strongest alternative examined.
Four clear conflicts can veto a much larger fit. Two or three can also
expose a second rotation. In that case, the alternative needs at least six
supporting pairs and at least one seventh as many pairs as the winning
fit has controls. For a marginal group of four or fewer conflicts, the
matcher tests whether the other supporting pairs can predict each match
when it is left out.

For competing placements, stderr reports the **first stable veto**. Its
supporters stayed the same after refitting, but they can come from several
areas. The search stops there, so a stronger rival may exist. If none
stabilizes, the first unresolved veto reports a refit limit or degenerate
geometry. Four clear conflicts suffice even if leaving out one point puts
the others on a line.

Support counts include all sampled pairs within tolerance, even extra pairs
and nearby checks. Each rival pair falls into one group.

- **Shared** pairs also fit the leading placement.
- **Conflicts** have predictions more than twice the tolerance apart.
- **Unshared near-boundary** pairs fit only the rival, but its prediction
  is within twice the tolerance of the leading prediction.

The two maximum gaps compare predictions at conflicting pairs and at the
leading fit's separated checks, respectively, in reference scene units.
The rival can use those checks during fitting. Noise alone can trigger a
veto, so it cannot confirm another room. Use `--template` to fit distinctive
landmarks across the overlap and reserve checks near both ends for drift.

When `rival_limit` is true, the matcher sampled combinations of two rejected
pairs and one supporting pair to look for a second rotation about a shared
edge. The command refuses alignment if the separate search of triples of
rejected pairs exceeds its budget. Even an uncapped search can miss rivals
because the initial matching and fitting are sampled.

**Check the place before relying on the result.** A similar floor can be the
only strong match. Inspect several `check` pairs from the report in Studio or
with `bsfm spatial track PROJECT INDEX --revision N` on both projects. Verify
the same physical details. Good overlap at an entrance says little about
drift far from it.

## Review competing placements

To find a few landmarks to inspect after an ambiguous match, request a new
private file outside both projects. The command never replaces a file.

~~~sh
bin/bsfm spatial compare-visits "$current" "$earlier" --auto --review-ambiguity "$out/review.json"
~~~

Only a competing placement reported on stderr produces a review. Alignment
still fails with a nonzero exit, empty stdout and no cloud. A successful
alignment returns its usual report. Success, other refusals and malformed
inputs leave the review path untouched.

**Every pair is unverified. Neither placement was accepted.** The version 1
file contains a `warning`, both revision numbers and SHA-256 digests, and
the template's `points` array. Each row has a unique `name`, an empty
`role` and zero-based Strict landmark IDs in `current` and `reference`.
The names identify two groups from the same trial as the diagnostic.

- `leader-1` through `leader-8` fit the leading placement only.
- `rival-1` through `rival-8` fit the rival and count as conflicts.
  Shared and near-boundary rival pairs are excluded.

Either group can be shorter or absent. Each starts with its highest-ranked
match, then favors points far from earlier selections in both visits.
The file contains no transform, photos or project paths. Keep the IDs private.

The top-level number `review_tolerance` records the exact positive, finite
distance threshold used to select both groups in that trial, in reference
scene units. The draft keeps `max_error` at zero. `--points` rejects the draft.

Each group was preselected for agreement with its own placement. A check
drawn from that group can pass even on the wrong floor. Widening the
tolerance can also make a mixture of the two groups appear to fit.

Inspect each candidate in both pinned revisions as described below. Copy
only verified pairs into a fresh `--template` with the same revision pins.
Assign roles and set `max_error` for the accuracy you need. Before relying
on a placement, add at least one independent `check` from **outside both
groups**. Pick a distinctive landmark you can identify in both visits
where the two placements would disagree.

## Choose landmarks manually

Use this mode to identify stable landmarks yourself or measure differences at
named points. It needs only the projects and a points file for the calculation.

On both visits, photograph permanent, distinctive corners from several
positions. Spread them across the building. Pick three or more well-separated
points for the fit, away from a single straight line. Reserve at least one
other stable point for a check, preferably at the far end of the walk.
A row of identical doorways can give a consistent but wrong alignment.
Use an independently recognizable feature for each check.

In [Studio](../apps/studio/README.md#inspect-and-edit), open each solved
revision, choose **Low error in 3+ views** (Strict), press **P** and pick
a landmark. Follow its observations through several photos to confirm the same physical detail
in both projects. Record the zero-based **Point** number from each card.
The two projects assign their own point IDs. Ignore thousands separators.
You can also inspect an ID with `bsfm spatial track PROJECT INDEX --revision N`.

## Pin the two solutions

Use a fresh private output directory. Put the newer project first and the
earlier reference second. The template uses the latest revision of each
project. If a mask edit is pending, select a solved revision explicitly
with `--revision N` for the current visit or `--reference-revision N` for
the reference. Find the revision numbers with `bsfm spatial history PROJECT`.
All modes reject two copies of the same saved solution and solutions
flagged for unreliable scale. Distinct solutions can still cover the same
recording. Confirm the dates from your own capture records.

~~~sh
bin/bsfm spatial compare-visits "$current" "$earlier" --template > "$out/points.json"
~~~

Keep both revision numbers and digests in the template. Set `max_error`
to a positive tolerance in the earlier project's scene units. The initial
zero requires you to choose a tolerance. Replace the empty `points` array
with your pairs, using this format and your own names and IDs.

~~~json
[
  {"name":"west column", "role":"fit",     "current":42,  "reference":17},
  {"name":"ramp edge",   "role":"fit",     "current":358, "reference":74},
  {"name":"lintel",     "role":"fit",     "current":103, "reference":301},
  {"name":"far stair",  "role":"check",   "current":816, "reference":521},
  {"name":"gate edge",  "role":"measure", "current":642, "reference":95}
]
~~~

Use 4–256 pairs and a file up to 1 MiB. Each name and each point ID
within its own project must be unique. A Strict point needs at least
three rig positions, at most 0.15° angular error at every observation,
and 2–178° parallax between the first and last observations.
Space fit and check points farther apart than the tolerance in both
visits after scaling. In each visit, find the two fit points farthest
apart. Another fit point must lie more than twice the tolerance away
from the line through them. A row of points down a narrow hallway can
otherwise allow a rotated alignment to pass. Reserve extra checks away
from the hallway and at the far end of the building to expose drift.

~~~sh
bin/bsfm spatial compare-visits "$current" "$earlier" --points "$out/points.json"
~~~

## Read the result

- Only `fit` pairs determine the transform. Every `fit` and `check` pair
  must agree within `max_error`. Failure returns a nonzero exit and withholds
  the transform. Check point identity and local geometry before retrying.
  Reopening the comparison after another edit still uses the pinned revisions.
- `reference_from_current` maps a point into the earlier reconstruction as
  `scale * R * current + t`. The nine entries of `r` are row-major. Translation
  and all distances are in the reference project's raw scene units, with no
  floor alignment. The report separates `fit_rms` and `check_rms`.
- Each `delta` is the transformed current position minus the earlier position.
  Its length is `distance`. Optional `measure` pairs stay out of both fitting
  and validation. A large difference can come from movement, drift or
  picking different details. Compare it with independent check errors.
  [Scene scale](slam.md#interpret-solved-distances) can be arbitrary.
  These results alone cannot establish physical dimensions or certify changes.

With `--auto` or `--points`, `--cloud NEW.ply` streams the full sparse clouds
in reference coordinates, including points outside the Strict filter. The
binary PLY stores XYZ and RGB, then a `visit` byte. Reference points come
first with value 0, followed by transformed current points with value 1.
It preserves the two reconstructions separately. There is no joint refinement,
point deduplication or automatic change detection.

Manual comparison without a cloud reads only the requested landmark blocks.
Use `bsfm spatial verify` separately to check a project. Keep point names,
clouds and reports private.

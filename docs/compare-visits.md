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
`bsfm spatial history PROJECT` to find the numbers. With `--auto`, pair
`--revision N` with `--current-sha256 HASH` or `--reference-revision N`
with `--reference-sha256 HASH` to require an exact revision. Each hash is
the lowercase `revision_sha256` from the corresponding walk result.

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
To veto the result, even an unresolved alternative needs two conflicting
matches more than twice the tolerance apart in both walks, using both
candidate scales for the current walk. Shared matches cannot supply this
separation for a cluster on one small detail.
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
geometry. A clear conflict fits the rival and lies more than three times
the tolerance from the leading prediction. Four suffice even if leaving
out one point puts the others on a line.

After eight refits, a still-changing rival can get up to four more if
it shares matches with the leading fit and has fewer than four clear
conflicts. If an extra refit leaves enough conflicting support to veto,
the shared count must increase to continue. The veto stands unless the
rival loses that conflicting support within the limit.
The matcher tries this for at most 16 distinct sets of supporting pairs
per comparison and reuses the result for identical sets.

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

**An isolated patch can block export.** Three matches can each miss the
alignment by more than three times the tolerance. If the average displacement
of the other two predicts each miss within one tolerance, the matcher checks
for a separate patch. It refuses alignment if the three form a resolved
triangle in both walks, no wider than the winning controls, and every
supporting match is more than that control span away in both walks.
Moved objects or repeated details can also cause this refusal. Check
permanent landmarks at both ends before drawing conclusions about drift.
More scattered or less isolated disagreements can go undetected.

## Inspect held-out pairs privately

Save the automatic JSON report as above. To compare actual photographs
side by side, use the same two projects in the same order and choose a
new HTML file outside both projects.

~~~sh
bin/bsfm spatial visit-checks "$current" "$earlier" "$out/report.json" "$out/checks.html"
~~~

Open the file offline. **Keep it private.** It embeds parts of the saved
photographs. The heading counts the pairs shown and how many of **all**
held-out pairs agreed. The first pair has the largest accepted check error. Each
subsequent pair is as far as possible from the nearest displayed point
in reference 3D coordinates, up to six pairs in total. Errors are distances
in reference scene units, which may have no physical scale.

Look inside each ring for the same corner, marking or other fixed detail.
Compare the surroundings too. Similar floors can agree at every sampled
point. Check further views in Studio or with `spatial track` if a crop is
ambiguous. This is a visual spot check and cannot establish survey accuracy.

The report identifies points, so the gallery chooses a visible observation
from each walk's matching sample with as much room around it as possible.
It may differ from the view that produced a match. Positions start at one,
points and lenses at zero. The 161 × 161 crops use recorded measurements
in each lens, with the first pixel centered at (0.5, 0.5). Black fills areas
outside the image, transparent pixels and exclusions from the pinned masks.
Later mask edits do not apply to earlier revisions.

Use the original automatic report (up to 1 MiB) and the same build for
both commands. The gallery checks the pinned solved revisions, replays
the fit and errors, and verifies saved photos and masks. It does not rerun
matching or authenticate who made a report. Use reports you trust. Missing
or changed inputs or an existing destination prevent publication.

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

## Review unverified candidates

If two entrances look alike, you can inspect disputed pairs before choosing
any controls. Use a candidate list or [create a pinned template](#pin-the-two-solutions)
with `compare-visits --template`. Keep numeric `version` 1, both projects'
`revision` and `revision_sha256` values and numeric `max_error` 0. Fill
`points` with 1–20 pairs, each with an empty `role`. For example, use
your own Strict point IDs in place of these values.

~~~json
[
  {"name":"Leading · west jamb", "role":"", "current":42, "reference":17},
  {"name":"Competing · east jamb", "role":"", "current":53, "reference":29}
]
~~~

~~~sh
bin/bsfm spatial visit-checks "$current" "$earlier" "$out/candidates.json" "$out/review.html" --candidates
~~~

**UNVERIFIED · NO ALIGNMENT.** The private offline gallery displays every
pair in file order. Names are labels supplied by the author. They do not
establish a ranking or a match. A top-level `warning` or `review_tolerance`
marks a [disputed draft](#check-a-disputed-placement). The command ignores
other extra top-level fields, fits no transform and assigns no roles.
Without `--candidates`, the command requires an automatic report and
refuses templates.

Use two distinct projects, a file up to 1 MiB, unique nonblank names and
distinct IDs within each visit. Manual picks can come from outside the
automatic sample. Each point needs a visible saved observation with the
same 14-pixel margin and mask checks as automatic matching. If any pair
cannot be shown, the list is too long or an input changes, the command
withholds the entire gallery. Choose a new file outside both projects.
Keep it private because it embeds photographs and the supplied names.

### Select verified pairs by number

Open the gallery offline. **Manually verify each pair you plan to use.**
Check that both rings mark the same permanent detail and that the surroundings
agree. Skip ambiguous pairs, even if their names suggest a match. Choose at
least three widely separated controls away from a single line. Reserve at
least one other recognizable detail as a check. If you cannot
verify enough pairs, stop and [choose landmarks manually](#choose-landmarks-manually).

Use the **Pair** numbers starting at 1. Each number can appear only once
across both lists. Replace these example numbers and the positive, finite
tolerance in the earlier visit's scene units with your own choices. For
a plain manual template, use the following command. For a disputed draft,
also supply [an independent landmark](#check-a-disputed-placement).

~~~sh
bin/bsfm spatial visit-checks "$current" "$earlier" "$out/candidates.json" "$out/points.json" \
  --candidates --reviewed "$out/review.html" --controls 1,3,4,5 --checks 2,8 --max-error 0.05
~~~

Keep the original gallery file. The command recreates it, including a digest
of the entire candidate file, and requires an exact match. If either file
changes or you switch builds and the gallery differs, generate a fresh gallery
and review the pairs again. For a plain template the command writes only
the selected pairs, their roles, the tolerance and the original revision
pins to a new private points file outside both projects. It computes no
alignment.

Run the manual comparison separately. A failed check can still reject the fit.

~~~sh
bin/bsfm spatial compare-visits "$current" "$earlier" --points "$out/points.json"
~~~

### Check a disputed placement

**Leader** and **Rival** describe competing ways to place the current walk
in the reference. The automatic matcher chose each example because it
agreed with its own placement. Using other pairs from that group as checks
can confirm the wrong room even with tiny errors.

Keep the original draft and gallery. In addition to the controls and checks,
[find a distinctive fixed landmark manually](#choose-landmarks-manually),
ideally far from the controls. Confirm the same physical detail in several
views of each pinned revision. Neither zero-based Strict point ID may appear
anywhere in its visit's column of the gallery. Pass the **current ID first**,
then the **reference ID**. These are point IDs, unlike the 1-based Pair numbers.

~~~sh
bin/bsfm spatial visit-checks "$current" "$earlier" "$out/candidates.json" "$out/points.json" \
  --candidates --reviewed "$out/review.html" --controls 1,3,4,5 --checks 2,8 \
  --independent "$current_id,$reference_id" --max-error "$tolerance"
bin/bsfm spatial compare-visits "$current" "$earlier" --points "$out/points.json"
~~~

Choose a positive finite tolerance in reference units. It cannot exceed the
gallery's original `review_tolerance` when present. Older drafts with only a
`warning` carry no numerical limit. If you cannot justify a tolerance or
identify an independent landmark, stop. Never loosen the tolerance to make
both groups fit.

The added point is a `check` and can veto the comparison. Unselected pairs
remain as `UNVERIFIED` rows with role `measure`. Inspect their distances in
the report even when the comparison passes. They neither influence the
fit nor veto it. Distinct IDs alone cannot prove you identified the right room.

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

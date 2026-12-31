# Compare two visits to a site

Use `bsfm spatial compare-visits` to check how two saved sparse reconstructions
line up and inspect a difference at a named point. The command reads specific
solved revisions of two [projects](project-storage.md). It leaves both intact.
It needs neither the original media nor a trained model to do the calculation.

## Choose landmarks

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
Both commands reject two copies of the same saved solution and solutions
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

Only the requested landmark blocks are read. Use `bsfm spatial verify`
separately to check an entire project. Keep point names and reports private.

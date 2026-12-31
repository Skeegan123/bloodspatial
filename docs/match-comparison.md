# Comparing camera connections

Run [match_compare.py](../benchmarks/match_compare.py) with NumPy and SciPy from the repository root. Use two reconstructions of the **same constant-rate dual-lens recording**. The command reads one solved Blood project revision and one Spirula model. It never imports poses into the solver. The new HTML file is self-contained and includes source frame numbers and counts. Keep it with the private run.

For a Spirula folder or zip whose `cam0/00042.jpg` and `cam1/00042.jpg` represent source frame 42, use

```sh
python3 benchmarks/match_compare.py "$PROJECT" "$SPIRULA" --source-ids \
  --html "$OUT/map.html" > "$OUT/pairs.json"
```

For prepared, zero-based sequential image names, replace `--source-ids` with `--spirula-order "$INPUTS/rig.json"`. That rig must list the exact input sequence given to Spirula, in ascending `frame-<source index>` order. Pass `--revision N` to use an earlier Blood solution. Both cameras must be registered for each included position. The reader uses only `sparse/0`. If Spirula produced additional components, report their sizes separately. It does not combine independently aligned fragments.

## Reading the map

- Both axes are source time. The diagonal follows adjacent frames. A return to the same space much later should appear away from it if the tools connected the visits. Select a point to read both counts for that source pair. A display cell shows the strongest pair in that cell. The table counts every qualifying pair once.
- **Spirula links** filters both maps by the lens indices of Spirula's positive direct records. Choose **Opposite lenses only** for pairs whose recorded inliers all cross sensor indices. This filter requires common timestamps. **No direct record** includes indirect links through other views.
- **Shared timestamps** requires both endpoints to be present in both solutions. Intermediate frames, calibration, image size, masks and motion inputs may still differ. Check the source identity and frame naming yourself. For a controlled comparison, verify the image and mask bytes separately.
- **Shared 3D points** counts distinct saved landmarks observed at both endpoints. A track through intermediate frames can connect positions with no direct match. The reader collapses observations from both lenses at each position before counting. This is the most comparable layer.
- **Shared · 3+ positions** excludes landmarks supported by just those two times. The third position can come from anywhere in that model, including outside the selected time band. The JSON fields `cloud3` and `return_overlap3` give the same summaries with this restriction.
- **Verified matches** shows saved evidence before final track filtering. Blood takes the highest verified count per rig pair over recorded attempts, including retries and rejected proposals. Later revisit refinement has different units. Those rows are excluded when there is no verification count. Older archives lack these counts. Spirula adds stored nonzero-configuration inlier counts across lens pairs. Totals are sensitive to each engine’s verification and deduplication rules. A missing record cannot tell us why a pair is absent.
- **Blood loop checks** report the fate of the two-visit constraint separately. Accepting it can correct the trajectory without merging the two groups of landmarks. The reported strict track count belongs to the joint check across groups, never to the individual proposal pair.
- JSON `at_least_20` counts pairs with at least 20 in the selected layer in half-open intervals starting at 0, 1, 5, 10 and 60 seconds. `max_seconds` uses the same threshold. `positive` and `max_count_60s` include weaker links. These are coverage diagnostics. Check trajectory errors and independent angular residuals before interpreting more links as an improvement.
- For strong pairs at least a minute apart, `positions_60s` counts distinct endpoints and `pairs_in_top_five_regions_60s` counts pairs in the five busiest regions combined. Compare the latter to the last bin of `at_least_20` to see how concentrated the evidence is.
- Select the 10 to 60 second band to isolate shorter returns. In JSON, `three_spanning_10s` and `three_spanning_60s` count distinct landmarks visible from at least three rig positions across at least that many seconds. A single long track can generate many pairs. Each of these totals counts it once across the full model, irrespective of the display filters.
- `two_each_side_10s` and `two_each_side_60s` count distinct landmarks with an actual gap between successive observations of at least that duration, seen at least twice before and twice after. Both tests count positions, so simultaneous lens mates cannot supply the second observation. This checks persistence across revisits without imposing either solver's geometric tolerances on the other.
- **Only one model meets the threshold** compares the same two source frames and requires both endpoints to be registered in both models. For different input schedules, check the common count first. Each region in the viewer corresponds to a pair of five-second intervals. The separate JSON statistic `five_second_intervals` counts individual intervals touched by either endpoint of a strong pair. One interval can contain many positions at the same physical location.

For captures with the same inputs, `three_common_positions` counts landmarks supported by at least three distinct timestamps after discarding every timestamp missing from either main model.

Select a mark in either map and choose a zoom window. Both maps follow the same two source times. The earlier exposure runs across the magnified view and the later one runs down. Use **Center on pair** to move the window or **Full walk** to restore both triangles. At full scale a display cell can cover several pairs and shows the strongest one. Counts in the table always cover the full filtered time range.

To revisit an exact example, open **Inspect source frames** and enter both source frame numbers. The map centers on the two exposures. The readout includes their shared landmarks, how many have a third rig position and any available verification counts, even if a map filter hides the pair.

The JSON field `return_overlap` compares pairs with at least 20 shared landmarks. `common_pairs` uses only exact source frames registered in both models. `all_interval_pairs` groups all qualifying pairs into five-second squares on the map. Hundreds of links between the same two short stretches count once. The time band is determined before grouping. Two models can cover the same square using different exposures. A shared square says nothing about whether either reconstruction placed the cameras correctly.

Where direct pair data exists, `spirula_only_with_blood_pair` counts how often a connection present only in Spirula's cloud has any corresponding pair record in Blood, including a rejected or unscored pair. The subset `spirula_only_with_20_blood_inliers` requires at least 20 verified matches. A missing record for an interval means no such direct pair was logged. It does not rule out screening by a thumbnail or a pose estimate.

`common_support` counts exact common-timestamp pairs at several minimum landmark counts. For each engine, `connected_against_other_20` counts how many of the other engine's strong pairs share at least one landmark in this one. A small gap at five landmarks and a large gap at fifty suggests a difference in the depth of support. Compare the same time band and threshold across engines.

`direct_support` counts saved pairs sharing at least 20 landmarks with and without a positive direct verification record. This uses the entire main model. For Spirula, `one_lens_pair` and `only_opposite_lenses` are overlapping subsets of the positive records. `direct_20` counts pairs with at least 20 verified inliers. `both_20` counts the subset that also shares at least 20 final landmarks. Direct matches may be filtered out later. Conversely, joining two tracks can produce several saved connections with no direct match between those specific views.

For common timestamps, `return_overlap` also groups Spirula's strong saved pairs by the lens indices in its positive direct records. The four `common_by_spirula_lens` groups are mutually exclusive. Read `both_20` here as the number of pairs where both saved models reach 20 shared landmarks. The denominator `spirula_20` counts only Spirula's strong pairs. This measures overlap with one engine's choices. It cannot tell us whether a proposed match was correct or which way the person was walking.

## Inspect a Blood project on its own

```sh
bin/bmap "$PROJECT" -o "$OUT/links.json" --html "$OUT/links.html"
```

Click a mark to see its exposures and jump to the support chart. The saved layers include every co-visible pair. The JSON keeps direct attempts in `pairs` and the rest in `other_shared` as [first position, second position, shared, shared with at least three positions]. Positions are zero-based in JSON and one-based in Studio. Red marks at minimum zero indicate a recorded zero. A blank cell may also be below the selected threshold.

When available, `track_blocks` groups comparisons by the four-position blocks containing each local track's middle observation. The fields are both block starts, candidate links, links in geometric consensus and proposals sent to fusion. Guided search can add proposals after consensus. Each count belongs to the group. None implies an edge between any two particular images. Group timing uses the block starts. For multiple clocks or unordered samples, the map uses positions and disables the gap filter.

### Inspect two Studio positions by lens

To check which lenses saw the same landmarks on two visits, use the one-based positions shown in Studio. For example, to compare positions 12 and 46 in the latest revision of a solved project, run

```sh
bin/bmap "$PROJECT" --pair 12 46 -o "$OUT/pair.json" --html "$OUT/pair.html"
```

The table above the map stays on that pair as you change filters or click other marks. Use `--revision N` to select a specific solution. Both positions must exist and differ. Either input order gives the same result, with the earlier position first.

The optional JSON object `selected_pair` gives Studio positions (`studio_a`, `studio_b`), zero-based positions (`a`, `b`) and original source frame IDs (`frame_a`, `frame_b`, or `null` when unavailable). Each row in `by_lens` uses the saved zero-based sensor IDs. On an X5, `lens_a: 0, lens_b: 1` and `lens_a: 1, lens_b: 0` are separate opposite-lens links. Single- and dual-lens reports include zero rows. On larger rigs, unlisted combinations among the `lens_count` lenses have zero support.

`shared_tracks` counts distinct final landmarks observed at both positions. `shared3` counts the subset seen at a third rig position anywhere in the solution. The same fields on `selected_pair` total the rows. Both are zero when no landmark connects the positions. A track can connect them through intermediate views. For direct verification before track filtering, check `verified_inliers` in matching `pairs` rows when recorded.

## Check geometric support

[walk_quality.py](../benchmarks/walk_quality.py) keeps the strict test on entire tracks. One weak observation can exclude a long track, and a walk that returns near its start can have almost no parallax between its first and last sightings. The additional `support_0.15` test keeps individual unmasked measurements with angular error at most 0.15°. A landmark needs three distinct surviving rig times and a pair of them with rays spanning 2° to 178°. `point_positions` counts a landmark only once per time. `cells` counts occupied 32 × 32 pixel cells per lens image. With a common clock, the pair histogram and repeated landmark counts use only those surviving times. The Spirula run needs `--check-returns` to supply that clock. Both tests describe how well the model fits its own measurements. Use [independent return and pose checks](phase-6b4-comparison.md) to evaluate the camera path.

For identical inputs, `--check-returns` also [transfers pixel observations](../benchmarks/return_fit.py) in both directions. `return_fit` starts with Spirula's points. `reverse_return_fit` starts with Blood's. Each source contributes up to one set of four pixels per landmark. The test takes the widest qualifying gap, with two observations no more than five seconds apart on each side. It keeps measurements within 42% of the image width from the center, away from the fisheye rim. All four must be unmasked and present in both models at the exact same source frames and lens indices. It verifies image and mask hashes before evaluating the pixels.

With camera poses and calibration fixed, each model fits a new point to those four measurements. A positive-depth point with every ray within 0.25° and sufficient parallax counts as a fit. `source_fit` defines the denominator for each direction. `both_fit` counts examples passing in both systems. `incompatible` requires a geometric bound ruling out a shared point for the other model. All other cases are `unresolved`. Different feature sets and calibrations make the two samples asymmetric. Neither direction establishes ground truth.

The `same_lens` and `opposite_lens` subtotals use the last observation before the gap and the first one after it. These are actual measurements on one saved landmark. They can differ from the lens combinations in the separate direct verification table.

## Predict a return from a local pair

[compare_walks.py](../benchmarks/compare_walks.py) with `--reference-pixels` also reports `reference_pixels.prediction`. This asks whether a point triangulated on one visit predicts a separate sighting. It uses the same masked, central reference pixels and common source times as the two-view check. A landmark needs three distinct positions. It can contribute even when fewer than 20 reference points connect a particular pair of images.

Keep the most central lens observation at each time. For each reference landmark, try its first two times as training measurements and the last as the test, then the reverse. The training pair must be less than 10 s apart. Its nearer member must be at least 10 s from the test. Prefer the longer eligible training interval, with the earlier pair winning ties. This selects one triple before considering any model's poses. Group the result by the gap to the test.

Each model estimates a point halfway between the closest points on its two training rays. Score the angle from the third camera to that estimate against the reserved pixel's bearing. Parallel rays, nonpositive depths and undefined predictions count as failures at 180°. The angle is sensitive to short baselines and pixel noise. The reference supplies the associations, never the 3D coordinates. Only this triangulation withholds a measurement. The reconstruction may have seen the images.

## Input formats

The reader supports the [COLMAP binary sparse model](https://colmap.github.io/format.html) and the pair table in [Spirula VKMT v5](https://github.com/harry7557558/spirula-studio/blob/3b01378/src/sfm/core/Matches.h#L141-L169). Use `--cloud-only` when `matches.bin` is absent or incompatible. The units here are rig pairs, which can combine several cells of an [image-level match matrix](https://github.com/harry7557558/spirula-studio/blob/3b01378/src/app/gui/MatchMatrix.cpp#L31-L38).

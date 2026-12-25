# Recovering rotated views on an X5 walkthrough

On the interior X5 walk, **11,557 pairs at least a minute apart shared 20 or more saved landmarks**, up from 7,449. The 90th percentile of angular error over long reference pairs fell from 0.288° to 0.116°. The same walk took 24 min 11 s from video. See the [independent comparison](phase-6b6-comparison.md) for the fixed trajectory and pixel checks.

A doorway seen on the way back can appear on the opposite lens, with the image axes turned through a large angle. Upright patch descriptors can then disagree even when both images contain the same corner. This phase uses the measured cameras to predict that rotation. The camera fit still requires multi-view evidence from both visits.

## Replay

Use the pinned [release build](../README.md#reproduce-the-five-photo-run), the [X5 setup](phase-6b3.md#run-from-the-recording), NumPy and SciPy. Set `VIDEO` to the original recording and `WALK` to a fresh private destination. Retain the project and prepared files together.

~~~sh
umask 077
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1 BLOOD_THREADS=8
python3 apps/cli/walk.py "$VIDEO" "$WALK" --binary bin/bsfm --threads 8 \
  --decoder videotoolbox --mask x5 --step 19 --loops --retries 8
python3 apps/cli/spatial.py verify "$WALK/project"
python3 apps/studio/match_map.py "$WALK/project" -o "$WALK/map.json" --html "$WALK/map.html"
~~~

The new search follows a successful visual-inertial fit on a multi-section walk. It cannot repair a route that already failed to register. With no independently supported return or a failed adjustment check, the solver keeps the prior trajectory. It rechecks earlier verified visits before allowing the new solution.

## Geometry and ownership

* **Retrieve twice.** [Index each local track](../apps/studio/track_graph.py) by its measured middle exposure and lens. Retain the original search. For a second search, rotate each pooled descriptor into a shared frame on its world ray. The horizontal axis comes from crossing the mean rig down direction with the ray. The first rig supplies a fallback down direction when the mean vanishes. Near the pole this convention is unstable, so the upright search remains useful. A pair found twice contributes only its higher confidence. Keep the [independent verification](phase-6b5.md#what-changed) across the two halves of each neighborhood.
* **Fit more independent measurements.** Keep up to three strong local tracks per bearing octant per rig position, capped at 100,000 overall, and up to 24 return tracks per position on average, capped at 65,000. An owner enters only one sampled track. Reserve every seventh eligible landmark within each population, including all its observations, for re-triangulation after the fit. The [joint solver](../apps/studio/graph_bundle.py) interpolates the correction at a coarse spacing first and then as finely as two exposures, with at most 1,024 intervals. Keep the earlier motion, scale, local error and held-out return checks.
* **Predict the turn of each patch.** For unit source and target rays `p` and `q` and source tangent `u`, the shortest rotation carries the tangent to `u − (u·q)(p+q)/(1+p·q)`. Measure the angle in the target image basis. [Rotate the two 4×4×8 histograms](../apps/studio/track_rotation.py) halfway toward one another, rounding the relative turn to 10°. Rotate all competing target descriptors by the same amount. Opposite rays with undefined transport provide no rotated score.
* **Check actual measurements.** The [guided search](../apps/studio/track_extension.py) tries the new orientation in nominated remote neighborhoods and on local two-view seeds with about 3° of parallax or more. It requires a detector within 0.24°, no convincing upright competitor, rotated cosine above 0.89 and squared distance below 70% of the runner-up. An upright claim retains precedence on both lenses. On the second pass the rotated descriptor comes from a retained local contributor near the middle of the fused track. Newly suggested corners cannot create their own appearance evidence.
* **Protect existing fits.** [Native fusion](../apps/cli/src/track_graph.blood) processes corroborated owner pairs before proposals based on spatial proximity and appearance alone. Every observation must still fit within 0.20° and the configured limit. For a spatial-only proposal, each existing track with three or more views also limits the combined error to the larger of 0.15° and its previous worst residual. This protects a precise fit while allowing the looser uncertainty of a two-view seed. The trailing spatial proposal count is checked against the edge file. No link can evict a conflicting observation.

The world-to-rig pose is `R,t`, with rig center `−Rᵀt`. Scale comes from the preceding inertial fit. The original Mei intrinsics, lens offsets and pixel centers are unchanged. Measurements on the second lens have one image width added to x. Rotation affects comparison of patch histograms only. Each fit uses the original measured rays. Neither the reference trajectory nor comparison software supplies any input to reconstruction.

### Why the inverse-depth anchor moves

A dense trial with fixed anchors made just one small accepted step. The same sample with translating anchors completed ten. For an inverse depth ρ, a fixed anchor A and a camera center C, the homogeneous direction contains the term ρ(A−C). Simultaneous changes in range and camera position produce a second-order term −Δρ ΔC. Even a common translation can make this term large for nearby landmarks.

Write a point as `X = A + (axis + T xy)/ρ`, with two tangent columns in T. When A moves by the first rig's displacement h, subtract `ρ Tᵀh` from the two tangent increments and add `ρ (axis·h) (xy, ρ)` to all three increments. Apply the nonnegative inverse-depth bound in these moving coordinates. This differential cancels a common translation without dividing by a finite axial displacement. A [known-geometry check](../apps/studio/test_graph_bundle.py) translates a near point and a point at infinity by more than the near point's range.

The first timed candidate tried a finite normalization by `1 − ρ (axis·h)` and backed off the **entire** step if any point approached or crossed zero. Thirty of 80,289 fitted landmarks blocked the first full step. The solve stalled after four accepted steps, before it reached the final robust loss width. Its internal checks passed. The 24 min 3 s run had 416,397 strict points but the independent long-range p90 rose to 0.840°. We rejected that candidate. Saved measurements reproduced all four steps and camera poses exactly. The corrected solver uses the differential above and requires an accepted step at the final loss width. An early stall now preserves the prior trajectory.

### Cost of a retry

An adaptive retry can reuse an unchanged section by digest. A changed section still needs a solve, but many of its image pairs are identical. [Cache eviction](../apps/studio/workspace.py) now gives compact files consistent with the native lens-link layout up to one eighth of the existing budget before filling by recency. Ambiguous feature-sized records stay in ordinary order. This is an eviction preference only. The native key and payload checks still decide each hit. Standalone project eviction, sample selection, retry rules and the total cache budget are unchanged.

## Development checks on saved sections

Recomputing the [6B.5](phase-6b5.md) graph from saved measurements reproduced the exact camera poses. The table counts independently corroborated **track links** before joint fitting. It groups by the two median exposure times. A direct image-pair match and a pair sharing 20 final landmarks are different measurements.

| Search | Supported neighborhoods | Verified links | ≥60 s | ≥60 s across lenses |
|---|---:|---:|---:|---:|
| Upright | 335 | 20,324 | 5,541 | 988 |
| Shared orientation | 648 | 52,416 | 11,527 | 5,073 |
| Both, one vote per owner | 719 | 60,498 | 13,347 | 5,249 |

On 177 evenly sampled target exposures, rotating eligible remote patches raised first-pass proposals from 31,907 to 38,475. A local two-view rescue added 1,229 nearby proposals and displaced 65 remote proposals under competition. With shuffled source appearance it added 11 nearby proposals. These counts precede the final geometric tests.

In a separate trial, applying the extra precision guard to **all** multiview merges retained 438,807 strict landmarks but left only 8,083 strong long pairs. Applying it just to spatial suggestions on the same fixed proposals and cameras retained 404,527 strict landmarks and 11,406 strong long pairs. This trial reused proposals from a different fit to isolate the merge rule. Only the fresh video run below measures the combined workflow.

## Acceptance and interpretation

Freeze the recording, build options, 1,024-pixel lenses, source clocks, step 19, masks, eight threads and CPU reconstruction. Use a new directory for each complete run. The [previous phase](phase-6b5.md) took 1,487.26 s including all retries. Aim for at most 1,666 s with a guardrail of 1,785 s, at most 16 GiB retained, and preferably less than 6 GiB driver and 3 GiB child peak RSS. Peak RSS values are separate high-water marks.

We set these goals for the interior development walk before experimenting.

* Keep at least 2,831 positions on the same source clocks, 20 local three-view tracks across every cut, 560,000 three-position landmarks, 382,849 strict landmarks and a three-position p95 of at most 0.19°. No masked or unprojectable observations and no false join on the doorway control.
* Count at least 17,300 pairs between 10 and 60 seconds apart and 8,200 pairs at least a minute apart sharing 20 or more saved landmarks. Also seek 2,350 long pairs with at least 50, 22,000 long returns observed twice on each side and no loss in recovery of the matched comparison's opposite-lens pairs.
* On common reference measurements, seek a short median at most 0.064°, medium p90 at most 0.21° and long median and p90 at most 0.078° and 0.24°. On the fixed 142 timestamps seek center RMS within 0.26% of the trajectory span, late RMS within 0.39%, worst center below 1.01% and p95 rotation within 0.65°. Agreement with another reconstruction cannot establish absolute accuracy.

### Timed run from the original video

Both runs started with 2,756 positions. The retry measured 76 more and omitted the same one unregistered exposure after a wide retry. A direct bridge across the omission was required. Source clocks, image hashes and effective mask keys matched across all three input revisions. Project verification passed for all four revisions. The final 2,831 poses reproduced the corrected ten-step pilot exactly.

| Measurement | 6B.5 | 6B.6 |
|---|---:|---:|
| Initial preparation | 445.98 s | 445.44 s |
| First solve round | 432.01 s | 428.86 s |
| Further extraction, masking and insertion | 18.42 s | 18.43 s |
| Retry through publication | 565.94 s | 533.87 s |
| Elapsed through save including selection and import | 1,485.90 s | 1,449.44 s |
| External wall time | 1,487.26 s | 1,451.31 s |
| Driver peak RSS | 4,828 MiB | 5,883 MiB |
| Largest child peak RSS | 2,335 MiB | 2,348 MiB |
| Retained including attempts and caches | 13.62 GiB | 13.62 GiB |
| Registered / measured | 2,831 / 2,832 | 2,831 / 2,832 |
| Landmarks / observations | 764,058 / 3,213,620 | 757,455 / 3,345,890 |
| At least three positions | 560,266 | 574,356 |
| At least five positions | 218,417 | 236,797 |
| Strict unmasked landmarks at 0.15° (at least three positions) | 382,849 | 411,937 |
| Minimum local support, gaps up to 12 steps | 63 | 69 |

The solver and Studio both count tracks seen at three or more positions with consecutive observations straddling each cut. The solver allows a gap of up to 12 steps in the saved sequence. Studio defaults to five. On the final walk both minima occurred at cut 689. Studio counted 58 tracks with its default and 69 with `--max-gap 12`. The total crossing counts without a gap limit agreed at every cut.

On the fixed set of 142 timestamps, center RMS on the 71 held-out positions fell from 0.270% to 0.224% of the reference span. In the separate pixel check on 193 common timestamps, short-range median angular error rose slightly from 0.0611° to 0.0623°. The long-range median improved from 0.0811° to 0.0676° across 34 eligible lens pairs. Triangulating from two nearby reference pixels and predicting a third at least a minute away placed 350 of 385 within one degree, up from 335. The matched Spirula model placed 360 within one degree. Stronger connectivity alone does not establish better geometry.

The number of directly verified pairs with at least 20 inliers and a gap of at least one minute stayed at 438. The gain came from connecting observations into longer tracks. Of 1,125 strong long-range pairs with positive direct matches only across opposite lenses in Spirula, Blood now shares at least 20 landmarks on 1,006, up from 534. These counts describe the [saved models](match-comparison.md), which can connect views indirectly.

The retry still reused 13 of 206 solve requests. Lens-match cache hits rose from 30,432 to 53,077 of 67,632 requests. The eight changed sections together took 68.25 s, down from 152.59 s. Connecting and extending tracks took 277.48 s, up from 214.10 s. Both costs are included in the retry. These are single timings. The fresh run took 35.95 s less overall while driver peak RSS rose about 22%. Disk usage rose by 5.66 MB before rounding.

The adjustment used 421,769 observations. It excluded 17 suspect tracks and held out 13,383 whole landmarks. Held-out return median and p95 improved from 0.144° and 0.698° to 0.104° and 0.261°. The corresponding local errors increased slightly, from 0.0590° and 0.1496° to 0.0594° and 0.1522°. These are internal before-and-after checks on the same landmarks, distinct from the independent trajectory and pixel scores.

Native fusion accepted 87,955 of 275,806 owner links. It rejected 147,946 on fit, with 25,157 conflicts, 8,600 redundant pairs and 6,148 missing owners. It accepted 470,446 of 833,283 additional measurements. Four individual lens images had no observation. The [comparison](phase-6b6-comparison.md) checks reliable support on the saved cloud, including the opposite-lens and long-range results.

### Regression controls

The five public Fountain photos registered with 13,425 landmarks, 41,102 observations and 0.08185 px median reprojection error. The [house replay](phase-6a.md#replay-the-storage-check) retained all 256 positions, 130,024 landmarks and 517,616 observations. After the single lens mask edit, both cached and fresh solves gave 130,020 landmarks and 517,587 observations. Verification after eviction passed. The synthetic 4,097-position control retained all 28 joins, 25 landmarks and 102,425 observations. Studio passed doorway repair, lookalike rejection, mask editing and reopening.

The controls exercise recovery, camera geometry and file handling. The larger search still requires validation on a different long route. This phase did not change the toolchain, test the exterior recording or run a GPU reconstruction.

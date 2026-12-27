# Milestones and earlier plans

[Phases 0–5](implementation.md) cover photo reconstruction, 360° cameras
and gap repair. Each report describes its own build. See the
[workflow guide](workflows.md) for current commands and the
[roadmap](../ROADMAP.md) for priorities.

| Topic | Where to look |
| --- | --- |
| Save and reopen a reconstruction | [Project storage](#6a--spatial-projects-and-storage) |
| Connect sections of a walk | [Scaling and retries](#6b--long-walks) · [Repeated visits](#6b4--connections-across-visits) · [Time and memory](#6b7--end-to-end-cost) |
| Inspect, repair or exchange a model | [Studio](#6c--studio) · [Recovery](#6d--recovery) · [Interoperability](#6e--interoperability) |
| Compare the native application with the Python reference | [Native migration](#6n--native-blood-workflows) |
| Train a scene or align separate captures | [BloodSplat](#7a--bloodsplat) · [Multiple visits](#8--multiple-visits) |

## 6A · Spatial projects and storage

The [shared CLI and Studio project](phase-6a.md) preserves exposure IDs
and clocks across insertions. A versioned manifest and separate arrays
track inputs, edits, algorithm versions, candidate solutions and outputs.
Indices stay local to a solve. Revisions share unchanged data, reference
originals and budget the cache. A custom container was deferred.

The [storage replay](phase-6a.md#replay-the-storage-check) reopened 256
positions with unchanged poses and all 130,024 original tracks. After a
single-lens mask edit, cached and fresh solves agreed exactly. Revisions
survived cache removal. The report measures scratch space, retained bytes
and edit cost for full solves with separate lens images.

## 6B · Long walks

The [first long-walk study](phase-6b.md) joined overlapping local solves
with sparse global constraints. Denser sampling of the short walk tested
import, reconstruction, reopening and export beyond 2,000 rig positions.
The study measured memory, registration, drift and continuity across joins
and retained the 256-position regression check. It scored SLAM-assisted
references separately and deferred a full COLMAP run.

### 6B.1 · Recovery after a stalled section

The [independent walk](phase-6b.md#independent-interior-evaluation) failed
with the short walk's settings. The [retry study](phase-6b1.md) removed
the 4,096-position ceiling and recovered all 6,293 positions with extra
exposures and verified bridges.

### 6B.2 · Fewer measurements and verified revisits

[Targeted sampling](phase-6b2.md) recovered the walk but missed both
drift goals on common timestamps. The match map showed weak cuts inside
sections and at joins. Multi-view checks compared distant returns with
a no-loop baseline.

### 6B.3 · Automatic X5 reconstruction

The [automatic run](phase-6b3.md) combined calibrated inertial and visual
measurements, recorded failed attempts and reused unchanged sections.
Checks covered support across omissions, held-out drift, local geometry
and [match connectivity](match-comparison.md).

### 6B.4 · Connections across visits

The [return search](phase-6b4.md) covered short detours and opposite-lens
views. The [Spirula comparison](phase-6b4-comparison.md) separated trajectory
agreement, saved landmark links, common-image coverage and retry cost.
The same settings failed on an exterior walk before the return stage.

### 6B.5 · Track coverage and long-range accuracy

[Joint refinement](phase-6b5.md) linked local tracks before the final
camera fit, checking returns independently for support and false joins.
The [matched comparison](phase-6b5-comparison.md) covered shared landmarks,
repeat observations, regional coverage and drift. Timing began with video.

### 6B.6 · Accuracy on repeat visits

[Rotated views across lenses](phase-6b6.md) spread observations across
the image for camera refinement. The [comparison](phase-6b6-comparison.md)
includes short- and long-gap angular errors, their tails and the cost of
unsuccessful work.

### 6B.7 · End-to-end cost

The [video-to-project benchmark](phase-6b7.md) held exposures, masks,
retries, detector ownership, poses and observation arrays fixed. Memory
measurements separated driver and child peaks from simultaneous sampling
during decoding and masking.

### 6B.8 · Camera refinement after fusion

A [second camera fit](phase-6b8.md) required independent visit checks and
repeat fusion with the same proposals. Changes in pixel error, trajectory
agreement, long tracks and local coverage were mixed on a second recording.

### 6B.9 · Start reconstruction during preparation

[Solving during decoding](phase-6b9.md) saved time with identical results.
The driver checked early requests against the imported capture. Timing
included early solves and retries.

### 6B.10 · Reduce peak memory during global refinement

[Prefetching one batch of detections](phase-6b10.md) overlapped recovery
with matching. Early array release reduced peak memory. Checks covered
cancellation cleanup and identical poses, measurements and track order
on both walks.

### 6B.11 · Strengthen revisits with measured pixels

[Bidirectional patch alignment](phase-6b11.md) rechecked unused matches
without moving cameras or existing measurements. Controls used altered
masks and a deliberately wrong rotation.

### 6B.12 · Choose a matcher and reuse prepared images

The [same build on Metal and CPU](phase-6b12.md) produced identical
geometry and measurements on complete walks. Repeat solves tested pixel
reuse, rejection of changed inputs, new bytes and time from video.

### 6B.13 · Measure returns from two reference views

The [two-view search](phase-6b13.md) checked unused corners on both lenses,
preserved previous measurements and timed the full runs. Predicting one
visit from another tested track quality. Fixed poses preclude a claim of
lower drift.

## 6C · Studio

[Studio](../apps/studio/README.md) displayed the trajectory and a sampled
cloud before loading the full solution in place. Checks covered responsiveness,
track and observation counts and a failed load on a long walk. Progress,
frames, quality, settings and logs had to stay accessible. Later goals
included recent projects, capture setup, disk usage, revision switching
time and access to a saved solution during a new run.

## 6D · Recovery

The original goal was to detect weak links, suggest extra frames and search
for revisits across disconnected sections. Proposed tests compared a real
gap with a clean solve and required rejection of false joins in repeated
rooms while preserving the previous solution. See the
[current repair guide](workflows.md#repair-a-gap-in-a-walk).

## 6E · Interoperability

The proposed COLMAP adapter would round-trip sparse models, verify poses,
projections and track links independently, report lens approximation errors
and test the exported model in Spirula.

## 6N · Native Blood workflows

The migration used the [6B.13 application](phase-6b13.md) and independent
Python workflows as references, with the same media, calibration, clocks,
edits and accepted solutions.

| Report | Acceptance criteria |
| --- | --- |
| [6N.1 · Project storage and CLI](phase-6n1.md) | Two-way compatibility, streamed observations, provenance, edits and insertions, prepared section solves, cache reuse and export |
| [6N.2 · Video and preparation](phase-6n2.md) | X5 clocks, calibration, inertial data and reuse of synchronized lens images and masks across local insertions |
| [6N.3 · Sparse solvers and global bundle adjustment](phase-6n3.md) | Residuals and camera updates on independent fixtures with known solutions, ill-conditioned systems and degenerate motion |
| [6N.4 · Long walks and repair](phase-6n4.md) | Accepted and rejected joins, revisit refinement, retries, inserted exposures, cache reuse, trajectory consistency and regional coverage |
| [6N.5 · Studio](phase-6n5.md) | Interaction, progress, settings, inspection, repair and recovery after interruption on small and long projects |
| [6N.6 · Native distribution](phase-6n6.md) | Complete workflows without Python, fixed quality thresholds, elapsed time including preparation and failures, memory, storage and shipped size |

The [complete walk comparison](phase-6n6.md#complete-x5-walks) preserved
track membership. Exact feature coordinates differed on both recordings,
including eleven interior differences above 10⁻⁶ px.

## 7A · BloodSplat

[BloodSplat](bloodsplat.md) fits anisotropic Gaussians to a saved rig
project. The first design included a Blood CPU reference, Metal training,
a bounded target cache and optional detail mode. Adaptive training splits
Gaussians where errors persist and recycles weak ones within a selected cap.
Changing the fixed-count default required coverage and detail checks on
more captures.

## 7B · Optimization

The [benchmark plan](../BENCHMARKS.md) separates reconstruction and training.
It compares rendered quality, elapsed time, peak memory, temporary storage
and output size, with a second capture to check changes to defaults.

## 8 · Multiple visits

The proposal covers alignment over time and additional sensor constraints.
Combining ground and drone imagery would require overlapping captures and
independent alignment checks.

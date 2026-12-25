# BloodSpatial roadmap

Open a capture once, inspect the reconstruction as it grows, fix a weak section and export the result. A project should keep the original measurements and every accepted edit available as the scene changes.

[Blood SfM and Studio](README.md) share versioned projects. Each X5 position has two synchronized lens images. The [performance checkpoint](docs/performance.md) and [repair results](docs/phase-5.md) are the baseline. See the [long-walk checkpoint](docs/phase-6b.md) and [recovery results](docs/phase-6b1.md) for what has been exercised beyond 256 positions.

## 6N · Native Blood workflows

This migration takes priority over SLAM and the later feature milestones. Keep [6B.13](docs/phase-6b13.md) available as the reference for the complete application. Check against the independent Python workflows at each boundary. Preserve the same media, calibration, source clocks, edits and accepted solutions. Review each stage before starting the next.

1. [**Project storage and CLI**](docs/phase-6n1.md). Read and write existing projects, stream observation blocks, verify provenance, edit and insert frames, solve prepared sections, reuse the cache and export. Check old and new readers in both directions.
2. [**Video and preparation**](docs/phase-6n2.md). Read native X5 clocks, calibration and inertial data. Prepare and reuse synchronized lens images and masks, including locally inserted frames.
3. [**Sparse linear algebra and global bundle adjustment**](docs/phase-6n3.md). Build reusable numerical kernels with independent fixtures for known solutions, ill-conditioned systems and degenerate motion. Compare residuals and camera updates.
4. [**Long walks and repair**](docs/phase-6n4.md). Connect native sections, refine across revisits, retry incomplete sections and insert exposures. Check successful and rejected connections, cache reuse, trajectory consistency and regional coverage.
5. [**Studio**](docs/phase-6n5.md). Establish native UI feasibility, then migrate interaction, progress, settings, inspection and repair. Exercise both small and long projects and recover from an interrupted run.
6. [**Native distribution and verification**](docs/phase-6n6.md). Run the complete workflows in an environment without Python or its packages. Optimize against the same inputs and quality floors, counting failures and preparation in wall time, memory, storage and shipped size.

## 6A · Spatial projects and storage

Give the CLI and Studio one project model. Preserve source timestamps and stable identities across frame insertions. Separate observations, user constraints, candidate solutions and derived outputs. Track which inputs and algorithm versions produced each result. Keep dense array indices local to the solver.

Start with a small versioned manifest and independently readable arrays. Reference originals, share unchanged data across revisions and budget the space for regenerable files. Defer a custom container.

**Acceptance** — Reopen the 256-position baseline with unchanged poses and track links. Edit one lens mask, show what was recomputed and compare with a clean solve. Removing the disposable cache must preserve both revisions. Measure peak scratch space, retained bytes and the extra cost of the edit.

[The house replay](docs/phase-6a.md#replay-the-storage-check) recovered all 130,024 original tracks. The edited and fresh solves agreed exactly after cache removal. This checkpoint covers separate lens images and full solves.

## 6B · Long walks

Connect overlapping local reconstructions with sparse global constraints. Exercise import, solve, reopen and export beyond 2,000 rig positions. Measure memory growth, registration, drift and continuity across joins. Keep the 256-position result as a regression check.

Use denser sampling of the short walk for scaling. Reserve the independent long walk for a first evaluation after fixing the settings. Score SLAM-assisted references separately. Defer a full COLMAP run until the pipeline is stable.

### 6B.2 · Fewer measurements and verified revisits

Use [targeted sampling and a match map](docs/phase-6b2.md) to measure how many real exposures recover the interior walk. Check weak cuts inside sections as well as joins. Try a return between distant times with independent multi-view evidence, keep the no-loop baseline and measure drift on common timestamps. Pause for review before 6C.

### 6B.3 · Automatic X5 reconstruction

[Measure the full path from the original video](docs/phase-6b3.md), including unsuccessful work. Use calibrated inertial measurements alongside visual observations. Preserve each attempt, reuse unchanged solutions and require a supported connection across any isolated omission. Compare held-out drift, local geometry and [match connectivity](docs/match-comparison.md) before changing the visual defaults.

### 6B.4 · Connections across visits

[Search throughout the walk](docs/phase-6b4.md) for repeated views, including short detours and returns with the opposite lens facing the scene. Check the trajectory and the saved landmark connections separately. Measure coverage on common images and the full cost of retries. Run the frozen settings on a separate exterior walk and [compare with Spirula](docs/phase-6b4-comparison.md) before review.

### 6B.5 · Track coverage and long-range accuracy

[Connect local tracks across the walk](docs/phase-6b5.md) before fixing the camera poses. Verify candidate returns independently, then refine cameras and landmarks together. Measure shared landmarks, repeated observations, regional coverage, drift and the cost from video. Keep local support and false-join checks in place. [Compare on the same exposures](docs/phase-6b5-comparison.md) and pause for review.

### 6B.6 · Accuracy on repeat visits

[Recover rotated views across the two lenses](docs/phase-6b6.md) and refine the path with more independent, well-distributed observations. Track angular errors on short and long intervals, including the tail, and [compare the surviving measurements](docs/phase-6b6-comparison.md). Count unsuccessful work in the time from video. Pause for review before a wider performance pass.

### 6B.7 · End-to-end cost

[Reduce working memory and elapsed time](docs/phase-6b7.md) from the original recording through save. Check the same exposures, masks, retries, detector ownership, poses and complete observation arrays before accepting faster code. Record the peak of the driver, the largest child and a simultaneous sample when decoding overlaps masking.

### 6B.8 · Camera refinement after fusion

[Revisit the camera fit](docs/phase-6b8.md) once the native solver has connected the tracks. Retain the first fit unless both independent visit checks and the same fusion proposals support the change. Compare pixel errors, trajectory agreement, long tracks and local coverage on two recordings.

### 6B.9 · Start reconstruction during preparation

[Solve complete sections while later frames decode](docs/phase-6b9.md). Check every saved request against the imported capture. Include early work and retries in the time from video. Require identical reconstruction data and a shorter complete run.

### 6B.10 · Reduce peak memory during global refinement

[Load one batch of detections ahead](docs/phase-6b10.md) and release the largest arrays as soon as possible. Check cleanup on cancellation and require identical poses, measurements and track order on both walks.

### 6B.11 · Strengthen revisits with measured pixels

[Recheck unused detector matches](docs/phase-6b11.md) with bidirectional, calibrated patch alignment. Keep existing measurements and poses, reject changed inputs and test a deliberately wrong orientation.

### 6B.12 · Choose a matcher and reuse prepared images

[Compare Metal with CPU on complete walks](docs/phase-6b12.md) in the same build. Share verified pixels across repeat solves. Check identical results, changed input rejection, new bytes and elapsed time from the recording.

### 6B.13 · Measure returns from two reference views

[Search both lenses for unused corners](docs/phase-6b13.md) near existing connections. Check the image evidence from two viewpoints, preserve all previous measurements and test whether one visit can predict the other. Report the cost from the original recordings.

## 6C · Studio

The first [Studio pass](apps/studio/README.md) opens a saved project, shows the trajectory with a sampled cloud, then loads the full solution without resetting the view. Keep progress, source frames, quality, settings and log accessible while inspecting the path. Verify responsiveness, exact track and observation counts, and a failed full load on a long walk.

Follow up with recent projects, capture setup, disk usage, and measured switching between revisions. Keep the saved solution accessible throughout a new run.

## 6D · Recovery

Detect weak links, suggest extra frames and search for revisits across disconnected sections. Check a real gap against a clean solve. Reject false joins in repeated rooms and preserve the previous solution.

## 6E · Interoperability

Round-trip COLMAP sparse models through an adapter. Verify poses, projections and track links independently. Report lens approximation errors and test the export in Spirula.

## 7A · BloodSplat

The [BloodSplat trainer](docs/bloodsplat.md) fits anisotropic Gaussians to a saved rig project. It has a Blood CPU reference, a Metal training path, a bounded target cache and an optional detail mode. Adaptive training can split Gaussians where errors persist and recycle weak ones within a user-selected cap. Check coverage and detail on more captures before changing the fixed-count default.

## 7B · Optimization

Profile reconstruction and training separately. Track rendered quality, time, peak memory, temporary storage and output size. Recheck performance on a second capture before changing defaults.

## 8 · Multiple visits

Explore alignment over time and additional sensor constraints. Revisit ground and drone merging when an overlapping capture pair and independent alignment checks are available.

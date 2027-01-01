# BloodSpatial Studio

Start a 360° walk, follow the camera path, inspect a saved reconstruction and train splats in one window. Keep inspecting the previous result while a job runs.

## Open Studio on a Mac

You can build **BloodSpatial Studio.app** locally with the solver and splat
trainer included. X5 playback and default decoding need FFmpeg in a system or
Homebrew executable directory. The [macOS archive](../../docs/INSTALL.md)
ships the standalone executables.

From a source checkout on Apple silicon, install the pinned toolchain and run
the following from the repository root. Use a fresh destination for each build.

~~~sh
blood pkg fetch
sh tools/macos/build.sh
open "bin/BloodSpatial Studio.app"
~~~

To install the local build, quit Studio and drag the app from `bin` into
Applications. Open it from Finder or Spotlight. Updates are manual. Keep
projects and training checkpoints outside the application bundle.

When testing a build without installing it, quit any open copy with ⌘Q
first. In **Projects**, click the **Build** identifier to reveal the running
app in Finder. Its ten characters are the start of the Studio executable's
SHA-256 digest.

A single click on the green button enters full screen. Hovering or holding
can show the macOS layout menu. Use ⌃⌘F to toggle full screen,
**Window → Zoom** to resize, or ⌘W to close.

Set `BLOOD_DISTRIBUTION` to the unpacked compiler directory if its license
notices aren't beside `blood`. Local builds use ad hoc signing unless
`STUDIO_SIGN_IDENTITY` names an available signing identity. The script never
publishes anything or replaces an installed app.

## Native desktop app

Build the [solver](../../docs/workflows.md#build) and Studio with Blood 0.0.26 from the repository root. On x86-64 Linux, also install the GTK 3 development files and pkg-config. On Ubuntu, run `sudo apt-get install libgtk-3-dev pkg-config`. Studio’s offscreen rendering tests use the same GTK headers. The command-line tools build without GTK.

~~~sh
blood pkg fetch
mkdir -p bin
blood build --release --opt 3 --lto full bsfm.main -o bin/bsfm
blood build --release --opt 3 --lto full bsplat.main -o bin/bsplat
~~~

On Apple silicon use the system AppKit frameworks.

~~~sh
blood build --release --opt 3 --lto full studio.main -o bin/studio
~~~

On Linux, let the compiler wrapper find GTK with pkg-config. It forwards other C sources to the existing compiler.

~~~sh
STUDIO_CC="${BLOOD_CC:-clang}" BLOOD_CC="$PWD/tools/studio-gtk-clang" \
  blood build --release --opt 3 --lto full studio.main -o bin/studio
~~~

On x64 Windows, first follow the [Windows build steps](../../docs/workflows.md#windows-x86-64)
to prepare the compiler and `bin/bsfm.exe`. In that developer shell
build the Win32 host with the system GDI+ library.

~~~powershell
blood build --release --opt 3 --lto full studio.main -o bin/studio.exe
.\bin\studio.exe runs\scene
~~~

On Windows the X5 player tries NVIDIA NVDEC, then D3D11VA, then software
decoding. A fresh [walk](../../docs/slam.md) probes both lens streams before
tracking. The video decoder is independent of Vulkan descriptor matching.
Keep FFmpeg on PATH or beside Studio.

Keep the solver beside the application or pass its path with `--binary`.
A legacy project keeps a small `.project.lock` file on Windows. Closing
Studio releases the lock. The file can stay in the project.

Open a project from a graphical session, or write a screenshot in a fresh directory without a display.

~~~sh
bin/studio runs/scene
bin/studio runs/scene --smoke runs/inspect
~~~

Studio opens a window for one project. The solver defaults to the `bsfm` executable beside Studio. Use `--binary PATH` to choose a different trusted build. No local server, Python, Node or Swift toolchain is required. Keep the project, source files, screenshots, logs and exported point clouds private. Saved masks exclude feature locations in new reconstructions and pixels in new fits. The original image stays visible. On Linux use Ctrl+Q to quit, Ctrl+Z for undo and the scroll wheel to zoom the scene. Use a trackpad pinch or Ctrl+scroll to zoom a photograph. The Cairo output surface can be up to 32,767 pixels along an edge. Larger sources are sampled into the visible area. Apple Vision and VideoToolbox require macOS.

### Dated projects

Choose **Projects → Dated projects… → New project…** and name the site.
Choose **New capture**, set the day of recording and select **Use this date**.
The date starts at today on this computer. Adding a capture on an existing
date opens that date again. Choose **New walk…** for one recording or
**Multiple videos…** to combine overlapping X5 walks. A saved single walk
can participate in a combined version without moving the original.

Studio keeps runs in separate folders under the site, for example
`North Wing/2026-12-18 - Courtyard/project`. The date groups versions
of a capture. Each version retains its own solver revision history.
Studio creates the run folder only when reconstruction starts. If you
leave setup without starting, an empty date is discarded. An interrupted
folder without a project index counts as unfinished. Use **Show folder**
to locate it. Renaming a saved version changes its display name only.

Keep the site's `.studio-building.json` marker and dated folder names
intact. **Open project…** can open the building folder or an individual
version. Standalone walks and the CLI keep their existing layouts.
The building groups projects without copying the referenced source video.
See [project storage](../../docs/project-storage.md) before relocating one.

#### Compare versions and try new settings

Select the date and choose **Compare versions**. The two columns can show
different walks or solved revisions of one walk. Use the arrows to cycle
through results. The original camera frames identify shared positions.
Each preview fits its own point cloud, so screen coordinates and scale
can differ. Placement counts and point totals describe the saved solution,
even when the preview samples only part of the cloud. Unavailable previews
are skipped. The original folders stay accessible on the date screen.

**Try new settings** opens a single walk at the exact saved revision and
shows Run settings. Review the frame and mask reuse note, change the
matching window or detector and choose **Reconstruct all**. The new solve
starts from that revision. To change sampling or combine different inputs,
use **New walk…** or **Multiple videos…** on the same date instead.
Standalone projects can also use **History → Try new settings**.

Choose **Make current** to pin a result for **Open current** on that date.
Opening a specific run still follows its normal history. **Hide from list**
removes an alternative from comparison without deleting files. Use **Show
hidden → Restore** to bring it back. Current versions cannot be hidden.
Preferences live in the building folder, separate from solver history.
Studio checks the saved revision digest and refuses a replacement at the
same name and number.

### Multiple videos (experimental)

Choose **Projects → Multiple videos…** to opt in for one visit. Add at
least two overlapping recordings. Use **Add videos…** to select one or
more original X5 files, or **Saved walk…** to reuse a solved single
recording. You can mix both types. All recordings must have compatible X5
calibration and lens resolution. Each needs a reliable visual connection
to another recording. For indoor and outdoor walks, film the entrance and
fixed surroundings from several positions on both sides.

**Mask sky** starts off for every new video. Enable it per outdoor clip
for reconstruction only. This optional
[geometry layer](../../docs/workflows.md#exclude-sky-from-one-reconstruction)
keeps the sky in the photographs and splat inputs. It requires the local
PP-MobileSeg model and segmentation plugin. Reused walks retain their
original solve.

Choose **Reconstruct**. Studio solves new recordings separately, aligns
the walks to the first one and refits tracks across recordings. After
success, **Open project** shows the combined reconstruction. If a connection
is ambiguous, **Show folder** reveals any completed walks. Select those
with **Saved walk…** in place of their original clips to avoid solving
them again. **Edit inputs** keeps your choices and picks an unused output
folder. **Copy log** includes local paths. Keep the log private.

**Reconstruct all** works on single recordings. To rebuild a combined
project, make corrections in the individual walks and use **Multiple
videos…** again with the updated walks. Each recording has its own clock.

### Check storage before a run

Open **Projects → Storage…** to set the Studio cache budget and free-space
reserve on this computer. The defaults are 32 GiB and 5 GiB. Choose **Save
limits** to persist changes. A zero budget disables new solver cache use.
Lowering the budget leaves existing files in place.

Choose a folder in Storage, or use **Quality → Overview → Storage and
cleanup…** in an open project. The detail view counts known hard links
once across the walk, including prepared images, temporary work, checkpoints
and the project. Referenced files outside that folder are excluded. Partial
preparations with no project index are read-only. An unfinished walk could
still be running in another window.

**Review cleanup…** previews the [eligible cache files](../../docs/cache-plan.md).
**Clear reviewed cache** removes only those names after checking the project
lock and current file metadata. Later solves can take longer. If cleanup
stops partway through, reopen Storage to see what remains. There is no
automatic removal of other projects, captures or interrupted work.

Before starting a job, compare estimated additional files kept with peak
additional space, which includes temporary work. **Start run** is available
when the destination has space for the peak and the reserve. Studio checks
again at confirmation. For video it estimates RGB frames, optional masks,
solver work and a new archive from the sampling grid. SLAM, retries,
compression and shared images can change the result. Training uses the
trainer's output and scratch estimates.

The cache budget charges keyed solver files by name across the local Projects
library, including dated captures and their video walks, reachable recents and the active
versioned project. Multi-video jobs share the remaining allowance. This is
a launch-time retention limit. Concurrent jobs can use the same headroom,
and temporary files can exceed it. Offline folders, unrelated CLI projects
and custom legacy cache paths are outside the total.

### Follow a new X5 walk

Open **Projects** and choose **New walk…**, or drop a dual-fisheye X5
`.insv` recording into the Mac window. Use **File → New Walk…** (⌘N)
from any view. **Projects** returns to the library. **Open project…**
accepts an existing project or its enclosing walk folder. You can also launch
`studio VIDEO.insv`, `studio WALK` or `studio WALK/project`.

Tab and Shift-Tab move the visible focus ring through available controls.
Return or Space activates a focused button. Escape clears the focus. A text
or number field, an open dialog and an inactive window suspend travel keys.
Only the currently visible controls are published to assistive software.

The [CLI defaults](../../docs/workflows.md#longer-x5-walks) match New walk.
For fixed sampling from a 60 fps source at two positions per second, use
`bsfm walk VIDEO.insv NEW_DIR --fixed-interval --step 30`. The separate
`--no-slam` CLI option chooses positions using motion.

Studio suggests an unused folder in `~/BloodSpatial/Projects`. Click the
pencil to name a project, or change the parent folder if needed. Renaming
an existing versioned project saves its display name without moving the
folder or rewriting project history. Studio stores display names, recent
paths and completed walk logs in private `.studio-*` files outside the
version history. Recent projects show the source filename, position count,
resolution, version and time. Choose **Resume** on an interrupted fixed-rate
walk and select the original recording. After a completed import the space
estimate excludes the prepared image set. Before import it still reserves
space for the full selection. A rejected solve keeps its diagnostics.
Use a new walk to change settings. **Reveal** opens retained files for
inspection. See [recovery limits](../../docs/slam.md#resume-an-interrupted-fixed-walk).
Studio checks external recent projects in the background. If a drive is
unavailable, reconnect it and choose **Retry** on that project.

If opening the recording by path stalls while the system decides file
access, use **Cancel** and select the file through **New walk**.

1. Press Space to play or pause. Drag the filmstrip to scrub the whole video.
   The arrow keys step by source frame. The photo label identifies the image
   on screen during a seek. **Motion** plots the available IMU readings.
2. Pick **SLAM** to track the whole walk. The tracker checks visible overlap,
   turns, reliability and spacing to select paired photographs. It can retain
   an entire candidate grid when visual support is weak. Use **Fixed interval**
   for 1, 2, 3 or 4 pairs per second with no SLAM or IMU selection. Studio uses
   the nearest whole source-frame spacing. The displayed count is the initial
   selection. A solve retry can add or omit positions. Neither mode truncates
   the walk at a preset frame count.
   With SLAM, **Check for coverage gaps** starts off. It checks whether
   tracked features persist across five candidate frames. Weak stretches
   may get extra frames, which can take more time, memory and disk space.
   This experimental [coverage check](../../docs/slam.md#inspect-coverage-before-mapping)
   uses `--track-overlap 0.8`. The target concerns tracked features in
   active image regions. It makes no guarantee about image overlap.
   It implies a strict solve. A retry can add frames, but if the solver
   cannot keep every selected frame the walk can fail.

   Studio checks the motion-adjusted grid on request. It needs at least
   five candidates covering at most half the source frames. With Vision,
   it also needs 1,024 px lenses, FFmpeg VideoToolbox on macOS, four CPU
   threads, usable gyro data, 257–8,192 candidates averaging over 0.2 s
   apart, and cache space. SAM is unsupported. Unmasked walks can use
   either decoder. Studio leaves people masks and all other options alone.
   Changing to incompatible settings or choosing a new recording clears
   the check. Returning to compatible settings requires a new opt-in.
   Multi-view points can stay enabled. Coverage starts a fresh preparation
   even in a building with earlier walks. The coverage rule replaces the
   usual automatic turn pass. Studio adds neither `--track-turns` nor
   `--adaptive-track`.
3. Choose **Preview** (768 px per lens), **Standard** (1,024 px, the default)
   or **High** (1,536 px). Under High, **Use maximum detail** goes up to
   3,840 px. Every setting stops at the original resolution.
   **Mask people** starts on when a supported model is installed. Turn it
   off to hide model choices. Studio prefers Vision with X5 seam recovery on
   macOS and installed SAM 2.1 Tiny then Base+ elsewhere. **New walk**
   only offers people masks.
4. **Verify loops** checks return visits. **Refine lenses** tests calibration
   on eligible SLAM sections. Both start enabled. Turning them off corresponds
   to `--no-loops` and `--factory-lenses` respectively. Fixed interval uses
   factory calibration.
5. **Use Smear (experimental)** starts off for each recording. For two
   separate HEVC lenses, turn it on to decode the walk in process on the CPU
   (`--decoder smear`) or with Apple VideoToolbox on macOS
   (`--decoder smear-videotoolbox`). This applies to both SLAM and fixed
   intervals. Playback still needs FFmpeg. Packed video uses the default
   decoder and has no toggle. If [native decoding](../../docs/workflows.md#native-x5-video)
   fails, turn it off and start a new walk to retry with FFmpeg.
6. **Add multi-view points** starts off for each recording. Turn it on
   to run [`--density`](../../docs/workflows.md#longer-x5-walks) after
   alignment. It looks for extra sparse points confirmed from three or
   four positions and keeps the accepted cameras unchanged. It takes
   additional time and memory and may find no new points. Both SLAM and
   fixed interval support it with either decoder. A fixed grid needs at
   least three pairs. SLAM determines its final selection during the walk.
   If fewer than three positions remain, retry with the option off.
7. Start reconstruction. The header and sidebar show the current phase and
   measured counts when available. The Log tab retains the individual batch
   and section counters. The final check verifies the saved project and inputs.
   Closing or leaving during an active walk asks before stopping its process.

If a walk stops, **Show folder** and **Copy path** locate the retained files.
The next step depends on how far the walk got.

- **Partial walk kept** — Choose **Back to setup** to keep your settings and
  get an unused folder. **Start reconstruction** runs the walk from the
  beginning. Studio leaves the partial files in place.
- **Final check needed** — Choose **Verify…** here or in **Projects** and
  select the original `.insv`. Only verification runs again. Keep the walk in
  its original folder and use the same solver. Canceling the check or
  selecting a different recording leaves the saved result available to check.
- **Verified walk saved** — If Studio could not open the checked version,
  choose **Open project** to try that version again.

If Studio cannot confirm the saved result, inspect the folder and use
**Open project…** to check it again. In Projects, **Reveal** shows files
without opening a solution.

Studio compares the recording, selected positions, timestamps and saved
solution before enabling **Open**. Keep the private
`.studio-verification.json` file with the project. It tracks verification
for new Studio walks. Use the matching `bsfm` for new walks. Older solvers
reject the verification option before creating a project. Independent CLI
projects and existing walks do not need this file.

Tracking previews can fill their own rolling window before the recording
ends. Follow the source-frame count for coverage. **Quality → Timing** shows
the saved selection, preparation, retries and total when matching evidence
is available. Some stages overlap. A recording prefix remains identified
after reopening the saved version or solving the same photos again. A new
solve does not inherit the earlier solve's timing.

For a saved X5 walk, **Image preparation** shows how many front and back
lens pairs were reused, plus mask pairs when masking was enabled. If a
retry added frames, compare the last preparation with all saved passes.
For example, preparing two pairs and then reusing both while adding a third
gives **2 of 3** on the last pass and **2 of 5** overall. An omission or a
solve without new preparation adds no pairs.

The **New PNG bytes** count includes copied files, even when their images
were reused. **Shared PNG bytes** counts linked files. Both include images
and masks. Neither measures free disk space. Studio checks the
receipts against the selected revision when you first open Timing. Missing,
older, inconsistent or oversized receipts leave the counts unavailable.
Reopen the project to check again after restoring files.

Click an earlier stage to review it without stopping the solve. **Go live**
returns to the active operation. During tracking, examine both color lenses,
the path and provisional points. Earlier trackers may supply grayscale
previews. Lost tracking breaks the line. Each disconnected map has its own
scale and origin. Long previews retain the full time range while sampling
older positions more sparsely. **Fly**, **Orbit**, **Fit** and **Top** work
in the tracking and mapping views. Moving the view disables automatic fitting.

**Photos and masks** shows fixed-interval pairs during decoding, before masking
starts. Both lens images and their source timestamps must be complete. When
two decoders run together, the counter includes both ranges and the displayed
frame identifies the pictured pair. Masking has a separate counter.
SLAM publishes its selected positions before preparation so you can see
sampled pairs with the masks applied. Red areas are excluded from matching. Full photo review becomes available
when the preparation receipt matches the selection. During reconstruction
Studio shows sampled front-lens features alongside a map of tested pairs.
The map uses one row and column per position. Green means verified, amber
means rejected and blank means no result. A cached frame can show feature
locations without a thumbnail. As the local map becomes available, the view
switches to cameras and points. Use **Matches** to review the map and
**3D view** to return to the current section.
Provisional positions can change before the final check.

To follow an external solve, use `bsfm walk VIDEO.insv NEW_DIR --slam --keyframes --live`
and open `bin/studio --follow-walk NEW_DIR`. For interval sampling use
`--imu off --step N --live` instead of the tracking options. The external
observer reads publications only. It can review prepared interval photos
when the solver has published the checksum of the original lens timestamps.
In-app walks also have original-video seeking, process output and cancellation.
If live snapshots stop, an in-app SLAM walk can still show the number of
source frames processed. The last image and path stay at their original
exposure. The solver tries to save the reason and latest count in
`tracking.log` in the walk folder. These counts cannot verify a reconstruction.
Keep all walk outputs private. Preview files can contain unmasked lens images,
timestamps and scene geometry.

### Compare viewpoints

Drag the divider between the side panel and the viewer to resize it.
Double-click to restore the default width. The same width controls are in
**Display → Camera bookmarks and panel** in the cloud and **Views** in the splat
viewer. Choose **Bookmark this view** to save up to five camera positions
and directions for the current session. Reopen a position in that menu
to compare different models for the same solution. Loading a new solution
or closing the project clears the bookmarks.

### Open a reconstruction or source frames

- **Versioned project.** Open the directory containing `project.json`, for example `bin/studio runs/new-walk/project`. Add `--revision 0` to revisit the initial import. A mask-only revision displays the closest prior solution on that branch. A change in the set of frames requires a new solve. You can browse while another process holds the write lock. Refresh **Log** to see new revisions.
- **Legacy project.** Supply the ordered rig, prepared images and a new project directory for the first launch. Reuse the same command to reopen an older project. Projects created or resaved here also reopen by directory alone. Only one session may own a legacy directory. Keep the workspace, cache and external runs separate from the source files.

~~~sh
bin/studio runs/walk/rig.json runs/walk/frames runs/studio-walk \
  --name "House walk" --run runs/walk/result
~~~

Omit `--run DIR` to start unsolved. Optional `--left DIR` and `--right DIR` provide saved sections for a repair. Use `--cache DIR` for an existing private cache. The default is `PROJECT/cache`. A legacy rig supports 2–256 positions. Use a versioned project for longer walks.

To move a versioned project, close Studio and run `bsfm spatial localize PROJECT`, then `bsfm spatial verify PROJECT`. Reopen the whole [localized project](../../docs/project-storage.md) from its new directory. Studio checks each photo against the selected capture when it reads it. Legacy sessions still use their original paths.

### Train and refine a model

Open a solved versioned project and choose **Train splats** in the upper right.
With a standalone executable, keep `bsplat` beside `bsfm` or supply `--trainer PATH`.

| Preset | Steps | Gaussian limit | SH degree | Working buffers (MiB) | Save interval |
| --- | ---: | ---: | ---: | ---: | ---: |
| Preview | 15,000 | 1,000,000 | 2 | 4,096 | 1,000 |
| Balanced | 30,000 | 3,000,000 | 3 | 10,240 | 1,500 |
| Detail | 60,000 | 10,000,000 | 3 | 32,768 | 3,000 |

Preview lets a surface change brightness with the viewing angle. This can
reduce false texture when the same wall looks different across the walk.
At one million splats a degree 2 PLY uses about 164 MB. Choose degree 0 for
constant color and a smaller file (about 68 MB). Refining a saved fit keeps
its original degree.

For sources over 2,048 px per lens, Preview and Balanced allow an extra
2,048 MiB each for image processing. You can override the budget in Advanced settings.

**Image size** starts at **Native** for every new fit. Native uses the
project's prepared image for each lens. A Standard walk with 1,024 px lenses
offers **Native** (1,024 px), **1/2** (512 px), **1/4** (256 px) and **1/8**
(128 px). The fraction applies to each dimension. Smaller sizes reduce
training and storage costs. Sizes below a 16 px long edge are unavailable.
Changing the preset keeps your chosen size. Use **Advanced settings** to enter
an exact long edge in pixels. A resumed checkpoint keeps its original size.

Click a number to select all
digits. Click again or use the arrow keys to place the caret. Shift extends
the selection. The commas appear automatically. Return applies an edit,
Escape cancels it and Tab moves focus. Choose SH degree 0, 1, 2 or 3
directly. Degree 0 uses constant color. Higher degrees model changes with
viewing direction.

New fits use detailed seed spacing, geometry and surface support, clearance
and stretch limits. The Gaussian budget allows growth from up to 150,000
seeds. **Auto** prefers an available compatible GPU. Select CPU under
**Advanced settings** for a portable checkpoint. Total steps, the splat limit,
image size and spherical harmonic degree are editable in the main panel.
**Balance exposure** is optional. The
working budget includes a target cache of one quarter of that amount.
The trainer budgets output separately based on the model, checkpoints and held-out images. Allow extra
space for the viewer, driver and other application memory. A Gaussian limit
is a ceiling. The final count depends on training. Detail can require
substantial RAM and disk space. Studio allows up to 4,096 MiB for the
viewer model by default. Use `--model-mib` to set an explicit limit.

**Train splats · Version** starts a separate process and leaves the selected
solution intact. Studio checks the revision digest and reserves a folder
such as `scene-splat` or `scene-splat-2` beside the project. Look in its
`fit` directory for models and checkpoints. The run folder also holds
`training.log`. An early cancellation may leave only the log.
Set `--training-root DIR` to use an
existing output parent on another drive. The preview follows completed
saves while you look around. Select a different solution to stop following.

On reopening a version with a completed local fit, **Progress** offers
a shortcut such as **View Preview splats**. Studio loads the checkpoint
only when you choose it. Use **Log → History** to identify each fit by its preset,
steps, start time and short ID. **View splats** reopens the last verified
save. **Review settings** loads options without launching another job.
**Show fit** locates the result. Studio keeps job receipts under
`.studio-training` in the project, separate from the immutable revision
records. A missing or replaced checkpoint stays identified as unavailable.
With a separate training drive, supply the same `--training-root` on reopen.

For older projects History also looks for `PROJECT-splat/fit/model.ply`
and numbered siblings for the selected revision. It validates the header
before listing a model and its full checksum before display. Saved settings
are unknown for these models. **Open splats…** also accepts a model in a
custom folder. To launch the same presets from the terminal use
`bsplat train PROJECT NEW_DIR --preset preview`, `balanced` or `detail`.

Training needs two or more registered positions. Studio holds out position
five and every eighth position after it. If that split leaves fewer than
two training positions or no evaluation positions, Studio holds out only
the last registered position. With two registered
positions, just one remains for training. Studio disables triangulated
geometry constraints and exposure balancing for that case.

**Cancel** stops the job. Work after the latest completed save is lost.
Choose **Resume** to finish an interrupted schedule, or **Refine** to
increase the total steps on a completed fit. You can raise the Gaussian
budget for either. If export was interrupted after the final save, set
the total steps and Gaussian budget to their saved values and choose
**Finish export**. The saved recipe, backend and original solution stay
fixed. Changes to the file after selection require reopening it. To return
later, open the matching solution and select `checkpoint.bspc`. A PLY
alone lacks the training state. See [resume and refinement](../../docs/bloodsplat.md#pause-resume-and-refine-a-fit)
for schedule and storage details.

### Inspect a Gaussian model

Open the solution menu and choose **Open splats…** or start with a
[BloodSplat training result](../../docs/bloodsplat.md). Select the same solved
revision you trained. Open `initial.ply`, `model.ply`, or the latest committed
`checkpoint.bspc` from a CPU, Vulkan or Metal training run. The step number
identifies the snapshot on wide windows. Reopen the checkpoint to refresh it.
Studio reads only completed saves. It verifies the checksum and streams past
optimizer state, leaving the training file untouched. Only `bsplat resume`
verifies that the complete optimizer and source images can be reused.

~~~sh
bin/studio "$HOME/BloodSpatial/Projects/scene" --revision 1 \
  --model "$HOME/BloodSpatial/Projects/scene-splat/model.ply"
~~~

**Frame** places the eye at the selected lens and shows a rectilinear
70° field of view along the longer edge. It shows a portion of a fisheye
photograph. Drag to look around, Shift-drag to move sideways or vertically,
and scroll to move forward or back. Select another thumbnail or switch lenses
to jump to that view. Press **0** to return to the recorded pose. Motion is
in reconstruction units. There is no collision model.

**Orbit** uses the cloud’s pivot, pan and zoom to view the whole scene.
It is the fallback for a frame without a solved pose. **Cloud** brings back
the point filters and inspection controls. Press **P** to pick a landmark.
**Compare photo** returns to the recorded lens and projects the prepared
photograph into the same 70° view. **Split** shows the photo on the left and
the model on the right. Toggle **Photo** and **Model** to check the same
feature, then choose **Done**. Moving away from the camera exits comparison.
Use this to inspect blur, gaps and streaks around windows and other edges.
Use **Quality → Links** to jump to weak connections and see the crossing
tracks in the point cloud.

For a saved walk, open **Quality → Overview → Actual section work**.
Each row groups consecutive final sections with the same outcome. Section
numbers and walk positions start at one and include both ends. Neighboring
sections share positions, so their ranges can overlap. Positions follow the
saved camera order and can differ from source video frame numbers.

**Reused** means the solver found a matching section result, possibly from
an earlier attempt in the same run. **Rebuilt** means it computed that section
on a repeat run. Its boundaries may have changed. The solver can still reuse
features or pairs. Studio says **Built** for the first saved solve or when
earlier history is unknown. It reports a disabled project cache only when recorded.
The saved fits do not identify a specific edit or eviction as the cause.
Missing or inconsistent section evidence makes the inventory unavailable.
The CLI’s `--plan` estimates eligibility before solving. This panel reads
the selected result and excludes rejected alternatives and forecasts.

With a model visible, choose **Export → Gaussian splats PLY…**. Studio
writes the complete loaded foreground model in its reconstruction frame,
including spherical harmonics. A separate sky layer stays out of the file.
Landmark export uses the point cloud and its filters. Choose a new filename.
Use the Export menu to reveal the saved file or copy its path. Changing
solutions unloads the model. **Log → Output** offers a diagnostic summary
without paths or console logs.

The CPU preview supports directional color up to SH degree 3. It renders up to
320 pixels on the long edge during movement and up to 960 when still. These are
interactive samples. Large close-ups retry at motion resolution if the
first draw fails. Use `bsplat render` to score a fit on withheld lens photos.
Studio checks the exact revision and vertex digest before showing a model.
It rejects transformed viewer exports and unrelated PLY layouts. Set
`--model-mib` to change the 4,096 MiB allowance for reading and decoding one
model. The displayed scene, project, working buffers and window use additional
memory. A model already open stays loaded while Studio checks a replacement.

For an offline inspection add `--smoke NEW_DIR`. The optional `--script FILE`
accepts `cloud`, `splats`, `frame-view` and `overview` alongside the existing
navigation commands. Frame and lens indices in scripts start at zero.

To exercise the trainer without an interactive window, use a solved
project on a private copy. This example saves runs inside the new smoke
directory. `wait-step` waits for a committed checkpoint, so no timing
assumption is needed.

~~~json
[
  {"op":"settings","value":"train","preset":"preview","steps":400,"interval":100},
  {"op":"start"},
  {"op":"wait-step","id":100},
  {"op":"snapshot","name":"preview-fit"},
  {"op":"wait"},
  {"op":"expect","value":"done"},
  {"op":"settings","value":"resume","steps":800},
  {"op":"start"},
  {"op":"wait"},
  {"op":"expect","value":"done"}
]
~~~

### Check a landmark against a photo

In **3D**, press **P**, pick a sparse point and choose **Check photo fit**
above the thumbnail. The green cross marks the recorded feature. The gold
dot shows where the solved 3D point projects onto that lens. Use the arrows
beside the crop to compare other supporting photos. Hide observations to
clear the overlay.

The pixel gap is measured in the working photo, independent of zoom.
The angle is the saved error between the observed ray and the direction
to the point in **this photo**. Smaller values mean closer agreement.
Compare neighboring photos when one has a much larger error. The point
card's RMS summarizes the whole track. Neither value establishes surveyed
accuracy, physical scale or the accuracy of an alignment between visits.

Studio checks the saved prediction against the selected pose and sensor.
If calibration is unavailable, the projection falls outside the image or
the compact point cannot confirm the saved center within 0.005 px, only the
measurement and angle remain. Excluded pixels stay blank in the crop.
A masked measurement hides the comparison and a masked prediction hides
the gold dot and pixel gap. A large gap may place the dot outside the crop.
For panoramas, the gap uses the shorter distance across the horizontal seam.

### Inspect and edit

- **Move.** Left or middle drag orbits. Right drag or Shift plus drag pans. Scroll or pinch zooms around the pointer. Double-click a point to center it. Use **F** to include outliers, **0** to reset, **Top** for the overhead view and **Z** for focus. Arrows orbit when the cloud has focus and step through frames outside it. Select **Fly** and use WASD to move, Q/E to rise or descend and drag to look around. Press **Esc** to back out.
- **Inspect.** Select a camera or thumbnail, enter a frame number or drag the support plot. Hover over a thumbnail for its source name and saved clock when available. Click the photo to enlarge it. Use the lens button to switch sensors. The top menu also opens **Source frames**.
- **Follow a track.** Press **P** or use **Display → Inspect a point**, then pick a visible landmark or marked observation. Step through supporting photos on the point card. The filter options include **3+ views**, the low-error filter and tracks crossing a selected cut. Strict rig points need three views, 2–178° first-to-last parallax and angular errors no greater than 0.15° throughout. The chart retains the original counts.
- **Check a span.** Pick a fixed landmark, choose **Measure from here**, then pick another. The card shows both IDs and the straight-line 3D distance in **raw scene units**. Verify each point in its photos. Pick again to move the second endpoint, choose **Start here** to move the first, or **Clear** to keep inspecting. Leaving point inspection or changing revisions clears the measurement. Nothing is saved or rescaled. For example, if a known 4 m span reads 8 scene units, a 2 cm alignment tolerance corresponds to 0.04 scene units. Check several stable spans on each visit before using that estimate.
- **Review.** **Quality** lists missing registrations and known omitted source positions. **Links** ranks three interior cuts by 3+ support, separate from the minimum including endpoints. Select a cut to isolate tracks or prepare a repair. Compare saved results on the same frame set with the reference path and center-difference chart. A similarity fit removes translation, rotation and uniform scale. Differences measure agreement between runs. **Timing** separates SLAM time from selection and shows when SLAM was off. Section sums can include reused work. Open **Match map** to zoom into the matrix, select a pair and compare its paired photos or locate both cameras in 3D.
- **Find a clear view between photos.** On a versioned X5 walk, open **Quality → Links** and compare the two **Photo** buttons. If the saved source indices increase throughout the walk and there is a gap, choose **Preview source index…** and select the original `.insv`. Between indices 4 and 9, Studio opens at 6, the earlier of the two middle exposures. Use **Previous** and **Next** or the left and right arrow keys to inspect indices 5 through 8. If only one exposure fits, Studio shows it without step controls.
  Read the **Source index** above the front and rear views. It starts at zero. Photo numbers start at one. The time is measured from the first exposure on the recording’s presentation clock. Studio checks the recording fingerprint and both lens clocks at each boundary, then verifies each requested pair. If verification fails, use the retained photos. **Cancel** stops a pending read. **Back to link** returns to the same selection and filter. Previewing never inserts a frame or changes the saved solution.
- **Change masks.** Choose the brush beside the photo, then **Exclude** or **Restore**. Use the radius controls and drag to paint. Right or Shift drag moves an enlarged image. Undo restores up to 16 recent strokes. Discard drops the pending edits. **Save mask** publishes one revision for the selected frame, including all changed lenses. **Run settings → Choose input** switches inputs independently of the visible solution. Reconstruct to see the effect. For compatible separate dual PNG legacy rigs, **Mask all frames** creates a new input using an installed [masking model](../../tools/masking/README.md#native-sam-21). Vision replaces earlier corrections in the new input. SAM and PP-MobileSeg preserve existing exclusions.
- **Solve or repair.** In **Run settings**, choose the operation, threads, detector, backend and match window. **Repair gap** requires a legacy rig with refined tracks. Use one-based inclusive endpoints or Shift-click the last thumbnail. Leave 3–31 positions on each side. The range plus both overlaps must fit in 64 positions. **Reuse matching sections** checks prior inputs. A changed section is rebuilt. Disable reuse to compute both sides. **Progress** shows live counters where the solver supplies them. You can inspect the earlier result during a job. Use **Log → Output** for the latest console messages and **History** to review settings, failures or completed results. A failed join cannot replace your last solution. Closing the window during a job asks before cancelling it.
- **Export.** Choose **Export** and a new filename ending in `.ply`. The binary PLY contains the current filtered points and their saved colors. World coordinates are the default. A saved or estimated floor enables a separate aligned export. Neither operation changes the project or establishes metric scale.

Studio opens the selected photo alongside a preview of up to 24 point-cloud
blocks. Run settings checks available compute devices in the background.
You can navigate immediately. An explicit Metal or Vulkan solve waits for
the device check.

Studio reads up to four blocks at once and verifies them in order. Point IDs,
filters, overlays and export require a verified full solution. If later data
fails validation, the preview remains distinct and can be retried. The verified cloud uses the same point density while moving and at rest.

To time a project open, run `bin/studio PROJECT --smoke NEW_DIR`. In
`report.json`, `interactive_ms` measures session open through the first scene
drawn with the selected photo. `full_ms` includes full verification and
excludes preview PNG encoding and the final redraw. These times exclude
desktop window creation. A script waits for device discovery before its
first command.

See the [phase report](../../docs/phase-6n5.md) for a headless replay, measurements, platform scope and failure checks.

## Launch settings and offline review

Use `--backend auto|cpu|metal|vulkan` and `--window 1..63` to set the initial
matching options. Loading a saved job can change them. Use `--size 1440x900`
to set the initial window dimensions. The [headless replay](../../docs/phase-6n5.md)
works without opening a desktop window.

~~~sh
bin/bmap runs/new-walk/project -o runs/matches.json --html runs/matches.html
bin/bpack runs/walk/result --masks runs/walk/frames/masks
~~~

Build both optional tools from the [workspace root](../../README.md#build).
`bmap` reads a solved project revision. Select a cut to see its crossing tracks
and inspect pair evidence by clicking the matrix. Add `--revision N` for an
older solve. Use new output names. An absent pair gives no evidence about
an attempted match. See [match comparisons](../../docs/match-comparison.md).

[`bpack`](../pack/README.md) expects a directory with `run.json`. Omit
`--masks` for an unmasked run. Open the resulting `studio.html` from disk.
It includes the working photos, point observations and a WebAssembly viewer.
These reports are read-only snapshots. Return to Studio for edits, solves
and repair. They have no server or project lock. Keep them private.

## Python and browser reference

The earlier browser app remains available for [comparison tests](../../docs/phase-6n6.md#replay-the-reference).
Use a separate copy of your project and close the native app before testing.
The local viewer serves photos. Keep its loopback URL private.

### Open a legacy local project

From the workspace root, supply the rig manifest, prepared images and a
separate working directory. Use the same paths when reopening the project.

~~~sh
python3 apps/studio/serve.py runs/walk/rig.json runs/walk/frames runs/legacy-studio --open
~~~

Press Ctrl+C to stop the server.

### Replay the safety check

With the [benchmark dependencies](../../benchmarks/README.md) and a built
`bin/bsfm`, use a fresh directory for the synthetic doorway. The check
exercises mask edits, repair, rejection of a false join and reopening a run.

~~~sh
python3 tools/evaluate/doorway.py runs/doorway
python3 apps/studio/check.py runs/doorway
~~~

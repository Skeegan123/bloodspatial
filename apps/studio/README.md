# BloodSpatial Studio

Use Studio to inspect a saved reconstruction, adjust masks and run a new solve. You can keep inspecting the previous result while a job is running.

## Native desktop app

Build the [solver](../../docs/workflows.md#build) and Studio with Blood 0.0.22 from the repository root. On x86-64 Linux, also install the GTK 3 development files and pkg-config. On Ubuntu, run `sudo apt-get install libgtk-3-dev pkg-config`. The command-line tools and the test suite have no GTK dependency.

~~~sh
blood pkg fetch
mkdir -p bin
blood build --release --opt 3 --lto full bsfm.main -o bin/bsfm
~~~

On Apple silicon use the system AppKit frameworks.

~~~sh
blood build --release --opt 3 --lto full studio.main -o bin/studio
~~~

On Linux, let the compiler wrapper find GTK with pkg-config. It forwards other C sources to the existing compiler.

~~~sh
STUDIO_CC="${BLOOD_CC:-clang}" BLOOD_CC="$PWD/tools/studio-gtk-cc.sh" \
  blood build --release --opt 3 --lto full studio.main -o bin/studio
~~~

On x64 Windows, first follow the [Windows build steps](../../docs/workflows.md#windows-x86-64)
to prepare the compiler, `bin/bsfm.exe` and OpenBLAS. In that developer shell
build the Win32 host with the system GDI+ library.

~~~powershell
blood build --release --opt 3 --lto full studio.main -o bin/studio.exe
.\bin\studio.exe runs\scene
~~~

Keep the solver beside the application or pass its path with `--binary`.
A legacy project keeps a small `.project.lock` file on Windows. Closing
Studio releases the lock. The file can stay in the project.

Open a project from a graphical session, or write a screenshot in a fresh directory without a display.

~~~sh
bin/studio runs/scene
bin/studio runs/scene --smoke runs/inspect
~~~

Studio opens a window for one project. The solver defaults to the `bsfm` executable beside Studio. Use `--binary PATH` to choose a different trusted build. No local server, Python, Node or Swift toolchain is required. Keep the project, source files, screenshots, logs and exported point clouds private. A mask excludes features while leaving the original image visible. On Linux use Ctrl+Q to quit, Ctrl+Z for undo and the scroll wheel to zoom the scene. Use a trackpad pinch or Ctrl+scroll to zoom a photograph. The Cairo output surface can be up to 32,767 pixels along an edge. Larger sources are sampled into the visible area. Apple Vision and VideoToolbox require macOS.

### Follow a new X5 walk

Launch `bin/studio` and choose **New X5 walk…**. The header shows elapsed
time and the current operation. Each counter covers its own batch, section
or pass. For example, decoded frames are still waiting for timestamp checks.
The SLAM count advances after tracking and covers the whole requested clip,
even when only the latest 2,048 frames are on the timeline.

For a walk starting at frame zero, Studio requests a color preview of both
lenses while decoding the walk. Tracking can start as soon as four complete
exposures and both sets of timestamps are available. A decoder that buffers
timestamps can take a full batch. The path is provisional. At the end of
each batch the solver checks the complete clocks and lengths and verifies
that every pair used early still has the same pixels, even after a retry.

During SLAM the two gray images show what the tracker sees. Click either lens to enlarge it.
Drag the red **Lens pair** row to inspect up to 24 recent samples. Choose
**Follow** to return to the latest exposure. The path keeps its orientation
as it grows. Orbit or zoom to take control and choose **Fit path** to resume
automatic framing. A gap means the tracker has no continuous camera path there.

The red row switches to selected exposures after tracking. Prepared color
photos and masks appear once the selection and preparation receipt agree.
Studio checks the saved revision before opening the reconstructed project.

To observe a CLI walk, add `--slam --keyframes --live` to `bsfm walk` and open
`bin/studio --follow-walk DIR` on the new walk directory. This read-only view
uses published snapshots. The in-app launcher also receives intermediate
decoder and solver counters and can stop its own job. Keep `walk-start.json`
and `tracking-preview.json` private. They can contain unmasked lens images.
Older snapshots without previews still open.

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

Open a solved revision of a versioned project. Choose **Train splats…** in
Progress or the solution menu. Build `bsplat` from the same checkout as
Studio and keep it beside `bsfm`, or pass `--trainer PATH`.

| Preset | Long edge (px) | Steps | Gaussian budget | Working buffers (MiB) | Save interval |
| --- | ---: | ---: | ---: | ---: | ---: |
| Preview | 256 | 1,000 | 150,000 | 2,048 | 125 |
| Balanced | 512 | 5,000 | 500,000 | 4,096 | 250 |
| Detail | 1,024 | 15,000 | 1,000,000 | 8,192 | 500 |

Presets stop at the native lens resolution. Click a value to type an exact number.
New fits use detailed seed spacing, geometry and surface support, clearance
and stretch limits. The Gaussian budget allows growth from up to 150,000
seeds. **Auto** uses CPU for checkpointed training. Choose a compatible
Metal or Vulkan trainer for GPU runs. Increase SH degree from zero
to learn view-dependent color. **Balance exposure** is optional. The
working budget includes a target cache of one quarter of that amount.
The trainer applies the same allowance separately to output. Allow extra
space for the viewer, driver and other application memory.

**Train revision** starts a separate process and leaves the selected
solution intact. Studio checks the revision digest and reserves a folder
such as `scene-splat` or `scene-splat-2` beside the project. Look in its
`fit` directory for models and checkpoints. The run folder also holds
`training.log`. An early cancellation may leave only the log.
Set `--training-root DIR` to use an
existing output parent on another drive. The preview follows completed
saves while you look around. Select a different solution to stop following.
The Log tab lets you reopen a job's last save in this session. Studio
checks its digest and refuses to show a replacement as that job's result.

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
The Export menu always writes sparse points. Changing solutions unloads the
Gaussian model.

The CPU preview supports directional color up to SH degree 3. It renders up to
320 pixels on the long edge during movement and up to 960 when still. These are
interactive samples. Large close-ups retry at motion resolution if the
first draw fails. Use `bsplat render` to score a fit on withheld lens photos.
Studio checks the exact revision and vertex digest before showing a model.
It rejects transformed viewer exports and unrelated PLY layouts. Set
`--model-mib` to change the 2,048 MiB allowance for reading and decoding one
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
  {"op":"settings","value":"resume","steps":800,"capacity":200000},
  {"op":"start"},
  {"op":"wait"},
  {"op":"expect","value":"done"}
]
~~~

### Inspect and edit

- **Move.** Left or middle drag orbits. Right drag or Shift plus drag pans. Scroll or pinch zooms around the pointer. Double-click a point to center it. Use **F** to include outliers, **0** to reset, the layers button for top view and **Z** for focus. Arrows orbit when the cloud has focus and step through frames outside it. Press **Esc** to back out.
- **Inspect.** Select a camera or thumbnail, enter a frame number or drag the support plot. Hover over a thumbnail for its source name and saved clock when available. Click the photo to enlarge it. Use the lens button to switch sensors. The top menu also opens **Source frames**.
- **Follow a track.** Press **P** or select the crosshair, then pick a visible landmark or marked observation. Step through supporting photos on the point card. The filter options include **3+ views**, **Strict · 3+** and tracks crossing a selected cut. Strict rig points need three views, 2–178° first-to-last parallax and angular errors no greater than 0.15° throughout. The chart retains the original counts.
- **Review.** **Quality** lists missing registrations and known omitted source positions. **Review** ranks three interior cuts by 3+ support, separate from the minimum including endpoints. Select a cut to isolate tracks or prepare a repair. Compare saved results on the same frame set with the reference path and center-difference chart. A similarity fit removes translation, rotation and uniform scale. Differences measure agreement between runs. **Timing** distinguishes section sums, which may include reused work, from final fusion. **Pairs** pages through the saved matches.
- **Change masks.** Choose the brush beside the photo, then **Exclude** or **Restore**. Use the radius controls and drag to paint. Right or Shift drag moves an enlarged image. Undo restores up to 16 recent strokes. Discard drops the pending edits. **Save mask** publishes one revision for the selected frame, including all changed lenses. **Run settings → Select masks** switches inputs independently of the visible solution. Reconstruct to see the effect. For compatible separate dual PNG legacy rigs, **Mask all frames** creates a new input using Apple Vision, X5 seam recovery or the optional local Spirula SAM workflow. SAM also needs the model files and FFmpeg. Automatic masks replace earlier corrections in the new input.
- **Solve or repair.** In **Run settings**, choose the operation, threads, detector, backend and match window. **Repair gap** requires a legacy rig with refined tracks. Use one-based inclusive endpoints or Shift-click the last thumbnail. Leave 3–31 positions on each side. The range plus both overlaps must fit in 64 positions. **Reuse matching sections** checks prior inputs. A changed section is rebuilt. Disable reuse to compute both sides. **Progress** shows live counters where the solver supplies them. You can inspect the earlier result during a job. Use **Log** to load settings, inspect failures or open a completed or partial result. A failed join cannot replace your last solution. Closing the window during a job asks before cancelling it.
- **Export.** Choose **Export** and a new filename ending in `.ply`. The binary PLY contains the current filtered points and their saved colors. World coordinates are the default. A saved or estimated floor enables a separate aligned export. Neither operation changes the project or establishes metric scale.

Studio opens the selected photo alongside a preview of up to 24 point-cloud
blocks. Run settings checks available compute devices in the background.
You can navigate immediately. An explicit Metal or Vulkan solve waits for
the device check.

Studio reads up to four blocks at once and verifies them in order. Point IDs,
filters, overlays and export require a verified full solution. If later data
fails validation, the preview remains distinct and can be retried. Studio
uses a bounded point sample during motion and restores detail when motion stops.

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

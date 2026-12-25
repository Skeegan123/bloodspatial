# 6B.10 · Overlap detector recovery and release large arrays

The long-walk matcher needs the detections from one section at a time. When at least four workers and enough local scratch are available, the driver can now load the next section while searching the current one. A single producer submits the same requests in order. The directory outlives the producer, even after an error or cancelled match. Retiring the unused fusion preview before the second pass covers the extra disk use on the measured walk.

Large descriptor matrices and the camera Jacobian use anonymous zero-filled memory. Releasing their last view returns those pages to the operating system. The sparse solver also releases temporary arrays after their final use and multiplies independent blocks in batches. The original transpose stays intact even if the sparse library shares its storage.

## Evidence

Use the [6B.8 command](phase-6b8.md#reproduction) with the same pinned release, a fresh destination and eight CPU workers. Measure from the original video through publication including any failed work, as in [6B.9](phase-6b9.md#timing). Require the same input hashes, source clocks and masks, camera positions, proposal order, recovery decisions and output bytes. The minimum performance gain on a replay of the whole graph was 5% less time or 10% less peak driver memory, with no material regression in the other.

On the saved interior sections the graph and final fusion fell from 266.76 to 236.14 seconds. Peak driver memory fell from 4,832 to 4,464 MiB. The maximum sampled sum of residents fell from 5,904 to 4,896 MiB. Sampling can miss short peaks and count shared pages twice. Both proposal files, all camera poses and every native point file matched byte for byte.

The maximum combined size of adjacent detector batches rose from 408 to 809 MB. During the second pass, discarding the unused 590 MB preview reduced the sum of detector and preview bytes by about 189 MB. Other files and the retained project are separate costs.

## Full run

From the original interior video, elapsed time went from 1,082.88 to 1,061.66 seconds. Peak driver memory went from 5,290 to 4,933 MiB, largest child from 1,181 to 1,181 MiB and sampled sum from 5,813 to 5,367 MiB. This is one run per version. Variations in decoder timing change how many sections finish during preparation. Use the isolated graph measurement to estimate the scheduling effect.

The result kept 2,831 of 2,832 measured positions. All 53 identity checks matched, including masks, calibration, clocks, retry decisions, poses and hashes of the geometry and measurements in all 742 chunks. Logical run size was 14.63 GB. Reopening and verifying all four revisions succeeded. On the house video, the 513 positions, 182,518 points and the separate 256-position prediction check were unchanged. Elapsed time was 144.61 seconds after 145.20 seconds.

The public five-camera fixture retained 13,425 points, including 7,890 seen from three or more positions. Also checked cancellation during prefetch, a 4,097-position synthetic walk, mask edits, cache eviction and rejection of an incorrect join.

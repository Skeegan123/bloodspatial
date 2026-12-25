# Blood 0.0.22 compatibility

The CLI and Studio [release builds](../README.md#build) on Apple Silicon used the same
settings as 0.0.19 at `b31e95d`. The CLI grew from 5,612,961 to 5,960,129 bytes and Studio
from 3,268,131 to 3,400,611 bytes. Blood now requires a local copy to advance a
JSON cursor bound by an `is` pattern. The project and report formats are unchanged.

With four workers, both releases produced identical poses, points, observations,
pairs and independent scores on the [synthetic room](../benchmarks/room.py)
(`--prefix 24 --clock`, CPU, window 5, 8,855 points) and
[Fountain](../README.md#reproduce-the-five-photo-run) (five photos, CPU and Metal,
13,425 points). Only time and peak memory fields differed between matching runs.
Both versions opened each other's room projects. A damaged local image blocked
verification, solving and localization without changing the project index.

An independent X5 check used the first 24 positions at stride 8, identical
preparation, six workers, window 5 and no revisit search. Both releases on CPU
and Metal agreed on all 24 views, 10,985 points and their observations, and 105
pair records. Match maps were byte-identical for two 513-position revisions and
a 2,831-position project. Studio screenshots matched on the edited and large
projects, and the indexes stayed unchanged. Both CLIs verified a 256-position
legacy import with 129,601 points. Missing input produced no report. These checks
covered compatibility on the samples. We did not retime full walks.

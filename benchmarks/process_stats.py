"""Per-command peak RSS for the reconstruction and project benchmarks."""

from contextlib import contextmanager
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile


@contextmanager
def rss_command(argv):
    """Yield the launch command and a reader to call after wait4."""
    if sys.platform == "darwin":
        yield argv, lambda usage: usage.ru_maxrss
        return

    # Linux counts the forked scorer's resident pages before exec in ru_maxrss.
    # GNU time forks the solver from a small process after shedding those pages.
    timer = Path("/usr/bin/time")
    if not timer.is_file():
        raise RuntimeError("Linux benchmarks require GNU time at /usr/bin/time")
    with NamedTemporaryFile() as peak:
        def read_peak(_):
            # GNU time may prefix %M with a diagnostic for a signalled child.
            value = peak.read().strip().split(b"\n")[-1]
            return int(value) * 1024

        yield [timer, "-q", "-f", "%M", "-o", peak.name, "--", *argv], read_peak

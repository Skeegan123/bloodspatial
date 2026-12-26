import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import time
import unittest
from unittest.mock import patch

from measure_walk import measure, sample_memory, tree
from process_stats import rss_command


class ProcessTree(unittest.TestCase):
    def test_simultaneous_samples_include_nested_workers_and_exclude_other_jobs(self):
        # The child can appear before its parent. Never add the high-water
        # marks from processes that did not overlap.
        a = tree(5, [(7, 6, 13), (5, 1, 8), (6, 5, 9), (4, 1, 700)])
        b = tree(5, [(5, 1, 17), (9, 5, 11)])
        self.assertEqual(a, dict(rss_bytes=30*1024, root_bytes=8*1024, processes=3))
        self.assertEqual(b, dict(rss_bytes=28*1024, root_bytes=17*1024, processes=2))
        self.assertIsNone(tree(5, [(9, 1, 11)]))

    def test_linux_timer_never_counts_as_the_waiting_solver(self):
        rows = [(5, 1, 200), (7, 6, 9), (6, 5, 8)]
        self.assertIsNone(tree(5, rows[:1], timer=True))
        self.assertEqual(tree(5, rows, timer=True), dict(rss_bytes=17*1024, root_bytes=8*1024, processes=2))

    @unittest.skipUnless(os.name == "posix", "GNU time writes an open temporary file")
    def test_signal_diagnostic_precedes_gnu_time_result(self):
        with patch("process_stats.sys.platform", "linux"), patch.object(Path, "is_file", return_value=True), \
                rss_command(["unused"]) as (args, peak):
            Path(args[args.index("-o")+1]).write_bytes(b"Command terminated by signal 9\n1520\n")
            self.assertEqual(peak(None), 1520*1024)

    def test_ps_error_preserves_observed_peak(self):
        stop = Event()

        def unavailable():
            stop.set()
            raise OSError()

        with TemporaryDirectory() as temp:
            root = Path(temp)
            log = root/"walk.log"
            log.write_bytes(b"Connecting measured tracks across visits\n")
            samples = iter([[(5, 1, 8), (6, 5, 9)]])
            with patch("measure_walk.sys.platform", "darwin"), \
                    patch("measure_walk.process_table", lambda: next(samples, None) or unavailable()):
                stages, errors = sample_memory(5, root, log, stop, time.monotonic(), 0)
            self.assertEqual(errors, 1)
            self.assertEqual(stages["graph"]["peak"]["rss_bytes"], 17*1024)

    @unittest.skipUnless(hasattr(os, "wait4"), "Requires a POSIX shell and wait4")
    def test_signalled_walk_keeps_resource_report(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            solver = root/"solver"
            solver.write_text("#!/bin/sh\nkill -TERM $$\n")
            solver.chmod(0o700)
            output = root/"out"
            with patch("measure_walk.process_table", return_value=[]), patch("measure_walk.sys.platform", "darwin"):
                result = measure(solver, solver, output, [], .01, .1)
            self.assertNotEqual(result["exit_code"], 0)
            self.assertIsNotNone(result["peak_process_bytes"])
            self.assertIsNone(result["sampled_tree_bytes"])
            self.assertNotIn("verify_exit", result)
            self.assertEqual(result, json.loads((output/"resources.json").read_bytes()))


if __name__ == "__main__":
    unittest.main()

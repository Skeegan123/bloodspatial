"""Exercise the benchmark budget in a fake home, including simultaneous requests."""
from contextlib import redirect_stdout
from io import StringIO
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from experiments import GIB, RESERVATION, plan, usage


class Experiments(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.root = self.home / "BloodSpatial" / "Experiments"

    def command(self, *options):
        return subprocess.Popen(
            [sys.executable, Path(__file__).with_name("experiments.py"), "--keep-free-gib", "0", *options],
            text=True, env=dict(os.environ, HOME=str(self.home)), stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def test_dry_run_and_rejections_leave_other_data_alone(self):
        request = ("door", "--reserve-gib", "1")
        dry = self.command(*request)
        self.assertIn("Dry run", dry.communicate()[0])
        self.assertFalse(self.root.parent.exists())
        self.assertEqual(dry.returncode, 0)
        for args in [("../Projects", "--reserve-gib", "1"),
                     (*request, "--keep-free-gib", "99999999"),
                     ("other", "--reserve-gib", "33")]:
            cmd = self.command(*args, "--create")
            cmd.communicate()
            self.assertNotEqual(cmd.returncode, 0)
        self.assertFalse((self.root / "door").exists())
        self.assertFalse((self.root / "other").exists())
        self.assertFalse((self.root.parent / "Projects").exists())
        (self.root / "door").symlink_to(self.home / "missing")
        cmd = self.command(*request, "--create")
        cmd.communicate()
        self.assertNotEqual(cmd.returncode, 0)
        self.assertTrue((self.root / "door").is_symlink())

    def test_usage_counts_links_without_following_them(self):
        first = self.root / "first"
        nested = first / "nested"
        nested.mkdir(parents=True)
        data = first / "data"
        data.write_bytes(b"data")
        os.link(data, nested / "alias")
        link = nested / "cycle"
        link.symlink_to(first)
        self.assertEqual(usage(first, set()), 4 + link.lstat().st_size)
        data.write_bytes(b"changed")
        self.assertEqual(usage(first, set()), 7 + link.lstat().st_size)

    @patch("experiments.shutil.disk_usage", return_value=SimpleNamespace(free=4 * GIB))
    def test_only_impossible_requests_skip_the_tree_walk(self, _disk_usage):
        first = self.root / "first"
        first.mkdir(parents=True)
        (first / RESERVATION).write_text("2\n")
        args = SimpleNamespace(name="next", create=False, reserve_gib=1, budget_gib=2, keep_free_gib=0)
        with redirect_stdout(StringIO()), patch("experiments.usage", wraps=usage) as scan:
            with self.assertRaisesRegex(ValueError, "Reservation exceeds"):
                plan(self.root, args)
            scan.assert_not_called()
            with redirect_stdout(StringIO()) as report:
                args.name = None
                plan(self.root, args)
                args.name = "next"
            self.assertIn("first", report.getvalue())
            scan.reset_mock()
            args.budget_gib = 3
            plan(self.root, args)
            scan.assert_called()
            with (first / "overrun").open("wb") as stream:
                stream.truncate(2 * GIB)
            with self.assertRaisesRegex(ValueError, "Reservation exceeds"):
                plan(self.root, args)

    def test_reservations_compete_and_cannot_be_overwritten(self):
        jobs = [self.command(name, "--reserve-gib", "1", "--budget-gib", "1", "--create")
                for name in ("one", "two")]
        paths = []
        for job in jobs:
            out, _ = job.communicate()
            if job.returncode == 0:
                paths.append(out.strip())
        self.assertEqual(len(paths), 1)
        target = Path(paths[0])
        self.assertEqual(target.parent, self.root)
        marker = target / RESERVATION
        repeat = self.command(target.name, "--reserve-gib", "2", "--create")
        repeat.communicate()
        self.assertNotEqual(repeat.returncode, 0)
        self.assertEqual(marker.read_text(), "1\n")
        # A sparse file exercises a real overrun without allocating GiBs.
        with (target / "result").open("xb") as stream:
            stream.truncate(GIB + 1)
        os.link(target / "result", target / "link")
        self.assertEqual(usage(target, set()), GIB + 1 + marker.stat().st_size)
        another = self.command("third", "--reserve-gib", "1", "--budget-gib", "2", "--create")
        another.communicate()
        self.assertNotEqual(another.returncode, 0)
        self.assertFalse((self.root / "third").exists())


if __name__ == "__main__":
    unittest.main()

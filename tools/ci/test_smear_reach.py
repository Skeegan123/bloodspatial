import unittest

from smear_reach import smear_only


class ReachTest(unittest.TestCase):
    def test_only_known_external_reach_failures_trigger_full_tests(self):
        reason = "incomplete reach: [check] rejected service_wiring at expression 1: "
        host = dict(name="hevc.cli.main", why=reason + "only the project itself may wire `std.sys.Host`")
        tasks = dict(name="mp4.tool.run", why=reason + "needs `std.tasks.Tasks` (`.Scheduler`)")
        report = dict(route="query-v2", scope="Reaching", listing=True, ok=False, exit_code=2,
                      listed=0, executed=0, failed=0, omitted=0, refused=2, refusals=[host, tasks])
        self.assertTrue(smear_only(report))
        for other in [dict(name="bad.blood", why="unknown test target"),
                      dict(host, name="studio.main"), dict(tasks, why=reason + "unrelated")]:
            self.assertFalse(smear_only(dict(report, refusals=[host, other])))
        for change in [dict(refused=3), dict(omitted=1), dict(failed=1), dict(listing=False), dict(ok=True)]:
            self.assertFalse(smear_only(dict(report, **change)))

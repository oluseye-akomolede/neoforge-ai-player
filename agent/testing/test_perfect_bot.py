"""Spec 4.3: every scorable task passes its scripted perfect-bot check.

These tests are the gate the lead required before any model trial. For each
task that has a success check, a PERFECT completion must be ACCEPTED and a
WRONG one REJECTED. A check that only ever accepts (or only ever rejects) is
caught here rather than in a model run.
"""
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import perfect_bot as PB
import task_suite as TS


class TestEveryTaskPassesPerfectBot(unittest.TestCase):
    def test_every_scored_task_accepts_a_perfect_completion(self):
        for t in TS.TASKS:
            if not t.decidable and not t.world_check:
                continue                      # residual gap, checked below
            with self.subTest(task=t.name):
                rec = PB.check_task(t)
                self.assertTrue(rec.accepts_perfect,
                                f"{t.name}: a perfect completion was NOT accepted "
                                f"({rec.perfect_reason})")

    def test_every_scored_task_rejects_a_wrong_completion(self):
        # The half that proves the check is a check, not a rubber stamp.
        for t in TS.TASKS:
            if not t.decidable and not t.world_check:
                continue
            with self.subTest(task=t.name):
                rec = PB.check_task(t)
                self.assertTrue(rec.rejects_wrong,
                                f"{t.name}: a WRONG completion was accepted -- "
                                f"this check would pass a bot that did nothing "
                                f"({rec.wrong_reason})")

    def test_every_scored_task_record_is_ok(self):
        for rec in PB.run_all():
            if rec.kind == "gap":
                continue
            with self.subTest(task=rec.task):
                self.assertTrue(rec.ok, f"{rec.task}: {rec}")

    def test_the_residual_gap_is_named_not_skipped(self):
        # A run must be able to report which orders it could NOT perfect-bot
        # check, so the gap is explicit rather than a quiet omission.
        self.assertEqual({t.name for t in PB.gaps()},
                         {t.name for t in TS.undecidable_tasks()})
        self.assertIn("move_to_area", {t.name for t in PB.gaps()})


class TestTheCheckersBite(unittest.TestCase):
    """Mutate a predicate and prove the perfect-bot test notices."""

    def test_open_hut_predicate_would_be_caught(self):
        # If hut_ok accepted an empty ring, build_hut's reject case would pass
        # wrongly and test_every_scored_task_rejects_a_wrong_completion reddens.
        import world_checks as WC
        orig = WC.hut_ok
        WC.hut_ok = lambda ring, above: (True, "mutant: always ok")
        try:
            t = next(t for t in TS.TASKS if t.name == "build_hut")
            rec = PB.check_task(t)
            self.assertFalse(rec.rejects_wrong,
                             "the perfect-bot check did not notice an "
                             "always-accept hut predicate")
        finally:
            WC.hut_ok = orig

    def test_clear_area_ignoring_non_air_would_be_caught(self):
        import world_checks as WC
        orig = WC.clear_area_ok
        WC.clear_area_ok = lambda blocks: (True, "mutant: always clear")
        try:
            t = next(t for t in TS.TASKS if t.name == "clear_area")
            rec = PB.check_task(t)
            self.assertFalse(rec.rejects_wrong)
        finally:
            WC.clear_area_ok = orig


if __name__ == "__main__":
    unittest.main()

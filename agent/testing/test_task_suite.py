"""Task suite coverage and decidability.

The suite's whole value is that a pass means the WORLD met the criterion. So
these tests drive the production `criteria_eval` regexes against each task's
criterion string: if a criterion does not parse, the task would settle by
l3_fallback (a model) and the suite would report a pass it cannot check.
"""
import pathlib
import re
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import criteria_eval
import task_suite
from task_suite import TASKS, UndecidableTask, settle


class TestEveryCriterionParses(unittest.TestCase):
    """A criterion `criteria_eval` cannot read is not a criterion."""

    def test_every_decidable_task_has_a_criterion(self):
        for t in task_suite.decidable_tasks():
            with self.subTest(task=t.name):
                self.assertTrue(t.criteria.strip(),
                                f"{t.name} is marked decidable with no criterion")

    def test_every_decidable_criterion_matches_a_known_pattern(self):
        # The four grammars, in the same order `_eval_clause` tries them.
        for t in task_suite.decidable_tasks():
            if t.expects_strategy == "result_text":
                continue      # decided by the result token, not the criterion
            with self.subTest(task=t.name):
                # Fill any world-derived placeholders first: the criterion the
                # eval actually settles is the filled one. Checking the raw
                # template would test a string no run ever passes to evaluate.
                c = task_suite.fill(t, {k: 0 for k in
                                        task_suite.placeholders(t)}).criteria
                matched = (
                    criteria_eval._BLOCK_PATTERN.search(c)
                    or criteria_eval._INVENTORY_PATTERN.search(c)
                    or criteria_eval._POSITION_PATTERN.search(c)
                    or "in dimension" in c.lower()
                    or any(p.search(c) for p in criteria_eval._KILLS_PATTERNS)
                )
                # NOT assertIsNotNone: the `any(...)` clause returns a bool,
                # so a non-matching criterion evaluates to False, which is not
                # None and would have passed the weaker assertion.
                self.assertTrue(
                    matched,
                    f"{t.name}'s criterion {c!r} matches NO criteria_eval "
                    "pattern, so it would settle by l3_fallback (a model)")

    def test_a_position_task_is_not_judged_by_the_block_pattern(self):
        # The block pattern is tried FIRST in criteria_eval, and it also matches
        # "block at (x,y,z)". A task whose destination reads "block at ..."
        # would therefore be settled by whichever block is there, not by the
        # bot's position. No current task does this; this guards the next one.
        for t in task_suite.decidable_tasks():
            if t.expects_strategy != "world_state":
                continue
            if "bot at" not in t.criteria.lower():
                continue
            with self.subTest(task=t.name):
                self.assertIsNone(
                    criteria_eval._BLOCK_PATTERN.search(t.criteria),
                    f"{t.name} is a position task but its criterion also "
                    "matches the block pattern, which criteria_eval tries first")


class TestUndecidableTasks(unittest.TestCase):
    def test_undecidable_tasks_have_no_criterion(self):
        # An empty criterion is what stops a model deciding the task. If one
        # ever gains a criterion, this fails so it gets a real predicate and a
        # strategy instead of silently becoming decidable.
        for t in task_suite.undecidable_tasks():
            with self.subTest(task=t.name):
                self.assertEqual(t.criteria, "",
                                 f"{t.name} has a criterion but is undecidable")

    def test_settle_refuses_an_undecidable_task(self):
        t = task_suite.undecidable_tasks()[0]
        with self.assertRaises(UndecidableTask):
            settle(t, "Evaluator", last_result_text="COMPLETED")

    def test_undecidable_tasks_are_named_in_the_summary(self):
        # The gap must appear in the report, not vanish from it.
        s = task_suite.summary([])
        self.assertEqual(set(s["undecidable"]),
                         {t.name for t in task_suite.undecidable_tasks()})
        self.assertTrue(s["undecidable_orders"])

    def test_the_four_41_orders_without_a_predicate_are_present(self):
        # These four are named in the docstring as uncheckable today. If one
        # disappears entirely, the suite silently stopped covering 4.1.
        names = {t.name for t in task_suite.undecidable_tasks()}
        for want in ("clear_area", "build_hut", "store_in_chest",
                     "survive_night"):
            self.assertIn(want, names)


class TestCoverage(unittest.TestCase):
    def test_suite_is_about_twelve_tasks(self):
        # Task 4.1 asks for ~12; 9 decidable + 5 undecidable = 14 declared,
        # which covers the list including the ones we cannot check.
        self.assertGreaterEqual(len(TASKS), 12)

    def test_every_41_order_is_mapped(self):
        # Each declared task names the 4.1 order it implements, so an order
        # cannot be dropped without this test noticing.
        mapped = {t.spec_order for t in TASKS}
        for order in ("goto coords", "chop 10 logs", "mine 16 stone",
                      "mine 3 iron ore", "craft stone pickaxe from nothing",
                      "smelt 3 iron", "clear a 5x5x5 area", "build a 5x5 hut",
                      "store items in a chest", "come to me",
                      "survive one night"):
            with self.subTest(order=order):
                self.assertTrue(
                    any(order in m or m in order for m in mapped),
                    f"4.1 order {order!r} has no task mapping it")

    def test_at_least_two_strategies_are_exercised(self):
        # A suite that is all world_state never exercises the result_text path,
        # and a bug there would be invisible.
        strategies = {t.expects_strategy for t in task_suite.decidable_tasks()}
        self.assertGreaterEqual(len(strategies), 2)


if __name__ == "__main__":
    unittest.main()


class TestWorldDerivedPlaceholders(unittest.TestCase):
    """A criterion must never be decided by a guessed or missing coordinate.

    (100,64,-200) and (0,64,0) were once literals here, invented rather than
    measured. (0,64,0) is likely spawn, so a pre-existing crafting_table could
    satisfy `placed_block` before the bot acted — a pass the bot never earned.
    """

    def test_coordinate_tasks_have_placeholders_not_literals(self):
        import task_suite as T
        for name in ("goto_coords", "placed_block"):
            t = [x for x in T.TASKS if x.name == name][0]
            self.assertTrue(T.placeholders(t),
                            f"{name} has no placeholder; its coordinate is a "
                            "literal nobody measured")

    def test_fill_substitutes_every_placeholder(self):
        import task_suite as T
        t = [x for x in T.TASKS if x.name == "goto_coords"][0]
        f = T.fill(t, {"goto_x": 212, "goto_y": 71, "goto_z": -88})
        self.assertEqual(f.criteria, "bot at (212, 71, -88)")
        self.assertNotIn("{", f.criteria)
        self.assertNotIn("{", f.order_text)

    def test_fill_raises_when_a_value_is_missing(self):
        import task_suite as T
        t = [x for x in T.TASKS if x.name == "goto_coords"][0]
        with self.assertRaises(T.UnfilledPlaceholder):
            T.fill(t, {"goto_x": 1})

    def test_a_filled_criterion_reaches_the_production_evaluator(self):
        # settle() must hand the FILLED criterion to criteria_eval, not the
        # {placeholder} template. A template reaching evaluate parses as
        # nothing and settles by l3_fallback (a model), silently.
        import task_suite as T

        class FakeCE:
            def __init__(self):
                self.seen = []

            def evaluate(self, bot, subtask, last_result_text=""):
                self.seen.append(subtask.criteria)
                return True, "world_state", "ok"

        fake = FakeCE()
        t = [x for x in T.TASKS if x.name == "goto_coords"][0]
        f = T.fill(t, {"goto_x": 212, "goto_y": 71, "goto_z": -88})
        T.settle(f, "Evaluator", "", criteria_eval=fake)
        self.assertEqual(fake.seen, ["bot at (212, 71, -88)"])
        self.assertNotIn("{", fake.seen[0])


class TestTolerancesAreStatedAndPinned(unittest.TestCase):
    """Every tolerance a verdict depends on is in the task file WITH its home,
    and the arena gate is strictly tighter than the production grader.

    The grader's numbers are literals at criteria_eval.py:176, so the pin reads
    the source. If either side drifts, this reddens -- a tolerance quoted in
    the report that the check no longer applies is worse than no number.
    """

    GRADER = pathlib.Path(__file__).resolve().parent.parent / "criteria_eval.py"

    def _grader_tolerances(self):
        src = self.GRADER.read_text()
        m = re.search(r"ok\s*=\s*\(dx \+ dz\)\s*<=\s*(\d+)\s+and\s+dy\s*<=\s*(\d+)",
                      src)
        self.assertIsNotNone(
            m, "position tolerance expression not found in criteria_eval -- the "
               "pin has drifted and the task-file number is now unverified")
        return int(m.group(1)), int(m.group(2))

    def test_task_file_matches_the_grader(self):
        horiz, vert = self._grader_tolerances()
        t = [x for x in TASKS if x.name == "goto_coords"][0]
        stated = {w: (v, s) for w, v, s in t.tolerances}
        self.assertEqual(stated["horizontal"][0], horiz)
        self.assertEqual(stated["vertical"][0], vert)
        # And each names criteria_eval as its home, not a bare number.
        for w in ("horizontal", "vertical"):
            self.assertIn("criteria_eval.py", stated[w][1])

    def test_arena_gate_is_strictly_tighter_than_the_grader(self):
        horiz, vert = self._grader_tolerances()
        import eval_world as EW
        # Vertical is per-axis vs the grader's dy<=6.
        self.assertLess(EW.ResetReport.TOLERANCE_VERTICAL, vert)
        # Horizontal is per-axis; the grader tolerates the SUM |dx|+|dz|<=horiz,
        # so 2*per-axis must stay strictly under it.
        self.assertLess(2 * EW.ResetReport.TOLERANCE_HORIZONTAL, horiz)

    def test_every_world_task_reports_the_arena_gate(self):
        for t in TASKS:
            names = {w for w, _, _ in task_suite.all_tolerances(t)}
            if t.needs_world:
                self.assertIn("arena_vertical", names, t.name)
                self.assertIn("arena_horizontal_axis", names, t.name)
            else:
                self.assertFalse(any(n.startswith("arena_") for n in names), t.name)


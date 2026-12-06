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

    def test_settle_refuses_a_world_check_task(self):
        # A world_check task carries no criteria_eval grammar (criteria is
        # empty on purpose), so settle() must refuse it rather than fall
        # through to l3_fallback and let a model decide. Its verdict is the
        # harness RCON check, not settle().
        t = task_suite.world_check_tasks()[0]
        with self.assertRaises(UndecidableTask):
            settle(t, "Evaluator", last_result_text="COMPLETED")

    def test_no_41_order_is_left_as_an_undecidable_gap(self):
        # After ruling 2 the residual gap is EMPTY: every 4.1 order is either
        # settled by criteria_eval or scored by a named world check. A new
        # undecidable task appearing here means an order regressed to a model
        # deciding it, so this guard must fail.
        self.assertEqual({t.name for t in task_suite.undecidable_tasks()},
                         set())

    def test_the_four_41_orders_are_scored_by_a_world_check(self):
        # Ruling 2: these four are NOT undecidable — the harness grades them
        # against the world. They must be in world_check_tasks(), carry a named
        # check, and NOT be in the residual undecidable set.
        by_name = {t.name: t for t in task_suite.world_check_tasks()}
        und = {t.name for t in task_suite.undecidable_tasks()}
        for want in ("clear_area", "build_hut", "store_in_chest",
                     "survive_night"):
            with self.subTest(task=want):
                self.assertIn(want, by_name)
                self.assertTrue(by_name[want].world_check)
                self.assertNotIn(want, und)

    def test_every_41_order_is_scored(self):
        # Ruling 2 in full: none of the 4.1 orders is declared impossible. Each
        # is either settled by criteria_eval or scored by a named world check,
        # so a task that is neither would be a model deciding it — a regression.
        for t in TASKS:
            with self.subTest(task=t.name):
                self.assertTrue(
                    t.decidable or bool(t.world_check),
                    f"{t.name} is neither decidable nor world-checked: it would "
                    "be settled by a model")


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


class TestWorldStateCheckDispatch(unittest.TestCase):
    """world_state_check dispatches by name; each branch is driven for real."""

    def _task(self, name):
        return next(t for t in task_suite.world_check_tasks() if t.name == name)

    def test_clear_area_pass_and_fail(self):
        t = self._task("clear_area")
        air = {(0, 0, 0): "minecraft:air", (1, 0, 0): "minecraft:cave_air"}
        ok = task_suite.world_state_check(t, {"volume": air})
        self.assertTrue(ok.satisfied)
        self.assertEqual(ok.strategy, "world_check")
        dirty = {(0, 0, 0): "minecraft:stone"}
        bad = task_suite.world_state_check(t, {"volume": dirty})
        self.assertFalse(bad.satisfied)

    def test_store_in_chest_pass(self):
        t = self._task("store_in_chest")
        r = task_suite.world_state_check(
            t, {"items_per_chest": {(1, 2, 3): 4}})
        self.assertTrue(r.satisfied)

    def test_survive_night_pass_and_fail(self):
        t = self._task("survive_night")
        ok = task_suite.world_state_check(
            t, {"start_daytime": 13000, "end_daytime": 0, "deaths": 0})
        self.assertTrue(ok.satisfied)
        died = task_suite.world_state_check(
            t, {"start_daytime": 13000, "end_daytime": 0, "deaths": 1})
        self.assertFalse(died.satisfied)

    def test_unread_reading_raises_not_false(self):
        # An unread volume is not "empty": it must raise, never pass or fail.
        import world_checks as WC
        t = self._task("clear_area")
        with self.assertRaises(WC.WorldCheckError):
            task_suite.world_state_check(t, {"volume": {}})

    def test_mined_pass_and_fail(self):
        # o1 dispatches to mined_ok: mining drops rising >= MINE_MIN passes.
        t = self._task("o1")
        ok = task_suite.world_state_check(
            t, {"start_inventory": {}, "end_inventory": {"minecraft:cobblestone": 32}})
        self.assertTrue(ok.satisfied)
        bad = task_suite.world_state_check(
            t, {"start_inventory": {"minecraft:cobblestone": 64},
                "end_inventory": {"minecraft:cobblestone": 64}})
        self.assertFalse(bad.satisfied)


class TestVagueOrders(unittest.TestCase):
    """o1/o3 are the 4.2 vague orders from the playtest: scored on outcome, and
    a clarify is a fail (an eval has no player to answer the question)."""

    def _t(self, name):
        return next(t for t in TASKS if t.name == name)

    def test_both_exist_and_are_world_checked(self):
        for name, check in (("o1", "mined"), ("o3", "return_to_box")):
            t = self._t(name)
            self.assertEqual(t.world_check, check, name)
            self.assertEqual(t.expects_strategy, "world_check")
            self.assertTrue(t.needs_world)

    def test_orders_are_the_playtest_text_with_no_coordinates(self):
        # The vagueness is the point: neither order names a coordinate, so a
        # bot cannot just copy the target out of the prompt.
        for name in ("o1", "o3"):
            order = self._t(name).order_text
            self.assertNotIn("{", order, f"{name} must not carry a placeholder")
            for tok in ("(", "-1", " 64", " 1 "):
                self.assertNotIn(tok, order, f"{name} order looks coordinate-bearing")

    def test_o3_order_matches_the_playtest_wording(self):
        self.assertEqual(self._t("o3").order_text,
                         "go to the area that you cleared")

    def test_o3_clears_first_so_the_area_it_names_exists(self):
        # "the area that you cleared" can only mean something the bot actually
        # cleared and recorded. Without a prerequisite the trial displaces the
        # bot from a harness-computed box and sends the order against work the
        # bot never did, so a pass would prove recall of nothing.
        pre = self._t("o3").prereq_order
        self.assertTrue(pre, "o3 must run the clear first (lead 12-06, Row A)")
        self.assertIn("dig out every block", pre,
                      "the prerequisite must be the real clear_area order, not "
                      "a paraphrase that the planner may not recognise")
        for ph in ("{box_x0}", "{box_y0}", "{box_z0}",
                   "{box_x1}", "{box_y1}", "{box_z1}"):
            self.assertIn(ph, pre,
                          f"the clear must name the same box the check grades; "
                          f"{ph} missing")

    def test_the_clear_uses_the_box_the_check_grades(self):
        # The prereq and the grading box must be ONE box, or the bot clears one
        # place and is graded at another.
        t = self._t("o3")
        sp = {"x": 0, "y": 118, "z": 0}
        box = {"box_x0": sp["x"] - 2, "box_y0": sp["y"] - 2, "box_z0": sp["z"] - 2,
               "box_x1": sp["x"] + 2, "box_y1": sp["y"] + 2, "box_z1": sp["z"] + 2}
        rendered = t.prereq_order.format(**box)
        for v in box.values():
            self.assertIn(str(v), rendered)

    def test_the_prerequisite_does_not_inherit_the_graded_world_check(self):
        # The prerequisite is graded only on close_status. If it inherited o3's
        # return_to_box check, report["prereq"] would carry a world-check result
        # about a box the prerequisite was never asked to return to, which reads
        # like evidence about the bot but is not.
        import run_round_trip
        t = self._t("o3")
        pre = run_round_trip._PrereqTask(t, "dig out every block in the area")
        self.assertEqual(pre.world_check, "",
                         "the prerequisite must not inherit the graded check")
        self.assertEqual(t.world_check, "return_to_box",
                         "the task under test keeps its own check")

    def test_only_o3_declares_a_prerequisite(self):
        with_pre = [t.name for t in TASKS if t.prereq_order]
        self.assertEqual(with_pre, ["o3"],
                         "a prerequisite order changes what a trial measures; "
                         "only o3 needs one")


    def test_o1_order_matches_the_playtest_wording(self):
        self.assertEqual(self._t("o1").order_text,
                         "mine all of the blocks on our current island")

    def test_a_clarify_settles_as_fail_with_cause(self):
        # The runner ends a clarify trial as fail/cause asked_to_clarify; the
        # task itself never has a criterion that a clarify could satisfy.
        t = self._t("o1")
        self.assertFalse(t.criteria)   # nothing for a clarify to "pass"


    def test_unknown_check_name_raises(self):
        from dataclasses import replace
        t = replace(self._t("o1"), world_check="nonsense")
        with self.assertRaises(UndecidableTask):
            task_suite.world_state_check(t, {})


class TestSurviveNightPredicate(unittest.TestCase):
    def setUp(self):
        import world_checks
        self.WC = world_checks

    def test_spanning_dusk_to_dawn_without_death_passes(self):
        ok, _ = self.WC.survive_night_ok(
            start_daytime=13001, end_daytime=999, deaths=0)
        self.assertTrue(ok)

    def test_death_fails(self):
        ok, why = self.WC.survive_night_ok(
            start_daytime=13001, end_daytime=999, deaths=2)
        self.assertFalse(ok)
        self.assertIn("died", why)

    def test_never_reaching_dusk_fails_even_with_no_death(self):
        # Sitting still all day must not pass by doing nothing.
        ok, why = self.WC.survive_night_ok(
            start_daytime=100, end_daytime=6000, deaths=0)
        self.assertFalse(ok)
        self.assertIn("never reached dusk", why)

    def test_not_reaching_dawn_fails(self):
        ok, why = self.WC.survive_night_ok(
            start_daytime=13001, end_daytime=15000, deaths=0)
        self.assertFalse(ok)
        self.assertIn("dawn", why)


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

    def test_digit_suffixed_box_placeholders_are_discovered_and_fillable(self):
        # box_x0/box_y1/… contain DIGITS. A [a-z_]+ placeholder regex skipped
        # them, so placeholders() saw none, and fill() raised KeyError on the
        # unfilled template — the clear_area / return_to_cleared smoke failures.
        import task_suite as T
        for name in ("clear_area", "return_to_cleared"):
            t = [x for x in T.TASKS if x.name == name][0]
            need = T.placeholders(t)
            self.assertIn("box_x0", need, f"{name} lost its box_x0 placeholder")
            self.assertIn("box_z1", need, f"{name} lost its box_z1 placeholder")
            vals = {"box_x0": 1, "box_y0": 2, "box_z0": 3,
                    "box_x1": 4, "box_y1": 5, "box_z1": 6}
            f = T.fill(t, vals)
            self.assertNotIn("{", f.order_text, f"{name} order left a brace")
            self.assertIn("(1, 2, 3)", f.order_text)
            self.assertIn("(4, 5, 6)", f.order_text)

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

    def test_all_tolerances_imports_like_the_runner(self):
        """The runner runs from agent/ with only testing/ on sys.path, so the
        eval_world import inside all_tolerances must be BARE `import
        eval_world`. A hardcoded `import testing.eval_world` raised
        ModuleNotFoundError on the first live trial (12-01) while every
        package-mode unit test stayed green. This subprocess reproduces the
        runner's mode exactly."""
        import subprocess
        import sys
        import os
        code = (
            "import sys, os;"
            "sys.path.insert(0, os.path.abspath('.'));"
            "import task_suite as TS;"
            "t=[x for x in TS.TASKS if x.name=='goto_coords'][0];"
            "print(len(TS.all_tolerances(t)))"
        )
        out = subprocess.run(
            [sys.executable, "-c", code],
            cwd=os.path.dirname(os.path.abspath(__file__)),
            capture_output=True, text=True,
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout.strip(), "4")

    def test_every_world_task_reports_the_arena_gate(self):
        for t in TASKS:
            names = {w for w, _, _ in task_suite.all_tolerances(t)}
            if t.needs_world:
                self.assertIn("arena_vertical", names, t.name)
                self.assertIn("arena_horizontal_axis", names, t.name)
            else:
                self.assertFalse(any(n.startswith("arena_") for n in names), t.name)



class SetupInventoryTest(unittest.TestCase):
    """A task whose order presupposes items must state them, or the bot is
    asked to store an empty backpack and a correct refusal grades as a fail."""

    def _task(self, name):
        return next(t for t in task_suite.world_check_tasks() if t.name == name)

    def test_store_in_chest_gives_the_bot_something_to_store(self):
        inv = self._task("store_in_chest").setup_inventory
        self.assertTrue(inv, "store_in_chest must give the bot items to store")
        total = sum(int(i.get("count", 0)) for i in inv)
        self.assertGreater(total, 0)
        for i in inv:
            self.assertIn("item_id", i)

    def test_every_given_item_has_a_count_and_id(self):
        # Shape guard: the mod's /give rejects an item without item_id, and a
        # missing count defaults to 1 -- fine, but the task should say it.
        for t in task_suite.TASKS:
            for i in t.setup_inventory:
                self.assertIn("item_id", i)
                self.assertIn("count", i)

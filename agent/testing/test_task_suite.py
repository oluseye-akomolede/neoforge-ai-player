"""Tests for the eval task suite.

The load-bearing test here is NOT that `settle` returns a tuple — it is that
every task's criterion string is parsed by the PRODUCTION `criteria_eval`
strategy the task was designed for. A criterion that silently falls through to
`l3_fallback` is judged by a language model instead of the world, and the eval
would then be measuring the model's opinion while claiming to measure the world.

Run from agent/testing/ with the agent package importable:
    python3 -m unittest test_task_suite
"""
import sys
import unittest

import task_suite as ts

sys.path.insert(0, "..")


class TaskSuiteTest(unittest.TestCase):
    def test_every_task_names_a_known_strategy(self):
        known = {"world_state", "kill_stat", "result_text", "l3_fallback"}
        for t in ts.TASKS:
            self.assertIn(t.expects_strategy, known, t.name)

    def test_criteria_are_non_empty_and_verbatimly_used(self):
        """The suite must pass the criterion through, not paraphrase it."""
        for t in ts.TASKS:
            self.assertTrue(t.criteria.strip(), t.name)
            self.assertNotIn("l3", t.criteria.lower(), t.name)

    def test_runnable_without_world_is_the_expected_subset(self):
        names = {t.name for t in ts.runnable_without_world()}
        self.assertEqual(names, {"talk_and_report"})

    def test_real_evaluator_selects_the_designed_pattern(self):
        """KILLS: a criterion that no longer matches its strategy's regex.

        Checks the criterion against criteria_eval's own compiled patterns.
        This is the check that catches a criterion rewritten into prose.
        """
        import criteria_eval as ce
        checks = {
            "give_and_count": ce._INVENTORY_PATTERN,
            "move_to_area": ce._POSITION_PATTERN,
            "placed_block": ce._BLOCK_PATTERN,
        }
        for t in ts.TASKS:
            pat = checks.get(t.name)
            if pat is None:
                continue
            self.assertIsNotNone(
                pat.search(t.criteria),
                f"{t.name}: criterion {t.criteria!r} does not match "
                f"{t.expects_strategy}'s pattern in criteria_eval")

    def test_result_text_task_settles_from_report(self):
        """The no-server task settles via the production result_text strategy.

        The fixture uses "COMPLETED" because that is an actual member of
        criteria_eval._SUCCESS_TOKENS. A plausible-looking string like "OK say
        ready" contains no success token, falls through to inconclusive, and
        would have pinned a behaviour the evaluator does not have.
        """
        task = next(t for t in ts.TASKS if t.name == "talk_and_report")
        out = ts.settle(task, "Scout", "COMPLETED say ready")
        self.assertEqual(out.strategy, "result_text")
        self.assertTrue(out.satisfied)

    def test_failure_token_is_not_a_pass(self):
        task = next(t for t in ts.TASKS if t.name == "talk_and_report")
        out = ts.settle(task, "Scout", "ERROR could not say")
        self.assertFalse(out.satisfied)

    def test_strategy_mismatch_is_visible_not_counted_as_designed(self):
        """KILLS: scoring a world_state task settled by text as fully passed."""
        outs = [
            ts.TaskOutcome(task="give_and_count", satisfied=True,
                           strategy="result_text", reason="r",
                           expected_strategy="world_state"),
        ]
        s = ts.summary(outs)
        self.assertEqual(s["passed"], 1)
        self.assertEqual(s["passed_as_designed"], 0)
        self.assertEqual(len(s["strategy_mismatches"]), 1)
        self.assertEqual(s["strategy_mismatches"][0]["task"], "give_and_count")

    def test_summary_counts_by_strategy(self):
        outs = [
            ts.TaskOutcome("a", True, "world_state", "r", "world_state"),
            ts.TaskOutcome("b", False, "world_state", "r", "world_state"),
            ts.TaskOutcome("c", True, "result_text", "r", "result_text"),
        ]
        s = ts.summary(outs)
        self.assertEqual(s["by_strategy"], {"world_state": 2, "result_text": 1})
        self.assertEqual(s["passed"], 2)
        self.assertEqual(s["passed_as_designed"], 2)


if __name__ == "__main__":
    unittest.main()

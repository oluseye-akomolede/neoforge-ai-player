"""Contracts for round_trip that do not need a cluster.

Each test names the mutant that must redden it.

KILLS:
  * plan_close matching on bot only (dropping the task-text check) ->
    test_close_matches_both_bot_and_task_text
  * counting a settlement as complete when the close was never seen ->
    test_incomplete_when_close_missing
  * reporting a result_text settlement as if it verified the world ->
    test_strategy_mismatch_is_reported_not_swallowed
  * dropping unparseable trajectory lines instead of surfacing them ->
    test_unparsed_trajectory_lines_are_counted_not_dropped
"""
import json
import pathlib
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import round_trip as RT  # noqa: E402
import task_suite as TS  # noqa: E402


class _World:
    namespace = "minecraft-test"
    pod_name = "eval-unittest"
    bot_name = "Evaluator"


def _records_jsonl(records):
    return "\n".join(json.dumps(r) for r in records) + "\n"


class CloseMatchTest(unittest.TestCase):
    def _run(self, records, needle="take 5 oak_log"):
        out = _records_jsonl(records)
        with mock.patch.object(RT, "read_trajectory", lambda w: [
                json.loads(x) for x in out.splitlines() if x.strip()]):
            return RT.wait_for_plan_close(_World(), "Evaluator", needle,
                                          timeout_s=0.01, poll_s=0.01)

    def test_close_matches_both_bot_and_task_text(self):
        """Another bot's close, or another task's close, is not this trial's."""
        recs = [
            {"type": "plan_close", "bot": "Forge", "task": "take 5 oak_log"},
            {"type": "plan_close", "bot": "Evaluator", "task": "place a table"},
            {"type": "plan_close", "bot": "Evaluator", "task": "take 5 oak_log"},
        ]
        got = self._run(recs)
        self.assertIsNotNone(got)
        self.assertEqual(got["task"], "take 5 oak_log")
        self.assertEqual(got["bot"], "Evaluator")

    def test_bot_alone_is_not_enough(self):
        recs = [{"type": "plan_close", "bot": "Evaluator", "task": "something else"}]
        self.assertIsNone(self._run(recs))


class CompletenessTest(unittest.TestCase):
    def _run_one(self, close, settled=True, strategy="world_state"):
        task = next(t for t in TS.TASKS if t.name == "give_and_count")

        class _Order:
            order_id = "42"
            text_expected = "take 5 oak_log and tell me when you have them"

        with mock.patch.object(RT.OP, "submit_order", lambda *a, **k: _Order()), \
             mock.patch.object(RT.OP, "wait_for_plan",
                               lambda *a, **k: {"found": True, "matched": True,
                                                "line": "", "waited_s": 1.0}), \
             mock.patch.object(RT, "wait_for_plan_close", lambda *a, **k: close), \
             mock.patch.object(RT, "settle_in_pod",
                               lambda *a, **k: (settled, strategy, "because")):
            return RT.run_one(_World(), task, "t1", plan_timeout_s=1, close_timeout_s=1)

    def test_incomplete_when_close_missing(self):
        rt = self._run_one(close=None)
        self.assertTrue(rt.accepted)
        self.assertFalse(rt.complete)
        self.assertTrue(any("plan_close" in e for e in rt.errors))

    def test_complete_when_every_step_observed(self):
        rt = self._run_one(close={"type": "plan_close", "bot": "Evaluator"})
        self.assertTrue(rt.complete)

    def test_strategy_mismatch_is_reported_not_swallowed(self):
        """Settled by result_text when the task wanted world_state."""
        rt = self._run_one(close={"type": "plan_close"}, strategy="result_text")
        self.assertTrue(rt.settled)
        self.assertFalse(rt.strategy_matched,
                         "a result_text settlement is NOT world coverage")


class TrajectoryReadTest(unittest.TestCase):
    def test_unparsed_trajectory_lines_are_counted_not_dropped(self):
        import subprocess
        import eval_world as EW
        stdout = '{"type":"call","bot":"Evaluator"}\n{not json\n'
        fake = mock.Mock(return_value=subprocess.CompletedProcess(
            [], 0, stdout, ""))
        # Patch the constant on the module object `read_trajectory` imports
        # from. A string target resolves lazily under read_trajectory's local
        # `from eval_world import ...`, and an ImportError there aborts every
        # test in this class — so this test's reds would have been noise.
        with mock.patch.object(RT.OP, "_exec_in_pod", fake), \
             mock.patch.object(EW, "TRAJECTORY_DIR", "/tmp/x"):
            recs = RT.read_trajectory(_World())
        self.assertEqual(len(recs), 2, "the corrupt line must survive as a record")
        self.assertIn("_unparsed", recs[1])


if __name__ == "__main__":
    unittest.main()

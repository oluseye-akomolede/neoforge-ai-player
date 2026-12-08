"""Tests for the 2026-12 slow-task stall fixes (row c8a2fa46).

Three causes are covered here; the IDLE-only/trailing-step close (R1) is
exercised end-to-end in test_dispatch_must_start.py, whose new cases 5b-5f
were added with this change. This file holds R2's impossible-criterion gate
and R3's replan token budget + truncation containment.

Every test states the mutant it kills. A test that cannot be reddened is not
evidence, so each was run against its named mutant before being kept.
"""
import unittest
from types import SimpleNamespace
from unittest import mock

import l3_planner
import plan_orchestrator


class ImpossibleCriterionGateTest(unittest.TestCase):
    """R2(b): _criterion_impossible must recognise an IN-WORLD unbreakable
    cell, not only a void position. 2026-12 build_hut: the clear ran in the
    Nether, its top layer sat on the y=124 bedrock roof, and the D2 gate never
    fired because the cell was in-world — so the plan retried to the deadline.
    """

    def _impossible(self, criteria, block):
        with mock.patch.object(plan_orchestrator, "_probe_block",
                               return_value=block):
            return plan_orchestrator._criterion_impossible("bot", criteria)

    def test_air_at_bedrock_is_reported_impossible(self):
        # KILLS: the void_air-only gate (in-world bedrock was invisible to it).
        reason = self._impossible("block at (0,124,0) is minecraft:air",
                                  "minecraft:bedrock")
        self.assertIsNotNone(reason)
        self.assertIn("cannot be made air", reason)
        self.assertIn("(0,124,0)", reason)

    def test_air_at_barrier_is_reported_impossible(self):
        reason = self._impossible("block at (0,124,0) is minecraft:air",
                                  "minecraft:barrier")
        self.assertIsNotNone(reason)

    def test_air_at_an_ordinary_block_is_not_impossible(self):
        # A breakable block left in a clear is a real failure, NOT impossible:
        # the bot can dig it. KILLS: excusing every unmet air clause.
        reason = self._impossible("block at (0,120,0) is minecraft:air",
                                  "minecraft:stone")
        self.assertIsNone(reason)

    def test_a_non_air_want_at_bedrock_is_not_impossible(self):
        # Wanted air is what is impossible at bedrock; wanting stone there is
        # an ordinary (if wrong) criterion. KILLS: keying on unbreakable alone.
        reason = self._impossible("block at (0,124,0) is minecraft:stone",
                                  "minecraft:bedrock")
        self.assertIsNone(reason)

    def test_void_position_is_still_impossible(self):
        # The pre-existing gate must not regress.
        reason = self._impossible("block at (0,-64,0) is minecraft:air",
                                  "minecraft:void_air")
        self.assertIsNotNone(reason)
        self.assertIn("outside the world", reason)


class ReplanBudgetTest(unittest.TestCase):
    """R3: the replan budget and truncation containment."""

    def test_replan_budget_matches_the_exec_peer_not_the_old_384(self):
        # A replan reply is one Subtask, the shape EXEC emits in 768. The old
        # literal 384 was the smallest budget of any L3 call and was hit
        # exactly by build_hut r4q1. KILLS: a budget left at 384 (or below the
        # EXEC peer), which the thinking block consumes before the reply.
        self.assertEqual(l3_planner._REPLAN_NUM_PREDICT,
                         l3_planner._EXEC_NUM_PREDICT)
        self.assertGreater(l3_planner._REPLAN_NUM_PREDICT, 384)

    def test_replan_budget_is_below_the_whole_plan_budget(self):
        # A replan is one subtask, not a plan: it must not borrow the PLAN
        # call's 4096. KILLS: sharing the plan budget by convenience.
        self.assertLess(l3_planner._REPLAN_NUM_PREDICT,
                        l3_planner._PLAN_NUM_PREDICT)


class ReplanTruncationIsContainedTest(unittest.TestCase):
    """R3: a truncated replan call must fail the plan honestly and fast, not
    crash the evaluator. 2026-12 build_hut r4q1: "crashed: call_replan hit the
    token limit ... done_reason=length, eval_count=384".
    """

    def _plan(self):
        subtask = SimpleNamespace(id=2, attempts=3, replans=0,
                                  error="criteria not met", criteria="x")
        return SimpleNamespace(bot="bot", status="running", subtasks=[subtask]), subtask

    def test_a_truncated_replan_fails_the_plan_not_the_process(self):
        plan, sub = self._plan()
        trunc = l3_planner.TruncatedAnswer(
            "call_replan hit the token limit before finishing "
            "(done_reason=length, eval_count=768); this is a failed call")
        with mock.patch.object(l3_planner, "call_replan", side_effect=trunc), \
             mock.patch.object(plan_orchestrator.telemetry, "push"):
            result = plan_orchestrator._replan(plan, sub, "model")
        # KILLS: letting TruncatedAnswer propagate (the evaluator then prints
        # "crashed:" and the trial stalls to the deadline). The plan must end,
        # the function must return a clean False, and status must be failed.
        self.assertFalse(result)
        self.assertEqual(plan.status, "failed")

    def test_truncation_counts_nothing_that_would_retry(self):
        # Containment, not retry: a failed call must not spend a MAX_ATTEMPTS
        # budget or a replan, or it could loop again. KILLS: treating a
        # truncation as a replan attempt.
        plan, sub = self._plan()
        trunc = l3_planner.TruncatedAnswer("cut")
        with mock.patch.object(l3_planner, "call_replan", side_effect=trunc), \
             mock.patch.object(plan_orchestrator.telemetry, "push"):
            plan_orchestrator._replan(plan, sub, "model")
        self.assertEqual(sub.replans, 0)
        self.assertEqual(sub.attempts, 3)


if __name__ == "__main__":
    unittest.main(verbosity=2)

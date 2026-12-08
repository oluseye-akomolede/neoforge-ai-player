"""Tests for the 2026-12 slow-task stall fixes (row c8a2fa46).

Three causes are covered here; the IDLE-only/trailing-step close (R1) is
exercised end-to-end in test_dispatch_must_start.py, whose new cases 5b-5f
were added with this change. This file holds R2's impossible-criterion gate
and R3's replan token budget + truncation containment.

Every test states the mutant it kills. A test that cannot be reddened is not
evidence, so each was run against its named mutant before being kept.
"""
import contextlib
import io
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

    def test_the_unbreakable_set_covers_the_genuinely_unbreakable_blocks(self):
        """Every block a survival bot truly cannot break is in the set.

        2026-12-08 review of 7ff54e2: the first cut omitted three that are
        genuinely unbreakable, so a clear holding one still false-failed. The
        trials only hit bedrock and barrier, so nothing caught it. KILLS:
        narrowing the set back to bedrock-only.
        """
        from criteria_eval import is_unbreakable
        # Anchored on an explicit list, not on the set itself: iterating
        # _UNBREAKABLE_BLOCKS cannot detect an entry going missing, because
        # the loop simply shrinks. (That mutant survived before this fix.)
        for block in ("minecraft:bedrock", "minecraft:barrier",
                      "minecraft:reinforced_deepslate", "minecraft:end_portal",
                      "minecraft:end_portal_frame", "minecraft:spawner",
                      "minecraft:mob_spawner", "minecraft:command_block",
                      "minecraft:chain_command_block",
                      "minecraft:repeating_command_block",
                      "minecraft:structure_block", "minecraft:structure_void",
                      "minecraft:jigsaw", "minecraft:light",
                      "minecraft:moving_piston", "minecraft:nether_portal"):
            with self.subTest(block=block):
                self.assertTrue(is_unbreakable(block), block)
        # And an ordinary block is still breakable: the set must not widen into
        # nonsense that would excuse real work.
        for block in ("minecraft:stone", "minecraft:dirt", "minecraft:oak_log"):
            with self.subTest(block=block):
                self.assertFalse(is_unbreakable(block), block)

    def test_both_spawner_spellings_are_unbreakable(self):
        """The id the guard is handed is the `block_at` spelling.

        2026-12-08, live test server: `setblock ... minecraft:spawner` then
        `data get block` reports id "minecraft:mob_spawner" (the registry id),
        but `block_at` (Java block name) reports "minecraft:spawner". The
        criteria compare against block_at output, so accepting only the
        registry spelling would silently never match a real spawner -- the
        same class of bug as omitting it. KILLS: dropping either spelling.
        """
        from criteria_eval import is_unbreakable
        self.assertTrue(is_unbreakable("minecraft:spawner"))
        self.assertTrue(is_unbreakable("minecraft:mob_spawner"))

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


class ReplanPromptBoundTest(unittest.TestCase):
    """R3: the failure text that rides into the replan prompt is bounded.

    Measured 2026-12-08 over 105 replan calls: the healthy ones had a prompt of
    ~520-760 tokens and a reply of 58-273; the two that died had a prompt of
    ~6.1k (the whole per-cell build_hut error) and hit the cap. A bigger budget
    alone would spend tokens on a prompt that cannot work, so the prompt is
    bounded too and a replan fails fast.
    """

    def test_a_long_error_is_elided_but_keeps_both_ends(self):
        head = "first cause: block at (0,124,0) is minecraft:bedrock"
        tail = "FAILED after 343 cells"
        err = head + "\n" + ("x" * 8000) + "\n" + tail
        out = l3_planner._bound_error(err)
        # KILLS: passing the error through unchanged (the 6.1k prompt), and
        # truncating only the tail (which loses the verdict).
        self.assertLessEqual(len(out), l3_planner._REPLAN_MAX_ERROR_CHARS + 80)
        self.assertIn(head, out)
        self.assertIn(tail, out)
        self.assertIn("elided", out)

    def test_a_short_error_is_returned_unchanged(self):
        err = "holdings 2/3 of minecraft:iron_ingot"
        self.assertEqual(l3_planner._bound_error(err), err)

    def test_no_error_keeps_its_old_handling(self):
        # call_replan maps falsy to "(unknown)"; None must stay falsy.
        self.assertFalse(l3_planner._bound_error(None))

    def test_the_prompt_actually_uses_the_bounded_error(self):
        """The bound must be on the real path, not a helper nobody calls.

        Renders the real system prompt with a 9k error and checks the rendered
        text is bounded — a test of the call site, not a twin of it.
        """
        err = "E" * 9000
        sub = plan_orchestrator.Subtask(id=2, description="d", criteria="x",
                                        status="failed", attempts=3, error=err)
        plan = plan_orchestrator.Plan(
            task="t", bot="b", created_at="2026-12-08T00:00:00",
            status="executing", subtasks=[sub], current_subtask_id=2)
        captured = {}

        def fake_post(path, body, timeout=None):
            captured["sys"] = body["messages"][0]["content"]
            raise RuntimeError("stop after capture")

        with mock.patch.object(l3_planner, "l3_post", side_effect=fake_post):
            try:
                l3_planner.call_replan("m", plan, sub)
            except Exception as e:  # noqa: BLE001 - the exchange is what matters
                if "sys" not in captured:
                    self.fail(f"never reached l3_post: {type(e).__name__}: {e}")
        self.assertIn("elided", captured["sys"])
        self.assertNotIn("E" * 2000, captured["sys"])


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


class DispatchFailureIsVisibleTest(unittest.TestCase):
    """A failed L3 dispatch must leave a log line naming the directive kind.

    2026-12 smelt_iron r4q5/r3q3: subtask 2's directive returned a FAILED
    string and NOTHING was printed, so the trial log could not say what
    subtask 2 had asked for (2 of 3 smelt fails unexplained). The wrapper
    around _l3_orchestrator_dispatch logs kind + result.
    """

    @staticmethod
    def _load_agent():
        # agent.py imports psycopg2/uvicorn at module scope; load it with the
        # same stubs test_worked_area_memory uses, so the REAL methods run.
        import test_worked_area_memory as _twa  # installs the stubs on import
        import agent
        return agent

    def _runner(self):
        agent = self._load_agent()
        r = object.__new__(agent.BotRunner)
        r.name = "scout"
        r._l3_orchestrator_dispatch_impl = mock.Mock(
            return_value="FAILED PROVISION_TERMINAL no iron")
        return r

    def test_a_failed_dispatch_logs_the_kind_and_result(self):
        # KILLS: forwarding the FAILED string without logging it.
        agent = self._load_agent()
        r = self._runner()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            out = agent.BotRunner._l3_orchestrator_dispatch(
                r, {"kind": "PROVISION", "target": "iron"})
        self.assertEqual(out, "FAILED PROVISION_TERMINAL no iron")
        printed = buf.getvalue()
        self.assertIn("kind=PROVISION", printed)
        self.assertIn("FAILED PROVISION_TERMINAL", printed)

    def test_a_successful_dispatch_logs_nothing(self):
        # The line must be failure-only: logging every dispatch would flood
        # the trial log and bury the real signal.
        agent = self._load_agent()
        r = self._runner()
        r._l3_orchestrator_dispatch_impl = mock.Mock(return_value="COMPLETED MINE")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            out = agent.BotRunner._l3_orchestrator_dispatch(
                r, {"kind": "MINE"})
        self.assertEqual(out, "COMPLETED MINE")
        self.assertEqual(buf.getvalue(), "")

    def test_logging_cannot_change_the_returned_result(self):
        # The wrapper is a passthrough: even a directive that makes the log
        # call itself fail must return the original result unchanged.
        agent = self._load_agent()
        r = self._runner()
        with mock.patch("builtins.print", side_effect=RuntimeError("boom")):
            out = agent.BotRunner._l3_orchestrator_dispatch(
                r, {"kind": "PROVISION"})
        self.assertEqual(out, "FAILED PROVISION_TERMINAL no iron")


if __name__ == "__main__":
    unittest.main(verbosity=2)


class UnrequestedDimensionTravelTest(unittest.TestCase):
    """Spec forbid-unrequested-dimension-travel (row 5192c8eb / f015ab39):
    a plan must not gain cross-dimension travel the order did not ask for,
    and a coordinate-grounded step must not be run in another dimension.

    2026-12 build_hut r4q1/r4q5: the bot TELEPORTed to the Nether for quartz,
    never returned, and the clear at (0,118,0) — grounded in the Nether, where
    y=124 is the roof — looped in the overworld.
    """

    MAIN = "minecraft:overworld"

    def _status(self, dim):
        return mock.patch.object(plan_orchestrator, "_current_dimension",
                                 return_value=dim)

    # --- the drop ---------------------------------------------------------

    def test_unrequested_nether_teleport_is_dropped(self):
        # KILLS: dispatching every TELEPORT the planner emits.
        d = {"kind": "TELEPORT", "x": 0, "y": 70, "z": 0,
             "extra": {"dimension": "minecraft:the_nether"}}
        kept, dropped = plan_orchestrator._drop_unrequested_travel(
            [d], "Build a 5x5 hut", self.MAIN)
        self.assertEqual(kept, [])
        self.assertEqual(dropped, [d])

    def test_requested_nether_teleport_is_kept(self):
        # The rule is "unrequested", not "no travel". KILLS: dropping all travel.
        d = {"kind": "TELEPORT", "x": 0, "y": 70, "z": 0,
             "extra": {"dimension": "minecraft:the_nether"}}
        kept, dropped = plan_orchestrator._drop_unrequested_travel(
            [d], "Get to the nether and mine glowstone", self.MAIN)
        self.assertEqual(kept, [d])
        self.assertEqual(dropped, [])

    def test_same_dimension_teleport_is_kept(self):
        d = {"kind": "TELEPORT", "x": 5, "y": 70, "z": 5,
             "extra": {"dimension": self.MAIN}}
        kept, dropped = plan_orchestrator._drop_unrequested_travel(
            [d], "Walk to the hill", self.MAIN)
        self.assertEqual(kept, [d])

    def test_short_dimension_name_in_the_order_counts_as_named(self):
        d = {"kind": "TELEPORT", "x": 0, "y": 70, "z": 0,
             "extra": {"dimension": "minecraft:the_nether"}}
        kept, _ = plan_orchestrator._drop_unrequested_travel(
            [d], "go nether-side and bring me quartz", self.MAIN)
        self.assertEqual(kept, [d])

    def test_the_rest_of_the_step_survives_a_dropped_travel(self):
        tele = {"kind": "TELEPORT", "x": 0, "y": 70, "z": 0,
                "extra": {"dimension": "minecraft:the_nether"}}
        mine = {"kind": "MINE", "target": "minecraft:quartz", "count": 10}
        kept, dropped = plan_orchestrator._drop_unrequested_travel(
            [tele, mine], "Build a hut", self.MAIN)
        self.assertEqual(kept, [mine])
        self.assertEqual(dropped, [tele])

    def test_unknown_current_dimension_drops_nothing(self):
        # An unreadable position must not be read as "any travel is wrong".
        d = {"kind": "TELEPORT", "x": 0, "y": 70, "z": 0,
             "extra": {"dimension": "minecraft:the_nether"}}
        kept, dropped = plan_orchestrator._drop_unrequested_travel([d], "hut", "")
        self.assertEqual(kept, [d])
        self.assertEqual(dropped, [])

    # --- the grounding record --------------------------------------------

    def test_grounding_is_recorded_once_and_not_rewritten(self):
        # KILLS: re-stamping on every attempt (the record would follow the bot
        # and the guard could never fire).
        d = {"kind": "BUILD", "x": 0, "y": 118, "z": 0, "target": "clear"}
        plan_orchestrator._record_grounding([d], "minecraft:the_nether")
        plan_orchestrator._record_grounding([d], self.MAIN)
        self.assertEqual(d[plan_orchestrator._GROUNDED_DIM_KEY],
                         "minecraft:the_nether")

    def test_grounding_is_skipped_when_dimension_is_unknown(self):
        d = {"kind": "BUILD", "x": 0, "y": 118, "z": 0}
        plan_orchestrator._record_grounding([d], "")
        self.assertNotIn(plan_orchestrator._GROUNDED_DIM_KEY, d)

    def test_nether_grounded_clear_in_overworld_is_a_mismatch(self):
        # The exact 2026-12 shape. KILLS: judging a foreign-dimension step.
        d = {"kind": "BUILD", "x": 0, "y": 118, "z": 0,
             plan_orchestrator._GROUNDED_DIM_KEY: "minecraft:the_nether"}
        reason = plan_orchestrator._dimension_mismatch([d], self.MAIN)
        self.assertIsNotNone(reason)
        self.assertIn("minecraft:the_nether", reason)
        self.assertIn("minecraft:overworld", reason)

    def test_same_dimension_step_has_no_mismatch(self):
        d = {"kind": "BUILD", "x": 0, "y": 118, "z": 0,
             plan_orchestrator._GROUNDED_DIM_KEY: self.MAIN}
        self.assertIsNone(plan_orchestrator._dimension_mismatch([d], self.MAIN))

    def test_ungrounded_step_has_no_mismatch(self):
        d = {"kind": "BUILD", "x": 0, "y": 118, "z": 0}
        self.assertIsNone(plan_orchestrator._dimension_mismatch([d], self.MAIN))

    def test_unknown_current_dimension_has_no_mismatch(self):
        d = {"kind": "BUILD", "x": 0, "y": 118, "z": 0,
             plan_orchestrator._GROUNDED_DIM_KEY: "minecraft:the_nether"}
        self.assertIsNone(plan_orchestrator._dimension_mismatch([d], ""))

    def test_a_bare_mine_is_not_a_coordinate_step(self):
        # A local search MINE carries no coordinates and is fine anywhere.
        # KILLS: treating every MINE as coordinate-bound.
        self.assertFalse(plan_orchestrator._is_coordinate_step(
            [{"kind": "MINE", "target": "minecraft:stone"}]))

    def test_a_mine_at_coordinates_is_a_coordinate_step(self):
        self.assertTrue(plan_orchestrator._is_coordinate_step(
            [{"kind": "MINE", "target": "minecraft:stone", "x": 3, "y": 40, "z": 3}]))

"""store-in-chest-followups (spec 04c414b): the three follow-up requirements.

(a) A coordinate-free store binds to the container the plan placed.
(b1) A failed named place is not re-issued unchanged.
(b2) A container the bot already holds is not crafted.

Each test names the wrong implementation it catches (KILLS:), because a test
that only proves the helper text is not proof the path takes the decision.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_agent_script_branch  # noqa: F401  (installs agent.py's stub imports)
import plan_orchestrator as po
import l3_planner
from plan_schema import Plan, Subtask


def _plan(meta=None, subtasks=None, current=1):
    return Plan(
        task="store items in chest",
        bot="builder",
        created_at="2026-12-14T00:00:00",
        status="executing",
        subtasks=subtasks or [Subtask(id=1, description="place chest", criteria="")],
        current_subtask_id=current,
        meta=dict(meta or {}),
    )




class _Resp:
    """Minimal requests.Response stand-in for l3_post stubs."""
    def __init__(self, body):
        self._body = body

    def raise_for_status(self):
        pass

    def json(self):
        return self._body


class TestCoordinateFreeStoreBindsToPlanPlacedChest(unittest.TestCase):
    """(a) A coordinate-free store binds to the container the plan placed."""

    def test_coordless_store_gets_placed_at_from_plan_placed_chest(self):
        """KILLS: leaving a coordless store with no `placed_at`, so Java takes
        the first registry container (the r3a5 barrel) instead of the chest the
        plan placed at 1,118,0."""
        sub1 = Subtask(id=1, description="place chest", criteria="",
                       directives=[{"kind": "CONTAINER_PLACE",
                                    "target": "minecraft:chest",
                                    "x": 1, "y": 118, "z": 0}])
        store = Subtask(id=2, description="store cobblestone",
                        criteria="", directives=[])
        plan = _plan(subtasks=[sub1, store], current=2)
        out = po._attach_plan_placed_pos(
            plan, store,
            [{"kind": "CONTAINER_STORE", "target": "minecraft:cobblestone",
              "count": 16}])
        self.assertEqual(len(out), 1)
        extra = out[0].get("extra") or {}
        self.assertEqual(extra.get("placed_at"), "1 118 0")

    def test_store_carrying_its_own_coords_is_untouched(self):
        """KILLS: overwriting a located store's x/y/z extra path (3a) with the
        plan-placed fallback — the store that names its own position keeps it."""
        sub1 = Subtask(id=1, description="place chest", criteria="",
                       directives=[{"kind": "CONTAINER_PLACE",
                                    "target": "minecraft:chest",
                                    "x": 1, "y": 118, "z": 0}])
        plan = _plan(subtasks=[sub1])
        d = {"kind": "CONTAINER_STORE", "target": "minecraft:cobblestone",
             "count": 16, "x": 5, "y": 64, "z": 5}
        out = po._attach_plan_placed_pos(plan, plan.subtasks[0], [d])
        self.assertIs(out[0], d)
        self.assertNotIn("placed_at", (out[0].get("extra") or {}))

    def test_no_place_in_plan_leaves_the_store_as_is(self):
        """KILLS: inventing a placed_at when the plan has no CONTAINER_PLACE —
        the spec says that is today's behaviour (no placed_at, Java picks)."""
        plan = _plan()
        d = {"kind": "CONTAINER_STORE", "target": "minecraft:cobblestone",
             "count": 16}
        out = po._attach_plan_placed_pos(plan, plan.subtasks[0], [d])
        self.assertEqual(out[0], d)

    def test_place_and_store_in_one_step_uses_that_place(self):
        """KILLS: only looking at other subtasks — a place and a coordless store
        in the same step list must use the place's position too."""
        plan = _plan()
        step = [
            {"kind": "CONTAINER_PLACE", "target": "minecraft:chest",
             "x": 3, "y": 70, "z": -2},
            {"kind": "CONTAINER_STORE", "target": "minecraft:cobblestone",
             "count": 4},
        ]
        out = po._attach_plan_placed_pos(plan, plan.subtasks[0], step)
        self.assertEqual((out[1].get("extra") or {}).get("placed_at"), "3 70 -2")
        self.assertEqual(out[0], step[0])


class TestFailedNamedPlaceNotReissued(unittest.TestCase):
    """(b1) A failed named place is not re-issued unchanged."""

    def test_named_place_key_reads_all_three_or_none(self):
        self.assertEqual(
            po._named_place_key({"kind": "CONTAINER_PLACE",
                                 "x": 28, "y": 133, "z": 18}),
            (28, 133, 18))
        self.assertIsNone(po._named_place_key(
            {"kind": "CONTAINER_PLACE", "x": 28, "y": 133}))
        self.assertIsNone(po._named_place_key(
            {"kind": "CONTAINER_STORE", "x": 1, "y": 2, "z": 3}))

    def test_place_failure_reason_reads_the_wrapper_text(self):
        """KILLS: reading the criteria text (which never says 'not air' for an
        out-of-reach place) instead of the wrapper's FAILED line."""
        self.assertEqual(
            po._place_failure_reason(
                "FAILED CONTAINER_PLACE cannot place container at 28, 133, "
                "18: position is not air"),
            "position is not air")
        self.assertEqual(
            po._place_failure_reason(
                "FAILED CONTAINER_PLACE cannot place container at 1, 118, 0: "
                "out of reach"),
            "out of reach")
        self.assertIsNone(po._place_failure_reason("COMPLETED CONTAINER_PLACE"))
        self.assertIsNone(po._place_failure_reason(
            "FAILED CONTAINER_PLACE cannot place container at 1, 2, 3: "
            "interrupted"))

    def test_reissued_place_is_dropped_after_a_failure(self):
        """KILLS: re-dispatching the identical CONTAINER_PLACE after it failed
        'position is not air' (r3a3: eight sends at 28,133,18 / 28,132,18)."""
        plan = _plan()
        sub = plan.subtasks[0]
        po._record_failed_place(plan, (28, 133, 18))
        plan.meta.setdefault("failed_named_place_reason", {})["28,133,18"] = \
            "position is not air"
        d = {"kind": "CONTAINER_PLACE", "target": "minecraft:chest",
             "x": 28, "y": 133, "z": 18}
        kept = po._block_reissued_named_place(plan, sub, [d])
        self.assertEqual(kept, [])

    def test_a_move_before_the_same_place_is_allowed(self):
        """KILLS: dropping a retry that first moves the bot into reach — the
        spec's out-of-reach scenario fixes it exactly this way."""
        plan = _plan()
        sub = plan.subtasks[0]
        po._record_failed_place(plan, (1, 118, 0))
        plan.meta.setdefault("failed_named_place_reason", {})["1,118,0"] = \
            "out of reach"
        step = [
            {"kind": "GOTO", "target": "1 118 -2"},
            {"kind": "CONTAINER_PLACE", "target": "minecraft:chest",
             "x": 1, "y": 118, "z": 0},
        ]
        kept = po._block_reissued_named_place(plan, sub, step)
        self.assertEqual(len(kept), 2)

    def test_cap_reached_fails_naming_position_and_reason(self):
        """KILLS: unbounded retries — after MAX_PLACE_REPLAN_ATTEMPTS the
        subtask fails naming the position and the reason."""
        plan = _plan()
        sub = plan.subtasks[0]
        for _ in range(po.MAX_PLACE_REPLAN_ATTEMPTS):
            po._record_failed_place(plan, (28, 133, 18))
        plan.meta.setdefault("failed_named_place_reason", {})["28,133,18"] = \
            "position is not air"
        d = {"kind": "CONTAINER_PLACE", "target": "minecraft:chest",
             "x": 28, "y": 133, "z": 18}
        msg = po._cap_reached_named_place(plan, sub, [d])
        self.assertIsNotNone(msg)
        self.assertIn("28,133,18", msg)
        self.assertIn("position is not air", msg)

    def test_under_the_cap_does_not_fail(self):
        plan = _plan()
        sub = plan.subtasks[0]
        po._record_failed_place(plan, (28, 133, 18))
        d = {"kind": "CONTAINER_PLACE", "target": "minecraft:chest",
             "x": 28, "y": 133, "z": 18}
        self.assertIsNone(po._cap_reached_named_place(plan, sub, [d]))


class TestHeldContainerNotCrafted(unittest.TestCase):
    """(b2) A container the bot already holds is not crafted."""

    def test_drops_craft_of_a_container_already_held(self):
        """KILLS: keeping CRAFT chest before CONTAINER_PLACE chest while the
        bot already carries a chest (r3a5: the CRAFT detour lost reach)."""
        ws = "holdings: minecraft:chestx1(carried), minecraft:cobblestonex16"
        directives = [
            {"kind": "CRAFT", "target": "minecraft:chest", "count": 1},
            {"kind": "CONTAINER_PLACE", "target": "minecraft:chest",
             "x": 1, "y": 118, "z": 0},
        ]
        out = l3_planner._drop_craft_for_held_container(directives, ws)
        self.assertEqual([d["kind"] for d in out], ["CONTAINER_PLACE"])

    def test_keeps_craft_when_the_bot_holds_none(self):
        """KILLS: dropping the CRAFT unconditionally — without the chest the
        bot must still craft one."""
        ws = "holdings: minecraft:cobblestonex16"
        directives = [
            {"kind": "CRAFT", "target": "minecraft:chest", "count": 1},
            {"kind": "CONTAINER_PLACE", "target": "minecraft:chest",
             "x": 1, "y": 118, "z": 0},
        ]
        out = l3_planner._drop_craft_for_held_container(directives, ws)
        self.assertEqual([d["kind"] for d in out], ["CRAFT", "CONTAINER_PLACE"])

    def test_keeps_craft_when_it_is_not_followed_by_a_place(self):
        """KILLS: dropping a CRAFT that has no CONTAINER_PLACE of the same
        target after it — the scenario is scoped to the place pair."""
        ws = "holdings: minecraft:chestx1(carried)"
        directives = [{"kind": "CRAFT", "target": "minecraft:chest", "count": 1}]
        out = l3_planner._drop_craft_for_held_container(directives, ws)
        self.assertEqual([d["kind"] for d in out], ["CRAFT"])

    def test_held_counts_parse_both_holdings_and_carried(self):
        ws = ("carried=[1x minecraft:chest, 16x minecraft:cobblestone]\n"
              "holdings: minecraft:cobblestonex16")
        counts = l3_planner._held_item_counts(ws)
        self.assertGreaterEqual(counts.get("minecraft:chest", 0), 1)
        self.assertGreaterEqual(counts.get("minecraft:cobblestone", 0), 16)


class StepWiringTest(unittest.TestCase):
    """The helper tests above prove the helpers; these drive the REAL _step
    (L3 and dispatch stubbed) so a deleted call site in _step reddens them."""

    def _drive_step(self, plan, sub, exec_rets, dispatch_rets):
        from unittest import mock as _m
        it = iter(exec_rets)
        dit = iter(dispatch_rets)
        dispatched = []

        def fake_exec(**kw):
            return (next(it), "call-1")

        def fake_dispatch(d):
            dispatched.append(dict(d))
            return next(dit)

        with _m.patch.object(po.l3_planner, "call_exec", side_effect=fake_exec), \
             _m.patch.object(po.plan_store, "write"), \
             _m.patch.object(po.telemetry, "push"), \
             _m.patch.object(po, "evaluate_criteria",
                             return_value=(False, "block at (28,133,18) is minecraft:air", "pending")), \
             _m.patch.object(po, "_provision_materials",
                             side_effect=lambda bot, ds, crit: ds):
            ok = po._step(plan, sub, "m", fake_dispatch, lambda: "world",
                          dim_list=[], cancel_event=None)
        return ok, dispatched

    def test_step_attaches_placed_at_to_a_coordless_store(self):
        """KILLS: the _attach_plan_placed_pos call in _step being deleted --
        the store reaches dispatch without placed_at and Java takes the wrong."""
        sub1 = Subtask(id=1, description="place chest", criteria="",
                       directives=[{"kind": "CONTAINER_PLACE", "target": "minecraft:chest",
                                    "x": 1, "y": 118, "z": 0}])
        sub1.status = "completed"
        sub2 = Subtask(id=2, description="store cobblestone", criteria="")
        plan = _plan(subtasks=[sub1, sub2], current=2)
        ok, dispatched = self._drive_step(
            plan, sub2,
            [[{"kind": "CONTAINER_STORE", "target": "minecraft:cobblestone", "count": 16}]],
            ["COMPLETED CONTAINER_STORE items_stored=16"])
        self.assertEqual(len(dispatched), 1)
        self.assertEqual((dispatched[0].get("extra") or {}).get("placed_at"), "1 118 0")

    def test_step_refuses_a_reissued_failed_named_place(self):
        """KILLS: the _block_reissued_named_place guard being skipped in _step:
        the same 28,133,18 place is dispatched a second time verbatim."""
        plan = _plan()
        sub = plan.subtasks[0]
        # First attempt dispatches and fails with the wrapper's place reason.
        ok1, d1 = self._drive_step(
            plan, sub,
            [[{"kind": "CONTAINER_PLACE", "target": "minecraft:chest",
               "x": 28, "y": 133, "z": 18}]],
            ["FAILED CONTAINER_PLACE cannot place container at 28, 133, 18: position is not air"])
        self.assertEqual(len(d1), 1, "first attempt must dispatch the place")
        # Second attempt: the planner re-issues the identical place.
        sub.attempts = 0  # isolate the guard from the attempt cap
        ok2, d2 = self._drive_step(
            plan, sub,
            [[{"kind": "CONTAINER_PLACE", "target": "minecraft:chest",
               "x": 28, "y": 133, "z": 18}]],
            ["FAILED CONTAINER_PLACE cannot place container at 28, 133, 18: position is not air"])
        self.assertEqual(d2, [], "the identical named place must NOT be re-dispatched")
        self.assertIn("28,133,18", sub.error or "")


class CallExecWiringTest(unittest.TestCase):
    """(b2) through the REAL call_exec: the fold drops the held-container CRAFT."""

    def _call_exec_with(self, directives, world_state):
        import json as _json
        from unittest import mock as _m
        body = {"message": {"content": _json.dumps({"directives": directives})},
                "done_reason": "stop", "eval_count": 10, "prompt_eval_count": 10}
        with _m.patch.object(l3_planner, "l3_post", return_value=_Resp(body)), \
             _m.patch.object(l3_planner, "script_mode", return_value=(False, "no")):
            out, _cid = l3_planner.call_exec(
                "m", _plan(), _plan().subtasks[0],
                world_state_summary=world_state, previous_error=None, dimensions=None)
        return out

    def test_call_exec_drops_craft_when_chest_held(self):
        """KILLS: the _drop_craft_for_held_container call site being deleted in
        call_exec before the fold -- the CRAFT reaches the runner again."""
        out = self._call_exec_with(
            [{"kind": "CRAFT", "target": "minecraft:chest", "count": 1},
             {"kind": "CONTAINER_PLACE", "target": "minecraft:chest",
              "x": 1, "y": 118, "z": 0}],
            "holdings: minecraft:chestx1(carried), minecraft:cobblestonex16(carried)")
        # After the fold the pair is either two directives or a SKILL whose
        # children hold the CRAFT. Flatten both shapes and assert no CRAFT.
        kinds = []
        for d in out:
            kinds.append(d.get("kind"))
            for c in ((d.get("extra") or {}).get("spec") or {}).get("children", []):
                kinds.append(c.get("kind"))
        self.assertNotIn("CRAFT", kinds, f"CRAFT survived call_exec: {out}")

    def test_call_exec_keeps_craft_when_chest_absent(self):
        out = self._call_exec_with(
            [{"kind": "CRAFT", "target": "minecraft:chest", "count": 1},
             {"kind": "CONTAINER_PLACE", "target": "minecraft:chest",
              "x": 1, "y": 118, "z": 0}],
            "holdings: minecraft:cobblestonex16(carried)")
        kinds = []
        for d in out:
            kinds.append(d.get("kind"))
            for c in ((d.get("extra") or {}).get("spec") or {}).get("children", []):
                kinds.append(c.get("kind"))
        self.assertIn("CRAFT", kinds, f"CRAFT was dropped with no chest held: {out}")


if __name__ == "__main__":
    unittest.main()

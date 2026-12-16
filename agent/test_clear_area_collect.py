"""clear-collects-drops-for-mining-order (spec 917934f): a clear done on behalf
of a mining-type order carries `extra.collect = "drops"` so the mod delivers
the removed blocks' drops (o1 x5 0/5: the clear deleted blocks, inventory
stayed empty).

The runner-shaped fixture is the lesson from r20: the plan the runner promotes
carries NO directives (subtask.directives is assigned only after the exec
call). Every _step test here promotes a plan with empty directives and stubs
`l3_planner.call_exec`.

The discriminator is the promoted reading only (`plan.meta["promoted_from_clarify"]`
with `bound_kind == "clear_area"`), never the order text.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_agent_script_branch  # noqa: F401  (installs agent.py's stub imports)
import plan_orchestrator as po
from plan_schema import Plan, Subtask


def _reading(**kw):
    r = {"what": "a small patch of ground around me",
         "bound": "a 16x16 block patch", "bound_kind": "clear_area",
         "size": 16, "height": 4, "raw_bound_kind": "clear_area"}
    r.update(kw)
    return r


def _promoted_plan(reading, bot="Evaluator", task="clear a patch"):
    """The plan shape the runner's promotion produces: subtasks with NO
    directives, the reading stored on plan.meta, as execute_task does at :504."""
    return Plan(
        task=task, bot=bot,
        created_at="2026-12-15T00:00:00", status="executing",
        subtasks=[Subtask(id=1, description="dig the patch",
                          criteria="")],
        current_subtask_id=1,
        meta={"promoted_from_clarify": dict(reading)})


def _unpromoted_plan(bot="Evaluator", task="clear a patch"):
    return Plan(
        task=task, bot=bot,
        created_at="2026-12-15T00:00:00", status="executing",
        subtasks=[Subtask(id=1, description="dig the patch",
                          criteria="")],
        current_subtask_id=1,
        meta={})


class MarkClearCollectTest(unittest.TestCase):

    FEET = (10, 64, -7)

    def _drive(self, plan, exec_directives, feet=FEET):
        import unittest.mock as mock
        dispatched = []

        def fake_exec(**kw):
            return (list(exec_directives), "call-1")

        def fake_dispatch(d):
            dispatched.append(dict(d))
            return "FAILED BUILD: test stops after first dispatch"

        with mock.patch.object(po.l3_planner, "call_exec", side_effect=fake_exec), \
             mock.patch.object(po.plan_store, "write"), \
             mock.patch.object(po.telemetry, "push"), \
             mock.patch.object(po, "_provision_materials",
                               side_effect=lambda bot, ds, crit: ds), \
             mock.patch.object(po, "_bot_feet_cell",
                               return_value=feet), \
             mock.patch.object(po, "evaluate_criteria",
                               return_value=(False, "not done", "pending")):
            po._step(plan, plan.subtasks[0], "m", fake_dispatch,
                     lambda: "world", dim_list=[], cancel_event=None)
        return dispatched

    def test_synthesised_clear_on_a_promoted_clear_area_plan_is_marked(self):
        """Runner shape: empty directives at promotion, the exec call returns a
        MINE the rewrite turns into a BUILD clear. KILLS: dropping the marker
        in _step, or marking before the rewrite (the MINE is not a clear)."""
        plan = _promoted_plan(_reading())
        self.assertEqual(plan.subtasks[0].directives, [],
                         "fixture must be the runner shape: no directives at promotion")
        dispatched = self._drive(
            plan, [{"kind": "MINE", "target": "minecraft:grass_block", "count": 1}])
        self.assertEqual(len(dispatched), 1)
        d = dispatched[0]
        self.assertEqual(d["kind"], "BUILD")
        self.assertEqual(d["target"], "clear")
        self.assertEqual((d.get("extra") or {}).get("collect"), "drops")

    def test_planners_own_clear_on_a_promoted_clear_area_plan_is_marked(self):
        """The planner emitted BUILD clear itself (o1o2/o1o3/o1o5): no MINE
        to rewrite, but the clear is still on a promoted clear_area plan."""
        plan = _promoted_plan(_reading())
        dispatched = self._drive(plan, [
            {"kind": "BUILD", "target": "clear", "x": -8, "y": 118, "z": -8,
             "extra": {"size": 16, "height": 8, "depth": 16}}])
        self.assertEqual(len(dispatched), 1)
        d = dispatched[0]
        self.assertEqual(d["kind"], "BUILD")
        self.assertEqual(d["target"], "clear")
        self.assertEqual((d.get("extra") or {}).get("collect"), "drops")

    def test_a_clear_on_a_plan_not_promoted_from_clear_area_is_not_marked(self):
        """Spec: no promoted reading, or a reading whose bound_kind is not
        clear_area, keeps today's clear (no drops)."""
        for reading in (None, _reading(bound_kind="build_here"),
                        _reading(bound_kind="gather"),
                        _reading(bound_kind="go_to"),
                        _reading(bound_kind="other")):
            with self.subTest(bound_kind=(reading or {}).get("bound_kind")):
                plan = (_unpromoted_plan() if reading is None
                        else _promoted_plan(reading))
                dispatched = self._drive(plan, [
                    {"kind": "BUILD", "target": "clear", "x": -8, "y": 118,
                     "z": -8,
                     "extra": {"size": 16, "height": 8, "depth": 16}}])
                self.assertEqual(len(dispatched), 1)
                d = dispatched[0]
                self.assertEqual(d["kind"], "BUILD")
                self.assertEqual(d["target"], "clear")
                self.assertNotIn("collect", d.get("extra") or {})

    def test_mark_survives_the_directive_pipeline(self):
        """Spec: _repair_directive and _apply_order_volume MUST NOT drop the
        mark. Drive the real _step with the real _repair_directive and an
        order text naming a matching box, so _apply_order_volume re-origins
        the directive and rebuilds its extra."""
        # height 8 + depth_below 3 = 11 layers: the order's box is 16x11x16
        # (y 118..128), so the snap matches on height + depth_below (spec:
        # mining-clear-terrain-only-below-feet).
        plan = _promoted_plan(
            _reading(size=16, height=8),
            task="dig out the 16x8 box from (-8, 118, -8) to (7, 128, 7)")
        dispatched = self._drive(plan, [
            {"kind": "MINE", "target": "minecraft:grass_block", "count": 1}])
        self.assertEqual(len(dispatched), 1)
        d = dispatched[0]
        self.assertEqual(d["kind"], "BUILD")
        self.assertEqual(d["target"], "clear")
        self.assertEqual((d.get("extra") or {}).get("collect"), "drops")
        # the order volume pass ran and snapped the origin onto the named box
        self.assertEqual((d.get("x"), d.get("y"), d.get("z")), (-8, 118, -8))

    def test_the_mark_is_decided_from_the_reading_not_the_order_text(self):
        """Spec: the decision reads only plan.meta["promoted_from_clarify"];
        any order text gets the same answer. KILLS: keying the marker on a
        word like 'mine'/'dig' in plan.task."""
        for task in ("clear a patch", "mine all of the blocks on our island",
                     "build a shelter", ""):
            with self.subTest(task=task):
                # a clear_area reading + harmless text MUST still be marked
                plan = _promoted_plan(_reading(), task=task)
                d = self._drive(plan, [
                    {"kind": "MINE", "target": "minecraft:grass_block", "count": 1}])[0]
                self.assertEqual((d.get("extra") or {}).get("collect"), "drops")
                # "mine ..." text + no clear_area reading MUST NOT be marked
                plan = _unpromoted_plan(task=task)
                d = self._drive(plan, [
                    {"kind": "BUILD", "target": "clear", "x": -8, "y": 118,
                     "z": -8,
                     "extra": {"size": 16, "height": 8, "depth": 16}}])[0]
                self.assertNotIn("collect", d.get("extra") or {})

    def test_only_the_build_clear_on_a_promoted_clear_area_plan_is_marked(self):
        """Spec: ONLY a BUILD clear (kind BUILD, target clear) is marked. A
        non-clear BUILD and a non-BUILD directive (e.g. a CHANNEL added by
        _provision_materials, or a MINE) on the same promoted plan are left
        alone (a CHANNEL is what _provision_materials adds on such a plan), and a
        directive whose kind is not BUILD but is target clear stays unmarked.
        KILLS: marking every BUILD (a shelter), or every directive."""
        plan = _promoted_plan(_reading(size=1, height=1))
        dispatched = self._drive(plan, [
            {"kind": "BUILD", "target": "clear", "x": 10, "y": 64, "z": -7,
             "extra": {"size": 1, "height": 1, "depth": 1}},
            {"kind": "BUILD", "target": "shelter", "x": 20, "y": 64, "z": 20},
            {"kind": "CHANNEL", "target": "minecraft:grass_block", "count": 64},
            {"kind": "GATHER", "target": "clear"},
        ])
        self.assertEqual(len(dispatched), 4)
        kinds = [(d["kind"], d["target"]) for d in dispatched]
        self.assertEqual(kinds, [("BUILD", "clear"), ("BUILD", "shelter"),
                                 ("CHANNEL", "minecraft:grass_block"),
                                 ("GATHER", "clear")])
        self.assertEqual((dispatched[0].get("extra") or {}).get("collect"), "drops")
        self.assertNotIn("collect", dispatched[1].get("extra") or {})
        self.assertNotIn("collect", dispatched[2].get("extra") or {})
        self.assertNotIn("collect", dispatched[3].get("extra") or {})

    def test_mark_is_set_before_the_directive_pipeline(self):
        """Spec ordering: after _rewrite_clear_area, BEFORE _repair_directive.
        Spy on _repair_directive's input. KILLS: dropping the first (pre-
        pipeline) call — the re-assert after the pipeline alone would still
        mark the dispatched directive."""
        import unittest.mock as mock
        seen = []
        real_repair = po._repair_directive

        def spy(d, *a, **kw):
            seen.append(dict(d))
            return real_repair(d, *a, **kw)

        plan = _promoted_plan(_reading())
        with mock.patch.object(po, "_repair_directive", side_effect=spy):
            self._drive(plan, [
                {"kind": "BUILD", "target": "clear", "x": -8, "y": 118,
                 "z": -8, "extra": {"size": 16, "height": 4, "depth": 16}}])
        self.assertEqual(len(seen), 1)
        self.assertEqual((seen[0].get("extra") or {}).get("collect"), "drops")

    def test_mark_is_reasserted_if_the_pipeline_strips_unknown_extras(self):
        """Spec: the mark MUST survive the directive pipeline. A normaliser
        that rebuilds `extra` without unknown keys (simulated here) must not
        lose it: the re-assert after _apply_order_volume restores it. KILLS:
        dropping the post-pipeline re-assert."""
        import unittest.mock as mock
        real_repair = po._repair_directive

        def stripping(d, *a, **kw):
            nd = real_repair(d, *a, **kw)
            nd = dict(nd)
            nd["extra"] = {k: v for k, v in (nd.get("extra") or {}).items()
                           if k != "collect"}
            return nd

        plan = _promoted_plan(_reading(size=16, height=8))
        with mock.patch.object(po, "_repair_directive", side_effect=stripping):
            dispatched = self._drive(plan, [
                {"kind": "BUILD", "target": "clear", "x": -8, "y": 118,
                 "z": -8, "extra": {"size": 16, "height": 8, "depth": 16}}])
        self.assertEqual(len(dispatched), 1)
        self.assertEqual((dispatched[0].get("extra") or {}).get("collect"),
                         "drops")

    def test_a_mine_directive_on_a_non_clear_area_clear_area_reading_is_untouched(self):
        """A MINE that is NOT rewritten (e.g. no usable extent) must not be
        marked: the mark is for BUILD clear only."""
        plan = _promoted_plan(_reading(size=0))
        dispatched = self._drive(
            plan, [{"kind": "MINE", "target": "minecraft:grass_block", "count": 1}])
        self.assertEqual(len(dispatched), 1)
        d = dispatched[0]
        self.assertEqual(d["kind"], "MINE")
        self.assertNotIn("collect", d.get("extra") or {})


class SurfaceAnchorCriterionTest(unittest.TestCase):
    """Spec e64a181: a mining clear's terrain criterion is the mod-reported
    count `terrain_left == 0` (the natural-terrain blocks left in the mod's
    own per-column sweeps), never a re-derived box nor the bounding box. The
    planner writes no surface_y; an order box snapped by _apply_order_volume
    carries the order_box marker the mod keys on to skip the surface anchor.
    Driven through the real _step on the runner-shaped promoted plan.
    """

    def _drive(self, plan, exec_directives, feet=(10, 64, -7)):
        import unittest.mock as mock
        dispatched = []

        def fake_exec(**kw):
            return (list(exec_directives), "call-1")

        def fake_dispatch(d):
            dispatched.append(dict(d))
            return "FAILED BUILD: test stops after first dispatch"

        with mock.patch.object(po.l3_planner, "call_exec", side_effect=fake_exec), \
             mock.patch.object(po.plan_store, "write"), \
             mock.patch.object(po.telemetry, "push"), \
             mock.patch.object(po, "_provision_materials",
                               side_effect=lambda bot, ds, crit: ds), \
             mock.patch.object(po, "_bot_feet_cell",
                               return_value=feet), \
             mock.patch.object(po, "evaluate_criteria",
                               return_value=(False, "not done", "pending")):
            po._step(plan, plan.subtasks[0], "m", fake_dispatch,
                     lambda: "world", dim_list=[], cancel_event=None)
        return dispatched

    def test_the_runner_shaped_clear_derives_terrain_left_zero_not_a_box(self):
        """KILLS: deriving a bounding-box 'no natural terrain in (x,y,z) to'
        clause (the old o1 bug: the box never clears), or querying blocks."""
        plan = _promoted_plan(_reading())
        # The runner's L3 emitted a block-at criterion for the clear; _step
        # grounds it from the ACTUAL dispatched directive.
        plan.subtasks[0].criteria = "block at (-8,118,-8) is minecraft:air"
        dispatched = self._drive(
            plan, [{"kind": "MINE", "target": "minecraft:grass_block", "count": 1}])
        self.assertEqual(len(dispatched), 1)
        d = dispatched[0]
        self.assertEqual((d["kind"], d["target"]), ("BUILD", "clear"))
        self.assertEqual(plan.subtasks[0].criteria, "terrain_left == 0")
        self.assertNotIn("no natural terrain", plan.subtasks[0].criteria)
        self.assertNotIn("minecraft:air", plan.subtasks[0].criteria)

    def test_the_planner_writes_no_surface_y(self):
        """Spec: the planner writes no surface_y and no surface-derived
        origin; the mod finds S itself from the carried feet_y."""
        plan = _promoted_plan(_reading())
        dispatched = self._drive(
            plan, [{"kind": "BUILD", "target": "clear", "x": -8, "y": 115,
                    "z": -8, "extra": {"size": 16, "height": 7, "depth": 16}}])
        ex = dispatched[0].get("extra") or {}
        self.assertNotIn("surface_y", ex)
        self.assertEqual(ex.get("collect"), "drops")
        self.assertEqual(ex.get("clear_scope"), "terrain")
        self.assertIn("feet_y", ex)

    def test_a_snap_writes_the_order_box_marker_so_the_mod_skips_the_anchor(self):
        """Spec: a mining clear snapped to an order box keeps that box as-is;
        _apply_order_volume writes extra.order_box -- the signal the mod keys
        usesSurfaceAnchor(terrainOnly, orderBox) on."""
        plan = _promoted_plan(
            _reading(size=16, height=8),
            task="dig out the 16x8 box from (-8, 118, -8) to (7, 128, 7)")
        dispatched = self._drive(
            plan, [{"kind": "MINE", "target": "minecraft:grass_block", "count": 1}])
        ex = dispatched[0].get("extra") or {}
        self.assertEqual((dispatched[0]["x"], dispatched[0]["y"],
                          dispatched[0]["z"]), (-8, 118, -8))
        self.assertEqual(ex.get("order_box"), "1")

    def test_a_synthesised_clear_has_no_order_box_marker(self):
        plan = _promoted_plan(_reading())
        dispatched = self._drive(
            plan, [{"kind": "MINE", "target": "minecraft:grass_block", "count": 1}])
        ex = dispatched[0].get("extra") or {}
        self.assertNotIn("order_box", ex)

    def test_the_order_box_marker_survives_into_the_l3_terrain_criterion(self):
        """An order box keeps the same terrain_left criterion: the mod reports
        terrain_left for its own box (the order box), still 0 required."""
        plan = _promoted_plan(
            _reading(size=16, height=8),
            task="dig out the 16x8 box from (-8, 118, -8) to (7, 128, 7)")
        plan.subtasks[0].criteria = "block at (-8,118,-8) is minecraft:air"
        self._drive(
            plan, [{"kind": "MINE", "target": "minecraft:grass_block", "count": 1}])
        self.assertEqual(plan.subtasks[0].criteria, "terrain_left == 0")


if __name__ == "__main__":
    unittest.main(verbosity=2)

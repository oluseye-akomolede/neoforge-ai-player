"""clear-area-exec-time-rewrite (spec 352347c): the clear_area rewrite runs in
_step over the directive list call_exec produced, not at promotion time, and a
reading with no depth (absent / unreadable / non-positive / 1) gets
CLEAR_AREA_DEFAULT_HEIGHT.

The runner-shaped fixture is the lesson from the r20 defect: the plan the runner
promotes carries NO directives (subtask.directives is assigned only after the
exec call), so a test that pre-populates directives proves nothing about the
real path. Every _step test here promotes a plan with empty directives and
stubs `l3_planner.call_exec` to return the MINE the planner emits.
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


def _promoted_plan(reading, bot="Evaluator"):
    """The plan shape the runner's promotion produces: subtasks with NO
    directives, the reading stored on plan.meta, as execute_task does at :504."""
    return Plan(
        task="clear a patch", bot=bot,
        created_at="2026-12-15T00:00:00", status="executing",
        subtasks=[Subtask(id=1, description="dig the patch",
                          criteria="")],
        current_subtask_id=1,
        meta={"promoted_from_clarify": dict(reading)})


class ExecTimeRewriteTest(unittest.TestCase):
    """Drive the REAL _step (L3 exec and dispatch stubbed)."""

    FEET = (10, 64, -7)

    def _drive(self, plan, exec_directives, feet=FEET, criteria_stop=True):
        import unittest.mock as mock
        dispatched = []

        def fake_exec(**kw):
            return (list(exec_directives), "call-1")

        def fake_dispatch(d):
            dispatched.append(dict(d))
            # first dispatch returns a failure so _step returns after one attempt
            return "FAILED MINE: test stops after first dispatch"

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

    def test_runner_shaped_plan_rewrites_the_exec_mine_to_a_volume_clear(self):
        """The runner's plan: empty directives at promotion, the reading on
        meta, the exec call returns a MINE. KILLS: the rewrite staying at
        promotion time (the MINE is dispatched untouched) or being dropped."""
        plan = _promoted_plan(_reading())
        self.assertEqual(plan.subtasks[0].directives, [],
                         "fixture must be the runner shape: no directives at promotion")
        dispatched = self._drive(
            plan, [{"kind": "MINE", "target": "minecraft:grass_block", "count": 1}])
        self.assertEqual(len(dispatched), 1)
        d = dispatched[0]
        self.assertEqual(d["kind"], "BUILD")
        self.assertEqual(d["target"], "clear")
        fx, fy, fz = self.FEET
        size = d["extra"]["size"]
        height = d["extra"]["height"]
        depth_below = d["extra"]["depth_below"]
        # Mining clear (spec: mining-clear-terrain-only-below-feet): the origin
        # is the box minimum, depth_below layers below the feet cell; extra.height
        # is the box's own height (upward height + depth_below) and the mod sweeps
        # exactly extra.height layers; extra.feet_y carries the real feet y.
        self.assertEqual(depth_below, po.CLEAR_AREA_DEFAULT_DEPTH)
        self.assertEqual(d["y"], fy - depth_below,
                         "the box origin is the minimum: feet cell minus depth_below")
        self.assertEqual(d["x"], fx - size // 2)
        self.assertEqual(d["z"], fz - size // 2)
        self.assertEqual((size, height), (16, 4 + depth_below),
                         "extra.height is the box's own full height")
        self.assertEqual(d["y"] + depth_below, fy, "the feet cell is origin.y + depth_below")
        self.assertEqual(d["y"] + height, fy + 4,
                         "the upward extent (feet .. feet + height_up - 1) is unchanged")
        self.assertIn(fy - 1, range(d["y"], d["y"] + height),
                      "a mining clear reaches below the feet")
        self.assertEqual(d["extra"]["feet_y"], fy,
                         "the teleport y is the bot's real feet y, carried explicitly")

    def test_default_height_when_the_reading_names_no_depth(self):
        """KILLS: the old 'height None -> no synthesis' rule: the MINE is
        dispatched unchanged, or a height-0 box is synthesised."""
        cases = [{}, {"height": 0}, {"height": -3}, {"height": "deep"},
                 {"height": None}]
        for case in cases:
            with self.subTest(height=case):
                r = _reading()
                if not case:
                    r.pop("height")          # key absent
                else:
                    r.update(case)
                plan = _promoted_plan(r)
                dispatched = self._drive(
                    plan, [{"kind": "MINE", "target": "minecraft:dirt", "count": 1}])
                self.assertEqual(dispatched[0]["kind"], "BUILD")
                self.assertEqual(dispatched[0]["extra"]["height"],
                                 po.CLEAR_AREA_DEFAULT_HEIGHT
                                 + po.CLEAR_AREA_DEFAULT_DEPTH,
                                 "extra.height is the box's own height (upward + depth_below)")

    def test_a_one_layer_reading_gets_the_default_depth(self):
        """height 1 at the feet cell clears only air. KILLS: honouring 1."""
        plan = _promoted_plan(_reading(height=1))
        dispatched = self._drive(
            plan, [{"kind": "MINE", "target": "minecraft:grass_block", "count": 1}])
        self.assertEqual(dispatched[0]["extra"]["height"],
                         po.CLEAR_AREA_DEFAULT_HEIGHT
                         + po.CLEAR_AREA_DEFAULT_DEPTH)
        self.assertEqual(dispatched[0]["y"],
                         self.FEET[1] - po.CLEAR_AREA_DEFAULT_DEPTH,
                         "origin is the box minimum (feet cell minus depth_below)")
        self.assertEqual(dispatched[0]["y"] + dispatched[0]["extra"]["depth_below"],
                         self.FEET[1])

    def test_an_explicit_depth_of_two_or_more_is_honoured(self):
        plan = _promoted_plan(_reading(height=4))
        dispatched = self._drive(
            plan, [{"kind": "MINE", "target": "minecraft:grass_block", "count": 1}])
        self.assertEqual(dispatched[0]["extra"]["height"],
                         4 + dispatched[0]["extra"]["depth_below"],
                         "extra.height is the box's own height (4 above + depth_below)")

    def test_explicit_depth_is_still_clamped_to_the_cap(self):
        plan = _promoted_plan(_reading(size=64, height=40))
        dispatched = self._drive(
            plan, [{"kind": "MINE", "target": "minecraft:grass_block", "count": 1}])
        ex = dispatched[0]["extra"]
        self.assertEqual(ex["size"], po.CLEAR_AREA_MAX_SIZE)
        self.assertEqual(ex["height"],
                         po.CLEAR_AREA_MAX_HEIGHT + ex["depth_below"],
                         "extra.height is the box's own height (clamped upward + depth_below)")

    def test_a_plan_without_a_reading_takes_todays_path(self):
        """KILLS: synthesising a clear on a plan that was not promoted from a
        clear_area reading -- the MINE is dispatched as the planner sent it."""
        plan = _promoted_plan(_reading(bound_kind="build_here"))
        dispatched = self._drive(
            plan, [{"kind": "MINE", "target": "minecraft:grass_block", "count": 1}])
        self.assertEqual(dispatched[0]["kind"], "MINE")
        self.assertNotEqual(dispatched[0].get("target"), "clear")

    def test_an_unpromoted_plan_has_no_reading_and_takes_todays_path(self):
        plan = _promoted_plan(_reading())
        plan.meta.pop("promoted_from_clarify")
        dispatched = self._drive(
            plan, [{"kind": "MINE", "target": "minecraft:grass_block", "count": 1}])
        self.assertEqual(dispatched[0]["kind"], "MINE")

    def test_an_unreadable_position_takes_todays_path(self):
        plan = _promoted_plan(_reading())
        dispatched = self._drive(
            plan, [{"kind": "MINE", "target": "minecraft:grass_block", "count": 1}],
            feet=None)
        self.assertEqual(dispatched[0]["kind"], "MINE")

    def test_a_non_dig_directive_is_left_alone(self):
        plan = _promoted_plan(_reading())
        dispatched = self._drive(
            plan, [{"kind": "GOTO", "x": 1, "y": 2, "z": 3}])
        self.assertEqual(dispatched[0]["kind"], "GOTO")
        self.assertEqual(dispatched[0]["x"], 1)

    def test_no_dig_means_nothing_synthesised(self):
        plan = _promoted_plan(_reading())
        dispatched = self._drive(plan, [], )
        self.assertEqual(dispatched, [])


class OrderVolumePrecedenceTest(unittest.TestCase):
    """A synthesised box whose size and height match an order-named volume is
    re-origined onto the order's coordinates by _apply_order_volume, which runs
    after the rewrite."""

    def test_matching_order_volume_wins_over_the_feet_origin(self):
        import unittest.mock as mock
        # order names a 16x4 box at (0,118,0); the bot stands at (10,64,-7)
        ov = {"x": 0, "y": 118, "z": 0, "size": 16, "depth": 16, "height": 4}
        with mock.patch.object(po, "_order_volume_from_text", return_value=ov):
            out = po._apply_order_volume(
                [{"kind": "BUILD", "target": "clear", "x": 2, "y": 64, "z": -15,
                  "extra": {"size": 16, "height": 4, "depth": 16}}], ov)
        self.assertEqual((out[0]["x"], out[0]["y"], out[0]["z"]), (0, 118, 0))

    def test_the_order_named_volume_wins_through_step_not_only_helper(self):
        """KILLS: the rewrite running AFTER _apply_order_volume inside _step --
        the order's coordinates would never get to re-origin the box, so the
        dispatched clear would sit at the feet instead of the order's box."""
        import unittest.mock as mock
        plan = _promoted_plan(_reading(height=4))
        plan.task = "clear a 16x16 patch at 0,118,0"
        # height 4 + depth_below 3 = 7 layers: the order's box is 16x7x16
        # (y 118..124); the snap matches on height + depth_below (spec).
        ov = {"x": 0, "y": 118, "z": 0, "size": 16, "depth": 16, "height": 7}
        dispatched = []
        def fake_exec(**kw):
            return ([{"kind": "MINE", "target": "minecraft:grass_block", "count": 1}], "c1")
        def fake_dispatch(d):
            dispatched.append(dict(d))
            return "FAILED MINE: stop"
        with mock.patch.object(po.l3_planner, "call_exec", side_effect=fake_exec), \
             mock.patch.object(po.plan_store, "write"), \
             mock.patch.object(po.telemetry, "push"), \
             mock.patch.object(po, "_order_volume_from_text", return_value=dict(ov)), \
             mock.patch.object(po, "_provision_materials", side_effect=lambda bot, ds, crit: ds), \
             mock.patch.object(po, "_bot_feet_cell", return_value=(10, 64, -7)), \
             mock.patch.object(po, "evaluate_criteria", return_value=(False, "not done", "pending")):
            po._step(plan, plan.subtasks[0], "m", fake_dispatch,
                     lambda: "world", dim_list=[], cancel_event=None)
        d = dispatched[0]
        self.assertEqual(d["kind"], "BUILD")
        self.assertEqual((d["x"], d["y"], d["z"]), (0, 118, 0),
                         "order-named volume must take precedence over the feet origin")

    def test_non_matching_order_volume_keeps_the_feet_origin(self):
        ov = {"x": 0, "y": 118, "z": 0, "size": 16, "depth": 16, "height": 4}
        out = po._apply_order_volume(
            [{"kind": "BUILD", "target": "clear", "x": 2, "y": 64, "z": -15,
              "extra": {"size": 16, "height": 3, "depth": 16}}], ov)
        self.assertEqual((out[0]["x"], out[0]["y"], out[0]["z"]), (2, 64, -15))


class HelperTest(unittest.TestCase):
    FEET = (10, 64, -7)

    def _rewrite(self, reading, directives=None, feet=FEET):
        import unittest.mock as mock
        with mock.patch.object(po, "_bot_feet_cell", return_value=feet):
            return po._rewrite_clear_area(
                directives if directives is not None else
                [{"kind": "MINE", "target": "x", "count": 1}],
                "Evaluator", reading)

    def test_the_volume_reaches_below_the_feet_to_the_box_minimum(self):
        """Amended by mining-clear-terrain-only-below-feet: the box origin is
        the minimum, depth_below layers below the feet cell, and the sweep is
        height + depth_below layers. The feet cell is origin.y + depth_below."""
        out, n = self._rewrite(_reading())
        self.assertEqual(n, 1)
        d = out[0]
        fx, fy, fz = self.FEET
        depth_below = d["extra"]["depth_below"]
        self.assertEqual(depth_below, po.CLEAR_AREA_DEFAULT_DEPTH)
        self.assertEqual(d["y"], fy - depth_below)
        self.assertEqual(d["y"] + depth_below, fy, "feet cell = origin.y + depth_below")
        self.assertIn(fy - 1, range(d["y"], d["y"] + d["extra"]["height"] + depth_below))
        self.assertIn(fx, range(d["x"], d["x"] + d["extra"]["size"]))
        self.assertIn(fz, range(d["z"], d["z"] + d["extra"]["size"]))

    def test_non_clear_reading_logs_and_leaves_directives(self):
        out, n = self._rewrite(_reading(bound_kind="other"))
        self.assertEqual(n, 0)
        self.assertEqual(out[0]["kind"], "MINE")

    def test_no_usable_size_still_does_not_synthesise(self):
        for bad in ({"size": 0}, {"size": -2}, {"size": "big"}, {"size": None}):
            with self.subTest(size=bad):
                out, n = self._rewrite(_reading(**bad))
                self.assertEqual(n, 0)
                self.assertEqual(out[0]["kind"], "MINE")

    def test_unreadable_position_does_not_synthesise(self):
        out, n = self._rewrite(_reading(), feet=None)
        self.assertEqual(n, 0)
        self.assertEqual(out[0]["kind"], "MINE")


if __name__ == "__main__":
    unittest.main()

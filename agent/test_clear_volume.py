#!/usr/bin/env python3
"""A clear is judged over the WHOLE box the order named (openspec
clear-volume-and-remembered-area-targeting).

The live defect (rerun3 14x5 smoke, passes 1-5): the planner read a clear order's
corners "(-2,116,-2) to (2,120,2)" as a CENTRE and emitted a BUILD whose x/y/z
was (0,118,0) with size/height 5. The mod cleared y 118..122, leaving the two
bottom layers (29 blocks at y116-117) standing, and completion was judged on ONE
air sample at the box centre -- so the plan still finalized "complete".

Each test names the mutation it kills. Run:

  (ulimit -v 4194304; cd agent && nice -n 19 python3 test_clear_volume.py)
"""
from __future__ import annotations

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import criteria_eval
import plan_orchestrator
from plan_orchestrator import (
    _apply_order_volume,
    _derive_build_criteria,
    _order_volume_from_text,
)


ORDER = "dig out every block in the 5x5x5 area from (-2,116,-2) to (2,120,2)"
BOX_MIN = (-2, 116, -2)


def _centre_clear():
    """The directive the planner actually emitted: x/z at the box centre, y at
    the box centre (118) -- NOT the min corner, and no corners in extra."""
    return {"kind": "BUILD", "target": "clear",
            "x": 0, "y": 118, "z": 0, "extra": {"size": 5, "height": 5}}


class OrderVolumeParserTest(unittest.TestCase):

    def test_parses_the_named_corners(self):
        # KILLS: parsing only one point, or returning the coordinates as given
        # (asymmetric corners must be normalised min/max).
        v = _order_volume_from_text(ORDER)
        self.assertEqual((v["x"], v["y"], v["z"]), BOX_MIN)
        self.assertEqual((v["size"], v["height"]), (5, 5))

    def test_no_corners_is_none(self):
        self.assertIsNone(_order_volume_from_text("go to the area you cleared"))

    def test_corner_order_does_not_matter(self):
        # KILLS: taking the first point as the min corner unconditionally.
        v = _order_volume_from_text("clear from (2,120,2) to (-2,116,-2)")
        self.assertEqual((v["x"], v["y"], v["z"]), BOX_MIN)

    def test_the_clear_area_producer_renders_integers_and_the_parser_accepts_decimals(self):
        # PART 1 (live, this test): drives the REAL clear_area producer,
        # round_trip.world_placeholders, and shows its order is INTEGER. This is
        # one of two producers; the o3 prereq producer renders DECIMALS (pinned
        # in testing/test_prereq_dispatch.py). Part 1 is therefore NOT a
        # decimal-producer test -- spawn is int()-cast at round_trip.py:320 and
        # box_y0 = int_y - int(CLEAR_HEIGHT), so read_bot_position y=116.4
        # renders "from (-3, 114, -2) to (1, 118, 2)", all integers.
        # PART 2 (the KILL): the parser accepts a decimal corner order. This is
        # the ONLY line that kills an integer-only (-?\d+) class, because it
        # hands the parser a decimal directly. (Reviewer N1 18:03Z: the earlier
        # version implied the producer emitted the decimal; it does not.)
        sys.path.insert(0, os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "testing"))
        import task_suite
        import round_trip
        task = next(t for t in task_suite.TASKS if t.name == "clear_area")
        # --- Part 1: live clear_area producer is INTEGER ---
        float_pos = {"x": -1.5, "y": 116.4, "z": 0.0}
        with mock.patch.object(round_trip.EW, "read_bot_position",
                               return_value=float_pos):
            vals = round_trip.world_placeholders(type("W", (), {"bot_name": "Tester"})(), task)
        order = task_suite.fill(task, vals).order_text
        self.assertNotIn(".0", order,
                         "the clear_area box producer must stay integer; if "
                         "this ever emits decimals the spec's live-producer "
                         "claim must change too: " + order)
        v = _order_volume_from_text(order)
        self.assertIsNotNone(v, f"snap did not match the rendered order: "
                                f"{order!r}")
        self.assertEqual((v["size"], v["height"]), (5, 5))
        # --- Part 2: KILLS an integer-only (-?\\d+) class. This line hands the
        # parser a decimal the o3 prereq producer really emits (see
        # testing/test_prereq_dispatch.py) and demands it floor to the cell. ---
        dec = _order_volume_from_text(
            "dig out every block in the 5x5x5 area from "
            "(-2, 116.0, -2) to (2, 120.0, 2)")
        self.assertIsNotNone(dec, "parser must accept a decimal corner order")
        self.assertEqual((dec["x"], dec["y"], dec["z"]), BOX_MIN)
        self.assertEqual((dec["size"], dec["height"]), (5, 5))

    def test_clear_area_box_producer_renders_integer(self):
        # IN-TREE FACT (reviewer 18:00Z): the clear_area producer at
        # round_trip.py:713 / world_placeholders (:320) casts the spawn reading
        # to int and builds box_y0 = spawn_y - CLEAR_HEIGHT with integer
        # constants, so ITS order is "from (-2, 116, -2) to (2, 120, 2)" --
        # integer. This is ONE producer, not the only one: the o3 prereq
        # producer (run_round_trip.py:795/825/843) renders DECIMALS from
        # read_surface_y's float -- pinned in testing/test_prereq_dispatch.py.
        # This pins the clear_area side so a change that starts emitting floats
        # here can't pass silently. KILLS: an int-cast removal in this producer.
        sys.path.insert(0, os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "testing"))
        import task_suite
        import round_trip
        task = next(t for t in task_suite.TASKS if t.name == "clear_area")
        pos = {"x": 0.0, "y": 118.0, "z": 0.0}
        with mock.patch.object(round_trip.EW, "read_bot_position",
                               return_value=pos):
            vals = round_trip.world_placeholders(type("W", (), {"bot_name": "Tester"})(), task)
        order = task_suite.fill(task, vals).order_text
        self.assertIn("from (-2, 116, -2) to (2, 120, 2)", order,
                      f"live box producer should render integers, got {order!r}")
        self.assertNotIn(".0", order)
        v = _order_volume_from_text(order)
        self.assertEqual((v["x"], v["y"], v["z"]), BOX_MIN)


class ApplyOrderVolumeTest(unittest.TestCase):

    def test_snaps_a_centre_clear_to_the_named_min_corner(self):
        # KILLS: trusting the planner's x/y/z. The mod treats x/y/z as the min
        # corner, so a centre origin clears a box offset from the order.
        out = _apply_order_volume([_centre_clear()],
                                  _order_volume_from_text(ORDER))[0]
        self.assertEqual((out["x"], out["y"], out["z"]), BOX_MIN)
        self.assertEqual(out["extra"]["size"], 5)
        self.assertEqual(out["extra"]["height"], 5)

    def test_leaves_an_unrelated_build_untouched(self):
        # KILLS: snapping EVERY BUILD to the order's box. A hut placed at
        # (10,70,10) must not be dragged onto the clear's coordinates.
        hut = {"kind": "BUILD", "target": "build",
               "x": 10, "y": 70, "z": 10, "extra": {"size": 5, "height": 5}}
        out = _apply_order_volume([hut], _order_volume_from_text(ORDER))[0]
        self.assertEqual((out["x"], out["y"], out["z"]), (10, 70, 10))

    def test_leaves_a_different_sized_box_untouched(self):
        # KILLS: an extent-blind snap. A 3-wide clear is not this 5-wide order.
        small = {"kind": "BUILD", "target": "clear",
                 "x": 0, "y": 118, "z": 0, "extra": {"size": 3, "height": 3}}
        out = _apply_order_volume([small], _order_volume_from_text(ORDER))[0]
        self.assertEqual(out["x"], 0)


class WholeVolumeCriteriaTest(unittest.TestCase):

    def _clause_count(self, task, directive):
        directives = _apply_order_volume([directive], _order_volume_from_text(task))
        from types import SimpleNamespace
        sub = SimpleNamespace(criteria="block at (0,118,0) is minecraft:air")
        crit = _derive_build_criteria(sub, directives)
        return crit.split(" AND ")

    def test_clear_criteria_cover_every_cell_of_the_box(self):
        # KILLS: one air clause at the pocket centre (the old behaviour).
        clauses = self._clause_count(ORDER, _centre_clear())
        self.assertEqual(len(clauses), 125)
        cells = set()
        for c in clauses:
            body = c.split("(")[1].split(")")[0]
            cells.add(tuple(int(n) for n in body.split(",")))
        xs = {c[0] for c in cells}
        ys = {c[1] for c in cells}
        zs = {c[2] for c in cells}
        self.assertEqual((min(xs), max(xs)), (-2, 2))
        self.assertEqual((min(ys), max(ys)), (116, 120))  # bottom layers included
        self.assertEqual((min(zs), max(zs)), (-2, 2))

    def test_a_size_token_alongside_corners_defers_to_the_corners(self):
        # What this pins: in an order that names the box BOTH ways ("the 5x5x5
        # area from (-2,116,-2) to (2,120,2)"), the SIZE token is decoration
        # and the CORNERS are authoritative -- the snap uses the corners, and a
        # directive carrying the size but the old centre origin is snapped to
        # the corner-derived min corner, covering the same 125 cells.
        #
        # What this does NOT claim: coverage of a size-ONLY order ("a 5x5x5 box
        # at the pit"). That form has no derivable origin, _order_volume_from_text
        # returns None for it, and the requirement is narrowed to exclude it
        # (see spec SCOPE). This test has no corners-only sibling: it would pass
        # even if size tokens were entirely ignored, which is exactly the
        # intended behaviour.
        self.assertIn("5x5x5", ORDER)
        corner = self._clause_count(ORDER, _centre_clear())
        size_only = {"kind": "BUILD", "target": "clear",
                     "x": 0, "y": 118, "z": 0,
                     "extra": {"size": 5, "height": 5}}
        out = _apply_order_volume([size_only], _order_volume_from_text(ORDER))[0]
        self.assertEqual((out["x"], out["y"], out["z"]), BOX_MIN)
        self.assertEqual(len(corner), 125)

    def test_one_air_block_cannot_finalize_the_clear(self):
        # KILLS: judging completion by a single sample. With the centre air but
        # a bottom-layer block still standing, the world-state check must fail
        # and name a remaining block.
        directives = _apply_order_volume([_centre_clear()],
                                         _order_volume_from_text(ORDER))
        from types import SimpleNamespace
        sub = SimpleNamespace(criteria="block at (0,118,0) is minecraft:air")
        sub.criteria = _derive_build_criteria(sub, directives)

        def fake_block_at(bot, x, y, z):
            # Every cell air EXCEPT one bottom-layer cell that still stands.
            if (x, y, z) == (-2, 116, -2):
                return {"block": "minecraft:stone"}
            return {"block": "minecraft:air"}

        with mock.patch.object(criteria_eval.api, "block_at", side_effect=fake_block_at):
            ok, reason = criteria_eval._strategy_world_state("bot", sub)
        self.assertFalse(ok)
        self.assertIn("(-2,116,-2)", reason)


    def test_unbreakable_cell_does_not_block_a_clear(self):
        # 2026-12 build_hut: a clear grounded in the Nether had its top layer
        # on the y=124 bedrock roof, so the whole plan looped on
        # "block at (0,124,0) is minecraft:bedrock (wanted minecraft:air)".
        # KILLS: demanding air at a cell nothing can break. The roof cell must
        # not fail the clear; every breakable cell must still be air.
        def fake_block_at(bot, x, y, z):
            if (x, y, z) == (0, 124, 0):
                return {"block": "minecraft:bedrock"}    # the roof: unbreakable
            return {"block": "minecraft:air"}

        crit = "block at (0,124,0) is minecraft:air, block at (0,123,0) is minecraft:air"
        from types import SimpleNamespace
        sub = SimpleNamespace(criteria=crit)
        with mock.patch.object(criteria_eval.api, "block_at", side_effect=fake_block_at):
            ok, reason = criteria_eval._strategy_world_state("bot", sub)
        self.assertTrue(ok, reason)

    def test_a_breakable_block_still_fails_a_clear(self):
        # The unbreakable excuse must be NARROW: a breakable block left behind
        # is still a failed clear (guards against excusing everything).
        # KILLS: excusing any mismatched block, not just unbreakable ones.
        def fake_block_at(bot, x, y, z):
            return {"block": "minecraft:stone"}

        from types import SimpleNamespace
        sub = SimpleNamespace(criteria="block at (0,120,0) is minecraft:air")
        with mock.patch.object(criteria_eval.api, "block_at", side_effect=fake_block_at):
            ok, reason = criteria_eval._strategy_world_state("bot", sub)
        self.assertFalse(ok)
        self.assertIn("minecraft:stone", reason)

    def test_unbreakable_is_not_excused_for_a_non_air_want(self):
        # Wanted air is what an unbreakable cell excuses. A clause that wants
        # something ELSE at that same unbreakable cell is a real mismatch.
        # KILLS: keying the excuse on unbreakable-ness alone, ignoring the want.
        def fake_block_at(bot, x, y, z):
            return {"block": "minecraft:bedrock"}    # unbreakable, but wanted stone

        from types import SimpleNamespace
        sub = SimpleNamespace(criteria="block at (0,124,0) is minecraft:stone")
        with mock.patch.object(criteria_eval.api, "block_at", side_effect=fake_block_at):
            ok, reason = criteria_eval._strategy_world_state("bot", sub)
        self.assertFalse(ok)


class UnbreakableSetTest(unittest.TestCase):
    def test_every_required_block_is_unbreakable(self):
        # An EXPLICIT list, not the set itself: iterating _UNBREAKABLE_BLOCKS
        # cannot see an entry go missing, because the loop shrinks with it.
        # KILLS: dropping any of these from _UNBREAKABLE_BLOCKS.
        required = (
            "minecraft:bedrock", "minecraft:barrier",
            "minecraft:command_block", "minecraft:chain_command_block",
            "minecraft:repeating_command_block", "minecraft:structure_block",
            "minecraft:structure_void", "minecraft:end_portal_frame",
            "minecraft:end_portal", "minecraft:nether_portal",
            "minecraft:reinforced_deepslate", "minecraft:spawner",
            "minecraft:jigsaw", "minecraft:light",
        )
        for b in required:
            self.assertTrue(criteria_eval.is_unbreakable(b), b)
        self.assertTrue(criteria_eval.is_unbreakable("barrier"))   # un-namespaced

    def test_the_nether_roof_ids_are_listed(self):
        # Explicit: the ids that actually appear at the Nether ceiling in the
        # failing build_hut trials must be present by name.
        for b in ("minecraft:bedrock", "minecraft:barrier"):
            self.assertIn(b, criteria_eval._UNBREAKABLE_BLOCKS)

    def test_ordinary_blocks_are_breakable(self):
        for b in ("minecraft:stone", "stone", "minecraft:dirt",
                  "minecraft:obsidian", "minecraft:air", ""):
            self.assertFalse(criteria_eval.is_unbreakable(b), b)


class StepWiringTest(unittest.TestCase):
    """The unit tests above prove the helpers; this proves _step CALLS them.

    Reviewer finding on 1ce27b6: deleting the `_apply_order_volume` call site in
    `_step` left test_clear_volume green but reintroduced the defect end to end.
    This drives the real `_step` (L3 and dispatch stubbed) and asserts the BUILD
    clear that reaches dispatch carries the snapped min-corner origin.
    """

    def test_step_dispatches_the_clear_at_the_snapped_min_corner(self):
        import plan_orchestrator as po
        from plan_schema import Plan, Subtask

        plan = Plan(task=ORDER, bot="scout", created_at="2026-12-07T00:00:00Z",
                    status="executing",
                    subtasks=[Subtask(id=1, description="clear", criteria="")],
                    current_subtask_id=1)
        sub = plan.subtasks[0]
        dispatched = []

        def fake_exec(**kw):
            return ([_centre_clear()], "call-1")

        def fake_dispatch(d):
            dispatched.append(dict(d))
            return "COMPLETED BUILD clearance"

        with mock.patch.object(plan_orchestrator.l3_planner, "call_exec",
                               side_effect=fake_exec), \
             mock.patch.object(plan_orchestrator.plan_store, "write"), \
             mock.patch.object(plan_orchestrator.telemetry, "push"), \
             mock.patch.object(plan_orchestrator, "evaluate_criteria",
                               return_value=(True, "ok", "complete")), \
             mock.patch.object(plan_orchestrator, "_provision_materials",
                               side_effect=lambda bot, ds, crit: ds):
            po._step(plan, sub, "m", fake_dispatch, lambda: "world",
                     dim_list=[], cancel_event=None)

        builds = [d for d in dispatched if str(d.get("kind")).upper() == "BUILD"]
        self.assertTrue(builds, f"no BUILD dispatched: {dispatched}")
        b = builds[0]
        self.assertEqual((b["x"], b["y"], b["z"]), BOX_MIN,
                         "dispatched clear origin was not snapped to the min corner")


if __name__ == "__main__":
    unittest.main()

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


if __name__ == "__main__":
    unittest.main()

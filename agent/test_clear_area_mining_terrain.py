"""mining-clear-terrain-only-below-feet: a clear for a promoted
`clear_area` reading is a MINING clear.

  - it reaches below the feet: origin is the box MINIMUM (feet.y - depth_below)
    and the sweep is height + depth_below layers, in ONE model in both tools;
  - it is marked collect=drops, clear_scope=terrain (plain clears unmarked);
  - extra.depth_below is a NEW key (extra.depth stays the z-extent);
  - extra.feet_y carries the bot's real feet y explicitly (synthesis, or the
    mark on a planner's own clear) — the teleport y, NEVER origin.y +
    depth_below;
  - an order-volume snap makes the order's box win AS-IS (bottom y0, top y1,
    its own height); depth_below is re-derived as a hint and never dropped.

Runner-shaped fixture throughout (the lesson from r20): the promoted plan
carries NO directives, so every _step test stubs l3_planner.call_exec.
"""

import os
import sys
import unittest
import unittest.mock as mock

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


def _promoted_plan(reading, bot="Evaluator", task="mine all the blocks on our current island"):
    return Plan(
        task=task, bot=bot,
        created_at="2026-12-15T00:00:00", status="executing",
        subtasks=[Subtask(id=1, description="dig the patch", criteria="")],
        current_subtask_id=1,
        meta={"promoted_from_clarify": dict(reading)})


def _unpromoted_plan(bot="Evaluator", task="clear a 3x3x3 hole"):
    return Plan(
        task=task, bot=bot,
        created_at="2026-12-15T00:00:00", status="executing",
        subtasks=[Subtask(id=1, description="clear the hole", criteria="")],
        current_subtask_id=1,
        meta={})


class _Drive:
    """Step a plan with a stubbed exec; return the dispatched directives."""

    def __init__(self, test, feet=(10, 64, -7), exec_directives=None):
        self.test = test
        self.feet = feet
        self.exec_directives = exec_directives if exec_directives is not None else [
            {"kind": "MINE", "target": "minecraft:stone", "count": 1}]

    def run(self, plan, order_volume=None):
        dispatched = []

        def fake_exec(**kw):
            return ([dict(d) for d in self.exec_directives], "c1")

        def fake_dispatch(d):
            dispatched.append(dict(d))
            return "FAILED MINE: stop"

        patches = [
            mock.patch.object(po.l3_planner, "call_exec", side_effect=fake_exec),
            mock.patch.object(po.plan_store, "write"),
            mock.patch.object(po.telemetry, "push"),
            mock.patch.object(po, "_provision_materials",
                              side_effect=lambda bot, ds, crit: ds),
            mock.patch.object(po, "_bot_feet_cell", return_value=self.feet),
            mock.patch.object(po, "evaluate_criteria",
                              return_value=(False, "not done", "pending")),
        ]
        if order_volume is not None:
            patches.append(mock.patch.object(po, "_order_volume_from_text",
                                             return_value=dict(order_volume)))
        for p in patches:
            p.start()
        try:
            po._step(plan, plan.subtasks[0], "m", fake_dispatch,
                     lambda: "world", dim_list=[], cancel_event=None)
        finally:
            for p in patches:
                p.stop()
        return dispatched


class BoxModelTest(unittest.TestCase):
    """One model: origin = box minimum, sweep height + depth_below, feet cell
    at origin.y + depth_below."""

    FEET = (10, 64, -7)

    def _rewrite(self, reading):
        with mock.patch.object(po, "_bot_feet_cell", return_value=self.FEET):
            return po._rewrite_clear_area([{"kind": "MINE", "target": "minecraft:stone",
                                            "count": 1}],
                                          {"bot": "Evaluator"}, reading)

    def test_origin_is_the_box_minimum_and_extra_carries_depth_below(self):
        out, _ = self._rewrite(_reading(size=16, height=4, depth_below=3))
        d = out[0]
        self.assertEqual(d["kind"], "BUILD")
        self.assertEqual(d["target"], "clear")
        # 16x16 centred on x=10, z=-7 -> x0=2, z0=-15; y0 = 64 - 3.
        self.assertEqual((d["x"], d["y"], d["z"]), (2, 61, -15),
                         "origin y must be feet.y - depth_below (the box minimum)")
        self.assertEqual(d["extra"]["depth_below"], 3)
        self.assertEqual(d["extra"]["height"], 7,
                         "extra.height is the box's own full height (4 above the feet + 3 below)")
        self.assertEqual(d["extra"]["depth"], 16, "extra.depth stays the z-extent")
        self.assertEqual(d["extra"]["size"], 16)
        self.assertEqual(d["extra"]["feet_y"], 64,
                         "synthesis carries the bot's real feet y explicitly")

    def test_planners_own_clear_gets_feet_y_for_the_teleport(self):
        """A clear the planner emitted (no rewrite) has no feet_y until the
        mark adds the bot's real feet y — the teleport never derives it from
        origin + depth_below."""
        d = {"kind": "BUILD", "target": "clear", "x": 2, "y": 61, "z": -15,
             "extra": {"size": 16, "height": 4, "depth": 16}}
        with mock.patch.object(po, "_bot_feet_cell", return_value=self.FEET):
            out = po._mark_clear_collect([d], "Evaluator", _reading())
        self.assertEqual(out[0]["extra"]["feet_y"], 64)

    def test_default_depth_below_when_the_reading_names_none(self):
        for reading in (_reading(), _reading(depth_below=None), _reading(depth_below=0),
                        _reading(depth_below=1), _reading(depth_below="x")):
            out, _ = self._rewrite(reading)
            self.assertEqual(out[0]["extra"]["depth_below"], 3,
                             f"reading {reading.get('depth_below')!r} must default to 3")
            self.assertEqual(out[0]["y"], 61)

    def test_depth_below_is_capped_at_eight(self):
        out, _ = self._rewrite(_reading(depth_below=50))
        self.assertEqual(out[0]["extra"]["depth_below"], 8)
        self.assertEqual(out[0]["y"], 56)

    def test_the_box_reaches_below_the_feet_and_keeps_the_upward_extent(self):
        """The whole box: bottom = y0, top = y0 + extra.height - 1, because
        extra.height is the box's own full height. feet 64, depth_below 3,
        4 layers above -> box 61..67 (height 7); the feet cell 64 is y0 + 3."""
        out, _ = self._rewrite(_reading(height=4, depth_below=3))
        d = out[0]
        bottom = d["y"]
        top = d["y"] + d["extra"]["height"] - 1
        self.assertEqual((bottom, top), (61, 67))
        self.assertEqual(bottom + d["extra"]["depth_below"], 64, "feet cell")


class MarkMiningClearTest(unittest.TestCase):
    """Both clear paths get the markers; plain clears stay unmarked."""

    FEET = (10, 64, -7)

    def test_synthesised_clear_carries_collect_terrain_and_depth_below(self):
        plan = _promoted_plan(_reading(height=4, depth_below=3))
        dispatched = _Drive(self, self.FEET).run(plan)
        d = dispatched[0]
        self.assertEqual(d["kind"], "BUILD")
        self.assertEqual(d["target"], "clear")
        self.assertEqual(d["extra"]["collect"], "drops")
        self.assertEqual(d["extra"]["clear_scope"], "terrain")
        self.assertEqual(d["extra"]["depth_below"], 3)

    def test_planners_own_clear_is_marked_too(self):
        """The planner's own BUILD clear (no MINE/DIG/EXCAVATE to rewrite) is
        marked: collect=drops, clear_scope=terrain, depth_below (default 3)."""
        plan = _promoted_plan(_reading(height=8))
        dispatched = _Drive(self, self.FEET, exec_directives=[
            {"kind": "BUILD", "target": "clear", "x": -8, "y": 118, "z": -8,
             "extra": {"size": 16, "height": 8, "depth": 16}}]).run(plan)
        d = dispatched[0]
        self.assertEqual(d["target"], "clear")
        self.assertEqual(d["extra"]["collect"], "drops")
        self.assertEqual(d["extra"]["clear_scope"], "terrain")
        self.assertEqual(d["extra"]["depth_below"], 3)

    def test_planners_own_clear_keeps_a_depth_below_it_already_names(self):
        plan = _promoted_plan(_reading(height=8, depth_below=5))
        dispatched = _Drive(self, self.FEET, exec_directives=[
            {"kind": "BUILD", "target": "clear", "x": -8, "y": 110, "z": -8,
             "extra": {"size": 16, "height": 8, "depth": 16, "depth_below": 5}}]).run(plan)
        self.assertEqual(dispatched[0]["extra"]["depth_below"], 5)

    def test_plain_clear_stays_unmarked(self):
        """A plan with no promoted clear_area reading: the BUILD clear the
        planner emitted is NOT marked collect/terrain/depth_below."""
        plan = _unpromoted_plan()
        dispatched = _Drive(self, self.FEET, exec_directives=[
            {"kind": "BUILD", "target": "clear", "x": 0, "y": 0, "z": 0,
             "extra": {"size": 3, "height": 3, "depth": 3}}]).run(plan)
        d = dispatched[0]
        self.assertNotIn("collect", d["extra"])
        self.assertNotIn("clear_scope", d["extra"])
        self.assertNotIn("depth_below", d["extra"])

    def test_discriminator_is_the_reading_never_the_order_text(self):
        """An order naming 'mine' but no promoted clear_area reading must not
        mark the clear: keying on order text would mark plain clears."""
        plan = _unpromoted_plan(task="mine all the blocks on our current island")
        dispatched = _Drive(self, self.FEET, exec_directives=[
            {"kind": "BUILD", "target": "clear", "x": 0, "y": 0, "z": 0,
             "extra": {"size": 3, "height": 3, "depth": 3}}]).run(plan)
        self.assertNotIn("collect", dispatched[0]["extra"])


class OrderVolumeSnapTest(unittest.TestCase):
    """Spec: the order-named volume wins; height + depth_below is what matches;
    depth_below is re-derived from the feet cell and the order's y0; the key
    is never dropped."""

    ORDER = {"x": 0, "y": 116, "z": 0, "size": 16, "depth": 16, "height": 6}

    def _clear(self, **extra):
        ex = {"size": 16, "height": 4, "depth": 16}
        ex.update(extra)
        return {"kind": "BUILD", "target": "clear", "x": 2, "y": 64, "z": -15,
                "extra": ex}

    def test_a_matching_mining_clear_snaps_with_the_order_box_as_is(self):
        d = self._clear(height=4, depth_below=3, collect="drops", clear_scope="terrain",
                        feet_y=64)
        # height 4 != order height 6 -> no snap.
        out = po._apply_order_volume([d], self.ORDER, "Evaluator")[0]
        self.assertEqual((out["x"], out["y"], out["z"]), (2, 64, -15))

        # height 6 == order height 6 -> snap; the order's box wins AS-IS:
        # bottom y0 116, height 6, top y1 121, and the carried feet_y stays 64.
        d2 = self._clear(height=6, depth_below=3, collect="drops", clear_scope="terrain",
                         feet_y=64)
        with mock.patch.object(po, "_bot_feet_cell", return_value=(10, 64, -7)):
            out2 = po._apply_order_volume([d2], self.ORDER, "Evaluator")[0]
        self.assertEqual((out2["x"], out2["y"], out2["z"]), (0, 116, 0))
        self.assertEqual(out2["extra"]["height"], 6)
        self.assertEqual(out2["extra"]["depth"], 16)
        self.assertEqual(out2["y"] + out2["extra"]["height"] - 1, 121, "top is y1")
        self.assertEqual(out2["extra"]["feet_y"], 64,
                         "feet_y is the bot's real feet y, carried through the snap")
        # feet 64 - order y0 116 = -52 -> clamped to 0 (order box above the
        # feet: nothing below them belongs to the order's box).
        self.assertEqual(out2["extra"]["depth_below"], 0)

    def test_depth_below_is_a_clamped_hint_and_the_order_box_keeps_its_extent(self):
        order_deep = {"x": 0, "y": 59, "z": 0, "size": 16, "depth": 16, "height": 6}
        d = self._clear(height=6, depth_below=3, collect="drops", clear_scope="terrain",
                        feet_y=64)
        with mock.patch.object(po, "_bot_feet_cell", return_value=(10, 64, -7)):
            out = po._apply_order_volume([d], order_deep, "Evaluator")[0]
        self.assertEqual(out["extra"]["depth_below"], 5)  # 64 - 59, a hint only
        self.assertEqual(out["extra"]["height"], 6, "the order box's own height, as-is")
        self.assertEqual(out["y"] + out["extra"]["height"] - 1, 64, "top is y1")
        self.assertEqual(out["extra"]["feet_y"], 64)
        # Cap edge (lead 13:09Z): a 16-tall order box 40..55 with the feet at
        # 64 — the cap at 8 bites. The box is the order's, 40..55; the
        # teleport uses the carried feet_y 64, never origin.y + depth_below
        # (40 + 8 = 48 would be underground inside the box it clears).
        order_way_down = {"x": 0, "y": 40, "z": 0, "size": 16, "depth": 16, "height": 16}
        d_deep = self._clear(height=16, depth_below=3, collect="drops",
                             clear_scope="terrain", feet_y=64)
        with mock.patch.object(po, "_bot_feet_cell", return_value=(10, 64, -7)):
            out2 = po._apply_order_volume([d_deep], order_way_down, "Evaluator")[0]
        self.assertEqual(out2["extra"]["depth_below"], 8)  # capped
        self.assertEqual(out2["extra"]["height"], 16, "order box as-is")
        self.assertEqual(out2["y"], 40)
        self.assertEqual(out2["y"] + out2["extra"]["height"] - 1, 55, "top is y1")
        self.assertEqual(out2["extra"]["feet_y"], 64,
                         "teleport y is the real feet y, outside the 40..55 volume")

    def test_snap_above_feet_keeps_the_whole_order_box_and_the_real_feet_y(self):
        """Lead 13:09Z: an order box above the feet (116..121, feet at 64) —
        the order's box wins as-is (height 6, top 121) and the teleport y is
        the carried feet_y 64, not origin.y + depth_below (116, inside the
        volume)."""
        d = self._clear(height=6, depth_below=3, collect="drops", clear_scope="terrain",
                        feet_y=64)
        order_above = {"x": 0, "y": 116, "z": 0, "size": 16, "depth": 16, "height": 6}
        with mock.patch.object(po, "_bot_feet_cell", return_value=(10, 64, -7)):
            out = po._apply_order_volume([d], order_above, "Evaluator")[0]
        self.assertEqual(out["extra"]["depth_below"], 0)
        self.assertEqual(out["extra"]["height"], 6)
        self.assertEqual(out["y"] + out["extra"]["height"] - 1, 121)
        self.assertEqual(out["extra"]["feet_y"], 64)

    def test_snap_above_feet_short_box_is_kept_as_is_not_lifted(self):
        """Review blocker 57c5bb7: an order box above the feet (116..117, 2
        layers tall) snaps with depth_below 0 and height 2 — the mod's as-is
        sweep must not lift it to the plain-clear floor of 3 (116..118)."""
        d = self._clear(height=2, depth_below=1, collect="drops",
                        clear_scope="terrain", feet_y=64)
        order_short = {"x": 0, "y": 116, "z": 0, "size": 16, "depth": 16, "height": 2}
        with mock.patch.object(po, "_bot_feet_cell", return_value=(10, 64, -7)):
            out = po._apply_order_volume([d], order_short, "Evaluator")[0]
        self.assertEqual(out["extra"]["depth_below"], 0)
        self.assertEqual(out["extra"]["height"], 2,
                         "the order box's own height, as-is")
        self.assertEqual(out["y"], 116)
        self.assertEqual(out["y"] + out["extra"]["height"] - 1, 117,
                         "top is y1 — never extended to 118")
        self.assertEqual(out["extra"]["feet_y"], 64)

    def test_snap_never_drops_depth_below_even_when_feet_unreadable(self):
        d = self._clear(height=6, depth_below=3, collect="drops", clear_scope="terrain")
        with mock.patch.object(po, "_bot_feet_cell", return_value=None):
            out = po._apply_order_volume([d], self.ORDER, "Evaluator")[0]
        self.assertEqual((out["x"], out["y"], out["z"]), (0, 116, 0))
        self.assertIn("depth_below", out["extra"],
                      "the snap MUST NOT drop extra.depth_below")
        self.assertEqual(out["extra"]["depth_below"], 3,
                         "feet unreadable: the hint is kept, never dropped")

    def test_a_plain_clear_snap_is_unchanged(self):
        """depth_below 0 on a plain clear: the old height comparison and the
        old extra, no depth_below key added."""
        d = {"kind": "BUILD", "target": "clear", "x": 2, "y": 64, "z": -15,
             "extra": {"size": 16, "height": 6, "depth": 16}}
        out = po._apply_order_volume([d], self.ORDER, "Evaluator")[0]
        self.assertEqual((out["x"], out["y"], out["z"]), (0, 116, 0))
        self.assertNotIn("depth_below", out["extra"])


class TerrainCriteriaTest(unittest.TestCase):
    """Spec: "A mining clear's terrain criterion is `terrain_left == 0`,
    where terrain_left is the count the mod reports in the clear directive's
    result: the natural-terrain blocks left inside its own per-column sweeps."
    The agent never queries blocks and never re-derives a box: the criterion
    is the mod-reported count. A plain clear keeps the every-cell-air clauses.
    """

    def _crit(self, directives, criteria="block at (0,118,0) is minecraft:air"):
        from types import SimpleNamespace
        sub = SimpleNamespace(criteria=criteria)
        return po._derive_build_criteria(sub, directives)

    def _mining_clear(self, **ex):
        e = {"size": 3, "height": 4, "depth": 3, "collect": "drops",
             "clear_scope": "terrain"}
        e.update(ex)
        return {"kind": "BUILD", "target": "clear", "x": 2, "y": 61, "z": -15,
                "extra": e}

    def test_a_mining_clear_derives_the_mod_reported_terrain_left_clause(self):
        crit = self._crit([self._mining_clear()])
        # The mod-reported count, never a bounding box and never per-cell air.
        self.assertNotIn("minecraft:air", crit)
        self.assertNotIn("no natural terrain", crit)
        self.assertEqual(crit, "terrain_left == 0")

    def test_a_plain_clear_keeps_the_every_cell_air_clauses(self):
        d = {"kind": "BUILD", "target": "clear", "x": 2, "y": 64, "z": -15,
             "extra": {"size": 3, "height": 2, "depth": 3}}
        crit = self._crit([d])
        self.assertEqual(len(crit.split(" AND ")), 3 * 3 * 2)
        self.assertIn("block at (2,64,-15) is minecraft:air", crit)
        self.assertNotIn("terrain_left", crit)

    def test_terrain_left_zero_passes_and_never_queries_the_world(self):
        import criteria_eval
        crit = self._crit([self._mining_clear()])
        from types import SimpleNamespace
        sub = SimpleNamespace(criteria=crit)

        with mock.patch.object(criteria_eval.api, "block_at",
                               side_effect=AssertionError("agent must not query blocks")):
            ok, strategy, reason = criteria_eval.evaluate(
                "bot", sub,
                last_result_text="COMPLETED BUILD {'items_collected': 5} result={'terrain_left': 0}")
        self.assertTrue(ok, reason)
        self.assertEqual(strategy, "terrain_left")
        self.assertIn("terrain_left == 0", reason)

    def test_terrain_left_nonzero_fails_even_when_the_result_says_completed(self):
        import criteria_eval
        crit = self._crit([self._mining_clear()])
        from types import SimpleNamespace
        sub = SimpleNamespace(criteria=crit)

        ok, strategy, reason = criteria_eval.evaluate(
            "bot", sub,
            last_result_text="COMPLETED BUILD {'items_collected': 5} result={'terrain_left': 3}")
        self.assertFalse(ok)
        self.assertEqual(strategy, "terrain_left")
        self.assertIn("terrain_left=3", reason)

    def test_a_refused_clear_fails_on_its_refusal_not_a_count(self):
        import criteria_eval
        crit = self._crit([self._mining_clear()])
        from types import SimpleNamespace
        sub = SimpleNamespace(criteria=crit)

        ok, strategy, reason = criteria_eval.evaluate(
            "bot", sub,
            last_result_text="FAILED BUILD no terrain within cap")
        self.assertFalse(ok)
        # The terrain strategy decides the terrain_left clause and honours
        # the failure token first (never "COMPLETED" over a refusal).
        self.assertEqual(strategy, "terrain_left")
        self.assertIn("failure token", reason)

    def test_terrain_left_with_no_count_in_a_completed_result_is_not_met(self):
        import criteria_eval
        crit = self._crit([self._mining_clear()])
        from types import SimpleNamespace
        sub = SimpleNamespace(criteria=crit)

        ok, strategy, reason = criteria_eval.evaluate(
            "bot", sub, last_result_text="COMPLETED BUILD {}")
        # Spec: the criterion IS terrain_left == 0 (the mod-reported count);
        # a COMPLETED token without the count must not satisfy it.
        self.assertFalse(ok)
        self.assertEqual(strategy, "terrain_left")
        self.assertIn("terrain_left missing", reason)
        # No result text at all leaves it to the L3 fallback / inconclusive.
        ok2, strategy2, _ = criteria_eval.evaluate("bot", sub, last_result_text="")
        self.assertFalse(ok2)
        self.assertEqual(strategy2, "inconclusive")

    def test_terrain_vs_built_classification_is_exact_not_substring(self):
        import criteria_eval as ce
        for b in ("minecraft:stone", "minecraft:dirt", "minecraft:gravel",
                  "minecraft:deepslate_iron_ore", "minecraft:netherrack",
                  "minecraft:soul_soil", "minecraft:clay", "minecraft:basalt"):
            self.assertTrue(ce.is_natural_terrain_block(b), b)
        for b in ("minecraft:stone_bricks", "minecraft:deepslate_bricks",
                  "minecraft:oak_planks", "minecraft:oak_log",
                  "minecraft:lantern", "minecraft:glass", "minecraft:air",
                  "other:stone"):
            self.assertFalse(ce.is_natural_terrain_block(b), b)


class SurfaceAnchorMarkerTest(unittest.TestCase):
    """Spec: the mod's surface anchor runs only on a synthesised mining clear;
    an order box snapped by _apply_order_volume keeps its box as-is and
    carries the `order_box` marker the mod keys on."""

    def test_a_snap_writes_the_order_box_marker(self):
        order = {"x": 0, "y": 116, "z": 0, "size": 16, "depth": 16, "height": 6}
        d = {"kind": "BUILD", "target": "clear", "x": 2, "y": 64, "z": -15,
             "extra": {"size": 16, "height": 6, "depth": 16,
                       "collect": "drops", "clear_scope": "terrain",
                       "depth_below": "3", "feet_y": "64"}}
        out = po._apply_order_volume([d], order, "Evaluator")[0]
        self.assertEqual(out["extra"].get("order_box"), "1")
        # the order box still wins as-is
        self.assertEqual((out["x"], out["y"], out["z"]), (0, 116, 0))

    def test_a_synthesised_mining_clear_carries_no_order_box_marker(self):
        d = {"kind": "BUILD", "target": "clear", "x": 2, "y": 61, "z": -15,
             "extra": {"size": 3, "height": 4, "depth": 3,
                       "collect": "drops", "clear_scope": "terrain"}}
        out = po._apply_order_volume([d], None, "Evaluator")[0]
        self.assertNotIn("order_box", out["extra"])
        # The planner writes no surface height either.
        self.assertNotIn("surface_y", out["extra"])

    def test_terrain_vs_built_classification_is_exact_not_substring(self):
        import criteria_eval as ce
        for b in ("minecraft:stone", "minecraft:dirt", "minecraft:gravel",
                  "minecraft:deepslate_iron_ore", "minecraft:netherrack",
                  "minecraft:soul_soil", "minecraft:clay", "minecraft:basalt"):
            self.assertTrue(ce.is_natural_terrain_block(b), b)
        for b in ("minecraft:stone_bricks", "minecraft:deepslate_bricks",
                  "minecraft:oak_planks", "minecraft:oak_log",
                  "minecraft:lantern", "minecraft:glass", "minecraft:air",
                  "other:stone"):
            self.assertFalse(ce.is_natural_terrain_block(b), b)


if __name__ == "__main__":
    unittest.main()

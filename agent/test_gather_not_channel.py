#!/usr/bin/env python3
"""Gather targets are never pre-provisioned (openspec gather-not-channel).

The live defect (mine_stone, 14x5 smoke): L2 prepended `CHANNEL stone 16` to a
subtask whose directive was `MINE stone 16`. The bot then held 16 stone it never
mined, the MINE broke its own stone_bricks wall for zero drops, and the
subtask's world-state criterion ("holdings 16/16 of minecraft:stone") passed on
the channelled stock.

Each test names the mutation it kills. Run:

  (ulimit -v 4194304; cd agent && nice -n 19 python3 test_gather_not_channel.py)
"""
from __future__ import annotations

import os
import re
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import plan_orchestrator
from plan_orchestrator import _gather_targets, _provision_materials


class GatherTargetsTest(unittest.TestCase):
    """_gather_targets names what a subtask produces, as items."""

    def test_mine_stone_names_the_dropped_item(self):
        # KILLS: guarding only the block id. stone's drop is cobblestone, and
        # mine_stone's criterion counts cobblestone, so a channel of
        # cobblestone would still satisfy it.
        self.assertIn("minecraft:cobblestone",
                      _gather_targets([{"kind": "MINE", "target": "minecraft:stone"}]))
        self.assertIn("minecraft:stone",
                      _gather_targets([{"kind": "MINE", "target": "minecraft:stone"}]))

    def test_ore_target_names_its_raw_drop(self):
        # KILLS: mapping only stone. iron_ore drops raw_iron.
        got = _gather_targets([{"kind": "MINE", "target": "iron_ore"}])
        self.assertIn("minecraft:raw_iron", got)
        self.assertIn("minecraft:iron_ore", got)

    def test_a_block_that_drops_itself_is_guarded_under_its_own_id(self):
        # KILLS: assuming every target has a different drop id and adding a
        # bogus second name. oak_log drops oak_log.
        self.assertEqual({"minecraft:oak_log"},
                         _gather_targets([{"kind": "MINE", "target": "oak_log"}]))

    def test_a_consumer_only_subtask_has_no_gather_targets(self):
        # KILLS: treating every subtask as a gather, which would switch
        # provisioning off for BUILD and re-starve it.
        self.assertEqual(set(),
                         _gather_targets([{"kind": "BUILD", "target": "wall",
                                           "material": "quartz_block"}]))


class ProvisioningTest(unittest.TestCase):
    """_provision_materials channelled the gather target; it must not."""

    def _run(self, directives, criteria="", owned=None):
        inv = {"inventory": [{"item": k, "count": v} for k, v in (owned or {}).items()]}
        with mock.patch.object(plan_orchestrator.api, "effective_inventory",
                               return_value=inv):
            return _provision_materials("bot", directives, criteria)

    def test_a_mine_subtask_is_not_pre_funded(self):
        # KILLS: the shipped behaviour — prepending CHANNEL for any shortfall,
        # including the subtask's own gather target.
        directives = [{"kind": "MINE", "target": "minecraft:stone", "count": 16}]
        out = self._run(directives,
                        criteria="inventory has at least 16 minecraft:cobblestone")
        channels = [d for d in out if str(d.get("kind", "")).upper() == "CHANNEL"]
        self.assertEqual([], channels,
                         "a gather subtask must not be handed its own result")

    def test_a_build_subtask_is_still_provisioned(self):
        # KILLS: over-excluding — disabling provisioning for everything, which
        # re-creates the round-5 starvation the provisioner exists to prevent.
        directives = [{"kind": "BUILD", "target": "wall",
                       "extra": {"material": "quartz_block", "height": 3}}]
        out = self._run(directives)
        channels = [d for d in out if str(d.get("kind", "")).upper() == "CHANNEL"]
        self.assertTrue(channels, "a consumer subtask must still be provisioned")
        self.assertEqual("minecraft:quartz_block", channels[0]["target"])

    def test_a_provisioned_consumer_is_unaffected_by_a_farm_target(self):
        # KILLS: a gather target in the subtask silently suppressing unrelated
        # consumer provisioning as well (over-broad exclusion).
        directives = [
            {"kind": "FARM", "target": "wheat"},
            {"kind": "BUILD", "target": "shelter",
             "extra": {"material": "oak_planks", "height": 3}},
        ]
        out = self._run(directives)
        channels = [d for d in out if str(d.get("kind", "")).upper() == "CHANNEL"]
        # Chunked (64 at a time), so a large need is several CHANNELs — assert
        # the material, not the count.
        self.assertEqual({"minecraft:oak_planks"},
                         {c["target"] for c in channels})


class ParityTest(unittest.TestCase):
    """The Python drop table must not drift from the Java authority.

    `_BLOCK_TO_DROP` is a hand-kept copy of `MineBehavior.resolveDrop`
    (MineBehavior.java). If that table gains a mapping and this one does not, a
    gather of that block silently stops being protected from pre-provisioning —
    the original defect, reintroduced by drift. So this reads the Java source
    rather than restating either table.
    """

    JAVA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src",
                        "main", "java", "com", "sigmastrain", "aiplayermod",
                        "brain", "behavior", "MineBehavior.java")

    def _java_drop_map(self):
        """Parse `if (<test>) return "minecraft:<item>";` lines from resolveDrop."""
        with open(self.JAVA, encoding="utf-8") as fh:
            src = fh.read()
        body = src.split("public static String resolveDrop", 1)[1]
        body = body.split("\n    }", 1)[0]
        pairs = {}
        # Only the exact-equality form is unambiguously a single block name:
        #   if (stripped.equals("stone")) return "minecraft:cobblestone";
        for name, item in re.findall(
                r'stripped\.equals\("([a-z_]+)"\)\)\s*return\s*"minecraft:([a-z_]+)"', body):
            pairs[name] = item
        # The `contains` form names a family (e.g. iron_ore matches
        # deepslate_iron_ore); record it under the bare family name too.
        for name, item in re.findall(
                r't\.contains\("([a-z_]+)"\)\)\s*return\s*"minecraft:([a-z_]+)"', body):
            pairs.setdefault(name, item)
        return pairs

    def test_every_java_block_to_drop_pair_is_in_the_python_table(self):
        java = self._java_drop_map()
        self.assertTrue(java, "parsed no mappings from resolveDrop — the parser "
                              "drifted, not the code")
        missing = {b: item for b, item in java.items()
                   if plan_orchestrator._BLOCK_TO_DROP.get(b) != item}
        self.assertEqual({}, missing,
                         "resolveDrop has block->drop mappings the agent's "
                         "_BLOCK_TO_DROP lacks or disagrees with; a gather of "
                         "those blocks is not protected from pre-provisioning")

    def test_stone_maps_to_cobblestone_on_both_sides(self):
        # The one mapping the live defect turned on, pinned by name on both
        # sides so a refactor of either table cannot quietly change it.
        self.assertEqual("cobblestone", self._java_drop_map()["stone"])
        self.assertEqual("cobblestone", plan_orchestrator._BLOCK_TO_DROP["stone"])


if __name__ == "__main__":
    unittest.main(verbosity=2)

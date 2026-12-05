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
import criteria_eval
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

    def test_a_deepslate_ore_names_its_raw_drop(self):
        # KILLS: an exact-key table. Java resolves drops with `t.contains(
        # "iron_ore")`, so a MINE of deepslate_iron_ore yields raw_iron.
        # REVIEW-4795bb6: this was a live hole — deepslate_iron_ore is a
        # routine planner target (plan_orchestrator.py:988), so a subtask that
        # mined it pre-provisioned raw_iron 16, the very item its criterion
        # counts. Same defect as mine_stone, through a key the table lacked.
        got = _gather_targets([{"kind": "MINE", "target": "deepslate_iron_ore"}])
        self.assertIn("minecraft:raw_iron", got)
        self.assertIn("minecraft:deepslate_iron_ore", got)

    def test_every_deepslate_ore_variant_is_guarded(self):
        # KILLS: normalising only deepslate_iron_ore. The whole family is
        # reachable (plan_orchestrator.py:985-991 names them as planner targets).
        for block, drop in (("deepslate_gold_ore", "raw_gold"),
                            ("deepslate_copper_ore", "raw_copper"),
                            ("deepslate_diamond_ore", "diamond"),
                            ("deepslate_coal_ore", "coal"),
                            ("deepslate_emerald_ore", "emerald"),
                            ("deepslate_lapis_ore", "lapis_lazuli"),
                            ("deepslate_redstone_ore", "redstone")):
            with self.subTest(block=block):
                self.assertIn(f"minecraft:{drop}",
                              _gather_targets([{"kind": "MINE", "target": block}]))

    def test_nether_quartz_ore_names_its_drop(self):
        # KILLS: an exact "quartz_ore" key. Java's contains(quartz_ore) also
        # matches nether_quartz_ore, so the exact key alone is not the rule.
        self.assertIn("minecraft:quartz",
                      _gather_targets([{"kind": "MINE", "target": "nether_quartz_ore"}]))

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
    """The Python drop predicate must not drift from the Java authority.

    `_drop_for_block` mirrors `MineBehavior.resolveDrop` (MineBehavior.java).
    If that method gains a rule and this one does not, a gather of that block
    silently stops being protected from pre-provisioning — the original defect,
    reintroduced by drift. So this reads the Java source rather than restating
    either side.

    The first version of this test compared explicit names to a dict and was
    blind to `contains` families by construction (REVIEW-4795bb6). It now
    applies the parsed rules to probes, so a `contains` rule is exercised on
    the prefixed variants it actually matches.
    """

    JAVA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src",
                        "main", "java", "com", "sigmastrain", "aiplayermod",
                        "brain", "behavior", "MineBehavior.java")

    def test_every_java_drop_rule_is_reproduced_by_the_python_predicate(self):
        # KILLS: enumerating explicit names instead of mirroring the rule. The
        # earlier version read only `stripped.equals(...)` and `t.contains(...)`
        # literals and compared them to a dict — which structurally cannot
        # cover what a contains rule actually matches.
        rules = self._java_drop_rules()
        self.assertTrue(rules, "parsed no rules from resolveDrop — the parser "
                               "drifted, not the code")
        probes = []
        for kind, name, item in rules:
            probes.append(name)                       # the rule's own name
            if kind == "contains":
                # A contains rule must catch a prefixed variant, which is the
                # precise case an exact-key table misses.
                probes.append("deepslate_" + name)
                probes.append("nether_" + name)
        for block in probes:
            expected = self._java_resolve(block)
            self.assertEqual(
                expected, plan_orchestrator._drop_for_block(block),
                f"{block}: resolveDrop yields {expected!r}, the Python "
                f"predicate yields {plan_orchestrator._drop_for_block(block)!r}"
                "; a gather of this block is not protected from pre-provisioning")

    def _java_drop_rules(self):
        """Parse (kind, name, item) in source order — order is the semantics."""
        with open(self.JAVA, encoding="utf-8") as fh:
            src = fh.read()
        body = src.split("public static String resolveDrop", 1)[1]
        body = body.split("\n    }", 1)[0]
        rules = []
        for line in body.splitlines():
            m = re.search(r't\.contains\("([a-z_]+)"\)\)\s*return\s*"minecraft:([a-z_]+)"', line)
            if m:
                rules.append(("contains", m.group(1), m.group(2)))
                continue
            m = re.search(r'stripped\.equals\("([a-z_]+)"\)\)\s*return\s*"minecraft:([a-z_]+)"', line)
            if m:
                rules.append(("exact", m.group(1), m.group(2)))
        return rules

    def _java_resolve(self, block):
        """Apply resolveDrop's rules to `block` in source order.

        The log rule is MODELLED here rather than parsed, deliberately. Its
        return is a concatenation (`"minecraft:" + ...`), which the parser
        does not match, so a parsed-rules-only model skips it on BOTH sides and
        cannot tell the rule from the fallback (REVIEW-ab5ac69 item 1). Writing
        the expected value out independently is what makes removing the rule
        from the predicate actually redden this test.
        """
        t = block.lower()
        stripped = t.split(":", 1)[1] if ":" in t else t
        for kind, name, item in self._java_drop_rules():
            if (kind == "contains" and name in t) or \
               (kind == "exact" and stripped == name):
                return item
            # Java: `if (t.contains("log")) return "minecraft:" + stripped`
            # sits between ancient_debris and cobblestone in the cascade.
            if kind == "contains" and name == "ancient_debris" \
                    and "log" in t:
                return stripped
        return stripped

    def test_the_log_concat_rule_is_modelled_independently_of_the_parser(self):
        """KILLS: the mutant REVIEW-ab5ac69 named — the predicate loses ONLY
        the log rule, keeps everything else, and the whole suite stays green.

        That mutant survived because both the parser and the predicate skipped
        the log return, so they agreed on skipping it. This asserts the rule in
        both directions: the parser does NOT see it (so it cannot be the thing
        supplying the expectation), and the predicate DOES reproduce it."""
        parsed = self._java_drop_rules()
        self.assertNotIn("log", [name for _, name, _ in parsed],
                         "the parser now matches the log-concatenation return; "
                         "this model and the parser must not both cover it, or "
                         "the independence this test relies on is gone")

        # Prefixes Java's `contains("log")` must catch. A pure round-trip
        # cannot distinguish rule from fallback -- the expected value is
        # written out here, from Java's expression, not read from the code
        # under test.
        for block in ("oak_log", "spruce_log", "birch_log",
                      "stripped_oak_log", "stripped_dark_oak_log",
                      "minecraft:jungle_log", "acacia_log"):
            # Java: `t.contains(":") ? t.split(":")[1] : t` — a bare id stays.
            expected = block.split(":", 1)[1].lower() if ":" in block \
                else block.lower()
            self.assertEqual(
                expected, plan_orchestrator._drop_for_block(block),
                f"{block}: Java's log rule yields {expected!r}, the Python "
                f"predicate yields "
                f"{plan_orchestrator._drop_for_block(block)!r}")
            # And the independence check above must hold for it too.
            self.assertEqual(expected, self._java_resolve(block))

    def test_stone_maps_to_cobblestone_on_both_sides(self):
        # The one mapping the live defect turned on, pinned by name on both
        # sides so a refactor of either table cannot quietly change it.
        self.assertEqual("cobblestone", self._java_resolve("stone"))
        self.assertEqual("cobblestone", plan_orchestrator._drop_for_block("stone"))


class GatherCriterionAcceptsTheDropTest(unittest.TestCase):
    """A gather criterion for a block is met by holdings of that block's drop.

    Live regression (rerun-c631df8, craft_pickaxe q1:113-169): with
    pre-provisioning removed, the bot mined stone and received cobblestone,
    while the criterion read "holdings 0/3 of minecraft:stone" nine times
    running. The item it was counting could never appear.

    Each test names the mutation it kills.
    """

    def _holdings(self, items):
        """A fake effective_inventory holding {item_id: count}."""
        return {"inventory": [{"item": i, "carried": n, "vault": 0}
                              for i, n in items.items()]}

    def _eval(self, criterion, holdings):
        from criteria_eval import _eval_clause
        sub = {"bot": "Tester", "criteria": criterion}
        with mock.patch.object(criteria_eval.api, "effective_inventory",
                               return_value=self._holdings(holdings)):
            return _eval_clause("Tester", criterion)

    def test_cobblestone_satisfies_a_stone_criterion(self):
        # Kills: dropping the drop-id from `wanted` (the live regression).
        ok, reason = self._eval("inventory contains 3 minecraft:stone",
                                {"minecraft:cobblestone": 3})
        self.assertTrue(ok, f"3 cobblestone must satisfy a stone criterion: {reason}")

    def test_the_mapping_is_the_one_the_guard_uses(self):
        # Kills: a second, divergent block->drop table in criteria_eval.
        for block, expected in [("stone", "cobblestone"),
                                ("deepslate_iron_ore", "raw_iron"),
                                ("iron_ore", "raw_iron"),
                                ("nether_quartz_ore", "quartz")]:
            with self.subTest(block=block):
                self.assertEqual(
                    plan_orchestrator._drop_for_block(block),
                    criteria_eval._drop_for_block(block),
                    f"{block}: the guard and the criterion must use one mapping")

    def test_a_real_item_with_no_drop_still_counts(self):
        # Kills: replacing item_id with its drop instead of accepting both.
        # A bot holding literal `stone` items must still satisfy the criterion.
        ok, reason = self._eval("inventory contains 3 minecraft:stone",
                                {"minecraft:stone": 3})
        self.assertTrue(ok, f"3 actual stone must satisfy a stone criterion: {reason}")

    def test_a_non_block_item_is_unaffected(self):
        # Kills: applying the mapping to items that are not blocks.
        ok, _ = self._eval("inventory contains 4 minecraft:stick",
                           {"minecraft:stick": 4})
        self.assertTrue(ok)
        ok, reason = self._eval("inventory contains 4 minecraft:stick",
                                {"minecraft:cobblestone": 99})
        self.assertFalse(ok, f"cobblestone must not satisfy a stick criterion: {reason}")

    def test_a_shortfall_stays_short(self):
        # Kills: counting the union as satisfied on any nonzero holdings.
        ok, reason = self._eval("inventory contains 3 minecraft:stone",
                                {"minecraft:cobblestone": 2})
        self.assertFalse(ok, f"2 cobblestone is not 3: {reason}")

    def test_the_two_ids_do_not_double_count_one_stack(self):
        # Kills: summing item_id and drop_id from the same inventory row twice.
        ok, reason = self._eval("inventory contains 3 minecraft:stone",
                                {"minecraft:stone": 1,
                                 "minecraft:cobblestone": 2})
        self.assertTrue(ok, reason)
        ok, reason = self._eval("inventory contains 3 minecraft:stone",
                                {"minecraft:cobblestone": 2})
        self.assertFalse(ok, f"2 of 3 must not pass by also counting stone: {reason}")

    def test_the_reason_names_the_id_actually_counted(self):
        # Kills: appending "via drop" whenever drop_id != item_id, regardless of
        # which id was counted. That line told a bot holding literal stone it
        # had counted cobblestone -- the diagnostic a human debugs from, lying.
        ok, reason = self._eval("inventory contains 3 minecraft:stone",
                                {"minecraft:stone": 3})
        self.assertTrue(ok, reason)
        self.assertNotIn("via drop", reason,
                         f"literal stone must not be reported as a drop: {reason}")
        self.assertIn("as the named item", reason, reason)

    def test_the_reason_still_names_the_drop_when_the_drop_was_counted(self):
        # Kills: removing the drop label entirely to satisfy the test above.
        ok, reason = self._eval("inventory contains 3 minecraft:stone",
                                {"minecraft:cobblestone": 3})
        self.assertTrue(ok, reason)
        self.assertIn("via drop minecraft:cobblestone", reason,
                      f"cobblestone holdings must say so: {reason}")


if __name__ == "__main__":
    unittest.main(verbosity=2)

"""World-state predicates: the verdict each one reaches, and its failure modes.

The predicates are pure, so these tests feed them readings directly. Each test
that asserts a PASS is paired with one asserting the near-miss FAILS, because a
check that passes everything is the same as no check -- and for these orders a
model deciding is exactly what the harness exists to avoid.
"""
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import world_checks as W

AIR = "minecraft:air"
STONE = "minecraft:stone"


def volume(radius=2, height=2, fill="air"):
    """A full 5x5x5 (or sized) coord->block map, all air unless filled."""
    d = {}
    for x in range(-radius, radius + 1):
        for y in range(-height, height + 1):
            for z in range(-radius, radius + 1):
                d[(x, y, z)] = AIR if fill == "air" else fill
    return d


class TestClearArea(unittest.TestCase):
    def test_all_air_passes(self):
        ok, why = W.clear_area_ok(volume())
        self.assertTrue(ok, why)

    def test_one_solid_block_fails_and_names_it(self):
        v = volume()
        v[(1, 0, 0)] = STONE
        ok, why = W.clear_area_ok(v)
        self.assertFalse(ok)
        self.assertIn("(1,0,0)", why)
        self.assertIn(STONE, why)

    def test_cave_air_and_void_air_count_as_clear(self):
        v = volume()
        v[(0, 0, 0)] = "minecraft:cave_air"
        v[(1, 1, 1)] = "minecraft:void_air"
        ok, why = W.clear_area_ok(v)
        self.assertTrue(ok, why)

    def test_empty_reading_raises_not_passes(self):
        # A volume that was never read must not look like an empty one.
        with self.assertRaises(W.WorldCheckError):
            W.clear_area_ok({})

    def test_any_unread_cell_raises_not_fails_or_passes(self):
        # An unreadable cell (None) must not be graded as solid (a false fail)
        # nor as air (a false pass): refuse the verdict.
        v = volume()
        v[(0, 0, 0)] = None
        with self.assertRaises(W.WorldCheckError):
            W.clear_area_ok(v)


class TestHut(unittest.TestCase):
    def _region(self, ox=0, oz=0, walls=16, roof=4, size=9, top=2):
        """A read box `size` wide, walls at y 0..top, a hut with `walls` solid
        ring cells and `roof` solid cells over the interior, placed at an
        offset (ox,oz) from the box's corner. Everything else is air."""
        cells = [(x, y, z) for x in range(size) for z in range(size)
                 for y in range(top + 1)]
        region = {c: AIR for c in cells}
        ring = [(x, 0, z) for x in range(5) for z in range(5)
                if x in (0, 4) or z in (0, 4)]
        for i, (dx, _y, dz) in enumerate(ring):
            b = STONE if i < walls else AIR
            for y in range(top + 1):
                region[(ox + dx, y, oz + dz)] = b
        for i, (dx, dz) in enumerate([(x, z) for x in range(1, 4) for z in range(1, 4)]):
            region[(ox + dx, top, oz + dz)] = STONE if i < roof else AIR
        return region

    def test_full_ring_passes(self):
        ok, why = W.hut_ok(self._region())
        self.assertTrue(ok, why)

    def test_unread_cells_do_not_count_as_walls(self):
        # THE FAR-CORNER FALSE RING: on a big read box, cells whose reply never
        # parsed come back None. Counting them as solid let an EMPTY world read
        # as a full hut and passed do-nothing. Build an all-air region and set a
        # 5x5 perimeter to None: old code -> 16 "solid" -> PASS; new -> no ring.
        r = self._region(walls=0, roof=0, size=13)
        ring = [(x, 0, z) for x in range(5) for z in range(5)
                if x in (0, 4) or z in (0, 4)]
        for c in ring:
            r[c] = None
        ok, why = W.hut_ok(r)
        self.assertFalse(ok, why)

    def test_mostly_unread_region_raises_not_verdicts(self):
        # If a large share is unreadable the region is untrustworthy: raise.
        r = {c: None for c in
             [(x, y, z) for x in range(9) for z in range(9) for y in range(3)]}
        with self.assertRaises(W.WorldCheckError):
            W.hut_ok(r)

    def test_offset_bot_built_hut_passes(self):
        # THE #4 REGRESSION: buildShelter puts the hut at an offset from the
        # bot (origin = bot + 2*facing). A perfect offset hut MUST pass; the
        # old centred-ring check read 7/16 and failed it.
        ok, why = W.hut_ok(self._region(ox=2, oz=2))
        self.assertTrue(ok, why)

    def test_sparse_ring_fails(self):
        ok, why = W.hut_ok(self._region(walls=6))
        self.assertFalse(ok)
        self.assertIn("wall", why)

    def test_all_air_region_fails(self):
        ok, why = W.hut_ok(self._region(walls=0, roof=0))
        self.assertFalse(ok)
        self.assertIn("wall", why)

    def test_single_layer_ring_fails_it_needs_height(self):
        # THE 2026-12-02 LIVE BUG: the bot spawns on natural hillside terrain
        # (normal world). Its surface filled a 16/16 perimeter at y=118 only
        # (9/16 at 119, 3/16 at 120), and the OLD per-layer-max check passed the
        # do-nothing world as a hut. A flat ring with no wall height must FAIL.
        # Build a perfect-height region, then keep only the y=0 layer solid.
        region = self._region(walls=0, roof=0)
        ring = [(ox + dx, 0, oz + dz) for ox in (4,) for oz in (4,)
                for dx in range(5) for dz in range(5)
                if dx in (0, 4) or dz in (0, 4)]
        for c in ring:
            region[c] = STONE
        ok, why = W.hut_ok(region)
        self.assertFalse(ok, f"a single-layer ring must not pass: {why}")

    def test_three_layer_wall_passes_not_just_a_surface(self):
        # The complement: the same ring solid at every read wall layer is a real
        # hut wall and MUST pass. This is what stops the single-layer fix from
        # being a blanket "always fail".
        region = self._region(walls=0, roof=0)
        for y in range(3):          # all three read layers (walls 0..2)
            for dx in range(5):
                for dz in range(5):
                    if dx in (0, 4) or dz in (0, 4):
                        region[(4 + dx, y, 4 + dz)] = STONE
        ok, why = W.hut_ok(region)
        self.assertTrue(ok, why)

    def test_missing_region_raises(self):
        with self.assertRaises(W.WorldCheckError):
            W.hut_ok({})


class TestChest(unittest.TestCase):
    def test_one_chest_with_items_passes(self):
        ok, why = W.chest_stored_ok({(1, 2, 3): 7})
        self.assertTrue(ok, why)
        self.assertIn("(1,2,3)", why)

    def test_all_empty_chests_fail(self):
        ok, why = W.chest_stored_ok({(1, 2, 3): 0})
        self.assertFalse(ok)

    def test_no_chest_read_raises_not_fails(self):
        # "no chest read" with no evidence of whether a chest existed is a
        # harness fault, not a bot failure -- the strict default (chests_found
        # unknown) must keep raising.
        with self.assertRaises(W.WorldCheckError):
            W.chest_stored_ok({})

    def test_no_chest_placed_is_a_bot_fail_not_a_harness_error(self):
        # THE live 16-task smoke bug: the bot never placed a chest, the scan
        # found no chest block, and the empty map was raised as a harness ERROR
        # (rc=1, no JSON) instead of scored as a bot miss. A scan that counted
        # chests and found NONE must grade it as a failure, not raise.
        ok, why = W.chest_stored_ok({}, chests_found=0)
        self.assertFalse(ok)
        self.assertIn("no chest", why)

    def test_no_chest_reason_names_the_scan_extent_not_the_whole_world(self):
        # Lead, 12-02: a +-4 scan cannot rule out a chest further away, so the
        # reason must say WHERE it looked, not imply there is no chest anywhere.
        # Reviewer N-1 (12-02 14:37Z): it is a SQUARE column in x/z, so the
        # extent is "+-4 in x/z", not "r=4" (a corner is 5.66 away and IS read).
        ok, why = W.chest_stored_ok(
            {}, chests_found=0,
            scope={"centre": [0, 118, 0], "radius": 4, "y_range": [116, 120]})
        self.assertFalse(ok)
        self.assertIn("within +-4 in x/z", why)
        self.assertIn("9x9", why)
        self.assertNotIn("r=4", why)

    def test_chest_exists_but_unreadable_still_raises(self):
        # A chest that EXISTS but whose Items could not be read is still a
        # harness fault: an empty item map with chests_found > 0 must raise,
        # not be graded as a bot that stored nothing.
        with self.assertRaises(W.WorldCheckError):
            W.chest_stored_ok({}, chests_found=2)

    def test_a_failed_scan_is_a_harness_fault_not_a_bot_verdict(self):
        # Lead call (4)(b), 12-02: a read that RAISED is unread, never a bot
        # verdict. Even if the counts happen to be empty, a scan that could
        # not run must raise, and the reason must say the SCAN failed (not
        # "no chest was placed", which would blame the bot).
        with self.assertRaises(W.WorldCheckError) as cm:
            W.chest_stored_ok({}, chests_found=0,
                              scan_unreadable="RCON exec returned nothing")
        self.assertIn("scan itself failed", str(cm.exception))

    def test_found_but_unread_names_the_count(self):
        # Evidence for the next chase: a raise must say HOW MANY chest blocks
        # were seen but unread, so "in the box but unreadable" is not
        # indistinguishable from "no chest at all".
        with self.assertRaises(W.WorldCheckError) as cm:
            W.chest_stored_ok({}, chests_found=3)
        self.assertIn("3 chest block(s)", str(cm.exception))


class TestParsers(unittest.TestCase):
    def test_chest_counts_sum(self):
        # The exact reply shape Minecraft 1.21.1 emits for `data get block ...
        # Items` -- captured live 2026-12-02 from a chest filled via
        # `data merge`. Lowercase `count:`, a block-data wrapper, and an Items
        # ARRAY. The old fixture used camel-case `Count:` in a compound, which
        # the real server never prints, so a filled chest read as UNREAD and a
        # perfect build was failed (the 4.7 bug). This pins the real format.
        out = ('1, 118, 0 has the following block data: [{count: 32, Slot: 0b, '
               'id: "minecraft:cobblestone"}]\n')
        self.assertEqual(W.parse_chest_items(out), 32)

    def test_chest_counts_sum_multi_slot_lowercase(self):
        out = ('1, 118, 0 has the following block data: '
               '[{count: 3, Slot: 0b, id: "minecraft:oak_log"}, '
               '{count: 5, Slot: 1b, id: "minecraft:stone"}]')
        self.assertEqual(W.parse_chest_items(out), 8)

    def test_chest_counts_sum_capital_still_accepted(self):
        # A hand-written or older reply with camel-case `Count:` must also sum,
        # so the parser is case-insensitive rather than pinning one spelling.
        out = ('Cheh has the following block data: {Items: [{Count: 3b, id: '
               '"minecraft:oak_log"}, {Count: 5b, id: "minecraft:stone"}]}')
        self.assertEqual(W.parse_chest_items(out), 8)

    def test_chest_no_nbt_is_zero(self):
        # KEPT for older servers, but this string does NOT occur in 1.21.1
        # ("no NBT data" is the pre-1.13 shape). The real 1.21.1 empty shapes
        # are pinned by the test_chest_empty_1_21_1_* tests below; this one
        # guards the legacy branch only and must not be read as evidence of
        # what this server emits.
        self.assertEqual(W.parse_chest_items("That block has no NBT data"), 0)

    # --- Real EMPTY-chat reply shapes in 1.21.1 (the 12-03 bug) ----------
    # Every string below was read out of the decompiled 1.21.1 sources
    # (DataCommands / NbtPathArgument) plus the client jar's en_us.json.
    # The parser used to match ONLY "no nbt"/"does not have" -- pre-1.13
    # shapes that do not occur in 1.21.1 -- so an empty chest read as UNREAD
    # (None) and the caller reported a whole-scan harness fault. These pin
    # each real empty shape to ZERO.

    def test_chest_empty_1_21_1_is_zero(self):
        # Empty container: NbtPathArgument's "found no elements".
        self.assertEqual(
            W.parse_chest_items("Found no elements matching Items"), 0)

    def test_chest_not_a_block_entity_is_none_scan_fault(self):
        # NOT zero. "not a block entity" is the 4.7 block-entity-resolves-a-
        # tick-late HARNESS race (probe_perfect_build.py:398). The consumer
        # gates `if n is not None: items[cell] = n`, so 0 would put the cell
        # in the map and grade a harness race as a BOT FAILURE. None keeps it
        # out of the map -> "none could be read" -> harness fault, the honest
        # direction. This assertion exists so the race cannot silently regress
        # into a bot-fail grader.
        self.assertIsNone(
            W.parse_chest_items("The target block is not a block entity"))

    def test_chest_items_present_but_empty_is_zero(self):
        self.assertEqual(
            W.parse_chest_items(
                "1, 118, 0 has the following block data: Items:[]"), 0)

    def test_chest_bare_empty_block_data_is_zero(self):
        # The THIRD 1.21.1 empty shape (12-03 store_in_chest gap), captured
        # live on image 240efca1: an empty chest's whole block-data is `[]`,
        # with no `Items:` key. The SAME cell filled with 16 cobblestone
        # printed `[{count: 16, ...}]` (see chest_counts_sum). Before this
        # case existed, `[]` read as UNREAD and every store trial graded as a
        # harness error. It is an empty chest -> 0.
        self.assertEqual(
            W.parse_chest_items(
                "2, 119, 0 has the following block data: []\n"), 0)

    def test_chest_bare_empty_mid_reply_is_not_zero(self):
        # The `[]` must be the WHOLE block-data value (end-anchored). A reply
        # that merely contains `block data: []` followed by more content is
        # not a simple empty chest and must NOT be silently read as 0.
        self.assertIsNone(
            W.parse_chest_items(
                "x has the following block data: [] and then more text"))

    def test_chest_bare_empty_then_newline_text_is_not_zero(self):
        # The end anchor must be the END OF THE WHOLE REPLY, not end-of-line.
        # With re.MULTILINE, `[]\n<more>` wrongly matched (reviewer, 12-03);
        # `\Z` rejects it: the chest was destroyed / the command failed midway,
        # so the read is UNREAD (None), not an empty chest (0).
        for tail in ("[and the chest was destroyed]", "command failed midway"):
            self.assertIsNone(
                W.parse_chest_items(
                    "1, 118, 0 has the following block data: []\n" + tail),
                f"two-line reply ending {tail!r} must not read as 0")

    def test_chest_counts_win_over_empty_words(self):
        # A reply that somehow carries BOTH an empty-detection word and real
        # counts must total the counts: a filled chest can never be read as 0.
        self.assertEqual(
            W.parse_chest_items("Block has does not have, count: 5, count: 7"),
            12)

    def test_chest_unparseable_is_none_not_zero(self):
        self.assertIsNone(W.parse_chest_items("some unrelated text"))

    def test_block_state_from_named(self):
        self.assertEqual(
            W.parse_block_state('has the following block data: {Name: "minecraft:dirt"}'),
            "minecraft:dirt")

    def test_block_state_unreadable_is_none(self):
        self.assertIsNone(W.parse_block_state("not a block response"))


class MinedOkTest(unittest.TestCase):
    """o1 "mine all the island": the verdict is the INCREASE in mining drops,
    read against the starting inventory, so an idle or pre-stocked bot fails.
    """

    def test_gaining_a_stack_of_cobblestone_passes(self):
        ok, why = W.mined_ok({"minecraft:cobblestone": 0},
                             {"minecraft:cobblestone": 32})
        self.assertTrue(ok, why)
        self.assertIn("+32", why)

    def test_no_gain_fails(self):
        # Same inventory before and after: the bot stood still.
        inv = {"minecraft:cobblestone": 64}
        ok, why = W.mined_ok(inv, dict(inv))
        self.assertFalse(ok)
        self.assertIn("rose by 0", why)

    def test_a_prestocked_bot_that_does_not_mine_fails(self):
        # The absolute total is already over the minimum, but it did not rise:
        # counting increase-over-start is what stops this passing idle.
        ok, _ = W.mined_ok({"minecraft:cobblestone": 64},
                           {"minecraft:cobblestone": 64})
        self.assertFalse(ok)

    def test_crafted_goods_do_not_count_as_mining(self):
        # A bot that made planks/torches without mining must not pass.
        ok, why = W.mined_ok(
            {"minecraft:cobblestone": 4},
            {"minecraft:cobblestone": 4,
             "minecraft:oak_planks": 64, "minecraft:stick": 32})
        self.assertFalse(ok)
        self.assertIn("rose by 0", why)

    def test_only_the_increase_counts_not_the_total(self):
        # +8 mined on top of 100 held is 8, below the 16 minimum.
        ok, why = W.mined_ok({"minecraft:cobblestone": 100},
                             {"minecraft:cobblestone": 108})
        self.assertFalse(ok)
        self.assertIn("+8", why)


if __name__ == "__main__":
    unittest.main()


class SurviveNightTest(unittest.TestCase):
    """A dead bot must never read as a survivor.

    The death count is derived from health at the END of the reading, so a bot
    the mod has already respawned reads health 20 while having died. The health
    is passed through so a 0 at dawn is a death, whatever the count says.
    """

    def test_a_full_night_with_no_death_passes(self):
        ok, why = W.survive_night_ok(start_daytime=13000, end_daytime=100,
                                     deaths=0, end_health=20.0)
        self.assertTrue(ok, why)

    def test_zero_health_at_dawn_is_a_death(self):
        ok, why = W.survive_night_ok(start_daytime=13000, end_daytime=100,
                                     deaths=0, end_health=0.0)
        self.assertFalse(ok, why)
        self.assertIn("dead", why)

    def test_a_recorded_death_still_fails(self):
        ok, why = W.survive_night_ok(start_daytime=13000, end_daytime=100,
                                     deaths=1, end_health=20.0)
        self.assertFalse(ok)

    def test_a_trial_that_never_reached_dusk_fails(self):
        ok, why = W.survive_night_ok(start_daytime=1000, end_daytime=2000,
                                     deaths=0, end_health=20.0)
        self.assertFalse(ok)
        self.assertIn("dusk", why)


class InBoxTest(unittest.TestCase):
    """return_to_cleared / return_to_box verdict (`in_box_ok`).

    The 12-02 trial had the bot back dead-centre on its own start terrain at
    y=114.4, x/z inside the box, and was graded a miss because the box was
    built from y=116: the box holds BLOCK coordinates, the bot's y is its FEET,
    and a clear height != 2 made `box_y0 <= feet` false on the surface the bot
    started on. Anchor the y band on `surface_y` (the start feet position) and
    the same bot passes, while a bot displaced out in x/z still fails.

    Mutants that must redden:
      * ignore `surface_y` and keep `box_y0 - 1` (the exact 12-02 bug) ->
        `test_back_on_its_own_surface_counts_as_in`;
      * drop the x/z bound (anchor admits anything) ->
        `test_a_bot_displaced_away_still_fails`.
    """

    BOX = {"box_x0": -2, "box_y0": 116, "box_z0": -2,
           "box_x1": 2, "box_y1": 120, "box_z1": 2,
           "surface_y": 114.4}

    def test_back_on_its_own_surface_counts_as_in(self):
        ok, _ = W.in_box_ok({"x": 1.3, "y": 114.4, "z": 0.0}, self.BOX,
                            surface_y=self.BOX["surface_y"])
        self.assertTrue(ok)

    def test_without_surface_y_the_old_behaviour_is_kept(self):
        # No anchor supplied: the box's own band is used, which is the strict
        # old check. This keeps a caller that never captured a surface honest.
        ok, _ = W.in_box_ok({"x": 1.3, "y": 114.4, "z": 0.0}, self.BOX)
        self.assertFalse(ok)

    def test_a_bot_displaced_away_still_fails(self):
        ok, reason = W.in_box_ok({"x": 15.0, "y": 118.0, "z": 0.0}, self.BOX,
                                 surface_y=self.BOX["surface_y"])
        self.assertFalse(ok)
        self.assertIn("not back in the cleared box", reason)

    def test_below_the_cleared_floor_still_fails(self):
        # Dropping well under the surface (a hole, not the floor) is a miss.
        ok, _ = W.in_box_ok({"x": 0.0, "y": 100.0, "z": 0.0}, self.BOX,
                            surface_y=self.BOX["surface_y"])
        self.assertFalse(ok)

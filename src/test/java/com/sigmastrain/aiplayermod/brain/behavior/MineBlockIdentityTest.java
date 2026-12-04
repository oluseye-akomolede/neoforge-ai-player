package com.sigmastrain.aiplayermod.brain.behavior;

import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * A block search must match block IDENTITY, not a substring of the id.
 *
 * <p>The live defect (mine_stone, 14x5 smoke): {@code matchesBlock} was
 * {@code blockId.contains(search)}, so a search for {@code stone} selected
 * {@code minecraft:stone_bricks}. The bot mined its own wall, broke 16 blocks
 * that yield nothing to a bare hand, and reported
 * {@code blocks_mined:16 items_collected:0} as SUCCESS.
 *
 * <p>Each test names the wrong implementation it kills.
 */
class MineBlockIdentityTest {

    /** The real call shape: {@code start()} passes the same string for search and base. */
    private static boolean matches(String blockId, String target) {
        String base = target.contains(":") ? target.substring(target.indexOf(':') + 1) : target;
        String oreBase = base.endsWith("_ore") ? base.substring(0, base.length() - 4) : null;
        return MineBehavior.matchesBlock(blockId, base, oreBase);
    }

    @Test
    void stone_does_not_match_stone_bricks() {
        // KILLS: the shipped `contains` match. This is the defect itself.
        assertFalse(matches("minecraft:stone_bricks", "stone"),
                "a natural-stone search must not select a building block");
        assertFalse(matches("minecraft:smooth_stone", "stone"));
        assertFalse(matches("minecraft:cobblestone", "stone"));
    }

    @Test
    void stone_matches_ordinary_stone() {
        // KILLS: an over-tight rule that rejects the target itself.
        assertTrue(matches("minecraft:stone", "stone"));
        // A namespace on the target must not change the answer.
        assertTrue(matches("minecraft:stone", "minecraft:stone"));
    }

    @Test
    void log_still_matches_the_log_family() {
        // KILLS: dropping family matching when the substring rule is removed.
        assertTrue(matches("minecraft:oak_log", "log"));
        assertTrue(matches("minecraft:birch_log", "log"));
        assertTrue(matches("minecraft:oak_log", "oak_log"));
    }

    @Test
    void log_does_not_match_an_unrelated_log_named_block() {
        // KILLS: a loose endswith that would sweep in _log furniture.
        // (Nothing in vanilla is "log_*", so pin the positive direction: a
        // non-log block must not match a log search.)
        assertFalse(matches("minecraft:crafting_table", "log"));
    }

    @Test
    void iron_ore_still_matches_its_deepslate_variant() {
        // KILLS: removing ore-variant matching along with the substring rule.
        assertTrue(matches("minecraft:deepslate_iron_ore", "iron_ore"));
        assertTrue(matches("minecraft:iron_ore", "iron_ore"));
    }

    @Test
    void an_ore_search_does_not_match_a_same_suffix_building_block() {
        // KILLS: an unguarded endswith, where "ore" alone would match anything
        // ending in the searched text regardless of the variant separator.
        assertFalse(matches("minecraft:iron_block", "iron_ore"));
    }
}

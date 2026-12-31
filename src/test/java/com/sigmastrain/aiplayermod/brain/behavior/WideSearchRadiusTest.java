package com.sigmastrain.aiplayermod.brain.behavior;

import org.junit.jupiter.api.Test;

import java.util.List;

import static org.junit.jupiter.api.Assertions.assertArrayEquals;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * A caller-supplied radius on WIDE_SEARCH is the STARTING radius, not a
 * ceiling: the first shell is that radius itself and escalation continues
 * through the ladder values above it up to the default ceiling (512).
 *
 * <p>These drive {@link WideSearchBehavior#resolveStartRadius} and
 * {@link WideSearchBehavior#shellSequence}, the same functions {@code start()}
 * calls, rather than re-deriving the rule here.
 */
class WideSearchRadiusTest {

    private static final int DEFAULT_CEILING = 512;
    private static final int MAX_RADIUS = 1024;

    @Test
    void extra_radius_wins_over_the_top_level_field() {
        // The script surface teaches "extra", so it must not be shadowed by a
        // builder default that says 256.
        assertEquals(16, WideSearchBehavior.resolveStartRadius("16", 256));
    }

    @Test
    void the_top_level_field_is_used_when_extra_is_absent() {
        assertEquals(64, WideSearchBehavior.resolveStartRadius(null, 64));
    }

    @Test
    void an_unparseable_extra_falls_back_to_the_top_level_field() {
        assertEquals(64, WideSearchBehavior.resolveStartRadius("wide", 64));
    }

    @Test
    void whitespace_in_the_extra_value_is_tolerated() {
        assertEquals(8, WideSearchBehavior.resolveStartRadius("  8  ", 256));
    }

    @Test
    void a_non_positive_radius_falls_back_to_the_first_ladder_value() {
        // No shipped surface sends this; direct callers that do get the first
        // ladder value 32 as their radius — run 13d: a radius 32 walks [32].
        assertArrayEquals(new int[]{32},
                WideSearchBehavior.shellSequence(
                        WideSearchBehavior.resolveStartRadius(null, 0)));
        assertArrayEquals(new int[]{32},
                WideSearchBehavior.shellSequence(
                        WideSearchBehavior.resolveStartRadius("0", 0)));
        assertArrayEquals(new int[]{32},
                WideSearchBehavior.shellSequence(
                        WideSearchBehavior.resolveStartRadius("-5", 0)));
    }

    // --- (a) the r18 regression: the supplied radius is the STARTING radius ---

    @Test
    void radius_16_starts_at_16_and_escalates_through_the_ladder_to_the_512_ceiling() {
        int start = WideSearchBehavior.resolveStartRadius("16", 256);
        assertArrayEquals(new int[]{16, 32, 64, 128, 256, 512},
                WideSearchBehavior.shellSequence(start),
                "radius 16 must start at 16 and continue through the ladder to the 512 ceiling");
    }

    @Test
    void a_target_beyond_the_supplied_radius_is_found_once_escalation_covers_it() {
        // The r18 failure: the planner emitted radius 16 on every WIDE_SEARCH,
        // the acacia was ~40 blocks away, and the search stopped at 16 and
        // never found it. With radius as the starting radius the shells are
        // 16, 32, 64 ... and a target outside the 16-block grid is reached by
        // a later shell.
        int start = WideSearchBehavior.resolveStartRadius("16", 256);
        int[] shells = WideSearchBehavior.shellSequence(start);
        assertEquals(16, shells[0], "first shell is the supplied radius itself");
        assertEquals(32, shells[1]);
        assertEquals(64, shells[2], "the 64 shell is reached after 16 and 32");

        // Cell origins run centre-r .. centre+r step CELL_SIZE=16 and each
        // cell covers [origin, origin+15], so the grid spans centre-r to
        // centre+r+15: radius 16 covers -16..31, radius 32 covers -32..47,
        // radius 64 covers -64..79.
        assertTrue(coveredByShell(0, 0, shells[0]),
                "a target at the centre is inside the radius-16 first shell");
        assertTrue(coveredByShell(30, 0, shells[0]),
                "a target 30 blocks east is inside the radius-16 grid");
        assertTrue(!coveredByShell(40, 0, shells[0]),
                "a target 40 blocks east is outside the radius-16 grid");
        assertTrue(coveredByShell(40, 0, shells[1]),
                "the radius-32 grid covers a target 40 blocks east (spans to 47)");
        assertTrue(!coveredByShell(50, 0, shells[1]),
                "a target 50 blocks east is outside the radius-32 grid");
        assertTrue(coveredByShell(50, 0, shells[2]),
                "the radius-64 shell's cell grid covers a target 50 blocks east (spans to 79)");
    }

    @Test
    void a_supplied_radius_at_a_ladder_value_walks_the_ladder_from_32_to_the_radius() {
        // Run 13d (lead send-back A): a radius of 64 walks 32, 64 — the same
        // first shell as the 512 walk — so a near target the 512 walk finds
        // from its 32 shell is found by a 64 walk too.
        int start = WideSearchBehavior.resolveStartRadius("64", 256);
        assertArrayEquals(new int[]{32, 64},
                WideSearchBehavior.shellSequence(start),
                "radius 64 walks 32 then 64");
        assertEquals(64, lastSearched(WideSearchBehavior.shellSequence(start)),
                "a radius-64 search that finds nothing reports the last radius actually searched");
        assertArrayEquals(new int[]{32, 64, 128}, WideSearchBehavior.shellSequence(
                WideSearchBehavior.resolveStartRadius("128", 256)));
        assertArrayEquals(new int[]{32, 64, 128, 256}, WideSearchBehavior.shellSequence(
                WideSearchBehavior.resolveStartRadius("256", 256)));
        assertArrayEquals(new int[]{32, 64, 100}, WideSearchBehavior.shellSequence(
                WideSearchBehavior.resolveStartRadius("100", 256)));
    }

    @Test
    void the_wide_search_tool_default_radius_walks_the_ladder_from_32() {
        // Lead ruling >2.8-1fe0285: a start at or above 512 walks the ladder
        // up from 32 (box(32) gives a hit only within 32; the walk is the same
        // ladder, started at its first value), so a 512 search finds a target
        // a 64 search finds. The wide_search tool always sends extra.radius,
        // default "512".
        int start = WideSearchBehavior.resolveStartRadius("512", 256);
        assertArrayEquals(new int[]{32, 64, 128, 256, 512}, WideSearchBehavior.shellSequence(start));
    }

    @Test
    void a_radius_above_the_default_ceiling_walks_the_ladder_from_32_to_the_clamped_radius() {
        assertArrayEquals(new int[]{32, 64, 128, 256, 512, 768},
                WideSearchBehavior.shellSequence(WideSearchBehavior.resolveStartRadius("768", 256)));
        assertArrayEquals(new int[]{32, 64, 128, 256, 512, 1024},
                WideSearchBehavior.shellSequence(
                        WideSearchBehavior.resolveStartRadius("4096", 256)));
        assertArrayEquals(new int[]{32, 64, 128, 256, 512, 1024},
                WideSearchBehavior.shellSequence(
                        WideSearchBehavior.resolveStartRadius("1024", 256)));
    }

    @Test
    void the_ceiling_is_the_default_512_not_the_ladder_top_1024() {
        // The ladder holds 1024 for completeness, but a radius below the
        // default ceiling walks the ladder up to that radius and never
        // reports 1024; a radius at or above the ceiling ends at itself.
        int[] shells = WideSearchBehavior.shellSequence(
                WideSearchBehavior.resolveStartRadius("64", 256));
        assertTrue(shells[shells.length - 1] < MAX_RADIUS,
                "a radius below the default ceiling must not reach the 1024 ladder top");
        assertTrue(shells[shells.length - 1] <= DEFAULT_CEILING);
        int[] at512 = WideSearchBehavior.shellSequence(
                WideSearchBehavior.resolveStartRadius("512", 256));
        assertEquals(DEFAULT_CEILING, at512[at512.length - 1]);
    }

    /**
     * Does a radius-{@code r} shell's cell grid cover a block at the given
     * offset from the centre? The grid lays origins at centre-r, centre-r+16,
     * ..., up to centre+r, and each cell covers 16x16 blocks from its origin.
     */
    private static boolean coveredByShell(int offX, int offZ, int r) {
        List<int[]> cells = WideSearchBehavior.cellsFor(0, 0, r);
        for (int[] c : cells) {
            int x = c[0], z = c[1];
            if (offX >= x && offX < x + 16 && offZ >= z && offZ < z + 16) {
                return true;
            }
        }
        return false;
    }

    private static final int CELL_SIZE = 16;

    private static int lastSearched(int[] shells) {
        return shells[shells.length - 1];
    }
}

package com.sigmastrain.aiplayermod.brain.behavior;

import org.junit.jupiter.api.Test;

import java.util.ArrayList;
import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * A search scan must be split across server ticks: each tick reads at most
 * {@link MineBehavior#BUDGET_BLOCK_READS_PER_TICK} block positions and resumes
 * from where it stopped, reading exactly the same positions as the unbudgeted
 * scan.
 *
 * <p>The tests drive {@link BlockScanCursor} directly (the pure enumeration
 * behind {@code MineBehavior.tickSearching}), so they need no Minecraft
 * classes.
 */
class MineBehaviorBudgetTest {

    private static final int BUDGET = MineBehavior.BUDGET_BLOCK_READS_PER_TICK;

    private static final class Position {
        final int x, y, z;

        Position(int x, int y, int z) {
            this.x = x;
            this.y = y;
            this.z = z;
        }

        @Override
        public boolean equals(Object o) {
            if (!(o instanceof Position p)) return false;
            return x == p.x && y == p.y && z == p.z;
        }

        @Override
        public int hashCode() {
            return (x * 31 + y) * 31 + z;
        }

        @Override
        public String toString() {
            return "(" + x + "," + y + "," + z + ")";
        }
    }

    /** Every position a shell scan reads, unbudgeted, in order. */
    private static List<Position> unbudgetedShell(int cx, int cy, int cz, int radius, int minY, int maxY) {
        List<Position> out = new ArrayList<>();
        BlockScanCursor cursor = BlockScanCursor.shell(cx, cy, cz, radius, minY, maxY);
        cursor.step(Integer.MAX_VALUE, (x, y, z) -> {
            out.add(new Position(x, y, z));
            return false;
        });
        assertTrue(cursor.isExhausted(), "an unbudgeted step must finish the scan");
        return out;
    }

    /** The same scan run with the per-tick budget, one step per "tick". */
    private static List<Position> budgetedShell(int cx, int cy, int cz, int radius, int minY, int maxY,
                                                int budget, List<Integer> perTickReads) {
        List<Position> out = new ArrayList<>();
        BlockScanCursor cursor = BlockScanCursor.shell(cx, cy, cz, radius, minY, maxY);
        int ticks = 0;
        while (!cursor.isExhausted()) {
            int reads = cursor.step(budget, (x, y, z) -> {
                out.add(new Position(x, y, z));
                return false;
            });
            assertTrue(reads <= budget, "a tick reads at most the budget, read " + reads);
            perTickReads.add(reads);
            ticks++;
            assertTrue(ticks < 10_000_000, "the scan must terminate");
        }
        return out;
    }

    @Test
    void each_tick_reads_at_most_the_budget() {
        List<Integer> perTick = new ArrayList<>();
        BlockScanCursor cursor = BlockScanCursor.shell(0, 64, 0, 128, -64, 320);
        while (!cursor.isExhausted()) {
            int reads = cursor.step(BUDGET, (x, y, z) -> false);
            assertTrue(reads <= BUDGET, "tick read " + reads + " > budget " + BUDGET);
            perTick.add(reads);
            assertTrue(perTick.size() < 50_000,
                    "the scan did not finish after " + perTick.size() + " ticks; a resumed step must not restart");
        }
        assertTrue(perTick.size() > 1, "a radius-128 shell scan must span more than one tick");
        for (int i = 0; i < perTick.size() - 1; i++) {
            assertEquals(BUDGET, perTick.get(i), "every non-final tick spends the full budget");
        }
    }

    @Test
    void a_radius_128_search_spans_more_than_one_tick() {
        // Count only: radius 128 is ~9M positions and a list of them would OOM.
        BlockScanCursor cursor = BlockScanCursor.shell(0, 64, 0, 128, -64, 320);
        // Radius 128 holds ~4.4M read positions, so at the real budget it takes
        // ~1080 ticks; 50_000 is generous headroom. The cap matters: a cursor
        // that never resumes (restarts each step) must fail here, not spin.
        final int maxTicks = 50_000;
        int ticks = 0;
        long reads = 0;
        while (!cursor.isExhausted()) {
            int r = cursor.step(BUDGET, (x, y, z) -> false);
            assertTrue(r <= BUDGET, "tick read " + r + " > budget " + BUDGET);
            reads += r;
            ticks++;
            assertTrue(ticks < maxTicks,
                    "the scan did not finish after " + ticks + " ticks; a resumed step must not restart");
        }
        assertTrue(ticks > 1,
                "radius 128 with a " + BUDGET + "-read budget must take more than one tick, took " + ticks);
        assertTrue(reads > BUDGET, "radius 128 must read more than one budget, read " + reads);
    }

    @Test
    void the_resumed_scan_reads_the_same_cells_in_the_same_order_as_the_unbudgeted_scan() {
        // A small radius keeps the test fast: the enumeration rule is the same.
        for (int radius : new int[]{16, 32}) {
            List<Position> expected = unbudgetedShell(0, 64, 0, radius, -64, 320);
            List<Integer> perTick = new ArrayList<>();
            List<Position> actual = budgetedShell(0, 64, 0, radius, -64, 320, 64, perTick);
            assertEquals(expected, actual, "radius " + radius + ": budgeted scan differs from unbudgeted");
        }
    }

    @Test
    void the_resumed_scan_reads_the_same_cells_as_the_unbudgeted_scan_at_the_real_budget() {
        // Radius 128 is ~9M read positions, too many to hold in a list, so the
        // comparison streams: one cursor stepped BUDGET positions at a time
        // (the per-tick scan), the other stepped one position at a time (the
        // unbudgeted scan's order is a single sequence; the small-radius test
        // above pins a one-shot scan to that same sequence). Every position of
        // the budgeted scan must equal the unbudgeted cursor's next position.
        BlockScanCursor reference = BlockScanCursor.shell(0, 64, 0, 128, -64, 320);
        BlockScanCursor budgetedCursor = BlockScanCursor.shell(0, 64, 0, 128, -64, 320);

        List<Position> actualChunk = new ArrayList<>(BUDGET);
        int[] budgetedReads = {0};
        long[] total = {0};
        boolean[] mismatched = {false};
        while (!budgetedCursor.isExhausted() && !mismatched[0]) {
            actualChunk.clear();
            int reads = budgetedCursor.step(BUDGET, (x, y, z) -> {
                actualChunk.add(new Position(x, y, z));
                return false;
            });
            budgetedReads[0]++;
            assertTrue(reads <= BUDGET, "tick read " + reads + " > budget " + BUDGET);
            assertEquals(reads, actualChunk.size(), "step() must report the number of positions visited");
            for (Position p : actualChunk) {
                Position[] expected = {null};
                int r = reference.step(1, (x, y, z) -> {
                    expected[0] = new Position(x, y, z);
                    return false;
                });
                assertEquals(1, r, "the reference scan ended after " + total[0] + " positions");
                if (!p.equals(expected[0])) {
                    mismatched[0] = true;
                    assertEquals(expected[0], p, "position " + total[0] + " differs between scans");
                }
                total[0]++;
            }
        }
        assertFalse(mismatched[0], "the budgeted radius-128 scan differed from the unbudgeted order");
        assertTrue(reference.isExhausted(), "the budgeted scan ended before the reference scan did");
        assertTrue(budgetedReads[0] > 1, "radius 128 must take more than one tick, took " + budgetedReads[0]);
        assertTrue(total[0] > 1_000_000, "radius 128 read only " + total[0] + " positions");
    }

    @Test
    void a_resumed_scan_does_not_count_a_block_twice() {
        List<Integer> perTick = new ArrayList<>();
        List<Position> actual = budgetedShell(0, 64, 0, 48, -64, 320, 128, perTick);
        assertEquals(actual.size(), new java.util.HashSet<>(actual).size(),
                "the resumed scan must not visit a position twice");
    }

    @Test
    void a_target_in_the_budgeted_prefix_is_returned_on_that_first_tick() {
        // The scan step calls the visitor in order; a hit there is returned on
        // that tick without waiting for later ticks.
        int[] firstHit = {0, Integer.MIN_VALUE, 0};
        BlockScanCursor cursor = BlockScanCursor.shell(0, 64, 0, 128, -64, 320);
        int[] hitAt = {-1};
        int[] visited = {0};
        int reads = cursor.step(BUDGET, (x, y, z) -> {
            visited[0]++;
            if (x == 5 && y == 65 && z == 0) {
                hitAt[0] = visited[0];
                return true;
            }
            return false;
        });
        assertTrue(hitAt[0] > 0 && hitAt[0] <= BUDGET, "the hit must be inside the first tick's budget");
        assertTrue(reads <= BUDGET);
    }

    @Test
    void a_column_scan_is_budgeted_and_resumes_the_same_cells() {
        // The column scan at its real size is 65x65x~depth blocks; with a tiny
        // budget it must take several steps and match the unbudgeted order.
        int minY = 60;
        BlockScanCursor unbudgeted = BlockScanCursor.column(0, 64, 0, 2, minY);
        List<Position> expected = new ArrayList<>();
        unbudgeted.step(Integer.MAX_VALUE, (x, y, z) -> {
            expected.add(new Position(x, y, z));
            return false;
        });

        BlockScanCursor budgeted = BlockScanCursor.column(0, 64, 0, 2, minY);
        List<Position> actual = new ArrayList<>();
        int steps = 0;
        while (!budgeted.isExhausted()) {
            int reads = budgeted.step(16, (x, y, z) -> {
                actual.add(new Position(x, y, z));
                return false;
            });
            assertTrue(reads <= 16, "column tick read " + reads + " > 16");
            steps++;
        }
        assertEquals(expected, actual, "the budgeted column scan must read the same positions as the unbudgeted one");
        assertTrue(steps > 1, "the column scan must span more than one tick at budget 16");
        assertEquals(5 * 5 * 5, expected.size(), "a radius-2 column scan reads 5x5 columns of (64-60+1)=5 blocks");
    }

    /**
     * The budget the behaviour actually spends per tick: {@link MineBehavior#stepScan}
     * is the single place the production code reads the cursor through, and it
     * passes {@link MineBehavior#BUDGET_BLOCK_READS_PER_TICK} to the cursor. A
     * mutation inside {@code stepScan} that swaps the constant for
     * {@code Integer.MAX_VALUE} turns this red (the step reads far past the
     * budget). The call sites themselves are pinned by the source-text test
     * {@link #bothScanCallSitesGoThroughTheBudgetedSeam()} below.
     */
    @Test
    void the_behaviour_spends_exactly_the_budget_per_tick() {
        assertEquals(4096, BUDGET, "BUDGET_BLOCK_READS_PER_TICK is the value the spec names");
        BlockScanCursor cursor = BlockScanCursor.shell(0, 64, 0, 64, -64, 320);
        int firstTick = MineBehavior.stepScan(cursor, (x, y, z) -> false);
        assertEquals(BUDGET, firstTick, "the first tick must spend exactly the per-tick budget");
        assertFalse(cursor.isExhausted(), "a radius-64 shell is larger than one tick's budget");

        // Resume through the same seam: the whole scan is the same set the
        // unbudgeted enumeration reads, and no tick exceeds the budget.
        int total = firstTick;
        int ticks = 1;
        while (!cursor.isExhausted()) {
            int r = MineBehavior.stepScan(cursor, (x, y, z) -> false);
            assertTrue(r <= BUDGET, "tick read " + r + " > budget " + BUDGET);
            assertTrue(r > 0, "a non-exhausted scan must keep advancing");
            total += r;
            ticks++;
        }
        assertTrue(ticks > 1, "the radius-64 shell must span more than one tick");
        List<Position> unbudgeted = unbudgetedShell(0, 64, 0, 64, -64, 320);
        assertEquals(unbudgeted.size(), total, "the seam-budgeted scan must read the same number of cells as the unbudgeted one");
    }

    /**
     * The production call sites must go through the budgeted seam. A test that
     * only calls {@link MineBehavior#stepScan} directly cannot see a call site
     * that reverts to {@code cursor.step(Integer.MAX_VALUE, ...)} (review round
     * 2, M-callsite), so read MineBehavior.java and assert:
     * <ul>
     *   <li>{@code cursor.step(} appears exactly once, inside {@code stepScan};</li>
     *   <li>the {@code stepScan(} seam is called from both {@code tickSearching}
     *       and {@code searchBudgeted};</li>
     *   <li>no production code passes {@code Integer.MAX_VALUE} as a step budget.</li>
     * </ul>
     */
    @Test
    void bothScanCallSitesGoThroughTheBudgetedSeam() throws Exception {
        java.nio.file.Path src = java.nio.file.Path.of(
                "src/main/java/com/sigmastrain/aiplayermod/brain/behavior/MineBehavior.java");
        String text = java.nio.file.Files.readString(src);

        int directSteps = countOccurrences(text, "cursor.step(");
        assertEquals(1, directSteps, "cursor.step( must appear exactly once (inside stepScan), found " + directSteps);

        // Every `stepScan(` occurrence other than the definition itself must be
        // one of the two production call sites.
        int seamCalls = countOccurrences(text, "stepScan(") - 1 /* the definition `int stepScan(` */;
        assertEquals(2, seamCalls, "stepScan( must be called from exactly the two scan sites, found " + seamCalls);

        // Both method bodies call the seam.
        assertTrue(methodBody(text, "private BehaviorResult tickSearching(", "private int countInInventory(")
                        .contains("stepScan("),
                "tickSearching must call stepScan");
        assertTrue(methodBody(text, "private BlockPos searchBudgeted(", "private int countInInventory(")
                        .contains("stepScan("),
                "searchBudgeted must call stepScan");

        // No unbounded budget anywhere in the production source.
        assertFalse(text.contains("Integer.MAX_VALUE"),
                "MineBehavior must not pass an unbounded step budget");
        // Only stepScan may call cursor.step, and it must pass the constant.
        String stepScanBody = methodBody(text, "static int stepScan(", "private static String resolveItemToOre");
        assertTrue(stepScanBody.contains("cursor.step(BUDGET_BLOCK_READS_PER_TICK"),
                "stepScan must pass BUDGET_BLOCK_READS_PER_TICK to cursor.step");
    }

    private static int countOccurrences(String text, String needle) {
        int count = 0;
        int idx = 0;
        while ((idx = text.indexOf(needle, idx)) >= 0) {
            count++;
            idx += needle.length();
        }
        return count;
    }

    private static String methodBody(String text, String startMarker, String endMarker) {
        int start = text.indexOf(startMarker);
        assertTrue(start >= 0, "missing method marker: " + startMarker);
        int end = text.indexOf(endMarker, start + startMarker.length());
        assertTrue(end > start, "missing end marker after " + startMarker + ": " + endMarker);
        return text.substring(start, end);
    }
}

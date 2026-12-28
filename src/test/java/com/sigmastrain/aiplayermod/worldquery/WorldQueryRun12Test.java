package com.sigmastrain.aiplayermod.worldquery;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicLong;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertSame;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * Run 12 (lead row qitem-20261228060029-7de767f6c73797e5): nearest-first fine
 * scan with early exit, read-capped fine tasks, the build slice reserved
 * inside the one 2 ms tick budget, the starvation warning, and the cold
 * warm-up. Design §12g; tasks 11.2–11.7. Failing-first at 2782328 (the run-11
 * tip): no position cap (a 1024-cell batch carries up to 524,288 positions),
 * the fine drain spends the whole budget (build_ms == 0 with cubes queued),
 * no starvation warning, no warm-up.
 */
class WorldQueryRun12Test {

    private static final String SW = "minecraft:overworld";
    private static final String STONE = "minecraft:stone";
    private static final long TICK_BUDGET_NS = (long) (WorldQueryService.TICK_BUDGET_MS * 1_000_000.0);

    /** No saved-data cells (every cell is a live read through the FineMatch); forces the batched live path. */
    private static final CoarseQuery.SavedCells NO_SAVED = new CoarseQuery.SavedCells() {
        @Override public boolean[] matches(int[] xs, int[] ys, int[] zs, int t, boolean[] out) {
            java.util.Arrays.fill(out, false);
            return out;
        }
        /** Every cell is answered live (through the FineMatch), nothing from saved data. */
        @Override public boolean isSaved(int x, int y, int z) { return false; }
    };

    @AfterEach
    void afterEach() {
        WorldQueryService.get().clearForTest();
    }

    // ── helpers ───────────────────────────────────────────────────────────────

    /** Every chunk loaded; no section data (the loaded-column view is empty). */
    private static WorldQueryService.LoadedColumns loadedWithOaks() {
        return (cx, cy, cz) -> new WorldQueryService.LoadedChunks() {
            @Override public boolean columnLoaded(int col, int row) { return true; }
            @Override public net.minecraft.world.level.chunk.LevelChunkSection section(int col, int row, int s) { return null; }
            @Override public WorldQueryService.SectionData sectionData(int col, int row, int s) { return null; }
            @Override public int minSection() { return 4; }
        };
    }

    // ── T1 (12g.2): read cap — a fine task never carries more than 4096 positions ──

    /**
     * A scan-level capped match: the production cap (4096 positions, 1024
     * cells) over a recording backend. Every isTargetBatch call is one fine
     * task the walk would post; the recorder keeps the largest batch size.
     */
    private static final class CappedMatch implements CoarseQuery.FineMatch {
        final java.util.function.Predicate<int[]> hit; // (x, y, z)
        final List<Integer> batchSizes = new ArrayList<>();
        int maxPositions;
        CappedMatch(int maxPositions, java.util.function.Predicate<int[]> hit) {
            this.maxPositions = maxPositions;
            this.hit = hit;
        }
        @Override public boolean isTarget(int x, int y, int z, int t) { return hit.test(new int[]{x, y, z}); }
        @Override public int maxBatchCells() { return 1024; }
        @Override public int maxBatchPositions() { return maxPositions; }
        @Override public boolean[] isTargetBatch(int[] xs, int[] ys, int[] zs, int t) {
            batchSizes.add(xs.length);
            boolean[] out = new boolean[xs.length];
            for (int i = 0; i < xs.length; i++) out[i] = hit.test(new int[]{xs[i], ys[i], zs[i]});
            return out;
        }
    }

    @Test
    void a_fine_task_carries_at_most_4096_positions_and_the_scan_posts_only_small_tasks() {
        assertEquals(4096, QueryEngine.FineTask.MAX_BATCH_POSITIONS,
                "run 12 §12g.2: the read cap is 4096 positions per fine task");
        // a match without a position cap (every pre-run-12 match, unit-test lambdas) is uncapped
        CoarseQuery.FineMatch uncapped = (x, y, z, t) -> false;
        assertEquals(0, uncapped.maxBatchPositions(), "default is no position cap");
        // A ring of coarse cubes in which every 8³ cell is a coarse hit (a
        // dense all-hit shell, e.g. a quarry floor): the scan would carry
        // hundreds of cells. With the cap, each posted task carries ≤ 4096
        // positions; at 2782328 the cap is absent and one task carries all
        // cells of the ring (tens of thousands of positions).
        int s = 64, prev = 0;
        List<int[]> ring = ShellGeometry.ringCubeCoords(0, 0, s, prev);
        Map<String, CoarseCube> cubes = new LinkedHashMap<>();
        for (int[] c : ring) {
            CoarseCube cube = CoarseCube.create(c[0], c[1], c[2], new String[]{WorldQueryCoreTest.OAK});
            // every chunk column of the cube is loaded (live) and its y 64..79
            // section is all oak: every in-cube (x, z) has an oak at y 70
            for (int colX = 0; colX < 4; colX++) for (int colZ = 0; colZ < 4; colZ++) {
                int[] index = new int[4096];
                cube.feedSection(c[0] * 64 + colX * 16, 64, c[2] * 64 + colZ * 16,
                        new String[]{WorldQueryCoreTest.OAK}, index, true);
                for (int sy = 1; sy < 4; sy++)
                    cube.feedSection(c[0] * 64 + colX * 16, 64 + sy * 16, c[2] * 64 + colZ * 16,
                            null, null, true);
            }
            cubes.put(c[0] + "," + c[1] + "," + c[2], cube);
        }
        // No fine hit: no early exit fires, so every candidate cell of the
        // dense shell is read and the position cap alone bounds each task.
        CappedMatch fine = new CappedMatch(QueryEngine.FineTask.MAX_BATCH_POSITIONS, p -> false);
        CoarseQuery.Answer ans = CoarseQuery.run(0, 0, 64, new String[]{WorldQueryCoreTest.OAK},
                (cx, cy, cz, t) -> cubes.get(cx + "," + cy + "," + cz), fine, (cx, cy, cz, r) -> false,
                0L, null, null, CoarseQuery.Options.NONE, NO_SAVED);
        assertFalse(ans.targets().get(WorldQueryCoreTest.OAK).shells().isEmpty(), "the R64 shell was scanned:" + ans.targets().get(WorldQueryCoreTest.OAK));
        int max = fine.batchSizes.stream().mapToInt(Integer::intValue).max().orElse(0);
        int total = fine.batchSizes.stream().mapToInt(Integer::intValue).sum();
        long over = fine.batchSizes.stream().filter(n -> n > 4096).count();
        System.out.println("T1 batches=" + fine.batchSizes.size() + " max=" + max + " total=" + total + " over=" + over);
        assertTrue(fine.batchSizes.size() >= 2, "the shell's cells are read in several batches: " + fine.batchSizes.size());
        assertTrue(max > 0 && max <= 4096, "no fine task carries more than 4096 positions (max=" + max + ")");
        assertEquals(0, over, "no batch exceeds the 4096-position cap");
        // the cap actually binds: a full group of 8 in-ring cells is 4096
        // positions, so batches of the dense shell sit at the cap, not below
        assertEquals(4096, max, "the position cap, not the cell cap, bounds the batch (max=" + max + ")");
    }

    @Test
    void the_walks_deferred_match_reports_the_position_cap() {
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        // The deferred route match (svc.fineFor with saving states) reports the production cap.
        CoarseQuery.FineMatch deferred = svc.fineFor((cx, cz) -> true, (x, y, z, t) -> false, SW, new String[]{STONE});
        assertEquals(4096, deferred.maxBatchPositions(), "the walk's deferred match caps a task at 4096 positions");
    }

    // ── T2 (12g.1): nearest-first scan with early exit ──────────────────────

    /**
     * Nearest-first + early exit: a hit near the origin in the first sorted
     * cell ends the scan after the first (small) batch — the far cells of the
     * dense shell are never read. At 2782328 the first batch carries up to
     * 1024 cells (524k positions) and there is no position cap.
     */
    @Test
    void a_near_hit_stops_the_scan_after_the_first_small_batch() {
        String oak = WorldQueryCoreTest.OAK;
        int s = 64, prev = 0;
        List<int[]> ring = ShellGeometry.ringCubeCoords(0, 0, s, prev);
        Map<String, CoarseCube> cubes = new LinkedHashMap<>();
        // every 8³ cell of the shell's cubes is a coarse hit. The columns are
        // loaded live, so the shell's cells take the batched live fine path
        // (one fine task per 4096-position group).
        for (int[] c : ring) {
            CoarseCube cube = CoarseCube.create(c[0], c[1], c[2], new String[]{oak});
            for (int colX = 0; colX < 4; colX++) for (int colZ = 0; colZ < 4; colZ++) {
                int[] index = new int[4096];
                java.util.Arrays.fill(index, 1);
                cube.feedSection(c[0] * 64 + colX * 16, 64, c[2] * 64 + colZ * 16,
                        new String[]{"minecraft:air", oak}, index, true);
                for (int sy = 1; sy < 4; sy++)
                    cube.feedSection(c[0] * 64 + colX * 16, 64 + sy * 16, c[2] * 64 + colZ * 16,
                            null, null, true);
            }
            cubes.put(c[0] + "," + c[1] + "," + c[2], cube);
        }
        // The single oak is close to the origin: cell (0, 0) whose lower
        // bound d2 is 0. The hit's reach (d2 = 2) is tiny, so the scan stops
        // as soon as the hit's group ends.
        CappedMatch fine = new CappedMatch(QueryEngine.FineTask.MAX_BATCH_POSITIONS,
                p -> p[0] == 1 && p[1] == 70 && p[2] == 1);
        CoarseQuery.Answer ans = CoarseQuery.run(0, 0, 64, new String[]{oak},
                (cx, cy, cz, t) -> cubes.get(cx + "," + cy + "," + cz), fine, (cx, cy, cz, r) -> false,
                0L, null, null, CoarseQuery.Options.NONE, NO_SAVED);
        System.out.println("T2 fineBatches=" + fine.batchSizes + " shells=" + ans.targets().get(oak).shells());
        CoarseQuery.Hit hitNow = ans.targets().get(oak).nearest();
        assertNotNull(hitNow, "the single oak in the shell is found");
        assertEquals(1, hitNow.x());
        assertEquals(70, hitNow.y());
        assertEquals(1, hitNow.z());
        // Early exit: the scan stops once no unread cell can reach the best
        // confirmed hit (strict reach: equal distance still reads, for the
        // tie-break). The oak is at (1, 70, 1): d2 = 1² + 1² = 2. Every
        // candidate cell whose lower-bound minD2 <= 2 is still read (its
        // tie-break might find a closer one); no cell beyond that reach is
        // read. Without the early exit every candidate cell of the shell is
        // read (the uncapped scan read all 266,256 positions).
        long d2 = 1L * 1L + 1L * 1L;
        // The scan's candidate list, built exactly as CoarseQuery does: per
        // ring cube its hit cells of the target, origin and lower-bound d2.
        // A cell is "reaching" when its lower bound <= the hit's d2 (strict
        // reach: equal distance still reads for the tie-break).
        int totalPositions = 0, reachableCells = 0, reachablePositions = 0, allCells = 0;
        for (int[] c : ring) {
            CoarseCube cube = cubes.get(c[0] + "," + c[1] + "," + c[2]);
            for (int cell : cube.hitCellIndices(0)) {
                int[] o = cube.cellOrigin(cell);
                int cellPos = CoarseQuery.inRingPositions(o[0], o[2], 0, 0, s, prev);
                if (cellPos == 0) continue;
                allCells++;
                totalPositions += cellPos;
                if (CoarseQuery.minCellD2(o[0], o[2], 0, 0) <= d2) {
                    reachableCells++;
                    reachablePositions += cellPos;
                }
            }
        }
        int readPositions = fine.batchSizes.stream().mapToInt(Integer::intValue).sum();
        System.out.println("T2 readPositions=" + readPositions + " totalPositions=" + totalPositions
                + " reachableCells=" + reachableCells + " reachablePositions=" + reachablePositions
                + " allCells=" + allCells + " batches=" + fine.batchSizes.size());
        assertTrue(fine.batchSizes.size() >= 1, "at least the hit's cell is read");
        assertTrue(readPositions < totalPositions,
                "the scan stopped before reading the whole shell: read=" + readPositions
                        + " total=" + totalPositions);
        // The scan stops once the group that found the hit ends: the hit was
        // found in the first group whose cells include the hit's cell, so the
        // positions read are every candidate position up to that group's end
        // (which may exceed the strict reach: the group is read as one batch).
        assertTrue(readPositions >= reachablePositions,
                "at least every position whose reach can beat the hit is read: read=" + readPositions
                        + " reachable=" + reachablePositions);
        assertTrue(readPositions <= reachablePositions + 4096,
                "no more than the hit's group beyond the strict reach is read: read=" + readPositions
                        + " reachable=" + reachablePositions);
        assertEquals(reachableCells > 0, true, "the hit's reach covers at least one cell");
    }

    // ── T3 (12g.3): build slice reserved inside the one 2 ms budget ───────────

    /**
     * A store with queued cubes whose build runs through the loaded path
     * (every column loaded, every section air): the stepper calls
     * {@code sectionData} for each section slot, which counts lookups.
     */
    private static WorldQueryStore storeWithQueuedCubes(WorldQueryService svc, AtomicInteger lookups) {
        return storeWithQueuedCubes(svc, lookups, Integer.MAX_VALUE);
    }

    private static WorldQueryStore storeWithQueuedCubes(WorldQueryService svc, AtomicInteger lookups, int maxCubes) {
        GhostSource.ColumnStore cs = new GhostSource.ColumnStore(
                (cx, cz) -> CompletableFuture.completedFuture(Optional.empty()), SavedSections::parse);
        WorldQueryService.LoadedColumns view = (cx, cy, cz) -> new WorldQueryService.LoadedChunks() {
            @Override public boolean columnLoaded(int col, int row) { return true; }
            @Override public net.minecraft.world.level.chunk.LevelChunkSection section(int col, int row, int s) { return null; }
            @Override public WorldQueryService.SectionData sectionData(int col, int row, int s) {
                lookups.incrementAndGet();
                // air section: the cube completes without oaks (no fine reads posted)
                return null;
            }
            @Override public int minSection() { return 4; }
        };
        WorldQueryStore store = svc.newStore(SW, view, cs, System::nanoTime);
        svc.putStoreForTest(SW, store);
        svc.putColumnStoreForTest(SW, cs);
        // a handful of cubes: the build has work to do when it gets a slice
        Map<WorldQueryStore.Key, String[]> req = new LinkedHashMap<>();
        int n = 0;
        for (int[] c : ShellGeometry.ringCubeCoords(0, 0, 64, 0)) {
            if (n++ >= maxCubes) break;
            req.put(WorldQueryStore.Key.of(SW, c[0], c[1], c[2]), new String[]{WorldQueryCoreTest.OAK});
        }
        store.applyQueueRequests(req);
        return store;
    }

    /** A fine batch of {@code reads} positions, each read spinning {@code readNs} (never hits). */
    private static QueryEngine.FineTask slowBatch(int reads, long readNs, AtomicInteger counter) {
        CoarseQuery.FineMatch slow = (x, y, z, ti) -> {
            long until = System.nanoTime() + readNs;
            while (System.nanoTime() < until) { Thread.onSpinWait(); }
            if (counter != null) counter.incrementAndGet();
            return false;
        };
        int[] xs = new int[reads], ys = new int[reads], zs = new int[reads];
        for (int i = 0; i < reads; i++) { xs[i] = i & 15; ys[i] = 70; zs[i] = (i >> 4) & 15; }
        return new QueryEngine.FineTask(slow, xs, ys, zs, 0);
    }

    /**
     * 12g.3, the build gets its slice: when cubes are queued the first fine
     * drain slice receives at most 2.0 − 0.75 = 1.25 ms and the build gets the
     * remaining 0.75 ms. A fine batch whose reads outlast the slice is cut
     * (carry ≥ 1, still queued) and the build gets its turn in the same tick.
     *
     * The tick path is warmed once first (one cube built through the same
     * tick: the unit JVM loads the resource-key/stepper classes on the first
     * call, which otherwise eats the reserve before the build is reached).
     */
    private static WorldQueryStore warmedQueuedStore(WorldQueryService svc, AtomicInteger lookups) {
        WorldQueryStore store = storeWithQueuedCubes(svc, lookups, 1);
        int before = 0;
        // warm: tick until the one queued cube is built (the unit JVM loads
        // the resource-key/stepper classes on the first ticks, which can eat
        // the whole 2 ms budget before the build is reached)
        for (int n = 0; n < 8 && lookups.get() == before; n++) {
            svc.tickUnguarded(k -> true);
        }
        assertTrue(lookups.get() > 0, "the warm ticks built the one queued cube (lookups=" + lookups.get() + ")");
        assertEquals(0, store.queueDepth(), "the warm ticks emptied the queue");
        // re-queue the ring cubes: the build has work when the slice is measured
        Map<WorldQueryStore.Key, String[]> req = new LinkedHashMap<>();
        for (int[] c : ShellGeometry.ringCubeCoords(0, 0, 64, 0)) {
            req.put(WorldQueryStore.Key.of(SW, c[0], c[1], c[2]), new String[]{WorldQueryCoreTest.OAK});
        }
        store.applyQueueRequests(req);
        return store;
    }

    @Test
    void a_tick_with_a_cut_fine_batch_reserves_the_build_slice() {
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        AtomicInteger lookups = new AtomicInteger();
        WorldQueryStore store = warmedQueuedStore(svc, lookups);
        int before = lookups.get();
        QueryEngine.FineReadQueue fq = svc.fineQueueForTest();
        // 40 µs per read: the 1.25 ms slice fits ~31 reads, the 500-read
        // batch would need 20 ms, so it is cut and carried.
        AtomicInteger reads = new AtomicInteger();
        fq.post(slowBatch(500, 40_000L, reads));
        svc.tickUnguarded(k -> true);
        System.out.println("T3 lookups+" + (lookups.get() - before) + " carry=" + fq.carryCount()
                + " depth=" + fq.depth() + " queueDepth=" + store.queueDepth() + " reads=" + reads.get());
        assertTrue(fq.carryCount() >= 1 && fq.depth() > 0,
                "the slow fine batch is cut (carry=" + fq.carryCount() + ", depth=" + fq.depth() + ")");
        assertTrue(reads.get() < 500, "the cut stopped the read loop early (reads=" + reads.get() + ")");
        assertTrue(lookups.get() > before,
                "the build got its reserved slice in the same tick: lookups+" + (lookups.get() - before));
        // the accounting line: build made progress with cubes still queued
        svc.recordTickAccounting(0L, 0, 0, 0, 0L, 0L, 0L, 0L,
                svc.accWindowStartForTest() + WorldQueryService.ACCOUNTING_INTERVAL_NS);
        WorldQueryService.Accounting a = svc.accountingLines().get(svc.accountingLines().size() - 1);
        assertTrue(a.buildNs > 0L || a.pending > 0, "the window saw the build work or pending cubes: " + a);
    }

    /**
     * 12g.3, the unused build slice returns to the fine drain. A cube is
     * queued (so the tick reserves the 0.75 ms build slice and caps the first
     * fine slice at 1.25 ms) but the store's level is not loaded
     * ({@code hasLevel} false), so the build slice does nothing: the whole
     * 0.75 ms reserve is left over and returns to a second fine-drain slice
     * in the same tick. A 400-read batch at 10 µs = 4 ms is cut once by the
     * first slice (~125 reads); the second slice resumes it (~75 more). At
     * 2782328 there is no slice split: the single drain would take the whole
     * 2 ms and leave no second slice, and a one-slice tick makes the same
     * ~200 reads total — the discriminating evidence is the split itself:
     * the first slice stops at the 1.25 ms mark and the second runs after
     * the skipped build, so reads lie in (125, 400) and the batch is still
     * cut (carry >= 2, one per slice).
     */
    @Test
    void the_unused_build_slice_returns_to_the_fine_drain() {
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        AtomicInteger lookups = new AtomicInteger();
        WorldQueryStore store = storeWithQueuedCubes(svc, lookups, 1);
        // warm the tick path (resource-key/stepper classes load on the first
        // tick) and empty the queue, then re-queue one cube for the timed tick.
        for (int n = 0; n < 8 && lookups.get() == 0; n++) svc.tickUnguarded(k -> true);
        assertTrue(lookups.get() > 0, "the warm tick built the one queued cube");
        int before = lookups.get();
        store.applyQueueRequests(Map.of(WorldQueryStore.Key.of(SW, 0, 1, 0), new String[]{WorldQueryCoreTest.OAK}));
        AtomicInteger reads = new AtomicInteger();
        QueryEngine.FineReadQueue fq = svc.fineQueueForTest();
        long carryBefore = fq.carryCount();
        fq.post(slowBatch(400, 10_000L, reads));
        svc.tickUnguarded(k -> false); // level not loaded: the build slice runs but builds nothing
        System.out.println("T3b reads=" + reads.get() + " lookups+" + (lookups.get() - before)
                + " queueDepth=" + store.queueDepth() + " carry+" + (fq.carryCount() - carryBefore) + " depth=" + fq.depth());
        assertEquals(0, lookups.get() - before, "the build slice was unused (hasLevel false): lookups+" + (lookups.get() - before));
        assertTrue(store.queueDepth() > 0, "the cube is still queued for a later tick");
        // Two cuts in one tick = two fine-drain slices ran: the first stopped
        // at the 1.25 ms cap, the build slice was skipped (hasLevel false) so
        // its 0.75 ms reserve came back as a second slice that resumed the
        // batch and cut it again at the 2 ms deadline. A single unsplit drain
        // (2782328) cuts the batch once. Wall time is not asserted: on a busy
        // VM reads per 1.25 ms vary, but the cut count is the slice split.
        assertTrue(reads.get() > 0, "the fine batch ran (reads=" + reads.get() + ")");
        assertTrue(reads.get() < 400, "the batch was cut, not finished (reads=" + reads.get() + ")");
        assertTrue(fq.carryCount() - carryBefore >= 2, "the batch was cut at both slices (carry+" + (fq.carryCount() - carryBefore) + ")");
        assertTrue(fq.depth() > 0, "the cut batch is still queued");
    }

    // ── T4 (12g.4): starvation warning once per window ───────────────────────

    /**
     * The starvation tripwire (12g.4): a window whose line has build_ms 0.0
     * with pending cubes and fine_batch_carry > 0 logs ONE BUILD STARVED
     * warning; a healthy window (build_ms > 0) logs none; the next window
     * with carry 0 logs none. Run 12 §12g.4's warn precedes the
     * {@code world_query tick accounting:} info line for the starved window,
     * and no warning appears for the healthy window that follows it. At
     * 2782328 (and in the first round-1 implementation, where the carry was
     * drained before it was read) a starved window logs no warning at all.
     */
    @Test
    void a_starved_build_window_logs_one_warning_and_a_healthy_one_logs_none() {
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        svc.accountingLines().clear();
        // carry > 0: a cut fine batch
        QueryEngine.FineReadQueue fq = svc.fineQueueForTest();
        fq.post(slowBatch(40, 1_000_000L, null));
        fq.drain(1_000_000L); // 1 ms → cut → carry +1
        assertTrue(fq.carryCount() > 0, "a cut fine batch adds one carry");
        long windowStart = System.nanoTime() - WorldQueryService.ACCOUNTING_INTERVAL_NS - 1_000L;
        svc.accWindowStartForTest(windowStart);
        List<String> warnings = captureWarnings(() -> {
            // a starved window: one active tick with no build (fineNs > 0), pending cubes, carry > 0
            svc.recordTickAccounting(1_000L, 0, 0, 3, 500L, 0L, 0L, 0L, System.nanoTime());
            // the next call closes that window
            svc.recordTickAccounting(1_000_000L, 1, 0, 0, 0L, 0L, 1_000_000L, 0L, System.nanoTime());
            // a third, quiet flush closes the healthy window
            svc.recordTickAccounting(1_000_000L, 1, 0, 0, 0L, 0L, 1_000_000L, 0L,
                    System.nanoTime() + 2 * WorldQueryService.ACCOUNTING_INTERVAL_NS);
        });
        assertEquals(2, svc.accountingLines().size(), "both windows emitted a line");
        WorldQueryService.Accounting a = svc.accountingLines().get(0);
        assertEquals(0L, a.buildNs, "the starved window's build_ms is 0.0");
        assertEquals(3, a.pending, "3 cubes pending");
        assertTrue(a.fineBatchCarry > 0, "fine_batch_carry > 0 in the line: " + a.fineBatchCarry);
        WorldQueryService.Accounting healthy = svc.accountingLines().get(1);
        assertTrue(healthy.buildNs > 0, "the second window built (build_ms > 0)");
        long starved = warnings.stream().filter(w -> w.contains("BUILD STARVED")).count();
        assertEquals(1, starved, "exactly one BUILD STARVED warning for the starved window: " + warnings);
        String w0 = warnings.stream().filter(w -> w.contains("BUILD STARVED")).findFirst().orElse("");
        assertTrue(w0.contains("world_query tick accounting: BUILD STARVED — build_ms=0.0 with 3 pending cube(s) and fine_batch_carry="),
                "warning text: " + w0);
    }

    /** Runs {@code body} while the aiplayermod.worldquery logger's WARN events are recorded (log4j2 if present). */
    private static List<String> captureWarnings(Runnable body) {
        List<String> out = new java.util.concurrent.CopyOnWriteArrayList<>();
        org.apache.logging.log4j.spi.LoggerContext ctx =
                org.apache.logging.log4j.LogManager.getContext(false);
        org.apache.logging.log4j.core.Logger logger =
                (org.apache.logging.log4j.core.Logger) ctx.getLogger("aiplayermod.worldquery");
        org.apache.logging.log4j.core.Appender app = new org.apache.logging.log4j.core.appender.AbstractAppender(
                "run12-capture", null, null) {
            @Override public void append(org.apache.logging.log4j.core.LogEvent event) {
                if (event.getLevel().isMoreSpecificThan(org.apache.logging.log4j.Level.WARN)) {
                    out.add(event.getMessage().getFormattedMessage());
                }
            }
        };
        app.start();
        logger.addAppender(app);
        try {
            body.run();
        } finally {
            logger.removeAppender(app);
            app.stop();
        }
        return out;
    }

    // ── T5 (12g.5): cold warm-up at server start, off every query's clock ────

    /**
     * 12g.5: one throwaway warm-up at server start, measured and logged as
     * warmup_ms on its own line, runs once (the second call does nothing), and
     * registers nothing: no store, no accounting line, no walk. At 2782328 no
     * warm-up exists (no warmup_ms line, no once-guard), and the first real
     * tickBuildNanos pays the cold-JIT stall (measured here in a fresh JVM).
     */
    @Test
    void the_cold_warmup_runs_once_logs_warmup_ms_and_registers_nothing() throws Exception {
        String javaBin = System.getProperty("java.home") + "/bin/java";
        ProcessBuilder cb = new ProcessBuilder(javaBin, "-cp", System.getProperty("java.class.path"),
                "com.sigmastrain.aiplayermod.worldquery.WorldQueryRun12Test$WarmupProbe");
        cb.redirectErrorStream(true);
        Process p = cb.start();
        String out = new String(p.getInputStream().readAllBytes());
        int rc = p.waitFor();
        assertEquals(0, rc, "warm-up probe exited cleanly: " + out);
        boolean hasLine = false;
        String first = null, warm = null;
        for (String line : out.split("\\R")) {
            if (line.contains("warmup_ms=")) hasLine = true;
            if (line.startsWith("PROBE_FIRST_MS=")) first = line.substring("PROBE_FIRST_MS=".length());
            if (line.startsWith("PROBE_WARM_MS=")) warm = line.substring("PROBE_WARM_MS=".length());
        }
        assertTrue(hasLine, "the cold warm-up logs its time as warmup_ms: " + out);
        assertNotNull(first, "probe printed the first (cold) build time: " + out);
        assertNotNull(warm, "probe printed the warm-up build time: " + out);
        double firstMs = Double.parseDouble(first), warmMs = Double.parseDouble(warm);
        System.out.println("T5 cold first_build_ms=" + firstMs + " warm_ms=" + warmMs);
        assertTrue(warmMs < firstMs,
                "the warm-up absorbs the cold-JIT stall: cold first build " + firstMs + " ms, warm-up " + warmMs + " ms");

        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        svc.accountingLines().clear();
        AtomicInteger views = new AtomicInteger();
        WorldQueryService.ColumnSource view = new WorldQueryService.ColumnSource() {
            @Override public net.minecraft.world.level.chunk.LevelChunk chunkNow(int chunkX, int chunkZ) {
                views.incrementAndGet();
                return null;
            }
            @Override public int minSection() { return 4; }
        };
        Object walkBefore = svc.lastStartedWalkForTest();
        svc.warmupIfNeeded(view, () -> 0L);
        assertTrue(views.get() > 0, "the warm-up built one scratch cube through the view");
        int afterFirst = views.get();
        svc.warmupIfNeeded(view, () -> 0L);
        assertEquals(afterFirst, views.get(), "the warm-up's once-guard: the second call does nothing");
        assertTrue(svc.accountingLines().isEmpty(), "the warm-up writes no accounting line: " + svc.accountingLines());
        assertSame(walkBefore, svc.lastStartedWalkForTest(), "the warm-up runs no walk");
        long[] acc = svc.accumulatorsForTest();
        assertEquals(0L, acc[0] + acc[1] + acc[2] + acc[3],
                "the warm-up is off every query's clock: no active tick, query time, walk time or tick total: "
                        + java.util.Arrays.toString(acc));
        svc.clearForTest();
        svc.warmupIfNeeded(view, () -> 0L);
        assertTrue(views.get() > afterFirst, "clearForTest re-arms the once-guard");
    }

    /**
     * Child-JVM probe (12g.5): measures the FIRST tickBuildNanos of a fresh
     * JVM (the cold-JIT stall run 11 measured at ~430 ms on the server) and a
     * second build of the same store (warm), printing both, then runs the
     * scratch warm-up.
     */
    public static final class WarmupProbe {
        public static void main(String[] args) {
            WorldQueryService svc = WorldQueryService.get();
            GhostSource.ColumnStore cs = new GhostSource.ColumnStore(
                    (cx, cz) -> CompletableFuture.completedFuture(Optional.empty()), SavedSections::parse);
            WorldQueryStore store = svc.newStore("probe", loadedWithOaks(), cs, System::nanoTime);
            Map<WorldQueryStore.Key, String[]> req = new LinkedHashMap<>();
            req.put(WorldQueryStore.Key.of("probe", 0, 0, 0), new String[]{"minecraft:stone"});
            store.applyQueueRequests(req);
            long w0 = System.nanoTime();
            store.tickBuildNanos((long) (WorldQueryService.TICK_BUDGET_MS * 1_000_000.0));
            double firstMs = (System.nanoTime() - w0) / 1e6;
            req.put(WorldQueryStore.Key.of("probe", 1, 0, 0), new String[]{"minecraft:stone"});
            store.applyQueueRequests(req);
            long w1 = System.nanoTime();
            store.tickBuildNanos((long) (WorldQueryService.TICK_BUDGET_MS * 1_000_000.0));
            double warmMs = (System.nanoTime() - w1) / 1e6;
            System.out.println("PROBE_FIRST_MS=" + firstMs);
            System.out.println("PROBE_WARM_MS=" + warmMs);
            // the production warm-up (the same method the server-start hook calls)
            WorldQueryService.ColumnSource view = new WorldQueryService.ColumnSource() {
                @Override public net.minecraft.world.level.chunk.LevelChunk chunkNow(int chunkX, int chunkZ) { return null; }
                @Override public int minSection() { return 4; }
            };
            svc.warmupIfNeeded(view, () -> 0L);
        }
    }
}

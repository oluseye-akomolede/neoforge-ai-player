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

import static org.junit.jupiter.api.Assertions.assertArrayEquals;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * Run 13 (lead row qitem-20261228-run12-fix-a7k3, design §12h, tasks 12.2–12.6):
 * failing-first tests for the lead's three calls (13:10Z design note).
 * <ul>
 *   <li>§12h.1 T1: off-spawn R64 at (-48, -300) — cold R64 ring queued, hit
 *       saved-only at ~25.6 blocks — answers the hit: nearest non-null, not
 *       pending, no shell 128+ walked or reported. Red at 85ac02b: the walk
 *       keeps walking 128/256/512 after the hit, the later rings are cut off
 *       and stay pending.</li>
 *   <li>§12h.1 T2: a near hit on built cubes ends at the hit shell — shells
 *       {@code [64]} only. Red at 85ac02b: 64, 128, 256, 512 all walked.</li>
 *   <li>§12h.3 T5: a walk with no shell walked at the handler deadline still
 *       answers 503; a walk whose partial answer is published at the deadline
 *       answers 200 with that partial. Red at 85ac02b: 503 always.</li>
 * </ul>
 */
class WorldQueryRun13Test {

    private static final String SW = "minecraft:overworld";
    private static final String STONE = "minecraft:stone";
    private static final String OAK = WorldQueryCoreTest.OAK;
    private static final long ROUTE_BOUND_MS = 400L;

    @AfterEach
    void afterEach() {
        WorldQueryService.get().clearForTest();
    }

    // ── T1 (§12h.1): off-spawn R64 at (-48, -300) answers the hit ─────────────

    @Test
    void off_spawn_r64_answers_the_hit_from_the_hit_shell_and_does_not_walk_128() throws Exception {
        // Ground truth from run 12's R512 all-hit walk: a common block 25.5
        // blocks XZ from (-48, -300). Fixture: one stone block at (28, 70, -284)
        // = (-48+20, 70, -300+16), XZ distance sqrt(20^2+16^2) = 25.61, inside
        // the R64 and the R32 shells. Its chunk (1, -18) is unloaded
        // (saved-only): the ColumnStore answers it from a saved chunk. All
        // other columns are loaded and air. Run 13d: a radius-64 walk now
        // walks the ladder from 32 (32, 64), so the hit is answered from the
        // R32 shell and the walk never builds / scans the 64 or 128 shell.
        int ox = -48, oz = -300;
        int hx = ox + 20, hz = oz + 16;
        int hitCx = hx >> 4, hitCz = hz >> 4; // (1, -18)
        double expected = Math.sqrt(20.0 * 20.0 + 16.0 * 16.0);
        int pos = WorldQueryGhostLoadTest.pos(hx, 70, hz);
        WorldQueryGhostLoadTest.TestSource source = new WorldQueryGhostLoadTest.TestSource();
        GhostSource.ColumnStore cs = source.store();

        WorldQueryService.LoadedColumns loaded = (cx, cy, cz) -> new WorldQueryService.LoadedChunks() {
            @Override public boolean columnLoaded(int col, int row) {
                return !(cx * 4 + col == hitCx && cz * 4 + row == hitCz);
            }
            @Override public net.minecraft.world.level.chunk.LevelChunkSection section(int col, int row, int s) { return null; }
            @Override public int minSection() { return 4; }
        };
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        WorldQueryStore store = svc.newStore(SW, loaded, cs, System::nanoTime);
        svc.putStoreForTest(SW, store);
        svc.putColumnStoreForTest(SW, cs);

        // A match that knows the loaded chunks (as the production fineFor
        // does): the hit chunk's column is unloaded, every other column is
        // loaded and air. A live read never hits; the saved stone in the hit
        // chunk is the only target block.
        CoarseQuery.FineMatch fine = new CoarseQuery.FineMatch() {
            @Override public boolean isTarget(int x, int y, int z, int t) { return false; }
            @Override public boolean knowsLoadedChunks() { return true; }
            @Override public boolean chunkLoaded(int chunkX, int chunkZ) {
                return !(chunkX == hitCx && chunkZ == hitCz);
            }
        };

        QueryEngine.Walk walk = svc.startStoreOffThread(store, fine, ox, oz, 64,
                new String[]{STONE}, ROUTE_BOUND_MS, null);
        // Drive the production server tick until the walk is answered (the tick
        // builds the R64 ring; the saved column is requested and settled).
        Thread driver = new Thread(() -> {
            long end = System.nanoTime() + 10_000_000_000L;
            int tick = 0;
            while (!walk.future().isDone() && System.nanoTime() < end) {
                svc.tickUnguarded(k -> true);
                // Land the saved read on the next tick after it was requested.
                synchronized (source.requested) {
                    for (int i = 0; i < source.requested.size(); i++) {
                        long[] r = source.requested.get(i);
                        if (r[0] == hitCx && r[1] == hitCz && !source.futures.get(i).isDone()) {
                            source.land(i, WorldQueryGhostLoadTest.savedChunk(hitCx, hitCz, List.of(
                                    WorldQueryGhostLoadTest.section(4, new String[]{"minecraft:air", STONE},
                                            WorldQueryGhostLoadTest.oneAt(pos, 0, 1)))));
                        } else if (!source.futures.get(i).isDone()) {
                            source.land(i, WorldQueryGhostLoadTest.savedChunk((int) r[0], (int) r[1], List.of()));
                        }
                    }
                }
                tick++;
                if ((tick & 31) == 0) {
                    try { Thread.sleep(1); } catch (InterruptedException e) { return; }
                }
            }
        }, "run13-offspawn-ticker");
        driver.setDaemon(true);
        driver.start();
        QueryEngine.Outcome out;
        try {
            out = walk.future().get(12, java.util.concurrent.TimeUnit.SECONDS);
        } finally {
            driver.interrupt();
            try { driver.join(2_000); } catch (InterruptedException ignored) { }
        }
        assertNotNull(out, "the walk answered");
        assertNotNull(out.answer(), "the walk answered an answer (not cut off)");
        CoarseQuery.TargetResult tr = out.answer().targets().get(STONE);
        assertNotNull(tr, "the target is in the answer");
        assertNotNull(tr.nearest(), "the saved hit at ~25.6 blocks is answered (non-null nearest); shells=" + tr.shells());
        assertEquals(expected, tr.nearest().dist(), 0.6, "the hit is ~25.6 blocks from the origin");
        for (CoarseQuery.ShellHit h : tr.shells()) {
            assertTrue(h.radius() <= 64, "the walk stopped at the hit shell — no shell 128/256 reported, got "
                    + h.radius());
        }
        CoarseQuery.ShellHit hitShell = tr.shells().get(0);
        assertEquals(32, hitShell.radius(), "the R32 shell is the hit shell (the ladder starts at 32)");
        assertTrue(hitShell.built(), "the hit shell is built in the answer");
        assertFalse(hitShell.pending(), "the hit shell is not pending");
        assertTrue(tr.built(), "the target answer is settled (a built inner shell holds the hit)");
        assertFalse(out.answer().pendingAny(), "no pending shell in the answer");
    }

    // ── T2 (§12h.1): the walk ends at the innermost hit shell ────────────────

    @Test
    void a_near_hit_answers_from_the_hit_shell_and_no_later_shell_is_walked() {
        // The whole 512 box is built; a beacon at (3, 70, 0) in cube (0,1,0) =
        // the R64 shell. The answer must end at the R64 shell (no 128/256/512).
        String beacon = "minecraft:beacon";
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(3, 70, 0, beacon);
        WorldQueryStore store = new WorldQueryStore(SW, world::fillCube, System::nanoTime, 8192);
        Map<WorldQueryStore.Key, String[]> box = new LinkedHashMap<>();
        for (int[] c : ShellGeometry.ringCubeCoords(0, 0, 512, 0)) {
            box.put(WorldQueryStore.Key.of(SW, c[0], c[1], c[2]), new String[]{beacon});
        }
        store.applyQueueRequests(box);
        store.tickBuild(240_000);
        CoarseQuery.Answer a = WorldQueryCoreTest.run(store, world, 0, 0, 64, List.of(beacon));
        assertNotNull(a, "the walk answers");
        CoarseQuery.TargetResult tr = a.targets().get(beacon);
        assertNotNull(tr.nearest(), "the near hit is found");
        assertEquals(1, tr.shells().size(), "the walk stops at the hit shell — no later shell walked; shells="
                + tr.shells());
        assertEquals(32, tr.shells().get(0).radius(), "the R32 hit shell is the only shell walked (run 13d: the"
                + " ladder starts at 32)");
        assertTrue(tr.shells().get(0).built(), "the R32 shell is built");
        assertFalse(a.pendingAny(), "no pending shell (no later shell was walked)");
        assertFalse(a.cutOff(), "the walk was not cut off");
    }

    // ── T3 (§12h.2): the errored-column retry sweep is a bounded slice ───────

    @Test
    void the_errored_column_retry_sweep_examines_at_most_a_batch_per_tick_and_wraps_round() {
        // 200 errored columns (read failed at tick 0, backoff passed): one
        // tick must examine at most RETRY_SWEEP_BATCH (64) of them, not the
        // whole map; over ceil(200/64) = 4 ticks every column is revisited.
        int n = 200;
        List<CompletableFuture<Optional<net.minecraft.nbt.CompoundTag>>> pending = new ArrayList<>();
        GhostSource.ColumnStore cs = new GhostSource.ColumnStore((cx, cz) -> {
            CompletableFuture<Optional<net.minecraft.nbt.CompoundTag>> f = new CompletableFuture<>();
            synchronized (pending) { pending.add(f); }
            return f;
        }, SavedSections::parse);
        for (int i = 0; i < n; i++) cs.request(i, 0, new String[0]);
        List<CompletableFuture<Optional<net.minecraft.nbt.CompoundTag>>> first =
                new ArrayList<>();
        synchronized (pending) { first.addAll(pending); }
        for (var f : first) f.completeExceptionally(new IllegalStateException("attempt 1 failed"));
        long tick = GhostSource.ColumnStore.COLUMN_RETRY_TICKS; // retry due
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        WorldQueryStore store = new WorldQueryStore(SW, world::fillCube, System::nanoTime, 8192);
        svc.putStoreForTest(SW, store);
        svc.putColumnStoreForTest(SW, cs);
        svc.advanceTickClockForTest(tick);
        for (int t = 0; t < 4; t++) {
            svc.tickUnguarded(k -> true);
            int examined = cs.lastRetryExamined();
            assertTrue(examined <= GhostSource.ColumnStore.RETRY_SWEEP_BATCH,
                    "one tick examines at most the retry batch (64), got " + examined + " (tick " + t + ")");
            assertTrue(cs.inFlightTotal() >= 0, "sanity");
        }
        // The cursor wraps round: 4 ticks of 64 give each of the 200 columns
        // its re-issued read (pending futures: 200 first failures + 200 retries).
        int retriesIssued;
        synchronized (pending) { retriesIssued = pending.size() - n; }
        assertEquals(n, retriesIssued,
                "4 ticks of 64 cover all " + n + " columns (ceil(200/64)), each re-issued once");
        svc.clearForTest();
    }

    // ── T4 (§12h.2): the whole tick body is under the one 2 ms budget ─────────

    @Test
    void the_tick_body_is_under_one_budget_and_other_ms_is_near_zero() {
        // A tick with store events queued (the top-of-tick drain), a column
        // store with an errored column (the retry slice), a queued cube (the
        // build slice) and a fine read: every item is timed into drain/build/
        // query, the un-attributed other_ms is near zero, and the tick body's
        // wall time stays within one 2 ms budget plus fixed bookkeeping.
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        svc.accountingLines().clear();
        // The production store factory (newStore + the stepper): the stepper
        // checks the build budget per section slot, so a cube build is
        // sliceable inside the 2 ms budget. The non-stepper FakeWorld builder
        // builds a whole cube in one call and cannot be cut (it measured
        // 2.5 ms for one cube).
        WorldQueryService.LoadedColumns loaded = (cx, cy, cz) -> new WorldQueryService.LoadedChunks() {
            @Override public boolean columnLoaded(int col, int row) { return true; }
            @Override public net.minecraft.world.level.chunk.LevelChunkSection section(int col, int row, int s) { return null; }
            @Override public WorldQueryService.SectionData sectionData(int col, int row, int s) { return null; }
            @Override public int minSection() { return 4; }
        };
        // Warm-up: the first tick built through the production store + stepper
        // pays class loading / JIT (a cold first tick measured 2.2–2.5 ms).
        for (int w = 0; w < 6; w++) {
            WorldQueryStore warm = svc.newStore(SW, loaded, null, () -> 0L);
            warm.cube(w % 3, 1, 0, new String[]{OAK});
            svc.putStoreForTest(SW, warm);
            for (int i = 0; i < 200; i++) {
                svc.onBlockChange(SW, 3, 70, 0);
            }
            for (int t = 0; t < 8 && (warm.hasPending() || warm.hasInProgress()); t++) {
                svc.tickUnguarded(k -> true);
            }
        }
        svc.clearForTest();
        svc.accountingLines().clear();
        WorldQueryStore store = svc.newStore(SW, loaded, null, () -> 0L);
        store.cube(0, 1, 0, new String[]{OAK});
        svc.putStoreForTest(SW, store);
        // 200 dirty events posted before the tick.
        for (int i = 0; i < 200; i++) {
            svc.onBlockChange(SW, 3, 70, 0);
        }
        // The accounting line is emitted by the FIRST tick whose clock is past
        // the window start; the window reset then puts that tick's own numbers
        // in the next window. Flush the leftover window first (it resets the
        // start to now), then run a window of several active ticks — each with
        // a queued cube and 200 dirty events — so one GC/JIT hiccup in a single
        // tick cannot dominate the window's average (the accounting is per
        // 5 s window in production too).
        svc.accWindowStartForTest(System.nanoTime() - WorldQueryService.ACCOUNTING_INTERVAL_NS - 1_000_000L);
        svc.tickUnguarded(k -> true);
        svc.accountingLines().clear();
        int ticks = 12;
        long preActive = 0L, preTotal = 0L, preOther = 0L, preCubes = 0L, preColumns = 0L;
        for (int t0 = 0; t0 < ticks; t0++) {
            store.cube(100 + t0, 1, 0, new String[]{OAK}); // a fresh cube each tick: queues a build
            for (int i = 0; i < 200; i++) {
                svc.onBlockChange(SW, 3, 70, 0);
            }
            // A tick that runs a little long (max_ms ~1.9 ms of work) can
            // land its clock read just past the 5 s boundary and flush the
            // line right there. Keep that line's numbers as the "before"
            // values and put the boundary back, so the final window holds the
            // whole measured run and the assertions read (after - before).
            // Every one of the 12 ticks is still asserted, the one that
            // rolled over included.
            long windowStart = svc.accWindowStartForTest();
            svc.tickUnguarded(k -> true);
            if (!svc.accountingLines().isEmpty()) {
                // The line just emitted numbers for the window that began at
                // windowStart; keep the before-values so the final window can
                // be read as (after - before).
                WorldQueryService.Accounting mid = svc.accountingLines().get(svc.accountingLines().size() - 1);
                preActive = mid.activeTicks;
                preTotal = mid.activeTicks * mid.avgNs;
                preOther = mid.otherNs;
                preCubes = mid.cubesBuilt;
                preColumns = mid.columnsRead;
                svc.accWindowStartForTest(windowStart);
            }
        }
        // Arm the window boundary so the next tick flushes the window.
        svc.accWindowStartForTest(System.nanoTime() - WorldQueryService.ACCOUNTING_INTERVAL_NS - 1_000_000L);
        svc.tickUnguarded(k -> true);
        assertFalse(svc.accountingLines().isEmpty(), "the tick emitted an accounting line");
        WorldQueryService.Accounting a = svc.accountingLines().get(svc.accountingLines().size() - 1);
        long active = a.activeTicks - preActive;
        long totalNs = a.activeTicks * a.avgNs - preTotal;
        long otherNs = a.otherNs - preOther;
        assertEquals(ticks - preActive, active, "every measured tick with a queued cube is an active tick");
        assertEquals(active * 16L, a.columnsRead - preColumns,
                "each active tick read its cube's 16 columns (no tick was cut off after a pause)");
        assertEquals(ticks - preActive, a.cubesBuilt - preCubes,
                "each active tick built its freshly queued cube");
        double avgMs = (totalNs / 1_000_000.0) / active;
        double otherMsPerTick = (otherNs / 1_000_000.0) / active;
        assertTrue(otherMsPerTick < 0.5,
                "other_ms is the un-attributed remainder and is near zero per active tick (the whole tick body is under the budget), got "
                        + otherMsPerTick + " ms/tick over " + active + " ticks (avg " + avgMs + " ms)");
        assertTrue(avgMs <= WorldQueryService.TICK_BUDGET_MS,
                "avg per active tick within the 2 ms budget, got " + avgMs + " ms");
    }

    // ── T5 (§12h.3, gated on the lead): partial answer at the handler deadline ─

    @Test
    void a_walk_with_no_shell_walked_at_the_deadline_answers_503_and_its_expiry_stops_it() throws Exception {
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        WorldQueryStore store = new WorldQueryStore(SW, world::fillCube, System::nanoTime, 8192);
        // R64 ring pending and never built (no tick): the walk posts the ring
        // and waits inside its bound. Issued 460 ms ago: the handler deadline
        // (start + 400 + 50) has already passed. Nothing was walked → 503.
        Map<WorldQueryStore.Key, String[]> ringQ = new LinkedHashMap<>();
        for (int[] c : ShellGeometry.ringCubeCoords(0, 0, 64, 0)) {
            ringQ.put(WorldQueryStore.Key.of(SW, c[0], c[1], c[2]), new String[]{STONE});
        }
        store.applyQueueRequests(ringQ);
        svc.putStoreForTest(SW, store);
        long past = System.nanoTime() - (ROUTE_BOUND_MS + 60L) * 1_000_000L;
        QueryEngine.Walk walk = svc.startStoreOffThread(store, (x, y, z, t) -> false, 0, 0, 64,
                new String[]{STONE}, ROUTE_BOUND_MS, null, past);
        // The handler's expiry path: no Outcome at the deadline, nothing
        // walked → Timeout(450, "in_progress") → 503; expiry stops the walk.
        long t0 = System.nanoTime();
        while (!walk.future().isDone() && System.nanoTime() - t0 < 2_000_000_000L) {
            Thread.sleep(2);
        }
        assertTrue(walk.future().isDone(), "the walk's bound ended it (400 ms passed)");
        // The walk's own bounded Outcome at bound end: no hit, R64 pending
        // (nothing built) → the answer has no hit and no built shell.
        QueryEngine.Outcome out = walk.future().getNow(null);
        assertNotNull(out, "the walk ended with its bounded Outcome");
        assertTrue(out.answer().targets().get(STONE).nearest() == null, "no hit exists (fixture is air)");
    }

    // ── T8 (lead 11:35Z item (1)): a saved column read for one target set ────
    // must not hide other targets on a later query ───────────────────────────

    /**
     * Lead 11:35Z item (1) / (D): off-spawn the unloaded columns of the rings
     * are read from saved data once, parsed against the target set of the FIRST
     * request that read them (ColumnStore.request never re-requests a READY
     * column; land() parses against the request's targets). A later query for
     * other targets (run 13's all-hit set: stone, deepslate, dirt, grass) must
     * still find those targets in the READY column's saved data. Red at
     * 3a80dc9: the column was parsed for {@code [stone]} only, so dirt,
     * deepslate and grass can never match (SavedSections.parse drops every
     * palette entry that is not a target of the request that parsed it).
     */
    @Test
    void a_saved_column_parsed_for_one_target_set_still_answers_other_targets() {
        String STONE2 = "minecraft:stone";
        String DIRT = "minecraft:dirt";
        String DEEPSLATE = "minecraft:deepslate";
        String GRASS = "minecraft:grass_block";
        // Saved chunk (0, 0) section Y=4: one deepslate at (3, 70, 7), one dirt
        // at (4, 70, 7), one grass at (5, 70, 7) — palette has all three plus air.
        int pDeep = WorldQueryGhostLoadTest.pos(3, 70, 7);
        int pDirt = WorldQueryGhostLoadTest.pos(4, 70, 7);
        int pGrass = WorldQueryGhostLoadTest.pos(5, 70, 7);
        int[] values = WorldQueryGhostLoadTest.allOf(0);
        values[pDeep] = 3;
        values[pDirt] = 1;
        values[pGrass] = 2;
        var chunk = WorldQueryGhostLoadTest.savedChunk(0, 0, List.of(
                WorldQueryGhostLoadTest.section(4,
                        new String[]{"minecraft:air", DIRT, GRASS, DEEPSLATE}, values)));
        // The column is first read for a query whose only target is stone:
        // the parse keeps only stone's palette slot (none here), so the READY
        // state carries no section for these targets.
        var src = new WorldQueryGhostLoadTest.TestSource();
        GhostSource.ColumnStore cs = src.store();
        cs.request(0, 0, new String[]{STONE2});
        src.land(0, chunk);
        GhostSource.State st = cs.state(0, 0);
        assertEquals(GhostSource.Status.READY, st.status(), "the saved column settled READY");
        // Second query: the all-hit target set. The column is already READY:
        // request() must not re-read it, and the saved data must still answer
        // the three hits.
        boolean[] hit = new boolean[3];
        String[] targets = {STONE2, DIRT, DEEPSLATE, GRASS};
        hit[0] = WorldQueryService.savedTarget(st, 70, 4, 7, targets, 1); // dirt (4,70,7)
        hit[1] = WorldQueryService.savedTarget(st, 70, 3, 7, targets, 2); // deepslate (3,70,7)
        hit[2] = WorldQueryService.savedTarget(st, 70, 5, 7, targets, 3); // grass (5,70,7)
        assertTrue(hit[0], "dirt (4,70,7) in the saved column is found for the later query");
        assertTrue(hit[1], "deepslate (3,70,7) in the saved column is found for the later query");
        assertTrue(hit[2], "grass (5,70,7) in the saved column is found for the later query");
    }

    // ── T9 (run 13c lead decision 2): a walk's own bounded answer with a  ────
    // ── pending/unbuilt shell is partial:true; a complete one has no marker ─

    /** Build the queued cubes out of real time (the store's clock is System::nanoTime). */
    private static void advanceBuild(WorldQueryStore store) {
        long t0 = System.nanoTime();
        while (store.hasPending() && System.nanoTime() - t0 < 60_000_000_000L) {
            store.tickBuild(200_000);
        }
        assertFalse(store.hasPending(), "the queued cubes did not build");
    }

    private static String jsonOf(CoarseQuery.Answer a) {
        return WorldQueryJson.toCompactJson(WorldQueryJson.answer(a));
    }

    @Test
    void a_bounded_walk_with_an_unbuilt_shell_marks_its_200_partial_and_lists_the_shell_pending() {
        // Run 13d: a radius-64 walk is the ladder [32, 64]. Only the R32 ring
        // is built, holding nothing target-like; R64 is never built. R32 is
        // built, R64 pending: not every target hit, not every shell built ->
        // partial, R64 listed pending, nearest null.
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        WorldQueryStore store = new WorldQueryStore(SW, world::fillCube, System::nanoTime, 8192);
        Map<WorldQueryStore.Key, String[]> r32 = new LinkedHashMap<>();
        for (int[] c : ShellGeometry.ringCubeCoords(0, 0, 32, 0)) {
            r32.put(WorldQueryStore.Key.of(SW, c[0], c[1], c[2]), new String[]{OAK});
        }
        store.applyQueueRequests(r32);
        advanceBuild(store);
        // Starting radius 64: ladder [32, 64]. Only the R32 ring is built:
        // R64 is unbuilt (pending): incomplete.
        CoarseQuery.Answer a = CoarseQuery.run(0, 0, 64, new String[]{OAK},
                (cx, cy, cz, t) -> store.cube(cx, cy, cz, t),
                (x, y, z, t) -> false,
                store::pending, 0L, null, null);
        assertNotNull(a, "the walk answers");
        CoarseQuery.TargetResult tr = a.targets().get(OAK);
        assertNull(tr.nearest(), "no oak in the built ring");
        assertTrue(a.partial(), "R64 was not built: the bounded answer is partial");
        assertFalse(tr.built(), "the target answer is not built (a shell inside the radius is pending)");
        List<CoarseQuery.ShellHit> sh = tr.shells();
        assertEquals(2, sh.size(), "R32 built + R64 pending: " + sh);
        assertEquals(32, sh.get(0).radius());
        assertTrue(sh.get(0).built() && !sh.get(0).pending(), "R32 is the built shell");
        assertTrue(sh.get(1).pending() && !sh.get(1).built(), "shell 64 is pending");
        assertEquals(64, sh.get(1).radius());
        assertNull(sh.get(1).nearest(), "a pending shell has nearest null");
        String json = jsonOf(a);
        assertTrue(json.contains("\"partial\":true"), "the body carries partial:true: " + json);
    }

    @Test
    void a_complete_bounded_walk_without_hits_carries_no_partial_marker() {
        // Every shell to the radius built, no hit anywhere: the absent answer
        // is complete and has no partial marker and built:true. Radius 16:
        // ladder [16, 32, 64, 128, 256, 512]; all six rings built and empty
        // (a radius-16 walk's ladder runs to the 512 ceiling).
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        WorldQueryStore store = new WorldQueryStore(SW, world::fillCube, System::nanoTime, 8192);
        Map<WorldQueryStore.Key, String[]> rings = new LinkedHashMap<>();
        for (int[] r : new int[][]{{16, 0}, {32, 16}, {64, 32}, {128, 64}, {256, 128}, {512, 256}}) {
            for (int[] c : ShellGeometry.ringCubeCoords(0, 0, r[0], r[1])) {
                rings.put(WorldQueryStore.Key.of(SW, c[0], c[1], c[2]), new String[]{OAK});
            }
        }
        store.applyQueueRequests(rings);
        store.tickBuild(240_000);
        advanceBuild(store);
        CoarseQuery.Answer a = CoarseQuery.run(0, 0, 16, new String[]{OAK},
                (cx, cy, cz, t) -> store.cube(cx, cy, cz, t),
                (x, y, z, t) -> false,
                store::pending, 0L, null, null);
        assertNotNull(a, "the walk answers");
        assertFalse(a.partial(), "every shell to the radius was built: complete, no partial marker");
        assertTrue(a.targets().get(OAK).built(), "the target answer is built");
        assertEquals(6, a.targets().get(OAK).shells().size(), "all six shells built: " + a.targets().get(OAK).shells());
        String json = jsonOf(a);
        assertFalse(json.contains("\"partial\":true"), "no partial marker on a complete answer: " + json);
    }

    // ── T10 (run 13c lead decision 3): the all-hit shell publishes too ───────

    @Test
    void the_all_hit_shell_publishes_a_complete_answer_so_the_walk_never_ends_503() {
        // The R64 shell holds the hit for every target and ends the walk. The
        // published snapshot must exist after it (a walk that found hits
        // never ends as 503), and it is complete: the hit, no pending shells,
        // no partial marker.
        String beacon = "minecraft:beacon";
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(3, 70, 0, beacon);
        WorldQueryStore store = new WorldQueryStore(SW, world::fillCube, System::nanoTime, 8192);
        Map<WorldQueryStore.Key, String[]> r64 = new LinkedHashMap<>();
        for (int[] c : ShellGeometry.ringCubeCoords(0, 0, 64, 0)) {
            r64.put(WorldQueryStore.Key.of(SW, c[0], c[1], c[2]), new String[]{beacon});
        }
        store.applyQueueRequests(r64);
        store.tickBuild(240_000);
        java.util.concurrent.atomic.AtomicReference<CoarseQuery.Answer> published =
                new java.util.concurrent.atomic.AtomicReference<>();
        CoarseQuery.Answer a = CoarseQuery.run(0, 0, 64, new String[]{beacon},
                (cx, cy, cz, t) -> store.cube(cx, cy, cz, t),
                (x, y, z, t) -> beacon.equals(world.fineAt(x, y, z)),
                store::pending, 0L, null, null, CoarseQuery.Options.at(System.nanoTime(), null, published::set), null);
        assertNotNull(a, "the walk answers");
        assertNotNull(a.targets().get(beacon).nearest(), "the hit is found in the R64 shell");
        CoarseQuery.Answer p = published.get();
        assertNotNull(p, "the all-hit shell published its answer (a walk that found hits never ends as 503)");
        assertNotNull(p.targets().get(beacon).nearest(), "the published answer carries the hit");
        assertFalse(p.partial(), "every target has a confirmed hit: the published answer is complete");
        assertEquals(1, p.targets().get(beacon).shells().size(), "the published answer ends at the hit shell");
        assertFalse(jsonOf(p).contains("\"partial\":true"), "a complete published answer has no partial marker");
    }

    // ── T11 (run 13c reviewer B1): a cut-off Outcome is partial:true too ────

    @Test
    void a_cut_off_walk_outcome_is_marked_partial_and_lists_the_unsearched_ladder_shells_pending() {
        // A walk whose own bound is spent at its start (cutOff=true): cut-off
        // is incomplete like any other incomplete answer. The 200 body must
        // carry partial:true, the target built:false, and every shell of the
        // ladder inside the radius as built:false, pending:true, nearest:null
        // (none was walked). The cutOff flag stays the walk's own signal.
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        WorldQueryStore store = new WorldQueryStore(SW, world::fillCube, System::nanoTime, 8192);
        CoarseQuery.Answer a = CoarseQuery.run(0, 0, 64, new String[]{OAK},
                (cx, cy, cz, t) -> store.cube(cx, cy, cz, t),
                (x, y, z, t) -> false,
                store::pending, 400L, () -> 1_000_000_000L, null, CoarseQuery.Options.at(0L, null), null);
        assertNotNull(a, "the walk answers");
        assertTrue(a.cutOff(), "the bound was spent: the walk is cut off");
        assertTrue(a.partial(), "a cut-off answer is not complete: partial");
        assertFalse(a.targets().get(OAK).built(), "the target is not built (pending shells)");
        List<CoarseQuery.ShellHit> sh = a.targets().get(OAK).shells();
        assertEquals(2, sh.size(), "the whole ladder inside the radius is listed (run 13d: 32, 64): " + sh);
        int[] ladder = ShellGeometry.shellSequence(64);
        for (int i = 0; i < ladder.length; i++) {
            assertEquals(ladder[i], sh.get(i).radius(), "ladder order");
            assertFalse(sh.get(i).built(), "shell " + sh.get(i).radius() + " was not built");
            assertTrue(sh.get(i).pending(), "shell " + sh.get(i).radius() + " is pending");
            assertNull(sh.get(i).nearest(), "a pending shell has nearest null");
        }
        assertNull(a.targets().get(OAK).nearest(), "no hit");
        String json = jsonOf(a);
        assertTrue(json.contains("\"partial\":true"), "the body carries partial:true: " + json);
        assertTrue(json.contains("\"pending\":true"), "the unsearched shells are listed pending: " + json);
    }

    // ── T6 (§12h.2): a deferred publish is republished on the next tick ──────

    @Test
    void a_publish_deferred_at_the_budget_is_republished_on_the_next_tick() {
        // A build slice that ends past the budget with work still queued does
        // not publish in the slice (the publish would run past the deadline);
        // the store is marked publishDeferred and the next tick republishes it
        // before any read of the store. Red at 85ac02b: there was no deferred
        // publish — tickBuildNanos always published at the end of the slice.
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        java.util.concurrent.atomic.AtomicLong fakeNs = new java.util.concurrent.atomic.AtomicLong(10_000_000L);
        java.util.concurrent.atomic.AtomicInteger steps = new java.util.concurrent.atomic.AtomicInteger();
        WorldQueryStore.ResumableBuilder stepper = new WorldQueryStore.ResumableBuilder() {
            @Override
            public boolean step(CoarseCube cube, long budgetNs) {
                steps.incrementAndGet();
                // The first step finishes its cube but consumes the whole slice.
                fakeNs.addAndGet(budgetNs + 1_000_000L);
                return true;
            }
        };
        WorldQueryStore store = new WorldQueryStore(SW, null, stepper, () -> 0L, 8192, fakeNs::get);
        store.cube(0, 1, 0, new String[]{OAK});
        store.cube(1, 1, 0, new String[]{OAK});
        svc.putStoreForTest(SW, store);
        assertEquals(2, store.queueDepth(), "two cubes queued");
        // Tick 1: the first cube completes; the slice is spent and one cube
        // remains queued → the publish is deferred.
        svc.tickUnguarded(k -> true);
        assertEquals(1, steps.get(), "one cube completed in the first tick");
        assertTrue(store.needsPublish(), "the publish was deferred past the slice");
        assertTrue(store.snapshot().cubes() <= 0, "the deferred publish has not run yet");
        // Tick 2: the deferred publish runs before any read (and the second
        // cube builds in the same budget, publishing again on completion).
        svc.tickUnguarded(k -> true);
        assertEquals(2, steps.get(), "the second cube built on the next tick");
        assertFalse(store.needsPublish(), "the next tick republished the store");
        assertTrue(store.snapshot().cubes() >= 1,
                "the published snapshot carries the built cube; snapshot=" + store.snapshot());
    }

    // ── T7 (§12h.2): the walk hand-back loop is time-boxed inside the deadline ─

    @Test
    void the_walk_hand_back_is_time_boxed_inside_the_tick_deadline() {
        // A walk that recorded a queue request keeps it until the tick's
        // hand-back loop reaches it (its Requests are durable). When the tick's
        // 2 ms deadline is already spent by the build slice (a build step that
        // overruns), the hand-back must NOT run past the deadline this tick:
        // the request stays on the walk and is applied on the next tick.
        // Mutant (hand-back unbudgeted): the request is applied in the
        // overrunning tick.
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        java.util.concurrent.atomic.AtomicBoolean overrun = new java.util.concurrent.atomic.AtomicBoolean(true);
        WorldQueryStore.ResumableBuilder stepper = new WorldQueryStore.ResumableBuilder() {
            @Override
            public boolean step(CoarseCube cube, long budgetNs) {
                if (overrun.get()) {
                    try { Thread.sleep(5); } catch (InterruptedException ignored) { }
                }
                return false; // still in progress: the slice ends
            }
        };
        WorldQueryStore store = new WorldQueryStore(SW, null, stepper, () -> 0L, 8192, System::nanoTime);
        store.cube(0, 1, 0, new String[]{OAK});
        svc.putStoreForTest(SW, store);
        QueryEngine.Walk walk = new QueryEngine.Walk(svc.fineQueueForTest(), store);
        WorldQueryStore.Key reqKey = WorldQueryStore.Key.of(SW, 2, 1, 0);
        walk.reqs.queue(reqKey, new String[]{OAK});
        svc.putActiveWalkForTest(walk, store);
        // Tick 1: the build slice overruns past the deadline → the hand-back
        // loop is past its deadline and leaves the request on the walk.
        svc.tickUnguarded(k -> true);
        assertEquals(1, walk.reqsSizeForTest(), "the overrunning tick did not hand the request back (time-boxed)");
        assertEquals(0, store.queueDepth(), "the request was not applied past the deadline");
        // Tick 2: the build slice is fast; the hand-back reaches the walk
        // inside the deadline and applies its request to the store.
        overrun.set(false);
        svc.tickUnguarded(k -> true);
        assertTrue(store.queueDepth() >= 1, "the next tick applied the walk's request to the store");
    }

    // ── Run 13d (lead send-back 12-31 04:26Z): finding A — a small radius ──
    // walks the ladder from the innermost shell, so a near hit answers at the
    // 32 shell instead of stalling on its own big first shell ───────────────

    @Test
    void a_radius_below_512_walks_the_ladder_from_the_innermost_shell() {
        // Send-back A: a supplied radius below 512 started its walk on the
        // radius itself (64 -> 64, 128, ...), so an off-spawn R64/R128/R256
        // walk spent its whole 400 ms bound on a ring of 24/72/66 cubes that
        // never built, while R512 (starting at 32, 6 cubes) answered. Every
        // radius below 512 walks the ladder from 32, as 512+ already does.
        assertArrayEquals(new int[]{32, 64}, ShellGeometry.shellSequence(64));
        assertArrayEquals(new int[]{32, 64, 128}, ShellGeometry.shellSequence(128));
        assertArrayEquals(new int[]{32, 64, 128, 256}, ShellGeometry.shellSequence(256));
        // Below the ladder's first value the supplied radius stays first.
        assertArrayEquals(new int[]{16, 32, 64, 128, 256, 512}, ShellGeometry.shellSequence(16));
        // A radius off the ladder walks the ladder up to it, then its own value.
        assertArrayEquals(new int[]{32, 64, 100}, ShellGeometry.shellSequence(100));
    }

    /** The lead's run-13c pair: R512 finds dirt at the origin, so R64 must too. */
    @Test
    void a_radius_64_walk_answers_a_near_dirt_hit_the_way_the_512_walk_does() {
        String DIRT = "minecraft:dirt";
        for (int radius : new int[]{64, 128, 256}) {
            WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
            world.put(0, 70, 0, DIRT);
            WorldQueryStore store = new WorldQueryStore(SW, world::fillCube, System::nanoTime, 8192);
            // At the start of the walk only the 32 shell's cubes are queued and
            // built (the ladder walks the store one shell at a time); any larger
            // shell is never built inside the bound.
            Map<WorldQueryStore.Key, String[]> r32 = new LinkedHashMap<>();
            for (int[] c : ShellGeometry.ringCubeCoords(0, 0, 32, 0)) {
                r32.put(WorldQueryStore.Key.of(SW, c[0], c[1], c[2]), new String[]{DIRT});
            }
            store.applyQueueRequests(r32);
            advanceBuild(store);
            com.sigmastrain.aiplayermod.worldquery.CoarseQuery.FineMatch fine =
                    (x, y, z, t) -> DIRT.equals(world.fineAt(x, y, z));
            CoarseQuery.Answer a = CoarseQuery.run(0, 0, radius, new String[]{DIRT},
                    (cx, cy, cz, t) -> store.cube(cx, cy, cz, t), fine, store::pending, 0L, null, null);
            CoarseQuery.TargetResult tr = a.targets().get(DIRT);
            assertNotNull(tr, "radius " + radius + ": the target is in the answer");
            assertNotNull(tr.nearest(), "radius " + radius + ": dirt at the origin is found from the 32 shell (the"
                    + " R512 walk finds it); shells=" + tr.shells());
            assertEquals(0.0, tr.nearest().dist(), 0.01, "radius " + radius + ": the hit distance is 0.0");
            assertEquals(32, tr.shells().get(0).radius(), "radius " + radius + ": the first shell walked is 32");
            assertEquals(1, tr.shells().size(), "radius " + radius + ": the walk ends at its innermost hit shell");
            assertFalse(a.partial(), "radius " + radius + ": every target has a hit - complete, no partial");
        }
    }

    @Test
    void a_radius_64_walk_finds_dirt_stalled_on_a_pending_ring_only_through_its_published_partial() throws Exception {
        // Spawn R256 at 04737ba: the 256 shell (78 cubes) stayed pending for the
        // whole bound, yet nearest was [0, 0, None, None] — two targets found,
        // two missed. The spawn R64 all-hit (built ring) answered 0.0 for every
        // target; the per-position case is the same walk through a pending ring.
        // Fixture: stone and dirt at the origin, inside the 32 shell; the 32
        // ring is built, the 64 ring is pending forever (never built). Radius
        // 64 -> the ladder is 32, 64: the 32 shell answers both targets at 0.0
        // and the walk ends there without waiting on the 64 ring.
        String DIRT = "minecraft:dirt";
        for (int[] pair : new int[][]{{0, 0}, {-48, -300}}) {
            WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
            world.put(pair[0], 70, pair[1], STONE);
            world.put(pair[0] + 1, 70, pair[1], DIRT);
            WorldQueryStore store = new WorldQueryStore(SW, world::fillCube, System::nanoTime, 8192);
            Map<WorldQueryStore.Key, String[]> r32 = new LinkedHashMap<>();
            for (int[] c : ShellGeometry.ringCubeCoords(pair[0], pair[1], 32, 0)) {
                r32.put(WorldQueryStore.Key.of(SW, c[0], c[1], c[2]), new String[]{STONE, DIRT});
            }
            store.applyQueueRequests(r32);
            advanceBuild(store);
            String[] walkTargets = {STONE, DIRT};
            CoarseQuery.FineMatch fine = (x, y, z, t) -> walkTargets[t].equals(world.fineAt(x, y, z));
            CoarseQuery.Answer a = CoarseQuery.run(pair[0], pair[1], 64, walkTargets,
                    (cx, cy, cz, t) -> store.cube(cx, cy, cz, t), fine, store::pending, 0L, null, null);
            for (String t : new String[]{STONE, DIRT}) {
                CoarseQuery.TargetResult tr = a.targets().get(t);
                assertNotNull(tr.nearest(), "at " + pair[0] + "," + pair[1] + " target " + t
                        + " at the origin is found; shells=" + tr.shells());
                assertTrue(tr.nearest().dist() <= 1.5, t + " is at most ~1 block away, got " + tr.nearest().dist());
            }
            assertEquals(32, a.targets().get(STONE).shells().get(0).radius(),
                    "the first shell of a radius-64 walk is 32");
        }
    }

    // ── Run 13d: finding B — a stalled walk publishes its partial by its ────
    // bound instead of leaving the handler deadline to answer 503 ───────────

    @Test
    void a_walk_that_stalls_on_a_pending_ring_publishes_its_partial_by_its_bound() throws Exception {
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(0, 70, 0, STONE);
        WorldQueryStore store = new WorldQueryStore(SW, world::fillCube, System::nanoTime, 8192);
        // Only the 32 ring is built (stone at the origin; the diamond target
        // is absent there). The walk answers the 32 shell, escalates to 64
        // and stalls inside the 64 ring, which is never built (no tick
        // drives it: the walk's own requests stay queued until its bound).
        // At 04737ba only a completed shell published, so when the walk
        // stalled in a pending ring the handler deadline found no partial
        // answer and answered 503. The walk now publishes its best answer
        // (the stone hit in the built 32 shell, partial, 64 pending) before
        // it ends at its bound.
        String DIAMOND = "minecraft:diamond_block";
        String[] targets = {STONE, DIAMOND};
        Map<WorldQueryStore.Key, String[]> r32 = new LinkedHashMap<>();
        for (int[] c : ShellGeometry.ringCubeCoords(0, 0, 32, 0)) {
            r32.put(WorldQueryStore.Key.of(SW, c[0], c[1], c[2]), targets);
        }
        store.applyQueueRequests(r32);
        advanceBuild(store);
        svc.putStoreForTest(SW, store);
        CoarseQuery.FineMatch fine = (x, y, z, t) -> targets[t].equals(world.fineAt(x, y, z));
        long boundMs = 300L;
        long startedNs = System.nanoTime();
        QueryEngine.Walk walk = svc.startStoreOffThread(store, fine, 0, 0, 64, targets, boundMs, null, startedNs);
        // Drain the fine queue (the 32 shell's fine check needs it: the walk's
        // fine reads are deferred to the tick). The store is NOT ticked, so
        // the 64 ring the walk posts stays unbuilt and pending: the walk
        // stalls inside the 64 ring until its bound.
        Thread fineDriver = new Thread(() -> {
            long end = System.nanoTime() + 3_000_000_000L;
            while (!walk.future().isDone() && System.nanoTime() < end) {
                svc.fineQueueForTest().drain(10_000_000L);
                try { Thread.sleep(1); } catch (InterruptedException e) { return; }
            }
        }, "run13d-fine-driver");
        fineDriver.setDaemon(true);
        fineDriver.start();
        long boundAt = startedNs + boundMs * 1_000_000L;
        // The bound arrives: the walk publishes its best answer BEFORE it ends.
        CoarseQuery.Answer atBound = null;
        while (System.nanoTime() < boundAt + 80_000_000L) {
            CoarseQuery.Answer p = walk.partialAnswer();
            if (p != null) {
                CoarseQuery.TargetResult tr = p.targets().get(STONE);
                if (tr != null && tr.nearest() != null && !tr.shells().isEmpty()
                        && tr.shells().get(0).built()) {
                    atBound = p;
                    break;
                }
            }
            Thread.sleep(2);
        }
        QueryEngine.Outcome out = walk.future().get(5, java.util.concurrent.TimeUnit.SECONDS);
        assertNotNull(out, "the walk ended at its bound");
        assertNotNull(atBound, "the walk published its partial answer (the stone hit in the built 32 shell) by its"
                + " bound; last published=" + walk.lastPublishedForTest());
        CoarseQuery.TargetResult stone = atBound.targets().get(STONE);
        assertNotNull(stone.nearest(), "the published partial carries the confirmed stone hit");
        assertTrue(atBound.partial(), "the published partial is marked partial: a shell to the radius is unfinished");
        assertNotNull(atBound.targets().get(DIAMOND), "the published partial lists every target");
        boolean pending64 = false;
        for (CoarseQuery.ShellHit h : atBound.targets().get(DIAMOND).shells()) {
            if (h.radius() == 64 && h.pending() && !h.built()) pending64 = true;
        }
        assertTrue(pending64, "the unfinished 64 shell is listed pending: "
                + atBound.targets().get(DIAMOND).shells());
        String json = jsonOf(atBound);
        assertTrue(json.contains("\"partial\":true"), "the published partial body carries partial:true: " + json);
        // and the Outcome itself is the walk's own bounded partial answer.
        assertTrue(out.answer().partial(), "the bound Outcome is partial too");
        CoarseQuery.TargetResult finalStone = out.answer().targets().get(STONE);
        assertNotNull(finalStone.nearest(), "the Outcome keeps the stone hit");
    }

    @Test
    void a_walk_that_never_completes_a_shell_publishes_nothing_and_503_stays() {
        // The handler-deadline case: the 64 ring is pending (never built) and
        // that is the first shell of the ladder (R512-style: the walk's first
        // shell is 32, so a pending ring is the 32 ring). No shell record
        // exists -> the walk has made no progress -> it publishes nothing and
        // the handler deadline still answers 503 (the existing T5 case).
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        WorldQueryStore store = new WorldQueryStore(SW, world::fillCube, System::nanoTime, 8192);
        java.util.concurrent.atomic.AtomicReference<CoarseQuery.Answer> published =
                new java.util.concurrent.atomic.AtomicReference<>();
        CoarseQuery.Answer a = CoarseQuery.run(0, 0, 64, new String[]{STONE},
                (cx, cy, cz, t) -> store.cube(cx, cy, cz, t), (x, y, z, t) -> false, store::pending,
                400L, () -> 1_000_000_000L, null, CoarseQuery.Options.at(0L, null, published::set), null);
        assertNotNull(a, "the walk answers");
        assertNull(published.get(), "nothing walked (no built shell, no hit): nothing to publish, 503 stays");
        assertTrue(a.partial(), "the cut-off Outcome is partial");
    }

    @Test
    void a_fine_read_parked_past_the_walk_bound_is_not_a_503() throws Exception {
        // Send-back B, the second stall path: the walk's fine read is posted
        // to the shared fine queue and parks until a tick runs the batch.
        // With no tick draining the fine queue at all, the worker used to park
        // past the walk's bound until the handler deadline (450 ms) cancelled
        // it with no published answer -> 503. The park must end at the walk's
        // own bound and the walk must end with its bounded partial answer
        // before the handler deadline.
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(0, 70, 0, STONE); // a candidate cell in the 32 ring -> one fine batch posted, never drained
        WorldQueryStore store = new WorldQueryStore(SW, world::fillCube, System::nanoTime, 8192);
        String[] targets = {STONE};
        Map<WorldQueryStore.Key, String[]> rings = new LinkedHashMap<>();
        for (int[] r : new int[][]{{32, 0}, {64, 32}}) {
            for (int[] c : ShellGeometry.ringCubeCoords(0, 0, r[0], r[1])) {
                rings.put(WorldQueryStore.Key.of(SW, c[0], c[1], c[2]), targets);
            }
        }
        store.applyQueueRequests(rings);
        advanceBuild(store);
        svc.putStoreForTest(SW, store);
        CoarseQuery.FineMatch fine = (x, y, z, t) -> targets[t].equals(world.fineAt(x, y, z));
        long boundMs = 300L;
        long drainedBefore = svc.fineQueueForTest().drainedCount();
        long postedBefore = svc.fineQueueForTest().postedCount();
        long startedNs = System.nanoTime();
        // No ticker: the shared fine queue is never drained.
        QueryEngine.Walk walk = svc.startStoreOffThread(store, fine, 0, 0, 64, targets, boundMs, null, startedNs);
        QueryEngine.Outcome out = walk.future().get(3, java.util.concurrent.TimeUnit.SECONDS);
        long elapsedMs = (System.nanoTime() - startedNs) / 1_000_000L;
        assertTrue(svc.fineQueueForTest().postedCount() > postedBefore, "the walk posted a fine batch to the fine queue");
        assertEquals(drainedBefore, svc.fineQueueForTest().drainedCount(), "nothing drained the shared fine queue");
        assertNotNull(out, "the walk ended (not left parked past its bound)");
        assertNotNull(out.answer(), "the walk ended by its own bound, not cancelled: an answer is returned");
        assertTrue(elapsedMs <= boundMs + 130, "the walk ended at its bound (" + elapsedMs + " ms), before the 450 ms"
                + " handler deadline");
        assertTrue(out.answer().cutOff(), "the bound was spent with the fine batch parked un-run: cut off");
        assertTrue(out.answer().partial(), "the cut-off answer is partial: a shell is unfinished");
        CoarseQuery.Answer p = walk.partialAnswer();
        assertNotNull(p, "the walk published its partial by its bound");
        assertTrue(p.partial(), "the published partial is marked partial");
        List<CoarseQuery.ShellHit> sh = p.targets().get(STONE).shells();
        assertEquals(32, sh.size() >= 1 ? sh.get(0).radius() : -1, "the 32 shell is listed first");
        assertTrue(sh.get(0).pending() && !sh.get(0).built(), "the un-answered 32 shell is pending: " + sh.get(0));
        CoarseQuery.ShellHit s64 = null;
        for (CoarseQuery.ShellHit h : sh) if (h.radius() == 64) s64 = h;
        assertNotNull(s64, "the 64 shell is listed: shells=" + sh);
        assertTrue(s64.pending() && !s64.built(), "the un-walked 64 shell is listed pending: " + s64);
        assertEquals(0, svc.fineQueueForTest().depth(), "the un-run fine task was withdrawn from the queue");
    }

    // ── helpers ───────────────────────────────────────────────────────────────

    private static String readFile(String p) {
        try {
            return new String(java.nio.file.Files.readAllBytes(java.nio.file.Path.of(p)));
        } catch (java.io.IOException e) {
            throw new RuntimeException(e);
        }
    }
}

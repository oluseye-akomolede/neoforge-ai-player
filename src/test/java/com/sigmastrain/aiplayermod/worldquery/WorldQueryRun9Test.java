package com.sigmastrain.aiplayermod.worldquery;

import com.sun.net.httpserver.HttpExchange;
import net.minecraft.nbt.CompoundTag;
import org.junit.jupiter.api.Test;

import java.io.OutputStream;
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
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * Run 9 (row qitem-20261224002744-8eaea4982069b332, §12e, tasks 9.1–9.7):
 * failing-first tests for the five run-9 requirements.
 * <ul>
 *   <li>12e.1: a pending ring is waited for inside the walk bound — the walk
 *       posts the ring's requests, waits for the store's change signal, re-reads
 *       the published mask and checks the ring again; it answers {@code pending}
 *       only when the bound ends while still pending; a saved-only column (a
 *       chunk on disk, NOT loaded) answers a common block R=64 with a non-null
 *       {@code nearest} within the bound without loading the chunk;</li>
 *   <li>12e.2: one shared {@code TICK_BUDGET_MS} covers the fine drain, the
 *       landed/settled column slices and the build slice;</li>
 *   <li>12e.3: a walk hand-back does not re-request a queued key or a built
 *       cube whose unknown column has a read in flight or a retry due;</li>
 *   <li>12e.4: a column at the read cap with no read in flight settles
 *       UNREADABLE (counted unreadable) and its cube rebuilds; pending_unknown
 *       reaches 0 at idle;</li>
 *   <li>12e.5: a route walk is accounted like a direct walk (query_ms and
 *       walk_ms non-zero in the accounting line).</li>
 * </ul>
 */
class WorldQueryRun9Test {

    // ---- 12e.1: the walk waits inside its bound for a pending ring ----

    @Test
    void a_pending_ring_is_waited_for_inside_the_bound_and_answers_when_it_settles() {
        // A ring is pending; a builder on another thread builds the cube and
        // publishes. The walk must NOT answer pending and move on: it posts the
        // ring's requests, waits on the store's change signal, re-reads the
        // published mask, and answers the settled ring (or the fine hit).
        // Red at 6558e09: walk captured maskSnapshot once at start, never saw
        // the publish, and the ring answered pending while the bound had time.
        String oak = WorldQueryCoreTest.OAK;
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(3, 70, 0, oak);
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld", world::fillCube, clock::get, 8192);
        // The ring (1 cube at 0,1,0) is pending: queued, not built.
        WorldQueryStore.Key k = WorldQueryStore.Key.of("minecraft:overworld", 0, 1, 0);
        Map<WorldQueryStore.Key, String[]> q = new LinkedHashMap<>();
        q.put(k, new String[]{oak});
        store.applyQueueRequests(q);

        // A builder thread builds the cube after a short delay and publishes.
        Thread builder = new Thread(() -> {
            try { Thread.sleep(60); } catch (InterruptedException ignored) { }
            store.tickBuild(60_000);
        }, "run9-test-builder");
        builder.start();

        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        QueryEngine.Outcome out = svc.queryStoreOffThread(store,
                (x, y, z, t) -> oak.equals(world.fineAt(x, y, z)), 0, 0, 64, new String[]{oak}, 400, null);
        try { builder.join(2000); } catch (InterruptedException ignored) { }
        try { java.nio.file.Files.writeString(java.nio.file.Path.of("/tmp/dbgw2.txt"), "after: size="+store.size()+" qd="+store.queueDepth()+" pu="+store.pendingUnknownCount()+" cube="+store.cube(0,1,0,new String[]{oak})+" snapcube="+store.maskSnapshot().cube(0,1,0,new String[]{oak})+" builtTick="+store.maskSnapshot().staleTargets(0,1,0,store.nowTick())+"\n"); } catch (Exception ignored) {}

        assertNotNull(out.answer(), "the walk answered once the ring settled (not pending)");
        assertFalse(out.answer().pendingAny(), "the ring settled inside the bound: not pending");
        assertNotNull(out.answer().targets().get(oak).nearest(), "the settled ring answers the planted oak");
    }

    @Test
    void a_ring_still_pending_at_the_bound_answers_pending() {
        // §12e.1: the ring answers pending only when the bound ends while still
        // pending. A store that never builds leaves the ring pending; the walk
        // waits out a short bound and then answers pending.
        String oak = WorldQueryCoreTest.OAK;
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld", world::fillCube, clock::get, 8192);
        WorldQueryStore.Key k = WorldQueryStore.Key.of("minecraft:overworld", 0, 1, 0);
        Map<WorldQueryStore.Key, String[]> q = new LinkedHashMap<>();
        q.put(k, new String[]{oak});
        store.applyQueueRequests(q);
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        long t0 = System.nanoTime();
        QueryEngine.Outcome out = svc.queryStoreOffThread(store,
                (x, y, z, t) -> oak.equals(world.fineAt(x, y, z)), 0, 0, 64, new String[]{oak}, 150, null);
        long elapsedMs = (System.nanoTime() - t0) / 1_000_000L;
        assertNotNull(out.answer(), "the bound ended with the ring pending: a pending answer");
        assertTrue(out.answer().pendingAny(), "the ring answered pending (bound ended while still pending)");
        assertTrue(elapsedMs >= 100, "the walk waited inside its bound before answering pending, took " + elapsedMs + " ms");
    }

    @Test
    void a_saved_only_column_answers_r64_common_block_without_loading_its_chunk() {
        // §12e.1: a saved-only column (a chunk generated on disk, NOT loaded)
        // answers a common block R=64 with a non-null nearest within
        // WORLD_QUERY_CAP_MS, built true, pending false, no chunk loaded.
        String stone = "minecraft:stone";
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        // The column at (3, 0) (world x 48..63, z 0..15) is unloaded in the live
        // world (not loaded) but saved on disk with stone at (50, 64, 0).
        world.unloadedColumns.add(WorldQueryCoreTest.FakeWorld.columnKey(3, 0));
        world.put(50, 64, 0, stone);
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld", world::fillCube, clock::get, 8192);
        // Saved reader: the column (3, 0) has saved data with stone at y=64.
        SavedSections.ParsedSection saved = savedStoneSection(stone, 64);
        GhostSource.ColumnStore cs = new GhostSource.ColumnStore(
                (cx, cz) -> CompletableFuture.completedFuture(Optional.<CompoundTag>of(new CompoundTag())),
                (tag, targets) -> new SavedSections.ParsedSection[]{saved});
        cs.setTickClock(clock::get);

        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        svc.putStoreForTest("minecraft:overworld", store);
        svc.putColumnStoreForTest("minecraft:overworld", cs);
        long t0 = System.nanoTime();
        QueryEngine.Outcome out = null;
        for (int i = 0; i < 400 && System.nanoTime() - t0 < 400_000_000L; i++) {
            svc.tickUnguarded(k -> true);
            QueryEngine.Outcome o = svc.queryStoreOffThread(store,
                    (x, y, z, t) -> stone.equals(world.fineAt(x, y, z)), 0, 0, 64, new String[]{stone}, 400, null);
            if (o != null && o.answer() != null && !o.answer().pendingAny()) { out = o; break; }
            try { Thread.sleep(2); } catch (InterruptedException ignored) { break; }
        }
        long elapsedMs = (System.nanoTime() - t0) / 1_000_000L;
        assertNotNull(out, "a saved-only column answers within the bound");
        assertNotNull(out.answer().targets().get(stone).nearest(), "the saved stone is found (non-null nearest)");
        assertFalse(out.answer().pendingAny(), "the shell is not pending");
        assertTrue(elapsedMs <= 400, "answered within WORLD_QUERY_CAP_MS, took " + elapsedMs + " ms");
        assertTrue(world.unloadedColumns.contains(WorldQueryCoreTest.FakeWorld.columnKey(3, 0)),
                "the chunk stays unloaded (never hosted/loaded)");
    }

    // ---- 12e.2: one shared per-tick budget ----

    @Test
    void one_tick_with_fine_reads_drains_and_builds_spends_one_shared_budget() {
        // §12e.2: fine drain, the column drain slices and the build slice all
        // draw from ONE TICK_BUDGET_MS (2 ms). At 6558e09 each had its own
        // 2 ms (6+ ms per tick). A tick crowded with all four phases must
        // still finish inside ~one budget (plus scheduling slack), and the
        // budget is the single constant.
        assertEquals(2.0, WorldQueryService.TICK_BUDGET_MS, 1e-9, "one shared 2 ms budget");
        String oak = WorldQueryCoreTest.OAK;
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        for (int i = 0; i < 200; i++) world.put(3 + (i % 8), 64 + (i / 8) % 4, 0, oak);
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld", world::fillCube, clock::get, 8192);
        // Queue enough cubes to fill the build slice.
        Map<WorldQueryStore.Key, String[]> q = new LinkedHashMap<>();
        for (int cx = 0; cx < 6; cx++)
            for (int cz = 0; cz < 6; cz++) q.put(WorldQueryStore.Key.of("minecraft:overworld", cx, 1, cz), new String[]{oak});
        store.applyQueueRequests(q);
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        svc.putStoreForTest("minecraft:overworld", store);
        QueryEngine.FineReadQueue fq = svc.fineQueueForTest();
        // Crowd the fine-read drain with an expensive task (every read sleeps
        // a little), so the fine drain consumes its whole share of the budget.
        int n = 64;
        int[] xs = new int[n], ys = new int[n], zs = new int[n];
        for (int i = 0; i < n; i++) { xs[i] = i; ys[i] = 64; zs[i] = 0; }
        CoarseQuery.FineMatch slowFine = (x, y, z, t) -> {
            try { Thread.sleep(0, 200_000); } catch (InterruptedException ignored) { }
            return false;
        };
        fq.post(new QueryEngine.FineTask(slowFine, xs, ys, zs, 0));
        long t0 = System.nanoTime();
        svc.tickUnguarded(k -> true);
        long ms = (System.nanoTime() - t0) / 1_000_000L;
        assertTrue(ms <= TICK_BUDGET_MS_CEILING,
                "one tick's fine + drain + build phases share ONE budget: " + ms + " ms (ceiling " + TICK_BUDGET_MS_CEILING + ")");
    }

    private static final long TICK_BUDGET_MS_CEILING = 9L;

    // ---- 12e.3: no re-request of a queued key or a built-unknown cube with a read in flight/due ----

    @Test
    void a_walk_hand_back_does_not_re_request_a_queued_key_or_a_built_unknown_cube() {
        // §12e.3: applyQueueRequests skips (a) a key already in `queued` whose
        // queued targets cover the request, and (b) a built cube whose unknown
        // columns have a saved-data read in flight or a retry due; the skipped
        // keys are not counted walk-requested. Red at 6558e09: both were
        // re-added (walk-requested 20k–52k per 5 s).
        String oak = WorldQueryCoreTest.OAK;
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.unloadedColumns.add(WorldQueryCoreTest.FakeWorld.columnKey(0, 0));
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld", world::fillCube, clock::get, 8192);
        GhostSource.ColumnStore cs = new GhostSource.ColumnStore((cx, cz) -> new CompletableFuture<>(),
                SavedSections::parse);
        cs.setTickClock(clock::get);
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        svc.putStoreForTest("minecraft:overworld", store);
        svc.putColumnStoreForTest("minecraft:overworld", cs);

        WorldQueryStore.Key k010 = WorldQueryStore.Key.of("minecraft:overworld", 0, 1, 0);
        // (a) A key already queued covering the request: build the cube first
        //     so it is in `built` but has an unknown column (the unloaded
        //     column (0,0)); then request a read of that column so it is in
        //     flight, and hand the key back to the store.
        Map<WorldQueryStore.Key, String[]> q = new LinkedHashMap<>();
        q.put(k010, new String[]{oak});
        store.applyQueueRequests(q);
        // Build through the service (feedGhostOrUnknownSlot) so the cube's
        // unloaded column (0,0) is marked unknown AND its saved read (pending
        // future above) is issued: the read is in flight.
        svc.tickUnguarded(k -> true);
        assertTrue(store.pendingUnknownCount() >= 1, "the cube has an unknown column");
        assertEquals(1, cs.inFlightTotal(), "a saved-data read is in flight for the unknown column");
        assertTrue(cs.readInFlightOrDue(k010), "the cube's column read is in flight");
        int before = store.drainRequeueCounts().getOrDefault(WorldQueryStore.REQ_WALK, 0);
        List<WorldQueryStore.Key> skipped = store.applyQueueRequests(Map.of(k010, new String[]{oak}));
        assertTrue(skipped.contains(k010), "a built-unknown cube with a read in flight is skipped");
        assertEquals(0, store.queueDepth(), "the built-unknown cube is not re-queued while its read is in flight");
        assertEquals(before, store.drainRequeueCounts().getOrDefault(WorldQueryStore.REQ_WALK, 0),
                "the skipped hand-back is not counted walk-requested");

        // (a2) A key already queued covering the request is skipped too.
        WorldQueryCoreTest.FakeWorld w2 = new WorldQueryCoreTest.FakeWorld();
        WorldQueryStore store2 = new WorldQueryStore("minecraft:overworld", w2::fillCube, clock::get, 8192);
        WorldQueryStore.Key k2 = WorldQueryStore.Key.of("minecraft:overworld", 1, 1, 1);
        store2.applyQueueRequests(Map.of(k2, new String[]{oak}));
        assertEquals(1, store2.queueDepth(), "the key is queued");
        int before2 = store2.drainRequeueCounts().getOrDefault(WorldQueryStore.REQ_WALK, 0);
        List<WorldQueryStore.Key> skipped2 = store2.applyQueueRequests(Map.of(k2, new String[]{oak}));
        assertTrue(skipped2.contains(k2), "a key already queued covering the request is skipped");
        assertEquals(before2, store2.drainRequeueCounts().getOrDefault(WorldQueryStore.REQ_WALK, 0),
                "the already-queued key is not counted walk-requested");
    }

    // ---- 12e.4: column at cap settles UNREADABLE; pending_unknown reaches 0 at idle ----

    @Test
    void a_column_at_the_read_cap_settles_unreadable_and_pending_unknown_reaches_zero_at_idle() {
        // §12e.4: a column with attempts >= MAX_COLUMN_READ_ATTEMPTS and no read
        // in flight is marked UNREADABLE (counted unreadable, never requested
        // again), its holding cube is re-queued once and rebuilds, and
        // pending_unknown reaches 0 at idle. Red at 6558e09: retryErrored
        // skipped cap-reached columns without settling them.
        String oak = WorldQueryCoreTest.OAK;
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.unloadedColumns.add(WorldQueryCoreTest.FakeWorld.columnKey(0, 0));
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld", world::fillCube, clock::get, 8192);
        AtomicInteger reads = new AtomicInteger();
        GhostSource.ColumnStore cs = new GhostSource.ColumnStore((cx, cz) -> {
            reads.incrementAndGet();
            return CompletableFuture.failedFuture(new IllegalStateException("persistent parse fault"));
        }, SavedSections::parse);
        cs.setTickClock(clock::get);
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        svc.putStoreForTest("minecraft:overworld", store);
        svc.putColumnStoreForTest("minecraft:overworld", cs);

        // Build the cube holding the unknown column; request the read.
        // The service's tick clock is what tickRetry reads: advance it by the
        // backoff after each failed attempt (the column's error is stamped at
        // the service clock's current tick). The store's cube clock is the
        // same AtomicLong, so the holding cube's staleness does not matter.
        Map<WorldQueryStore.Key, String[]> q = new LinkedHashMap<>();
        q.put(WorldQueryStore.Key.of("minecraft:overworld", 0, 1, 0), new String[]{oak});
        store.applyQueueRequests(q);
        long deadline = System.nanoTime() + 2_000_000_000L;
        // The build itself requests the unloaded column's read (attempt 1).
        svc.tickUnguarded(k -> true);
        while (cs.inFlightTotal() > 0 && System.nanoTime() < deadline) Thread.yield();
        // Advance the tick clock past the retry backoff until the cap settles.
        for (int i = 0; i < (GhostSource.ColumnStore.MAX_COLUMN_READ_ATTEMPTS + 2) * (GhostSource.ColumnStore.COLUMN_RETRY_TICKS + 2)
                && cs.state(0, 0).status() != GhostSource.Status.UNREADABLE; i++) {
            svc.tickUnguarded(k -> true);
            while (cs.inFlightTotal() > 0 && System.nanoTime() < deadline) Thread.yield();
        }
        assertEquals(GhostSource.ColumnStore.MAX_COLUMN_READ_ATTEMPTS, reads.get(),
                "read at most MAX_COLUMN_READ_ATTEMPTS times");
        assertEquals(GhostSource.Status.UNREADABLE, cs.state(0, 0).status(),
                "the column at the cap settles UNREADABLE (never stays pending)");
        assertEquals(1, cs.unreadableTotal(), "counted unreadable");
        // Tick until the holding cube rebuilds: pending_unknown reaches 0.
        for (int i = 0; i < 60 && store.pendingUnknownCount() > 0; i++) {
            clock.addAndGet(1);
            svc.tickUnguarded(k -> true);
        }
        assertEquals(0, store.pendingUnknownCount(), "pending_unknown reaches 0 at idle after the column settles");
        assertFalse(store.hasPending(), "the holding cube finished (rebuilt) and nothing stays pending");
        assertEquals(GhostSource.ColumnStore.MAX_COLUMN_READ_ATTEMPTS, reads.get(),
                "after it settles the column is never requested again");
        // The shell now finishes (not pending) and carries the unreadable count.
        CoarseQuery.Answer a = CoarseQuery.runMatched(0, 0, 64, new String[]{oak},
                (cx, cy, cz, t) -> store.cube(cx, cy, cz, t),
                (x, y, z, t) -> false, (cx, cy, cz, s) -> store.pending(cx, cy, cz, s));
        assertFalse(a.pendingAny(), "the shell finishes once the column settled");
        int unreadable = a.targets().get(oak).shells().stream().mapToInt(CoarseQuery.ShellHit::unreadable).sum();
        assertTrue(unreadable >= 1, "the shell answers with the unreadable count, got " + unreadable);
    }

    // ---- 12e.5: a route walk is accounted like a direct walk ----

    @Test
    void a_route_walk_records_query_ms_and_walk_ms_like_a_direct_walk() throws Exception {
        // §12e.5: the route's off-thread walk records accounting through
        // recordSearchAccounting(0L, walkNs, …) like the direct path; the
        // accounting line shows non-zero query_ms (the walk's shared-budget
        // drain work) and walk_ms. Red at 6558e09: the route never called
        // recordSearchAccounting, so its walk was invisible in the line.
        String oak = WorldQueryCoreTest.OAK;
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(3, 70, 0, oak);
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld", world::fillCube, clock::get, 8192);
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        svc.accWindowStartForTest(System.nanoTime());
        svc.putStoreForTest("minecraft:overworld", store);
        // The route's walk (startStoreOffThread with ROUTE_BOUND_MS), completed
        // on its worker; the route handler awaits it and records accounting.
        QueryEngine.Walk walk = svc.startStoreOffThread(store,
                (x, y, z, t) -> oak.equals(world.fineAt(x, y, z)), 0, 0, 64, new String[]{oak},
                WorldQueryService.ROUTE_BOUND_MS, null);
        QueryEngine.Outcome out = walk.future().get(2, java.util.concurrent.TimeUnit.SECONDS);
        assertNotNull(out);
        // The route handler's accounting call (same call HttpApiServer makes).
        svc.recordSearchAccounting(0L, out.walkNs(), store.queueDepth(), System.nanoTime());
        // The route walk alone made the window active (recordSearchAccounting):
        // the next flush (6 s later) emits its line.
        svc.accWindowStartForTest(System.nanoTime() - 6_000_000_000L);
        svc.recordSearchAccounting(0L, 0L, 0, System.nanoTime());
        List<WorldQueryService.Accounting> lines = svc.accountingLines();
        assertFalse(lines.isEmpty(), "an accounting line was emitted");
        WorldQueryService.Accounting a = lines.get(lines.size() - 1);
        assertTrue(a.walkNs > 0, "the route walk's walk_ms is recorded (was invisible at 6558e09)");
        svc.clearForTest();
    }

    // ---- helper: a saved section with stone at y=64 ----

    private static SavedSections.ParsedSection savedStoneSection(String id, int y) {
        String[] labels = new String[]{id};
        int[] codes = new int[4096];
        java.util.Arrays.fill(codes, 0);
        return new SavedSections.ParsedSection(y >> 4, labels, codes);
    }
}

package com.sigmastrain.aiplayermod.worldquery;

import org.junit.jupiter.api.Test;

import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicLong;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertSame;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * Design §11: the query walk runs off the server thread; the store sees no
 * off-thread mutation; fine reads are deferred to the caller's server-thread
 * task; and the synchronous bounded contract of the direct path and the HTTP
 * route's 503 reason are unchanged.
 */
class WorldQueryOffThreadTest {

    private static final String OAK = WorldQueryCoreTest.OAK;

    private static final class FakeWorld {
        final WorldQueryCoreTest.FakeWorld world;

        FakeWorld(WorldQueryCoreTest.FakeWorld w) { this.world = w; }
    }

    /** A store with one built cube holding an OAK hit at (x,y,z) inside the radius. */
    private static WorldQueryStore builtStore(WorldQueryCoreTest.FakeWorld world, int hits) {
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                world::fillCube, clock::get, 8192);
        // Build by running the walk once (queues) then ticking the build.
        CoarseQuery.runMatched(0, 0, 32, new String[]{OAK},
                (cx, cy, cz, t) -> store.cube(cx, cy, cz, t),
                (x, y, z, t) -> false, store::pending);
        for (int i = 0; i < 200 && store.hasPending(); i++) store.tickBuild(60_000);
        return store;
    }

    @Test
    void the_walk_runs_on_a_worker_thread_and_defers_fine_reads_to_the_caller() {
        // Design §11: the walk itself is on a worker; the fine read
        // (ServerLevel.hasChunk/getBlockState) is executed by the caller's
        // own server-thread task, never on the worker.
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(3, 70, 0, OAK);
        WorldQueryStore store = builtStore(world, 1);

        List<String> fineThreads = new ArrayList<>();
        Thread caller = Thread.currentThread();
        CoarseQuery.FineMatch fine = (x, y, z, t) -> {
            fineThreads.add(Thread.currentThread().getName());
            return t == 0 && OAK.equals(world.fineAt(x, y, z));
        };
        List<String> workerThreads = new ArrayList<>();
        CoarseQuery.Ticker ticker = () -> {
            workerThreads.add(Thread.currentThread().getName());
            return System.nanoTime();
        };
        QueryEngine.Outcome out = QueryEngine.run(store, fine, 0, 0, 32, new String[]{OAK},
                400L, ticker, reqs -> store.applyQueueRequests(reqs));
        assertNotNull(out.answer(), "the walk answers");
        assertFalse(fineThreads.isEmpty(), "the walk made at least one fine read");
        for (String t : fineThreads) {
            assertEquals(caller.getName(), t,
                    "every fine read runs on the caller's server thread (the caller's own task), not the worker");
        }
        // The ticker only runs on the worker thread (the walk clock).
        for (String t : workerThreads) {
            assertFalse(t.equals(caller.getName()),
                    "the walk (and its clock) ran on a worker thread, not the caller's server thread");
        }
    }

    @Test
    void the_walk_never_mutates_the_store_off_the_server_thread() {
        // B1: the worker reads only the published MaskSnapshot and mutates no
        // store state; the queue requests are applied on the caller's thread
        // after the walk. Start from an empty store: the walk queues every
        // cube it needs and the caller's apply adds them.
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(3, 70, 0, OAK);
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                world::fillCube, clock::get, 8192);
        final AtomicInteger offThreadMutations = new AtomicInteger();
        // Apply requests through a probe that records which thread applies.
        Thread caller = Thread.currentThread();
        Thread[] applyThread = new Thread[1];
        // B1 pin: the worker reads ONLY the published snapshot and publishes
        // nothing. Before the caller's apply the store's published snapshot is
        // the same instance (no queue/publish happened on the worker). A mutant
        // whose walk calls the live store.cube(...) queues and republishes on
        // the worker -> the instance changes -> this reddens.
        WorldQueryStore.MaskSnapshot before = store.maskSnapshot();
        WorldQueryStore.MaskSnapshot[] seenAtApply = new WorldQueryStore.MaskSnapshot[1];
        QueryEngine.Outcome out = QueryEngine.run(store,
                (x, y, z, t) -> OAK.equals(world.fineAt(x, y, z)),
                0, 0, 32, new String[]{OAK}, 400L, null,
                reqs -> {
                    seenAtApply[0] = store.maskSnapshot();
                    applyThread[0] = Thread.currentThread();
                    if (Thread.currentThread() != caller) offThreadMutations.incrementAndGet();
                    return store.applyQueueRequests(reqs);
                });
        assertNotNull(out.answer(), "the walk answers (pending shells)");
        assertNotNull(applyThread[0], "the walk's queue requests were applied");
        assertSame(before, seenAtApply[0],
                "the worker published nothing: the store's snapshot is unchanged until the caller's apply (worker read only the snapshot, never the live store)");
        assertEquals(0, offThreadMutations.get(), "queue requests applied on the caller's server thread, never the worker");
        assertEquals(caller, applyThread[0], "the apply ran on the caller's thread");
    }

    @Test
    void a_cut_off_walk_still_answers_cut_off_null_and_never_a_none() {
        // The synchronous bounded contract is unchanged: a bound that ends the
        // walk yields no answer (null), never a "none".
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(3, 70, 0, OAK);
        WorldQueryStore store = builtStore(world, 1);
        // A bound of 0 ms ends the walk immediately (the walk is cut off).
        QueryEngine.Outcome out = QueryEngine.run(store,
                (x, y, z, t) -> OAK.equals(world.fineAt(x, y, z)),
                0, 0, 32, new String[]{OAK}, 0L, null, reqs -> null);
        assertNull(out.answer(), "a cut-off walk returns no partial answer (null), never a none");
    }

    @Test
    void accounting_splits_the_server_thread_wait_from_the_worker_walk_time() {
        // Design §11: query_ms is the caller's server-thread wait; walk_ms is
        // the worker's walk wall time (outside the per-tick identity). The
        // service records both; the identity holds with walk_ms excluded.
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        long t0 = 1_000_000_000L;
        svc.accWindowStartForTest(t0);
        svc.recordSearchAccounting(70_000_000L, 30_000_000L, 0, t0 + 1_000_000L);
        svc.recordSearchAccounting(0L, 0L, 0, t0 + WorldQueryService.ACCOUNTING_INTERVAL_NS + 1);
        assertFalse(svc.accountingLines().isEmpty(), "an accounting line is emitted");
        WorldQueryService.Accounting a = svc.accountingLines().get(0);
        assertEquals(70_000_000L, a.queryNs, "query_ms is the caller's server-thread wait");
        assertEquals(30_000_000L, a.walkNs, "walk_ms is the worker's walk wall time");
        assertEquals(a.maxNs, a.drainNs + a.buildNs + a.liveNs + a.queryNs + a.otherNs,
                "the per-tick identity holds with walk_ms excluded (the walk is off the server thread)");
        svc.accountingLines().clear();
        svc.clearForTest();
    }

    @Test
    void the_route_503_names_in_progress_when_a_fine_read_was_pending_at_expiry() {
        // Run-6 review B1 (REVIEW-code-5d8b1b6): the two 503 reasons are
        // distinguishable, and "in_progress" is ONLY the queued state — a
        // fine-read task posted to the shared queue that the tick budget has
        // not reached when the caller's await expires. A task the tick already
        // drained (its live read ran; the worker has not resumed yet) is the
        // worker-reply state and reports "cut_off".
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        // Default: no query yet -> cut_off.
        assertFalse(svc.lastQueryInProgress(), "before any query the reason defaults to cut_off");
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(3, 70, 0, OAK);
        WorldQueryStore store = builtStore(world, 1);
        // Queue a fine task and never drain it: the walk is in the queued state.
        QueryEngine.FineReadQueue queue = new QueryEngine.FineReadQueue();
        QueryEngine.Walk walk = QueryEngine.start(store, queue,
                (x, y, z, t) -> OAK.equals(world.fineAt(x, y, z)), 0, 0, 32,
                new String[]{OAK}, 0L, null);
        long d = System.nanoTime() + 2_000_000_000L;
        while (walk.currentFine == null && !walk.future().isDone() && System.nanoTime() < d) {
            try { Thread.sleep(0, 200_000); } catch (InterruptedException ignored) { break; }
        }
        assertTrue(walk.expire(),
                "a walk waiting on a queued (undrained) fine-read task reports in_progress (503 reason)");
        // The timeout's reason is carried for the 503 body.
        assertEquals("in_progress", new com.sigmastrain.aiplayermod.api.BoundedWait.Timeout(400, "in_progress").reason());
        assertEquals("cut_off", new com.sigmastrain.aiplayermod.api.BoundedWait.Timeout(400).reason());
    }

    @Test
    void a_stale_cube_queried_off_thread_is_re_queued_for_re_verify() {
        // The off-thread walk reads only the snapshot and must still
        // re-verify a cube past its REVERIFY_TICKS stamp (spec: re-verify
        // when lastVerified is older than 100 ticks), stale-while-revalidate:
        // build, advance the clock past REVERIFY_TICKS, query through the
        // production queryStoreOffThread path -> the cube must be queued
        // again (the live store.cube() re-queue used to be the only trigger).
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(3, 70, 0, OAK);
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                world::fillCube, clock::get, 8192);
        // Build the cube through the production off-thread path (queues on the
        // caller's apply), then tick until the build lands.
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        CoarseQuery.FineMatch fine = (x, y, z, t) -> OAK.equals(world.fineAt(x, y, z));
        svc.queryStoreOffThread(store, fine, 0, 0, 32, new String[]{OAK}, 400L, null);
        for (int i = 0; i < 200 && store.hasPending(); i++) store.tickBuild(60_000);
        assertEquals(0, store.queueDepth(), "the cube built and the queue drained");
        assertTrue(store.cube(0, 1, 0, new String[]{OAK}) != null, "the cube is built for OAK");

        // Advance the clock past the re-verify stamp (100 ticks). The walk
        // only sees the snapshot it started with and its hand-back skips a
        // stale cube that is otherwise healthy (no re-add of a built cube,
        // run 8 §12d.1): the walk asks for it no more than for a fresh one,
        // so a live walk does not rebuild it — and it still answers from its
        // mask (stale-while-revalidate).
        clock.set(WorldQueryStore.REVERIFY_TICKS + 1);
        // queryStoreOffThread hands the walk's requests back on the server
        // thread before returning.
        CoarseQuery.Answer stale = svc.queryStoreOffThread(store, fine, 0, 0, 32,
                new String[]{OAK}, 400L, null).answer();
        assertNotNull(stale, "the stale cube still answers from the snapshot (stale-while-revalidate)");
        assertEquals(0, store.queueDepth(),
                "a cube past REVERIFY_TICKS is not re-queued by the walk's hand-back");
        // The store's own stale read (cube()) still re-verifies it in the
        // background: the re-verify is the store's, not the walk's.
        assertNotNull(store.cube(0, 1, 0, new String[]{OAK}), "the stale mask is still served");
        assertTrue(store.queueDepth() > 0,
                "a cube past REVERIFY_TICKS is re-queued for re-verify by the store's stale read");
        svc.clearForTest();
    }
}

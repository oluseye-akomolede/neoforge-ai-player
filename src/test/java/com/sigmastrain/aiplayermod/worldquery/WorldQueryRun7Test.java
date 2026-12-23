package com.sigmastrain.aiplayermod.worldquery;

import org.junit.jupiter.api.Test;

import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicLong;
import java.util.concurrent.atomic.AtomicReference;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * Run 7 (row qitem-20261223145213-cb1fe5c7c111f608): the store's live maps
 * have one owner thread. Failing-first tests for tasks 7.2-7.4: a dirty event
 * from a foreign thread must never touch the store (the access-ordered
 * {@code built} map is read by the server thread's {@code publish()}), and the
 * fine-read drain must be counted in {@code query_ms} on every tick.
 */
class WorldQueryRun7Test {

    private static final String OAK = WorldQueryCoreTest.OAK;
    private static final String DIM = "minecraft:overworld";

    private static WorldQueryStore builtStore(WorldQueryCoreTest.FakeWorld world) {
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore(DIM, world::fillCube, clock::get, 8192);
        CoarseQuery.runMatched(0, 0, 32, new String[]{OAK},
                (cx, cy, cz, t) -> store.cube(cx, cy, cz, t),
                (x, y, z, t) -> false, store::pending);
        for (int i = 0; i < 200 && store.hasPending(); i++) store.tickBuild(60_000);
        return store;
    }

    /** Tick (draining the fine queue) until {@code done} or the 5 s deadline; a walk radius 32 needs ~700 fine reads. */
    private static void tickUntil(WorldQueryService svc, int max, java.util.function.BooleanSupplier done) {
        long deadline = System.nanoTime() + 5_000_000_000L;
        for (int i = 0; i < max && !done.getAsBoolean() && System.nanoTime() < deadline; i++) {
            svc.tickUnguarded(k -> true);
            // Give the walk worker a moment to post its next fine read (the
            // tick drained the previous one); a tight loop of ticks runs before
            // the worker is scheduled and never drains anything.
            if (!done.getAsBoolean()) {
                try { Thread.sleep(0, 200_000); } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                    break;
                }
            }
        }
    }

    @Test
    void dirty_events_from_a_foreign_thread_never_touch_the_store_and_the_tick_builds_and_answers() throws Exception {
        // Run-7 root cause: BlockEvent.BreakEvent fires on region-engine-worker;
        // markDirty did built.get(k) on the access-ordered map while the server
        // thread iterated built.entrySet() in publish() -> 349 CME. Failing at
        // dc2e790 with a CME on the foreign thread; now the foreign thread only
        // enqueues and the tick applies the event on the server thread.
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(3, 70, 0, OAK);
        WorldQueryStore store = builtStore(world);
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        // A second target queued for the cube at origin: the tick rebuilds it
        // and publishes (iterating built.entrySet) while the foreign thread is
        // firing block-change events for the same cube. (The owner-thread fix
        // is covered by the markDirty-during-publish test; this one covers the
        // event path from a foreign thread.)
        store.cube(0, 1, 0, new String[]{OAK, "minecraft:stone"});
        svc.putStoreForTest(DIM, store);
        AtomicBoolean stop = new AtomicBoolean();
        AtomicReference<Throwable> foreignError = new AtomicReference<>();
        AtomicLong foreignEvents = new AtomicLong();
        CountDownLatch first = new CountDownLatch(1);
        Thread foreign = new Thread(() -> {
            try {
                while (!stop.get()) {
                    svc.onBlockChange(DIM, 3, 70, 0);
                    foreignEvents.incrementAndGet();
                    first.countDown();
                    // Pace the producer: the main loop only drains the event
                    // queue every 20 iterations, so an unpaced loop fills the
                    // heap with events before the drain runs.
                    if ((foreignEvents.get() & 255) == 0) Thread.sleep(0, 200_000);
                }
            } catch (Throwable t) {
                foreignError.set(t);
            }
        }, "region-engine-worker");
        foreign.start();
        assertTrue(first.await(2, TimeUnit.SECONDS), "foreign thread ran");
        int built = 0;
        for (int i = 0; i < 2_000; i++) {
            if (store.hasPending() || store.hasInProgress()) {
                built += store.tickBuild(60_000);
            } else {
                // Drain the event queue the foreign thread feeds on this
                // (server) thread every few publishes (the tick drain path).
                if (i % 4 == 0) svc.tickUnguarded(k -> true);
                store.publish();
            }
        }
        stop.set(true);
        foreign.join(5_000);
        assertFalse(foreign.isAlive(), "foreign thread finished");
        assertTrue(foreignEvents.get() > 0, "the foreign thread fired dirty events");
        assertNull(foreignError.get(), "a dirty event from a foreign thread must not throw: " + foreignError.get());
        assertTrue(built >= 1, "the cube rebuilt its second target during the foreign events");
        assertFalse(store.hasPending() || store.hasInProgress(), "the cube rebuilt after the dirty events");
        // The tick applies every queued event (marking the cube dirty) on the
        // server thread; drain and rebuild the dirty cube before the walk so the
        // snapshot the walk reads is settled (not pending).
        // The drained events left the cube dirty (unanswerable until a walk
        // asks for it): the direct-path loop issues a walk, the tick rebuilds
        // what the previous pass queued, and the next pass answers the
        // settled snapshot. queryDirect is the production wiring (the walk is
        // registered, so the tick applies its queue requests).
        CoarseQuery.TargetResult tr = null;
        long deadline = System.nanoTime() + 10_000_000_000L;
        for (int pass = 0; pass < 40 && System.nanoTime() < deadline && tr == null; pass++) {
            WorldQueryService.DirectQuery dq = svc.queryDirect(store,
                    (x, y, z, t) -> OAK.equals(world.fineAt(x, y, z)), 0, 0, 32, new String[]{OAK});
            tickUntil(svc, 20_000, () -> dq.isDone());
            for (int i = 0; i < 500 && (store.hasPending() || store.hasInProgress()); i++) {
                svc.tickUnguarded(k -> true);
                store.tickBuild(60_000);
            }
            CoarseQuery.Answer answer = dq.answer();
            if (answer != null) {
                CoarseQuery.TargetResult r = answer.targets().get(OAK);
                if (r != null && r.nearest() != null) tr = r;
            }
        }
        assertNotNull(tr, "nearest oak hit after the foreign dirty events");
        assertEquals(3, tr.nearest().x(), "the oak at (3,70,0) is the nearest hit");
        svc.clearForTest();
    }

    @Test
    void a_mark_dirty_on_another_thread_during_publish_does_not_throw_a_cme() throws Exception {
        // Run 7 lead hint + wq8.log traces (markDirty at WorldQueryStore:183
        // called from onBlockBreak on region-engine-worker -> publish at :503
        // CME): with the access-ordered built map, markDirty's built.get on a
        // non-tail entry moves it to the tail while the server thread iterates
        // built.entrySet() in publish(). With the insertion-ordered map no
        // built.get is structural, so a concurrent markDirty is a field write
        // only and publish() never sees a concurrent modification.
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(3, 70, 0, OAK);
        WorldQueryStore store = builtStore(world);
        // Built cubes at (1..4, 1, 0) so an entry other than the tail is hit.
        for (int cx = 1; cx <= 4; cx++) {
            store.cube(cx, 1, 0, new String[]{OAK});
        }
        for (int i = 0; i < 200 && store.hasPending(); i++) store.tickBuild(60_000);
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        AtomicBoolean stop = new AtomicBoolean();
        AtomicReference<Throwable> foreignError = new AtomicReference<>();
        AtomicLong events = new AtomicLong();
        Thread foreign = new Thread(() -> {
            try {
                while (!stop.get()) {
                    // marks the cube at (0..3, 64..79, 0..3) dirty and re-publishes
                    store.markDirty(3, 70, 0);
                    events.incrementAndGet();
                }
            } catch (Throwable t) {
                foreignError.set(t);
            }
        }, "region-engine-worker");
        foreign.start();
        Throwable serverError = null;
        long deadline = System.nanoTime() + 1_500_000_000L;
        int publishes = 0;
        try {
            while (System.nanoTime() < deadline) {
                store.publish();
                publishes++;
            }
        } catch (Throwable t) {
            serverError = t;
        }
        stop.set(true);
        foreign.join(5_000);
        assertTrue(events.get() > 0, "foreign markDirty ran");
        assertNull(foreignError.get(), "foreign markDirty threw: " + foreignError.get());
        assertNull(serverError, "publish threw while another thread marked a cube dirty: " + serverError);
        assertTrue(publishes > 0, "publish ran");
        // The test's own foreign markDirty is direct, not queued through the
        // service: drop any event the service polled so later tests start clean.
        for (int i = 0; i < 50 && store.pendingUnknownCount() > 0; i++) {
            svc.tickUnguarded(k -> true);
        }
        svc.clearForTest();
    }

    @Test
    void a_dirty_block_event_is_not_applied_until_the_tick_drains_it() {
        // Task 7.2: onBlockChange only enqueues; the store's cube is marked
        // dirty by the tick drain, not on the calling (event) thread. Failing at
        // dc2e790: markDirty ran synchronously and the cube was already dirty
        // (re-queued) before any tick ran.
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(3, 70, 0, OAK);
        WorldQueryStore store = builtStore(world);
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        svc.putStoreForTest(DIM, store);
        svc.onBlockChange(DIM, 3, 70, 0);
        assertEquals(0, store.pendingUnknownCount(),
                "the event is only queued: no store state changed before the tick drain");
        svc.tickUnguarded(k -> true);
        assertTrue(store.pendingUnknownCount() >= 1,
                "the tick drain applied the dirty marker: the cube is marked dirty for rebuild");
        svc.clearForTest();
    }

    @Test
    void a_level_unload_drops_the_store_on_the_next_tick_not_on_the_event_thread() {
        // Task 7.2: onLevelUnload defers the store removal/clear to the tick.
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(3, 70, 0, OAK);
        WorldQueryStore store = builtStore(world);
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        svc.putStoreForTest(DIM, store);
        svc.onLevelUnload(DIM);
        // Before the tick the store is untouched: it is still registered and
        // the built cube is still answerable.
        assertNotNull(store.cube(0, 1, 0, new String[]{OAK}), "the store is still intact before the tick drains the unload");
        svc.tickUnguarded(k -> true);
        assertNull(store.cube(0, 1, 0, new String[]{OAK}),
                "the tick removed and cleared the dropped store on the server thread");
        svc.clearForTest();
    }

    @Test
    void the_fine_read_drain_is_counted_in_query_ms_on_a_normal_tick_with_no_cubes_built() throws Exception {
        // Task 7.3/7.4, reviewer round 2: a tick with fineNs > 0 and no cubes
        // built counts as active (the fineNs > 0 branch) and the fine drain is
        // added to query_ms. Failing at dc2e790: recordTickAccounting only
        // counted ticks with cubesBuiltDelta > 0 || columnsReadDelta > 0 and
        // never added the fine drain to query_ms, so query_ms stayed 0.
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        svc.accountingLines().clear();
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(3, 70, 0, OAK);
        WorldQueryStore store = builtStore(world);
        svc.putStoreForTest(DIM, store);
        // Arm the 5 s window to roll over on the next accounting call, so the
        // line covers exactly the ticks below (the fine drain ticks build nothing).
        long rollover = System.nanoTime() + WorldQueryService.ACCOUNTING_INTERVAL_NS + 1_000_000L;
        QueryEngine.Walk walk = QueryEngine.start(store, svc.fineQueueForTest(),
                (x, y, z, t) -> OAK.equals(world.fineAt(x, y, z)), 0, 0, 32, new String[]{OAK},
                0L, null);
        tickUntil(svc, 20_000, () -> walk.future().isDone());
        assertTrue(walk.future().isDone(), "the walk answered");
        assertEquals(3, walk.future().join().answer().targets().get(OAK).nearest().x(), "the oak at (3,70,0)");
        // The walk has answered; the fine-read drain ticks in this window built
        // nothing. Roll the window over with an idle tick at the future time via
        // the 5-arg accounting hook (zero cubes, zero columns, zero fine time).
        svc.recordTickAccounting(0L, 0, 0, 0, 0L, 0L, 0L, 0L, rollover);
        List<WorldQueryService.Accounting> lines = new ArrayList<>(svc.accountingLines());
        assertFalse(lines.isEmpty(), "a tick with a fine-read drain (fineNs > 0) emits an active accounting line");
        WorldQueryService.Accounting a = lines.get(0);
        assertTrue(a.activeTicks >= 1, "the fine-read drain tick counts as an active tick");
        assertTrue(a.queryNs > 0L, "the fine-read drain time is added to query_ms (mutant: 0)");
        assertEquals(0, a.cubesBuilt, "no cubes were built in the window");
        assertTrue(a.otherNs >= 0L, "other = elapsed - fine - drain - build >= 0");
        svc.accountingLines().clear();
        svc.clearForTest();
    }
}

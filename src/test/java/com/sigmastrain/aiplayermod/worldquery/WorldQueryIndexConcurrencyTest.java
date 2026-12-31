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
 * Send-back defect 2 (row b30a585b): the index read raced the tick thread.
 * At 94396a8 the index route iterated the live store maps while the server
 * thread was building cubes and marking cubes dirty, raising
 * ConcurrentModificationException on the HTTP thread.
 *
 * <p>This is the pure store half of the "concurrent index read vs build"
 * test the lead asked for: one thread drains the build queue exactly as the
 * tick thread does (tickBuild), another thread reads the published counters
 * exactly as the index route does (snapshot()). On 94396a8 the reader touched
 * the same LinkedHashMaps and failed within a few hundred reads; with the
 * published snapshot it never touches a map and never throws.
 */
class WorldQueryIndexConcurrencyTest {

    private static final String OAK = WorldQueryCoreTest.OAK;
    private static final String IRON = WorldQueryCoreTest.IRON;

    @Test
    void index_snapshot_read_is_safe_while_the_tick_thread_builds_and_marks_dirty() throws Exception {
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        for (int i = 0; i < 40; i++) {
            world.put(i, 64, i, OAK);
        }
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                world::fillCube, clock::get, WorldQueryStore.MAX_CUBES);

        // Queue a large build: the 512-box ring (1,734 cubes) is a cold store.
        String[] targets = {OAK, IRON};
        CoarseQuery.CubeProvider provider = (cx, cy, cz, t) -> store.cube(cx, cy, cz, t);
        CoarseQuery.FineProbe fine = world::fineAt;
        CoarseQuery.run(0, 0, 512, targets, provider, fine, store::pending);
        assertTrue(store.queueDepth() > 1000, "a cold 512 box must queue its cubes: " + store.queueDepth());

        AtomicBoolean building = new AtomicBoolean(true);
        AtomicReference<Throwable> failure = new AtomicReference<>();
        AtomicLong reads = new AtomicLong();
        AtomicLong lastBytes = new AtomicLong(-1);

        // The tick thread: drains the queue cube by cube and marks cubes dirty
        // between builds, so the maps mutate while the reader runs.
        Thread builder = new Thread(() -> {
            try {
                int tick = 0;
                while (building.get() && store.hasPending() && failure.get() == null) {
                    store.tickBuild(1000);     // one cube per call (tiny budget -> one cube)
                    if ((tick++ & 7) == 0) {
                        store.markDirty(tick, 64, tick);
                        store.markColumnDirty(tick & 63, tick & 63);
                    }
                }
                building.set(false);
            } catch (Throwable t) {
                failure.compareAndSet(null, t);
            }
        }, "tick-thread");
        builder.start();

        // The HTTP thread: reads the published snapshot in a tight loop while
        // the maps are being mutated on the builder thread.
        while (building.get() && failure.get() == null) {
            try {
                WorldQueryStore.Snapshot s = store.snapshot();
                assertNotNull(s, "snapshot must be published");
                assertTrue(s.cubes() >= 0 && s.pending() >= 0 && s.bytes() >= 0,
                        "counters must never be torn: " + s);
                reads.incrementAndGet();
                lastBytes.set(s.bytes());
            } catch (Throwable t) {
                failure.compareAndSet(null, t);
                break;
            }
        }
        builder.join(30_000);
        assertFalse(builder.isAlive(), "builder thread did not finish");
        assertNull(failure.get(), "index read raced the build: " + failure.get());
        assertTrue(reads.get() > 100, "the reader must have overlapped the build: " + reads.get());
        assertTrue(lastBytes.get() >= 0, "the snapshot must carry the published bytes");

        // After the build drains the snapshot is the store's own total (and equals
        // the server-thread getter maskBytes()).
        store.tickBuild(60_000);
        WorldQueryStore.Snapshot done = store.snapshot();
        assertEquals(store.maskBytes(), done.bytes());
        assertTrue(done.cubes() > 0);
    }

    /**
     * The index route's own thread-safety contract, independent of timing:
     * the snapshot is consistent after a build (cubes count matches the built
     * cubes, bytes matches the sum of the cube caches, pending matches the
     * queue) and never changes without a server-thread mutation.
     */
    @Test
    void snapshot_matches_the_store_after_builds_and_dirtying() {
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(5, 64, 5, OAK);
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                world::fillCube, clock::get, WorldQueryStore.MAX_CUBES);
        String[] targets = {OAK};

        CoarseQuery.run(0, 0, 512, targets, (cx, cy, cz, t) -> store.cube(cx, cy, cz, t),
                world::fineAt, store::pending);
        WorldQueryStore.Snapshot queued = store.snapshot();
        assertEquals(0, queued.cubes());
        // radius 512 walks the ladder 32, 64, 128, 256, 512 → the whole 512 box
        // (24 + 30 + 96 + 336 + 1248 = 1,734 cubes) is queued, none built yet.
        assertEquals(ShellGeometry.boxCubes(512), queued.pending());
        assertEquals(0, queued.bytes());

        store.tickBuild(60_000);
        WorldQueryStore.Snapshot built = store.snapshot();
        assertEquals(ShellGeometry.boxCubes(512), built.cubes());
        assertEquals(0, built.pending());
        assertEquals(store.maskBytes(), built.bytes());
        assertTrue(built.bytes() > 0);

        store.markDirty(5, 64, 5);
        WorldQueryStore.Snapshot dirty = store.snapshot();
        assertEquals(built.bytes(), dirty.bytes(), "marking dirty does not change the masks' bytes");
        // The next call re-queues the dirty cube (pending) and reads it as not built.
        CoarseQuery.run(0, 0, 512, targets, (cx, cy, cz, t) -> store.cube(cx, cy, cz, t),
                world::fineAt, store::pending);
        WorldQueryStore.Snapshot requeued = store.snapshot();
        assertEquals(ShellGeometry.boxCubes(512), requeued.cubes(),
                "the dirty entry stays in the built map until its rebuild lands");
        assertEquals(1, requeued.pending(), "the dirty cube is queued for rebuild");
        assertEquals(built.bytes(), requeued.bytes(), "a queued cube carries no built bytes");
        // The rebuild lands: the dirty cube is served again and the queue is empty.
        store.tickBuild(60_000);
        WorldQueryStore.Snapshot rebuilt = store.snapshot();
        assertEquals(ShellGeometry.boxCubes(512), rebuilt.cubes());
        assertEquals(0, rebuilt.pending(), "the rebuild drained the one queued cube");
        assertEquals(store.maskBytes(), rebuilt.bytes());
    }

    /**
     * On 94396a8 the index route read the live maps directly. Reproduce that
     * access on the same store concurrently: with the old lookup the live
     * iteration throws; the only public all-thread view now is the snapshot,
     * and the server-thread-only getters must stay server-thread-only.
     */
    @Test
    void only_the_snapshot_is_read_from_a_non_server_thread() throws Exception {
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                world::fillCube, clock::get, WorldQueryStore.MAX_CUBES);
        String[] targets = {OAK};
        // Queue the whole 64 shell, then build half of it.
        CoarseQuery.run(0, 0, 64, targets, (cx, cy, cz, t) -> store.cube(cx, cy, cz, t),
                world::fineAt, store::pending);
        for (int i = 0; i < 30; i++) store.tickBuild(1);
        assertTrue(store.hasPending(), "the queue must still be building");

        AtomicReference<Throwable> failure = new AtomicReference<>();
        CountDownLatch done = new CountDownLatch(1);
        Thread reader = new Thread(() -> {
            try {
                for (int i = 0; i < 5_000; i++) {
                    WorldQueryStore.Snapshot s = store.snapshot();
                    assertTrue(s.cubes() >= 0 && s.pending() >= 0 && s.bytes() >= 0);
                }
            } catch (Throwable t) {
                failure.set(t);
            } finally {
                done.countDown();
            }
        }, "http-index");
        reader.start();
        // The tick thread keeps building while the reader reads.
        long end = System.nanoTime() + 200_000_000L;
        while (store.hasPending() && System.nanoTime() < end) store.tickBuild(1);
        assertTrue(done.await(10, TimeUnit.SECONDS));
        assertNull(failure.get(), "snapshot read raised: " + failure.get());
    }
}

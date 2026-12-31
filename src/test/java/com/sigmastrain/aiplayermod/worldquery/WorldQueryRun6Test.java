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
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * Run 6 (row qitem-20261223120036-86b3e197b6a8d73b): the server thread never
 * waits on a query. Failing-first tests for tasks 6.2-6.6 and the mutants in
 * 6.6: walking on the caller's server thread, an unbudgeted fine-read drain,
 * or an unsliced drain/rebuild all redden these.
 */
class WorldQueryRun6Test {

    private static final String OAK = WorldQueryCoreTest.OAK;

    private static WorldQueryStore builtStore(WorldQueryCoreTest.FakeWorld world) {
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                world::fillCube, clock::get, 8192);
        // Run 13d: radius 32 now walks only the 32 shell (the origin column);
        // a 512 walk builds the whole 3x3-column box the budget test ages.
        CoarseQuery.runMatched(0, 0, 512, new String[]{OAK},
                (cx, cy, cz, t) -> store.cube(cx, cy, cz, t),
                (x, y, z, t) -> false, store::pending);
        for (int i = 0; i < 200 && store.hasPending(); i++) store.tickBuild(60_000);
        return store;
    }

    private static void tick(WorldQueryService svc) {
        svc.tickUnguarded(k -> true);
    }

    @Test
    void the_direct_call_returns_without_waiting_and_answers_on_a_later_tick() {
        // Task 6.2/6.3, design §12b: the direct path issues and returns; the
        // answer is read on a later tick after the tick hook drained the fine
        // read; pending → null (the caller keeps its scan fallback).
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(3, 70, 0, OAK);
        WorldQueryStore store = builtStore(world);
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        long t0 = System.nanoTime();
        WorldQueryService.DirectQuery dq = svc.queryDirect(store,
                (x, y, z, t) -> OAK.equals(world.fineAt(x, y, z)), 0, 0, 32, new String[]{OAK});
        long dt = System.nanoTime() - t0;
        assertTrue(dt < 50_000_000L, "no in-tick wait: the direct call returns at once");
        assertFalse(dq.isDone(), "the direct call returns before the walk has finished");
        assertNull(dq.answer(), "pending → null (the caller keeps its scan fallback)");
        // A later tick drains the fine read on the tick (the server thread).
        CoarseQuery.Answer answer = null;
        long deadline = System.nanoTime() + 2_000_000_000L;
        while (answer == null && System.nanoTime() < deadline) {
            tick(svc);
            answer = dq.answer();
            if (answer == null) try { Thread.sleep(0, 200_000); } catch (InterruptedException ie) { Thread.currentThread().interrupt(); break; }
        }
        assertNotNull(answer, "the answer is read on a later tick after the tick drained the fine read");
        assertNotNull(answer.targets().get(OAK).nearest(), "the OAK hit is answered");
        svc.clearForTest();
    }

    @Test
    void during_concurrent_searches_server_thread_query_time_stays_within_the_budget() {
        // Task 6.5/6.6, design §12b: N walks each with a fine read; ONE shared
        // per-tick budget (2 ms) drains what fits, so per-tick server-thread
        // query time stays near the budget and the walks resume across ticks.
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(3, 70, 0, OAK);
        world.put(5, 70, 0, OAK);
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        List<WorldQueryService.DirectQuery> walks = new ArrayList<>();
        // Run 8 §12d.1: a walk no longer re-added built cubes on every tick, so
        // the queues it used to churn for hours are gone. Pose the queues the
        // budget test needs: the 6 stores' built cubes are past their re-verify
        // stamp (stale-while-revalidate: the mask still answers, and the walk
        // asks to rebuild it on the tick), so each tick has build work to slice.
        List<WorldQueryStore> stores = new ArrayList<>();
        for (int i = 0; i < 6; i++) {
            WorldQueryStore store = builtStore(world);
            for (int cx = -1; cx <= 1; cx++) for (int cz = -1; cz <= 1; cz++) for (int cy = 0; cy < ShellGeometry.Y_CUBES; cy++) {
                store.ageBuiltForTest(cx, cy, cz);
            }
            svc.putStoreForTest("minecraft:overworld", store);
            stores.add(store);
        }
        // Run 8 §12d.3: a direct walk carries DIRECT_BOUND_MS (50 ms), so all
        // walks start together right before the tick loop — building the next
        // store between starts would spend the first walk's bound before the
        // server thread ever ticked.
        for (WorldQueryStore store : stores) {
            walks.add(svc.queryDirect(store, (x, y, z, t) -> {
                // Run 8 §12d.2: a fine read is a batch of up to 512 positions in one 8³ cell,
                // drained under the shared 2 ms/tick budget; ~2 µs of CPU per position (a busy
                // spin: parkNanos sleeps ~1 ms here) makes the batch slice over several ticks
                // while all six walks still answer inside DIRECT_BOUND_MS (50 ms).
                long spinUntil = System.nanoTime() + 2_000L;
                while (System.nanoTime() < spinUntil) { /* read cost */ }
                return OAK.equals(world.fineAt(x, y, z));
            }, 0, 0, 32, new String[]{OAK}));
        }
        long maxTickNs = 0;
        int ticksWithWork = 0;
        int answered = 0;
        long loopDeadline = System.nanoTime() + 60_000_000_000L;
        for (int i = 0; i < 20_000 && answered < walks.size() && System.nanoTime() < loopDeadline; i++) {
            long t0 = System.nanoTime();
            tick(svc);
            long dt = System.nanoTime() - t0;
            if (dt > maxTickNs) maxTickNs = dt;
            if (dt > 1_000_000L) ticksWithWork++;
            answered = 0;
            for (var w : walks) if (w.isDone() && w.answer() != null) answered++;
            if (answered < walks.size()) try { Thread.sleep(0, 200_000); } catch (InterruptedException ie) { Thread.currentThread().interrupt(); break; }
        }
        assertEquals(walks.size(), answered, "later ticks resume and answer every walk");
        assertTrue(ticksWithWork >= 2,
                "the fine reads are sliced across ticks, not all drained in one tick (ticks with work: " + ticksWithWork + ")");
        // One 4 ms fine read never runs inside one tick slice; a tick that does
        // work stays bounded by the budget plus that task.
        assertTrue(maxTickNs < 30_000_000L,
                "a tick's server-thread query time stays bounded by the budget (max " + maxTickNs / 1_000_000 + " ms)");
        svc.clearForTest();
    }

    @Test
    void absent_extent_answers_none_once_settled_and_never_generated_is_not_pending() {
        // Task 6.1/6.5: built cubes with no hit answer nearest null; a finished
        // never-generated column is marked and not left pending, counted
        // never_generated.
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(3, 70, 0, OAK);
        // A column in another cube that is never generated (unloaded).
        world.unloadedColumns.add(WorldQueryCoreTest.FakeWorld.columnKey(4, 4));
        AtomicLong clock = new AtomicLong();
        AtomicInteger neverGen = new AtomicInteger();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                cube -> {
                    world.fillCube(cube);
                    // The ghost decision writes the column's load state into the
                    // cube first (fillCube only feeds sections, which do not
                    // mark an unloaded column unknown). Then an ABSENT saved
                    // read settles it: never-generated, not pending, counted.
                    int cx = cube.cx(), cz = cube.cz();
                    for (int col = 0; col < 16; col++) {
                        int chX = cx * 4 + (col & 3), chZ = cz * 4 + (col >> 2);
                        if (!world.unloadedColumns.contains(WorldQueryCoreTest.FakeWorld.columnKey(chX, chZ))) continue;
                        cube.markUnknownColumn(col, 0, 0);
                        cube.markNeverGenerated(col, 0, 0);
                        neverGen.incrementAndGet();
                    }
                }, clock::get, 8192);
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        svc.putStoreForTest("minecraft:overworld", store);
        // Pre-build every cube of the whole absent extent (the ladder walks out
        // to shell 512: x,z in [-512, 512] -> 17 x 17 horizontal cubes x 6
        // vertical) so the coarse scan sees settled cubes (built, never-
        // generated columns counted as empty) and answers none without
        // waiting on a build. Every column not loaded is marked never-
        // generated by the builder, so no shell is left pending.
        for (int cx = -8; cx <= 8; cx++) for (int cz = -8; cz <= 8; cz++) for (int cy = 0; cy < ShellGeometry.Y_CUBES; cy++) {
            store.cube(cx, cy, cz, new String[]{"minecraft:iron_ore"});
        }
        for (int i = 0; i < 200_000 && store.hasPending(); i++) store.tickBuild(60_000);
        // Issue a walk for IRON over an extent with no IRON hit.
        WorldQueryService.DirectQuery dq = svc.queryDirect(store,
                (x, y, z, t) -> false, 0, 0, 32, new String[]{"minecraft:iron_ore"});
        CoarseQuery.Answer answer = null;
        long deadline2 = System.nanoTime() + 2_000_000_000L;
        while (answer == null && System.nanoTime() < deadline2) {
            tick(svc);
            answer = dq.answer();
            if (answer == null) try { Thread.sleep(0, 200_000); } catch (InterruptedException ie) { Thread.currentThread().interrupt(); break; }
        }
        assertNotNull(answer, "the absent extent settles and answers");
        CoarseQuery.TargetResult tr = answer.targets().get("minecraft:iron_ore");
        assertNotNull(tr, "the target is answered");
        assertNull(tr.nearest(), "absent target answers nearest null");
        for (CoarseQuery.ShellHit sh : tr.shells()) {
            assertFalse(sh.pending(), "a settled shell is not pending");
        }
        assertTrue(neverGen.get() > 0, "the finished never-generated column was marked");
        svc.clearForTest();
    }

    @Test
    void the_drain_rebuild_slice_resumes_across_ticks() {
        // Task 6.5: a landed column pass does not rebuild every cube in one
        // tick: the slice stops on the budget and resumes from the cursor.
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(3, 70, 0, OAK);
        AtomicLong clock = new AtomicLong();
        // A builder marks the unloaded columns it could not read unknown (the
        // production builder does the same; FakeWorld.fillCube only feeds
        // sections), so the pass touches the cubes.
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                cube -> {
                    world.fillCube(cube);
                    int bx = cube.cx() * 4, bz = cube.cz() * 4;
                    for (int col = 0; col < 16; col++) {
                        int chX = bx + (col & 3), chZ = bz + (col >> 2);
                        if (world.unloadedColumns.contains(WorldQueryCoreTest.FakeWorld.columnKey(chX, chZ))) {
                            cube.markUnknownColumn(col, 0, 0);
                        }
                    }
                }, clock::get, 8192);
        // Many cubes, each holding unknown columns (so the pass touches them):
        // the columns are marked unloaded before the cubes are built.
        for (int cx = -2; cx <= 2; cx++) for (int cz = -2; cz <= 2; cz++) {
            world.unloadedColumns.add(WorldQueryCoreTest.FakeWorld.columnKey(cx * 4, cz * 4));
            world.unloadedColumns.add(WorldQueryCoreTest.FakeWorld.columnKey(cx * 4 + 1, cz * 4));
            for (int cy = 0; cy < ShellGeometry.Y_CUBES; cy++) {
                store.cube(cx, cy, cz, new String[]{OAK});
            }
        }
        for (int i = 0; i < 200 && store.hasPending(); i++) store.tickBuild(60_000);
        // Landed columns for the whole 5x5 chunk region across 2 vertical cubes.
        int[] landed = new int[25 * 2 * 2];
        int p = 0;
        for (int cx = -2; cx <= 2; cx++) for (int cz = -2; cz <= 2; cz++) {
            landed[p++] = cx * 4; landed[p++] = cz * 4;
            landed[p++] = cx * 4 + 1; landed[p++] = cz * 4;
        }
        WorldQueryStore.GhostSource source = () -> landed;
        int first = store.requeueUnknownSliced(source, 1L);
        assertTrue(store.drainInProgress(), "the slice stopped on the budget: the pass resumes next tick");
        int total = first;
        int slices = 0;
        for (int i = 0; i < 4000 && store.drainInProgress(); i++) {
            total += store.requeueUnknownSliced(source, 1L);
            slices++;
        }
        assertFalse(store.drainInProgress(), "the pass finishes after resuming across ticks");
        assertTrue(total > first, "a later slice touched the remaining cubes (first=" + first
                + " total=" + total + " slices=" + slices + ")");
    }

    @Test
    void in_progress_is_the_queued_fine_task_state_not_the_worker_reply_state() {
        // Run-6 review B1 (REVIEW-code-5d8b1b6): in_progress means the
        // fine-read task is posted and the tick budget has not reached it.
        // A task the tick already drained (its live read ran; the worker has
        // not picked up the answer yet) is the worker-reply state and is NOT
        // in-progress: expire() reports cut_off there.
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(3, 70, 0, OAK);
        WorldQueryStore store = builtStore(world);

        // (a) queued and never drained -> in_progress at expiry.
        QueryEngine.FineReadQueue q1 = new QueryEngine.FineReadQueue();
        QueryEngine.Walk w1 = QueryEngine.start(store, q1,
                (x, y, z, t) -> OAK.equals(world.fineAt(x, y, z)), 0, 0, 32,
                new String[]{OAK}, 0L, null);
        long d1 = System.nanoTime() + 2_000_000_000L;
        while (w1.currentFine == null && !w1.future().isDone() && System.nanoTime() < d1) {
            try { Thread.sleep(0, 200_000); } catch (InterruptedException ignored) { break; }
        }
        assertNotNull(w1.currentFine, "the walk posted a fine-read task");
        assertTrue(w1.expire(), "a queued (undrained) fine task is in_progress");

        // (b) drained by the tick, worker not resumed -> cut_off at expiry.
        // The fine match blocks on the tick thread inside drain(), so the task
        // is marked drained/answered with the worker still parked.
        QueryEngine.FineReadQueue q2 = new QueryEngine.FineReadQueue();
        java.util.concurrent.CountDownLatch release = new java.util.concurrent.CountDownLatch(1);
        QueryEngine.Walk w2 = QueryEngine.start(store, q2,
                (x, y, z, t) -> {
                    try { release.await(); } catch (InterruptedException ignored) {}
                    return OAK.equals(world.fineAt(x, y, z));
                }, 0, 0, 32, new String[]{OAK}, 0L, null);
        long d2 = System.nanoTime() + 2_000_000_000L;
        while (w2.currentFine == null && !w2.future().isDone() && System.nanoTime() < d2) {
            try { Thread.sleep(0, 200_000); } catch (InterruptedException ignored) { break; }
        }
        assertNotNull(w2.currentFine, "the walk posted a fine-read task");
        Thread drainer = new Thread(() -> q2.drain(Long.MAX_VALUE));
        drainer.start();
        long d3 = System.nanoTime() + 2_000_000_000L;
        while (!w2.currentFine.drained && System.nanoTime() < d3) {
            try { Thread.sleep(0, 100_000); } catch (InterruptedException ignored) { break; }
        }
        assertTrue(w2.currentFine.drained, "the tick drained the fine task");
        // The task is drained and its live read is in flight; the worker has not resumed.
        assertFalse(w2.expire(), "a drained fine task (worker-reply state) is cut_off, not in_progress");
        release.countDown();
    }
}

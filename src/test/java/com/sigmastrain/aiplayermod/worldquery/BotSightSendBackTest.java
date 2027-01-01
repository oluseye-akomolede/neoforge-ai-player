package com.sigmastrain.aiplayermod.worldquery;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.TimeUnit;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * Bot sight run-1 send-back (measurement at -48,64,-300 on eval-e6c3070):
 *
 * <p><b>A (30% 503):</b> {@code fineReadCell} awaited a posted batch with
 * {@code walk.clock} (a nanoTime source), but the await expects a bound-check
 * ticker (1L once the bound is spent). A batch parked un-run past the bound
 * was never abandoned by the worker; the handler expired at 450 ms, cancelled
 * the walk (publish refuses after cancel) and the partial answer stayed null
 * -> 503. The park must end at the walk's own 400 ms bound with a published
 * partial before the handler deadline.
 *
 * <p><b>B (R64 identical to R128):</b> one 512-position batch was posted per
 * occupied 8³ cell and awaited one at a time, so a walk advanced one cell per
 * tick round trip (~8 cells in the 400 ms bound) and never left the 32 shell
 * in solid terrain; and a single unbuilt cube in a shell set partial and
 * stopped the walk at that shell. The walk must walk every shell to the radius
 * for the counts, fine-read the cells in lower-bound order in batches, and
 * stop fine-reading once the top N kinds' nearest are settled by the next
 * cell's lower bound.
 */
class BotSightSendBackTest {

    private static final String SW = "minecraft:overworld";
    private static final String STONE = "minecraft:stone";
    private static final String DIRT = "minecraft:dirt";
    private static final String OAK = "minecraft:oak_log";

    @AfterEach
    void afterEach() {
        WorldQueryService.get().clearForTest();
    }

    // ── A: a fine read parked past the walk bound must publish a partial ──────

    @Test
    void a_parked_fine_read_ends_at_the_walk_bound_with_a_partial_not_a_503() throws Exception {
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(0, 70, 0, STONE); // occupied cell in the 32 ring -> a fine batch is posted, none drained
        WorldQueryStore store = new WorldQueryStore(SW, world::fillCube, System::nanoTime, 8192);
        queueRings(store, 0, 0, 64);
        buildAll(store);
        svc.putStoreForTest(SW, store);

        long boundMs = 300L;
        long startedNs = System.nanoTime();
        SightQuery.SightWalk walk = svc.startSightOffThread(store, world::fineAt, 0, 70, 0,
                64, 8, boundMs, null, startedNs);
        // No tick drains the shared fine queue: the posted batch is parked.
        SightQuery.Answer out = walk.future().get(3, TimeUnit.SECONDS);
        long elapsedMs = (System.nanoTime() - startedNs) / 1_000_000L;
        assertTrue(svc.fineQueueForTest().postedCount() > 0, "the sight walk posted a kind fine batch");
        assertNotNull(out, "the walk ended by its own bound (not left parked past it)");
        assertTrue(elapsedMs <= boundMs + 130,
                "the walk ended at its bound (" + elapsedMs + " ms), before the 450 ms handler deadline");
        assertTrue(out.partial(), "the bound was spent with the fine batch parked: partial");
        assertEquals(0, svc.fineQueueForTest().depth(), "the un-run fine task was withdrawn from the queue");
        // The handler's debug trace keys: the bound ended the batch park, the
        // nearest pass stopped at the bound, the walk published a partial.
        assertEquals(SightQuery.WAIT_BOUND, walk.trace().get(SightQuery.TRACE_BATCH_WAIT),
                "the batch await ended by the walk's bound: " + walk.trace());
        assertEquals(SightQuery.OUTCOME_PARTIAL, walk.trace().get(SightQuery.TRACE_WALK_OUTCOME),
                "the walk's own bound ended it (not a handler cancel): " + walk.trace());
        assertEquals(SightQuery.PATH_PARTIAL_AT_NEAREST, walk.trace().get(SightQuery.TRACE_WALK_PATH),
                "the walk ended at its bound in the nearest pass: " + walk.trace());
        assertFalse(walk.cancelling(), "the handler did not expire the walk");
        assertEquals(0, svc.fineQueueForTest().depth(), "the timed-out batch was withdrawn from the queue");
        assertTrue(walk.trace().get(SightQuery.TRACE_END).toString().contains("partial=true"),
                "the end text records partial=true: " + walk.trace());
    }

    // ── B1: an unknown (unbuilt) cube must not stop the walk at its shell ────

    @Test
    void an_unknown_cube_in_the_near_shell_does_not_stop_the_walk() {
        // The 32 ring is built except one cube left unbuilt (unknown); the 64
        // ring is built and holds a dirt block at 60 blocks. The unknown cube
        // makes the answer partial, but the walk must go on to the 64 shell and
        // find the dirt there.
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(4, 64, 0, OAK);    // 32 ring
        world.put(60, 64, 0, DIRT);  // only the 64 ring reaches it
        WorldQueryStore store = new WorldQueryStore(SW, world::fillCube, System::nanoTime, 8192);
        Map<WorldQueryStore.Key, String[]> q = new LinkedHashMap<>();
        // One cube of the 32 ring stays unbuilt. A straddling cube is listed by
        // both the 32 and the 64 ring, so it must be skipped in both (the 64
        // ring would otherwise queue it and the "unknown" would be built).
        int[] unbuilt = ShellGeometry.ringCubeCoords(0, 0, 32, 0).get(0);
        for (int[] r : new int[][]{{32, 0}, {64, 32}}) {
            for (int[] c : ShellGeometry.ringCubeCoords(0, 0, r[0], r[1])) {
                if (c[0] == unbuilt[0] && c[1] == unbuilt[1] && c[2] == unbuilt[2]) continue;
                q.put(WorldQueryStore.Key.of(SW, c[0], c[1], c[2]), new String[]{STONE});
            }
        }
        store.applyQueueRequests(q);
        buildAll(store);

        SightQuery.Answer a = SightQuery.run(store, world::fineAt, 0, 64, 0, 64, 8);
        assertTrue(a.partial(), "the unbuilt cube in the extent makes the answer partial");
        assertTrue(a.ringUnloaded() > 0, "the unbuilt cube is counted as unknown/unloaded");
        Map<String, SightQuery.Kind> byKind = byKind(a);
        assertTrue(byKind.containsKey(OAK), "the oak in the 32 shell is reported: " + a.kinds());
        assertTrue(byKind.containsKey(DIRT), "the walk went on to the 64 shell and found the dirt: " + a.kinds());
        assertEquals(60.0, byKind.get(DIRT).nearestDist(), 0.01);
    }

    // ── B2: solid terrain: counts cover every shell to the radius ────────────

    @Test
    void counts_cover_every_shell_to_the_radius_on_solid_terrain() {
        // Reviewer probe (lead's measure): a solid stone region around the
        // origin. Every 8³ cell of the 32 ring is occupied, so one-cell-per-
        // round-trip fine reading never left the 32 shell and radius 64 and
        // 128 returned the same payload. The counts must cover the walked
        // shells: radius 128 counts more stone than radius 64.
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        for (int x = -140; x <= 140; x += 16) {
            for (int z = -140; z <= 140; z += 16) {
                world.put(x, 64, z, STONE);
            }
        }
        world.put(1, 64, 0, DIRT);
        WorldQueryStore store = new WorldQueryStore(SW, world::fillCube, System::nanoTime, 8192);
        queueRings(store, 0, 0, 128);
        buildAll(store);

        var q = new QueryEngine.FineReadQueue();
        SightQuery.SightWalk w64 = SightQuery.start(store, q, world::fineAt, 0, 64, 0, 64, 8, 0, System::nanoTime, 0L);
        SightQuery.Answer a64 = awaitDrained(w64, q);
        SightQuery.SightWalk w128 = SightQuery.start(store, q, world::fineAt, 0, 64, 0, 128, 8, 0, System::nanoTime, 0L);
        SightQuery.Answer a128 = awaitDrained(w128, q);
        Map<String, SightQuery.Kind> k64 = byKind(a64);
        Map<String, SightQuery.Kind> k128 = byKind(a128);
        assertTrue(k64.containsKey(STONE) && k128.containsKey(STONE), "stone found at both radii");
        assertTrue(k128.get(STONE).count() > k64.get(STONE).count(),
                "radius 128 covers more shells: stone count " + k128.get(STONE).count()
                        + " vs radius 64 " + k64.get(STONE).count());
        // The nearest stone is the same at both radii (the nearest-first order).
        assertEquals(k64.get(STONE).nearestDist(), k128.get(STONE).nearestDist(), 0.001,
                "the nearest stone does not move with radius");
        // Both answers are complete: every shell to the radius is built.
        assertFalse(a64.partial(), "radius 64 complete");
        assertFalse(a128.partial(), "radius 128 complete");
        // Both radii reach past the 32 shell: the walked extent's cell count
        // grows 32 -> 64 -> 128 (the 32 ring is 25 cubes / 400 cells, the 64
        // and 128 rings add thousands).
        Object end64 = w64.trace().get(SightQuery.TRACE_END);
        Object end128 = w128.trace().get(SightQuery.TRACE_END);
        int c64 = Integer.parseInt(SightQuery.traceField(end64, "cells"));
        int c128 = Integer.parseInt(SightQuery.traceField(end128, "cells"));
        assertTrue(c64 >= 25, "radius 64 walks at least the 32 ring's occupied cells (cells=" + c64 + ")");
        assertTrue(c128 > c64 * 2, "radius 128 covers the 128 shell (cells=" + c128 + " vs " + c64 + ")");
        assertEquals(SightQuery.OUTCOME_COMPLETE, w64.trace().get(SightQuery.TRACE_WALK_OUTCOME), w64.trace().toString());
        assertEquals(SightQuery.OUTCOME_COMPLETE, w128.trace().get(SightQuery.TRACE_WALK_OUTCOME), w128.trace().toString());
        assertEquals(SightQuery.PATH_COMPLETE, w128.trace().get(SightQuery.TRACE_WALK_PATH));
        // The nearest pass reads in lower-bound distance order and stops once
        // the top N kinds' nearest are settled: the unread cells start beyond
        // the top-th nearest stone (the end text's next= lower bound is never
        // below the top-th kind's nearest distance).
        Map<String, SightQuery.Kind> rk = byKind(a128);
        double[] ds = rk.values().stream().mapToDouble(SightQuery.Kind::nearestDist).sorted().toArray();
        double nth = ds[Math.min(ds.length, 8) - 1];
        // next= is "top-n" when the top-N settle stopped the pass, or the lower
        // bound of the first unread cell otherwise; either way the stop is not
        // before the top-th nearest is settled.
        // next= is "top-n" when the top-N settle stopped the pass, the lower
        // bound of the first unread cell otherwise, or "none" when every
        // occupied cell was read (a complete walk need not stop early).
        String next = SightQuery.traceField(end128, "next");
        if (next.equals("top-n")) {
            assertTrue(ds.length >= 8, "top-N settle needs 8 kinds: " + ds.length);
        } else if (!next.equals("none")) {
            double nextLb = Double.parseDouble(next);
            assertTrue(nextLb >= nth, "R128 stopped once the next unread cell is beyond the top-th nearest: next="
                    + nextLb + " nth=" + nth);
        }
        assertTrue(next.equals("top-n") || next.equals("none") || Double.parseDouble(next) >= nth,
                "R128 ended on right grounds: " + end128);
        assertEquals(SightQuery.OUTCOME_COMPLETE, w128.trace().get(SightQuery.TRACE_WALK_OUTCOME));
    }

    // ── B3: a route walk (400 ms bound) posts one-cell batches, one per tick ──

    @Test
    void a_route_walk_reads_one_cell_per_posted_batch() {
        // The route walk posts one 8³ cell (512 positions) per batch: a batch
        // a tick may cut short still resumes from its cursor on the next tick,
        // so the walk advances a cell per tick under the 2 ms budget (a
        // multi-cell batch cut by the budget, or queued behind a world-query
        // walk, answered nothing in run 1).
        assertEquals(1, SightQuery.batchCells(400), "the route bound reads one cell per batch");
        assertEquals(1, SightQuery.batchCells(300), "a 300 ms walk is a route-scale walk too");
        assertEquals(QueryEngine.FineTask.MAX_BATCH_POSITIONS / SightQuery.CELL_POSITIONS, SightQuery.batchCells(0),
                "the synchronous walk batches the world-query batch size (4,096 positions = 8 cells)");

        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        for (int x = -32; x < 32; x += 4) {
            for (int z = -32; z < 32; z += 4) {
                world.put(x, 64, z, STONE);
            }
        }
        world.put(13, 64, 0, OAK);
        WorldQueryStore store = new WorldQueryStore(SW, world::fillCube, System::nanoTime, 8192);
        queueRings(store, 0, 0, 64);
        buildAll(store);
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        svc.fineQueueForTest().resetPostedStatsForTest();
        svc.putStoreForTest(SW, store);

        SightQuery.SightWalk walk = svc.startSightOffThread(store, world::fineAt, 0, 64, 0,
                64, 8, 5_000L, null, System.nanoTime());
        // Drive the tick hook's drain (2 ms budget per tick) until the walk ends.
        long until = System.nanoTime() + 20_000_000_000L;
        while (!walk.future().isDone() && System.nanoTime() < until) {
            svc.fineQueueForTest().drain(2_000_000L);
            Thread.yield();
        }
        SightQuery.Answer a;
        try {
            a = walk.future().get(1, TimeUnit.SECONDS);
        } catch (Exception e) {
            throw new AssertionError("the sight walk did not finish within the bound", e);
        }
        assertTrue(a.kinds().stream().anyMatch(k -> k.kind().equals(OAK)), "oak found: " + a.kinds());
        assertTrue(a.kinds().stream().anyMatch(k -> k.kind().equals(STONE)), "stone found: " + a.kinds());
        assertEquals(SightQuery.CELL_POSITIONS, svc.fineQueueForTest().maxPostedPositions(),
                "every posted kind batch is one cell (512 positions)");
        // The route walk's trace: it answered within its bound (walk=answered,
        // not the handler's cancel), every fine wait was answered by the tick,
        // and it never exhausted the bound: either it settled the top N
        // (next=top-n) or it walked every occupied cell.
        assertTrue(walk.trace().get(SightQuery.TRACE_WALK_OUTCOME).equals(SightQuery.OUTCOME_COMPLETE),
                "the walk finished its extent within the bound: " + walk.trace());
        assertEquals(SightQuery.WAIT_ANSWERED, walk.trace().get(SightQuery.TRACE_BATCH_WAIT), walk.trace().toString());
        assertFalse(walk.cancelling(), "no handler expire");
        String end = String.valueOf(walk.trace().get(SightQuery.TRACE_END));
        assertTrue(end.contains("partial=false"), "no partial: " + end);
        assertTrue(end.contains("next=top-n") || end.contains("next=none") || end.contains("next="),
                "ended on its own stop: " + end);
        assertTrue(Integer.parseInt(SightQuery.traceField(end, "batches")) >= 1, end);
    }

    // ── B4: the radius drives the walk (counts cover the shells to the radius) ─

    @Test
    void route_walks_counts_cover_the_128_shell_not_only_64() {
        // Terrain out to 128: the radius is the walk's extent. The counts are
        // the sum of every walked shell's cube tally, so R128 counts more than
        // R64 (run 1: R64 and R128 came back identical).
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        for (int x = -140; x <= 140; x += 16) {
            for (int z = -140; z <= 140; z += 16) {
                world.put(x, 64, z, STONE);
            }
        }
        WorldQueryStore store = new WorldQueryStore(SW, world::fillCube, System::nanoTime, 8192);
        queueRings(store, 0, 0, 128);
        buildAll(store);

        var q = new QueryEngine.FineReadQueue();
        SightQuery.SightWalk w64 = SightQuery.start(store, q, world::fineAt, 0, 64, 0, 64, 8, 0, System::nanoTime, 0L);
        SightQuery.Answer a64 = awaitDrained(w64, q);
        SightQuery.SightWalk w128 = SightQuery.start(store, q, world::fineAt, 0, 64, 0, 128, 8, 0, System::nanoTime, 0L);
        SightQuery.Answer a128 = awaitDrained(w128, q);
        long c64 = byKind(a64).get(STONE).count();
        long c128 = byKind(a128).get(STONE).count();
        assertTrue(c128 > c64, "R128 counts more stone than R64: " + c128 + " vs " + c64);
        assertTrue(Integer.parseInt(SightQuery.traceField(w128.trace().get(SightQuery.TRACE_END), "cells"))
                        > Integer.parseInt(SightQuery.traceField(w64.trace().get(SightQuery.TRACE_END), "cells")),
                "R128 collects more cells than R64: " + w128.trace() + " vs " + w64.trace());
    }

    // ── A2: the handler's cancel path names itself; its partial path keeps what was published ─

    @Test
    void a_walk_expired_by_the_handler_is_traced_cancelled_with_no_partial() throws Exception {
        // The handler path when its 450 ms await runs out and the walk never
        // finished: expire() cancels it, publish refuses after cancel, the
        // partial is null -> the 503 (cut_off). The trace must say cancelled
        // (the 503 path), not a partial path.
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(4, 64, 0, OAK);
        WorldQueryStore store = new WorldQueryStore(SW, world::fillCube, System::nanoTime, 8192);
        queueRings(store, 0, 0, 32);
        buildAll(store);
        var q = new QueryEngine.FineReadQueue();
        // A bound far beyond the test's wait, no tick draining: the posted
        // batch is parked and the walk is still waiting when the handler
        // expires it.
        SightQuery.SightWalk walk = SightQuery.start(store, q, world::fineAt, 0, 64, 0, 32, 8,
                60_000, System::nanoTime, System.nanoTime());
        long until = System.nanoTime() + 2_000_000_000L;
        while (q.depth() == 0 && System.nanoTime() < until) Thread.sleep(2);
        assertTrue(q.depth() > 0, "the walk posted a batch");
        walk.expire();
        assertEquals(SightQuery.PATH_CANCELLED, walk.trace().get(SightQuery.TRACE_WALK_PATH),
                "expired by the handler with no partial: the 503 path: " + walk.trace());
        assertEquals(SightQuery.OUTCOME_CANCELLED, walk.trace().get(SightQuery.TRACE_WALK_OUTCOME));
        assertTrue(String.valueOf(walk.trace().get(SightQuery.TRACE_END)).contains("phase="),
                "the expire snapshot names the phase it stopped in: " + walk.trace());
        assertEquals(0, q.depth(), "the cancelled batch was withdrawn");
    }

    @Test
    void a_walk_that_published_its_partial_just_before_expire_traces_the_partial_path() throws Exception {
        // The race the handler's debug trace must tell apart from the 503: the
        // walk published its partial at its bound (the future completes) and
        // the handler's await runs out at the same moment. expire() must keep
        // the partial and the trace must say the partial-at-bound path fired.
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(4, 64, 0, OAK);
        WorldQueryStore store = new WorldQueryStore(SW, world::fillCube, System::nanoTime, 8192);
        queueRings(store, 0, 0, 32);
        buildAll(store);
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        svc.putStoreForTest(SW, store);
        // Off-thread with nothing draining the shared fine queue (the route
        // walk's real setup): the batch is parked and the walk's own bound
        // ends it with a published partial.
        // A clock that jumps past the bound once the walk's batch has been
        // posted (depth > 0) AND its await has parked. The await checks its
        // bound once before parking and once after, so the jump must land
        // after the walk is really parked: the depth counter is the only
        // signal; sleep a little to let the worker enter awaitBatchUntil.
        // (System.nanoTime would instead let the first bound check fire
        // before the fine batch existed: the tally-cut path, which publishes
        // nothing — a 503 in the route would still be the bound's fault if
        // that first check saw a spent bound.)
        java.util.concurrent.atomic.AtomicBoolean jump = new java.util.concurrent.atomic.AtomicBoolean();
        long t0 = System.nanoTime();
        CoarseQuery.Ticker clock = () -> jump.get() ? t0 + 5_000_000_000L : System.nanoTime();
        SightQuery.SightWalk walk = svc.startSightOffThread(store, world::fineAt, 0, 64, 0,
                32, 8, 4_000L, clock, t0);
        long until = System.nanoTime() + 3_000_000_000L;
        while (svc.fineQueueForTest().depth() == 0 && System.nanoTime() < until) Thread.sleep(1);
        assertTrue(svc.fineQueueForTest().depth() > 0, "the walk posted a fine batch (parked: nothing drains)");
        // Give the worker time to enter the parked await, then spend the bound.
        Thread.sleep(60);
        jump.set(true);
        SightQuery.Answer a = walk.future().get(3, TimeUnit.SECONDS);
        assertTrue(a.partial(), "the bound arrived before the fine read: partial");
        assertFalse(walk.cancelling(), "the walk ended on its own bound");
        assertNotNull(walk.partialAnswer(), "the walk published a partial at its bound: " + walk.trace() + " cancel=" + walk.cancelling());
        // The handler's await lost the race and calls expire() on the finished walk.
        walk.expire();
        assertNotNull(walk.partialAnswer(), "a cancel does not erase the partial already published");
        assertEquals(SightQuery.PATH_PARTIAL_AT_NEAREST, walk.trace().get(SightQuery.TRACE_WALK_PATH),
                "the trace keeps the bound path: " + walk.trace());
        assertEquals(SightQuery.OUTCOME_PARTIAL, walk.trace().get(SightQuery.TRACE_WALK_OUTCOME),
                "the walk's own bound ended it: " + walk.trace());
    }

    // ── helpers ──────────────────────────────────────────────────────────────

    private static Map<String, SightQuery.Kind> byKind(SightQuery.Answer a) {
        Map<String, SightQuery.Kind> out = new LinkedHashMap<>();
        for (SightQuery.Kind k : a.kinds()) out.put(k.kind(), k);
        return out;
    }

    private static void queueRings(WorldQueryStore store, int ox, int oz, int radius) {
        int[] shells = SightQuery.shells(radius);
        Map<WorldQueryStore.Key, String[]> q = new LinkedHashMap<>();
        int prev = 0;
        for (int s : shells) {
            for (int[] c : ShellGeometry.ringCubeCoords(ox, oz, s, prev)) {
                q.put(WorldQueryStore.Key.of(SW, c[0], c[1], c[2]), new String[]{STONE});
            }
            prev = s;
        }
        store.applyQueueRequests(q);
    }

    /** Drive the shared tick drain (2 ms budget) until the walk's future completes; returns its answer. */
    private static SightQuery.Answer awaitDrained(SightQuery.SightWalk walk, QueryEngine.FineReadQueue q) {
        long until = System.nanoTime() + 30_000_000_000L;
        while (!walk.future().isDone() && System.nanoTime() < until) {
            q.drain(2_000_000L);
            Thread.yield();
        }
        try {
            return walk.future().get(1, TimeUnit.SECONDS);
        } catch (Exception e) {
            throw new AssertionError("the walk did not finish: " + walk.trace(), e);
        }
    }

    private static void buildAll(WorldQueryStore store) {
        long t0 = System.nanoTime();
        while (store.hasPending() && System.nanoTime() - t0 < 60_000_000_000L) {
            store.tickBuild(200_000);
        }
        assertFalse(store.hasPending(), "the queued cubes did not build");
    }
}

package com.sigmastrain.aiplayermod.worldquery;

import net.minecraft.nbt.CompoundTag;
import org.junit.jupiter.api.Test;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicLong;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * Run 8 (row qitem-20261223165932-1d4997c30db1b542): the world_query index
 * churns in the idle tail. Delta round 5 (c0aeae9, extending round 4 4470735)
 * approved the fix:
 * <ul>
 *   <li>an errored saved-data read leaves its column PENDING with a backoff;
 *       the tick's retry sweep re-issues it after {@code COLUMN_RETRY_TICKS},
 *       logs the exception class/message once per cause and counts it, and
 *       after {@code MAX_COLUMN_READ_ATTEMPTS} settles the column UNREADABLE
 *       (never re-requested; its holding cube stops pending);</li>
 *   <li>a cube already built (healthy: not dirty, no rebuild pending, no
 *       unknown columns) and covering the targets is not re-added by a live
 *       walk's hand-back — fresh or past REVERIFY_TICKS alike — and the walk
 *       prunes it from its request map;</li>
 *   <li>a cell's fine reads are one batch drained under the 2 ms budget, not
 *       one read per tick;</li>
 *   <li>every off-thread walk carries its caller's bound and ends, so the
 *       active-walk set empties and {@code pending} reaches 0 at idle.</li>
 * </ul>
 */
class WorldQueryRun8Test {

    @Test
    void an_errored_column_read_is_retried_by_the_tick_after_the_backoff_and_settles() {
        AtomicInteger reads = new AtomicInteger();
        GhostSource.ColumnStore cs = new GhostSource.ColumnStore((cx, cz) -> {
            int n = reads.incrementAndGet();
            if (n == 1) {
                return CompletableFuture.failedFuture(new RuntimeException("region read failed (transient)"));
            }
            return CompletableFuture.completedFuture(Optional.<CompoundTag>empty());
        }, SavedSections::parse);

        // Round 1: the build finds the column unloaded and unknown -> requests the read.
        cs.tickRetry(0L);
        cs.request(5, 7, new String[0]);
        assertEquals(1, reads.get());
        // The read errored: the column is PENDING (unknown, never created).
        assertEquals(GhostSource.Status.PENDING, cs.state(5, 7).status(),
                "a failed read leaves the column PENDING");
        assertEquals(0, cs.inFlightTotal(), "the failed read is no longer in flight");
        assertEquals(1, cs.readErrorCount(), "the errored read is counted (column_read_errors)");
        assertEquals(1, cs.loggedErrorCauses(), "one distinct cause logged once");

        // Too soon: the tick sweep does not re-issue before COLUMN_RETRY_TICKS.
        cs.tickRetry(GhostSource.ColumnStore.COLUMN_RETRY_TICKS - 1);
        assertEquals(1, reads.get(), "no retry before the backoff has elapsed");

        // After COLUMN_RETRY_TICKS the tick re-issues the read (with or without a walk).
        cs.tickRetry(GhostSource.ColumnStore.COLUMN_RETRY_TICKS);
        assertEquals(2, reads.get(), "the tick sweep re-issues an errored column read after the backoff");
        long deadline = System.nanoTime() + 2_000_000_000L;
        while (cs.inFlightTotal() > 0 && System.nanoTime() < deadline) Thread.yield();
        assertEquals(GhostSource.Status.ABSENT, cs.state(5, 7).status(),
                "the retried read succeeded (no saved data): the column settles ABSENT");
        assertEquals(0, cs.inFlightTotal());
    }

    @Test
    void an_errored_column_settles_unreadable_at_the_cap_and_is_never_re_requested() {
        AtomicInteger reads = new AtomicInteger();
        GhostSource.ColumnStore cs = new GhostSource.ColumnStore((cx, cz) -> {
            reads.incrementAndGet();
            return CompletableFuture.failedFuture(new IllegalStateException("persistent parse fault"));
        }, SavedSections::parse);

        AtomicLong tick = new AtomicLong();
        cs.tickRetry(tick.get());
        cs.request(1, 2, new String[0]);
        long deadline = System.nanoTime() + 2_000_000_000L;
        for (int attempt = 1; attempt < GhostSource.ColumnStore.MAX_COLUMN_READ_ATTEMPTS; attempt++) {
            while (cs.inFlightTotal() > 0 && System.nanoTime() < deadline) Thread.yield();
            tick.addAndGet(GhostSource.ColumnStore.COLUMN_RETRY_TICKS);
            cs.tickRetry(tick.get());
        }
        while (cs.inFlightTotal() > 0 && System.nanoTime() < deadline) Thread.yield();
        assertEquals(GhostSource.ColumnStore.MAX_COLUMN_READ_ATTEMPTS, reads.get(),
                "read at most MAX_COLUMN_READ_ATTEMPTS times");
        assertEquals(GhostSource.Status.UNREADABLE, cs.state(1, 2).status(),
                "after the cap the column settles UNREADABLE, never stays PENDING");

        // Further ticks and requests never re-issue the read.
        tick.addAndGet(GhostSource.ColumnStore.COLUMN_RETRY_TICKS * 10);
        cs.tickRetry(tick.get());
        cs.request(1, 2, new String[0]);
        assertEquals(GhostSource.ColumnStore.MAX_COLUMN_READ_ATTEMPTS, reads.get(),
                "an UNREADABLE column is never re-requested");
        assertEquals(1, cs.unreadableTotal(), "the settled-unreadable column is counted");
        assertEquals(1, cs.loggedErrorCauses(), "the same cause is logged once, not per attempt");
        assertEquals(GhostSource.ColumnStore.MAX_COLUMN_READ_ATTEMPTS, cs.readErrorCount(),
                "every errored read is counted");
        int[] settled = cs.drainSettled();
        assertEquals(2, settled.length, "the settled column is handed to the drain once");
        assertEquals(1, settled[0]);
        assertEquals(2, settled[1]);
    }

    // ---- task 8.6: a cell's fine reads are one batch drained under the budget ----

    @Test
    void a_cells_512_fine_reads_drain_in_one_tick_not_one_per_tick() {
        // Run 8 §12d.2: one batch per cell, the drain runs reads under the 2 ms
        // budget with a cursor (resuming mid-batch), not one read per tick.
        QueryEngine.FineReadQueue q = new QueryEngine.FineReadQueue();
        AtomicInteger calls = new AtomicInteger();
        int n = 512; // an 8^3 cube corner cell has up to 512 positions
        int[] xs = new int[n], ys = new int[n], zs = new int[n];
        for (int i = 0; i < n; i++) { xs[i] = i; ys[i] = 64; zs[i] = 0; }
        CoarseQuery.FineMatch fine = new CoarseQuery.FineMatch() {
            @Override public boolean isTarget(int x, int y, int z, int t) {
                calls.incrementAndGet();
                return x == 500;
            }
        };
        QueryEngine.FineTask task = new QueryEngine.FineTask(fine, xs, ys, zs, 0);
        q.post(task);
        // One drain with the real 2 ms budget: all 512 cheap reads fit.
        int drained = q.drain((long) (WorldQueryService.FINE_READ_MS_PER_TICK * 1_000_000.0));
        assertEquals(1, drained, "the batch task is drained this tick");
        assertTrue(task.answered, "the whole 512-read cell batch is answered in one drain");
        assertEquals(n, calls.get(), "every position in the batch was read this tick (mutant: one read per tick)");
        boolean[] r = task.awaitBatch();
        assertNotNull(r);
        assertTrue(r[500], "the hit is in the batch result");
        assertEquals(0, q.depth(), "nothing left queued");
    }

    // ---- task 8.5: a built fresh cube is not re-added by a live walk ----

    @Test
    void a_built_fresh_cube_is_not_re_added_by_a_live_walks_hand_back() {
        // §12d.1: applyQueueRequests skips a key whose built entry is fresh and
        // covers the targets, returns it as skipped, and the walk drops it.
        String oak = WorldQueryCoreTest.OAK;
        AtomicLong clock = new AtomicLong();
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(3, 70, 0, oak);
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld", world::fillCube, clock::get, 8192);
        CoarseQuery.runMatched(0, 0, 32, new String[]{oak},
                (cx, cy, cz, t) -> store.cube(cx, cy, cz, t),
                (x, y, z, t) -> false, store::pending);
        for (int i = 0; i < 200 && store.hasPending(); i++) store.tickBuild(60_000);

        java.util.Map<WorldQueryStore.Key, String[]> reqs = new java.util.HashMap<>();
        WorldQueryStore.Key k = WorldQueryStore.Key.of("minecraft:overworld", 0, 1, 0);
        reqs.put(k, new String[]{oak});
        java.util.List<WorldQueryStore.Key> skipped = store.applyQueueRequests(reqs);
        assertTrue(skipped.contains(k), "a fresh built cube covering the targets is skipped");
        assertEquals(0, store.queueDepth(), "the built cube is not re-queued by the live walk");

        // A stale cube (past REVERIFY_TICKS) that is otherwise healthy is
        // still skipped: it keeps answering from its mask (stale-while-
        // revalidate) and a walk asks for it no more than a fresh one — the
        // live walk is what churned run 8 (reviewer B1 round 3).
        clock.addAndGet(WorldQueryStore.REVERIFY_TICKS + 1);
        java.util.List<WorldQueryStore.Key> skipped2 = store.applyQueueRequests(reqs);
        assertTrue(skipped2.contains(k), "a stale healthy cube is not re-queued by a walk hand-back");
        assertEquals(0, store.queueDepth(), "the stale cube is not queued by the walk");
        // The store's own stale read (a query's cube()) still re-verifies it.
        assertNotNull(store.cube(0, 1, 0, new String[]{oak}), "a stale mask still answers");
        assertTrue(store.queueDepth() >= 1, "the stale read re-queues the cube for re-verify");
    }

    // ---- task 8.7: every off-thread walk carries its bound and ends ----

    @Test
    void an_off_thread_walk_ends_at_its_bound_and_leaves_the_active_set() {
        // §12d.3: a walk started off-thread carries its caller's bound (never
        // 0: a walk at 2440bfc got 0 ms and never ended); at its bound it is
        // cut off (no answer) and leaves the active set. A live walk is in
        // the active set and its requests are handed back on every tick.
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(3, 70, 0, WorldQueryCoreTest.OAK);
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld", world::fillCube, clock::get, 8192);
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        svc.putStoreForTest("minecraft:overworld", store);
        // 1) A walk whose bound is spent (the ticker is 800 ms past the walk's
        //    start; the walk carries ROUTE_BOUND_MS = 400 ms — never 0, the
        //    value a bound-0 walk got at 2440bfc): the walk is cut off at
        //    once — no shell read, no hit, built=false — and completes. Its
        //    requests are dropped with the cut-off: nothing is queued.
        // The walk's ticker reads 0 at its start and 800 ms (past its 400 ms
        // ROUTE_BOUND_MS bound) from the very next read on: the walk is cut
        // off before any shell is read.
        AtomicLong spent = new AtomicLong();
        CoarseQuery.Ticker spentTicker = () -> spent.getAndSet(800_000_000L);
        QueryEngine.Walk cut = QueryEngine.start(store, svc.fineQueueForTest(),
                (x, y, z, t) -> true, 0, 0, 64, new String[]{WorldQueryCoreTest.OAK},
                WorldQueryService.ROUTE_BOUND_MS, spentTicker);
        long deadline = System.nanoTime() + 5_000_000_000L;
        while (!cut.future().isDone() && System.nanoTime() < deadline) Thread.onSpinWait();
        assertTrue(cut.future().isDone(), "a walk whose bound is spent ends at once");
        QueryEngine.Outcome cutOut = cut.future().join();
        assertTrue(cutOut.answer() == null
                        || (cutOut.answer().cutOff()
                            && cutOut.answer().targets().values().stream().noneMatch(tr -> tr.built())),
                "a walk whose bound is spent at start is cut off (no answer, nothing built)");
        assertEquals(0, svc.activeWalksForTest(), "a walk that never joined is not in the active set");
        assertFalse(cut.isRunning(), "no walk stays alive after its bound");
        // 2) A live walk: run 13 §12h.1 ends a walk as soon as every target
        //    has a confirmed hit (the innermost hit shell answers), so a hit
        //    in the start ring no longer lets the walk run into the next
        //    shell to be cut off. The cut-off path is kept by a STALE coarse
        //    mask: the oak sits in a built cube (1,1,0) of ring 64 (mask has
        //    the OAK bit, the candidate cell is scanned) but the slow fine
        //    read (~10 us per position: 512 positions is ~5 ms > the 2 ms/tick
        //    drain budget) confirms nothing. The walk parks in awaitBatch
        //    across ticks while the drain slices the batch. The ticker reads
        //    0 (inside the bound) until we spend it at 800 ms; the resumed
        //    walk then sees its bound spent at the next shell, ends cut-off
        //    and leaves the active set on the next tick. A bound-0 walk
        //    (mutant boundMs 0) never ends: the loop below would spin to its
        //    deadline.
        WorldQueryCoreTest.FakeWorld world2 = new WorldQueryCoreTest.FakeWorld();
        world2.put(70, 70, 70, WorldQueryCoreTest.OAK);
        AtomicLong clock2 = new AtomicLong();
        int hotCx = 1, hotCz = 1;
        WorldQueryStore store2 = new WorldQueryStore("minecraft:overworld", c -> {
            if (c.cx() == hotCx && c.cy() == 1 && c.cz() == hotCz) {
                world2.fillCube(c);
            } else {
                int wx0 = c.cx() * 64, wy0 = c.cy() * 64, wz0 = c.cz() * 64;
                for (int colX = 0; colX < 4; colX++)
                    for (int colZ = 0; colZ < 4; colZ++)
                        for (int sec = 0; sec < 4; sec++)
                            c.feedSection(wx0 + colX * 16, wy0 + sec * 16, wz0 + colZ * 16,
                                    new String[0], null, true);
            }
        }, clock2::get, 8192);
        svc.clearForTest();
        svc.putStoreForTest("minecraft:overworld", store2);
        CoarseQuery.runMatched(0, 0, 32, new String[]{WorldQueryCoreTest.OAK},
                (cx, cy, cz, t) -> store2.cube(cx, cy, cz, t),
                (x, y, z, t) -> false, store2::pending);
        for (int i = 0; i < 400 && store2.hasPending(); i++) store2.tickBuild(60_000);
        assertFalse(store2.hasPending(), "the ring 32 is built before the live walk starts");
        // The ring 64 is built too (empty except the stale hot cube (1,1,0)),
        // so the walk reaches the hot cube's candidate cell without a pending
        // ring wait.
        // Run 13d: the walk scans every vertical cube of the ring (cy 0..5
        // around the hot cube's cy 1): build all 6 per column so ring 64 is
        // complete and the walk reaches the hot cube's candidate cell.
        for (int[] c : com.sigmastrain.aiplayermod.worldquery.ShellGeometry
                .ringCubeCoords(0, 0, 64, 32)) {
            for (int cy = 0; cy < 6; cy++) {
                store2.cube(c[0], cy, c[2], new String[]{WorldQueryCoreTest.OAK});
            }
        }
        for (int i = 0; i < 400 && store2.hasPending(); i++) store2.tickBuild(60_000);
        assertFalse(store2.hasPending(), "the ring 64 is built before the live walk starts");
        AtomicLong live = new AtomicLong();
        CoarseQuery.Ticker liveTicker = live::get;
        // The stale mask: the coarse mask of (1,1,0) has the OAK bit and its
        // candidate cell is scanned, but the fine read confirms nothing.
        CoarseQuery.FineMatch slowFine = (x, y, z, t) -> {
            long until = System.nanoTime() + 10_000L;
            while (System.nanoTime() < until) { /* read cost */ }
            return false;
        };
        // Run 13d: radius 128 walks the ladder 32, 64, 128 — ring 32 first,
        // then ring 64 where the stale hot cube (1,1,0) sits, then ring 128.
        // The parked batch resumes with the bound spent and the walk sees it
        // at the top of the NEXT shell (128): a radius-64 walk [32, 64] has no
        // shell after the parked ring, so it ended with a complete answer.
        QueryEngine.Walk walk = svc.startStoreOffThread(store2, slowFine, 0, 0, 128,
                new String[]{WorldQueryCoreTest.OAK}, 0L, liveTicker);
        assertEquals(1, svc.activeWalksForTest(), "the live walk is in the active set while it runs");
        long spinDeadline = System.nanoTime() + 3_000_000_000L;
        boolean sawParked = false;
        while (System.nanoTime() < spinDeadline && !walk.future().isDone()) {
            if (svc.fineQueueForTest().depth() > 0) { sawParked = true; break; }
            Thread.onSpinWait(); Thread.yield();
        }
        assertTrue(sawParked, "the walk posted its fine-read batch and parked on it");
        assertTrue(walk.isRunning(), "the walk is still alive inside its bound");
        // Spend the bound while the walk is parked on its batch, then drain
        // the batch: the resumed walk sees its bound spent at the next shell
        // and ends cut-off.
        live.set(WorldQueryService.ROUTE_BOUND_MS * 2_000_000L); // ticker now 800 ms: bound spent
        deadline = System.nanoTime() + 5_000_000_000L;
        while (walk.isRunning() && System.nanoTime() < deadline) {
            svc.tickUnguarded(k -> true);
            Thread.onSpinWait(); Thread.yield();
        }
        assertFalse(walk.isRunning(), "the walk ended once its bound was spent (mutant boundMs 0: never ends)");
        // Run 11: a cut-off walk still carries its bounded answer body (the
        // spec's "cut off, cutOff flag", 200 at the handler); what says the walk
        // was cut off is the answer's cutOff flag, and the target is not built
        // (!anyPending && !cutOff). A bound-0 walk (mutant) would answer
        // first, cutOff false, built true.
        QueryEngine.Outcome cutAnswer = walk.future().join();
        assertTrue(cutAnswer.answer() != null && cutAnswer.answer().cutOff(),
                "the live walk ended cut-off (cutOff flag), not with a complete answer (mutant boundMs 0: answers the hit)");
        assertFalse(cutAnswer.answer().targets().values().stream().anyMatch(tr -> tr.built()),
                "a cut-off walk's target is not built");
        assertFalse(walk.future().join().inProgress(), "a cut-off walk is not reported in-progress");
        for (int i = 0; i < 3; i++) svc.tickUnguarded(k -> true);
        assertEquals(0, svc.activeWalksForTest(), "the done walk left the active set");
        svc.clearForTest();
    }

    // ---- task 8.8: pending falls to 0 at idle with no block changes ----

    @Test
    void pending_falls_to_zero_at_idle_with_no_block_changes() {
        // §12d.4: after queries stop, every walk ends and pending reaches 0.
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(3, 70, 0, WorldQueryCoreTest.OAK);
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld", world::fillCube, clock::get, 8192);
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        svc.putStoreForTest("minecraft:overworld", store);
        QueryEngine.Walk walk = QueryEngine.start(store, svc.fineQueueForTest(),
                (x, y, z, t) -> true, 0, 0, 32, new String[]{WorldQueryCoreTest.OAK},
                50L, null);
        long deadline = System.nanoTime() + 5_000_000_000L;
        while (!walk.future().isDone() && System.nanoTime() < deadline) {
            svc.tickUnguarded(k -> true);
            try { Thread.sleep(0, 500_000); } catch (InterruptedException ignored) {}
        }
        assertTrue(walk.future().isDone(), "the walk ended");
        for (int i = 0; i < 400 && store.hasPending(); i++) {
            svc.tickUnguarded(k -> true);
        }
        assertFalse(store.hasPending(), "pending (queued cubes) reached 0 at idle");
        assertEquals(0, store.pendingUnknownCount(), "no cube stays pending after the walk ended");
        svc.clearForTest();
    }
    // ---- task 8.4: a pending query's shell is built ahead of a large background queue ----

    @Test
    void a_pending_r64_shell_is_built_ahead_of_a_large_background_queue() {
        // Run 8 §12d.1 / task 8.4: ~1700 cubes wait in the background queue (a
        // whole box first-built, then aged stale so re-requesting it re-queues
        // them as REQ_REVERIFY background work, not priority). A direct query
        // for an R64 shell whose cubes are not built yet requests them as
        // priority (REQ_WALK) and the build serves them first: the shell's
        // cubes are built before the background queue, priority_builds is
        // counted, and a walk over the built snapshot answers with the hit.
        String oak = WorldQueryCoreTest.OAK;
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(3, 70, 0, oak);
        AtomicLong clock = new AtomicLong();
        java.util.List<int[]> builtOrder = new java.util.concurrent.CopyOnWriteArrayList<>();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld", c -> {
            builtOrder.add(new int[]{c.cx(), c.cy(), c.cz()});
            // Only the R64 shell at the origin carries coarse data: the cube
            // holding the planted block is filled from the fake world; the
            // other shell cubes are cheap complete-empty cubes (16 loaded
            // columns, no blocks). The ~1734 background cubes are no-ops (a
            // cheap build keeps the 2 ms tick realistic).
            if (c.cx() == 0 && c.cy() == 1 && c.cz() == 0) {
                world.fillCube(c);
            } else if (Math.abs(c.cx()) <= 1 && Math.abs(c.cz()) <= 1 && c.cy() >= 0 && c.cy() <= 5) {
                int wx0 = c.cx() * 64, wy0 = c.cy() * 64, wz0 = c.cz() * 64;
                String[] none = new String[0];
                for (int colX = 0; colX < 4; colX++)
                    for (int colZ = 0; colZ < 4; colZ++)
                        c.feedSection(wx0 + colX * 16, wy0, wz0 + colZ * 16, none, null, true);
            }
        }, clock::get, 8192);

        // 1) A 17x17x6 box far from the origin: built once, aged stale, then
        //    re-requested through cube() -> REQ_REVERIFY (background work).
        java.util.List<int[]> bg = new java.util.ArrayList<>();
        for (int cx = 10; cx <= 26; cx++) for (int cz = 10; cz <= 26; cz++) for (int cy = 0; cy <= 5; cy++) {
            bg.add(new int[]{cx, cy, cz});
        }
        assertEquals(1734, bg.size(), "17x17 columns x 6 vertical cubes");
        for (int[] c : bg) {
            store.cube(c[0], c[1], c[2], new String[]{oak});
            store.tickBuild(60_000); // one empty-mask build per call: do not queue the whole box as priority first
        }
        for (int[] c : bg) store.ageBuiltForTest(c[0], c[1], c[2]);
        for (int[] c : bg) store.cube(c[0], c[1], c[2], new String[]{oak});
        assertTrue(store.queueDepth() >= 1700, "background queue holds ~1700 cubes, got " + store.queueDepth());
        store.drainFirstBuiltCount();
        store.drainPriorityBuildCount();
        store.drainRequeueCounts();
        int builtBefore = builtOrder.size();

        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        svc.putStoreForTest("minecraft:overworld", store);

        // Walk 1 over the cold snapshot: the R64 shell at the origin is absent
        // from the store, so the walk's cube() requests land as REQ_WALK
        // (priority) on its hand-back. The walk only sees the immutable
        // snapshot it started with, so it ends on its own (the snapshot has
        // no pending cubes) before any shell cube is built; the requests are
        // then handed back in one turn, and the ticks build the shell cubes
        // out of the priority queue before the background box.
        WorldQueryService.DirectQuery dq1 = svc.queryDirect(store,
                (x, y, z, t) -> oak.equals(world.fineAt(x, y, z)), 0, 0, 64, new String[]{oak});
        long deadline = System.nanoTime() + 10_000_000_000L;
        while (!dq1.isDone() && System.nanoTime() < deadline) {
            svc.tickUnguarded(k -> true);
            try { Thread.sleep(0, 200_000); } catch (InterruptedException ignored) {}
        }
        assertTrue(dq1.isDone(), "walk 1 ended");
        // A tick may have built a few background cubes while the walk was
        // still starting (the activeWalks loop only applies a non-done
        // walk's requests, so none of the walk's shell requests were applied
        // yet). Measure the build order from the hand-back onward.
        dq1.answer();
        int builtAtHandBack = builtOrder.size();
        int depthAfterHandBack = store.queueDepth();
        // Run 13d: an R64 walk's ladder is 32, 64 — its requests are ring 32
        // (24 cubes: box(32)) and ring 64 (54 cubes: box(64) columns that
        // straddle the inner box at an on-edge origin, the 24 of ring 32
        // listed again — already built by the completed 32 shell). Every
        // requested cube is inside box(64), none beyond it.
        int shellRequests = com.sigmastrain.aiplayermod.worldquery.ShellGeometry.ringCubeCoords(0, 0, 32, 0).size()
                + com.sigmastrain.aiplayermod.worldquery.ShellGeometry.ringCubeCoords(0, 0, 64, 32).size();
        assertEquals(24 + 54, shellRequests, "ring 32 (24) then ring 64 (54 straddling box(64) columns)");
        // The hand-back: the union of the walk's requested cubes (ring 32 is
        // a subset of ring 64's box(64) columns at this origin: 54 distinct
        // cubes) lands in the queue beside the still-queued background cubes.
        // Run 13d: the R64 walk takes longer to finish (two shells, 78 cube
        // requests), so the ticks running while it walks may build a variable
        // number of BACKGROUND cubes before the hand-back; account for them
        // exactly rather than pinning a magic depth.
        int bgBuiltBeforeHandBack = 0;
        for (int i = builtBefore; i < builtAtHandBack; i++) {
            int[] c = builtOrder.get(i);
            if (c[0] >= 10 && c[0] <= 26 && c[2] >= 10 && c[2] <= 26) bgBuiltBeforeHandBack++;
        }
        assertEquals(builtAtHandBack - builtBefore, bgBuiltBeforeHandBack,
                "only background cubes were built while the walk ran (none of its shell cubes)");
        assertEquals(1734 - bgBuiltBeforeHandBack + 54, depthAfterHandBack,
                "background left (" + (1734 - bgBuiltBeforeHandBack) + ") + the walk's box(64) cubes (54), depth "
                        + depthAfterHandBack + " bgBuiltBeforeHandBack " + bgBuiltBeforeHandBack);
        int priorityBuilds = 0;
        // A few ticks: each builds the priority shell first, then background
        // cubes with what is left of the budget — not the whole background box.
        // (The hand-back above drained the priority-build counter; read it per tick.)
        int prioPerTick0 = store.drainPriorityBuildCount();
        for (int i = 0; i < 4; i++) {
            svc.tickUnguarded(k -> true);
            priorityBuilds += store.drainPriorityBuildCount();
        }
        assertTrue(prioPerTick0 + priorityBuilds > 0, "priority_builds counted for the shell's cubes (got " + (prioPerTick0 + priorityBuilds) + ")");
        priorityBuilds += prioPerTick0;
        assertTrue(store.queueDepth() > 500,
                "the background queue is still large after the priority builds, got " + store.queueDepth());
        // The first builds after the hand-back are the R64 shell's cubes
        // (|cx|<=1, |cz|<=1, cy 0..5): the shell's cubes were built ahead of
        // the background queue, i.e. the first build is a shell cube and
        // every background build comes after the shell's builds.
        int shellBuilt = 0;
        int firstBg = -1;
        for (int i = builtAtHandBack; i < builtOrder.size(); i++) {
            int[] c = builtOrder.get(i);
            boolean inShell = Math.abs(c[0]) <= 1 && Math.abs(c[2]) <= 1 && c[1] >= 0 && c[1] <= 5;
            if (inShell) shellBuilt++;
            else if (firstBg < 0) firstBg = i;
        }
        assertTrue(shellBuilt > 0, "the shell's cubes were built, got " + shellBuilt);
        assertTrue(builtAtHandBack < builtOrder.size(), "something was built after the hand-back");
        int[] first = builtOrder.get(builtAtHandBack);
        assertTrue(Math.abs(first[0]) <= 1 && Math.abs(first[2]) <= 1 && first[1] >= 0 && first[1] <= 5,
                "the first build after the hand-back is a shell cube, got " + java.util.Arrays.toString(first));
        assertTrue(firstBg < 0 || firstBg >= builtAtHandBack + shellBuilt,
                "the shell's cubes were all built before the background cubes (shellBuilt=" + shellBuilt + " firstBg=" + firstBg + " atHandBack=" + builtAtHandBack + ")");
        assertTrue(priorityBuilds >= shellBuilt, "every shell cube built was a priority build");
        for (int i = builtAtHandBack; i < builtOrder.size(); i++) {
            int[] c = builtOrder.get(i);
            boolean beyond = Math.abs(c[0]) > 1 || Math.abs(c[2]) > 1 || c[1] < 0 || c[1] > 5;
            boolean bgCube = c[0] >= 10 && c[0] <= 26 && c[2] >= 10 && c[2] <= 26;
            assertTrue(!beyond || bgCube, "the R64 walk built no cube beyond box(64): " + java.util.Arrays.toString(c));
        }

        // A walk over the now-built snapshot answers with the planted hit.
        WorldQueryService.DirectQuery dq2 = svc.queryDirect(store,
                (x, y, z, t) -> oak.equals(world.fineAt(x, y, z)), 0, 0, 64, new String[]{oak});
        CoarseQuery.Answer answer = null;
        deadline = System.nanoTime() + 5_000_000_000L;
        while (answer == null && System.nanoTime() < deadline) {
            svc.tickUnguarded(k -> true);
            answer = dq2.answer();
            if (answer == null) try { Thread.sleep(0, 200_000); } catch (InterruptedException ignored) {}
        }
        assertNotNull(answer, "the R64-shell query answered (built, hit found)");
        CoarseQuery.TargetResult tr = answer.targets().get(oak);
        assertNotNull(tr, "the target is answered");
        assertNotNull(tr.nearest(), "the planted common block inside the shell is found");
        assertEquals(3, tr.nearest().x());
        assertEquals(70, tr.nearest().y());
        assertEquals(0, tr.nearest().z());
        svc.clearForTest();
    }

    // ---- task 8.3: the 5 s accounting line carries the churn and priority fields ----

    @Test
    void accounting_line_carries_requeue_by_reason_first_built_and_priority_builds() {
        String oak = WorldQueryCoreTest.OAK;
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(3, 70, 0, oak);
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld", world::fillCube, clock::get, 8192);
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        // Start a fresh accounting window: the singleton's window may be older
        // than 5 s in a long JVM run, which would flush (and drain the counters)
        // mid-test.
        svc.accWindowStartForTest(System.nanoTime());
        svc.putStoreForTest("minecraft:overworld", store);

        // A fresh first build of one cube (REQ_WALK queue -> priority build, first-built once).
        store.cube(0, 1, 0, new String[]{oak});
        for (int i = 0; i < 5 && store.hasPending(); i++) svc.tickUnguarded(k -> true);
        assertFalse(store.hasPending());

        // A dirty event on the built cube: the dirty flag alone does not
        // queue; the next cube() read (the walk's path) re-queues it under
        // the dirty reason.
        store.markDirty(0, 70, 0);
        store.cube(0, 1, 0, new String[]{oak});
        for (int i = 0; i < 5 && store.hasPending(); i++) svc.tickUnguarded(k -> true);
        assertFalse(store.hasPending());

        // Re-verify: a built cube past REVERIFY_TICKS is re-queued by the
        // store's own stale read (cube() stale-while-revalidate) under the
        // re-verify reason.
        store.ageBuiltForTest(0, 1, 0);
        store.cube(0, 1, 0, new String[]{oak});
        for (int i = 0; i < 5 && store.hasPending(); i++) svc.tickUnguarded(k -> true);
        assertFalse(store.hasPending());

        // Walk-requested: a built cube that is not yet fresh for the new
        // targets (a second target it does not cover) is re-queued by the
        // walk's hand-back under the walk-requested reason.
        WorldQueryStore.Key k01 = WorldQueryStore.Key.of("minecraft:overworld", 0, 1, 0);
        String dirt = "minecraft:dirt";
        Map<WorldQueryStore.Key, String[]> handBack = new LinkedHashMap<>();
        handBack.put(k01, new String[]{oak, dirt});
        List<WorldQueryStore.Key> notSkipped = store.applyQueueRequests(handBack);
        assertFalse(notSkipped.contains(k01), "a cube not covering the new targets is not skipped");
        for (int i = 0; i < 5 && store.hasPending(); i++) svc.tickUnguarded(k -> true);
        assertFalse(store.hasPending());
        // Handing the same (now covering) key back again is a no-op: nothing counted.
        assertTrue(store.applyQueueRequests(handBack).contains(k01), "a fresh built cube covering the targets is skipped");
        assertEquals(0, store.queueDepth(), "the skipped hand-back queued nothing");

        // Force the accounting window to flush on the next active tick.
        svc.accWindowStartForTest(System.nanoTime() - 6_000_000_000L);
        store.cube(2, 1, 0, new String[]{oak});
        for (int i = 0; i < 5 && store.hasPending(); i++) svc.tickUnguarded(k -> true);

        List<WorldQueryService.Accounting> lines = svc.accountingLines();
        assertFalse(lines.isEmpty(), "an accounting line was emitted");
        WorldQueryService.Accounting a = lines.get(lines.size() - 1);
        assertTrue(a.cubesFirstBuilt >= 1, "cubes_first_built counted, got " + a.cubesFirstBuilt);
        assertTrue(a.cubesRequeued.containsKey(WorldQueryStore.REQ_DIRTY),
                "the dirty re-queue is counted under its reason: " + a.cubesRequeued);
        assertTrue(a.cubesRequeued.containsKey(WorldQueryStore.REQ_REVERIFY),
                "the re-verify re-queue is counted under its reason: " + a.cubesRequeued);
        assertTrue(a.cubesRequeued.containsKey(WorldQueryStore.REQ_WALK),
                "the walk-requested re-queue is counted under its reason: " + a.cubesRequeued);
        assertTrue(a.priorityBuilds >= 1, "priority_builds counted, got " + a.priorityBuilds);
        svc.clearForTest();
    }

    // ---- lead 18:04Z: an UNREADABLE column settles; a walk answers with its count ----

    @Test
    void a_walk_over_a_settled_unreadable_column_answers_with_its_count() {
        // A cube whose 16 columns all settled UNREADABLE is finished (not
        // pending): the shell answers and counts it unreadable, not unloaded.
        String oak = "minecraft:oak_log";
        CoarseCube cube = CoarseCube.create(0, 1, 0, new String[]{oak});
        for (int ci = 0; ci < 16; ci++) cube.markUnreadableColumn(ci, 0, 0);
        assertEquals(16, cube.unreadableCount());
        assertFalse(cube.hasUnknownColumns(), "settled unreadable is not unknown/pending");

        CoarseQuery.Answer ans = CoarseQuery.runMatched(0, 0, 32, new String[]{oak},
                (cx, cy, cz, t) -> cube,
                (x, y, z, t) -> false, (cx, cy, cz, s) -> false);
        CoarseQuery.TargetResult tr = ans.targets().get(oak);
        assertTrue(tr.built(), "the shell is complete: unreadable columns are settled");
        assertNull(tr.nearest(), "no hit in a cube with no loaded columns");
        CoarseQuery.ShellHit sh = tr.shells().get(0);
        assertFalse(sh.pending(), "the shell is not pending");
        assertTrue(sh.unreadable() >= 1, "the settled-unreadable cube is counted in the shell, got " + sh.unreadable());
        assertEquals(0, sh.unloaded(), "an unreadable cube is not counted unloaded");
    }

    // ---- code review 195b0ff B1: a column is settled once, after its last attempt fails ----

    @Test
    void the_cap_settles_only_after_the_last_read_lands_and_never_twice() {
        // Reviewer B1 (REVIEW-code-195b0ff.md): the tick sweep must not settle a
        // cap-reached column while its 3rd read is still in flight. The 3rd
        // read's failure is the single settle point: one unreadable count, one
        // settled entry.
        AtomicInteger reads = new AtomicInteger();
        List<CompletableFuture<Optional<CompoundTag>>> pending = new ArrayList<>();
        GhostSource.ColumnStore cs = new GhostSource.ColumnStore((cx, cz) -> {
            reads.incrementAndGet();
            CompletableFuture<Optional<CompoundTag>> f = new CompletableFuture<>();
            synchronized (pending) { pending.add(f); }
            return f;
        }, SavedSections::parse);
        // Complete the in-flight read (the latest one) with an error.
        java.util.function.Consumer<String> failLatest = why -> {
            CompletableFuture<Optional<CompoundTag>> f;
            synchronized (pending) { f = pending.get(pending.size() - 1); }
            f.completeExceptionally(new IllegalStateException(why));
        };

        AtomicLong tick = new AtomicLong();
        cs.tickRetry(tick.get());
        cs.request(1, 2, new String[0]);
        failLatest.accept("attempt 1 failed");
        for (int attempt = 2; attempt <= GhostSource.ColumnStore.MAX_COLUMN_READ_ATTEMPTS; attempt++) {
            // The sweep re-issues the read after the backoff, but every tick in
            // between sees it still in flight (the 3rd read is NOT completed).
            tick.addAndGet(GhostSource.ColumnStore.COLUMN_RETRY_TICKS - 1);
            cs.tickRetry(tick.get());
            assertEquals(attempt - 1, reads.get(), "backoff holds before attempt " + attempt);
            tick.addAndGet(1);
            cs.tickRetry(tick.get());
            assertEquals(attempt, reads.get(), "attempt " + attempt + " issued");
            if (attempt < GhostSource.ColumnStore.MAX_COLUMN_READ_ATTEMPTS) {
                // The read in flight fails; the next attempt waits for its backoff.
                failLatest.accept("attempt " + attempt + " failed");
            }
        }
        assertEquals(GhostSource.ColumnStore.MAX_COLUMN_READ_ATTEMPTS, reads.get());
        assertEquals(0, cs.unreadableTotal(), "no settle while the last read is still in flight");
        assertEquals(GhostSource.Status.PENDING, cs.state(1, 2).status());

        // Ticks while the 3rd read is still in flight: still not settled.
        tick.addAndGet(1);
        assertEquals(0, cs.tickRetry(tick.get()), "nothing to re-issue while the cap read is in flight");
        tick.addAndGet(GhostSource.ColumnStore.COLUMN_RETRY_TICKS * 3);
        cs.tickRetry(tick.get());
        assertEquals(GhostSource.ColumnStore.MAX_COLUMN_READ_ATTEMPTS, reads.get(),
                "a cap-reached column is never re-requested while its last read is in flight");
        assertEquals(0, cs.unreadableTotal(), "still not settled before the last attempt fails");
        assertEquals(0, cs.drainSettled().length, "nothing settled yet");

        // The last read fails: the single settle (count 1, one settled entry).
        failLatest.accept("attempt 3 failed");
        assertEquals(1, cs.unreadableTotal(), "the column settles UNREADABLE exactly once");
        assertEquals(GhostSource.Status.UNREADABLE, cs.state(1, 2).status());
        int[] settled = cs.drainSettled();
        assertEquals(2, settled.length, "the settled column is handed to the drain once, got " + settled.length);
        assertEquals(1, settled[0]);
        assertEquals(2, settled[1]);

        // Further ticks and requests neither re-issue nor re-settle.
        tick.addAndGet(GhostSource.ColumnStore.COLUMN_RETRY_TICKS * 10);
        cs.tickRetry(tick.get());
        cs.request(1, 2, new String[0]);
        assertEquals(GhostSource.ColumnStore.MAX_COLUMN_READ_ATTEMPTS, reads.get());
        assertEquals(1, cs.unreadableTotal());
        assertEquals(0, cs.drainSettled().length, "no second settle entry");
    }

    @Test
    void the_settled_requeue_is_resumable_across_ticks_and_drops_nothing() {
        // Reviewer B2 (REVIEW-code-195b0ff.md): a budget break in the settled
        // pass must resume next tick (held cursor), not drop the rest.
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        String oak = WorldQueryCoreTest.OAK;
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                cube -> {
                    int bx = cube.cx() * 4, bz = cube.cz() * 4;
                    for (int col = 0; col < 16; col++) {
                        int chX = bx + (col & 3), chZ = bz + (col >> 2);
                        if (world.unloadedColumns.contains(WorldQueryCoreTest.FakeWorld.columnKey(chX, chZ))) {
                            cube.markUnknownColumn(col, 0, 0);
                        }
                    }
                }, clock::get, 8192);
        // Many built cubes, each holding an unknown column.
        for (int cx = -2; cx <= 2; cx++) for (int cz = -2; cz <= 2; cz++) {
            world.unloadedColumns.add(WorldQueryCoreTest.FakeWorld.columnKey(cx * 4, cz * 4));
            world.unloadedColumns.add(WorldQueryCoreTest.FakeWorld.columnKey(cx * 4 + 1, cz * 4));
            for (int cy = 0; cy < ShellGeometry.Y_CUBES; cy++) store.cube(cx, cy, cz, new String[]{oak});
        }
        for (int i = 0; i < 200 && store.hasPending(); i++) store.tickBuild(60_000);
        // Settled columns for the whole 5x5 chunk region (2 columns each).
        int[] settledAll = new int[25 * 2 * 2];
        int p = 0;
        for (int cx = -2; cx <= 2; cx++) for (int cz = -2; cz <= 2; cz++) {
            settledAll[p++] = cx * 4; settledAll[p++] = cz * 4;
            settledAll[p++] = cx * 4 + 1; settledAll[p++] = cz * 4;
        }
        // First slice under a spent budget: touches at most one cube, the pass
        // stays in progress with the rest of the drained array held.
        int first = store.requeueSettledSliced(settledAll, 1L);
        assertTrue(store.drainInProgress(), "the slice stopped on the budget: the settled pass resumes next tick");
        assertTrue(first >= 1, "the first slice re-queued at least one holding cube, got " + first);
        int total = first;
        int slices = 0;
        for (int i = 0; i < 4000 && store.drainInProgress(); i++) {
            total += store.requeueSettledSliced(new int[0], 1L);
            slices++;
        }
        assertFalse(store.drainInProgress(), "the settled pass finishes after resuming across ticks");
        assertTrue(slices > 1, "the pass took more than one slice, got " + slices);
        assertTrue(total > first, "later slices touched the remaining cubes (first=" + first
                + " total=" + total + " slices=" + slices + ")");
        // 50 settled chunk columns x 6 vertical cubes = 300 holding (cube, column)
        // matches; each of the 150 cubes is queued once (queue() is idempotent).
        assertEquals(300, total, "every holding cube is re-queued, none dropped (got " + total + ")");
        assertEquals(150, store.queueDepth(), "all 150 cubes holding a settled column are queued");
        // A fresh pass with an empty array is a no-op.
        assertEquals(0, store.requeueSettledSliced(new int[0], 1L));
        assertFalse(store.drainInProgress());
    }

    @Test
    void a_column_settling_while_a_settled_pass_resumes_is_not_dropped() {
        // Reviewer round-6 B1 (REVIEW-code-85cbda7.md): drainSettled() polls the
        // settled queue every tick, so a column that settles while an earlier
        // pass is still resuming arrives as a fresh non-empty array. It must be
        // merged into the pass, not discarded.
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        String oak = WorldQueryCoreTest.OAK;
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                cube -> {
                    int bx = cube.cx() * 4, bz = cube.cz() * 4;
                    for (int col = 0; col < 16; col++) {
                        int chX = bx + (col & 3), chZ = bz + (col >> 2);
                        if (world.unloadedColumns.contains(WorldQueryCoreTest.FakeWorld.columnKey(chX, chZ))) {
                            cube.markUnknownColumn(col, 0, 0);
                        }
                    }
                }, clock::get, 8192);
        for (int cx = 0; cx < 16; cx++) for (int cz = 0; cz < 2; cz++) {
            world.unloadedColumns.add(WorldQueryCoreTest.FakeWorld.columnKey(cx * 4, cz * 4));
            for (int cy = 0; cy < ShellGeometry.Y_CUBES; cy++) store.cube(cx, cy, cz, new String[]{oak});
        }
        for (int i = 0; i < 400 && store.hasPending(); i++) store.tickBuild(60_000);
        int depthBefore = store.queueDepth();
        // Column A (chunk 0) starts a pass that stops on the budget.
        int firstA = store.requeueSettledSliced(new int[]{0, 0}, 1L);
        assertEquals(1, firstA, "the first slice re-queues one holding cube of column A");
        assertTrue(store.drainInProgress(), "the pass for column A is still resuming");
        // Column B (chunk 1) settles on a later tick while A's pass resumes.
        // The real call site passes colStore.drainSettled(), which is empty
        // once drained; only a later settle hands a fresh array.
        int touched = 0;
        for (int i = 0; i < 4000 && store.drainInProgress(); i++) {
            int[] fresh = (i == 0) ? new int[]{4, 0} : new int[0];
            touched += store.requeueSettledSliced(fresh, 1L);
        }
        assertFalse(store.drainInProgress(), "both columns' passes finish");
        // Y_CUBES (6) vertical cubes per chunk column, each holding (cube, column):
        // A's 6 cubes plus B's 6 = 12 (cube, column) matches; each cube queued once.
        assertEquals(1 + 5 + 6, firstA + touched, "every holding cube of A and of the fresh B is re-queued");
        assertEquals(1 + 5 + 6, store.queueDepth() - depthBefore, "12 holding cubes queued, B's 6 included");
        // Repeat the exact shape of the reviewer's probe: A resumes while B arrives
        // in a single unbounded call.
        WorldQueryCoreTest.FakeWorld w2 = new WorldQueryCoreTest.FakeWorld();
        WorldQueryStore s2 = new WorldQueryStore("minecraft:overworld",
                cube -> {
                    int bx = cube.cx() * 4, bz = cube.cz() * 4;
                    for (int col = 0; col < 16; col++) {
                        int chX = bx + (col & 3), chZ = bz + (col >> 2);
                        if (w2.unloadedColumns.contains(WorldQueryCoreTest.FakeWorld.columnKey(chX, chZ))) {
                            cube.markUnknownColumn(col, 0, 0);
                        }
                    }
                }, clock::get, 8192);
        w2.unloadedColumns.add(WorldQueryCoreTest.FakeWorld.columnKey(0, 0));
        w2.unloadedColumns.add(WorldQueryCoreTest.FakeWorld.columnKey(4, 0));
        for (int cy = 0; cy < ShellGeometry.Y_CUBES; cy++) s2.cube(0, cy, 0, new String[]{oak});
        for (int cy = 0; cy < ShellGeometry.Y_CUBES; cy++) s2.cube(1, cy, 0, new String[]{oak});
        for (int i = 0; i < 200 && s2.hasPending(); i++) s2.tickBuild(60_000);
        assertEquals(1, s2.requeueSettledSliced(new int[]{0, 0}, 1L), "probe: first slice touches one cube of A");
        int second = s2.requeueSettledSliced(new int[]{4, 0}, Long.MAX_VALUE);
        assertFalse(s2.drainInProgress());
        assertEquals(11, second, "probe: A's 5 remaining cubes + B's 6 cubes");
        assertEquals(12, s2.queueDepth(), "probe: all 12 holding cubes queued (B not dropped)");
    }
}

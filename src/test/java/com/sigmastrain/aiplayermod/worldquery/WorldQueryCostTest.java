package com.sigmastrain.aiplayermod.worldquery;

import org.junit.jupiter.api.Test;

import java.util.List;
import java.util.concurrent.atomic.AtomicLong;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * Send-back defect 3 (row b30a585b): the read cost of one query call on the
 * server thread (1,535 ms cold absent, 1,373–2,378 ms partial hit). The tests
 * here count block reads and deflate calls per query — not wall time — so
 * they fail deterministically on 94396a8 where:
 * <ul>
 *   <li>every cube was deflated per target per query
 *       ({@code zlibBytesAll} → {@link CoarseCube#zlibSize} on the call path);</li>
 *   <li>{@code nearestInCell} read the full 8³ cell (up to 512 reads) for every
 *       hit cell of every shell, with no nearest-first stop;</li>
 *   <li>the shell walk kept scanning the far shells after a hit
 *       ({@code shellSequence(64)} always ran 64..512).</li>
 * </ul>
 */
class WorldQueryCostTest {

    private static final String OAK = WorldQueryCoreTest.OAK;
    private static final String IRON = WorldQueryCoreTest.IRON;

    private static CoarseQuery.Answer query(WorldQueryStore store, WorldQueryCoreTest.FakeWorld world,
                                            int ox, int oz, int radius, String[] targets,
                                            CoarseQuery.Stats stats) {
        return CoarseQuery.run(ox, oz, radius, targets,
                (cx, cy, cz, t) -> store.cube(cx, cy, cz, t),
                (x, y, z, t) -> targets[t].equals(world.fineAt(x, y, z)),
                store::pending, 0L, null, stats);
    }

    private static void buildAll(WorldQueryStore store, int max) {
        for (int i = 0; i < max && store.hasPending(); i++) store.tickBuild(60_000);
    }

    // ── >2.8-1fe0285 F3: a start at or above 512 walks the ladder from 32 ────

    @Test
    void a_512_start_finds_a_target_at_47_the_way_a_64_start_does() {
        // F3: at 1fe0285 shellSequence(512) was {512}, so a target 47 blocks
        // east of the origin was never read (nearest: null, 200 pending).
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(47, 70, 0, OAK);
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                world::fillCube, clock::get, 8192);
        String[] targets = {OAK};
        query(store, world, 0, 0, 512, targets, null);
        buildAll(store, 5000);

        CoarseQuery.Answer ans = query(store, world, 0, 0, 512, targets, null);
        CoarseQuery.TargetResult r = ans.targets().get(OAK);
        assertNotNull(r.nearest(), "a target at 47 inside the 512 box is found, not nearest: null");
        assertEquals(47, r.nearest().x());
        assertEquals(64, r.nearest().shell(), "the hit is reported in the 64 shell, its own shell");
        // Run 13 §12h.1: the walk ends at the hit shell — the shell list is
        // 32, 64 only; 128/256/512 are neither walked nor reported.
        assertEquals(2, r.shells().size(), "the walk ends at the hit shell: 32, 64");
        assertEquals(32, r.shells().get(0).radius());
        assertEquals(64, r.shells().get(1).radius());
    }

    // ── 15:03Z blockers: nested-shell agreement and incomplete-vs-empty ─────

    @Test
    void a_larger_search_includes_what_a_smaller_one_finds() {
        // Lead 15:03Z: results disagreed by size (a 128 search came back empty for
        // the ore a 64 search found 14 blocks away; a 256 search missed stone at
        // the bot's own position). On a settled store every radius must agree on a
        // hit inside the smaller radius. Mutant: a shell that skips the inner ring
        // or a hit signalled only in one radius's answer.
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(14, 70, 0, IRON);   // inside the 32 shell (14 blocks away)
        world.put(-4, 70, 3, OAK);    // at the bot's own column
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                world::fillCube, clock::get, 8192);
        String[] both = {OAK, IRON};
        query(store, world, 0, 0, 256, both, null);
        buildAll(store, 20000);

        for (int radius : new int[]{32, 64, 128, 256}) {
            CoarseQuery.Answer ans = query(store, world, 0, 0, radius, both, null);
            CoarseQuery.TargetResult iron = ans.targets().get(IRON);
            CoarseQuery.TargetResult oak = ans.targets().get(OAK);
            assertNotNull(iron.nearest(), "iron at 14 must be found at radius " + radius);
            assertEquals(14, iron.nearest().x(), "iron x at radius " + radius);
            assertEquals(0, iron.nearest().z(), "iron z at radius " + radius);
            assertNotNull(oak.nearest(), "oak at the bot's column must be found at radius " + radius);
            assertTrue(iron.built(), "the answer is complete at radius " + radius);
        }
    }

    @Test
    void an_incomplete_answer_is_never_reported_as_a_complete_empty_one() {
        // Lead 15:03Z: "or the answers are reporting incomplete as empty". When a
        // shell holds a pending cube, the answer must be built=false (incomplete)
        // and must not drop the pending shell's hit silently as "none found".
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(14, 70, 0, IRON);
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                world::fillCube, clock::get, 8192);
        String[] targets = {IRON};
        query(store, world, 0, 0, 128, targets, null);
        buildAll(store, 20000);
        CoarseQuery.Answer before = query(store, world, 0, 0, 128, targets, null);
        assertTrue(before.targets().get(IRON).built(), "settled store: complete");
        assertEquals(14, before.targets().get(IRON).nearest().x());

        // Dirty a cube in the 32 shell (origin cube) so its shell is pending again.
        store.markDirty(0, 1, 0);
        CoarseQuery.Answer ans = query(store, world, 0, 0, 128, targets, null);
        CoarseQuery.TargetResult r = ans.targets().get(IRON);
        assertFalse(r.built(), "a pending shell makes the answer incomplete, not empty");
        boolean pendingShell = r.shells().stream().anyMatch(CoarseQuery.ShellHit::pending);
        assertTrue(pendingShell, "the pending shell is reported pending");
    }

    // ── >2.8-1fe0285 F5: the build queue drains ──────────────────────────────

    @Test
    void a_cold_512_box_index_settles_within_its_reverify_interval() {
        // F4: at 1fe0285 the index never settled (pending stayed 3/3 after
        // 20 s). The queue of the 512 box (1,734 cubes) must drain within the
        // 100-tick re-verify interval, so a steady state re-queues only a
        // slice per tick and the index reaches pending 0.
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(47, 70, 0, OAK);
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                world::fillCube, clock::get, 8192);
        String[] targets = {OAK};
        query(store, world, 0, 0, 512, targets, null);
        int cold = store.queueDepth();
        assertEquals(1734, cold, "the 512 box is the 1,734-cube cold box");

        int ticks = 0;
        int maxPerTick = 0;
        while (store.hasPending() && ticks < WorldQueryStore.REVERIFY_TICKS) {
            int before = store.queueDepth();
            store.tickBuild(100_000); // build until the queue is empty, one tick's worth at most
            int done = before - store.queueDepth();
            if (done > maxPerTick) maxPerTick = done;
            ticks++;
        }
        assertFalse(store.hasPending(),
                "the cold 512 box must settle (pending 0) before the re-verify interval: "
                        + store.queueDepth() + " still queued after " + ticks + " ticks");
        // Each cube costs at most ~50 us of build work here, so 2 ms/tick is
        // at least ~40 cubes; the limit is generous so a slower box still passes.
        assertTrue(maxPerTick >= 8, "the tick budget builds a batch per tick, saw " + maxPerTick);
        assertTrue(ticks < WorldQueryStore.REVERIFY_TICKS,
                "1,734 cubes must not take the full re-verify interval: " + ticks + " ticks");
    }

    // ── 3a: a query never deflates ───────────────────────────────────────────

    @Test
    void a_query_call_never_deflates_a_mask_and_the_second_run_costs_the_same() {
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(10, 70, 5, OAK);
        world.put(-40, 70, 20, OAK);
        world.put(30, 64, -30, IRON);
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                world::fillCube, clock::get, 8192);
        String[] targets = {OAK, IRON};
        // Build the whole 64 shell once (the store primes each cube's cache at build).
        query(store, world, 0, 0, 64, targets, null);
        buildAll(store, 5000);
        clock.addAndGet(1000);

        CoarseCube.resetDeflateCount();
        CoarseQuery.Answer first = query(store, world, 0, 0, 64, targets, null);
        assertEquals(0, CoarseCube.deflateCount(),
                "a query call must read the cached mask bytes, never deflate on the call path");
        assertTrue(first.plainBytes() > 0, "bytes must come from the cache");

        CoarseCube.resetDeflateCount();
        CoarseQuery.Answer second = query(store, world, 0, 0, 64, targets, null);
        assertEquals(0, CoarseCube.deflateCount(), "second run: still no deflate");
        assertEquals(first.plainBytes(), second.plainBytes(),
                "the reported bytes are the cached values, unchanged between runs");
    }

    @Test
    void the_store_primed_each_cubes_byte_cache_when_it_was_built() {
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(10, 70, 5, OAK);
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                world::fillCube, clock::get, 8192);
        String[] targets = {OAK};
        CoarseCube.resetDeflateCount();
        query(store, world, 0, 0, 32, targets, null);
        buildAll(store, 2000);
        int afterBuild = CoarseCube.deflateCount();
        assertTrue(afterBuild > 0, "the build path measures the masks once per cube");
        // The measurement happened at build time, not on the call: a call after
        // the build adds zero deflates.
        CoarseCube.resetDeflateCount();
        query(store, world, 0, 0, 32, targets, null);
        assertEquals(0, CoarseCube.deflateCount());
    }

    // ── >2.8-1fe0285 F2: the route query is bounded by the 400 ms cap ────────

    @Test
    void the_route_query_bound_is_the_400_ms_cap_not_the_50_ms_direct_bound() {
        // F2: HttpApiServer.queryFuture called the 4-arg query() (50 ms direct
        // bound); a cut-off there became BoundedWait.Timeout(400) at ~90 ms
        // wall. The route path resolves its bound through boundMsFor(true) =
        // WORLD_QUERY_CAP_MS (400); the behaviour path stays at DIRECT_BOUND_MS
        // (50) and a zero/negative bound is never "no bound" on the route.
        assertEquals(50L, WorldQueryService.DIRECT_BOUND_MS);
        assertEquals(WorldQueryService.ROUTE_BOUND_MS, WorldQueryService.boundMsFor(true, 0),
                "route path: the 400 ms cap, not 50");
        assertEquals(50L, WorldQueryService.boundMsFor(false, 0),
                "behaviour path: the 50 ms direct bound");
        assertEquals(400L, WorldQueryService.boundMsFor(true, -1), "negative: the route cap");
        assertEquals(50L, WorldQueryService.boundMsFor(false, -1), "negative: the direct bound");
        assertEquals(400L, WorldQueryService.boundMsFor(true, 400));
        // The constant the route uses is the route's own cap.
        assertEquals(400L, WorldQueryService.ROUTE_BOUND_MS);
    }

    // ── >2.8-1fe0285 F4: a built shell with no target bit reads no blocks ────

    @Test
    void an_empty_shell_does_not_read_fine_blocks_beyond_its_own_bits() {
        // F4: on a cold store the 512 shell is pending and answers built:false.
        // Once the shell is built with a target bit in one cube, the fine
        // layer is only read for that target's candidate cells — never for the
        // cubes whose mask has no bit for it.
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(47, 70, 0, OAK);
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                world::fillCube, clock::get, 8192);
        String[] targets = {OAK};
        query(store, world, 0, 0, 64, targets, null);
        buildAll(store, 5000);

        CoarseQuery.Stats stats = new CoarseQuery.Stats();
        CoarseQuery.Answer ans = query(store, world, 0, 0, 64, targets, stats);
        assertNotNull(ans.targets().get(OAK).nearest());
        // One 8³ cell holds at most 512 positions; the nearest-first stop ends
        // the scan at the first hit cell. At 1fe0285 every candidate cell of
        // every cube in the shell was read.
        assertTrue(stats.blockReads() <= 512,
                "one hit cell: at most 512 fine reads, saw " + stats.blockReads());
    }

    // ── 3b: fine reads are nearest-first and stop at the best hit ────────────

    @Test
    void fine_reads_stop_after_the_nearest_confirmed_hit_and_do_not_scan_the_cell_far_out() {
        // One target block in a cell at the origin's cell. The cell is 8³
        // (up to 512 reads) and further cells at equal distance in other
        // shells are candidate cells too. At 94396a8 every candidate cell of
        // every shell was read: nearestInCell read the whole 512-block cell
        // and the 64 shell re-read the same border cube.
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(0, 70, 0, OAK);      // in the origin cell (cell origin 0,64,0): 0 blocks away
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                world::fillCube, clock::get, 8192);
        String[] targets = {OAK};
        query(store, world, 0, 0, 64, targets, null);
        buildAll(store, 5000);
        clock.addAndGet(1000);

        CoarseQuery.Stats stats = new CoarseQuery.Stats();
        CoarseQuery.Answer ans = query(store, world, 0, 0, 64, targets, stats);
        CoarseQuery.TargetResult tr = ans.targets().get(OAK);
        assertNotNull(tr.nearest());
        assertEquals(0, tr.nearest().x());
        // The walk is settled at the first shell with a hit: run 13d, radius 64
        // walks [32, 64], and the origin cell is in the 32 shell.
        assertEquals(32, tr.nearest().shell());
        // One cell of 8³ is the most a settled hit can cost: the candidate
        // cell read is the whole cell plus any equal-distance cell in the same
        // shell. Far shells are not scanned.
        assertTrue(stats.blockReads() <= 512,
                "settled at the first hit: one 8³ cell of reads at most, got " + stats.blockReads());
        // Run 13 §12h.1: the walk ends at the hit shell — the shell list is
        // [32] only; 64 is neither walked nor reported pending.
        assertEquals(1, stats.shellsScanned(), "radius 64 with a hit in its 32 shell walks only the 32 shell");
        assertEquals(1, tr.shells().size(), "no later shell objects after the settled hit");
        assertFalse(stats.cutOff());
    }

    @Test
    void a_hit_in_the_first_shell_does_not_scan_the_later_shells() {
        // start 16 → shells [16, 32, 64, 128, 256, 512]. A hit inside ring 16
        // settles the target; the 512-wide ladder must not read lives for the
        // remaining shells (at 94396a8 6 shells were scanned and every hit
        // cell was read in each shell where the border cube repeated).
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(5, 70, 5, OAK);       // ring 16
        world.put(300, 70, 300, OAK);   // far out, only in the 512 shell: a walk that
        // did not settle would read this cell in the last shell and report a hit there
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                world::fillCube, clock::get, 8192);
        String[] targets = {OAK};
        query(store, world, 0, 0, 16, targets, null);
        buildAll(store, 5000);
        clock.addAndGet(1000);

        CoarseQuery.Stats stats = new CoarseQuery.Stats();
        CoarseQuery.Answer ans = query(store, world, 0, 0, 16, targets, stats);
        CoarseQuery.TargetResult tr = ans.targets().get(OAK);
        assertNotNull(tr.nearest());
        assertEquals(16, tr.nearest().shell());
        assertEquals(0, tr.firstShell());
        // The walk stops at the hit shell: only that shell's candidate cells
        // are read; the 32/64/128/256/512 shells pay no fine reads.
        assertTrue(stats.blockReads() <= 512,
                "a near hit must not pay for the far shells: reads=" + stats.blockReads());
        // Run 13 §12h.1: the walk ends at the hit shell — the 32/64/128/256/512
        // shells are neither walked nor reported.
        assertEquals(1, tr.shells().size(), "the walk ends at the hit shell (16 only)");
    }

    @Test
    void an_absent_target_over_the_whole_512_ladder_reads_no_blocks() {
        // Absent target: the masks are all empty, so there are no candidate
        // cells and zero live reads; the check is bounded by the masks alone.
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(500, 70, 500, OAK);   // oak exists far away, iron is absent everywhere
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                world::fillCube, clock::get, 8192);
        String[] targets = {IRON};
        // Warm the whole 512 ladder: every cube of the 512 box is built.
        query(store, world, 0, 0, 512, targets, null);
        buildAll(store, 5000);
        clock.addAndGet(1000);

        CoarseCube.resetDeflateCount();
        CoarseQuery.Stats stats = new CoarseQuery.Stats();
        CoarseQuery.Answer ans = query(store, world, 0, 0, 64, targets, stats);
        assertEquals(0, stats.blockReads(), "an absent target's empty masks select no candidate cells");
        assertEquals(0, CoarseCube.deflateCount(), "absent query deflates nothing on the call path");
        assertNull(ans.targets().get(IRON).nearest());
        // Built masks only: the shell answered, and the bytes are the cache's.
        assertTrue(ans.plainBytes() > 0);
    }

    @Test
    void a_distant_single_hit_bounds_reads_to_the_candidate_cells_before_it() {
        // A hit at distance d in the first non-empty shell: the nearest-first
        // order visits only candidate cells whose nearest possible point is
        // within d — never the whole shell.
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(20, 70, 0, OAK);      // ~20 blocks out, in shell 32 from start 0
        world.put(60, 70, 0, OAK);      // farther, same shell family (its own cell)
        world.put(-60, 70, 0, OAK);     // another far hit cell in the same shell
        world.put(0, 70, 60, OAK);      // and another
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                world::fillCube, clock::get, 8192);
        String[] targets = {OAK};
        query(store, world, 0, 0, 64, targets, null);
        buildAll(store, 5000);
        clock.addAndGet(1000);

        CoarseQuery.Stats stats = new CoarseQuery.Stats();
        CoarseQuery.Answer ans = query(store, world, 0, 0, 64, targets, stats);
        CoarseQuery.TargetResult tr = ans.targets().get(OAK);
        assertNotNull(tr.nearest());
        assertEquals(20, tr.nearest().x());
        // Candidate cells whose nearest point is <= 20 from the origin: the
        // cells containing the origin (minD2 0) and the cells spanning x=...20.
        // A whole 64-ring has 24 cubes × cells; reading every hit cell of every
        // shell at 94396a8 cost far more than this bound.
        assertTrue(stats.blockReads() <= 512,
                "nearest-first stop bounds the reads to the cells nearer than the hit: " + stats.blockReads());
    }

    // ── 3c: pending shells are not live-scanned ─────────────────────────────

    @Test
    void a_shell_whose_cubes_are_not_built_is_pending_with_no_live_reads() {
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(0, 70, 0, OAK);
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                world::fillCube, clock::get, 8192);
        String[] targets = {OAK};
        // Do NOT build: the store is a cold store. The query must queue the
        // cubes and report pending shells — it must not build or read lives.
        CoarseQuery.Stats stats = new CoarseQuery.Stats();
        CoarseQuery.Answer ans = query(store, world, 0, 0, 64, targets, stats);
        CoarseQuery.TargetResult tr = ans.targets().get(OAK);
        assertNull(tr.nearest());
        assertEquals(0, stats.blockReads(), "a pending shell answers with no live block reads");
        assertTrue(tr.shells().get(0).pending(), "the cold store's shell is pending, not absent");
        assertFalse(tr.shells().get(0).built());
        assertTrue(ans.pendingAny());
        assertTrue(store.queueDepth() > 0, "the call queued the cubes for the background builder");
        assertTrue(store.size() == 0, "the call never built a cube synchronously");
    }

    // ── 4: the call is time-bounded (direct behaviour path) ──────────────────

    @Test
    void a_spent_bound_ends_the_shell_walk_and_flags_the_answer_cut_off() {
        // A fake clock: the first reading is t0, the next readings are 60 ms
        // later — past a 50 ms bound. The walk must stop before the second
        // shell and mark the answer cut-off (the caller falls back to its scan;
        // a cut-off answer is never a "none").
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(300, 70, 300, OAK);      // far out, only findable in the 512 shell
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                world::fillCube, clock::get, 8192);
        String[] targets = {OAK};
        query(store, world, 0, 0, 16, targets, null);
        buildAll(store, 5000);
        clock.addAndGet(1000);

        // The first reading is t0, the second closes the first shell, the third
        // (the check before the second shell) is already past the bound.
        AtomicLong calls = new AtomicLong();
        CoarseQuery.Ticker ticker = () -> calls.getAndIncrement() < 2 ? 0L : 60_000_000L;
        CoarseQuery.Stats stats = new CoarseQuery.Stats();
        CoarseQuery.Answer cut = CoarseQuery.run(0, 0, 16, targets,
                (cx, cy, cz, t) -> store.cube(cx, cy, cz, t),
                (x, y, z, t) -> targets[t].equals(world.fineAt(x, y, z)),
                store::pending, 50L, ticker, stats);
        assertTrue(cut.cutOff(), "a bound-expired answer is flagged cut-off");
        assertTrue(cut.partial(), "a cut-off answer is an incomplete answer (run 13c)");
        assertEquals(1, stats.shellsScanned(), "the walk stops before paying for the remaining shells");
        assertEquals(6, cut.targets().get(OAK).shells().size(),
                "every ladder shell is listed; the unwalked ones are pending");
        assertNull(cut.targets().get(OAK).nearest(), "a cut-off answer claims no hit");

        // With no bound the same fixture finds the target in the 512 shell.
        CoarseQuery.Answer full = query(store, world, 0, 0, 16, targets, null);
        assertFalse(full.cutOff());
        assertNotNull(full.targets().get(OAK).nearest());
        assertEquals(512, full.targets().get(OAK).nearest().shell());
    }

    @Test
    void an_already_spent_bound_is_checked_before_the_shell_ladder_is_selected() {
        // B2: shellSequence(start) must not run past an expired bound. The
        // ticker's second reading is already past a 50 ms bound, so the walk
        // must stop before selecting any shell: no shell scanned, no blocks
        // read, the answer is cut off.
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(300, 70, 300, OAK);
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                world::fillCube, () -> 1000L, 8192);
        String[] targets = {OAK};
        query(store, world, 0, 0, 64, targets, null);
        buildAll(store, 5000);

        AtomicLong calls = new AtomicLong();
        CoarseQuery.Ticker ticker = () -> calls.getAndIncrement() < 1 ? 0L : 60_000_000L;
        CoarseQuery.Stats stats = new CoarseQuery.Stats();
        CoarseQuery.Answer cut = CoarseQuery.run(0, 0, 64, targets,
                (cx, cy, cz, t) -> store.cube(cx, cy, cz, t),
                (x, y, z, t) -> targets[t].equals(world.fineAt(x, y, z)),
                store::pending, 50L, ticker, stats);
        assertTrue(cut.cutOff(), "a bound already spent at t0 is flagged cut-off");
        assertEquals(0, stats.shellsScanned(), "the ladder is not walked past an expired bound");
        assertEquals(0, stats.blockReads(), "no block is read after the bound");
        assertNull(cut.targets().get(OAK).nearest(), "a cut-off answer claims no hit");
    }

    @Test
    void the_direct_behaviour_path_is_always_time_bounded() {
        // B2: the direct behaviour path (WorldQueryService.runBounded) carries a
        // real default bound — DIRECT_BOUND_MS — and a zero bound means "use the
        // default", never "no bound". A ticker that jumps past the bound makes
        // runBounded return null (cut off, caller falls back to its scan).
        // Mutant: DIRECT_BOUND_MS = 0 would leave runBounded unbounded and it
        // would return the full answer instead of null.
        assertTrue(WorldQueryService.DIRECT_BOUND_MS > 0,
                "the direct behaviour path has a positive default bound: " + WorldQueryService.DIRECT_BOUND_MS);
        assertEquals(WorldQueryService.DIRECT_BOUND_MS, WorldQueryService.directBoundMs(0),
                "a zero bound on the direct path resolves to DIRECT_BOUND_MS, not no bound");
        assertEquals(WorldQueryService.DIRECT_BOUND_MS, WorldQueryService.directBoundMs(-1),
                "a negative bound on the direct path resolves to DIRECT_BOUND_MS");
        assertEquals(25, WorldQueryService.directBoundMs(25), "an explicit positive bound is kept");

        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(300, 70, 300, OAK);
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                world::fillCube, () -> 1000L, 8192);
        String[] targets = {OAK};
        query(store, world, 0, 0, 16, targets, null);
        buildAll(store, 5000);

        // First reading t0, second reading already past DIRECT_BOUND_MS: the
        // walk stops cut off and runBounded reports null (no "none").
        AtomicLong calls = new AtomicLong();
        CoarseQuery.Ticker ticker = () -> calls.getAndIncrement() < 1
                ? 0L : (WorldQueryService.DIRECT_BOUND_MS + 10) * 1_000_000L;
        CoarseQuery.Answer cut = WorldQueryService.runBounded(store,
                (x, y, z, t) -> targets[t].equals(world.fineAt(x, y, z)),
                0, 0, 16, targets, 0, ticker);
        assertNull(cut, "a cut-off direct-path answer is null, never a claimed result");
    }

    @Test
    void a_bound_spent_mid_ring_stops_before_reading_the_rest_of_the_ring() {
        // Lead row 8e868f5c item (b): rare targets were 60–125 ms against the
        // 50 ms direct bound because the ring of a shell could be read whole.
        // The bound is checked before every cube read inside the ring too: a
        // bound spent mid-ring ends the walk right there, the shell is
        // recorded cut off (not built), and no further cube of the ring is read.
        // Mutant: removing the ring-loop bound check reads the whole ring
        // (24 cube calls) before the between-shell check notices.
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(300, 70, 300, OAK);
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                world::fillCube, () -> 1000L, 8192);
        String[] targets = {OAK};
        query(store, world, 0, 0, 16, targets, null);
        buildAll(store, 5000);

        AtomicLong reads = new AtomicLong();
        AtomicLong calls = new AtomicLong();
        // call 1 = t0, call 2 = ladder check (not spent), call 3 = first ring
        // cube check (spent, 60 ms past a 50 ms bound).
        CoarseQuery.Ticker ticker = () -> calls.getAndIncrement() < 2 ? 0L : 60_000_000L;
        CoarseQuery.Stats stats = new CoarseQuery.Stats();
        CoarseQuery.Answer cut = CoarseQuery.run(0, 0, 16, targets,
                (cx, cy, cz, t) -> { reads.incrementAndGet(); return store.cube(cx, cy, cz, t); },
                (x, y, z, t) -> targets[t].equals(world.fineAt(x, y, z)),
                store::pending, 50L, ticker, stats);
        assertTrue(cut.cutOff(), "a bound spent mid-ring flags the answer cut off");
        assertNull(cut.targets().get(OAK).nearest(), "a cut-off answer claims no hit");
        assertEquals(0, reads.get(), "no cube of the ring is read once the bound is spent");
        assertTrue(cut.targets().get(OAK).shells().isEmpty()
                        || !cut.targets().get(OAK).shells().get(0).built(),
                "the cut-off shell is not reported as built");
        assertEquals(1, stats.shellsScanned(), "the walk does not go on to the next shell");
    }

    @Test
    void a_bound_spent_after_the_ring_stops_before_any_block_read() {
        // Same item: a bound spent after the ring's cubes are read (here at the
        // first candidate check) stops before any fine block read and flags
        // the answer cut off. Note: the candidate-build bound check has no
        // observable mutant — the per-cell check right after catches the same
        // state before any read — so this pins the answer, not that line.
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(14, 70, 0, OAK);
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                world::fillCube, () -> 1000L, 8192);
        String[] targets = {OAK};
        query(store, world, 0, 0, 16, targets, null);
        buildAll(store, 5000);

        AtomicLong calls = new AtomicLong();
        // call 0 = t0, call 1 = ladder check, calls 2..25 = the ring-loop check
        // of the 24 cubes of the 16 shell, call 26 = the candidate-build check
        // (spent, 60 ms past the 50 ms bound).
        CoarseQuery.Ticker ticker = () -> calls.getAndIncrement() < 26 ? 0L : 60_000_000L;
        CoarseQuery.Stats stats = new CoarseQuery.Stats();
        CoarseQuery.Answer cut = CoarseQuery.run(0, 0, 16, targets,
                (cx, cy, cz, t) -> store.cube(cx, cy, cz, t),
                (x, y, z, t) -> targets[t].equals(world.fineAt(x, y, z)),
                store::pending, 50L, ticker, stats);
        assertTrue(cut.cutOff(), "a bound spent in the candidate build flags the answer cut off");
        assertEquals(0, stats.blockReads(), "no fine block is read after the bound");
        assertNull(cut.targets().get(OAK).nearest(), "a cut-off answer claims no hit");
        assertFalse(cut.targets().get(OAK).built(), "a cut-off answer is not complete");
    }

    @Test
    void a_shell_cut_off_mid_scan_is_listed_pending_with_no_hit_in_the_partial_answer() {
        // Run 13c reviewer B2: a shell the walk cuts off after its ring load
        // (here in the candidate-build loop of the 16 shell) keeps no built
        // record: the incomplete answer must list it built:false,
        // pending:true, nearest:null (and the JSON "pending":true), exactly
        // like every other shell the walk did not finish.
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(14, 70, 0, OAK); // a candidate inside the 16 shell
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                world::fillCube, () -> 1000L, 8192);
        String[] targets = {OAK};
        query(store, world, 0, 0, 16, targets, null);
        buildAll(store, 5000);

        AtomicLong calls = new AtomicLong();
        // call 0 = t0, call 1 = ladder check, calls 2..25 = the 24 ring-cube
        // checks, call 26 = the candidate-build check (spent, 60 ms past 50).
        CoarseQuery.Ticker ticker = () -> calls.getAndIncrement() < 26 ? 0L : 60_000_000L;
        CoarseQuery.Stats stats = new CoarseQuery.Stats();
        CoarseQuery.Answer cut = CoarseQuery.run(0, 0, 16, targets,
                (cx, cy, cz, t) -> store.cube(cx, cy, cz, t),
                (x, y, z, t) -> targets[t].equals(world.fineAt(x, y, z)),
                store::pending, 50L, ticker, stats);
        assertTrue(cut.cutOff(), "the bound was spent mid-scan: cut off");
        assertTrue(cut.partial(), "a cut-off answer is partial");
        List<CoarseQuery.ShellHit> sh = cut.targets().get(OAK).shells();
        assertEquals(6, sh.size(), "the whole ladder inside the radius is listed: " + sh);
        for (CoarseQuery.ShellHit h : sh) {
            assertFalse(h.built(), "shell " + h.radius() + " has no built record: " + h);
            assertTrue(h.pending(), "shell " + h.radius() + " is listed pending: " + h);
            assertNull(h.nearest(), "a pending shell claims no hit: " + h);
        }
        assertFalse(cut.targets().get(OAK).built(), "the target is not built");
        assertNull(cut.targets().get(OAK).nearest(), "no confirmed hit before the cut");
        String json = WorldQueryJson.answer(cut).toString();
        assertTrue(json.contains("\"partial\":true"), "partial:true on the wire: " + json);
        assertFalse(json.contains("\"pending\":false"), "no shell is pending:false: " + json);
    }

    @Test
    void tick_accounting_emits_one_line_per_5s_window_with_an_active_tick_and_none_when_idle() {
        // Lead 17:54Z (b): every 5 s while a build or search is active, one line
        // with avg/max tick ms, cubes built, columns read, pending. Idle windows
        // emit nothing; a window carries the sums of the ticks it saw.
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest(); // reset the accumulated window counters a prior test may have left
        svc.accountingLines().clear();
        long t0 = 1_000_000_000L;
        svc.accWindowStartForTest(t0);
        long interval = WorldQueryService.ACCOUNTING_INTERVAL_NS;
        svc.recordTickAccounting(1_000_000L, 1, 0, 5, t0 + 1_000_000L);
        svc.recordTickAccounting(3_000_000L, 0, 4, 4, t0 + 2_000_000L);
        svc.recordTickAccounting(0L, 0, 0, 4, t0 + 3_000_000L); // idle tick: no active work, no line
        assertTrue(svc.accountingLines().isEmpty(), "no line before the 5 s window ends");
        svc.recordTickAccounting(0L, 0, 0, 4, t0 + interval); // window roll-over, idle
        assertEquals(1, svc.accountingLines().size(), "one line at the 5 s roll-over");
        WorldQueryService.Accounting a = svc.accountingLines().get(0);
        assertEquals(2, a.activeTicks, "two active ticks (the idle tick is not counted)");
        assertEquals(2_000_000L, a.avgNs, "avg over active ticks: (1+3)/2 ms");
        assertEquals(3_000_000L, a.maxNs, "max over active ticks");
        assertEquals(1, a.cubesBuilt, "cubes built in the window");
        assertEquals(4, a.columnsRead, "columns read in the window");
        assertEquals(4, a.pending, "pending at the line");
        // Next window: entirely idle -> no line.
        svc.recordTickAccounting(0L, 0, 0, 0, t0 + 2 * interval);
        assertEquals(1, svc.accountingLines().size(), "an idle 5 s window emits nothing");
        svc.accountingLines().clear();
    }

    @Test
    void a_search_walk_is_an_active_event_in_the_same_5s_accounting_window() {
        // Lead 17:54Z (b): "while a build or search is active". A query tick that
        // spent its time in the server-thread walk (dispatchWorldQuery ->
        // server.execute -> query) and built nothing must still appear in
        // max_ms of the next accounting line.
        WorldQueryService svc = WorldQueryService.get();
        svc.accountingLines().clear();
        long t0 = 2_000_000_000L;
        svc.accWindowStartForTest(t0);
        long interval = WorldQueryService.ACCOUNTING_INTERVAL_NS;
        svc.recordSearchAccounting(90_000_000L, 12, t0 + 1_000_000L); // a 90 ms walk, 12 cubes pending
        assertTrue(svc.accountingLines().isEmpty(), "no line before the 5 s window ends");
        svc.recordSearchAccounting(0L, 12, t0 + interval); // roll-over tick, walk elapsed 0 (to flush)
        assertEquals(1, svc.accountingLines().size(), "one line at the 5 s roll-over");
        WorldQueryService.Accounting a = svc.accountingLines().get(0);
        assertEquals(1, a.activeTicks, "the 90 ms walk is one active event");
        assertEquals(90_000_000L, a.maxNs, "the walk's wall time is the window's max");
        assertEquals(0, a.cubesBuilt, "the walk built nothing");
        assertEquals(12, a.pending, "pending at the line");
        svc.accountingLines().clear();
    }

    // ── Reviewer 20:31Z blocker: the 5 s accounting wiring through the real paths ──

    @Test
    void a_real_tick_through_the_services_tick_hook_logs_the_accounting_line() {
        // Reviewer mutant E: delete the production recordTickAccounting call in
        // tickUnguarded -> every existing test stayed green because they call
        // recordTickAccounting directly. This test drives the real tick hook on
        // a WorldQueryStore with the real stepper: one cube builds, and the
        // service's Accounting line shows the active tick, the cube built, the
        // pending count and columns_read.
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        svc.accountingLines().clear();
        long t0 = 5_000_000_000L;
        svc.accWindowStartForTest(t0);
        WorldQueryGhostLoadTest.FakeColumnSource view = new WorldQueryGhostLoadTest.FakeColumnSource();
        WorldQueryStore store = svc.newStore("minecraft:overworld", view, null, () -> 0L);
        store.cube(0, 1, 0, new String[]{OAK});
        svc.putStoreForTest("minecraft:overworld", store);
        // Drive the real tick hook (no MinecraftServer needed): every tick now
        // runs tickBuild, then the production accounting call for the tick.
        // Keep ticking while the cube is queued OR cut off mid-slice: a cold
        // JIT can make the first 2 ms slice stop before slot 64, and the
        // cube then waits in progress for the next tick (hasPending() alone
        // goes false as soon as the cube is promoted to in-progress).
        // The window start is re-armed before every tick: a tick that built
        // nothing (cut off mid-slice) flushes and RESETS the 5 s window, so a
        // fixed start would be gone by the tick that actually builds the cube.
        // The cube must actually finish: the guard bug (reviewer B2) left it
        // in progress forever while this loop quietly stopped, so a line from
        // a later tick could pass the assertions below.
        for (int i = 0; i < 100 && (store.hasPending() || store.hasInProgress()); i++) {
            svc.accWindowStartForTest(System.nanoTime() - WorldQueryService.ACCOUNTING_INTERVAL_NS - 1_000_000L);
            svc.tickUnguarded(k -> true);
        }
        assertFalse(store.hasPending() || store.hasInProgress(),
                "tickUnguarded finished the cube (reviewer B2: a cut-off cube must be continued, not skipped)");
        assertFalse(svc.accountingLines().isEmpty(),
                "a real tick through tickUnguarded emits the accounting line (mutant E: none)");
        WorldQueryService.Accounting a = svc.accountingLines().get(0);
        assertTrue(a.cubesBuilt >= 1, "the tick built the queued cube");
        assertTrue(a.activeTicks >= 1, "the active tick is counted");
        svc.accountingLines().clear();
        svc.clearForTest();
    }

    @Test
    void a_cube_cut_off_mid_slice_is_continued_by_the_next_tickUnguarded_with_nothing_else_queued() {
        // Reviewer B2: tickUnguarded skipped a store with queueDepth() == 0,
        // but queueDepth() is queued.size() only — a cube cut off mid-slice is
        // held in inProgressKey and would never be continued. The stepper
        // clock here is deterministic: the first slice starts at 0 and every
        // later read is at 5 ms (past the 2 ms tick budget), so the slice
        // stops at its first budget check (after slot 0) with nothing else
        // queued; then the clock is flat at 5 ms, so the next tick's slice
        // (start 5 ms, every check 5 ms) finishes the cube. Mutant: the old
        // `queueDepth() == 0` guard leaves the cube in progress after tick 1
        // and tick 2 never calls tickBuild.
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        svc.accountingLines().clear();
        int[] slotCalls = {0};
        WorldQueryService.LoadedColumns counted = (cx, cy, cz) -> new WorldQueryService.LoadedChunks() {
            @Override public boolean columnLoaded(int col, int row) { slotCalls[0]++; return true; }
            @Override public net.minecraft.world.level.chunk.LevelChunkSection section(int col, int row, int s) { return null; }
            @Override public WorldQueryService.SectionData sectionData(int col, int row, int s) { return null; }
            @Override public int minSection() { return 4; }
        };
        int[] reads = {0};
        CoarseQuery.Ticker stepperClock = () -> (reads[0]++ == 0) ? 0L : 5_000_000L;
        CoarseQuery.Ticker ticker = () -> 0L; // the tick's budget start and elapsed: always 0
        WorldQueryStore.ResumableBuilder stepper = WorldQueryService.stepperFor(counted, null, stepperClock, null, null);
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                WorldQueryService.columnsFor(counted), stepper, () -> 0L, WorldQueryStore.MAX_CUBES, ticker);
        store.cube(0, 1, 0, new String[]{OAK});
        svc.putStoreForTest("minecraft:overworld", store);

        svc.tickUnguarded(k -> true); // dequeues the cube; the slice is cut off after slot 0
        assertTrue(store.hasInProgress(), "the first tick's slice was cut off mid-cube (deterministic clock)");
        assertEquals(0, store.queueDepth(), "nothing else is queued");
        int afterTick1 = slotCalls[0];
        assertEquals(1, afterTick1, "the first slice fed 1 of the 64 slots");
        svc.tickUnguarded(k -> true); // must continue the in-progress cube
        assertFalse(store.hasInProgress(),
                "the next tick continued the in-progress cube to the end (reviewer B2: old guard leaves it in progress)");
        assertFalse(store.hasPending(), "the cube is whole and stored");
        assertEquals(64, slotCalls[0], "all 64 section slots were fed across the two ticks");
        svc.accountingLines().clear();
        svc.clearForTest();
    }

    @Test
    void a_real_search_through_the_services_query_hook_folds_the_walk_into_the_accounting() {
        // Reviewer mutant E (second call site): delete the recordSearchAccounting
        // call -> the walk never appears in the window. This test drives the
        // real query body behind query(ServerLevel, ...) and asserts the walk is
        // an active event in the window's max_ms, with finder 0 cubes.
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        svc.accountingLines().clear();
        long t0 = 6_000_000_000L;
        svc.accWindowStartForTest(t0);
        WorldQueryStore store = svc.newStore("minecraft:overworld",
                new WorldQueryGhostLoadTest.FakeColumnSource(), null, () -> 0L);
        svc.queryStore(store, (x, y, z, t) -> false, 0, 0, 16, new String[]{OAK}, 400L);
        // queryStore's finally folded the walk into the window; a roll-over
        // call flushes the 5 s window.
        svc.recordSearchAccounting(0L, 0, t0 + WorldQueryService.ACCOUNTING_INTERVAL_NS);
        assertEquals(1, svc.accountingLines().size(),
                "the real query hook emits the accounting line (mutant E: none)");
        WorldQueryService.Accounting a = svc.accountingLines().get(0);
        assertEquals(0, a.cubesBuilt, "the search built nothing");
        assertTrue(a.activeTicks >= 1, "the search walk is an active event");
        assertTrue(a.maxNs > 0L, "the walk's wall time is the window's max");
        svc.accountingLines().clear();
        svc.clearForTest();
    }

    @Test
    void the_production_store_factory_passes_the_live_column_sink() {
        // Reviewer mutant F: pass null instead of liveColumnsRead::addAndGet at
        // the factory call -> every test stayed green. The store the production
        // factory builds must carry that sink; invoking it must count in the
        // service's live read counter, which the next tick's line reports as
        // columns_read.
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        svc.accountingLines().clear();
        long t0 = 7_000_000_000L;
        svc.accWindowStartForTest(t0);
        WorldQueryStore store = svc.newStore("minecraft:overworld",
                new WorldQueryGhostLoadTest.FakeColumnSource(), null, () -> 1L);
        java.util.function.IntConsumer sink = WorldQueryService.sinkOf(store);
        assertNotNull(sink, "the production store factory passes the service's live-column sink");
        sink.accept(3);
        svc.putStoreForTest("minecraft:overworld", store);
        svc.tickUnguarded(k -> true); // the tick drains the sink into its line
        WorldQueryService.Accounting a = svc.accountingLines().get(0);
        assertEquals(3, a.columnsRead, "the sink's reads land in the line's columns_read");
        svc.accountingLines().clear();
        svc.clearForTest();
    }

    // ── Lead 22:16Z (a): the phase split of the accounting line ──

    @Test
    void the_accounting_line_splits_window_time_by_phase_and_the_phases_add_up() {
        // The 8-arg accounting: drain (requeueUnknownCubes) + build (whole
        // tickBuild, live excluded) + live (loaded-chunk feeds) + query (walk)
        // + other = the window's total work; avg = total / active events. A
        // tick (3 ms: 0.5 drain, 2.2 tickBuild of which 1.2 live → 1.0 build,
        // other = 3.0 - 0.5 - 2.2 = 0.3) plus a 4 ms search walk.
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        svc.accountingLines().clear();
        long t0 = 8_000_000_000L;
        svc.accWindowStartForTest(t0);
        svc.recordTickAccounting(3_000_000L, 1, 0, 0, 500_000L, 2_200_000L, 1_200_000L, t0 + 1_000L);
        svc.recordSearchAccounting(4_000_000L, 0, t0 + 2_000L);
        svc.recordTickAccounting(0L, 0, 0, 0, 0L, 0L, 0L, t0 + WorldQueryService.ACCOUNTING_INTERVAL_NS);
        assertEquals(1, svc.accountingLines().size());
        WorldQueryService.Accounting a = svc.accountingLines().get(0);
        assertEquals(500_000L, a.drainNs, "drain_ms is the requeueUnknownCubes time");
        assertEquals(1_000_000L, a.buildNs, "build_ms excludes live (2.2 - 1.2)");
        assertEquals(1_200_000L, a.liveNs, "live_ms is the loaded-chunk feed time");
        assertEquals(4_000_000L, a.queryNs, "query_ms is the walk time");
        assertEquals(300_000L, a.otherNs, "other_ms is the rest of the tick body (3.0 - 0.5 - 2.2)");
        assertEquals(7_000_000L, a.drainNs + a.buildNs + a.liveNs + a.queryNs + a.otherNs,
                "phases add up to the window's total work (0.5 + 1.0 + 1.2 + 4.0 + 0.3 = 7.0 ms)");
        assertEquals(3_500_000L, a.avgNs, "avg_ms = total / active events (7.0 ms / 2)");
        assertEquals(4_000_000L, a.maxNs, "max_ms is the walk (4 ms)");
        svc.accountingLines().clear();
        svc.clearForTest();
    }

    @Test
    void an_unknown_column_cube_stays_pending_and_a_completed_read_leaves_nothing_in_flight() {
        // Text fix (lead 22:16Z (a)): pending_unknown > 0 with ghost_in_flight
        // bounded does NOT explain a stalled map; what does is that the cube
        // stays pending (hasUnknownColumns) and is rebuilt whole on every
        // landing. One cube whose 16 columns are all unloaded+not-ready requests
        // 16 saved reads; the reads are in flight; when they complete ABSENT
        // (never generated) nothing is in flight and the cube is still pending
        // — not settled yet: only the requeue + rebuild after landing applies
        // markNeverGenerated and settles it.
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        svc.accountingLines().clear();
        long t0 = 10_000_000_000L;
        svc.accWindowStartForTest(t0);
        WorldQueryGhostLoadTest.TestSource ts = new WorldQueryGhostLoadTest.TestSource();
        GhostSource.ColumnStore cs = ts.store();
        WorldQueryGhostLoadTest.FakeColumnSource view = new WorldQueryGhostLoadTest.FakeColumnSource();
        svc.putColumnStoreForTest("minecraft:overworld", cs);
        WorldQueryStore store = svc.newStore("minecraft:overworld", view, cs, () -> 0L);
        store.cube(0, 1, 0, new String[]{OAK});
        svc.putStoreForTest("minecraft:overworld", store);
        // Build the cube whole: a generous build budget lets the real stepper
        // walk all 64 slots in one call (32 ms; the cube is the only one queued).
        store.tickBuild(32);
        assertEquals(16, ts.requested.size(), "all 16 unloaded columns requested a saved read");
        assertEquals(16, WorldQueryService.ghostInFlightOf(cs), "the 16 reads are on the IO worker");
        svc.recordTickAccounting(1_000_000L, 1, 0, 0, 0L, 1_000_000L, 0L, t0 + WorldQueryService.ACCOUNTING_INTERVAL_NS);
        WorldQueryService.Accounting a = svc.accountingLines().get(0);
        assertEquals(16, a.ghostInFlight, "ghost_in_flight counts the reads on the IO worker");
        assertTrue(a.pendingUnknown >= 1, "the cube waiting on its unknown columns is pending_unknown");
        // Complete every read with no saved data (ABSENT): no longer in flight.
        for (var f : ts.futures) f.complete(java.util.Optional.empty());
        assertEquals(0, WorldQueryService.ghostInFlightOf(cs), "completed reads (ABSENT) are not in flight");
        // Before the landing is applied the cube is still recorded unknown.
        assertTrue(store.pending(0, 1, 0, 512), "before the requeue+rebuild the cube still reads pending");
        // The landing applies markNeverGenerated (neverGenerated=true,
        // unknownColumn=false): after the requeue + rebuild the cube settles.
        store.requeueUnknownCubes(cs);
        store.tickBuild(32);
        assertFalse(store.pending(0, 1, 0, 512), "settled after the rebuild: never-generated columns are finished-and-empty");
        assertEquals(16, store.cube(0, 1, 0, new String[]{OAK}).neverGeneratedCount(), "all 16 columns counted never generated");
        svc.accountingLines().clear();
        svc.clearForTest();
    }

    // ── Reviewer B1 on 0d8328c: the live_ms wiring is pinned ────────────────

    @Test
    void a_live_cube_feed_through_the_production_store_reaches_the_accounting_lines_live_ns() {
        // Reviewer B1: liveColumnsReadNs -> liveColumnsReadNsSink -> Stepper.onLiveNs
        // -> Accounting.liveNs had no production-path test; mutant M7b
        // (liveColumnsReadNsSink() -> null) passed the whole suite and would make
        // live_ms read 0 in production (build_ms absorbing the live time).
        // Drive the real factory (newStore) + real stepper + real tickUnguarded on
        // a cube whose 16 columns are all loaded and all-air, so every one of its
        // 64 section slots is a live feed: liveNs must be > 0, the live time must
        // be counted as columns_read, and build_ms = tickBuild time minus live
        // (build + other == the tick's elapsed, since there is no column store).
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        svc.accountingLines().clear();
        long t0 = 20_000_000_000L;
        svc.accWindowStartForTest(t0);
        WorldQueryService.LoadedColumns loaded = (cx, cy, cz) -> new WorldQueryService.LoadedChunks() {
            @Override public boolean columnLoaded(int col, int row) { return true; }
            @Override public net.minecraft.world.level.chunk.LevelChunkSection section(int col, int row, int s) { return null; }
            @Override public WorldQueryService.SectionData sectionData(int col, int row, int s) { return null; }
            @Override public int minSection() { return 4; }
        };
        WorldQueryStore store = svc.newStore("minecraft:overworld", loaded, null, () -> 0L);
        store.cube(0, 1, 0, new String[]{OAK});
        svc.putStoreForTest("minecraft:overworld", store);
        // Keep ticking while the cube is queued OR cut off mid-slice (a cold
        // JIT can cut the first 2 ms slice early), re-arming the 5 s window
        // before every tick so a tick that built nothing does not consume it.
        for (int i = 0; i < 100 && (store.hasPending() || store.hasInProgress()); i++) {
            svc.accWindowStartForTest(System.nanoTime() - WorldQueryService.ACCOUNTING_INTERVAL_NS - 1_000_000L);
            svc.tickUnguarded(k -> true);
        }
        assertFalse(store.hasPending() || store.hasInProgress(),
                "tickUnguarded finished the loaded cube within the loop (reviewer B2: a cut-off cube is continued, not skipped)");
        assertFalse(svc.accountingLines().isEmpty(),
                "a real tick over a loaded cube emits the accounting line");
        long liveNs = 0, buildNs = 0, maxNs = 0, otherNs = 0, drainNs = 0;
        int columnsRead = 0, cubesBuilt = 0;
        for (WorldQueryService.Accounting a : svc.accountingLines()) {
            liveNs += a.liveNs;
            buildNs += a.buildNs;
            maxNs += a.maxNs;
            otherNs += a.otherNs;
            drainNs += a.drainNs;
            columnsRead += a.columnsRead;
            cubesBuilt += a.cubesBuilt;
        }
        assertTrue(liveNs > 0L,
                "the production live-read sink carries the stepper's live-feed ns into Accounting.liveNs (mutant M7b: 0)");
        assertEquals(16, columnsRead, "the 16 loaded columns are counted as columns_read");
        assertEquals(1, cubesBuilt, "the loaded cube built in this tick");
        // Run 13 §12h.2: the drain bucket now holds the tick body's own drain
        // work (store events, the bounded retry slice, the deferred publish
        // and the walk hand-back), inside the one 2 ms budget. With no column
        // store there is no column-store drain, and what is counted stays
        // inside the budget per tick (it was 20.6 µs here).
        assertTrue(drainNs <= (long) (WorldQueryService.TICK_BUDGET_MS * 1_000_000.0)
                        * Math.max(1, svc.accountingLines().size()),
                "no column store: no column-store drain; drain_ms holds only the tick body's own bookkeeping, inside the 2 ms budget");
        assertTrue(buildNs >= 0L, "build_ms is tickBuild time minus live, never negative");
        assertEquals(maxNs, drainNs + buildNs + liveNs + otherNs + aQueryNs(svc.accountingLines()),
                "the phases add up: drain + build + live + query + other == the ticks' elapsed");
        assertTrue(buildNs + liveNs <= maxNs, "build + live is bounded by the tick time (live is inside tickBuild)");
        svc.accountingLines().clear();
        svc.clearForTest();
    }

    private static long aQueryNs(List<WorldQueryService.Accounting> lines) {
        long q = 0L;
        for (WorldQueryService.Accounting a : lines) q += a.queryNs;
        return q;
    }
}

package com.sigmastrain.aiplayermod.worldquery;

import com.google.gson.JsonObject;
import org.junit.jupiter.api.Test;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.atomic.AtomicLong;

import static org.junit.jupiter.api.Assertions.assertArrayEquals;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * Pure-Java tests for the coarse-to-fine world query core (spec
 * {@code world-query-coarse-to-fine}, tasks 2.1–2.4): shell geometry, coarse
 * mask bits, measured zlib mask bytes, the store build queue / dirty /
 * re-verify, the query answer with a fake world and the compact wire shape.
 * No Minecraft imports.
 */
public class WorldQueryCoreTest {

    public static final String OAK = "minecraft:oak_log";
    public static final String IRON = "minecraft:iron_ore";

    /** A tiny fake world: block positions → block id, plus unloaded chunk columns. */
    public static final class FakeWorld {
        public final Map<Long, String> blocks = new HashMap<>();
        public final Set<Long> unloadedColumns = new HashSet<>();

        public static long key(int x, int y, int z) {
            return (((long) x & 0x3FFFFFFL) << 38) | (((long) z & 0x3FFFFFFL) << 12) | (y & 0xFFFL);
        }

        public static long columnKey(int cx, int cz) {
            return ((long) cx << 32) | (cz & 0xFFFFFFFFL);
        }

        public void put(int x, int y, int z, String id) { blocks.put(key(x, y, z), id); }

        public String fineAt(int x, int y, int z) {
            if (unloadedColumns.contains(columnKey(x >> 4, z >> 4))) return null;
            return blocks.get(key(x, y, z));
        }

        /** Fill a cube through the real section path: 4×4 columns × 4 sections of 16³. */
        public void fillCube(CoarseCube cube) {
            int wx0 = cube.cx() * 64, wy0 = cube.cy() * 64, wz0 = cube.cz() * 64;
            String[] targets = cube.targets();
            for (int colX = 0; colX < 4; colX++) {
                for (int colZ = 0; colZ < 4; colZ++) {
                    int chX = cube.cx() * 4 + colX, chZ = cube.cz() * 4 + colZ;
                    boolean loaded = !unloadedColumns.contains(columnKey(chX, chZ));
                    for (int sec = 0; sec < 4; sec++) {
                        // Production polls the whole section palette (every
                        // non-air kind), not only the targets: bot sight's
                        // presence mask and per-kind tally read that palette.
                        String[] palette = loaded ? sectionPalette(blocks, wx0 + colX * 16, wy0 + sec * 16, wz0 + colZ * 16) : new String[0];
                        int[] index = loaded ? new int[4096] : null;
                        if (loaded) {
                            Arrays.fill(index, -1);
                            int sx = wx0 + colX * 16, sy = wy0 + sec * 16, sz = wz0 + colZ * 16;
                            for (int lx = 0; lx < 16; lx++)
                                for (int lz = 0; lz < 16; lz++)
                                    for (int ly = 0; ly < 16; ly++) {
                                        String b = blocks.get(key(sx + lx, sy + ly, sz + lz));
                                        if (b == null) continue;
                                        int p = -1;
                                        for (int k = 0; k < palette.length; k++) if (palette[k].equals(b)) { p = k; break; }
                                        if (p >= 0) index[lx | (lz << 4) | (ly << 8)] = p;
                                    }
                        }
                        cube.feedSection(wx0 + colX * 16, wy0 + sec * 16, wz0 + colZ * 16,
                                palette, index, loaded);
                    }
                }
            }
        }

        /** Every distinct non-air block kind in a 16³ section (production's section palette). */
        private static String[] sectionPalette(Map<Long, String> blocks, int sx, int sy, int sz) {
            java.util.LinkedHashSet<String> ps = new java.util.LinkedHashSet<>();
            for (int lx = 0; lx < 16; lx++)
                for (int lz = 0; lz < 16; lz++)
                    for (int ly = 0; ly < 16; ly++) {
                        String b = blocks.get(key(sx + lx, sy + ly, sz + lz));
                        if (b != null) ps.add(b);
                    }
            return ps.toArray(new String[0]);
        }

        private static int sx0(CoarseCube c, int colX) { return c.cx() * 64 + colX * 16; }
        private static int sz0(CoarseCube c, int colZ) { return c.cz() * 64 + colZ * 16; }
    }

    public static CoarseQuery.Answer run(WorldQueryStore store, FakeWorld world, int ox, int oz,
                                           int radius, List<String> targets) {
        String[] arr = targets.toArray(new String[0]);
        CoarseQuery.CubeProvider provider = (cx, cy, cz, t) -> store.cube(cx, cy, cz, t);
        CoarseQuery.FineProbe fine = world::fineAt;
        return CoarseQuery.run(ox, oz, radius, arr, provider, fine, store::pending);
    }

    /** Build tick in a test: one cube per call when the store is under a tiny budget, so a
     *  queue bug can spin here; the wall-clock cap turns that into a failed test, not a hang. */
    public static void buildAll(WorldQueryStore store, int ticks) {
        long deadline = System.nanoTime() + 8_000_000_000L;
        int i = 0;
        while (i < ticks && store.hasPending()) {
            store.tickBuild(1000);
            i++;
            if (System.nanoTime() > deadline) {
                org.junit.jupiter.api.Assertions.fail("build queue did not drain in 8 s (" + store.queueDepth() + " queued)");
            }
        }
    }

    // ── Shell geometry (task 2.1) ──

    @Test
    void shell_ladder_and_single_shell_above_512() {
        // Run 13d (lead send-back A): a radius at or above the ladder's first
        // value 32 walks the ladder from 32 up to the radius, so a small
        // radius never misses a near target the 512 walk finds from its 32 shell.
        assertArrayEquals(new int[]{32}, ShellGeometry.shellSequence(32));
        assertArrayEquals(new int[]{32, 64}, ShellGeometry.shellSequence(64));
        assertArrayEquals(new int[]{32, 64, 128}, ShellGeometry.shellSequence(128));
        assertArrayEquals(new int[]{32, 64, 128, 256}, ShellGeometry.shellSequence(256));
        // off-ladder supplied radius walks the ladder up to it, then its own value
        assertArrayEquals(new int[]{32, 64, 100}, ShellGeometry.shellSequence(100));
        // Lead ruling >2.8-1fe0285: a start at or above 512 walks the ladder
        // up from 32, so a large radius never misses a target a smaller one finds.
        assertArrayEquals(new int[]{32, 64, 128, 256, 512, 1024}, ShellGeometry.shellSequence(1024));
        assertArrayEquals(new int[]{32, 64, 128, 256, 512}, ShellGeometry.shellSequence(512));
        assertArrayEquals(new int[]{32, 64, 128, 256, 512, 768}, ShellGeometry.shellSequence(768));
        // A radius above 1024 clamps to 1024 and walks the ladder to it like a 1024 start.
        assertArrayEquals(new int[]{32, 64, 128, 256, 512, 1024}, ShellGeometry.shellSequence(4096));
        assertEquals(1024, ShellGeometry.clampRadius(5000));
        assertTrue(ShellGeometry.radiusClamped(4096));
        assertFalse(ShellGeometry.radiusClamped(512));
    }

    @Test
    void box_cube_counts_match_design_section_5() {
        // n(s) = ceil((2s+1)/64); box = n(s)^2 * 6
        assertEquals(24, ShellGeometry.boxCubes(32));
        assertEquals(54, ShellGeometry.boxCubes(64));
        assertEquals(150, ShellGeometry.boxCubes(128));
        assertEquals(486, ShellGeometry.boxCubes(256));
        assertEquals(1734, ShellGeometry.boxCubes(512));
        // ring cube counts: the box shells are nested
        assertEquals(24, ShellGeometry.ringCubes(32, 0));
        assertEquals(30, ShellGeometry.ringCubes(64, 32));
        assertEquals(96, ShellGeometry.ringCubes(128, 64));
        assertEquals(336, ShellGeometry.ringCubes(256, 128));
        assertEquals(1248, ShellGeometry.ringCubes(512, 256));
    }

    // ── Coarse cube bits (task 2.1) ──

    @Test
    void coarse_bit_is_the_8x8x8_cell_and_only_the_target() {
        FakeWorld world = new FakeWorld();
        world.put(8, 64 + 8, 8, OAK); // cube (0,1,0), cell (lx=1,ly=1,lz=1)
        CoarseCube cube = CoarseCube.create(0, 1, 0, new String[]{OAK, IRON});
        world.fillCube(cube);
        int[] hit = cube.hitCellIndices(0);
        assertEquals(1, hit.length);
        assertEquals((1 << 6) | (1 << 3) | 1, hit[0]);
        assertEquals(0, cube.hitCellIndices(1).length);
    }

    @Test
    void unloaded_column_never_reads_as_absent() {
        FakeWorld world = new FakeWorld();
        world.unloadedColumns.add(FakeWorld.columnKey(1, 1)); // one of the cube's 16 columns
        CoarseCube cube = CoarseCube.create(0, 1, 0, new String[]{OAK});
        world.fillCube(cube);
        assertTrue(cube.hasLoaded());
        assertFalse(cube.fullyLoaded());
        assertTrue(cube.mixed());
        assertEquals(1, cube.unloadedCount());
    }

    @Test
    void zlib_mask_bytes_are_measured_not_guessed() {
        FakeWorld world = new FakeWorld();
        for (int i = 0; i < 6; i++) world.put(i * 8, 64 + (i * 8), (i * 8), OAK);
        CoarseCube cube = CoarseCube.create(0, 1, 0, new String[]{OAK, IRON});
        world.fillCube(cube);
        int oak = cube.zlibBytes(0);
        // one 512-bit target mask compresses to 12..41 bytes (measured range)
        assertTrue(oak >= 12 && oak <= 41, "oak zlib " + oak);
        // an empty target mask is the 12-byte floor
        assertEquals(12, cube.zlibBytes(1));
        assertEquals(64, cube.maskBytesPlain(0).length); // 8 longs = 64 bytes per target mask
        assertTrue(cube.zlibBytesAll() >= oak);
    }

    // ── Store: lazy, bounded, dirty, verify (task 2.2) ──

    @Test
    void first_call_is_pending_and_build_drains_on_later_ticks() {
        FakeWorld world = new FakeWorld();
        world.put(10, 64 + 1, 10, OAK);
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                world::fillCube, clock::get, WorldQueryStore.MAX_CUBES);
        List<String> targets = List.of(OAK);
        CoarseQuery.Answer first = run(store, world, 0, 0, 64, targets);
        assertTrue(first.targets().get(OAK).shells().get(0).pending());
        assertNull(first.targets().get(OAK).nearest());
        buildAll(store, 100);
        clock.addAndGet(1000);
        CoarseQuery.Answer second = run(store, world, 0, 0, 64, targets);
        CoarseQuery.ShellHit sh = second.targets().get(OAK).shells().get(0);
        assertFalse(sh.pending());
        // the fine read finds the position, not the cell's corner
        CoarseQuery.Hit n = second.targets().get(OAK).nearest();
        assertNotNull(n);
        assertEquals(10, n.x());
        assertEquals(64 + 1, n.y());
        assertEquals(10, n.z());
    }

    @Test
    void block_change_marks_dirty_and_a_new_target_requeues() {
        FakeWorld world = new FakeWorld();
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                world::fillCube, clock::get, WorldQueryStore.MAX_CUBES);
        List<String> targets = List.of(OAK);
        run(store, world, 0, 0, 32, targets);
        buildAll(store, 80);
        clock.addAndGet(1000);
        CoarseQuery.Answer hit = run(store, world, 0, 0, 32, targets);
        assertNull(hit.targets().get(OAK).nearest());
        // add a block: dirty, so the mask refreshes on a later tick
        world.put(2, 64, 2, OAK);
        store.markDirty(2, 64, 2);
        clock.addAndGet(200);
        buildAll(store, 80);
        CoarseQuery.Answer after = run(store, world, 0, 0, 32, targets);
        assertNotNull(after.targets().get(OAK).nearest());
        assertEquals(2, after.targets().get(OAK).nearest().x());
    }

    @Test
    void old_cube_is_reverified_after_the_stamp() {
        FakeWorld world = new FakeWorld();
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                world::fillCube, clock::get, WorldQueryStore.MAX_CUBES);
        List<String> targets = List.of(OAK);
        run(store, world, 0, 0, 32, targets);
        buildAll(store, 80);
        // past the 100-tick verify stamp, the next call re-queues the cube
        clock.addAndGet(WorldQueryStore.REVERIFY_TICKS + 1);
        run(store, world, 0, 0, 32, targets);
        assertTrue(store.hasPending());

        // the stamp is the tick the cube was built: rebuilding at tick T stores T
        clock.set(500);
        store.tickBuild(1000);
        assertEquals(500, store.builtTickOf(0, 1, 0));
        clock.set(500 + WorldQueryStore.REVERIFY_TICKS - 1);
        run(store, world, 0, 0, 32, targets);
        // the cubes that were never built before (22 of the 24) are queued now; cube (0,1,0)
        // is inside its stamp and is not queued again: draining leaves it out
        buildAll(store, 80);
        clock.set(500 + WorldQueryStore.REVERIFY_TICKS - 1);
        run(store, world, 0, 0, 32, targets);
        assertFalse(store.hasPending(), "fresh cube is not re-queued inside the stamp");
    }

    @Test
    void mixed_cube_counts_as_unloaded_not_as_seen_cells() {
        FakeWorld world = new FakeWorld();
        // one unloaded chunk column inside cube (0,1,0); the rest is loaded
        world.unloadedColumns.add(FakeWorld.columnKey(2, 2));
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                world::fillCube, clock::get, WorldQueryStore.MAX_CUBES);
        List<String> targets = List.of(OAK);
        CoarseCube c = CoarseCube.create(0, 1, 0, new String[]{OAK});
        world.fillCube(c);
        assertTrue(c.mixed());
        CoarseQuery.Answer a = run(store, world, 0, 0, 32, targets);
        // nothing is built yet: every cube is pending and nothing is absent
        run(store, world, 0, 0, 32, targets);
        buildAll(store, 80);
        CoarseQuery.Answer b = run(store, world, 0, 0, 32, targets);
        CoarseQuery.ShellHit sh32 = b.targets().get(OAK).shells().get(0);
        assertEquals(32, sh32.radius());
        // the mixed cube is counted as unloaded (once) and as mixed (once)
        assertTrue(sh32.unloaded() >= 1, "mixed cube must count as unloaded");
        assertTrue(sh32.unloadedMixed() >= 1, "mixed cube must be flagged");
        assertNull(b.targets().get(OAK).nearest());
    }

    @Test
    void lru_evicts_the_oldest_cube_beyond_the_ceiling() {
        FakeWorld world = new FakeWorld();
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                world::fillCube, clock::get, 2);
        List<String> targets = List.of(OAK);
        int[][] cubes = {{0, 0, 0}, {1, 0, 0}, {2, 0, 0}};
        for (int[] c : cubes) store.cube(c[0], c[1], c[2], new String[]{OAK});
        buildAll(store, 80);
        assertEquals(2, store.size());
        // the first cube was evicted and must be rebuilt on the next ask
        assertTrue(store.cube(0, 0, 0, new String[]{OAK}) == null);
        assertTrue(store.pending(0, 0, 0, 32));
    }

    @Test
    void tick_budget_stops_when_spent_and_resumes_next_tick() {
        // Task 3.3: the budget is measured on every cube — a zero budget does not
        // build a whole cube. A resumable build makes progress in slices and
        // resumes on the next tick; a whole cube is only stored when it is whole.
        FakeWorld world = new FakeWorld();
        AtomicLong clock = new AtomicLong();
        int[] slices = {0};
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                world::fillCube,
                (cube, budgetNs) -> { slices[0]++; return slices[0] >= 2; },
                clock::get);
        List<String> targets = List.of(OAK);
        run(store, world, 0, 0, 32, targets);
        assertTrue(store.hasPending());
        assertEquals(0, store.tickBuildNanos(1_000_000), "the first slice is not the whole cube");
        assertEquals(1, slices[0], "the budget let one slice start");
        assertTrue(store.tickBuildNanos(1_000_000) >= 1, "the next slice finishes the cube");
        assertTrue(slices[0] >= 2, "the builder was stepped in slices: " + slices[0]);
    }

    // ── Query answer and wire shape (tasks 2.3, 2.4) ──

    @Test
    void hit_is_found_in_the_first_shell_that_contains_it() {
        FakeWorld world = new FakeWorld();
        world.put(10, 70, 10, OAK);
        world.put(100, 70, 100, OAK);
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                world::fillCube, clock::get, 8192);
        List<String> targets = List.of(OAK);
        run(store, world, 0, 0, 32, targets);
        buildAll(store, 5000);
        clock.addAndGet(1000);
        CoarseQuery.Answer ans = run(store, world, 0, 0, 32, targets);
        CoarseQuery.TargetResult tr = ans.targets().get(OAK);
        assertNotNull(tr.nearest());
        assertEquals(10, tr.nearest().x());
        assertEquals(32, tr.nearest().shell());
        assertEquals(32, tr.shells().get(0).radius());
        assertEquals(10, tr.shells().get(0).nearest().x());
    }

    @Test
    void unloaded_cells_are_reported_and_never_called_absent() {
        FakeWorld world = new FakeWorld();
        world.unloadedColumns.add(FakeWorld.columnKey(0, 0));
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                world::fillCube, clock::get, 8192);
        List<String> targets = List.of(OAK);
        run(store, world, 0, 0, 32, targets);
        buildAll(store, 5000);
        clock.addAndGet(1000);
        CoarseQuery.Answer ans = run(store, world, 0, 0, 32, targets);
        CoarseQuery.TargetResult tr = ans.targets().get(OAK);
        assertNull(tr.nearest());
        assertTrue(tr.shells().get(0).unloaded() > 0);
    }

    @Test
    void json_is_compact_and_under_the_16384_byte_cap_for_8_targets() {
        FakeWorld world = new FakeWorld();
        for (int i = 0; i < 64; i++) world.put(i, 64, i, OAK);
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                world::fillCube, clock::get, 8192);
        List<String> targets = List.of(OAK, IRON);
        run(store, world, 0, 0, 512, targets);
        buildAll(store, 5000);
        clock.addAndGet(1000);
        CoarseQuery.Answer ans = run(store, world, 0, 0, 512, targets);
        JsonObject json = WorldQueryJson.answer(ans);
        String text = WorldQueryJson.toCompactJson(json);
        assertTrue(WorldQueryJson.bodyBytes(json) < WorldQueryJson.MAX_BODY,
                "len " + WorldQueryJson.bodyBytes(json));
        assertTrue(text.contains("\"nearest\""));
        assertTrue(text.contains("\"shells\""));
        assertTrue(text.contains("\"radius_clamped\":false"));
        assertTrue(text.contains("\"built\":true"));
    }

    /** Exhaustive ("unbudgeted") nearest hit scan over the box of half-side {@code s}. */
    private static CoarseQuery.Hit bruteNearest(FakeWorld world, int ox, int oz, int s, String target) {
        CoarseQuery.Hit best = null;
        for (Map.Entry<Long, String> e : world.blocks.entrySet()) {
            if (!target.equals(e.getValue())) continue;
            long k = e.getKey();
            int y = (int) (k & 0xFFFL);
            int z = (int) ((k >> 12) & 0x3FFFFFFL);
            int x = (int) ((k >> 38) & 0x3FFFFFFL);
            if (x > 0x1FFFFFF) x -= 0x4000000;
            if (z > 0x1FFFFFF) z -= 0x4000000;
            if (!ShellGeometry.inBox(x, y, z, ox, oz, s)) continue;
            if (world.fineAt(x, y, z) == null) continue;
            CoarseQuery.Hit h = new CoarseQuery.Hit(x, y, z,
                    ShellGeometry.distance(x, z, ox, oz), ShellGeometry.shellOf(x, z, ox, oz,
                    ShellGeometry.shellSequence(1)));
            if (CoarseQuery.better(h, best)) best = h;
        }
        return best;
    }

    // ── Task 2.5: radius 16 target ~40 blocks out is found in the 64 shell ──

    @Test
    void radius_16_target_40_blocks_out_is_found_in_the_64_shell() {
        FakeWorld world = new FakeWorld();
        world.put(40, 70, 0, OAK);  // Chebyshev 40 (euclid 40): ring 32 < r ≤ 64 → 64 shell
        world.put(10, 70, 5, OAK);  // Chebyshev 10 (euclid ~11.2): inside the 16 shell, nearer
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                world::fillCube, clock::get, 8192);
        List<String> targets = List.of(OAK);
        run(store, world, 0, 0, 16, targets);
        buildAll(store, 5000);
        clock.addAndGet(1000);
        CoarseQuery.Answer ans = run(store, world, 0, 0, 16, targets);
        CoarseQuery.TargetResult tr = ans.targets().get(OAK);
        assertArrayEquals(new int[]{16, 32, 64, 128, 256, 512},
                ShellGeometry.shellSequence(16));
        assertNotNull(tr.nearest());
        // The nearest overall is the 16-shell hit. Run 13 §12h.1: the walk
        // ends at the end of the innermost shell that holds a hit — the later
        // shells are neither walked nor reported (the ~40 hit in the 64 shell
        // is never reached).
        assertEquals(10, tr.nearest().x());
        assertEquals(16, tr.nearest().shell());
        assertEquals(0, tr.firstShell());
        CoarseQuery.ShellHit s16 = tr.shells().get(0);
        assertEquals(16, s16.radius());
        assertEquals(10, s16.nearest().x());
        // hits counts hit cells whose fine probe finds the target in the ring: the 40-block hit
        // is outside ring 16 and must not count there
        assertEquals(1, s16.hits(), "the 40-block hit is outside ring 16 and must not count there");
        assertEquals(1, tr.shells().size(), "the walk ends at the hit shell: no later shell is reported");
        // only one fixture: a single target at ~40 (Chebyshev 40) lands in the 64 shell
        FakeWorld w2 = new FakeWorld();
        w2.put(40, 70, 0, OAK);
        AtomicLong c2 = new AtomicLong();
        WorldQueryStore s2 = new WorldQueryStore("minecraft:overworld", w2::fillCube, c2::get, 8192);
        run(s2, w2, 0, 0, 16, targets);
        buildAll(s2, 5000);
        c2.addAndGet(1000);
        CoarseQuery.TargetResult t2 = run(s2, w2, 0, 0, 16, targets).targets().get(OAK);
        assertEquals(64, t2.nearest().shell());
        assertEquals(40, t2.nearest().x());
    }

    // ── Task 2.5: budgeted (query) == unbudgeted (exhaustive scan) on fixtures ──

    @Test
    void budgeted_query_equals_unbudgeted_exhaustive_scan_on_fixtures() {
        // Fixtures: target present in start ring, present only far out, absent,
        // rare-target (3 blocks in a 512 ring), multiple targets, mixed loaded.
        int[] starts = {16, 32, 64, 128, 512};
        for (int start : starts) {
            FakeWorld world = new FakeWorld();
            world.put(5, 70, 5, OAK);                 // shell 32 from origin
            world.put(70, 70, 30, OAK);               // shell 128
            world.put(400, 80, 0, OAK);               // shell 512
            world.put(20, 72, 15, IRON);              // shell 32
            world.put(300, 20, 300, IRON);            // far
            world.put(-60, 64, -60, IRON);            // shell 128
            world.unloadedColumns.add(FakeWorld.columnKey(10, 10));
            AtomicLong clock = new AtomicLong();
            WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                    world::fillCube, clock::get, 8192);
            List<String> targets = List.of(OAK, IRON);
            run(store, world, 0, 0, start, targets);
            buildAll(store, 5000);
            clock.addAndGet(1000);
            CoarseQuery.Answer ans = run(store, world, 0, 0, start, targets);
            int extent = ShellGeometry.shellSequence(start)[ShellGeometry.shellSequence(start).length - 1];
            for (String t : targets) {
                CoarseQuery.Hit ref = bruteNearest(world, 0, 0, extent, t);
                CoarseQuery.Hit got = ans.targets().get(t).nearest();
                if (ref == null) {
                    assertNull(got, "start " + start + " " + t);
                } else {
                    assertNotNull(got, "start " + start + " " + t);
                    assertEquals(ref.x(), got.x(), "start " + start + " " + t);
                    assertEquals(ref.y(), got.y());
                    assertEquals(ref.z(), got.z());
                    assertEquals(ref.dist(), got.dist(), 1e-9);
                }
            }
        }
    }

    @Test
    void absent_target_is_absent_in_every_shell() {
        FakeWorld world = new FakeWorld();
        world.put(5, 70, 5, OAK);
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                world::fillCube, clock::get, 8192);
        List<String> targets = List.of(IRON);
        run(store, world, 0, 0, 32, targets);
        buildAll(store, 5000);
        clock.addAndGet(1000);
        CoarseQuery.TargetResult tr = run(store, world, 0, 0, 32, targets).targets().get(IRON);
        assertNull(tr.nearest());
        assertEquals(-1, tr.firstShell());
        for (CoarseQuery.ShellHit sh : tr.shells()) {
            assertNull(sh.nearest());
            assertEquals(0, sh.unloaded());
            assertTrue(sh.built());
            assertFalse(sh.pending());
        }
    }

    // ── Surviving-mutant coverage: tie-break, first shell, pending, dirty refresh ──

    @Test
    void tie_is_broken_by_lower_x_then_lower_y() {
        // both at distance 10 from the origin: (-10, 0) and (10, 0) in the same shell
        CoarseQuery.Hit a = new CoarseQuery.Hit(10, 70, 0, 10.0, 32);
        CoarseQuery.Hit b = new CoarseQuery.Hit(-10, 70, 0, 10.0, 32);
        assertTrue(CoarseQuery.better(b, a), "lower x wins a tie");
        assertFalse(CoarseQuery.better(a, b));
        CoarseQuery.Hit c = new CoarseQuery.Hit(-10, 60, 0, 10.0, 32);
        assertTrue(CoarseQuery.better(c, b), "same x: lower y wins");
        // and through the query: two hits at equal distance, the lower x is nearest
        FakeWorld world = new FakeWorld();
        world.put(-10, 70, 0, OAK);
        world.put(10, 70, 0, OAK);
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                world::fillCube, clock::get, 8192);
        run(store, world, 0, 0, 32, List.of(OAK));
        buildAll(store, 5000);
        clock.addAndGet(1000);
        CoarseQuery.Hit nearest = run(store, world, 0, 0, 32, List.of(OAK)).targets().get(OAK).nearest();
        assertNotNull(nearest);
        assertEquals(-10, nearest.x());
    }

    @Test
    void first_shell_is_the_first_shell_with_a_hit_not_the_first_shell() {
        FakeWorld world = new FakeWorld();
        world.put(200, 70, 0, OAK);   // Chebyshev 200 → 256 shell
        world.put(500, 70, 0, OAK);   // 512 shell
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                world::fillCube, clock::get, 8192);
        List<String> targets = List.of(OAK);
        run(store, world, 0, 0, 512, targets);
        buildAll(store, 5000);
        clock.addAndGet(1000);
        CoarseQuery.TargetResult tr = run(store, world, 0, 0, 512, targets).targets().get(OAK);
        assertNull(tr.shells().get(0).nearest());
        assertNull(tr.shells().get(1).nearest());
        assertNull(tr.shells().get(2).nearest());
        assertNotNull(tr.shells().get(3).nearest(), "256 shell");
        assertEquals(3, tr.firstShell(), "first_shell is the 256 shell, not shell 0");
        assertEquals(256, tr.nearest().shell());
        assertEquals(200, tr.nearest().x());
    }

    @Test
    void pending_is_false_for_a_built_shell_and_true_only_while_a_cube_waits() {
        FakeWorld world = new FakeWorld();
        world.put(5, 70, 5, OAK);
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                world::fillCube, clock::get, 8192);
        List<String> targets = List.of(OAK);
        run(store, world, 0, 0, 32, targets);
        assertTrue(store.pending(0, 0, 0, 32), "a queued cube is pending");
        assertFalse(store.pending(999, 0, 999, 32), "a cube never asked for is not pending");
        buildAll(store, 5000);
        assertFalse(store.pending(0, 0, 0, 32), "a built, fresh cube is not pending");
        clock.addAndGet(1000);
        CoarseQuery.TargetResult tr = run(store, world, 0, 0, 32, targets).targets().get(OAK);
        for (CoarseQuery.ShellHit sh : tr.shells()) {
            assertFalse(sh.pending());
            assertTrue(sh.built());
        }
        assertTrue(tr.built());
        // half the box built, half still queued: the shell is pending and the target is
        // answered from the built cubes but not called "built"
        FakeWorld w2 = new FakeWorld();
        w2.put(5, 70, 5, OAK);
        WorldQueryStore s2 = new WorldQueryStore("minecraft:overworld", w2::fillCube, clock::get, 8192);
        // ask for the first shell's cubes one at a time: all but one built, one still queued
        run(s2, w2, 0, 0, 32, targets);
        List<int[]> ring32 = ShellGeometry.ringCubeCoords(0, 0, 32, 0);
        assertTrue(ring32.size() > 2);
        WorldQueryStore s3 = new WorldQueryStore("minecraft:overworld", w2::fillCube, clock::get, 8192);
        for (int i = 0; i < ring32.size() - 1; i++) {
            int[] c = ring32.get(i);
            s3.cube(c[0], c[1], c[2], new String[]{OAK});
        }
        buildAll(s3, 5000);
        int[] last = ring32.get(ring32.size() - 1);
        s3.cube(last[0], last[1], last[2], new String[]{OAK});   // queued, not built
        assertTrue(s3.hasPending());
        s2 = s3;
        CoarseQuery.TargetResult t2 = run(s2, w2, 0, 0, 32, targets).targets().get(OAK);
        assertTrue(t2.shells().get(0).pending(), "unbuilt cubes in the shell → pending");
        assertFalse(t2.shells().get(0).built(), "a pending shell is not built");
        assertNull(t2.shells().get(0).nearest(), "a pending shell answers no hit");
        assertFalse(t2.built(), "the target result is not built while a shell is pending");

        // one good cube paired with an unbuilt one: without the pending probe the
        // good cube would answer a false "none", so the whole shell must read pending
        FakeWorld w4 = new FakeWorld();
        w4.put(5, 70, 5, OAK);
        WorldQueryStore s4 = new WorldQueryStore("minecraft:overworld", w4::fillCube, clock::get, 8192);
        int[] first = ring32.get(0), second = ring32.get(1);
        s4.cube(first[0], first[1], first[2], new String[]{OAK});
        buildAll(s4, 5000);
        s4.cube(second[0], second[1], second[2], new String[]{OAK});   // queued, not built
        CoarseQuery.Answer a4 = CoarseQuery.run(0, 0, 32, new String[]{OAK},
                (cx, cy, cz, ts) -> s4.cube(cx, cy, cz, ts), w4::fineAt, s4::pending);
        CoarseQuery.ShellHit sh4 = a4.targets().get(OAK).shells().get(0);
        assertTrue(sh4.pending(), "a shell with one unbuilt cube is pending");
        assertFalse(sh4.built(), "the built neighbour must not make the shell look built");
        assertNull(sh4.nearest(), "the built cube's hit is not served while the shell is pending");
        assertNull(a4.targets().get(OAK).nearest());
    }

    @Test
    void dirty_cube_is_rebuilt_from_the_world_after_a_block_change() {
        FakeWorld world = new FakeWorld();
        world.put(5, 70, 5, IRON);
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                world::fillCube, clock::get, 8192);
        List<String> targets = List.of(OAK);
        run(store, world, 0, 0, 32, targets);
        buildAll(store, 5000);
        clock.addAndGet(50);   // still inside the 100-tick re-verify stamp
        assertNull(run(store, world, 0, 0, 32, targets).targets().get(OAK).nearest());
        // markDirty alone only flags the cube: within its re-verify stamp a dirty cube
        // must still be rebuilt, so the next call must re-queue it (no stale mask served)
        world.put(5, 70, 5, OAK);
        store.markDirty(5, 70, 5);
        assertFalse(store.hasPending(), "markDirty alone does not queue");
        CoarseQuery.Answer dirtyCall = run(store, world, 0, 0, 32, targets);
        assertTrue(store.hasPending(), "the dirty cube is re-queued by the next call");
        assertTrue(store.queueDepth() >= 1);
        // the dirty call serves the mask as it was (stale) and is flagged pending (a
        // rebuild is queued), so a caller cannot take the stale answer as final
        assertNull(dirtyCall.targets().get(OAK).nearest(), "the dirty call does not see the new block yet");
        assertTrue(dirtyCall.targets().get(OAK).shells().get(0).pending(), "the dirty call reports pending");
        assertFalse(dirtyCall.targets().get(OAK).shells().get(0).built(), "a pending shell is not built");
        buildAll(store, 5000);
        clock.addAndGet(50);
        CoarseQuery.Hit hit = run(store, world, 0, 0, 32, targets).targets().get(OAK).nearest();
        assertNotNull(hit, "rebuilt cube reflects the placed block");
        assertEquals(5, hit.x());
        assertEquals(70, hit.y());
        // a fresh, clean cube asked again is not re-queued
        FakeWorld w3 = new FakeWorld();
        w3.put(5, 70, 5, OAK);
        WorldQueryStore s3 = new WorldQueryStore("minecraft:overworld", w3::fillCube, clock::get, 8192);
        run(s3, w3, 0, 0, 32, targets);
        buildAll(s3, 5000);
        assertFalse(s3.hasPending());
        s3.cube(0, 0, 0, new String[]{OAK});
        assertFalse(s3.hasPending(), "a fresh, clean cube is not re-queued");

        // a dirty cube is re-queued once by the next call, and its query reads it as
        // pending (not a stale answer); after the rebuild it is served again and is not
        // re-queued a second time. The block at y=70 sits in cube (0,1,0).
        WorldQueryStore s5 = new WorldQueryStore("minecraft:overworld", w3::fillCube, clock::get, 8192);
        s5.cube(0, 1, 0, new String[]{OAK});
        clock.set(500);
        buildAll(s5, 5000);
        clock.set(501);
        s5.markDirty(5, 70, 5);
        s5.cube(0, 1, 0, new String[]{OAK});
        assertTrue(s5.hasPending(), "dirty cube within its stamp is re-queued");
        assertTrue(s5.pending(0, 1, 0, 32), "a dirty cube reads pending until rebuilt");
        buildAll(s5, 5000);
        clock.set(502);
        s5.cube(0, 1, 0, new String[]{OAK});
        assertFalse(s5.hasPending(), "re-queued once, not again on the next call");
        assertFalse(s5.pending(0, 1, 0, 32), "rebuilt cube is no longer pending");
    }

    @Test
    void radius_above_1024_is_clamped_and_flagged() {
        FakeWorld world = new FakeWorld();
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                world::fillCube, clock::get, 8192);
        CoarseQuery.Answer ans = run(store, world, 0, 0, 4096, List.of(OAK));
        assertTrue(ans.radiusClamped());
        // The clamped extent is the last shell of the ladder (a 1024 walk starts at 32).
        var shells = ans.targets().get(OAK).shells();
        assertEquals(1024, shells.get(shells.size() - 1).radius());
        for (var sh : shells) assertTrue(sh.radius() <= 1024);
    }

    // ── Second-round mutant coverage: each assertion below kills one mutant ──

    @Test
    void cell_bit_index_is_x_then_z_then_y_not_swapped() {
        // Mutant swaps x/z in the bit index: the cell at x=16, z=8 must live at
        // index (2<<6)|(1<<3)|0 = 136, and the swapped index 64 must be empty.
        FakeWorld world = new FakeWorld();
        world.put(16, 70, 8, OAK);
        CoarseCube cube = CoarseCube.create(0, 1, 0, new String[]{OAK});
        world.fillCube(cube);
        int[] hit = cube.hitCellIndices(0);
        assertEquals(1, hit.length);
        assertEquals((2 << 6) | (1 << 3) | 0, hit[0]);
        // the 8³ cell at block (16, 64..71, 8..15) is [16..23, 64..71, 8..15]
        assertArrayEquals(new int[]{16, 64, 8}, cube.cellOrigin(hit[0]));
        // the symmetric fixture (x=8, z=16) maps to the mirrored index
        FakeWorld w2 = new FakeWorld();
        w2.put(8, 70, 16, OAK);
        CoarseCube c2 = CoarseCube.create(0, 1, 0, new String[]{OAK});
        w2.fillCube(c2);
        assertEquals((1 << 6) | (2 << 3) | 0, c2.hitCellIndices(0)[0]);
    }

    @Test
    void none_loaded_cube_is_counted_unloaded_and_contributes_no_candidate() {
        // Mutant drops "continue" after counting a none-loaded cube: the empty
        // mask holds no hit, so only the unloaded count can tell — a fully
        // unloaded ring is 24 cubes, all counted, none a candidate.
        FakeWorld world = new FakeWorld();
        world.put(5, 70, 5, OAK); // in cube (0,1,0): loaded in this test
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                world::fillCube, clock::get, 8192);
        // Load only the origin cube's columns; unload every other column.
        for (int cx = -1; cx <= 1; cx++)
            for (int cz = -1; cz <= 1; cz++)
                for (int colX = 0; colX < 4; colX++)
                    for (int colZ = 0; colZ < 4; colZ++)
                        if (cx != 0 || cz != 0)
                            world.unloadedColumns.add(FakeWorld.columnKey(cx * 4 + colX, cz * 4 + colZ));
        run(store, world, 0, 0, 32, List.of(OAK));
        buildAll(store, 5000);
        clock.addAndGet(50);
        CoarseQuery.Answer ans = run(store, world, 0, 0, 32, List.of(OAK));
        CoarseQuery.ShellHit sh = ans.targets().get(OAK).shells().get(0);
        // ring 32 = 24 cubes: 6 in the centre column (cy 0..5) loaded except
        // the block's cube; 18 in the 8 neighbour columns none-loaded
        assertEquals(18, sh.unloaded(), "every none-loaded cube of the ring is counted");
        assertEquals(0, sh.unloadedMixed(), "none-loaded cubes are not mixed");
        assertNotNull(sh.nearest());
        assertEquals(5, sh.nearest().x());
    }

    @Test
    void pending_cube_is_never_answered_even_when_a_mask_exists() {
        // Mutant: "cube == null OR pending" narrowed to "cube == null". A cube
        // built then marked dirty is re-queued and reads pending; the query
        // must not serve its stale mask as a hit or as a final none.
        FakeWorld world = new FakeWorld();
        world.put(5, 70, 5, OAK);
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                world::fillCube, clock::get, 8192);
        run(store, world, 0, 0, 32, List.of(OAK));
        buildAll(store, 5000);
        clock.addAndGet(50);
        store.markDirty(5, 70, 5);
        run(store, world, 0, 0, 32, List.of(OAK)); // re-queues the dirty cube
        assertTrue(store.pending(0, 1, 0, 32));
        CoarseQuery.Answer ans = run(store, world, 0, 0, 32, List.of(OAK));
        CoarseQuery.TargetResult tr = ans.targets().get(OAK);
        assertTrue(tr.shells().get(0).pending());
        assertFalse(tr.shells().get(0).built());
        assertNull(tr.shells().get(0).nearest(), "a pending cube's mask is not served as a hit");
        assertNull(tr.nearest());
    }

    @Test
    void re_verify_boundary_is_exclusive_and_queue_silently() {
        // Mutant: stamp window becomes inclusive (<=). A cube built at tick 0
        // is fresh at tick 99 and due at tick 100.
        FakeWorld world = new FakeWorld();
        world.put(5, 70, 5, OAK);
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                world::fillCube, clock::get, 8192);
        run(store, world, 0, 0, 32, List.of(OAK));
        buildAll(store, 5000);
        clock.set(WorldQueryStore.REVERIFY_TICKS - 1);
        store.cube(0, 1, 0, new String[]{OAK});
        assertFalse(store.hasPending(), "tick 99 of a cube built at 0 is still fresh");
        clock.set(WorldQueryStore.REVERIFY_TICKS);
        store.cube(0, 1, 0, new String[]{OAK});
        assertTrue(store.hasPending(), "tick 100 of a cube built at 0 is re-verify due");
        // a re-verify is queued silently: the shell is not pending
        assertFalse(store.pending(0, 1, 0, 32), "re-verify queues without making the cube pending");
    }

    @Test
    void store_evicts_the_oldest_cube_when_over_the_cube_cap() {
        // Mutant: the LRU eviction loop is disabled → the store grows past its cap.
        FakeWorld world = new FakeWorld();
        world.put(5, 70, 5, OAK);
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                world::fillCube, clock::get, 2);
        // build four cubes: (0,1,0) is the first in, then (0,2,0), (0,3,0), (1,1,0)
        String[] t = new String[]{OAK};
        for (int[] c : new int[][]{{0, 1, 0}, {0, 2, 0}, {0, 3, 0}, {1, 1, 0}}) {
            store.cube(c[0], c[1], c[2], t);
            buildAll(store, 10);
        }
        assertEquals(2, store.size(), "the store never holds more cubes than its cap");
        // an evicted cube reports not built (it is re-queued on the next query)
        assertNull(store.cube(0, 1, 0, t), "the oldest cube was evicted");
    }

    @Test
    void a_cube_built_for_other_targets_is_requeued_for_the_union() {
        // Mutant: covers() check disabled → a cube asked for a new target is
        // served from the old mask instead of being re-queued.
        FakeWorld world = new FakeWorld();
        world.put(5, 70, 5, IRON);
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                world::fillCube, clock::get, 8192);
        store.cube(0, 1, 0, new String[]{OAK});
        buildAll(store, 5000);
        assertNull(store.cube(0, 1, 0, new String[]{OAK, IRON}), "new target → not built yet");
        assertTrue(store.hasPending(), "the union is queued");
        assertTrue(store.pending(0, 1, 0, 32));
        buildAll(store, 5000);
        assertFalse(store.hasPending());
        CoarseCube c = store.cube(0, 1, 0, new String[]{OAK, IRON});
        assertNotNull(c);
        assertEquals(1, c.hitCellIndices(1).length, "the rebuilt cube holds the new target");
    }

    @Test
    void ring_cube_listing_skips_inner_cubes_and_keeps_straddlers() {
        // Origin (0,0), ladder step 32→64: box(32) spans blocks [-32,32] (cube
        // columns -1..0), box(64) spans blocks [-64,64] (cube columns -1..1, cube 1
        // straddles the border). The ring listing is NOT box minus box: a straddling
        // cube is listed by every shell whose ring passes through it. Walk the real
        // cube-column bounds (minCube/maxCube) and assert the invariant: the listing
        // is the columnInRing columns × 6 y-cubes, every listed column touches the
        // ring, and the count is above the ringCubes(64,32) budget of 30.
        List<int[]> r = ShellGeometry.ringCubeCoords(0, 0, 64, 32);
        int cols = 0;
        for (int cx = ShellGeometry.minCube(0, 64); cx <= ShellGeometry.maxCube(0, 64); cx++) {
            for (int cz = ShellGeometry.minCube(0, 64); cz <= ShellGeometry.maxCube(0, 64); cz++) {
                if (ShellGeometry.columnInRing(cx, cz, 0, 0, 64, 32)) cols++;
            }
        }
        assertEquals(cols * 6, r.size());
        assertEquals(54, r.size());
        assertTrue(r.size() > ShellGeometry.ringCubes(64, 32));
        for (int[] c : r) {
            assertTrue(ShellGeometry.columnInRing(c[0], c[2], 0, 0, 64, 32),
                    "listed cube column " + c[0] + "," + c[2] + " must touch the 32..64 ring");
        }
        // column (0,0) spans blocks 0..63 and straddles box(64) ([-64,64]) at x=64:
        // some of its blocks (x=64, or z=64) are in the ring, so it IS listed.
        assertTrue(ShellGeometry.columnInRing(0, 0, 0, 0, 64, 32));
        // a wholly-inner column: (-2,-2) spans blocks -128..-65, entirely outside
        // box(64) ([-64,64]) — the (32..64) ring never passes through it.
        assertFalse(ShellGeometry.columnInRing(-2, -2, 0, 0, 64, 32));
        // every 3×3 cube column of box(64) touches the 32..64 ring at its border
        // (cube -1 spans -64..-1, reaching the ring's x=-64/z=-64 border row).
        assertTrue(ShellGeometry.columnInRing(-1, -1, 0, 0, 64, 32));
        // the 32..64 ring excludes every block with Chebyshev ≤ 32
        assertTrue(ShellGeometry.inBlockRing(64, 0, 0, 0, 64, 32));
        assertFalse(ShellGeometry.inBlockRing(32, 0, 0, 0, 64, 32));
        assertFalse(ShellGeometry.inBlockRing(31, 5, 0, 0, 64, 32));
        // a straddling column at an off-cube origin: origin x=32, s=64, prev=32:
        // column cx=0 spans 0..63; box(64) = [-32,96]; ring block x in (-32, -1]∪[96,96]
        // and z outside (-32,32) — the column x 0..63 has z= -32..-1 reachable at
        // cz=-1; column (0,-1) holds ring blocks so it is listed.
        assertTrue(ShellGeometry.columnInRing(0, -1, 32, 0, 64, 32),
                "a straddling cube column is listed by the ring it touches");
        // the inner 32 ring (first shell, prev = 0) lists column (0,-1) too,
        // since column (0,-1) spans z -64..-1 which meets box(32) z -32..32
        assertTrue(ShellGeometry.columnInRing(0, -1, 32, 0, 32, 0));
    }

    @Test
    void ring_excludes_a_wholly_inner_cube_column() {
        // Origin (0,0), 128→256 shell: box(128) is [-128,128], box(256) is
        // [-256,256]. Cube columns (0,0) and (-2,0) span blocks inside the inner
        // square on every side (0..63 and -128..-65), so they hold no ring
        // block and must not be listed. Column (2,0) spans 128..191: blocks
        // 129..191 are past the inner square → listed; (-3,0) spans -192..-129
        // (x=-129 is at distance 129) → listed.
        assertFalse(ShellGeometry.columnInRing(0, 0, 0, 0, 256, 128),
                "a cube wholly inside box(prev) is not in the ring");
        assertFalse(ShellGeometry.columnInRing(-2, 0, 0, 0, 256, 128),
                "the -128..-65 column is wholly inside box(prev) too");
        assertTrue(ShellGeometry.columnInRing(2, 0, 0, 0, 256, 128),
                "a cube reaching past the inner square is in the ring");
        assertTrue(ShellGeometry.columnInRing(-3, 0, 0, 0, 256, 128));
        // and the ring listing agrees with the predicate column by column
        for (int[] c : ShellGeometry.ringCubeCoords(0, 0, 256, 128)) {
            assertFalse(c[0] == 0 && c[2] == 0,
                    "cube column (0,0) is wholly inner and must not be listed");
            assertTrue(ShellGeometry.columnInRing(c[0], c[2], 0, 0, 256, 128));
        }
    }

    @Test
    void shell_loop_covers_every_shell_including_the_last() {
        // Mutant: loop drops the last shell → a hit only in the 512 shell is lost.
        FakeWorld world = new FakeWorld();
        world.put(500, 70, 0, OAK); // Chebyshev 500 → 512 shell
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                world::fillCube, clock::get, 8192);
        run(store, world, 0, 0, 512, List.of(OAK));
        buildAll(store, 5000);
        clock.addAndGet(50);
        CoarseQuery.TargetResult tr = run(store, world, 0, 0, 512, List.of(OAK)).targets().get(OAK);
        assertEquals(5, tr.shells().size(), "32,64,128,256,512");
        assertEquals(512, tr.shells().get(4).radius());
        assertNotNull(tr.shells().get(4).nearest(), "the 512 shell is searched");
        assertEquals(4, tr.firstShell());
    }

    @Test
    void plain_bytes_are_summed_and_match_the_per_shell_bytes() {
        // Mutant: plain += 0.
        FakeWorld world = new FakeWorld();
        world.put(5, 70, 5, OAK);
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                world::fillCube, clock::get, 8192);
        run(store, world, 0, 0, 32, List.of(OAK));
        buildAll(store, 5000);
        clock.addAndGet(50);
        CoarseQuery.Answer ans = run(store, world, 0, 0, 32, List.of(OAK));
        long sum = 0;
        for (CoarseQuery.ShellHit sh : ans.targets().get(OAK).shells()) sum += sh.bytes();
        assertEquals(sum, ans.plainBytes(), "plain bytes = sum of shell bytes");
        assertTrue(ans.plainBytes() > 0, "built shells have measured bytes");
    }

    @Test
    void mask_word_or_keeps_every_hit_cell_in_the_same_word() {
        // Mutant replaces |= with =: two hits in the same 8-long mask word (cells
        // 0..63 share word 0) lose the first. Both must survive.
        FakeWorld world = new FakeWorld();
        world.put(0, 64, 0, OAK);   // cell 0
        world.put(16, 64, 0, OAK);  // cell index (2<<6)|0|0 = 128 → word 2
        world.put(8, 64, 0, OAK);   // cell (1<<6)|0|0 = 64 → word 1
        world.put(0, 64, 8, OAK);   // cell (0<<6)|(1<<3)|0 = 8 → word 0
        CoarseCube cube = CoarseCube.create(0, 1, 0, new String[]{OAK});
        world.fillCube(cube);
        assertEquals(4, cube.hitCells(0));
        List<Integer> cells = new ArrayList<>();
        for (int c : cube.hitCellIndices(0)) cells.add(c);
        assertTrue(cells.contains(0));
        assertTrue(cells.contains(8));
        assertTrue(cells.contains(64));
        assertTrue(cells.contains(128));
        // two hits in ONE mask word (both in word 0: cells 0 and 8)
        assertEquals(2, Long.bitCount(cube.maskWords(0)[0]), "word 0 keeps both bits");
    }

    @Test
    void tie_is_broken_by_x_then_z_then_y() {
        // Mutant: z tie-break reversed.
        CoarseQuery.Hit a = new CoarseQuery.Hit(-10, 70, 0, 10.0, 32);
        CoarseQuery.Hit b = new CoarseQuery.Hit(-10, 70, 0, 10.0, 32);
        assertFalse(CoarseQuery.better(a, b), "an equal hit does not displace the incumbent");
        // equal dist, same x, z differs: lower z wins
        CoarseQuery.Hit p = new CoarseQuery.Hit(1, 70, 2, 10.0, 32);
        CoarseQuery.Hit q = new CoarseQuery.Hit(1, 70, 1, 10.0, 32);
        assertTrue(CoarseQuery.better(q, p), "same x and dist: lower z wins");
        assertFalse(CoarseQuery.better(p, q));
        // all equal except y: lower y wins
        CoarseQuery.Hit r = new CoarseQuery.Hit(1, 70, 1, 10.0, 32);
        CoarseQuery.Hit s = new CoarseQuery.Hit(1, 71, 1, 10.0, 32);
        assertTrue(CoarseQuery.better(r, s), "same x, z and dist: lower y wins");
        assertFalse(CoarseQuery.better(s, r));
        // through the query: two hits in the same x column, different z, same dist
        FakeWorld world = new FakeWorld();
        world.put(0, 70, 7, OAK);
        world.put(0, 70, -7, OAK);
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                world::fillCube, clock::get, 8192);
        run(store, world, 0, 0, 32, List.of(OAK));
        buildAll(store, 5000);
        clock.addAndGet(50);
        CoarseQuery.Hit nearest = run(store, world, 0, 0, 32, List.of(OAK)).targets().get(OAK).nearest();
        assertNotNull(nearest);
        assertEquals(-7, nearest.z(), "lower z wins the tie at equal x");
    }

    @Test
    void lru_evicts_beyond_the_ceiling() {
        // Mutant: eviction disabled.
        FakeWorld world = new FakeWorld();
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                world::fillCube, clock::get, 2);
        for (int cy = 0; cy < 3; cy++) {
            store.cube(0, cy, 0, new String[]{OAK});
        }
        buildAll(store, 5000);
        assertEquals(2, store.size(), "ceiling of 2 built cubes");
    }

    @Test
    void the_build_budget_is_measured_on_every_cube_and_a_cube_finishes_over_ticks() {
        // Task 3.3, spec "The build stays within its per-tick budget and the index
        // settles": a spent budget starts no second slice in the same tick, the
        // cut-off cube stays pending and unserved, and later ticks continue it.
        // Mutants: the old "always build one full cube per call" (then all three
        // slices would happen in one tick); a builder that never resumes.
        FakeWorld world = new FakeWorld();
        world.put(10, 70, 0, OAK);
        AtomicLong clock = new AtomicLong();
        int[] slices = {0};
        long spin = 2_000_000L; // 2 ms per slice
        WorldQueryStore.ResumableBuilder stepper = (cube, budgetNs) -> {
            slices[0]++;
            long until = System.nanoTime() + spin;
            while (System.nanoTime() < until) { /* spin */ }
            if (slices[0] < 3) return false;   // first two slices are not the whole cube
            world.fillCube(cube);
            return true;
        };
        long budget = 3_000_000L; // 3 ms: room for one 2 ms slice, not two
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld", world::fillCube,
                stepper, clock::get, 64);
        assertNull(store.cube(0, 1, 0, new String[]{OAK}), "absent cube queues a build");
        assertEquals(0, store.tickBuildNanos(budget), "the slice ended inside the budget: no whole cube");
        assertEquals(1, slices[0], "a spent budget starts no second slice in the same tick");
        assertTrue(store.pending(0, 1, 0, 64), "a cube cut off mid-build is still pending");
        assertNull(store.cube(0, 1, 0, new String[]{OAK}), "a cut-off cube is not served");
        assertEquals(0, store.tickBuildNanos(budget));
        assertEquals(2, slices[0], "the next tick continues the same cube");
        assertEquals(1, store.tickBuildNanos(budget), "the third slice makes the cube whole");
        assertEquals(3, slices[0], "three slices in total, then the cube is stored");
        assertNotNull(store.cube(0, 1, 0, new String[]{OAK}), "the whole cube is now served");
        assertFalse(store.pending(0, 1, 0, 64), "a whole cube is no longer pending");
    }

    @Test
    void a_slice_stepper_that_restarts_at_column_zero_starves_the_cube_so_slices_must_resume() {
        // Task 3.3: the build is sliced by budget. The slice cursor must move
        // forward across calls (WorldQueryService.stepperFor's per-cube cursor). A stepper
        // that restarts at column 0 every call never reaches the last column
        // and the cube never completes -- this pins the resume requirement.
        int[] call = {0};
        int[] lastFed = {-1};
        WorldQueryStore.ResumableBuilder restarting = (cube, budgetNs) -> {
            call[0]++;
            lastFed[0] = 0; // the mutant always starts again at column 0
            return false;
        };
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld", c -> {},
                restarting, () -> 0L, 64);
        assertNull(store.cube(0, 0, 0, new String[]{OAK}), "absent cube queues a build");
        // ticks are 50 ms (20 TPS): the first slice runs on an idle machine
        // and takes well under one tick; 0.5 ms overstated the tick's start
        // overhead and cut the first slice off before the stepper saw a call.
        for (int i = 0; i < 8; i++) assertEquals(0, store.tickBuildNanos(50_000_000L));
        // The stepper is fed the cut-off cube every tick (call[0] counts the slices); it
        // never completes, so the cube is never stored and stays in progress.
        assertTrue(call[0] >= 2, "the cut-off cube is continued on the following ticks, slices=" + call[0]);
        assertEquals(0, store.size(), "a restarting stepper never completes the cube");
        assertEquals(0, lastFed[0], "the mutant always starts again at column 0");
        assertTrue(store.hasInProgress(), "the cube stays in progress and pending");
        assertNull(store.cube(0, 0, 0, new String[]{OAK}), "an unfinished cube is never served");
    }
}

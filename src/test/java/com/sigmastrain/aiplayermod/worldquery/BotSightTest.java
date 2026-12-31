package com.sigmastrain.aiplayermod.worldquery;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * Bot sight (openspec/changes/bot-sight): failing-first tests for the
 * presence mask + per-kind tally on the same 64³ coarse cube, the sight read
 * path over them, and the {@code POST /api/sight} answer shape.
 *
 * <p>Written before ANY sight code exists: every test here is red at the
 * spec-pass commit e5b25d2 (the classes {@link CoarseCube#tally()},
 * {@code CoarseCube.presence()}, {@code SightQuery} do not exist).
 */
class BotSightTest {

    private static final String SW = "minecraft:overworld";
    private static final String STONE = "minecraft:stone";
    private static final String DIRT = "minecraft:dirt";
    private static final String GRASS = "minecraft:grass_block";
    private static final String OAK = "minecraft:oak_log";

    @AfterEach
    void afterEach() {
        WorldQueryService.get().clearForTest();
    }

    // ── 1. presence mask + per-kind tally built in the same palette loop ──────

    @Test
    void a_cube_sets_presence_for_non_air_cells_and_tallies_every_kind() {
        // A cube with dirt at (3, 70, 0), two grass blocks in the same 8³ cell
        // around (5, 71, 2) and one oak log at (40, 100, 40): presence covers
        // the dirt cell, the grass cell and the log cell; the taller cell holds
        // dirt, the tallies are dirt 2, grass 2, oak_log 1. The kinds are NOT
        // targets of this cube: the tally walks the section palette itself.
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(0, 70, 0, DIRT);
        world.put(1, 70, 0, GRASS);
        world.put(1, 71, 0, GRASS);
        world.put(40, 100, 40, OAK);
        // A cube built for targets [stone] only: dirt, grass and oak are not
        // among the targets, so only the tally/presence path can see them.
        CoarseCube cube = CoarseCube.create(0, 1, 0, new String[]{STONE});
        world.fillCube(cube);

        Map<String, Integer> tally = cube.tally();
        assertEquals(1, tally.getOrDefault(DIRT, 0), "dirt tallied: " + tally);
        assertEquals(2, tally.getOrDefault(GRASS, 0), "grass tallied: " + tally);
        assertEquals(1, tally.getOrDefault(OAK, 0), "oak_log tallied: " + tally);
        assertNull(tally.get(STONE), "no stone in this cube: " + tally);
        // Presence: the 8³ cell at (0,64..71,0) and (0,64..71,0) both hold
        // blocks — cell (0, 0, 0) local = block (0,70,0) and (1,70,0); the log
        // cell is local (5, 4, 5) of the upper y-cube.
        CoarseCube c0 = CoarseCube.create(0, 1, 0, new String[]{STONE});
        world.fillCube(c0);
        int dirtCell = cellOf(0, 70, 0, 0, 64, 0);
        assertTrue(c0.presenceBit(dirtCell), "the 8³ cell holding dirt is present in the any mask");
        int logCell = cellOf(40, 100, 40, 0, 64, 0);
        assertTrue(c0.presenceBit(logCell), "the 8³ cell holding the oak log is present in the any mask");
        assertEquals(2, c0.presenceCount(), "two non-empty 8³ cells in the cube");
        // The per-target masks are unchanged: stone target, no stone in cube.
        assertTrue(c0.hitCells(c0.targetIndex(STONE)) == 0, "the stone target mask is empty");
    }

    private static int cellOf(int x, int y, int z, int cx0, int cy0, int cz0) {
        int lx = x - cx0, ly = y - cy0, lz = z - cz0;
        return ((lx >> 3) << 6) | ((lz >> 3) << 3) | (ly >> 3);
    }

    // ── 2. the sight walk: nearest position + rough count at 64 and 128 ───────

    @Test
    void sight_finds_the_nearest_position_and_rough_count_at_radius_64() {
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        // Dirt at 5 blocks (in the R32 shell), grass at 3 blocks, oak at 20.
        world.put(3, 64, 0, GRASS);
        world.put(5, 64, 0, DIRT);
        world.put(20, 64, 0, OAK);
        world.put(1, 64, 2, GRASS);   // two grass blocks: count 2
        WorldQueryStore store = new WorldQueryStore(SW, world::fillCube, System::nanoTime, 8192);
        queueRings(store, 64);
        buildAll(store);

        SightQuery.Answer a = SightQuery.run(store, world::fineAt, 0, 64, 0, 64, 8);
        assertNotNull(a, "the sight walk answered");
        assertFalse(a.partial(), "every shell to 64 is built: complete");
        Map<String, SightQuery.Kind> byKind = byKind(a);
        assertTrue(byKind.containsKey(GRASS), "grass is listed");
        assertTrue(byKind.containsKey(DIRT), "dirt is listed");
        assertTrue(byKind.containsKey(OAK), "oak_log is listed");
        assertEquals(2.24, byKind.get(GRASS).nearestDist(), 0.05, "nearest grass is at (1,64,2) dist ~2.24");
        assertEquals(5.0, byKind.get(DIRT).nearestDist(), 0.01);
        assertEquals(20.0, byKind.get(OAK).nearestDist(), 0.01);
        assertEquals(2, byKind.get(GRASS).count(), "rough count of grass = 2");
        assertEquals(1, byKind.get(DIRT).count());
        assertEquals(1, byKind.get(OAK).count());
        // kinds ordered by nearest distance ascending.
        List<String> order = a.kinds().stream().map(SightQuery.Kind::kind).toList();
        assertEquals(List.of(GRASS, DIRT, OAK), order, "ordered by nearest distance: " + order);
    }

    @Test
    void sight_at_a_non_aligned_origin_orders_cells_by_lower_bound_distance() {
        // Reviewer probe: origin (5, 65, 5); oak_log at (4,65,5) d=1 (dist2 1)
        // and (9,65,5) d=4 (dist2 16). The two blocks sit in different 8³
        // cells: (0,64,0) with its min corner 5 blocks from the origin, and
        // (8,64,0) whose min corner is 3 away but whose lower bound (origin
        // clipped to the box) is 4 vs 5. A min-corner order reads the farther
        // cell first and reports (9,65,5) d=4; the lower-bound order reports
        // (4,65,5) d=1.
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(4, 65, 5, OAK);
        world.put(9, 65, 5, OAK);
        WorldQueryStore store = new WorldQueryStore(SW, world::fillCube, System::nanoTime, 8192);
        Map<WorldQueryStore.Key, String[]> q = new LinkedHashMap<>();
        for (int s : SightQuery.shells(64)) {
            for (int[] c : ShellGeometry.ringCubeCoords(0, 0, s, 0)) {
                q.put(WorldQueryStore.Key.of(SW, c[0], c[1], c[2]), new String[]{STONE});
            }
        }
        for (int[] c : ShellGeometry.ringCubeCoords(5, 5, 32, 0)) {
            q.put(WorldQueryStore.Key.of(SW, c[0], c[1], c[2]), new String[]{STONE});
        }
        store.applyQueueRequests(q);
        buildAll(store);

        SightQuery.Answer a = SightQuery.run(store, world::fineAt, 5, 65, 5, 64, 8);
        SightQuery.Kind oak = byKind(a).get(OAK);
        assertNotNull(oak, "oak_log is listed");
        assertEquals(1.0, oak.nearestDist(), 0.01, "nearest is (4,65,5) at d=1 (not (9,65,5) d=4)");
        assertEquals(4, oak.x());
        assertEquals(65, oak.y());
        assertEquals(5, oak.z());
        assertEquals(2, oak.count(), "both oak logs counted");
    }

    @Test
    void sight_walks_the_ladder_from_32_to_the_radius() {
        // Radius 64 walks shells 32 then 64; radius 128 walks 32, 64, 128.
        assertArrayEquals(new int[]{32, 64}, SightQuery.shells(64), "radius 64 -> [32, 64]");
        assertArrayEquals(new int[]{32, 64, 128}, SightQuery.shells(128), "radius 128 -> [32, 64, 128]");
        assertArrayEquals(new int[]{32, 64, 100}, SightQuery.shells(100), "radius 100 -> [32, 64, 100]");
        assertArrayEquals(new int[]{32}, SightQuery.shells(32));
    }

    private static void assertArrayEquals(int[] exp, int[] got, String msg) {
        org.junit.jupiter.api.Assertions.assertArrayEquals(exp, got, msg);
    }

    private static void assertArrayEquals(int[] exp, int[] got) {
        org.junit.jupiter.api.Assertions.assertArrayEquals(exp, got);
    }

    @Test
    void sight_at_radius_128_finds_a_kind_beyond_64() {
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(100, 64, 0, OAK);  // at 100 blocks: only the R128 shell reaches it
        world.put(4, 64, 0, DIRT);
        WorldQueryStore store = new WorldQueryStore(SW, world::fillCube, System::nanoTime, 8192);
        queueRings(store, 128);
        buildAll(store);
        SightQuery.Answer a = SightQuery.run(store, world::fineAt, 0, 64, 0, 128, 8);
        Map<String, SightQuery.Kind> byKind = byKind(a);
        assertTrue(byKind.containsKey(OAK), "oak_log at 100 blocks is found at radius 128");
        assertEquals(100.0, byKind.get(OAK).nearestDist(), 0.01);
    }

    // ── 3. top N truncation, radius clamp ────────────────────────────────────

    @Test
    void sight_top_truncates_and_is_never_more_than_12() {
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        // 14 kinds at increasing distances.
        for (int i = 0; i < 14; i++) {
            world.put(i + 1, 64, 0, "minecraft:kind" + i);
        }
        WorldQueryStore store = new WorldQueryStore(SW, world::fillCube, System::nanoTime, 8192);
        queueRings(store, 64);
        buildAll(store);
        SightQuery.Answer a = SightQuery.run(store, world::fineAt, 0, 64, 0, 64, 5);
        assertEquals(5, a.kinds().size(), "top=5: at most 5 kinds");
        SightQuery.Answer a12 = SightQuery.run(store, world::fineAt, 0, 64, 0, 64, 50);
        assertEquals(12, a12.kinds().size(), "top is never more than 12");
    }

    @Test
    void sight_clamps_a_radius_above_128() {
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(4, 64, 0, DIRT);
        WorldQueryStore store = new WorldQueryStore(SW, world::fillCube, System::nanoTime, 8192);
        queueRings(store, 128);
        buildAll(store);
        SightQuery.Answer a = SightQuery.run(store, world::fineAt, 0, 64, 0, 512, 8);
        assertTrue(a.radiusClamped(), "a radius above 128 is clamped");
        assertArrayEquals(new int[]{32, 64, 128}, SightQuery.shells(512), "clamped to 128");
    }

    // ── 4. partial: unbuilt or unloaded is unknown, never absent ──────────────

    @Test
    void an_unbuilt_shell_makes_the_answer_partial_and_never_reports_the_kind_absent() {
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(4, 64, 0, DIRT);
        WorldQueryStore store = new WorldQueryStore(SW, world::fillCube, System::nanoTime, 8192);
        // Build only the R32 ring; the R64 ring is never built (unknown).
        Map<WorldQueryStore.Key, String[]> r32 = new LinkedHashMap<>();
        for (int[] c : ShellGeometry.ringCubeCoords(0, 0, 32, 0)) {
            r32.put(WorldQueryStore.Key.of(SW, c[0], c[1], c[2]), new String[]{STONE});
        }
        store.applyQueueRequests(r32);
        buildAll(store);
        SightQuery.Answer a = SightQuery.run(store, world::fineAt, 0, 64, 0, 64, 8);
        assertTrue(a.partial(), "an unbuilt shell in the extent -> partial: true");
        assertTrue(a.ringUnloaded() > 0, "the unbuilt shell's cubes are counted as unloaded/unknown");
        // Dirt is still reported (it was confirmed in the built R32 ring)...
        assertTrue(byKind(a).containsKey(DIRT), "the dirt confirmed in the built ring is reported");
        // ...but a kind in the unbuilt ring is NOT reported absent, and the
        // answer says partial.
        assertFalse(a.kinds().stream().anyMatch(k -> k.kind().equals(OAK)),
                "a kind never confirmed is not invented");
    }

    @Test
    void a_kind_only_tallied_but_never_fine_confirmed_has_no_nearest_entry() {
        // The presence mask says a cell is occupied, but the fine read says the
        // cell holds a different block (stale/ghost mask): the kind tallied is
        // never confirmed, so no entry with a nearest is emitted.
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(4, 64, 0, DIRT);
        WorldQueryStore store = new WorldQueryStore(SW, world::fillCube, System::nanoTime, 8192);
        queueRings(store, 64);
        buildAll(store);
        // Fine read returns null (unloaded) everywhere: no kind is confirmed.
        SightQuery.Answer a = SightQuery.run(store, (x, y, z) -> null, 0, 64, 0, 64, 8);
        assertTrue(a.kinds().isEmpty(), "no confirmed nearest -> no kind entry: " + a.kinds());
    }

    // ── 5. the JSON answer: bounded, structured, at most 8,192 bytes ──────────

    @Test
    void the_answer_json_is_bounded_and_carries_the_shape() {
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(3, 64, 0, GRASS);
        world.put(5, 64, 0, DIRT);
        WorldQueryStore store = new WorldQueryStore(SW, world::fillCube, System::nanoTime, 8192);
        queueRings(store, 64);
        buildAll(store);
        SightQuery.Answer a = SightQuery.run(store, world::fineAt, 0, 64, 0, 64, 8);
        String json = WorldQueryJson.sightToCompactJson(SightJson.answer(a));
        assertTrue(json.length() <= 8192, "the whole body is at most 8,192 bytes: " + json.length());
        com.google.gson.JsonObject root = com.google.gson.JsonParser.parseString(json).getAsJsonObject();
        assertTrue(root.has("kinds"), "kinds present: " + json);
        assertTrue(root.get("kinds").isJsonArray());
        var first = root.getAsJsonArray("kinds").get(0).getAsJsonObject();
        assertTrue(first.has("kind") && first.has("nearest") && first.has("count"), "kind/nearest/count: " + first);
        assertTrue(first.getAsJsonObject("nearest").has("x"));
        assertTrue(first.getAsJsonObject("nearest").has("dist"));
        assertTrue(root.has("ring"), "ring.unloaded present");
        assertTrue(root.has("ms"));
        assertTrue(root.has("bytes"));
    }

    // ── helpers ──────────────────────────────────────────────────────────────

    private static Map<String, SightQuery.Kind> byKind(SightQuery.Answer a) {
        Map<String, SightQuery.Kind> out = new LinkedHashMap<>();
        for (SightQuery.Kind k : a.kinds()) out.put(k.kind(), k);
        return out;
    }

    private static void queueRings(WorldQueryStore store, int radius) {
        int[] shells = SightQuery.shells(radius);
        Map<WorldQueryStore.Key, String[]> q = new LinkedHashMap<>();
        int prev = 0;
        for (int s : shells) {
            for (int[] c : ShellGeometry.ringCubeCoords(0, 0, s, prev)) {
                q.put(WorldQueryStore.Key.of(SW, c[0], c[1], c[2]), new String[]{STONE});
            }
            prev = s;
        }
        store.applyQueueRequests(q);
    }

    private static void buildAll(WorldQueryStore store) {
        long t0 = System.nanoTime();
        while (store.hasPending() && System.nanoTime() - t0 < 60_000_000_000L) {
            store.tickBuild(200_000);
        }
        assertFalse(store.hasPending(), "the queued cubes did not build");
    }
}

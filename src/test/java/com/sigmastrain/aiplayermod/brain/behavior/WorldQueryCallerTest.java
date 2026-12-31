package com.sigmastrain.aiplayermod.brain.behavior;

import com.sigmastrain.aiplayermod.worldquery.CoarseQuery;
import com.sigmastrain.aiplayermod.worldquery.ShellGeometry;
import com.sigmastrain.aiplayermod.worldquery.WorldQueryCoreTest;
import com.sigmastrain.aiplayermod.worldquery.WorldQueryCoreTest.FakeWorld;
import com.sigmastrain.aiplayermod.worldquery.WorldQueryStore;
import com.sigmastrain.aiplayermod.worldquery.CoarseCube;
import net.minecraft.core.BlockPos;
import org.junit.jupiter.api.Test;

import java.lang.reflect.Field;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.atomic.AtomicLong;
import java.util.concurrent.atomic.AtomicReference;

import static org.junit.jupiter.api.Assertions.assertArrayEquals;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * The two world-query CALLERS (design §7, spec "The search callers use the
 * query with a fallback"), driven through the same decision functions the
 * behaviours call, over real {@link CoarseQuery.Answer} objects produced by
 * {@link CoarseQuery#run} on a fake world (the core fixture).
 *
 * <p>Covers:
 * <ul>
 *   <li>WideSearchBehavior: a target at ~40 in a radius-16-start ladder is
 *       found in the 64 shell; one query is issued per search, never one per
 *       shell; per-shell NONE counts are that shell's ring; pending → fallback;</li>
 *   <li>MineBehavior: the query answer is the move: nearest hit, complete vs
 *       not (unloaded / pending), stale live id rejected to the scan;</li>
 *   <li>the query answer equals the budgeted {@link BlockScanCursor} scan's
 *       answer: same nearest position on the fixture, both from the real
 *       cursor, so the query is not a different search.</li>
 * </ul>
 */
public class WorldQueryCallerTest {

    private static final String OAK = "minecraft:oak_log";

    private static final int MIN_Y = -64;
    private static final int MAX_Y = 384;

    // ── fixture helpers ──────────────────────────────────────────────────

    /** A store over the fake world, built to completion (one pass). */
    private static WorldQueryStore builtStore(FakeWorld world, String[] targets) {
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                world::fillCube, clock::get, WorldQueryStore.MAX_CUBES);
        // Ask once to queue the whole ladder's cubes (32..512), then drain.
        // Run 13d: a radius-64 walk's ladder is only [32, 64]; this fixture
        // serves answers up to radius 512 (and 16, which adds shell 16).
        CoarseQuery.CubeProvider provider = (cx, cy, cz, t) -> store.cube(cx, cy, cz, t);
        CoarseQuery.run(0, 0, 512, targets, provider, world::fineAt, store::pending);
        WorldQueryCoreTest.buildAll(store, 5000);
        clock.addAndGet(1000);
        return store;
    }

    private static CoarseQuery.Answer answer(WorldQueryStore store, FakeWorld world, int ox, int oz,
                                             int radius, List<String> targets) {
        return WorldQueryCoreTest.run(store, world, ox, oz, radius, targets);
    }

    /** A world with one oak block at ({@code x}, 70, 0). */
    private static FakeWorld worldWithOakAt(int x) {
        FakeWorld w = new FakeWorld();
        w.put(x, 70, 0, OAK);
        return w;
    }

    private static WideSearchBehavior.LiveId live(FakeWorld w) {
        return (x, y, z) -> w.fineAt(x, y, z);
    }

    // ── WideSearchBehavior: hit in the 64 shell for a radius-16 start ────

    @Test
    void wide_search_radius_16_start_finds_a_target_at_47_in_the_64_shell() {
        // A target ~40 blocks east (x=47; the block's cell origin is 40..47)
        // is outside the 16 and 32 shells and inside the 64 shell.
        FakeWorld w = worldWithOakAt(47);
        String[] targets = {OAK};
        WorldQueryStore store = builtStore(w, targets);
        int start = WideSearchBehavior.resolveStartRadius("16", 256);
        int[] shells = WideSearchBehavior.shellSequence(start);
        assertEquals(16, shells[0]);
        assertEquals(32, shells[1]);
        assertEquals(64, shells[2]);

        CoarseQuery.Answer ans = answer(store, w, 0, 0, start, List.of(OAK));

        // shell 0 (16) and shell 1 (32): no hit in this shell's ring
        WideSearchBehavior.ShellOutcome s0 = WideSearchBehavior.decideShell(ans, targets, shells, 0, "oak_log", live(w));
        WideSearchBehavior.ShellOutcome s1 = WideSearchBehavior.decideShell(ans, targets, shells, 1, "oak_log", live(w));
        WideSearchBehavior.ShellOutcome s2 = WideSearchBehavior.decideShell(ans, targets, shells, 2, "oak_log", live(w));
        assertEquals(WideSearchBehavior.ShellOutcome.Kind.NONE_CLEAN, s0.kind);
        assertEquals(WideSearchBehavior.ShellOutcome.Kind.NONE_CLEAN, s1.kind);
        assertEquals(WideSearchBehavior.ShellOutcome.Kind.HIT, s2.kind,
                "a target at 47 must be found in the 64 shell, not in 16/32");
        assertEquals(new BlockPos(47, 70, 0), s2.pos);
        assertEquals(64, s2.hitShell, "the hit's shell is the 64 radius");
    }

    // ── WideSearchBehavior: one query per search, not one per shell ─────

    @Test
    void wide_search_issues_the_query_once_across_a_no_hit_multi_shell_search() {
        // A no-hit search over the ladder 16,32,64,128,256,512 (6 shells):
        // the answer is issued once and re-read for every shell.
        FakeWorld w = new FakeWorld(); // no oak anywhere
        String[] targets = {OAK};
        WorldQueryStore store = builtStore(w, targets);
        int start = 16;
        int[] shells = WideSearchBehavior.shellSequence(start);
        assertEquals(6, shells.length);

        CoarseQuery.Answer ans = answer(store, w, 0, 0, start, List.of(OAK));
        final int[] fetches = {0};
        WideSearchBehavior b = new WideSearchBehavior();
        // Drive the real start-query-once path through the test seams: the
        // same issueQuery/shellQueryFor code beginShell calls.
        setField(b, "searchTarget", "oak_log");
        setField(b, "shellRadii", shells);
        setField(b, "center", new BlockPos(0, 70, 0));
        setField(b, "queryFetcher", (java.util.function.BiFunction<Integer, String[], CoarseQuery.Answer>)
                (rad, tg) -> { fetches[0]++; return ans; });
        setField(b, "queryTargetSupplier", (java.util.function.Supplier<List<String>>) () -> List.of(OAK));
        setField(b, "queryAnswer", null);
        setField(b, "queryIssued", false);
        setField(b, "queryTargets", null);

        for (int si = 0; si < shells.length; si++) {
            setField(b, "shellIndex", si);
            WideSearchBehavior.ShellOutcome o = invokeShellQueryFor(b, si);
            assertEquals(WideSearchBehavior.ShellOutcome.Kind.NONE_CLEAN, o.kind, "shell index " + si);
        }
        assertEquals(1, fetches[0],
                "a no-hit search over 6 shells must issue the world query exactly once, issued " + fetches[0]);
        assertEquals(1, ((Integer) getField(b, "queryIssueCount")).intValue());
    }

    @Test
    void wide_search_never_reissues_the_query_after_a_failed_first_attempt() {
        // The first (only) query attempt returned null (e.g. timeout). The
        // query was issued; every later shell must fall back to the cell scan
        // without issuing again.
        final int[] fetches = {0};
        WideSearchBehavior b = new WideSearchBehavior();
        int[] shells = WideSearchBehavior.shellSequence(64);
        setField(b, "searchTarget", "oak_log");
        setField(b, "shellRadii", shells);
        setField(b, "center", new BlockPos(0, 70, 0));
        setField(b, "queryFetcher", (java.util.function.BiFunction<Integer, String[], CoarseQuery.Answer>)
                (rad, tg) -> { fetches[0]++; return null; });
        setField(b, "queryTargetSupplier", (java.util.function.Supplier<List<String>>) () -> List.of(OAK));
        setField(b, "queryAnswer", null);
        setField(b, "queryIssued", false);
        setField(b, "queryTargets", null);

        for (int si = 0; si < shells.length; si++) {
            setField(b, "shellIndex", si);
            WideSearchBehavior.ShellOutcome o = invokeShellQueryFor(b, si);
            assertEquals(WideSearchBehavior.ShellOutcome.Kind.FALLBACK, o.kind, "shell " + si);
        }
        assertEquals(1, fetches[0],
                "a failed query must be issued once, not re-attempted on every shell");
    }

    // ── WideSearchBehavior: per-shell NONE counts are that shell's ring ──

    @Test
    void wide_search_none_counts_are_the_shells_own_ring_not_the_whole_extent() {
        // No oak; only shell 512 has unloaded chunk columns. Shell 64's ring is
        // fully loaded → NONE_CLEAN; shell 512's ring is unloaded → NONE_UNLOADED.
        FakeWorld w = new FakeWorld();
        // cube column (cx=5, cz=0) spans x 320..383 — beyond the 256 ring, in 512's ring.
        w.unloadedColumns.add(FakeWorld.columnKey((5 * 64) >> 4, 0));
        String[] targets = {OAK};
        WorldQueryStore store = builtStore(w, targets);
        // Run 13d: a radius of 64 walks 32, 64; a radius of 512 walks
        // 32, 64, 128, 256, 512 (index 4 is the 512 ring).
        int[] shells = WideSearchBehavior.shellSequence(512);
        CoarseQuery.Answer ans = answer(store, w, 0, 0, 512, List.of(OAK));

        WideSearchBehavior.ShellOutcome s64 = WideSearchBehavior.decideShell(ans, targets, shells, 1, "oak_log", live(w));
        WideSearchBehavior.ShellOutcome s512 = WideSearchBehavior.decideShell(ans, targets, shells, 4, "oak_log", live(w));
        assertEquals(WideSearchBehavior.ShellOutcome.Kind.NONE_CLEAN, s64.kind,
                "shell 64's ring is loaded: NONE_CLEAN");
        assertEquals(ShellGeometry.ringCubes(64, 32), s64.loadedCubes,
                "shell 64 reports its own ring cube count (the 64 ring minus the 32 ring)");
        assertEquals(WideSearchBehavior.ShellOutcome.Kind.NONE_UNLOADED, s512.kind,
                "shell 512's ring holds unloaded cubes: reported unknown, not absent");
        assertTrue(s512.unloadedCubes > 0);
    }

    // ── WideSearchBehavior: pending shell → fallback (cell scan) ─────────

    @Test
    void wide_search_pending_shell_falls_back_to_the_cell_scan() {
        FakeWorld w = new FakeWorld();
        String[] targets = {OAK};
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld",
                w::fillCube, clock::get, WorldQueryStore.MAX_CUBES);
        // No build tick: every cube is pending, so the answer's shell is pending.
        int[] shells = WideSearchBehavior.shellSequence(64);
        CoarseQuery.Answer ans = answer(store, w, 0, 0, 64, List.of(OAK));
        WideSearchBehavior.ShellOutcome s64 = WideSearchBehavior.decideShell(ans, targets, shells, 0, "oak_log", live(w));
        assertEquals(WideSearchBehavior.ShellOutcome.Kind.FALLBACK, s64.kind,
                "a shell still building is not an answer: the existing cell scan runs");
    }

    // ── MineBehavior: the query answer is the move ───────────────────────

    @Test
    void mine_query_returns_the_nearest_hit_and_marks_it_not_complete() {
        FakeWorld w = worldWithOakAt(30);
        w.put(50, 70, 0, OAK);
        String[] targets = {OAK};
        WorldQueryStore store = builtStore(w, targets);
        CoarseQuery.Answer ans = answer(store, w, 0, 0, 64, List.of(OAK));
        List<String> qTargets = MineBehavior.queryTargetsFor("oak_log");
        assertEquals(List.of("minecraft:oak_log"), qTargets);

        MineBehavior.QueryDecision d = MineBehavior.decideQuery(ans, qTargets, "oak_log",
                pos -> w.fineAt(pos.getX(), pos.getY(), pos.getZ()));
        assertNotNull(d.hit(), "the query must return the nearest oak");
        assertEquals(new BlockPos(30, 70, 0), new BlockPos(d.hit().x(), d.hit().y(), d.hit().z()));
        assertFalse(d.complete(), "a hit is not an empty extent");
    }

    @Test
    void mine_query_on_a_fully_loaded_empty_extent_is_complete_and_skips_the_scan() {
        FakeWorld w = new FakeWorld(); // no oak
        String[] targets = {OAK};
        WorldQueryStore store = builtStore(w, targets);
        CoarseQuery.Answer ans = answer(store, w, 0, 0, 64, List.of(OAK));
        MineBehavior.QueryDecision d = MineBehavior.decideQuery(ans, MineBehavior.queryTargetsFor("oak_log"),
                "oak_log", pos -> w.fineAt(pos.getX(), pos.getY(), pos.getZ()));
        assertNull(d.hit());
        assertTrue(d.complete(),
                "every shell built, loaded, no unloaded cube: the query proves absence and the scan is skipped");
    }

    @Test
    void mine_query_rejects_a_stale_hit_whose_live_id_is_not_the_searched_block() {
        // The coarse mask said oak, but the live block is now stone (changed
        // since the cube was built): the hit must not be taken; the scan runs.
        FakeWorld w = worldWithOakAt(30);
        String[] targets = {OAK};
        WorldQueryStore store = builtStore(w, targets);
        CoarseQuery.Answer ans = answer(store, w, 0, 0, 64, List.of(OAK));
        MineBehavior.QueryDecision d = MineBehavior.decideQuery(ans, MineBehavior.queryTargetsFor("oak_log"),
                "oak_log", pos -> "minecraft:stone");
        assertNull(d.hit(), "a hit that no longer matches the live block id must be rejected");
    }

    @Test
    void mine_query_with_unloaded_cubes_is_not_complete() {
        FakeWorld w = new FakeWorld();
        w.unloadedColumns.add(FakeWorld.columnKey(0, 0)); // inside the radius-64 shells
        String[] targets = {OAK};
        WorldQueryStore store = builtStore(w, targets);
        CoarseQuery.Answer ans = answer(store, w, 0, 0, 64, List.of(OAK));
        MineBehavior.QueryDecision d = MineBehavior.decideQuery(ans, MineBehavior.queryTargetsFor("oak_log"),
                "oak_log", pos -> w.fineAt(pos.getX(), pos.getY(), pos.getZ()));
        assertNull(d.hit());
        assertFalse(d.complete(),
                "unloaded cubes are unknown, not absent: the scan must still run");
    }

    @Test
    void mine_targets_are_the_id_plus_the_deepslate_variant_for_ore_and_empty_for_log_family() {
        assertEquals(List.of("minecraft:iron_ore", "minecraft:deepslate_iron_ore"),
                MineBehavior.queryTargetsFor("iron_ore"));
        assertTrue(MineBehavior.queryTargetsFor("log").isEmpty());
        assertTrue(MineBehavior.queryTargetsFor("logs").isEmpty());
    }

    // ── run 13 §12h.3: a partial answer with null nearest is "not found yet" ─

    /**
     * A partial answer (lead condition 2026-12-29 10:23Z): the R32 shell was
     * walked and held no hit; the R64 shell and the rest of the ladder are
     * pending ({@code built:false, pending:true}), the target's nearest is
     * null and the answer is flagged {@code partial=true}.
     */
    private static CoarseQuery.Answer partialNoHitAtR64() {
        String[] targets = {OAK};
        // Run 13d: a radius-64 walk's ladder is 32, 64 (the 64 shell is the
        // pending one here); ShellGeometry.shellSequence(64) is [32, 64].
        int[] shells = ShellGeometry.shellSequence(64);
        assertArrayEquals(new int[]{32, 64}, shells);
        @SuppressWarnings("unchecked")
        List<CoarseQuery.ShellHit>[] shellList = new List[]{new ArrayList<>()};
        shellList[0].add(new CoarseQuery.ShellHit(32, null, 0, 0, 0, 0, 0, true, false, 0, 0));
        CoarseQuery.Answer a = CoarseQuery.partialSnapshot(targets, new CoarseQuery.Hit[1], new int[]{-1},
                new int[1], shellList, new int[]{32, 64}, 1, 0, 5, false);
        assertTrue(a.partial(), "the snapshot is marked partial");
        return a;
    }

    @Test
    void mine_query_reads_partial_plus_null_nearest_as_not_found_yet_never_complete() {
        CoarseQuery.Answer ans = partialNoHitAtR64();
        MineBehavior.QueryDecision d = MineBehavior.decideQuery(ans, MineBehavior.queryTargetsFor("oak_log"),
                "oak_log", pos -> "minecraft:air");
        assertNull(d.hit(), "no confirmed hit in the partial answer");
        assertFalse(d.complete(),
                "partial + nearest null is 'not found yet', never 'none in range': the scan must run");
    }

    @Test
    void mine_query_with_a_confirmed_hit_in_a_partial_answer_still_returns_the_hit() {
        String[] targets = {OAK};
        int[] shells = ShellGeometry.shellSequence(32);
        CoarseQuery.Hit h = new CoarseQuery.Hit(5, 70, 0, 5.0, 32);
        @SuppressWarnings("unchecked")
        List<CoarseQuery.ShellHit>[] shellList = new List[]{new ArrayList<>()};
        shellList[0].add(new CoarseQuery.ShellHit(32, h, 1, 0, 0, 0, 0, true, false, 0, 0));
        CoarseQuery.Answer ans = CoarseQuery.partialSnapshot(targets, new CoarseQuery.Hit[]{h}, new int[]{0},
                new int[]{1}, shellList, new int[]{32, 64}, 1, 0, 5, false);
        MineBehavior.QueryDecision d = MineBehavior.decideQuery(ans, List.of(OAK), "oak_log",
                pos -> OAK);
        assertNotNull(d.hit(), "a hit confirmed in a walked shell is still a hit");
        assertEquals(new BlockPos(5, 70, 0), new BlockPos(d.hit().x(), d.hit().y(), d.hit().z()));
        assertFalse(d.complete());
    }

    @Test
    void wide_search_reads_a_walked_clean_shell_of_a_partial_answer_as_none_and_a_pending_one_as_fallback() {
        CoarseQuery.Answer ans = partialNoHitAtR64();
        String[] targets = {OAK};
        // Run 13d: the partial answer's ladder is [32, 64] (the 64 shell pending).
        int[] shells = WideSearchBehavior.shellSequence(64);
        assertArrayEquals(new int[]{32, 64}, shells);
        WideSearchBehavior.ShellOutcome s32 = WideSearchBehavior.decideShell(ans, targets, shells, 0, "oak_log",
                (x, y, z) -> "minecraft:air");
        WideSearchBehavior.ShellOutcome s64 = WideSearchBehavior.decideShell(ans, targets, shells, 1, "oak_log",
                (x, y, z) -> "minecraft:air");
        assertEquals(WideSearchBehavior.ShellOutcome.Kind.NONE_CLEAN, s32.kind,
                "R32 was walked and is clean: no hit in its ring");
        assertEquals(WideSearchBehavior.ShellOutcome.Kind.FALLBACK, s64.kind,
                "R64 is pending in the partial answer: the cell scan runs, never a 'none'");
    }

    // ── the query answer == the budgeted scan's answer on the fixture ────

    @Test
    void wide_search_query_and_budgeted_scan_agree_on_the_nearest_hit() {
        // The query's nearest oak must be the block id the real budgeted
        // BlockScanCursor finds first (the scan stops on the first match).
        FakeWorld w = worldWithOakAt(47);
        w.put(-30, 70, 20, OAK);
        String[] targets = {OAK};
        WorldQueryStore store = builtStore(w, targets);
        CoarseQuery.Answer ans = answer(store, w, 0, 0, 64, List.of(OAK));
        MineBehavior.QueryDecision d = MineBehavior.decideQuery(ans, MineBehavior.queryTargetsFor("oak_log"),
                "oak_log", pos -> w.fineAt(pos.getX(), pos.getY(), pos.getZ()));
        assertNotNull(d.hit());
        double qDist = Math.hypot(d.hit().x(), d.hit().z());

        // The existing budgeted scan over the same radius, one read per step
        // (budget = 1), stops at the first oak the query reports as nearest.
        BlockScanCursor cursor = BlockScanCursor.shell(0, 70, 0, 64, MIN_Y, MAX_Y);
        final BlockPos[] scanned = {null};
        while (!cursor.isExhausted() && scanned[0] == null) {
            BlockScanCursor.BlockVisitor v = (x, y, z) -> {
                if ("minecraft:oak_log".equals(w.fineAt(x, y, z))) {
                    scanned[0] = new BlockPos(x, y, z);
                    return true;
                }
                return false;
            };
            cursor.step(1, v);
        }
        assertNotNull(scanned[0], "the scan must find an oak in the same radius");
        double sDist = Math.hypot(scanned[0].getX(), scanned[0].getZ());
        assertEquals(qDist, sDist, 1e-9,
                "query nearest " + qDist + " vs scan first " + sDist + " at " + scanned[0]);
    }

    // ── reflection helpers for the private query-once control ────────────

    private static void setField(Object o, String name, Object v) {
        try {
            Field f = o.getClass().getDeclaredField(name);
            f.setAccessible(true);
            f.set(o, v);
        } catch (ReflectiveOperationException e) {
            throw new AssertionError(e);
        }
    }

    private static Object getField(Object o, String name) {
        try {
            Field f = o.getClass().getDeclaredField(name);
            f.setAccessible(true);
            return f.get(o);
        } catch (ReflectiveOperationException e) {
            throw new AssertionError(e);
        }
    }

    private static WideSearchBehavior.ShellOutcome invokeShellQueryFor(WideSearchBehavior b, int si) {
        try {
            java.lang.reflect.Method m = WideSearchBehavior.class.getDeclaredMethod("shellQueryFor", int.class);
            m.setAccessible(true);
            return (WideSearchBehavior.ShellOutcome) m.invoke(b, si);
        } catch (ReflectiveOperationException e) {
            throw new AssertionError(e.getCause() != null ? e.getCause() : e);
        }
    }
}

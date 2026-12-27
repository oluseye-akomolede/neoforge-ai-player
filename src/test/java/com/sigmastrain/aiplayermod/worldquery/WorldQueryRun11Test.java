package com.sigmastrain.aiplayermod.worldquery;

import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import com.sigmastrain.aiplayermod.api.WorldQueryRouteDriver;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.util.List;
import java.util.Optional;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * Run 11 (lead row qitem-20261226025404-94266d065091923d): the real route
 * path, failing-first. api's WorldQueryRouteDriver drives
 * {@code POST /api/world_query} through the production bounded route,
 * {@code handleWorldQuery}, the server-thread issue hop
 * ({@code issueWorldQuery} -> {@code issueWalkFor}), and the handler step
 * ({@code awaitAndAnswerWorldQuery}, with its fire-and-forget applyWalkRequests
 * hop), with the server-thread executor overridden to this test's tick driver.
 * A real tick driver runs {@link WorldQueryService#tickUnguarded} every 50 ms
 * (20 TPS) on one server thread, and the client thread posts the request. The
 * only seams are the level/server references (a {@code MinecraftServer} and a
 * {@code ServerLevel} cannot be constructed in a unit-test JVM); no reflection.
 */
class WorldQueryRun11Test {

    private static final String SW = "minecraft:overworld";
    private static final String STONE = "minecraft:stone";
    private static final long CAP_MS = 400;

    private ExecutorService serverThread;
    private volatile boolean ticking;
    private Thread driver;

    private static String body(int radius, String target) {
        return "{\"targets\":[\"" + target + "\"],\"origin\":{\"x\":0,\"z\":0},\"radius\":" + radius + "}";
    }

    /** A saved chunk: everything in section 4 (y 64..79) is the given block. */
    private static CompletableFuture<Optional<net.minecraft.nbt.CompoundTag>> saved(int cx, int cz, String block) {
        return CompletableFuture.completedFuture(Optional.of(
                WorldQueryGhostLoadTest.savedChunk(cx, cz, List.of(
                        WorldQueryGhostLoadTest.section(4, new String[]{block},
                                WorldQueryGhostLoadTest.allOf(0))))));
    }

    /**
     * A saved chunk whose section 4 (y 64..79) holds one target block at
     * world (x, y, z), every other block air, and no other sections.
     */
    private static CompletableFuture<Optional<net.minecraft.nbt.CompoundTag>> savedAt(
            int cx, int cz, int x, int y, int z, String block) {
        return CompletableFuture.completedFuture(Optional.of(
                WorldQueryGhostLoadTest.savedChunk(cx, cz, List.of(
                        WorldQueryGhostLoadTest.section(4, new String[]{"minecraft:air", block},
                                WorldQueryGhostLoadTest.oneAt(WorldQueryGhostLoadTest.pos(x, y, z), 0, 1))))));
    }

    /** None of the chunks are loaded (saved-only world). */
    private static final WorldQueryService.LoadedColumns NONE_LOADED = (cx, cy, cz) ->
            new WorldQueryService.LoadedChunks() {
                @Override public boolean columnLoaded(int col, int row) { return false; }
                @Override public net.minecraft.world.level.chunk.LevelChunkSection section(int col, int row, int s) { return null; }
                @Override public WorldQueryService.SectionData sectionData(int col, int row, int s) { return null; }
                @Override public int minSection() { return 4; }
            };

    /**
     * Every chunk loaded; chunk (0, 0), section 0 (world y 64..79) holds one
     * oak at world (3, 70, 0) so the loaded cube's coarse mask has the cell bit
     * (a loaded cube is indexed from the loaded view; the fine read is what
     * confirms the cell).
     */
    private static final WorldQueryService.LoadedColumns ALL_LOADED = (cx, cy, cz) ->
            new WorldQueryService.LoadedChunks() {
                @Override public boolean columnLoaded(int col, int row) { return true; }
                @Override public net.minecraft.world.level.chunk.LevelChunkSection section(int col, int row, int s) { return null; }
                @Override public WorldQueryService.SectionData sectionData(int col, int row, int s) {
                    // chunk (0, 0), section index 0 (world y 64..79): x | z<<4 | y<<8 = 3 | 6<<8
                    if (cx * 4 + col == 0 && cz * 4 + row == 0 && s == 0) {
                        int[] codes = new int[4096];
                        codes[3 | (6 << 8)] = 1;
                        return new WorldQueryService.SectionData(
                                new String[]{"", WorldQueryCoreTest.OAK}, codes, 1);
                    }
                    return null;
                }
                @Override public int minSection() { return 4; }
            };

    /** The real tick driver: one server-thread tick every 50 ms. */
    private void startDriver(WorldQueryService svc) {
        serverThread = Executors.newSingleThreadExecutor(r -> {
            Thread t = new Thread(r, "wq11-server");
            t.setDaemon(true);
            return t;
        });
        ticking = true;
        driver = new Thread(() -> {
            while (ticking) {
                try {
                    serverThread.submit(() -> svc.tickUnguarded(k -> true)).get(2, TimeUnit.SECONDS);
                    Thread.sleep(50);
                } catch (InterruptedException e) {
                    return;
                } catch (Exception e) {
                    if (!ticking) return;
                }
            }
        }, "wq11-ticker");
        driver.setDaemon(true);
        driver.start();
    }

    @AfterEach
    void stopDriver() {
        ticking = false;
        if (driver != null) driver.interrupt();
        if (serverThread != null) serverThread.shutdownNow();
        WorldQueryService.get().clearForTest();
    }

    private static JsonObject json(WorldQueryRouteDriver.Result r) {
        return JsonParser.parseString(r.body).getAsJsonObject();
    }

    /** Fine match for a saved-only world: the production saved-data branch. */
    private static CoarseQuery.FineMatch savedFine(WorldQueryService svc, String target) {
        return svc.fineFor((cx, cz) -> false, (x, y, z, t) -> false, SW, new String[]{target});
    }

    private WorldQueryRouteDriver.Result postSaved(WorldQueryService svc, WorldQueryStore store, String target)
            throws Exception {
        return WorldQueryRouteDriver.post(serverThread, store, savedFine(svc, target), body(64, target));
    }

    // ── (1) R64 saved-only common block: 200, nearest saved, wall < 400 ms ─────

    @Test
    void r64_saved_only_common_block_answers_200_with_saved_nearest_under_400ms() throws Exception {
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        GhostSource.ColumnStore cs = new GhostSource.ColumnStore(
                (cx, cz) -> (cx == 0 && cz == 0) ? savedAt(cx, cz, 3, 66, 0, STONE) : saved(cx, cz, STONE),
                SavedSections::parse);
        WorldQueryStore store = svc.newStore(SW, NONE_LOADED, cs, System::nanoTime);
        svc.putStoreForTest(SW, store);
        svc.putColumnStoreForTest(SW, cs);
        startDriver(svc);
        long t0 = System.nanoTime();
        WorldQueryRouteDriver.Result r = postSaved(svc, store, STONE);
        long wallMs = (System.nanoTime() - t0) / 1_000_000L;
        assertEquals(200, r.status, "saved-only R64 call answers 200 (not 503): " + r.body);
        JsonObject target = json(r).getAsJsonObject("targets").getAsJsonObject(STONE);
        assertNotNull(target, "target entry present: " + r.body);
        JsonObject nearest = target.getAsJsonObject("nearest");
        assertNotNull(nearest, "nearest non-null: " + r.body);
        assertEquals("saved", nearest.get("source").getAsString(), "marked source saved: " + r.body);
        assertTrue(wallMs < CAP_MS, "wall under 400 ms, took " + wallMs + " ms");
    }

    // ── (2) the same with the ring cold (nothing built) ────────────────────────

    @Test
    void r64_saved_only_ring_cold_still_answers_200_from_saved_data_under_400ms() throws Exception {
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        GhostSource.ColumnStore cs = new GhostSource.ColumnStore(
                (cx, cz) -> (cx == 0 && cz == 0) ? savedAt(cx, cz, 3, 66, 0, STONE) : saved(cx, cz, STONE),
                SavedSections::parse);
        WorldQueryStore store = svc.newStore(SW, NONE_LOADED, cs, System::nanoTime);
        assertEquals(0, store.queueDepth(), "the ring is cold: nothing built or queued");
        svc.putStoreForTest(SW, store);
        svc.putColumnStoreForTest(SW, cs);
        startDriver(svc);
        long t0 = System.nanoTime();
        WorldQueryRouteDriver.Result r = postSaved(svc, store, STONE);
        long wallMs = (System.nanoTime() - t0) / 1_000_000L;
        assertEquals(200, r.status, "cold ring saved-only R64 answers 200, not 503: " + r.body);
        JsonObject target = json(r).getAsJsonObject("targets").getAsJsonObject(STONE);
        JsonObject nearest = target == null ? null : target.getAsJsonObject("nearest");
        assertNotNull(nearest, "nearest non-null from saved data: " + r.body);
        assertEquals("saved", nearest.get("source").getAsString(), "marked source saved: " + r.body);
        assertTrue(wallMs < CAP_MS, "wall under 400 ms, took " + wallMs + " ms");
    }

    // ── (3) loaded-chunk hit: 200, no source field, one fine round-trip/shell ──

    @Test
    void a_loaded_chunk_hit_answers_200_with_no_source_field_and_one_fine_round_trip_per_shell() throws Exception {
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        String oak = WorldQueryCoreTest.OAK;
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(3, 70, 0, oak);
        GhostSource.ColumnStore cs = new GhostSource.ColumnStore(
                (cx, cz) -> CompletableFuture.completedFuture(Optional.empty()), SavedSections::parse);
        WorldQueryStore store = svc.newStore(SW, ALL_LOADED, cs, System::nanoTime);
        svc.putStoreForTest(SW, store);
        svc.putColumnStoreForTest(SW, cs);
        // Settle the index first (on the server thread) so only the fine read
        // happens: queue the whole R=64 ring and build it to completion before
        // the walk starts (a cold ring cannot be built inside the 400 ms walk
        // budget on a 50 ms tick cadence).
        java.util.Map<WorldQueryStore.Key, String[]> ringQ = new java.util.LinkedHashMap<>();
        for (int[] c : ShellGeometry.ringCubeCoords(0, 0, 64, 0)) {
            ringQ.put(WorldQueryStore.Key.of(SW, c[0], c[1], c[2]), new String[]{oak});
        }
        ringQ.put(WorldQueryStore.Key.of(SW, 0, 1, 0), new String[]{oak});
        store.applyQueueRequests(ringQ);
        for (int i = 0; i < 5000 && (store.hasPending() || store.hasInProgress()); i++) store.tickBuild(60);
        assertFalse(store.hasPending() || store.hasInProgress(), "the R=64 ring index settled before the walk");
        long before = svc.fineQueueForTest().drainedCount();
        startDriver(svc);
        CoarseQuery.FineMatch fine = svc.fineFor((cx, cz) -> true,
                (x, y, z, t) -> oak.equals(world.fineAt(x, y, z)), SW, new String[]{oak});
        WorldQueryRouteDriver.Result r = WorldQueryRouteDriver.post(serverThread, store, fine, body(64, oak));
        assertEquals(200, r.status, "loaded hit answers 200: " + r.body);
        JsonObject nearest = json(r).getAsJsonObject("targets").getAsJsonObject(oak)
                .getAsJsonObject("nearest");
        assertNotNull(nearest, "the loaded oak is found: " + r.body);
        assertFalse(nearest.has("source"), "a loaded-chunk hit carries no source field: " + r.body);
        long drained = svc.fineQueueForTest().drainedCount() - before;
        assertTrue(drained <= 1, "at most one fine round-trip (one batched task) for the one shell, was "
                + drained);
    }

    // ── (4) absent target over saved columns: 200 pending or empty ─────────────

    @Test
    void absent_target_answers_200_pending_or_empty_never_503() throws Exception {
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        GhostSource.ColumnStore cs = new GhostSource.ColumnStore((cx, cz) -> saved(cx, cz, "minecraft:dirt"),
                SavedSections::parse);
        WorldQueryStore store = svc.newStore(SW, NONE_LOADED, cs, System::nanoTime);
        svc.putStoreForTest(SW, store);
        svc.putColumnStoreForTest(SW, cs);
        startDriver(svc);
        WorldQueryRouteDriver.Result r = postSaved(svc, store, STONE);
        assertEquals(200, r.status, "absent target is 200 pending or empty, not 503: " + r.body);
        JsonObject out = json(r);
        JsonObject target = out.getAsJsonObject("targets").getAsJsonObject(STONE);
        assertNotNull(target, "target entry present: " + r.body);
        boolean absentOrPending = (target.has("nearest") && target.get("nearest").isJsonNull())
                || out.has("pending");
        assertTrue(absentOrPending, "absent shell (nearest null) or pending: " + r.body);
    }

    // ── (4b) a walk cut off mid-shell by its own bound is a bounded 200 ────────

    @Test
    void a_walk_cut_off_mid_shell_by_its_own_bound_is_a_200_not_a_503() throws Exception {
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        // No tick driver: the column store's reads land on the IO worker
        // (complete asynchronously), so the first ring (R=64) is unread and
        // pending with nothing to wait on — that ends the walk pending at the
        // bound (cutOff = false). To exercise the CUT-OFF ending (cutOff =
        // true) the walk's fine scan must start and still be running when the
        // bound passes. Prime the ring's cubes so the shell is settled (the
        // saved-only cubes are built by the tick path: applyQueueRequests +
        // tickBuild), then give the walk a test clock that jumps past its
        // bound in the middle of the first shell's scan (the walk's clock is
        // read at every bound check: shell, ring cube, candidate, fine group).
        // The walk then ends cut off inside the handler's wait.
        GhostSource.ColumnStore cs = new GhostSource.ColumnStore(
                (cx, cz) -> saved(cx, cz, STONE), SavedSections::parse);
        WorldQueryStore store = svc.newStore(SW, NONE_LOADED, cs, System::nanoTime);
        svc.putStoreForTest(SW, store);
        svc.putColumnStoreForTest(SW, cs);
        java.util.Map<WorldQueryStore.Key, String[]> ringQ = new java.util.LinkedHashMap<>();
        for (int[] c : ShellGeometry.ringCubeCoords(0, 0, 64, 0)) {
            ringQ.put(WorldQueryStore.Key.of(SW, c[0], c[1], c[2]), new String[]{STONE});
        }
        store.applyQueueRequests(ringQ);
        for (int i = 0; i < 5000 && (store.hasPending() || store.hasInProgress()); i++) store.tickBuild(60);
        assertFalse(store.hasPending() || store.hasInProgress(), "the R=64 ring index settled before the walk");
        // The walk's clock is read ~56 times before its first fine group
        // (shell top + one per ring cube + one per candidate cube). From the
        // 60th read on the jump is armed, so the next bound check (the next
        // group or the next shell) sees the bound passed mid-shell.
        final java.util.concurrent.atomic.AtomicLong jumpAt = new java.util.concurrent.atomic.AtomicLong(-1L);
        final java.util.concurrent.atomic.AtomicInteger clockReads = new java.util.concurrent.atomic.AtomicInteger();
        svc.putWalkClockForTest(() -> {
            long now = System.nanoTime();
            // Bound checks before the candidates: the shell top and each ring
            // cube (~54). From the 60th read on, arm the jump.
            if (clockReads.incrementAndGet() > 60) jumpAt.compareAndSet(-1L, now);
            long j = jumpAt.get();
            return j < 0L ? now : j + 401_000_000L;
        });
        CoarseQuery.FineMatch routeFine = savedFine(svc, STONE);
        WorldQueryRouteDriver.Result r = WorldQueryRouteDriver.post(null, store, routeFine, body(64, STONE));
        QueryEngine.Walk w = svc.lastStartedWalkForTest();
        assertNotNull(w, "the route issued a walk");
        assertTrue(w.future().isDone(), "the walk completed inside the handler's wait");
        QueryEngine.Outcome wOut = w.future().getNow(null);
        assertNotNull(wOut, "the walk produced an Outcome");
        assertNotNull(wOut.answer(), "the Outcome carries the walk's bounded answer");
        assertTrue(wOut.answer().cutOff(), "this case exercises the cut-off ending");
        assertEquals(200, r.status, "a bounded (cut-off) walk Outcome is 200, not 503: " + r.body);
        JsonObject out = json(r);
        assertTrue(out.has("targets"), "the cut-off answer body carries the target entry: " + r.body);
        assertTrue(out.has("pending"), "the shell the bound ended in is reported pending: " + r.body);
    }

    // ── (5) handler deadline vs walk bound: the walk's Outcome is read ─────────

    @Test
    void the_handler_reads_the_walks_own_bounded_outcome_in_every_run_of_the_race_loop() throws Exception {
        WorldQueryService svc = WorldQueryService.get();
        int n = 200;
        int answered = 0;
        for (int i = 0; i < n; i++) {
            svc.clearForTest();
            java.util.concurrent.atomic.AtomicInteger reads = new java.util.concurrent.atomic.AtomicInteger();
            GhostSource.ColumnStore cs = new GhostSource.ColumnStore((cx, cz) -> {
                reads.incrementAndGet();
                return saved(cx, cz, STONE);
            }, SavedSections::parse);
            WorldQueryStore store = svc.newStore(SW, NONE_LOADED, cs, System::nanoTime);
            svc.putStoreForTest(SW, store);
            svc.putColumnStoreForTest(SW, cs);
            startDriver(svc);
            long t0 = System.nanoTime();
            WorldQueryRouteDriver.Result r = postSaved(svc, store, STONE);
            long ms = (System.nanoTime() - t0) / 1_000_000L;
            long qdAtAnswer = store.queueDepth();
            int csPending = cs.pendingCount();
            stopDriver();
            if (r.status != 200 || i < 6) {
                System.out.println("RACELOOP i=" + i + " ms=" + ms + " reads=" + reads.get() + " status="
                        + r.status + " qdAtAnswer=" + qdAtAnswer + " csPending=" + csPending + " body="
                        + r.body.substring(0, Math.min(300, r.body.length())));
            }
            assertEquals(200, r.status, "iteration " + i + ": the walk's bounded Outcome is a 200, got "
                    + r.status + ": " + r.body);
            answered++;
        }
        assertEquals(n, answered, "all " + n + " iterations answered with the walk's Outcome");
    }
}

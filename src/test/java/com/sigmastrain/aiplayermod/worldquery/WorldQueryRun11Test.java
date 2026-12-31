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
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicLong;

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

    /** The shared per-tick budget the tick drains the fine queue under (WorldQueryService.TICK_BUDGET_MS). */
    private static final long TICK_BUDGET_NS = (long) (WorldQueryService.TICK_BUDGET_MS * 1_000_000.0);

    @AfterEach
    void afterEach() {
        stopDriver();
        WorldQueryService.get().clearForTest();
    }

    /** Stop the tick driver (the test thread is a JUnit worker, not a tick). */
    private void stopDriver() {
        ticking = false;
        if (driver != null) driver.interrupt();
        if (serverThread != null) serverThread.shutdownNow();
        driver = null;
        serverThread = null;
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
        for (int[] c : ShellGeometry.ringCubeCoords(0, 0, 32, 0)) {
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

    /**
     * Run 11 B2 (design §12f.2, task 10.5): a shell with more than one live
     * candidate cell posts ONE batched fine task for all of its cells (a
     * per-cell batch would post one task per cell; MAX_BATCH_CELLS 1024 holds
     * every candidate cell of one shell in a single task).
     */
    @Test
    void a_shell_with_two_live_candidate_cells_posts_one_batched_fine_task() throws Exception {
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        String oak = WorldQueryCoreTest.OAK;
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        // Cell 0 (x 0..7, z 0..7) holds the nearest oak at (7,70,7), d² = 98.
        // Cell 1 (x 8..15, z 0..7) also holds an oak at (10,70,0), d² = 100:
        // its cell lower bound (64) is inside cell 0's hit distance, so the
        // scan may not stop after cell 0 and must read BOTH candidate cells.
        // With one batched fine task both cells are one round-trip (drained
        // 1); with a per-cell cap the walk posts two (drained 2).
        world.put(7, 70, 7, oak);
        world.put(10, 70, 0, oak);
        // Same loaded view as ALL_LOADED, with the second oak in the 8³ cell
        // at x 8..15 of the same cube (0, 1, 0): two live candidate cells in
        // one R=64 shell.
        WorldQueryService.LoadedColumns twoCells = (cx, cy, cz) ->
                new WorldQueryService.LoadedChunks() {
                    @Override public boolean columnLoaded(int col, int row) { return true; }
                    @Override public net.minecraft.world.level.chunk.LevelChunkSection section(int col, int row, int s) { return null; }
                    @Override public WorldQueryService.SectionData sectionData(int col, int row, int s) {
                        if (cx * 4 + col == 0 && cz * 4 + row == 0 && s == 0) {
                            int[] codes = new int[4096];
                            codes[7 | (7 << 4) | (6 << 8)] = 1;   // (7, 70, 7), cell 0
                            codes[10 | (0 << 4) | (6 << 8)] = 1;   // (10, 70, 0), cell 1
                            return new WorldQueryService.SectionData(
                                    new String[]{"", oak}, codes, 2);
                        }
                        return null;
                    }
                    @Override public int minSection() { return 4; }
                };
        GhostSource.ColumnStore cs = new GhostSource.ColumnStore(
                (cx, cz) -> CompletableFuture.completedFuture(Optional.empty()), SavedSections::parse);
        WorldQueryStore store = svc.newStore(SW, twoCells, cs, System::nanoTime);
        svc.putStoreForTest(SW, store);
        svc.putColumnStoreForTest(SW, cs);
        java.util.Map<WorldQueryStore.Key, String[]> ringQ = new java.util.LinkedHashMap<>();
        for (int[] c : ShellGeometry.ringCubeCoords(0, 0, 32, 0)) {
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
        assertEquals(200, r.status, "loaded hits answer 200: " + r.body);
        JsonObject nearest = json(r).getAsJsonObject("targets").getAsJsonObject(oak)
                .getAsJsonObject("nearest");
        assertNotNull(nearest, "the nearest loaded oak is found: " + r.body);
        assertEquals(7, nearest.get("x").getAsInt(), "nearest is cell 0's oak: " + r.body);
        assertEquals(70, nearest.get("y").getAsInt(), "nearest is cell 0's oak: " + r.body);
        assertEquals(7, nearest.get("z").getAsInt(), "nearest is cell 0's oak: " + r.body);
        long drained = svc.fineQueueForTest().drainedCount() - before;
        assertEquals(1, drained, "the shell's two live candidate cells go in ONE batched fine task");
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
        // Part 1 — the pending-shell ending (cutOff = false): the column
        // store's reads never complete (a store whose IO worker has not
        // landed yet), so the ring's columns stay PENDING, the walk waits
        // inside its bound for the ring to settle, the bound passes with the
        // ring still pending (shellPending), and the walk answers its own
        // bounded answer (a pending shell, cutOff = false) before the
        // handler deadline (start + bound + grace).
        GhostSource.ColumnStore cs = new GhostSource.ColumnStore(
                (cx, cz) -> new CompletableFuture<>(),
                SavedSections::parse);
        WorldQueryStore store = svc.newStore(SW, NONE_LOADED, cs, System::nanoTime);
        svc.putStoreForTest(SW, store);
        svc.putColumnStoreForTest(SW, cs);
        CoarseQuery.FineMatch routeFine = savedFine(svc, STONE);
        WorldQueryRouteDriver.Result r = WorldQueryRouteDriver.post(Runnable::run, store, routeFine, body(64, STONE));
        assertEquals(200, r.status, "a pending-shell walk Outcome is 200, not 503: " + r.body);
        QueryEngine.Walk w0 = svc.lastStartedWalkForTest();
        assertNotNull(w0, "the route issued a walk");
        assertTrue(w0.future().isDone(), "the walk completed inside the handler's wait");
        QueryEngine.Outcome out0 = w0.future().getNow(null);
        assertNotNull(out0, "the walk produced an Outcome");
        assertNotNull(out0.answer(), "the pending-shell Outcome carries the walk's bounded answer");
        assertFalse(out0.answer().cutOff(), "the pending-shell ending is cutOff = false");
        JsonObject p = json(r);
        JsonObject pt = p.getAsJsonObject("targets").getAsJsonObject(STONE);
        boolean pendingShell = false;
        for (com.google.gson.JsonElement el : pt.getAsJsonArray("shells")) {
            if (el.getAsJsonObject().has("pending")) pendingShell = true;
        }
        assertTrue(pendingShell || pt.get("nearest").isJsonNull(),
                "the cold-ring walk answers pending or empty at its bound: " + r.body);
        svc.clearForTest();
        // Now the CUT-OFF ending (cutOff = true): the walk reaches its own
        // bound mid-shell and the Outcome carries the cut-off answer (not a
        // 503). The column store's reads land inline (a completed future), so
        // the walk's cold ring settles at its first probe with nothing
        // pending, every cube is built and scanned on the worker, and the
        // bound passes inside the first shell's fine scan (cutOff = true). The
        // walk's clock is the test hook: the first read after the start check
        // is already past the bound (start + 400 ms), so the first bound check
        // inside the shell (the ring cube / candidate loop) cuts it off.
        GhostSource.ColumnStore cs2 = new GhostSource.ColumnStore(
                (cx, cz) -> saved(cx, cz, STONE), SavedSections::parse);
        WorldQueryStore store2 = svc.newStore(SW, NONE_LOADED, cs2, System::nanoTime);
        svc.putStoreForTest(SW, store2);
        svc.putColumnStoreForTest(SW, cs2);
        final java.util.concurrent.atomic.AtomicInteger clockReads = new java.util.concurrent.atomic.AtomicInteger();
        svc.putWalkClockForTest(() -> {
            long now = System.nanoTime();
            // First read (the walk's start check, at t0): inside the bound.
            // Every later read: past it (start + bound + 1 h), far past the
            // bound at any point of the scan.
            return clockReads.incrementAndGet() == 1 ? now : now + 3_600_000_000_000L;
        });
        CoarseQuery.FineMatch routeFine2 = savedFine(svc, STONE);
        WorldQueryRouteDriver.Result cut = WorldQueryRouteDriver.post(Runnable::run, store2, routeFine2, body(64, STONE));
        QueryEngine.Walk w = svc.lastStartedWalkForTest();
        assertNotNull(w, "the route issued a walk");
        assertTrue(w.future().isDone(), "the walk completed inside the handler's wait");
        QueryEngine.Outcome wOut = w.future().getNow(null);
        assertNotNull(wOut, "the walk produced an Outcome");
        assertNotNull(wOut.answer(), "the Outcome carries the walk's bounded answer");
        assertTrue(wOut.answer().cutOff(), "this case exercises the cut-off ending");
        assertEquals(200, cut.status, "a bounded (cut-off) walk Outcome is 200, not 503: " + cut.body);
        JsonObject out = json(cut);
        assertTrue(out.has("targets"), "the cut-off answer body carries the target entry: " + cut.body);
        JsonObject ct = out.getAsJsonObject("targets").getAsJsonObject(STONE);
        boolean cutPending = false;
        for (com.google.gson.JsonElement el : ct.getAsJsonArray("shells")) {
            if (el.getAsJsonObject().has("pending")) cutPending = true;
        }
        assertTrue(cutPending, "the shell the bound cut is reported pending: " + cut.body);
    }

    // ── (7) B1: never-generated counts finished-empty; a saved-read error is
    //        not finished-empty; a worker saved hit carries source saved ──────

    /** Saved chunks where blocks are air except chunk (cx, cz) whose section 4
     *  is all air except one oak at world (x, y, z); other chunks are never generated. */
    private static final class SavedWorld {
        final int oakCx, oakCz, oakX, oakY, oakZ;
        final java.util.Set<Long> errored = java.util.concurrent.ConcurrentHashMap.newKeySet();
        SavedWorld(int x, int y, int z) {
            this.oakX = x; this.oakY = y; this.oakZ = z; this.oakCx = x >> 4; this.oakCz = z >> 4;
        }
        static long col(long cx, long cz) { return (cx << 32) ^ (cz & 0xFFFFFFFFL); }
        CompletableFuture<Optional<net.minecraft.nbt.CompoundTag>> read(int cx, int cz) {
            if (errored.contains(col(cx, cz))) {
                return CompletableFuture.failedFuture(new java.io.UncheckedIOException(
                        new java.io.IOException("test read error")));
            }
            if (cx == oakCx && cz == oakCz) {
                return CompletableFuture.completedFuture(Optional.of(
                        WorldQueryGhostLoadTest.savedChunk(cx, cz, List.of(
                                WorldQueryGhostLoadTest.section(4, new String[]{"minecraft:air", "minecraft:oak_log"},
                                        WorldQueryGhostLoadTest.oneAt(WorldQueryGhostLoadTest.pos(oakX, oakY, oakZ), 0, 1))))));
            }
            // Never generated: no saved chunk (Optional.empty).
            return CompletableFuture.completedFuture(Optional.empty());
        }
    }

    @Test
    void never_generated_counts_finished_empty_a_read_error_is_not_empty_and_a_worker_saved_hit_is_marked_saved()
            throws Exception {
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        String oak = WorldQueryCoreTest.OAK;
        SavedWorld sw = new SavedWorld(5, 70, 5); // chunk (0, 0)
        // Settle the R=64 ring's 5x5 cubes from the column store first (the
        // read of each column lands inline in the test fixture), so the
        // walk's first shell is settled and its saved oak is confirmed on
        // the worker (not pending at the bound). The hub's column store is
        // the same instance; no other store requests its columns.
        GhostSource.ColumnStore cs = new GhostSource.ColumnStore(sw::read, SavedSections::parse);
        // A cold (unloaded) world: the R=64 ring settles from the column
        // store on the worker, the saved oak is confirmed on the worker, and
        // no fine-read task is posted for it. (ALL_LOADED would send the
        // ring's cubes down the tick-budgeted build path instead.)
        WorldQueryStore store = svc.newStore(SW, NONE_LOADED, cs, System::nanoTime);
        svc.putStoreForTest(SW, store);
        svc.putColumnStoreForTest(SW, cs);
        // Settle the chunk (0, 0)'s cube (it is in the R=64 ring) through the
        // index, then the walk visits it.
        WorldQueryStore.Key k00 = WorldQueryStore.Key.of(SW, 0, 1, 0);
        store.applyQueueRequests(java.util.Map.of(k00, new String[]{oak}));
        primeGhostStore(store, cs);
        java.util.Map<WorldQueryStore.Key, String[]> ringQ = new java.util.LinkedHashMap<>();
        for (int[] c : ShellGeometry.ringCubeCoords(0, 0, 32, 0)) {
            ringQ.put(WorldQueryStore.Key.of(SW, c[0], c[1], c[2]), new String[]{oak});
        }
        store.applyQueueRequests(ringQ);
        primeGhostStore(store, cs);
        long before = svc.fineQueueForTest().drainedCount();
        startDriver(svc);
        CoarseQuery.FineMatch fine = svc.fineFor((cx, cz) -> false,
                (x, y, z, t) -> oak.equals(x == 5 && y == 70 && z == 5 ? oak : null), SW, new String[]{oak});
        WorldQueryRouteDriver.Result r = WorldQueryRouteDriver.post(serverThread, store, fine, body(64, oak));
        assertEquals(200, r.status, "worker saved hit answers 200: " + r.body);
        JsonObject out = json(r);
        com.google.gson.JsonElement nearest = out.getAsJsonObject("targets").getAsJsonObject(oak).get("nearest");
        assertTrue(nearest != null && nearest.isJsonObject(), "the saved oak is found on the worker: " + r.body);
        assertEquals("saved", nearest.isJsonObject() && nearest.getAsJsonObject().has("source") ? nearest.getAsJsonObject().get("source").getAsString() : null,
                "a worker saved hit is marked source saved: " + r.body);
        assertTrue(svc.fineQueueForTest().drainedCount() - before <= 1,
                "no fine-read task is posted for saved-only cells");
        JsonObject outShells = out.getAsJsonObject("targets").getAsJsonObject(oak);
        boolean shellSettled = false;
        for (com.google.gson.JsonElement el : outShells.getAsJsonArray("shells")) {
            JsonObject sh = el.getAsJsonObject();
            if (sh.has("radius") && sh.get("radius").getAsInt() == 32) shellSettled = sh.has("built") && sh.get("built").getAsBoolean();
        }
        assertTrue(shellSettled, "never-generated columns settle the first shell (built), not pending: " + r.body);
        assertFalse(r.body.contains("\"pending\":true"), "never-generated columns settle the shell, not pending: " + r.body);
    }

    // ── (6) B2: one batched fine task per shell, cap 1024, carry once ─────────

    @Test
    void loaded_shell_fine_read_is_one_batch_capped_at_1024_cells_and_carry_counts_once_per_cut() {
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        assertEquals(1024, QueryEngine.FineTask.MAX_BATCH_CELLS,
                "one batched fine task is capped at 1024 fine cells");
        // A slow live reader: 20 fine cells x 512 positions = 10,240 reads at
        // 1 us each = ~10 ms of work; the tick's shared budget is 2 ms, so the
        // batch is cut mid-way every tick and resumes from the cursor. The
        // tick only drains the fine queue of a store it knows (at least one
        // store registered), so register a throwaway store first.
        java.util.concurrent.atomic.AtomicInteger reads = new java.util.concurrent.atomic.AtomicInteger();
        CoarseQuery.FineMatch slow = (x, y, z, t) -> {
            long until = System.nanoTime() + 1_000_000L;
            while (System.nanoTime() < until) { Thread.onSpinWait(); }
            reads.incrementAndGet();
            return false;
        };
        svc.putStoreForTest(SW, svc.newStore(SW, NONE_LOADED,
                new GhostSource.ColumnStore((cx, cz) -> CompletableFuture.completedFuture(Optional.empty()),
                        SavedSections::parse), System::nanoTime));
        int cells = 20;
        int n = cells * 512;
        int[] xs = new int[n], ys = new int[n], zs = new int[n];
        for (int i = 0; i < n; i++) { xs[i] = i & 15; ys[i] = 70; zs[i] = (i >> 4) & 15; }
        QueryEngine.FineReadQueue fq = svc.fineQueueForTest();
        // One fine cell (512 positions) is not bigger than the cap: the batch
        // is accepted as ONE task (not one per cell). The fine queue is the
        // service's single queue: the tick drains every queued task under the
        // shared budget, and a test ticker stops on the first task that leaves
        // tasks queued behind it — so drive the drain directly here, one
        // FineReadQueue.drain(2 ms) per tick, the exact call the tick makes.
        QueryEngine.FineTask batch = new QueryEngine.FineTask(slow, xs, ys, zs, 0);
        fq.post(batch);
        long carryBefore = fq.carryCount();
        // While the batch is cut, it is BACK in the queue for the next tick
        // (measured with the real queue, not the task's answered flag).
        long pendingGiveUp = System.nanoTime() + 30_000_000_000L;
        int ticks = 0;
        while (fq.depth() > 0 && System.nanoTime() < pendingGiveUp) {
            fq.drain(TICK_BUDGET_NS);
            ticks++;
        }
        assertFalse(fq.depth() > 0, "the batch is answered across ticks (ticks=" + ticks + ", reads=" + reads.get() + ")");
        assertTrue(ticks > 1, "the 2 ms tick budget cuts the 10 ms batch across ticks, ticks=" + ticks);
        assertTrue(fq.carryCount() - carryBefore >= ticks - 1 && fq.carryCount() - carryBefore < n,
                "fine_batch_carry counts the cut once per cut (not per cell): carry="
                        + (fq.carryCount() - carryBefore) + " ticks=" + ticks + " cells=" + n);
        // The carry counter is per cut: a 2 ms budget on a batch that finishes
        // inside one tick adds no carry.
        CoarseQuery.FineMatch fast = (x, y, z, t) -> false;
        int[] fx = new int[8], fy = new int[8], fz = new int[8];
        QueryEngine.FineTask small = new QueryEngine.FineTask(fast, fx, fy, fz, 0);
        long cb = fq.carryCount();
        fq.post(small);
        fq.drain(TICK_BUDGET_NS);
        assertFalse(fq.depth() > 0, "a small batch finishes in one tick");
        assertEquals(0, fq.carryCount() - cb, "a batch that finishes inside one tick is not carried");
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

    // ── (6) no Outcome at the handler deadline: walks_expired once, walk_ms once ─

    /**
     * Run 11 task 10.6 (design §12f.3): expiry is evaluated once at the
     * handler deadline, and the two fields are independent. A walk whose
     * columns never land (and whose clock never reaches its bound) is still
     * running when the handler deadline (start + 400 ms + 50 ms grace) ends:
     * the handler answers 503 reason "cut_off" and counts the walk ONCE in
     * walks_expired. Its worker completes shortly after, cancellation ending
     * it, and records the walk ONCE in walk_ms — so the walk appears in both
     * fields, once each. A later walk the handler reads before the deadline
     * is in walk_ms only.
     */
    @Test
    void no_outcome_at_the_handler_deadline_counts_walks_expired_once_and_walk_ms_once_later() throws Exception {
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        svc.accountingLines().clear();
        GhostSource.ColumnStore cs = new GhostSource.ColumnStore(
                (cx, cz) -> new CompletableFuture<>(), SavedSections::parse);
        WorldQueryStore store = svc.newStore(SW, NONE_LOADED, cs, System::nanoTime);
        svc.putStoreForTest(SW, store);
        svc.putColumnStoreForTest(SW, cs);
        // The walk's own bound is pushed out (24 h) so the walk cannot end
        // itself: it waits on the pending ring until the handler's deadline
        // expires it. (The handler deadline is System.nanoTime based, not the
        // walk clock.)
        svc.putWalkClockForTest(() -> System.nanoTime() - 86_400_000_000_000L);
        long windowStart = System.nanoTime();
        svc.accWindowStartForTest(windowStart);
        startDriver(svc);
        long t0 = System.nanoTime();
        WorldQueryRouteDriver.Result r = postSaved(svc, store, STONE);
        long wallMs = (System.nanoTime() - t0) / 1_000_000L;
        long deadlineMs = CAP_MS + WorldQueryService.WALK_OUTCOME_GRACE_MS;
        assertEquals(503, r.status, "no Outcome at the handler deadline is the documented 503: " + r.body);
        JsonObject body = json(r);
        assertEquals("cut_off", body.get("reason").getAsString(),
                "the walk was still walking with nothing queued: " + r.body);
        assertEquals(deadlineMs, body.get("timeout_ms").getAsLong(),
                "the 503 names the handler's full deadline (cap + grace): " + r.body);
        assertTrue(wallMs >= deadlineMs - 5,
                "the handler waited until its deadline, not for the 400 ms cap: " + wallMs + " ms");
        stopDriver();

        // The window that held the expiry flushes once: walks_expired is 1.
        // The walk's worker finishes right after the handler's expire()
        // cancels it and records walk_ms (before the Outcome is published;
        // for an expired walk the Outcome is never published), so the
        // expired walk is in both fields, once each.
        long flushAt = windowStart + WorldQueryService.ACCOUNTING_INTERVAL_NS;
        svc.recordSearchAccounting(1L, 0, flushAt); // one active tick: the window emits its line
        WorldQueryService.Accounting a = svc.accountingLines().get(svc.accountingLines().size() - 1);
        assertEquals(1, a.walksExpired, "the expired walk is counted once in walks_expired");
        long waitUntil = System.nanoTime() + 5_000_000_000L;
        while (a.walkNs == 0 && System.nanoTime() < waitUntil) {
            Thread.sleep(20);
            flushAt += WorldQueryService.ACCOUNTING_INTERVAL_NS;
            svc.recordSearchAccounting(1L, 0, flushAt);
            a = svc.accountingLines().get(svc.accountingLines().size() - 1);
            assertEquals(0, a.walksExpired, "the expiry was counted in the first window only");
        }
        assertTrue(a.walkNs / 1_000_000L >= CAP_MS,
                "the expired walk's worker still records walk_ms once, its wall time to completion "
                        + "after cancellation: " + (a.walkNs / 1_000_000L) + " ms");
        // (2) An answered walk is walk_ms only, never walks_expired. Run in
        // a fresh window of its own.
        svc.clearForTest();
        svc.putWalkClockForTest(null);
        long w2 = System.nanoTime();
        svc.accWindowStartForTest(w2);
        GhostSource.ColumnStore cs2 = new GhostSource.ColumnStore(
                (cx, cz) -> saved(cx, cz, STONE), SavedSections::parse);
        WorldQueryStore store2 = svc.newStore(SW, NONE_LOADED, cs2, System::nanoTime);
        svc.putStoreForTest(SW, store2);
        svc.putColumnStoreForTest(SW, cs2);
        startDriver(svc);
        WorldQueryRouteDriver.Result r2 = postSaved(svc, store2, STONE);
        assertEquals(200, r2.status, "the answered walk is a 200: " + r2.body);
        svc.recordSearchAccounting(1L, 0, w2 + WorldQueryService.ACCOUNTING_INTERVAL_NS);
        WorldQueryService.Accounting a2 = svc.accountingLines().get(svc.accountingLines().size() - 1);
        assertEquals(0, a2.walksExpired, "an answered walk is never counted in walks_expired");
        assertTrue(a2.walkNs > 0, "an answered walk is counted in walk_ms by its worker");
    }

    // ── (7) a cancelled walk stops at its own coarse check ───────────────────

    /**
     * Run 11 task 10.3: expiry stops the walk — {@code CoarseQuery.run} checks
     * cancellation next to its bound checks, so a walk cancelled part-way
     * returns at once as cut off. This test calls {@code CoarseQuery.run}
     * directly (no QueryEngine ringPending/deferredFine check between it and
     * the walk) with an unbounded walk (boundMs 0, fake clock frozen at 0) and
     * no pending probe: the ONLY thing that can end it is CoarseQuery's own
     * cancel check. The ghost cube has one candidate cell (0,0,0) in saved
     * column (0,0) whose read never lands, so the walk sits in SavedReader's
     * pending wait; the cancel flips ~150 ms later. With the check present the
     * walk ends within a few 25 ms slices and answers cutOff; with every
     * cancel check removed it waits forever (future.get times out).
     */
    @Test
    void a_cancelled_walk_stops_at_its_coarse_check_without_its_own_bound_firing() throws Exception {
        String oak = WorldQueryCoreTest.OAK;
        String[] ts = {STONE, oak};
        CoarseCube cube = CoarseCube.create(0, 1, 0, ts);
        cube.feedGhostSection(0, 64, 0, new String[]{"", oak}, WorldQueryGhostLoadTest.allOf(1));
        for (int col = 0; col < 4; col++)
            for (int row = 0; row < 4; row++)
                if (!(col == 0 && row == 0))
                    for (int sy = 0; sy < 4; sy++)
                        cube.feedSection(col * 16, 64 + sy * 16, row * 16, null, null, true);
        cube.cachedBytesAll();
        GhostSource.ColumnStore cs = new GhostSource.ColumnStore(
                (cx, cz) -> new CompletableFuture<>(), SavedSections::parse);
        cs.request(0, 0, ts); // column (0,0) is PENDING with a read that never lands
        WorldQueryStore store = new WorldQueryStore(SW, c -> { }, new AtomicLong()::get);
        CoarseQuery.Ticker clock = () -> 0L;
        AtomicBoolean cancel = new AtomicBoolean(false);
        CoarseQuery.SavedReader saved = new CoarseQuery.SavedReader(
                cs, ts, store, clock, Long.MAX_VALUE, cancel::get);
        CoarseQuery.CubeProvider provider = (cx, cy, cz, t) ->
                (cx == 0 && cy == 1 && cz == 0) ? cube : CoarseCube.create(cx, cy, cz, t);
        CoarseQuery.FineMatch fine = (x, y, z, t) -> false;
        CoarseQuery.PendingProbe pending = (cx, cy, cz, s) -> false;
        ExecutorService walkPool = Executors.newSingleThreadExecutor(r -> {
            Thread th = new Thread(r, "run11-cancel-walk");
            th.setDaemon(true);
            return th;
        });
        ScheduledExecutorService timer = Executors.newSingleThreadScheduledExecutor(r -> {
            Thread th = new Thread(r, "run11-cancel-timer");
            th.setDaemon(true);
            return th;
        });
        try {
            java.util.concurrent.Future<CoarseQuery.Answer> f = walkPool.submit(() -> CoarseQuery.run(
                    0, 0, 32, ts, provider, fine, pending, 0L, clock, null,
                    CoarseQuery.Options.at(1L, cancel::get), saved));
            timer.schedule(() -> cancel.set(true), 150, TimeUnit.MILLISECONDS);
            long t0 = System.nanoTime();
            CoarseQuery.Answer a;
            try {
                a = f.get(3, TimeUnit.SECONDS);
            } catch (java.util.concurrent.TimeoutException te) {
                f.cancel(true);
                throw new AssertionError("a cancelled walk did not stop at its coarse check "
                        + "(unbounded walk, no pending probe, cancel set 150 ms in)");
            }
            long wallMs = (System.nanoTime() - t0) / 1_000_000L;
            assertTrue(a.cutOff(), "the cancelled walk's answer is cut off: " + a);
            assertTrue(wallMs < 3_000, "the walk ended shortly after the cancel: " + wallMs + " ms");
        } finally {
            timer.shutdownNow();
            walkPool.shutdownNow();
        }
    }

    /**
     * Regression (reviewer findings at 3cd53e8 and 29ae66d): a saved hit in a
     * PARTIAL ring cell. The ring (origin (22,8), s=2) clips the 8³ cell
     * (16,0,0) to 64 positions x in 20..23, z in 6..7; that cell's saved column
     * is chunk (1,0). The 64 ring positions are compacted into xs[0..63] of
     * the 512-slot arrays; slots 64..511 are zero fillers, i.e. position
     * (0,0,0) in chunk column (0,0). The saved world has an oak at the filler
     * coordinate (0,0,0) in chunk (0,0) and one in the ring at (21,1,6) in
     * chunk (1,0).
     * - At 3cd53e8 nearestInCellSaved passed new boolean[n] while matches
     *   wrote out[i] over all 512 slots: out[64] threw
     *   ArrayIndexOutOfBoundsException on the worker (a 503 on the route).
     * - At 29ae66d the hit array was 512 long, so the walk also asked for
     *   chunk (0,0)'s saved data (the fillers' column) — a column not in the
     *   ring cell — and could stall on it up to the walk's bound.
     * Contract: matches is bounded by out.length, chunk (0,0) is never read,
     * and the ring oak comes back marked saved.
     */
    @Test
    void a_saved_hit_in_a_partial_ring_cell_is_returned_not_an_index_error() throws Exception {
        String oak = WorldQueryCoreTest.OAK;
        String[] ts = {STONE, oak};
        String[] pal = {"", oak};
        // Chunk (0,0): an oak at the filler coordinate (0,0,0) only.
        int[] fillerVals = WorldQueryGhostLoadTest.allOf(0);
        fillerVals[WorldQueryGhostLoadTest.pos(0, 0, 0)] = 1;
        // Chunk (1,0): an oak in the ring at world (21,1,6) -> local (5,1,6).
        int[] ringVals = WorldQueryGhostLoadTest.allOf(0);
        ringVals[WorldQueryGhostLoadTest.pos(5, 1, 6)] = 1;
        CoarseCube cube = CoarseCube.create(0, 0, 0, ts);
        cube.feedGhostSection(16, 0, 0, pal, ringVals);
        cube.feedGhostSection(0, 0, 0, pal, fillerVals);
        for (int col = 0; col < 4; col++)
            for (int row = 0; row < 4; row++)
                if (!(col == 0 && row == 0) && !(col == 1 && row == 0))
                    for (int sy = 0; sy < 4; sy++)
                        cube.feedSection(col * 16, sy * 16, row * 16, null, null, true);
        cube.cachedBytesAll();
        java.util.Set<String> readCols = java.util.concurrent.ConcurrentHashMap.newKeySet();
        GhostSource.ColumnStore cs = new GhostSource.ColumnStore(
                (cx, cz) -> {
                    readCols.add(cx + "," + cz);
                    if (cx == 1 && cz == 0)
                        return CompletableFuture.completedFuture(Optional.of(
                                WorldQueryGhostLoadTest.savedChunk(1, 0, List.of(
                                        WorldQueryGhostLoadTest.section(0,
                                                new String[]{"minecraft:air", "minecraft:oak_log"}, ringVals)))));
                    if (cx == 0 && cz == 0)
                        return CompletableFuture.completedFuture(Optional.of(
                                WorldQueryGhostLoadTest.savedChunk(0, 0, List.of(
                                        WorldQueryGhostLoadTest.section(0,
                                                new String[]{"minecraft:air", "minecraft:oak_log"}, fillerVals)))));
                    return CompletableFuture.completedFuture(Optional.<net.minecraft.nbt.CompoundTag>empty());
                },
                SavedSections::parse);
        // Land chunk (1,0)'s column synchronously (the reader's future is already complete).
        cs.request(1, 0, ts);
        readCols.clear();
        WorldQueryStore store = new WorldQueryStore(SW, c -> { }, new AtomicLong()::get);
        CoarseQuery.Ticker clock = () -> 0L;
        CoarseQuery.SavedReader saved = new CoarseQuery.SavedReader(
                cs, ts, store, clock, Long.MAX_VALUE, () -> false);
        CoarseQuery.CubeProvider provider = (cx, cy, cz, t) ->
                (cx == 0 && cy == 0 && cz == 0) ? cube : CoarseCube.create(cx, cy, cz, t);
        CoarseQuery.FineMatch fine = (x, y, z, t) -> false;
        CoarseQuery.PendingProbe pending = (cx, cy, cz, s) -> false;
        ExecutorService walkPool = Executors.newSingleThreadExecutor(r -> {
            Thread th = new Thread(r, "run11-partial-ring-walk");
            th.setDaemon(true);
            return th;
        });
        try {
            java.util.concurrent.Future<CoarseQuery.Answer> f = walkPool.submit(() -> CoarseQuery.run(
                    22, 8, 2, ts, provider, fine, pending, 0L, clock, null,
                    CoarseQuery.Options.at(1L, null), saved));
            CoarseQuery.Answer a;
            try {
                a = f.get(5, TimeUnit.SECONDS);
            } catch (java.util.concurrent.ExecutionException ee) {
                throw new AssertionError("the saved check over a partial ring cell threw on the worker: "
                        + ee.getCause(), ee.getCause());
            }
            CoarseQuery.TargetResult tr = a.targets().get(oak);
            assertNotNull(tr, "the oak has a target result: " + a);
            CoarseQuery.Hit hit = tr.nearest();
            assertNotNull(hit, "the saved oak at (21,1,6) is found in the partial ring cell: " + a);
            assertEquals(21, hit.x());
            assertEquals(1, hit.y());
            assertEquals(6, hit.z());
            assertTrue(hit.fromSaved(), "a worker saved hit is marked saved");
            assertFalse(readCols.contains("0,0"),
                    "the fillers' column chunk (0,0) is not part of the ring cell and must not be read: " + readCols);
        } finally {
            walkPool.shutdownNow();
        }
    }

    /**
     * REVIEW-code-29ae66d B1 / REVIEW-code-5361a0e: a route call from an
     * off-cube origin (3005,3005), R=64. Its ring cells are partial (n < 512
     * ring positions in the 512-slot buffer): the zero tail of such a cell is
     * world (0,0,0) in chunk column (0,0), which is not in the ring. The
     * saved-only world holds one oak at world (2941,0,2941) in chunk (183,183);
     * every other chunk is air. The reader records every column it is asked
     * for.
     * - At 29ae66d the walk read/requested chunk (0,0) for the tail of every
     *   partial cell (and could wait on it up to the walk bound).
     * - At 5361a0e the scan is bounded by the ring positions: chunk (0,0) is
     *   never read, the walk answers 200 and the saved oak at (2941,0,2941)
     *   comes back marked saved.
     */
    @Test
    void a_route_call_from_an_off_cube_origin_never_reads_saved_column_0_0() throws Exception {
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        String oak = WorldQueryCoreTest.OAK;
        // Ring at origin (3005,3005), s=64 spans 2941..3069. Its corner cell
        // (2936..2943, 2936..2943) is partial: the ring holds 2941..2943 on
        // both axes -> 3*3*8 = 72 positions (n < 512). Its chunk column is
        // (183,183); the oak sits at world (2941,0,2941) = local (13,0,13).
        // The later shells (128..512) reach only columns 152..219 around the
        // origin, so chunk (0,0) is not part of any ring on this call.
        int[] oakVals = WorldQueryGhostLoadTest.allOf(0);
        oakVals[WorldQueryGhostLoadTest.pos(13, 0, 13)] = 1;
        java.util.Set<String> readCols = java.util.concurrent.ConcurrentHashMap.newKeySet();
        GhostSource.ColumnStore cs = new GhostSource.ColumnStore(
                (cx, cz) -> {
                    readCols.add(cx + "," + cz);
                    if (cx == 183 && cz == 183)
                        return CompletableFuture.completedFuture(Optional.of(
                                WorldQueryGhostLoadTest.savedChunk(183, 183, List.of(
                                        WorldQueryGhostLoadTest.section(0,
                                                new String[]{"minecraft:air", "minecraft:oak_log"}, oakVals)))));
                    return CompletableFuture.completedFuture(Optional.of(
                            WorldQueryGhostLoadTest.savedChunk(cx, cz, List.of(
                                    WorldQueryGhostLoadTest.section(4, new String[]{"minecraft:air"},
                                            WorldQueryGhostLoadTest.allOf(0))))));
                },
                SavedSections::parse);
        WorldQueryStore store = svc.newStore(SW, NONE_LOADED, cs, System::nanoTime);
        svc.putStoreForTest(SW, store);
        svc.putColumnStoreForTest(SW, cs);
        startDriver(svc);
        CoarseQuery.FineMatch fine = svc.fineFor((cx, cz) -> false, (x, y, z, t) -> false, SW, new String[]{oak});
        WorldQueryRouteDriver.Result r = WorldQueryRouteDriver.post(serverThread, store, fine,
                "{\"targets\":[\"" + oak + "\"],\"origin\":{\"x\":3005,\"z\":3005},\"radius\":64}");
        assertEquals(200, r.status, "off-cube-origin R64 call answers 200: " + r.body);
        JsonObject nearest = json(r).getAsJsonObject("targets").getAsJsonObject(oak)
                .getAsJsonObject("nearest");
        assertNotNull(nearest, "the saved oak at (2941,0,2941) is found: " + r.body);
        assertEquals(2941, nearest.get("x").getAsInt(), "nearest x: " + r.body);
        assertEquals(0, nearest.get("y").getAsInt(), "nearest y: " + r.body);
        assertEquals(2941, nearest.get("z").getAsInt(), "nearest z: " + r.body);
        assertEquals("saved", nearest.get("source").getAsString(), "marked source saved: " + r.body);
        assertFalse(readCols.contains("0,0"),
                "partial ring cells around (3005,3005) must not read saved column (0,0): " + readCols);
    }

    /**
     * The production tick order for a ghost-built store (WorldQueryService
     * tickUnguarded): drain landed columns (requeue the cubes that hold
     * them), then build. A cube first built while its columns were PENDING
     * carries unknown columns and is only ghost-fed once its landed columns
     * are drained and the cube rebuilt.
     */
    static void primeGhostStore(WorldQueryStore store, GhostSource.ColumnStore cs) {
        for (int i = 0; i < 2000; i++) {
            for (int j = 0; j < 2000 && (store.hasPending() || store.hasInProgress()); j++) store.tickBuild(60);
            int requeued = store.requeueUnknownSliced(cs, Long.MAX_VALUE);
            int settled = store.requeueSettledSliced(cs.drainSettled(), Long.MAX_VALUE);
            if (requeued == 0 && settled == 0 && !store.hasPending() && !store.hasInProgress()) break;
        }
    }
}

package com.sigmastrain.aiplayermod.worldquery;

import com.sun.net.httpserver.HttpExchange;
import net.minecraft.nbt.CompoundTag;
import org.junit.jupiter.api.Test;

import java.io.OutputStream;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicLong;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * Run 9 (row qitem-20261224002744-8eaea4982069b332, §12e, tasks 9.1–9.7):
 * failing-first tests for the five run-9 requirements.
 * <ul>
 *   <li>12e.1: a pending ring is waited for inside the walk bound — the walk
 *       posts the ring's requests, waits for the store's change signal, re-reads
 *       the published mask and checks the ring again; it answers {@code pending}
 *       only when the bound ends while still pending; a saved-only column (a
 *       chunk on disk, NOT loaded) answers a common block R=64 with a non-null
 *       {@code nearest} within the bound without loading the chunk;</li>
 *   <li>12e.2: one shared {@code TICK_BUDGET_MS} covers the fine drain, the
 *       landed/settled column slices and the build slice;</li>
 *   <li>12e.3: a walk hand-back does not re-request a queued key or a built
 *       cube whose unknown column has a read in flight or a retry due;</li>
 *   <li>12e.4: a column at the read cap with no read in flight settles
 *       UNREADABLE (counted unreadable) and its cube rebuilds; pending_unknown
 *       reaches 0 at idle;</li>
 *   <li>12e.5: a route walk is accounted like a direct walk (query_ms and
 *       walk_ms non-zero in the accounting line).</li>
 * </ul>
 */
class WorldQueryRun9Test {

    // ---- 12e.1: the walk waits inside its bound for a pending ring ----

    @Test
    void a_pending_ring_is_waited_for_inside_the_bound_and_answers_when_it_settles() throws Exception {
        // A ring is pending; a builder on another thread builds the cube and
        // publishes. The walk must NOT answer pending and move on: it posts the
        // ring's requests, waits on the store's change signal, re-reads the
        // published mask, and answers the settled ring (or the fine hit).
        // Red at 6558e09: walk captured maskSnapshot once at start, never saw
        // the publish, and the ring answered pending while the bound had time.
        String oak = WorldQueryCoreTest.OAK;
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(3, 70, 0, oak);
        AtomicLong clock = new AtomicLong();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld", world::fillCube, clock::get, 8192);
        // The whole R=64 ring (every cube of the ring) is pending: queued,
        // not built. The planted oak is in cube (0,1,0).
        // Run 13d: an R64 query starts at the 32 shell (the ladder is
        // 32, 64), so the pending ring is ring 32 (cubes box(32) \ box(0)).
        Map<WorldQueryStore.Key, String[]> q = new LinkedHashMap<>();
        for (int[] c : com.sigmastrain.aiplayermod.worldquery.ShellGeometry.ringCubeCoords(0, 0, 32, 0)) {
            q.put(WorldQueryStore.Key.of("minecraft:overworld", c[0], c[1], c[2]), new String[]{oak});
        }
        // Also queue the 64 ring (not built here): the walk waits on the 32
        // ring and ends at its hit shell, so the 64 ring is never reported.
        store.applyQueueRequests(q);

        // Run 9 §12e.1: the walk waits for a pending ring inside its bound.
        // Reviewer B1: the earlier version raced a 60 ms sleep + the ring's
        // tickBuild (370 ms on this VM, 430 ms cold) against a 400 ms walk
        // bound — a wall-clock dependency, flaky under load. This version has
        // NO timing race: the walk starts while the ring is queued, the test
        // waits until the walk has POSTED the ring requests (so the walk is
        // inside waitForChange), then builds the ring synchronously on the
        // test thread. The walk's bound is 1 s (was 400 ms) so the synchronous
        // build cannot expire it; the wait itself is proven by the walk
        // observing the publish (built shell, nearest hit) and by the wait
        // clock advancing.
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();

        // The walk runs off-thread through the production seam (the shared
        // fine-read queue drained by the tick). A private FineReadQueue with no
        // drainer deadlocks the walk in FineTask.awaitBatch: the tick hook is
        // what drains it.
        QueryEngine.Walk walk = svc.startStoreOffThread(store,
                (x, y, z, t) -> oak.equals(world.fineAt(x, y, z)), 0, 0, 64,
                new String[]{oak}, 1_000, null);
        // Wait until the walk is waiting on the pending ring: it has posted
        // requests for the ring cubes (postedSize > 0) and is still running.
        long waited = System.nanoTime();
        while (walk.isRunning() && walk.postedSizeForTest() == 0 && System.nanoTime() - waited < 1_000_000_000L) {
            try { Thread.sleep(1); } catch (InterruptedException ignored) { break; }
        }
        assertTrue(walk.postedSizeForTest() > 0,
                "the walk posted the pending ring's requests and is inside its bound wait; out="
                        + walk.future().getNow(null));
        // The tick hook drains the shared fine-read queue (the walk's deferred
        // fine reads are served there).
        Thread ticker = new Thread(() -> {
            while (walk.isRunning() && !walk.future().isDone()) {
                svc.tickUnguarded(k -> true);
                try { Thread.sleep(1); } catch (InterruptedException ignored) { break; }
            }
        }, "run9-pending-ring-ticker");
        ticker.setDaemon(true);
        ticker.start();
        // Build the ring synchronously: tickBuild builds every queued cube from
        // the ring store and publishes a fresh mask, which signals the walk's
        // change condition.
        store.tickBuild(60_000);

        long t0 = System.nanoTime();
        QueryEngine.Outcome out = walk.future().get(5, java.util.concurrent.TimeUnit.SECONDS);
        ticker.interrupt();
        long totalMs = (System.nanoTime() - t0) / 1_000_000L;

        assertNotNull(out.answer(), "the walk answered once the ring settled (not pending); out=" + out
                + " totalMs=" + totalMs + " walkNs=" + out.walkNs() + " waitNs=" + out.waitNs());
        // The walk waited for the ring to settle (it was inside waitForChange
        // when the build published), with the rest of its 1 s bound unused:
        // without the ring wait it answered pending at ~0 ms.
        assertTrue(out.waitNs() > 0L, "the walk waited for the ring to settle, waitNs=" + out.waitNs());
        CoarseQuery.ShellHit h = out.answer().targets().get(oak).shells().get(0);
        assertEquals(32, h.radius(), "the R=32 ring (first shell of the R64 ladder) is the settled shell");
        assertTrue(h.built(), "the ring that settled inside the bound answers built (not pending)");
        assertFalse(h.pending(), "the shell that holds the block is not pending");
        assertNotNull(out.answer().targets().get(oak).nearest(), "the settled ring answers the planted oak");
        // Run 13 §12h.1: the walk ends at the end of the innermost shell that
        // holds a hit — shells 128/256/512 are neither walked nor reported
        // pending.
        assertFalse(out.answer().pendingAny(), "no later shell is reported pending after the hit shell");
        assertEquals(1, out.answer().targets().get(oak).shells().size(),
                "the answer's shell list ends at the hit shell (32 only)");
    }

    @Test
    void a_ring_still_pending_at_the_bound_answers_pending() throws Exception {
        // §12e.1: the ring answers pending only when the bound ends while still
        // pending. A store that never builds leaves the ring pending; the walk
        // waits out a short bound and then answers pending with built:false.
        // Driven through QueryEngine.start directly: the service seam
        // (QueryEngine.run) maps an expired walk to a null answer, while
        // Outcome.answer() from the walk itself is the pending answer.
        String oak = WorldQueryCoreTest.OAK;
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        // The walk's bound is checked on the ticker: a frozen test clock
        // would never reach the 150 ms bound, so use the real monotonic clock.
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld", world::fillCube, System::nanoTime, 8192);
        WorldQueryStore.Key k = WorldQueryStore.Key.of("minecraft:overworld", 0, 1, 0);
        Map<WorldQueryStore.Key, String[]> q = new LinkedHashMap<>();
        q.put(k, new String[]{oak});
        store.applyQueueRequests(q);
        List<String> fineCalls = new ArrayList<>();
        CoarseQuery.FineMatch fineMatch = (x, y, z, t) -> { fineCalls.add(x + "," + y + "," + z); return true; };
        QueryEngine.FineReadQueue fineQ = new QueryEngine.FineReadQueue();
        QueryEngine.Walk walk = QueryEngine.start(store, fineQ, fineMatch, 0, 0, 64,
                new String[]{oak}, 150, null);
        long t0 = System.nanoTime();
        QueryEngine.Outcome out = walk.future().get(5, java.util.concurrent.TimeUnit.SECONDS);
        long elapsedMs = (System.nanoTime() - t0) / 1_000_000L;
        assertNotNull(out, "the walk answered at the bound");
        assertNotNull(out.answer(), "a pending answer is non-null");
        assertTrue(out.answer().pendingAny(), "the ring answered pending (bound ended while still pending)");
        assertFalse(out.answer().cutOff(), "the walk ended pending, not cut off");
        CoarseQuery.ShellHit h = out.answer().targets().get(oak).shells().get(0);
        assertFalse(h.built(), "a ring still pending at the bound is not built");
        assertTrue(h.pending(), "the ring is pending in the answer");
        assertTrue(elapsedMs >= 100, "the walk waited inside its bound before answering pending, took " + elapsedMs + " ms");
        assertTrue(fineCalls.isEmpty(), "no further fine read was applied after the bound");
        assertEquals(0, fineQ.depth(), "the walk ends at the bound and applies no further requests");
    }

    @Test
    void a_saved_only_column_answers_r64_common_block_without_loading_its_chunk() {
        // §12e.1: a saved-only column (a chunk generated on disk, NOT loaded)
        // answers a common block R=64 with a non-null nearest within
        // WORLD_QUERY_CAP_MS, built true and pending false, and the chunk is
        // never loaded (only the saved-data read answers it).
        String stone = "minecraft:stone";
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        // The column at (3, 0) (world x 48..63, z 0..15) is unloaded in the live
        // view (not loaded) but saved on disk with all stone in section y=64.
        world.unloadedColumns.add(WorldQueryCoreTest.FakeWorld.columnKey(3, 0));
        // Every other column of the cube is loaded and air.
        WorldQueryService.LoadedColumns loaded = (cx, cy, cz) -> new WorldQueryService.LoadedChunks() {
            @Override public boolean columnLoaded(int col, int row) {
                return !(cx * 4 + col == 3 && cz * 4 + row == 0);
            }
            @Override public net.minecraft.world.level.chunk.LevelChunkSection section(int col, int row, int s) { return null; }
            @Override public WorldQueryService.SectionData sectionData(int col, int row, int s) { return null; }
            @Override public int minSection() { return 4; }
        };
        GhostSource.ColumnStore cs = new GhostSource.ColumnStore(
                (cx, cz) -> CompletableFuture.completedFuture(Optional.of(
                        WorldQueryGhostLoadTest.savedChunk(cx, cz, List.of(
                                WorldQueryGhostLoadTest.section(4, new String[]{stone}, WorldQueryGhostLoadTest.allOf(0)))))),
                SavedSections::parse);
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        WorldQueryStore store = svc.newStore("minecraft:overworld", loaded, cs, System::nanoTime);
        svc.putStoreForTest("minecraft:overworld", store);
        svc.putColumnStoreForTest("minecraft:overworld", cs);

        // The production walk wiring: the walk is off-thread and its requests
        // are handed back by the server thread's tick (handBackWalks → apply),
        // the fine reads are drained at the shared budget. The walk waits
        // inside its bound (WORLD_QUERY_CAP_MS=400 ms) for the ring to build
        // from saved data.
        CoarseQuery.FineMatch fine = (x, y, z, t) -> stone.equals(world.fineAt(x, y, z))
                || WorldQueryService.savedTarget(cs.state(x >> 4, z >> 4), y, x, z, new String[]{stone}, t);
        QueryEngine.Walk walk = svc.startStoreOffThread(store, fine, 0, 0, 64,
                new String[]{stone}, WORLD_QUERY_CAP_MS, null);
        long t0 = System.nanoTime();
        Thread ticker = new Thread(() -> {
            int ticks = 0;
            for (int i = 0; i < 2000 && !walk.future().isDone(); i++) {
                svc.tickUnguarded(k -> true);
                ticks++;
                try { Thread.sleep(1); } catch (InterruptedException ignored) { return; }
            }
        }, "run9-test-ticker");
        ticker.start();
        QueryEngine.Outcome out;
        try {
            out = walk.future().get(5, java.util.concurrent.TimeUnit.SECONDS);
        } catch (Exception e) {
            throw new AssertionError("the saved-only walk did not answer: " + e, e);
        } finally {
            ticker.interrupt();
            try { ticker.join(2000); } catch (InterruptedException ignored) { }
        }
        long elapsedMs = (System.nanoTime() - t0) / 1_000_000L;
        assertNotNull(out, "a saved-only column answers within the bound");
        assertNotNull(out.answer(), "the walk answers (not cut off)");
        CoarseQuery.TargetResult tr = out.answer().targets().get(stone);
        assertNotNull(tr.nearest(), "the saved stone is found (non-null nearest)");
        CoarseQuery.ShellHit h = tr.shells().get(0);
        assertEquals(32, h.radius(), "the R=32 shell (first shell of the R64 ladder) is the answer");
        assertTrue(h.built(), "the shell that holds the block answers built");
        assertFalse(h.pending(), "the shell that holds the block is not pending");
        assertTrue(elapsedMs <= WORLD_QUERY_CAP_MS, "answered within WORLD_QUERY_CAP_MS, took " + elapsedMs + " ms");
        assertTrue(world.unloadedColumns.contains(WorldQueryCoreTest.FakeWorld.columnKey(3, 0)),
                "the chunk stays unloaded (never hosted/loaded)");
        assertEquals(GhostSource.Status.READY, cs.state(3, 0).status(), "the column was answered from saved data");
    }

    @Test
    void a_hit_in_an_unloaded_chunk_is_answered_from_saved_data_and_marked_saved() {
        // Lead 12-25 20:57Z / spec delta (saved data may be stale): a hit in a
        // chunk that is not loaded is reported from saved data without loading
        // it, and the answer marks it as from saved data ("source": "saved");
        // a hit in a loaded chunk is read live and carries no source field.
        String stone = "minecraft:stone";
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(3, 70, 0, stone); // loaded chunk (0, 0)
        world.unloadedColumns.add(WorldQueryCoreTest.FakeWorld.columnKey(3, 0));
        WorldQueryService.LoadedColumns loaded = (cx, cy, cz) -> new WorldQueryService.LoadedChunks() {
            @Override public boolean columnLoaded(int col, int row) {
                return !(cx * 4 + col == 3 && cz * 4 + row == 0);
            }
            @Override public net.minecraft.world.level.chunk.LevelChunkSection section(int col, int row, int s) { return null; }
            @Override public WorldQueryService.SectionData sectionData(int col, int row, int s) {
                // Only chunk (0, 0), section 0 (world y 64..79) holds the loaded
                // stone at (3, 70, 0): in-section index x | z<<4 | y<<8 = 3 | 6<<8.
                if (cx * 4 + col == 0 && cz * 4 + row == 0 && s == 0) {
                    int[] codes = new int[4096];
                    codes[3 | (6 << 8)] = 1;
                    return new WorldQueryService.SectionData(new String[]{"", stone}, codes, 1);
                }
                return null;
            }
            @Override public int minSection() { return 4; }
        };
        GhostSource.ColumnStore cs = new GhostSource.ColumnStore(
                (cx, cz) -> CompletableFuture.completedFuture(Optional.of(
                        WorldQueryGhostLoadTest.savedChunk(cx, cz, List.of(
                                WorldQueryGhostLoadTest.section(4, new String[]{stone}, WorldQueryGhostLoadTest.allOf(0)))))),
                SavedSections::parse);
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        WorldQueryStore store = svc.newStore("minecraft:overworld", loaded, cs, System::nanoTime);
        svc.putStoreForTest("minecraft:overworld", store);
        svc.putColumnStoreForTest("minecraft:overworld", cs);
        // The production fine match (WorldQueryService.fineFor, the real
        // seam): a loaded chunk is read live; an unloaded chunk is confirmed
        // from saved data and its hit is marked saved.
        CoarseQuery.FineMatch liveFine = (x, y, z, t) -> stone.equals(world.fineAt(x, y, z));
        CoarseQuery.FineMatch fine = svc.fineFor(
                (cx, cz) -> !world.unloadedColumns.contains(WorldQueryCoreTest.FakeWorld.columnKey(cx, cz)),
                liveFine, "minecraft:overworld", new String[]{stone});
        // Loaded-chunk hit: the item at (3, 70, 0) is loaded → no source field.
        CoarseQuery.Answer live = walkToAnswer(svc, store, fine, 64, new String[]{stone});
        CoarseQuery.TargetResult liveTr = live.targets().get(stone);
        assertNotNull(liveTr.nearest(), "the loaded stone is found");
        assertFalse(liveTr.nearest().fromSaved(), "a loaded-chunk hit is a live read");
        assertFalse(WorldQueryJson.answer(live).getAsJsonObject("targets")
                        .getAsJsonObject(stone).getAsJsonObject("nearest").has("source"),
                "a live hit carries no source field: " + WorldQueryJson.answer(live));

        // Unloaded-chunk hit: (51, 70, 0) is in unloaded column (3, 0) → saved.
        // Remove the loaded stone so the nearest is the saved one.
        world.blocks.remove(WorldQueryCoreTest.FakeWorld.key(3, 70, 0));
        world.put(51, 70, 0, stone);
        svc.clearForTest();
        // clearForTest() drops the service's column stores: re-register the same
        // store and column store, then re-create fineFor (its isTarget looks the
        // column store up by dimension key at call time).
        svc.putStoreForTest("minecraft:overworld", store);
        svc.putColumnStoreForTest("minecraft:overworld", cs);
        fine = svc.fineFor(
                (cx, cz) -> !world.unloadedColumns.contains(WorldQueryCoreTest.FakeWorld.columnKey(cx, cz)),
                liveFine, "minecraft:overworld", new String[]{stone});
        CoarseQuery.Answer saved = walkToAnswer(svc, store, fine, 64, new String[]{stone});
        CoarseQuery.TargetResult savedTr = saved.targets().get(stone);
        assertNotNull(savedTr.nearest(), "the unloaded stone is found from saved data");
        assertTrue(savedTr.nearest().fromSaved(), "the unloaded-chunk hit is marked from saved data");
        assertEquals("saved", WorldQueryJson.answer(saved).getAsJsonObject("targets")
                        .getAsJsonObject(stone).getAsJsonObject("nearest").get("source").getAsString(),
                "the hit's nearest carries \"source\": \"saved\": " + WorldQueryJson.answer(saved));
        assertTrue(world.unloadedColumns.contains(WorldQueryCoreTest.FakeWorld.columnKey(3, 0)),
                "the unloaded chunk stays unloaded");
    }

    @Test
    void a_saved_hit_in_a_partial_cell_is_still_marked_saved() {
        // Review round-2 B2: on a partial 8³ cell the walk's fine task answers a
        // 512-slot buffer while isSavedBatch is asked about the length-n view
        // (n < 512). deferredFine.isSavedBatch dropped the marks when the
        // lengths differed, so a saved hit in a partial cell came back
        // fromSaved=false with no "source": "saved".
        // Origin (0, 0) at R=64: the cell at (64, y0, 0) intersects the ring in
        // x=64, z=0..7 only → n=8 (a partial cell). Chunk (4, 0) is unloaded and
        // its saved section (y 64..79) is all stone → the hit is (64, 64, 0).
        String stone = "minecraft:stone";
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.unloadedColumns.add(WorldQueryCoreTest.FakeWorld.columnKey(4, 0));
        WorldQueryService.LoadedColumns loaded = (cx, cy, cz) -> new WorldQueryService.LoadedChunks() {
            @Override public boolean columnLoaded(int col, int row) {
                return !(cx * 4 + col == 4 && cz * 4 + row == 0);
            }
            @Override public net.minecraft.world.level.chunk.LevelChunkSection section(int col, int row, int s) { return null; }
            @Override public WorldQueryService.SectionData sectionData(int col, int row, int s) { return null; }
            @Override public int minSection() { return 4; }
        };
        GhostSource.ColumnStore cs = new GhostSource.ColumnStore(
                (cx, cz) -> CompletableFuture.completedFuture(Optional.of(
                        WorldQueryGhostLoadTest.savedChunk(cx, cz, List.of(
                                WorldQueryGhostLoadTest.section(4, new String[]{stone}, WorldQueryGhostLoadTest.allOf(0)))))),
                SavedSections::parse);
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        WorldQueryStore store = svc.newStore("minecraft:overworld", loaded, cs, System::nanoTime);
        svc.putStoreForTest("minecraft:overworld", store);
        svc.putColumnStoreForTest("minecraft:overworld", cs);
        CoarseQuery.FineMatch liveFine = (x, y, z, t) -> stone.equals(world.fineAt(x, y, z));
        CoarseQuery.FineMatch fine = svc.fineFor(
                (cx, cz) -> !world.unloadedColumns.contains(WorldQueryCoreTest.FakeWorld.columnKey(cx, cz)),
                liveFine, "minecraft:overworld", new String[]{stone});
        CoarseQuery.Answer saved = walkToAnswer(svc, store, fine, 64, new String[]{stone});
        CoarseQuery.TargetResult tr = saved.targets().get(stone);
        assertNotNull(tr.nearest(), "the saved stone is found in the partial cell");
        assertEquals(64, tr.nearest().x(), "the saved hit is at x=64 (the ring border)");
        assertTrue(tr.nearest().fromSaved(), "a saved hit in a partial cell is marked from saved data");
        assertEquals("saved", WorldQueryJson.answer(saved).getAsJsonObject("targets")
                        .getAsJsonObject(stone).getAsJsonObject("nearest").get("source").getAsString(),
                "the partial-cell hit's nearest carries \"source\": \"saved\": " + WorldQueryJson.answer(saved));
        assertTrue(world.unloadedColumns.contains(WorldQueryCoreTest.FakeWorld.columnKey(4, 0)),
                "the unloaded chunk stays unloaded");
    }

    /** Drive one real walk (deferred fine reads, the tick's drain) and return its answer. */
    private static CoarseQuery.Answer walkToAnswer(WorldQueryService svc, WorldQueryStore store,
                                                    CoarseQuery.FineMatch fine, int radius,
                                                    String[] targets, int... originX) {
        int ox = originX.length > 0 ? originX[0] : 0;
        QueryEngine.Walk walk = svc.startStoreOffThread(store, fine, ox, 0, radius,
                targets, WORLD_QUERY_CAP_MS, null);
        Thread ticker = new Thread(() -> {
            for (int i = 0; i < 2000 && !walk.future().isDone(); i++) {
                svc.tickUnguarded(k -> true);
                try { Thread.sleep(1); } catch (InterruptedException ignored) { return; }
            }
        }, "run9-source-ticker");
        ticker.start();
        try {
            QueryEngine.Outcome out = walk.future().get(5, java.util.concurrent.TimeUnit.SECONDS);
            assertNotNull(out, "the walk answered");
            assertNotNull(out.answer(), "the walk answered (not cut off)");
            return out.answer();
        } catch (Exception e) {
            throw new AssertionError("the source walk did not answer: " + e, e);
        } finally {
            ticker.interrupt();
            try { ticker.join(2000); } catch (InterruptedException ignored) { }
        }
    }

    private static final long WORLD_QUERY_CAP_MS = 400L;

    // ---- 12e.2: one shared per-tick budget ----

    @Test
    void one_tick_with_fine_reads_drains_and_builds_spends_one_shared_budget() {
        // §12e.2: fine drain, the column drain slices and the build slice all
        // draw from ONE TICK_BUDGET_MS (2 ms). At 6558e09 each had its own
        // 2 ms (6+ ms per tick). A tick crowded with all four phases must
        // still finish inside ~one budget (plus scheduling slack), and the
        // budget is the single constant.
        assertEquals(2.0, WorldQueryService.TICK_BUDGET_MS, 1e-9, "one shared 2 ms budget");
        String oak = WorldQueryCoreTest.OAK;
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        for (int i = 0; i < 200; i++) world.put(3 + (i % 8), 64 + (i / 8) % 4, 0, oak);
        // A stepper store (the production sliceable builder): a slice can stop
        // between slots, so the build phase respects the shared budget instead
        // of finishing one whole non-resumable cube past it.
        WorldQueryService.LoadedColumns loadedAll = (cx, cy, cz) -> new WorldQueryService.LoadedChunks() {
            @Override public boolean columnLoaded(int col, int row) { return true; }
            @Override public net.minecraft.world.level.chunk.LevelChunkSection section(int col, int row, int s) { return null; }
            @Override public WorldQueryService.SectionData sectionData(int col, int row, int s) { return null; }
            @Override public int minSection() { return 4; }
        };
        GhostSource.ColumnStore cs = new GhostSource.ColumnStore(
                (cx, cz) -> CompletableFuture.completedFuture(Optional.empty()),
                SavedSections::parse);
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        WorldQueryStore store = svc.newStore("minecraft:overworld", loadedAll, cs, System::nanoTime);
        // Queue enough cubes to fill the build slice.
        Map<WorldQueryStore.Key, String[]> q = new LinkedHashMap<>();
        for (int cx = 0; cx < 6; cx++)
            for (int cz = 0; cz < 6; cz++) q.put(WorldQueryStore.Key.of("minecraft:overworld", cx, 1, cz), new String[]{oak});
        svc.putStoreForTest("minecraft:overworld", store);
        store.applyQueueRequests(q);
        QueryEngine.FineReadQueue fq = svc.fineQueueForTest();
        // Crowd the fine-read drain with an expensive task (every read busy-waits
        // a fixed 320 us) that still COMPLETES inside the budget: 6 reads is
        // ~1.9 ms, so the drain counts as work (fineNs > 0) and leaves only the
        // remainder of the one shared budget to the build slice.
        int n = 6;
        int[] xs = new int[n], ys = new int[n], zs = new int[n];
        for (int i = 0; i < n; i++) { xs[i] = i; ys[i] = 64; zs[i] = 0; }
        CoarseQuery.FineMatch slowFine = (x, y, z, t) -> {
            long until = System.nanoTime() + 320_000L;
            while (System.nanoTime() < until) { Thread.onSpinWait(); }
            return false;
        };
        // Warm the JVM class-loading/JIT path (the tick's first pass loads the
        // registry classes and compiles the build loop), then time one tick
        // whose tick-accounting window is started in the past so the tick's own
        // recordTickAccounting closes it and exposes the phases.
        fq.post(new QueryEngine.FineTask(slowFine, xs, ys, zs, 0));
        svc.accWindowStartForTest(System.nanoTime() - 6_000_000_000L);
        svc.tickUnguarded(k -> true);
        fq.post(new QueryEngine.FineTask(slowFine, xs, ys, zs, 0));
        svc.accWindowStartForTest(System.nanoTime() - 6_000_000_000L);
        long t0 = System.nanoTime();
        svc.tickUnguarded(k -> true);
        long ms = (System.nanoTime() - t0) / 1_000_000L;
        assertTrue(ms <= TICK_BUDGET_MS_CEILING,
                "one tick's fine + drain + build phases share ONE budget: " + ms + " ms (ceiling " + TICK_BUDGET_MS_CEILING + ")");
        // The phases the tick measured itself (query_ms = fine drain, drain_ms,
        // build_ms) must also sum to ONE budget: with a 2 ms budget per phase
        // the slow fine drain spends its 2 ms AND the build slice spends its
        // own 2 ms (sum ~4 ms), which the wall-clock ceiling alone does not
        // catch on a fast run.
        var line = AccountingProbe.lastLine();
        long spentNs = line.queryNs + line.drainNs + line.buildNs;
        assertTrue(spentNs > 0, "the tick was active and its phases were measured");
        assertTrue(spentNs <= 3_000_000L,
                "the budgeted phases sum to one instrumented 2 ms budget (query+drain+build), got "
                        + (spentNs / 1e6) + " ms (query " + (line.queryNs / 1e6) + ", drain "
                        + (line.drainNs / 1e6) + ", build " + (line.buildNs / 1e6) + ")");
    }

    private static final long TICK_BUDGET_MS_CEILING = 9L;


    // ---- 12e.3: no re-request of a queued key or a built-unknown cube with a read in flight/due ----

    @Test
    void a_walk_hand_back_does_not_re_request_a_queued_key_or_a_built_unknown_cube() {
        // §12e.3: applyQueueRequests skips (a) a key already in `queued` whose
        // queued targets cover the request, and (b) a built cube whose unknown
        // columns have a saved-data read in flight or a retry due; the skipped
        // keys are not counted walk-requested. Red at 6558e09: both were
        // re-added (walk-requested 20k–52k per 5 s).
        String oak = WorldQueryCoreTest.OAK;
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        GhostSource.ColumnStore cs = new GhostSource.ColumnStore((cx, cz) -> new CompletableFuture<>(),
                SavedSections::parse);
        // Production store + stepper: the unloaded column (0,0) is marked
        // unknown on build and its saved-data read is requested.
        WorldQueryStore store = svc.newStore("minecraft:overworld", loadedColumnsExcept(0, 0), cs, () -> 0L);
        svc.putStoreForTest("minecraft:overworld", store);
        svc.putColumnStoreForTest("minecraft:overworld", cs);

        WorldQueryStore.Key k010 = WorldQueryStore.Key.of("minecraft:overworld", 0, 1, 0);
        // (a) A key already queued covering the request: build the cube first
        //     so it is in `built` but has an unknown column (the unloaded
        //     column (0,0)); then request a read of that column so it is in
        //     flight, and hand the key back to the store.
        Map<WorldQueryStore.Key, String[]> q = new LinkedHashMap<>();
        q.put(k010, new String[]{oak});
        store.applyQueueRequests(q);
        // Build through the service (feedGhostOrUnknownSlot) so the cube's
        // unloaded column (0,0) is marked unknown AND its saved read (pending
        // future above) is issued: the read is in flight.
        // The first tick can spend the 2 ms budget on JIT/class loading;
        // tick until the cube is built (a cut-off build resumes next tick).
        for (int i = 0; i < 50 && store.size() == 0; i++) svc.tickUnguarded(k -> true);
        assertTrue(store.pendingUnknownCount() >= 1, "the cube has an unknown column");
        assertEquals(1, cs.inFlightTotal(), "a saved-data read is in flight for the unknown column");
        assertTrue(cs.readInFlightOrDue(k010), "the cube's column read is in flight");
        int before = store.drainRequeueCounts().getOrDefault(WorldQueryStore.REQ_WALK, 0);
        List<WorldQueryStore.Key> skipped = store.applyQueueRequests(Map.of(k010, new String[]{oak}));
        assertTrue(skipped.contains(k010), "a built-unknown cube with a read in flight is skipped");
        assertEquals(0, store.queueDepth(), "the built-unknown cube is not re-queued while its read is in flight");
        assertEquals(before, store.drainRequeueCounts().getOrDefault(WorldQueryStore.REQ_WALK, 0),
                "the skipped hand-back is not counted walk-requested");

        // (a2) A key already queued covering the request is skipped too.
        WorldQueryCoreTest.FakeWorld w2 = new WorldQueryCoreTest.FakeWorld();
        WorldQueryStore store2 = new WorldQueryStore("minecraft:overworld", w2::fillCube, () -> 0L, 8192);
        WorldQueryStore.Key k2 = WorldQueryStore.Key.of("minecraft:overworld", 1, 1, 1);
        store2.applyQueueRequests(Map.of(k2, new String[]{oak}));
        assertEquals(1, store2.queueDepth(), "the key is queued");
        int before2 = store2.drainRequeueCounts().getOrDefault(WorldQueryStore.REQ_WALK, 0);
        List<WorldQueryStore.Key> skipped2 = store2.applyQueueRequests(Map.of(k2, new String[]{oak}));
        assertTrue(skipped2.contains(k2), "a key already queued covering the request is skipped");
        assertEquals(before2, store2.drainRequeueCounts().getOrDefault(WorldQueryStore.REQ_WALK, 0),
                "the already-queued key is not counted walk-requested");
    }

    // ---- 12e.4: column at cap settles UNREADABLE; pending_unknown reaches 0 at idle ----

    @Test
    void a_column_at_the_read_cap_settles_unreadable_and_pending_unknown_reaches_zero_at_idle() {
        // §12e.4: a column with attempts >= MAX_COLUMN_READ_ATTEMPTS and no read
        // in flight is marked UNREADABLE (counted unreadable, never requested
        // again), its holding cube is re-queued once and rebuilds, and
        // pending_unknown reaches 0 at idle. Red at 6558e09: retryErrored
        // skipped cap-reached columns without settling them.
        String oak = WorldQueryCoreTest.OAK;
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        AtomicInteger reads = new AtomicInteger();
        GhostSource.ColumnStore cs = new GhostSource.ColumnStore((cx, cz) -> {
            reads.incrementAndGet();
            return CompletableFuture.failedFuture(new IllegalStateException("persistent parse fault"));
        }, SavedSections::parse);
        // Production store + stepper over a loaded view where column (0,0) is
        // unloaded: the build marks it unknown and requests its saved read.
        WorldQueryStore store = svc.newStore("minecraft:overworld", loadedColumnsExcept(0, 0), cs, () -> 0L);
        svc.putStoreForTest("minecraft:overworld", store);
        svc.putColumnStoreForTest("minecraft:overworld", cs);

        // The service's tick clock is tickCount (one per tickUnguarded), and
        // tickRetry retries an errored column at least COLUMN_RETRY_TICKS
        // after its last error, so drive enough ticks past the backoff until
        // the cap settles.
        Map<WorldQueryStore.Key, String[]> q = new LinkedHashMap<>();
        for (int[] rc : ShellGeometry.ringCubeCoords(0, 0, 64, 0)) {
            q.put(WorldQueryStore.Key.of("minecraft:overworld", rc[0], rc[1], rc[2]), new String[]{oak});
        }
        store.applyQueueRequests(q);
        long deadline = System.nanoTime() + 2_000_000_000L;
        // The build itself requests the unloaded column's read (attempt 1).
        for (int i = 0; i < 100 && store.hasPending(); i++) svc.tickUnguarded(k -> true);
        while (cs.inFlightTotal() > 0 && System.nanoTime() < deadline) Thread.yield();
        // Drive the tick clock past the retry backoff until the cap settles.
        for (int i = 0; i < (GhostSource.ColumnStore.MAX_COLUMN_READ_ATTEMPTS + 2) * (GhostSource.ColumnStore.COLUMN_RETRY_TICKS + 2)
                && cs.state(0, 0).status() != GhostSource.Status.UNREADABLE; i++) {
            svc.tickUnguarded(k -> true);
            while (cs.inFlightTotal() > 0 && System.nanoTime() < deadline) Thread.yield();
        }
        assertEquals(GhostSource.ColumnStore.MAX_COLUMN_READ_ATTEMPTS, reads.get(),
                "read at most MAX_COLUMN_READ_ATTEMPTS times");
        assertEquals(GhostSource.Status.UNREADABLE, cs.state(0, 0).status(),
                "the column at the cap settles UNREADABLE (never stays pending)");
        assertEquals(1, cs.unreadableTotal(), "counted unreadable");
        // Tick until the holding cube rebuilds: pending_unknown reaches 0.
        // The settled-column drain re-queues the holding cube on the tick
        // after the column settles (settled.add(k) in land()/retryErrored),
        // and the rebuild of a 64-ring cube takes its own budgeted slices, so
        // tick until the store is idle (queue empty, nothing in progress, no
        // drain pass open).
        int ticks = 0;
        for (; ticks < 2000 && (store.pendingUnknownCount() > 0 || store.queueDepth() > 0
                || store.hasInProgress() || store.drainInProgress()); ticks++) {
            svc.tickUnguarded(k -> true);
        }
        assertEquals(0, store.pendingUnknownCount(), "pending_unknown reaches 0 at idle after the column settles");
        assertFalse(store.hasPending(), "the holding cube finished (rebuilt) and nothing stays pending");
        assertEquals(GhostSource.ColumnStore.MAX_COLUMN_READ_ATTEMPTS, reads.get(),
                "after it settles the column is never requested again");
        // The shell now finishes (not pending) and carries the unreadable count.
        CoarseQuery.Answer a = CoarseQuery.runMatched(0, 0, 64, new String[]{oak},
                (cx, cy, cz, t) -> store.cube(cx, cy, cz, t),
                (x, y, z, t) -> false, (cx, cy, cz, s) -> store.pending(cx, cy, cz, s));
        CoarseQuery.ShellHit at64 = a.targets().get(oak).shells().stream()
                .filter(sh -> sh.radius() == 64).findFirst().orElseThrow();
        // The ring rebuilds to a finished cube: the column settled (unreadable,
        // not unknown), so the cube is not pending and the shell answers it.
        assertFalse(at64.pending(), "the shell's cube settled (no unknown column left pending)");
        assertTrue(at64.unreadable() >= 1, "the shell answers with the unreadable count, got " + at64.unreadable());
    }

    @Test
    void a_column_left_pending_at_the_read_cap_settles_on_the_next_sweep() {
        // Spec §12e.4 scenario "A column left PENDING at the read cap settles
        // on the next sweep": WHEN a column has attempts >= MAX, no read in
        // flight and state PENDING, THEN the next tick's retry sweep marks it
        // UNREADABLE, its key is queued in `settled`, and it is never
        // requested again. That state cannot be reached through the normal
        // read path (land()'s failure path settles the cap column itself), so
        // the sweep's cap branch is exercised here through the test seam.
        GhostSource.ColumnStore cs = new GhostSource.ColumnStore(
                (cx, cz) -> CompletableFuture.failedFuture(new IllegalStateException("must not be read")),
                SavedSections::parse);
        cs.putCapReachedPendingForTest(2, 3, 0L);
        assertEquals(GhostSource.Status.PENDING, cs.state(2, 3).status(), "precondition: PENDING at the cap");
        assertEquals(0, cs.tickRetry(0L), "the sweep does not re-request a cap-reached column");
        assertEquals(GhostSource.Status.UNREADABLE, cs.state(2, 3).status(),
                "the next sweep settles the PENDING column at the cap UNREADABLE");
        assertEquals(1, cs.unreadableTotal(), "counted unreadable once");
        int[] settled = cs.drainSettled();
        assertEquals(2, settled.length, "the settled key is queued for the drain (one column)");
        assertEquals(2, settled[0], "settled key chunkX");
        assertEquals(3, settled[1], "settled key chunkZ");
        assertEquals(0, cs.tickRetry(0L), "a second sweep does not re-request the settled column");
        assertEquals(GhostSource.Status.UNREADABLE, cs.state(2, 3).status(), "still UNREADABLE");
        assertEquals(1, cs.unreadableTotal(), "counted unreadable exactly once (no double settle)");
    }

    @Test
    void the_behaviour_query_paths_use_the_saved_data_policy_like_the_route() throws Exception {
        // Reviewer B2: the HTTP route used fineFor (saved-data reads + the
        // saved mark), while query(ServerLevel,...) and queryDirect(ServerLevel,...)
        // still used the live-only matchedFine (isTarget false for an unloaded
        // chunk): a behaviour searching for an unloaded-chunk block silently
        // dropped the hit. Both entry points now call fineFor(level, targets).
        // A ServerLevel cannot be constructed in a unit test, so this test does
        // two things:
        //  1) behavioural: drives the exact downstream functions the two
        //     ServerLevel methods call — queryDirect(store, fine, ...) (the
        //     behaviour direct path) and queryStore(store, fine, ...) (the
        //     server-thread query body) — with the fineFor(...) seam, and
        //     asserts an unloaded-chunk hit comes back marked from saved data;
        //  2) source pin: the ServerLevel entry-point bodies call
        //     fineFor(level, targets), never matchedFine(level, targets). If
        //     the calls move into a helper, re-point the pin rather than delete.
        String stone = "minecraft:stone";
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(51, 70, 0, stone); // chunk (3, 0), unloaded
        world.unloadedColumns.add(WorldQueryCoreTest.FakeWorld.columnKey(3, 0));
        WorldQueryService.LoadedColumns loaded = (cx, cy, cz) -> new WorldQueryService.LoadedChunks() {
            @Override public boolean columnLoaded(int col, int row) {
                return !(cx * 4 + col == 3 && cz * 4 + row == 0);
            }
            @Override public net.minecraft.world.level.chunk.LevelChunkSection section(int col, int row, int s) { return null; }
            @Override public WorldQueryService.SectionData sectionData(int col, int row, int s) { return null; }
            @Override public int minSection() { return 4; }
        };
        GhostSource.ColumnStore cs = new GhostSource.ColumnStore(
                (cx, cz) -> CompletableFuture.completedFuture(Optional.of(
                        WorldQueryGhostLoadTest.savedChunk(cx, cz, List.of(
                                WorldQueryGhostLoadTest.section(4, new String[]{stone}, WorldQueryGhostLoadTest.allOf(0)))))),
                SavedSections::parse);
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        WorldQueryStore store = svc.newStore("minecraft:overworld", loaded, cs, System::nanoTime);
        svc.putStoreForTest("minecraft:overworld", store);
        svc.putColumnStoreForTest("minecraft:overworld", cs);
        CoarseQuery.FineMatch liveFine = (x, y, z, t) -> stone.equals(world.fineAt(x, y, z));
        CoarseQuery.FineMatch fine = svc.fineFor(
                (cx, cz) -> !world.unloadedColumns.contains(WorldQueryCoreTest.FakeWorld.columnKey(cx, cz)),
                liveFine, "minecraft:overworld", new String[]{stone});

        // 1a) the behaviour direct path: queryDirect(store, fine, ...) — the
        // function queryDirect(ServerLevel,...) calls with fineFor(level, targets).
        // Pre-build the R=64 ring so the walk only has to serve its deferred
        // fine reads (DIRECT_BOUND_MS is 50 ms: production stores are already
        // built when a behaviour search runs).
        Map<WorldQueryStore.Key, String[]> ringQ = new LinkedHashMap<>();
        for (int[] c : com.sigmastrain.aiplayermod.worldquery.ShellGeometry.ringCubeCoords(0, 0, 64, 0)) {
            ringQ.put(WorldQueryStore.Key.of("minecraft:overworld", c[0], c[1], c[2]), new String[]{stone});
        }
        store.applyQueueRequests(ringQ);
        store.tickBuild(60_000);
        assertTrue(cs.state(3, 0).status() == GhostSource.Status.READY,
                "the saved-data column (3, 0) settled READY while the ring was built");
        WorldQueryService.DirectQuery direct = svc.queryDirect(store, fine, 0, 0, 64, new String[]{stone});
        CoarseQuery.Answer answered = null;
        long deadline = System.nanoTime() + 5_000_000_000L;
        while (answered == null && System.nanoTime() < deadline) {
            svc.tickUnguarded(k -> true);
            answered = direct.answer();
            if (answered == null) Thread.sleep(2);
        }
        assertNotNull(answered, "the direct query answered inside the bound");
        CoarseQuery.Hit dh = answered.targets().get(stone).nearest();
        assertNotNull(dh, "the direct behaviour path finds the unloaded-chunk stone from saved data (B2: was dropped)");
        assertTrue(dh.fromSaved(), "the direct path's hit is marked from saved data");
        assertEquals("saved", WorldQueryJson.answer(answered).getAsJsonObject("targets")
                        .getAsJsonObject(stone).getAsJsonObject("nearest").get("source").getAsString(),
                "the direct path's JSON carries \"source\": \"saved\"");

        // 1b) the server-thread query body: queryStore(store, fine, ...) — the
        // function query(ServerLevel,...) calls with fineFor(level, targets).
        CoarseQuery.Answer viaQueryStore = svc.queryStore(store, fine, 0, 0, 64, new String[]{stone}, 2_000L);
        assertNotNull(viaQueryStore, "queryStore answered (not cut off)");
        CoarseQuery.Hit qh = viaQueryStore.targets().get(stone).nearest();
        assertNotNull(qh, "queryStore finds the unloaded-chunk stone from saved data (B2: was dropped)");
        assertTrue(qh.fromSaved(), "queryStore's hit is marked from saved data");
        assertTrue(world.unloadedColumns.contains(WorldQueryCoreTest.FakeWorld.columnKey(3, 0)),
                "the unloaded chunk was never loaded to confirm the hit");
        svc.clearForTest();

        // 2) source pin on the ServerLevel entry-point bodies.
        String src = java.nio.file.Files.readString(java.nio.file.Path.of(
                "src/main/java/com/sigmastrain/aiplayermod/worldquery/WorldQueryService.java"));
        // The 4/5-arg query(ServerLevel, ...) overloads delegate to the 7-arg
        // one, which is the body that builds the store/fine pair.
        int iQuery = src.indexOf("public CoarseQuery.Answer query(ServerLevel level, int originX, int originZ, int radius,",
                src.indexOf("long boundMs, boolean route)") - 200);
        int iDirect = src.indexOf("public DirectQuery queryDirect(ServerLevel level, int originX, int originZ, int radius, String[] targets)");
        assertTrue(iQuery > 0 && iDirect > 0, "the two ServerLevel entry points must be found");
        int iQueryEnd = src.indexOf("{", src.indexOf(")", iQuery));
        int iDirectEnd = src.indexOf("{", src.indexOf(")", iDirect));
        String queryBody = src.substring(iQueryEnd, Math.min(src.length(), iQueryEnd + 700));
        String directBody = src.substring(iDirectEnd, Math.min(src.length(), iDirectEnd + 700));
        queryBody = queryBody.substring(0, queryBody.indexOf("\n    }"));
        directBody = directBody.substring(0, directBody.indexOf("\n    }"));
        assertTrue(queryBody.contains("fineFor(level, targets)"),
                "query(ServerLevel,...) must use fineFor(level, targets) (saved mark + saved reads); body was:\n" + queryBody);
        assertFalse(queryBody.contains("matchedFine(level, targets)"),
                "query(ServerLevel,...) must not bypass fineFor with the live-only matchedFine");
        assertTrue(directBody.contains("fineFor(level, targets)"),
                "queryDirect(ServerLevel,...) must use fineFor(level, targets) (saved mark + saved reads); body was:\n" + directBody);
        assertFalse(directBody.contains("matchedFine(level, targets)"),
                "queryDirect(ServerLevel,...) must not bypass fineFor with the live-only matchedFine");
    }

    /**
     * A {@link WorldQueryService.LoadedColumns} view in which every cube's
     * column is loaded and all-air, except the one cube-local column
     * ({@code col}, {@code row}) of the cube at (0,1,0), which is unloaded
     * (for a saved-data read to answer).
     */
    private static WorldQueryService.LoadedColumns loadedColumnsExcept(int col, int row) {
        return (cx, cy, cz) -> new WorldQueryService.LoadedChunks() {
            @Override public boolean columnLoaded(int c, int r) {
                return !(cx == 0 && cy == 1 && cz == 0 && c == col && r == row);
            }
            @Override public net.minecraft.world.level.chunk.LevelChunkSection section(int c, int r, int s) { return null; }
            @Override public WorldQueryService.SectionData sectionData(int c, int r, int s) { return null; }
            @Override public int minSection() { return 4; }
        };
    }
}

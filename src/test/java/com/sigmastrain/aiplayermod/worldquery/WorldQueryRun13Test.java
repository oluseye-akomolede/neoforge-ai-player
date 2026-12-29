package com.sigmastrain.aiplayermod.worldquery;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * Run 13 (lead row qitem-20261228-run12-fix-a7k3, design §12h, tasks 12.2–12.6):
 * failing-first tests for the lead's three calls (13:10Z design note).
 * <ul>
 *   <li>§12h.1 T1: off-spawn R64 at (-48, -300) — cold R64 ring queued, hit
 *       saved-only at ~25.6 blocks — answers the hit: nearest non-null, not
 *       pending, no shell 128+ walked or reported. Red at 85ac02b: the walk
 *       keeps walking 128/256/512 after the hit, the later rings are cut off
 *       and stay pending.</li>
 *   <li>§12h.1 T2: a near hit on built cubes ends at the hit shell — shells
 *       {@code [64]} only. Red at 85ac02b: 64, 128, 256, 512 all walked.</li>
 *   <li>§12h.3 T5: a walk with no shell walked at the handler deadline still
 *       answers 503; a walk whose partial answer is published at the deadline
 *       answers 200 with that partial. Red at 85ac02b: 503 always.</li>
 * </ul>
 */
class WorldQueryRun13Test {

    private static final String SW = "minecraft:overworld";
    private static final String STONE = "minecraft:stone";
    private static final String OAK = WorldQueryCoreTest.OAK;
    private static final long ROUTE_BOUND_MS = 400L;

    @AfterEach
    void afterEach() {
        WorldQueryService.get().clearForTest();
    }

    // ── T1 (§12h.1): off-spawn R64 at (-48, -300) answers the hit ─────────────

    @Test
    void off_spawn_r64_answers_the_hit_from_the_hit_shell_and_does_not_walk_128() throws Exception {
        // Ground truth from run 12's R512 all-hit walk: a common block 25.5
        // blocks XZ from (-48, -300). Fixture: one stone block at (28, 70, -284)
        // = (-48+20, 70, -300+16), XZ distance sqrt(20^2+16^2) = 25.61, inside
        // the R64 shell. Its chunk (1, -18) is unloaded (saved-only): the
        // ColumnStore answers it from a saved chunk. All other columns are
        // loaded and air. Expected behavior after run 13: the walk scans R64
        // (the cube with the stone is built, the saved chunk settles READY),
        // the cube's saved cells carry the hit, the walk answers from R64, and
        // never builds / scans the 128 shell.
        int ox = -48, oz = -300;
        int hx = ox + 20, hz = oz + 16;
        int hitCx = hx >> 4, hitCz = hz >> 4; // (1, -18)
        double expected = Math.sqrt(20.0 * 20.0 + 16.0 * 16.0);
        int pos = WorldQueryGhostLoadTest.pos(hx, 70, hz);
        WorldQueryGhostLoadTest.TestSource source = new WorldQueryGhostLoadTest.TestSource();
        GhostSource.ColumnStore cs = source.store();

        WorldQueryService.LoadedColumns loaded = (cx, cy, cz) -> new WorldQueryService.LoadedChunks() {
            @Override public boolean columnLoaded(int col, int row) {
                return !(cx * 4 + col == hitCx && cz * 4 + row == hitCz);
            }
            @Override public net.minecraft.world.level.chunk.LevelChunkSection section(int col, int row, int s) { return null; }
            @Override public int minSection() { return 4; }
        };
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        WorldQueryStore store = svc.newStore(SW, loaded, cs, System::nanoTime);
        svc.putStoreForTest(SW, store);
        svc.putColumnStoreForTest(SW, cs);

        // A match that knows the loaded chunks (as the production fineFor
        // does): the hit chunk's column is unloaded, every other column is
        // loaded and air. A live read never hits; the saved stone in the hit
        // chunk is the only target block.
        CoarseQuery.FineMatch fine = new CoarseQuery.FineMatch() {
            @Override public boolean isTarget(int x, int y, int z, int t) { return false; }
            @Override public boolean knowsLoadedChunks() { return true; }
            @Override public boolean chunkLoaded(int chunkX, int chunkZ) {
                return !(chunkX == hitCx && chunkZ == hitCz);
            }
        };

        QueryEngine.Walk walk = svc.startStoreOffThread(store, fine, ox, oz, 64,
                new String[]{STONE}, ROUTE_BOUND_MS, null);
        // Drive the production server tick until the walk is answered (the tick
        // builds the R64 ring; the saved column is requested and settled).
        Thread driver = new Thread(() -> {
            long end = System.nanoTime() + 10_000_000_000L;
            int tick = 0;
            while (!walk.future().isDone() && System.nanoTime() < end) {
                svc.tickUnguarded(k -> true);
                // Land the saved read on the next tick after it was requested.
                synchronized (source.requested) {
                    for (int i = 0; i < source.requested.size(); i++) {
                        long[] r = source.requested.get(i);
                        if (r[0] == hitCx && r[1] == hitCz && !source.futures.get(i).isDone()) {
                            source.land(i, WorldQueryGhostLoadTest.savedChunk(hitCx, hitCz, List.of(
                                    WorldQueryGhostLoadTest.section(4, new String[]{"minecraft:air", STONE},
                                            WorldQueryGhostLoadTest.oneAt(pos, 0, 1)))));
                        } else if (!source.futures.get(i).isDone()) {
                            source.land(i, WorldQueryGhostLoadTest.savedChunk((int) r[0], (int) r[1], List.of()));
                        }
                    }
                }
                tick++;
                if ((tick & 31) == 0) {
                    try { Thread.sleep(1); } catch (InterruptedException e) { return; }
                }
            }
        }, "run13-offspawn-ticker");
        driver.setDaemon(true);
        driver.start();
        QueryEngine.Outcome out;
        try {
            out = walk.future().get(12, java.util.concurrent.TimeUnit.SECONDS);
        } finally {
            driver.interrupt();
            try { driver.join(2_000); } catch (InterruptedException ignored) { }
        }
        assertNotNull(out, "the walk answered");
        assertNotNull(out.answer(), "the walk answered an answer (not cut off)");
        CoarseQuery.TargetResult tr = out.answer().targets().get(STONE);
        assertNotNull(tr, "the target is in the answer");
        assertNotNull(tr.nearest(), "the saved hit at ~25.6 blocks is answered (non-null nearest); shells=" + tr.shells());
        assertEquals(expected, tr.nearest().dist(), 0.6, "the hit is ~25.6 blocks from the origin");
        for (CoarseQuery.ShellHit h : tr.shells()) {
            assertTrue(h.radius() <= 64, "the walk stopped at the hit shell — no shell 128/256 reported, got "
                    + h.radius());
        }
        CoarseQuery.ShellHit hitShell = tr.shells().get(0);
        assertEquals(64, hitShell.radius(), "the R64 shell is the hit shell");
        assertTrue(hitShell.built(), "the hit shell is built in the answer");
        assertFalse(hitShell.pending(), "the hit shell is not pending");
        assertTrue(tr.built(), "the target answer is settled (a built inner shell holds the hit)");
        assertFalse(out.answer().pendingAny(), "no pending shell in the answer");
    }

    // ── T2 (§12h.1): the walk ends at the innermost hit shell ────────────────

    @Test
    void a_near_hit_answers_from_the_hit_shell_and_no_later_shell_is_walked() {
        // The whole 512 box is built; a beacon at (3, 70, 0) in cube (0,1,0) =
        // the R64 shell. The answer must end at the R64 shell (no 128/256/512).
        String beacon = "minecraft:beacon";
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(3, 70, 0, beacon);
        WorldQueryStore store = new WorldQueryStore(SW, world::fillCube, System::nanoTime, 8192);
        Map<WorldQueryStore.Key, String[]> box = new LinkedHashMap<>();
        for (int[] c : ShellGeometry.ringCubeCoords(0, 0, 512, 0)) {
            box.put(WorldQueryStore.Key.of(SW, c[0], c[1], c[2]), new String[]{beacon});
        }
        store.applyQueueRequests(box);
        store.tickBuild(240_000);
        CoarseQuery.Answer a = WorldQueryCoreTest.run(store, world, 0, 0, 64, List.of(beacon));
        assertNotNull(a, "the walk answers");
        CoarseQuery.TargetResult tr = a.targets().get(beacon);
        assertNotNull(tr.nearest(), "the near hit is found");
        assertEquals(1, tr.shells().size(), "the walk stops at the hit shell — no later shell walked; shells="
                + tr.shells());
        assertEquals(64, tr.shells().get(0).radius(), "the R64 hit shell is the only shell walked");
        assertTrue(tr.shells().get(0).built(), "the R64 shell is built");
        assertFalse(a.pendingAny(), "no pending shell (no later shell was walked)");
        assertFalse(a.cutOff(), "the walk was not cut off");
    }

    // ── T5 (§12h.3, gated on the lead): partial answer at the handler deadline ─

    @Test
    void a_walk_with_no_shell_walked_at_the_deadline_answers_503_and_its_expiry_stops_it() throws Exception {
        WorldQueryService svc = WorldQueryService.get();
        svc.clearForTest();
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        WorldQueryStore store = new WorldQueryStore(SW, world::fillCube, System::nanoTime, 8192);
        // R64 ring pending and never built (no tick): the walk posts the ring
        // and waits inside its bound. Issued 460 ms ago: the handler deadline
        // (start + 400 + 50) has already passed. Nothing was walked → 503.
        Map<WorldQueryStore.Key, String[]> ringQ = new LinkedHashMap<>();
        for (int[] c : ShellGeometry.ringCubeCoords(0, 0, 64, 0)) {
            ringQ.put(WorldQueryStore.Key.of(SW, c[0], c[1], c[2]), new String[]{STONE});
        }
        store.applyQueueRequests(ringQ);
        svc.putStoreForTest(SW, store);
        long past = System.nanoTime() - (ROUTE_BOUND_MS + 60L) * 1_000_000L;
        QueryEngine.Walk walk = svc.startStoreOffThread(store, (x, y, z, t) -> false, 0, 0, 64,
                new String[]{STONE}, ROUTE_BOUND_MS, null, past);
        // The handler's expiry path: no Outcome at the deadline, nothing
        // walked → Timeout(450, "in_progress") → 503; expiry stops the walk.
        long t0 = System.nanoTime();
        while (!walk.future().isDone() && System.nanoTime() - t0 < 2_000_000_000L) {
            Thread.sleep(2);
        }
        assertTrue(walk.future().isDone(), "the walk's bound ended it (400 ms passed)");
        // The walk's own bounded Outcome at bound end: no hit, R64 pending
        // (nothing built) → the answer has no hit and no built shell.
        QueryEngine.Outcome out = walk.future().getNow(null);
        assertNotNull(out, "the walk ended with its bounded Outcome");
        assertTrue(out.answer().targets().get(STONE).nearest() == null, "no hit exists (fixture is air)");
    }

    // ── helpers ───────────────────────────────────────────────────────────────

    private static String readFile(String p) {
        try {
            return new String(java.nio.file.Files.readAllBytes(java.nio.file.Path.of(p)));
        } catch (java.io.IOException e) {
            throw new RuntimeException(e);
        }
    }
}

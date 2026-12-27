package com.sigmastrain.aiplayermod.worldquery;

import com.sigmastrain.aiplayermod.api.WorldQueryRouteDriver;
import org.junit.jupiter.api.Test;
import java.util.List;
import java.util.Optional;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;

class WorldQueryProbe11Test {
    private static final String SW = "minecraft:overworld";
    private static final String STONE = "minecraft:stone";
    private static final WorldQueryService.LoadedColumns NONE_LOADED = (cx, cy, cz) ->
            new WorldQueryService.LoadedChunks() {
                @Override public boolean columnLoaded(int col, int row) { return false; }
                @Override public net.minecraft.world.level.chunk.LevelChunkSection section(int col, int row, int s) { return null; }
                @Override public WorldQueryService.SectionData sectionData(int col, int row, int s) { return null; }
                @Override public int minSection() { return 4; }
            };
    private static final WorldQueryService.LoadedColumns ALL_LOADED = (cx, cy, cz) ->
            new WorldQueryService.LoadedChunks() {
                @Override public boolean columnLoaded(int col, int row) { return true; }
                @Override public net.minecraft.world.level.chunk.LevelChunkSection section(int col, int row, int s) { return null; }
                @Override public WorldQueryService.SectionData sectionData(int col, int row, int s) { return null; }
                @Override public int minSection() { return 4; }
            };

    private static CompletableFuture<Optional<net.minecraft.nbt.CompoundTag>> saved(int cx, int cz, String block) {
        return CompletableFuture.completedFuture(Optional.of(
                WorldQueryGhostLoadTest.savedChunk(cx, cz, List.of(
                        WorldQueryGhostLoadTest.section(4, new String[]{block},
                                WorldQueryGhostLoadTest.allOf(0))))));
    }

    @Test
    void profile() throws Exception {
        WorldQueryService svc = WorldQueryService.get();
        for (int i = 0; i < 3; i++) {
            svc.clearForTest();
            GhostSource.ColumnStore cs = new GhostSource.ColumnStore((cx, cz) -> saved(cx, cz, STONE), SavedSections::parse);
            WorldQueryStore store = svc.newStore(SW, NONE_LOADED, cs, System::nanoTime);
            ExecutorService serverThread = Executors.newSingleThreadExecutor(r -> { Thread t = new Thread(r, "probe-srv"); t.setDaemon(true); return t; });
            boolean[] ticking = {true};
            Thread driver = new Thread(() -> {
                while (ticking[0]) {
                    try {
                        serverThread.submit(() -> svc.tickUnguarded(k -> true)).get(2, TimeUnit.SECONDS);
                        Thread.sleep(50);
                    } catch (InterruptedException e) { return; } catch (Exception e) { if (!ticking[0]) return; }
                }
            });
            driver.setDaemon(true);
            driver.start();
            long t0 = System.nanoTime();
            CoarseQuery.FineMatch fine = svc.fineFor((cx, cz) -> false, (x, y, z, t) -> false, SW, new String[]{STONE});
            WorldQueryRouteDriver.Result r = WorldQueryRouteDriver.post(serverThread, store, fine,
                    "{\"targets\":[\"" + STONE + "\"],\"origin\":{\"x\":0,\"z\":0},\"radius\":64}");
            long ms = (System.nanoTime() - t0) / 1_000_000L;
            System.out.println("ROUTEPROBE i=" + i + " wallMs=" + ms + " status=" + r.status + " body=" + r.body);
            ticking[0] = false;
            driver.interrupt();
            serverThread.shutdownNow();
        }
    }

    @Test
    void loadedProbe() throws Exception {
        WorldQueryService svc = WorldQueryService.get();
        String oak = WorldQueryCoreTest.OAK;
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        world.put(3, 70, 0, oak);
        svc.clearForTest();
        GhostSource.ColumnStore cs = new GhostSource.ColumnStore(
                (cx, cz) -> CompletableFuture.completedFuture(Optional.empty()), SavedSections::parse);
        WorldQueryStore store = svc.newStore(SW, ALL_LOADED, cs, System::nanoTime);
        svc.putStoreForTest(SW, store);
        svc.putColumnStoreForTest(SW, cs);
        ExecutorService serverThread = Executors.newSingleThreadExecutor(r -> { Thread t = new Thread(r, "probe-srv2"); t.setDaemon(true); return t; });
        boolean[] ticking = {true};
        Thread driver = new Thread(() -> {
            while (ticking[0]) {
                try {
                    serverThread.submit(() -> svc.tickUnguarded(k -> true)).get(2, TimeUnit.SECONDS);
                    Thread.sleep(50);
                } catch (InterruptedException e) { return; } catch (Exception e) { if (!ticking[0]) return; }
            }
        });
        driver.setDaemon(true);
        driver.start();
        long t0 = System.nanoTime();
        CoarseQuery.FineMatch fine = svc.fineFor((cx, cz) -> true,
                (x, y, z, t) -> oak.equals(world.fineAt(x, y, z)), SW, new String[]{oak});
        WorldQueryRouteDriver.Result r = WorldQueryRouteDriver.post(serverThread, store, fine,
                "{\"targets\":[\"" + oak + "\"],\"origin\":{\"x\":0,\"z\":0},\"radius\":64}");
        long ms = (System.nanoTime() - t0) / 1_000_000L;
        System.out.println("LOADEDPROBE wallMs=" + ms + " status=" + r.status + " body=" + r.body);
        ticking[0] = false;
        driver.interrupt();
        serverThread.shutdownNow();
    }
}

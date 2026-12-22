package com.sigmastrain.aiplayermod.worldquery;

import com.sigmastrain.aiplayermod.bot.BotManager;
import net.minecraft.core.BlockPos;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.server.MinecraftServer;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.world.level.block.state.BlockState;
import net.minecraft.world.level.chunk.LevelChunk;
import net.minecraft.world.level.chunk.LevelChunkSection;
import net.minecraft.world.level.chunk.PalettedContainer;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;

/**
 * Minecraft glue for the coarse-to-fine world query (design §5).
 *
 * <p>Holds one {@link WorldQueryStore} per dimension, builds coarse cubes from
 * the live chunk sections (palette → 8³-cell mask per target id), drains the
 * build queue under a per-tick time budget (≤ 2 ms, task 2.1/2.2), and answers
 * a query on the server thread: coarse masks select candidate cells, the fine
 * layer reads the live block states of those cells only.
 *
 * <p>The store is pure Java and unit-tested; this class only turns a
 * {@link ServerLevel} into the palette/index feeds the store's builder
 * consumes and holds the tick hook.
 *
 * <p>Dirty tracking (task 2.2): a block change marks its cube dirty; a chunk
 * load/unload marks the cube column dirty; a cube older than
 * {@link WorldQueryStore#REVERIFY_TICKS} ticks is re-queued in the background
 * (stale-while-revalidate). A dirty cube is re-queued and reported pending
 * until the rebuild lands, so a known-stale mask is never served as an
 * answer; the re-verify-due cube is served while the rebuild runs in the
 * background, and the fine probe is live in any case, so a stale coarse bit
 * can cost a candidate read but never hide a block the fine layer confirms.
 */
public final class WorldQueryService {

    /** Per-tick build budget (design §5: ≤ 2 ms, about one 16³ section). */
    public static final double BUILD_MS_PER_TICK = 2.0;

    private static WorldQueryService instance;

    private final Map<String, WorldQueryStore> stores = new ConcurrentHashMap<>();

    private WorldQueryService() {}

    public static synchronized WorldQueryService get() {
        if (instance == null) instance = new WorldQueryService();
        return instance;
    }

    public static void reset() {
        synchronized (WorldQueryService.class) {
            if (instance != null) {
                for (WorldQueryStore s : instance.stores.values()) s.clear();
                instance.stores.clear();
            }
            instance = null;
        }
    }

    private static String dimKey(ServerLevel level) {
        return level.dimension().location().toString();
    }

    /** The store for a dimension, creating it with a level-backed builder. */
    private WorldQueryStore store(ServerLevel level) {
        String key = dimKey(level);
        return stores.computeIfAbsent(key, k -> new WorldQueryStore(k,
                cube -> fill(level, cube),
                () -> level.getServer().getTickCount()));
    }

    /**
     * Tick hook: drain the build queues under the per-tick budget. Called from
     * {@code AIPlayerMod.onServerTick} on the server thread.
     */
    public void tick(MinecraftServer server) {
        if (stores.isEmpty()) return;
        int budgetMs = Math.max(1, (int) Math.round(BUILD_MS_PER_TICK));
        for (Map.Entry<String, WorldQueryStore> e : stores.entrySet()) {
            WorldQueryStore store = e.getValue();
            if (store.queueDepth() == 0) continue;
            ServerLevel level = server.getLevel(net.minecraft.resources.ResourceKey.create(
                    net.minecraft.core.registries.Registries.DIMENSION,
                    net.minecraft.resources.ResourceLocation.tryParse(e.getKey())));
            if (level == null) continue;
            store.tickBuild(budgetMs);
        }
    }

    // ---------------------------------------------------------------- dirty

    /** Block change: mark the cube holding the position dirty. */
    public void onBlockChange(ServerLevel level, int x, int y, int z) {
        if (level == null) return;
        WorldQueryStore s = stores.get(dimKey(level));
        if (s != null) s.markDirty(x, y, z);
    }

    /** Chunk load or unload: mark that chunk column's cubes dirty. */
    public void onChunkChange(ServerLevel level, int chunkX, int chunkZ) {
        if (level == null) return;
        WorldQueryStore s = stores.get(dimKey(level));
        if (s != null) s.markColumnDirty(chunkX, chunkZ);
    }

    /** Level unloaded: drop that dimension's store. */
    public void onLevelUnload(ServerLevel level) {
        if (level == null) return;
        synchronized (WorldQueryService.class) {
            WorldQueryStore s = stores.remove(dimKey(level));
            if (s != null) s.clear();
        }
    }

    // ---------------------------------------------------------------- build

    /**
     * Fill {@code cube} from the level's chunk sections: 4×4 chunk columns,
     * 4 vertical sections per column. An unloaded column (chunk not loaded)
     * is fed as not loaded; a loaded column feeds its sections' palettes.
     */
    private static void fill(ServerLevel level, CoarseCube cube) {
        int cubeX0 = cube.cx() * ShellGeometry.CUBE;
        int cubeY0 = cube.cy() * ShellGeometry.CUBE;
        int cubeZ0 = cube.cz() * ShellGeometry.CUBE;
        int minSection = level.getMinSection();
        for (int col = 0; col < 4; col++) {
            for (int row = 0; row < 4; row++) {
                int wx0 = cubeX0 + col * 16;
                int wz0 = cubeZ0 + row * 16;
                LevelChunk chunk = level.getChunkSource().getChunkNow(wx0 >> 4, wz0 >> 4);
                if (chunk == null) {
                    // Unloaded chunk: every section of the column is unloaded.
                    for (int sy = 0; sy < 4; sy++) {
                        cube.feedSection(wx0, cubeY0 + sy * 16, wz0, null, null, false);
                    }
                    continue;
                }
                for (int sy = 0; sy < 4; sy++) {
                    int wy0 = cubeY0 + sy * 16;
                    int sectionIndex = (wy0 >> 4) - minSection;
                    LevelChunkSection section = sectionIndex >= 0 && sectionIndex < chunk.getSectionsCount()
                            ? chunk.getSection(sectionIndex) : null;
                    if (section == null || section.hasOnlyAir()) {
                        cube.feedSection(wx0, wy0, wz0, null, null, true);
                        continue;
                    }
                    String[] palette;
                    int[] index = new int[4096];
                    PalettedContainer<BlockState> states = section.getStates();
                    List<String> pal = new ArrayList<>();
                    Map<String, Integer> palIdx = new java.util.HashMap<>();
                    boolean any = false;
                    for (int i = 0; i < 4096; i++) {
                        // PalettedContainer quirk: get(x,y,z), layout x|z<<4|y<<8
                        BlockState st = states.get(i & 15, (i >> 8) & 15, (i >> 4) & 15);
                        int p;
                        if (st.isAir()) {
                            p = 0; // palette slot 0 is air
                        } else {
                            String id = BuiltInRegistries.BLOCK.getKey(st.getBlock()).toString();
                            Integer had = palIdx.get(id);
                            if (had == null) {
                                had = pal.size() + 1;
                                palIdx.put(id, had);
                                pal.add(id);
                            }
                            p = had;
                            any = true;
                        }
                        index[i] = p;
                    }
                    if (!any) {
                        cube.feedSection(wx0, wy0, wz0, null, null, true);
                        continue;
                    }
                    palette = new String[pal.size() + 1];
                    palette[0] = "";
                    for (int i = 0; i < pal.size(); i++) palette[i + 1] = pal.get(i);
                    cube.feedSection(wx0, wy0, wz0, palette, index, true);
                }
            }
        }
    }

    // ---------------------------------------------------------------- query

    /**
     * Direct-path time bound (design §6, spec "World Query Read Cost Is
     * Bounded"): a behaviour calling the query from the tick thread gets at
     * most this long; past it the call ends without an answer and the
     * behaviour runs its scan fallback. The HTTP route uses its own 400 ms
     * cap.
     */
    public static final long DIRECT_BOUND_MS = 50;

    /**
     * Run a query on the server thread for {@code level}, at block
     * {@code (originX, originZ)} (the query is an XZ ring over the full
     * height), within {@code radius} (clamped to 1024), for {@code targets},
     * bounded by {@link #DIRECT_BOUND_MS}. Returns {@code null} when the bound
     * expired (the caller falls back to its scan — a cut-off answer is never
     * a "none").
     */
    public CoarseQuery.Answer query(ServerLevel level, int originX, int originZ, int radius,
                                    String[] targets) {
        return query(level, originX, originZ, radius, targets, DIRECT_BOUND_MS);
    }

    /**
     * Run a query with an explicit time bound in milliseconds ({@code <= 0} =
     * the direct-path default, {@link #DIRECT_BOUND_MS} — the behaviour path
     * is always time-bounded, a zero bound is never "no bound" on it). Returns
     * {@code null} when the bound ended the walk (the caller falls back to
     * its scan).
     */
    public CoarseQuery.Answer query(ServerLevel level, int originX, int originZ, int radius,
                                    String[] targets, long boundMs) {
        WorldQueryStore store = store(level);
        return runBounded(store, matchedFine(level, targets), originX, originZ, radius, targets,
                directBoundMs(boundMs), null);
    }

    /**
     * The direct-path bound: an explicit positive bound when one is given,
     * else {@link #DIRECT_BOUND_MS}. A zero/negative bound means "use the
     * default", never "no bound" on the behaviour path.
     */
    static long directBoundMs(long boundMs) {
        return boundMs > 0 ? boundMs : DIRECT_BOUND_MS;
    }

    /**
     * One bounded query over an existing store and fine reader: the body of
     * the direct (behaviour) query paths, with the direct-path bound resolved
     * through {@link #directBoundMs(long)}. Package-private so the cost tests
     * drive the exact direct-path bound without a {@code ServerLevel}. Returns
     * {@code null} when the bound ended the walk (cut off): a cut-off answer is
     * never a "none".
     */
    static CoarseQuery.Answer runBounded(WorldQueryStore store, CoarseQuery.FineMatch fine,
                                         int originX, int originZ, int radius, String[] targets,
                                         long boundMs, CoarseQuery.Ticker ticker) {
        CoarseQuery.CubeProvider provider = (cx, cy, cz, t) -> store.cube(cx, cy, cz, t);
        CoarseQuery.Answer answer = CoarseQuery.run(originX, originZ, radius, targets,
                provider, fine, store::pending, directBoundMs(boundMs), ticker, null);
        return answer.cutOff() ? null : answer;
    }

    /**
     * The fine reader of the server-thread path: the live level, read after
     * the coarse mask said the cell holds a target. Targets are the registry
     * ids requested; the block state is compared directly (block == target
     * block) instead of formatting a registry-key string per block position.
     */
    private static CoarseQuery.FineMatch matchedFine(ServerLevel level, String[] targets) {
        net.minecraft.world.level.block.Block[] blocks = new net.minecraft.world.level.block.Block[targets.length];
        for (int i = 0; i < targets.length; i++) {
            net.minecraft.resources.ResourceLocation rl =
                    net.minecraft.resources.ResourceLocation.tryParse(targets[i]);
            net.minecraft.world.level.block.Block b = rl == null ? null
                    : BuiltInRegistries.BLOCK.get(rl);
            blocks[i] = b == null || BuiltInRegistries.BLOCK.getKey(b).equals(
                    net.minecraft.world.level.block.Blocks.AIR) ? null : b;
        }
        return (x, y, z, t) -> {
            if (blocks[t] == null) return false;
            if (!level.hasChunk(x >> 4, z >> 4)) return false;
            BlockState st = level.getBlockState(new BlockPos(x, y, z));
            return !st.isAir() && st.getBlock() == blocks[t];
        };
    }

    /** Convenience for a behaviour: the query on a bot's level. */
    public CoarseQuery.Answer query(ServerLevel level, BlockPos origin, int radius, String[] targets) {
        return query(level, origin.getX(), origin.getZ(), radius, targets);
    }

    /** Mask-map footprint per dimension (the opt-in index route reports bytes only). */
    public Map<String, Object> index(MinecraftServer server) {
        Map<String, Object> dims = new java.util.LinkedHashMap<>();
        long total = 0;
        int cubes = 0;
        for (Map.Entry<String, WorldQueryStore> e : stores.entrySet()) {
            WorldQueryStore s = e.getValue();
            WorldQueryStore.Snapshot snap = s.snapshot();
            long b = snap.bytes();
            int c = snap.cubes();
            total += b;
            cubes += c;
            Map<String, Object> d = new java.util.LinkedHashMap<>();
            d.put("cubes", c);
            d.put("pending", snap.pending());
            d.put("bytes", b);
            dims.put(e.getKey(), d);
        }
        Map<String, Object> out = new java.util.LinkedHashMap<>();
        out.put("dimensions", dims);
        out.put("cubes", cubes);
        out.put("bytes", total);
        return out;
    }

    /** The server, or null when not running. */
    public static MinecraftServer serverOrNull() {
        try {
            return BotManager.getServer();
        } catch (Throwable t) {
            return null;
        }
    }
}

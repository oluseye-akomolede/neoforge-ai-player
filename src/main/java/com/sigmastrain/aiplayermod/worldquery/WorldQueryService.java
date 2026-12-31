package com.sigmastrain.aiplayermod.worldquery;

import com.sigmastrain.aiplayermod.bot.BotManager;
import net.minecraft.core.BlockPos;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.server.MinecraftServer;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.world.level.block.state.BlockState;
import net.minecraft.world.level.chunk.ChunkAccess;
import net.minecraft.world.level.chunk.LevelChunk;
import net.minecraft.world.level.chunk.LevelChunkSection;
import net.minecraft.world.level.chunk.PalettedContainer;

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

    private static final org.slf4j.Logger LOGGER =
            org.slf4j.LoggerFactory.getLogger("aiplayermod.worldquery");

    /** Per-tick build budget (design §5: ≤ 2 ms, about one 16³ section). */
    public static final double BUILD_MS_PER_TICK = 2.0;

    /**
     * The shared per-tick fine-read budget (task 6.3, design §12b): all
     * queries together drain their queued server-thread fine reads within this
     * many milliseconds per tick, never per query and never unbounded. A fine
     * read the budget did not reach stays queued for the next tick.
     */
    public static final double FINE_READ_MS_PER_TICK = 2.0;

    /**
     * The per-tick budget for the drain/rebuild path (task 6.5): a
     * saved-data landing re-queues every unknown-column cube it touches, and
     * on a big extent that is 1,010 cubes / seconds of work — sliced across
     * ticks under this budget and resumed from the store's drain cursor.
     */
    public static final double DRAIN_MS_PER_TICK = 2.0;

    /** Run 9 §12e.2 (task 9.3): the ONE shared per-tick budget every phase draws from. */
    public static final double TICK_BUDGET_MS = 2.0;

    /**
     * Run 12 (design §12g.3, task 11.5): when cubes are queued to build, the
     * fine drain SHALL get at most {@code TICK_BUDGET_MS - BUILD_RESERVE_MS}
     * so the build slice has at least this much of the ONE 2 ms budget; the
     * unused part of the slice returns to the fine drain after the build.
     */
    public static final double BUILD_RESERVE_MS = 0.75;

    /** The shared fine-read task queue across all stores and all queries (drained by the tick hook). */
    private final QueryEngine.FineReadQueue fineQueue = new QueryEngine.FineReadQueue();

    /**
     * Ticks observed by this service: the tick clock the errored-column retry
     * sweep reads (design §12d.3, task 8.2). Starts at 0 and increments once
     * per {@code tickUnguarded}; a test driving the sweep advances it via
     * {@link #tickUnguarded} calls or {@link #tickClockNow()}.
     */
    private long tickCount;

    /** Current tick-clock value for the column retry sweep (test seam). */
    long tickClockNow() { return tickCount; }

    /**
     * Run 13 §12h.2: the per-store {@code ResourceKey} built once per store
     * key (the tick body used to re-parse the dimension key with
     * {@code ResourceLocation.tryParse} every tick for every store).
     */
    private final Map<String, net.minecraft.resources.ResourceKey<net.minecraft.world.level.Level>> dimKeys =
            new java.util.HashMap<>();

    /** The cached dimension key for a store key (built on first use). */
    private net.minecraft.resources.ResourceKey<net.minecraft.world.level.Level> dimKey(String key) {
        return dimKeys.computeIfAbsent(key, k -> net.minecraft.resources.ResourceKey.create(
                net.minecraft.core.registries.Registries.DIMENSION,
                net.minecraft.resources.ResourceLocation.tryParse(k)));
    }

    /** The last tick measured the whole tick body under the one 2 ms budget (test seam, ms). */
    double lastTickBodyMsForTest() { return lastTickBodyMs; }
    private volatile double lastTickBodyMs;

    /** Advance the test tick clock without a full tick (test seam for the retry sweep). */
    void advanceTickClockForTest(long ticks) { tickCount += ticks; }

    /**
     * Walks started off the server thread (route and direct paths) and still
     * running: the tick hands their recorded cube requests back to the store
     * on the server thread while they run (task 6.4), and drops them when
     * their future completes (the caller applies the rest when it consumes the
     * answer).
     */
    private final Map<QueryEngine.Walk, WorldQueryStore> activeWalks = new java.util.concurrent.ConcurrentHashMap<>();
    /** Run 11: the latest walk started by {@link #startStoreOffThread} (test seam). */
    private volatile QueryEngine.Walk lastStartedWalk;
    /** Test seam (run 11): a clock for walks started off-thread (null = System::nanoTime). */
    private volatile CoarseQuery.Ticker walkClockForTest;

    /** Test seam: the shared fine-read queue. */
    public QueryEngine.FineReadQueue fineQueueForTest() { return fineQueue; }

    /** One dirty/unload event queued from any thread, drained on the tick thread (task 7.2). */
    private record StoreEvent(int kind, String dimKey, int a, int b, int c) {
        static final int BLOCK = 0, CHUNK = 1, UNLOAD = 2;
    }

    /**
     * Dirty and unload requests from any thread (region-engine block breaks,
     * chunk/level events). The live store maps (`built` is insertion-ordered) are
     * touched only on the tick thread, so an event handler off that thread never
     * touches a store: it enqueues here and the tick drains it on the server
     * thread before its drain/rebuild and build slices (design §12c).
     */
    private final java.util.concurrent.ConcurrentLinkedQueue<StoreEvent> storeEvents =
            new java.util.concurrent.ConcurrentLinkedQueue<>();

    private static WorldQueryService instance;

    private final Map<String, WorldQueryStore> stores = new ConcurrentHashMap<>();

    /** Live chunk columns fed by the steppers since the last tick accounting read (lead 17:54Z (b)). */
    private final java.util.concurrent.atomic.AtomicInteger liveColumnsRead = new java.util.concurrent.atomic.AtomicInteger();

    /** Nanoseconds the steppers spent inside loaded-chunk section feeds since the last tick read (lead 22:16Z (a)). */
    private final java.util.concurrent.atomic.AtomicLong liveColumnsReadNs = new java.util.concurrent.atomic.AtomicLong();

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
                instance.columnStores.clear();
            }
            instance = null;
        }
    }

    private static String dimKey(ServerLevel level) {
        return level.dimension().location().toString();
    }

    /**
     * Tick accounting (lead 17:54Z (b)): while a build or a search is active
     * one log line every 5 s — average / max per tick of the worldquery work
     * (the guarded tick's build + requeue, wall time), cubes built since the
     * last line, columns read, pending cubes. Idle ticks log nothing; a
     * window that saw no active tick logs nothing.
     */
    public static final long ACCOUNTING_INTERVAL_NS = 5_000_000_000L;
    private long accWindowStart = System.nanoTime();
    private long accActiveTicks;
    private long accTotalNs;
    private long accMaxNs;
    private int accCubesBuilt;
    private int accColumnsRead;
    // Phase split of the server-thread time in the window (lead 22:16Z (a)):
    // ghost landing/drain (requeueUnknownCubes), build (tickBuild minus live
    // reads), live reads (loaded-chunk section feeds inside the stepper),
    // query answer (the walk, queryStore), and other (the rest of the tick
    // body: the store loop, the counter drain). They add up to the tick time
    // plus the walk time; build excludes live.
    private long accDrainNs;
    private long accBuildNs;
    private long accLiveNs;
    private long accQueryNs;
    private long accWalkNs;
    private long accOtherNs;
    private int accPendingUnknown;
    private int accGhostInFlight;
    // Run 8 §12d.1/§12d.3 (task 8.3): requeue reasons, first builds, shell-
    // priority builds and column read errors/settled-unreadable in the window.
    private final java.util.Map<String, Integer> accCubesRequeued = new java.util.LinkedHashMap<>();
    private int accFirstBuilt;
    private int accPriorityBuilds;
    private int accUnreadable;
    // Run 11 (design §12f.3, §12f.2; tasks 10.5, 10.6): walks expired at the
    // handler deadline (once per walk, evaluated once at the deadline) and
    // fine batches cut by the per-tick budget and carried to the next tick
    // (once per batch per cut, not per cell).
    private int accWalksExpired;
    private int accFineBatchCarry;
    // Guard for the worker-side walk completion record (workers and the tick
    // thread both record into the same 5 s window).
    private final Object accLock = new Object();

    /** One accounting line's numbers; the sink is the logger in production and a test recorder in tests. */
    static final class Accounting {
        long windowStartNs;
        long activeTicks;
        long avgNs;
        long maxNs;
        int cubesBuilt;
        int columnsRead;
        int pending;
        long drainNs;
        long buildNs;
        long liveNs;
        long queryNs;
        long walkNs;
        long otherNs;
        int pendingUnknown;
        int ghostInFlight;
        // Run 8 §12d.3 (task 8.3): requeue by reason, first builds, priority
        // builds, read errors, and settled-unreadable columns.
        java.util.Map<String, Integer> cubesRequeued = new java.util.LinkedHashMap<>();
        int cubesFirstBuilt;
        int priorityBuilds;
        int columnReadErrors;
        int unreadable;
        // Run 11 (design §12f.3, §12f.2; tasks 10.5, 10.6).
        int walksExpired;
        int fineBatchCarry;
    }

    private final java.util.List<Accounting> accountingLog = new java.util.concurrent.CopyOnWriteArrayList<>();

    /** Test seam: accounting lines emitted so far (one per 5 s interval with an active tick). */
    List<Accounting> accountingLines() { return accountingLog; }

    /** Test seam: set the accounting window start (a tick at/after start + interval emits a line). */
    void accWindowStartForTest(long ns) { accWindowStart = ns; }

    /** Test seam: read the accounting window start. */
    long accWindowStartForTest() { return accWindowStart; }

    /**
     * Test seam: the current 5 s window's accumulators (activeTicks, queryNs,
     * walkNs, totalNs), read without flushing. Run 12 §12g.5 (task 11.7): a
     * test checks that the cold warm-up charged none of them.
     */
    long[] accumulatorsForTest() {
        synchronized (accLock) {
            return new long[]{accActiveTicks, accQueryNs, accWalkNs, accTotalNs};
        }
    }

    /**
     * Record one server tick's worldquery work; elapsedNs is the wall time of
     * the tick's build (and requeue). A tick is active only when it built a
     * cube or read a live column: an idle store's microsecond loop is not
     * "active" and must not log every 5 s forever (pending alone is reported
     * in the line, it does not make a tick active).
     */
    void recordTickAccounting(long elapsedNs, int cubesBuiltDelta, int columnsReadDelta, int pending, long nowNs) {
        recordTickAccounting(elapsedNs, cubesBuiltDelta, columnsReadDelta, pending, 0L, elapsedNs, 0L, nowNs);
    }

    /**
     * Record one server tick's worldquery work with its phase split (lead
     * 22:16Z (a)): {@code drainNs} is the ghost landing/drain
     * ({@code requeueUnknownCubes}), {@code buildNs} the whole
     * {@code tickBuild} call and {@code liveNs} the loaded-chunk section feeds
     * inside it (build excludes live in the line); {@code otherNs} is the rest
     * of the tick body ({@code elapsedNs} minus drain and build).
     *
     * <p>Run 13 §12h.2: {@code otherNs} is no longer accepted. The whole tick
     * body is under the one 2 ms budget, so {@code elapsedNs} carries the
     * clock read at the end of the body (after build/fine/hand-back/publish)
     * taken from the same start as the phases; the remainder {@code elapsed -
     * fine - drain - build} is only clock-read noise between the timed
     * segments and stays near zero. A caller that cannot attribute its own
     * body time must not push it into {@code otherNs}.
     */
    void recordTickAccounting(long elapsedNs, int cubesBuiltDelta, int columnsReadDelta, int pending,
                              long drainNs, long buildNs, long liveNs, long nowNs) {
        recordTickAccounting(elapsedNs, cubesBuiltDelta, columnsReadDelta, pending, 0L, drainNs, buildNs, liveNs, nowNs);
    }

    /**
     * Run-7 accounting (design §12c, task 7.3): {@code elapsedNs} is the whole
     * tick body from {@code fineStart}, so {@code fineNs} (the shared fine-read
     * drain time) is inside it and is added to {@code query_ms} (the drained
     * fine-read work only). A tick with {@code fineNs > 0} is active even when
     * it built no cubes. The window identity is drain + build + live + query +
     * other == elapsed with {@code other = elapsed - fine - drain - build ≥ 0}.
     */
    void recordTickAccounting(long elapsedNs, int cubesBuiltDelta, int columnsReadDelta, int pending,
                              long fineNs, long drainNs, long buildNs, long liveNs, long nowNs) {
        long fine = Math.max(0L, fineNs);
        if (cubesBuiltDelta > 0 || columnsReadDelta > 0 || fine > 0) {
            accumulateAccounting(elapsedNs, cubesBuiltDelta, columnsReadDelta);
            accFineBatchCarry = (int) fineQueue.carryCount();
            long d = Math.max(0L, drainNs);
            long b = Math.max(0L, buildNs);
            long live = Math.max(0L, Math.min(liveNs, b));
            accDrainNs += d;
            accBuildNs += b - live;
            accLiveNs += live;
            accQueryNs += fine;
            long other = elapsedNs - fine - d - b;
            if (other > 0) accOtherNs += other;
        }
        flushAccounting(pending, nowNs);
    }

    /**
     * Record one search walk's work on the server thread (the route's bounded
     * walk inside {@code dispatchWorldQuery}): one active event in the same
     * 5 s window, so a query tick that spent 90 ms in the walk shows up in
     * max_ms even when the tick built nothing. Pending is the store's queue
     * depth at the walk (0 when the store is absent). The walk's wall time is
     * the query-answer phase.
     */
    void recordSearchAccounting(long elapsedNs, int pending, long nowNs) {
        recordSearchAccounting(elapsedNs, 0L, pending, nowNs);
    }

    /**
     * The off-thread variant (design §11): {@code elapsedNs} is the caller's
     * server-thread wait (query_ms, inside the tick), {@code walkNs} the
     * worker's walk wall time (walk_ms, outside the per-tick identity — the
     * walk no longer runs on the server thread).
     */
    public void recordSearchAccounting(long elapsedNs, long walkNs, int pending, long nowNs) {
        synchronized (accLock) {
            accumulateAccounting(elapsedNs, 0, 0);
            accFineBatchCarry = (int) fineQueue.carryCount();
            if (elapsedNs > 0) accQueryNs += elapsedNs;
            if (walkNs > 0) accWalkNs += walkNs;
            lastPending = pending;
            flushAccounting(pending, nowNs);
        }
    }

    /**
     * Run 11 (design §12f.3, task 10.6): record one walk's wall time at its
     * worker's completion — exactly once per walk, whether the handler read
     * the Outcome or not. A walk that completed after the handler deadline
     * was already counted in {@code walks_expired}; it is counted in both
     * fields, once each.
     */
    public void recordWalkAccounting(long walkNs) {
        if (walkNs <= 0) return;
        synchronized (accLock) {
            // The worker has no tick clock: it only accumulates into the
            // window. The line flushes on the window boundary through the
            // tick/search accounting (which carries the caller's nowNs), so
            // a row with no active tick yet cannot roll the window early.
            accWalkNs += walkNs;
        }
    }

    /** Last pending value seen by a tick/search accounting flush (reported on a walk-only flush). */
    private volatile int lastPending;

    /**
     * Run 11 (design §12f.3, task 10.6): count one walk that had no Outcome
     * at the handler deadline. Called once per expired walk, at the deadline
     * (expiry is evaluated once, at the deadline).
     */
    public void recordWalkExpired(long nowNs) {
        synchronized (accLock) {
            accWalksExpired++;
            maybeFlush(nowNs);
        }
    }

    /** Flush the window if the interval elapsed (the line is emitted only with active ticks). */
    private void maybeFlush(long nowNs) {
        if (nowNs - accWindowStart >= ACCOUNTING_INTERVAL_NS) flushAccounting(lastPending, nowNs);
    }

    /**
     * Run 11 B2 (task 10.5): the fine-read queue's carry counter for the
     * current window. The counter is cumulative across windows; each tick /
     * accounting event snapshots it into {@code accFineBatchCarry} and the
     * window flush drains it from the queue, so the window reports every cut
     * on its own accounting line.
     */
    private int fineBatchCarryTotal() {
        return accFineBatchCarry;
    }

    private void accumulateAccounting(long elapsedNs, int cubesBuiltDelta, int columnsReadDelta) {
        if (elapsedNs > 0 || cubesBuiltDelta > 0 || columnsReadDelta > 0) {
            accActiveTicks++;
            accTotalNs += elapsedNs;
            if (elapsedNs > accMaxNs) accMaxNs = elapsedNs;
            accCubesBuilt += cubesBuiltDelta;
            accColumnsRead += columnsReadDelta;
        }
    }

    private void flushAccounting(int pending, long nowNs) {
        if (nowNs - accWindowStart >= ACCOUNTING_INTERVAL_NS) {
            if (accActiveTicks > 0) {
                Accounting a = new Accounting();
                a.windowStartNs = accWindowStart;
                a.activeTicks = accActiveTicks;
                a.avgNs = accTotalNs / accActiveTicks;
                a.maxNs = accMaxNs;
                a.cubesBuilt = accCubesBuilt;
                a.columnsRead = accColumnsRead;
                a.pending = pending;
                a.drainNs = accDrainNs;
                a.buildNs = accBuildNs;
                a.liveNs = accLiveNs;
                a.queryNs = accQueryNs;
                a.walkNs = accWalkNs;
                a.otherNs = accOtherNs;
                a.pendingUnknown = pendingUnknownTotal();
                a.ghostInFlight = ghostInFlightTotal();
                a.cubesRequeued = drainRequeueTotals();
                a.cubesFirstBuilt = drainFirstBuiltTotal();
                a.priorityBuilds = drainPriorityBuildTotal();
                a.columnReadErrors = columnReadErrorTotal();
                a.unreadable = unreadableColumnTotal();
                a.walksExpired = accWalksExpired;
                a.fineBatchCarry = fineBatchCarryTotal();
                accountingLog.add(a);
                LOGGER.info("world_query tick accounting: active_ticks={} avg_ms={} max_ms={} drain_ms={} build_ms={} live_ms={} query_ms={} walk_ms={} other_ms={} cubes_built={} columns_read={} pending={} pending_unknown={} ghost_in_flight={} cubes_requeued={} cubes_first_built={} priority_builds={} column_read_errors={} unreadable={} walks_expired={} fine_batch_carry={}",
                        a.activeTicks, a.avgNs / 1_000_000.0, a.maxNs / 1_000_000.0,
                        a.drainNs / 1_000_000.0, a.buildNs / 1_000_000.0, a.liveNs / 1_000_000.0,
                        a.queryNs / 1_000_000.0, a.walkNs / 1_000_000.0, a.otherNs / 1_000_000.0,
                        a.cubesBuilt, a.columnsRead, a.pending, a.pendingUnknown, a.ghostInFlight,
                        a.cubesRequeued, a.cubesFirstBuilt, a.priorityBuilds, a.columnReadErrors, a.unreadable,
                        a.walksExpired, a.fineBatchCarry);
                // Run 12 §12g.4 (task 11.6): the starvation tripwire — one
                // warning line per 5 s window when the build got no time
                // while cubes were queued and the fine drain was cut.
                if (a.buildNs == 0L && a.pending > 0 && a.fineBatchCarry > 0) {
                    LOGGER.warn("world_query tick accounting: BUILD STARVED — build_ms=0.0 with {} pending cube(s) and fine_batch_carry={} query_ms={}",
                            a.pending, a.fineBatchCarry, a.queryNs / 1_000_000.0);
                }
                if (accountingLog.size() > 64) accountingLog.remove(0);
            }
            accWindowStart = nowNs;
            accActiveTicks = 0;
            accTotalNs = 0;
            accMaxNs = 0;
            accCubesBuilt = 0;
            accColumnsRead = 0;
            accDrainNs = 0;
            accBuildNs = 0;
            accLiveNs = 0;
            accQueryNs = 0;
            accWalkNs = 0;
            accOtherNs = 0;
            accWalksExpired = 0;
            // fine_batch_carry drains the queue's cumulative counter once per
            // window flush so each cut is counted in exactly one line.
            fineQueue.drainCarry();
            accFineBatchCarry = 0;
        }
    }

    /** Built cubes parked on an unknown column (stale-unknown or built with unknown columns), all stores. */
    private int pendingUnknownTotal() {
        int n = 0;
        for (WorldQueryStore s : stores.values()) n += s.pendingUnknownCount();
        return n;
    }

    /** Saved-column reads in flight off the server thread, all column stores (requested, not yet completed). */
    private int ghostInFlightTotal() {
        int n = 0;
        for (GhostSource.ColumnStore cs : columnStores.values()) n += cs.inFlightTotal();
        return n;
    }

    /** Ghost reads actually in flight on the IO worker (test seam; the line reports {@link #ghostInFlightTotal}). */
    static int ghostInFlightOf(GhostSource.ColumnStore cs) { return cs.inFlightTotal(); }

    // ── Run 8 §12d.3 accounting totals (task 8.3) ──

    /** Re-queues in this window by reason, summed across stores and drained. */
    private java.util.Map<String, Integer> drainRequeueTotals() {
        java.util.Map<String, Integer> out = new java.util.LinkedHashMap<>();
        for (WorldQueryStore s : stores.values()) {
            for (java.util.Map.Entry<String, Integer> e : s.drainRequeueCounts().entrySet()) {
                out.merge(e.getKey(), e.getValue(), Integer::sum);
            }
        }
        return out;
    }

    private int drainFirstBuiltTotal() {
        int n = 0;
        for (WorldQueryStore s : stores.values()) n += s.drainFirstBuiltCount();
        return n;
    }

    private int drainPriorityBuildTotal() {
        int n = 0;
        for (WorldQueryStore s : stores.values()) n += s.drainPriorityBuildCount();
        return n;
    }

    /** Saved-read errors seen since the last window, all column stores (count of failed reads). */
    private int columnReadErrorTotal() {
        int n = 0;
        for (GhostSource.ColumnStore cs : columnStores.values()) n += cs.drainReadErrorCount();
        return n;
    }

    /** Columns settled UNREADABLE (read cap reached), all column stores, current count. */
    private int unreadableColumnTotal() {
        int n = 0;
        for (GhostSource.ColumnStore cs : columnStores.values()) n += cs.unreadableTotal();
        return n;
    }


    /** Per-dimension ghost column stores (saved-NBT reads, task 3.2). */
    private final Map<String, GhostSource.ColumnStore> columnStores = new ConcurrentHashMap<>();

    /** The ghost column store of a dimension, created lazily from the level's region storage. */
    private GhostSource.ColumnStore columnStore(ServerLevel level) {
        return columnStores.computeIfAbsent(dimKey(level), k -> levelBoundColumnStore(level));
    }

    /** The store for a dimension, creating it with a level-backed builder. */
    private WorldQueryStore store(ServerLevel level) {
        String key = dimKey(level);
        return stores.computeIfAbsent(key, k ->
                newStore(k, ColumnSource.of(level), columnStore(level), () -> level.getServer().getTickCount()));
    }

    /**
     * The one place a store and its builder are wired: the production
     * columnsFor + stepperFor over {@code columnsOf(view)} (a LazyCubeChunks:
     * one memoised chunkNow per column per slice), with the service's live
     * column sinks. Package-private so the wiring test drives the same factory
     * (and a mutant nulling a sink here turns it red).
     */
    WorldQueryStore newStore(String key, ColumnSource view, GhostSource.ColumnStore colStore,
                             WorldQueryStore.Clock clock) {
        return newStore(key, columnsOf(view), colStore, clock);
    }

    /**
     * As above over a per-cube {@link LoadedColumns} view: the seam a unit
     * test uses to drive the production store + stepper + accounting sinks
     * with a loaded column that has no Minecraft {@code LevelChunk}.
     */
    WorldQueryStore newStore(String key, LoadedColumns columns, GhostSource.ColumnStore colStore,
                             WorldQueryStore.Clock clock) {
        WorldQueryStore store = new WorldQueryStore(key,
                WorldQueryService.columnsFor(columns),
                WorldQueryService.stepperFor(columns, colStore, null, liveColumnsReadSink(), liveColumnsReadNsSink()),
                clock);
        // Run 9 §12e.3 (task 9.4): the store consults the column store to skip
        // re-requesting a built cube whose unknown columns have a read in
        // flight or a retry due.
        store.setReadState(colStore);
        return store;
    }

    /**
     * The production live-column sink a store's stepper reports a loaded
     * chunk column read to: the service's live read counter that the tick's
     * accounting line drains into {@code columns_read}.
     */
    java.util.function.IntConsumer liveColumnsReadSink() { return liveColumnsRead::addAndGet; }

    /**
     * The production live-read time sink: nanoseconds the stepper spent inside
     * loaded-chunk section feeds since the last tick, drained into the tick
     * accounting line's {@code live_ms}.
     */
    java.util.function.LongConsumer liveColumnsReadNsSink() { return liveColumnsReadNs::addAndGet; }

    /**
     * The sink the stepper a store was built with reports live columns to
     * (null when the stepper was built without one, as the ghost-load tests
     * do). Package-private so the wiring test reaches the sink the production
     * store factory passed in, and a mutant nulling that argument turns the
     * sink test red.
     */
    static java.util.function.IntConsumer sinkOf(WorldQueryStore store) {
        WorldQueryStore.ResumableBuilder st = store.stepperForTest();
        if (st instanceof SinkAware) return ((SinkAware) st).sink();
        return null;
    }

    /** A stepper that knows the live-column sink it was built with. */
    interface SinkAware {
        java.util.function.IntConsumer sink();
    }

    /**
     * The already-loaded view of a level the world query reads through. The
     * build and the query use only the in-memory view of the chunks that are
     * already loaded — {@code ServerChunkCache.getChunkNow} (null = not
     * loaded) and {@code ServerLevel.hasChunk} (false = not loaded) — and
     * never a loading chunk getter: a chunk outside the loaded area is recorded
     * unloaded, not paged in from disk or generated on the server thread.
     */
    interface LoadedLevel {
        /** Whether the chunk column (cx, cz) is already loaded (never loads it). */
        boolean isChunkLoaded(int chunkX, int chunkZ);

        /** Whether the block at (x, y, z) is air; an unloaded column reads as air. */
        boolean isAirAt(int x, int y, int z);

        /** The dimension's minimum section index. */
        int minSection();
    }

    /**
     * The already-loaded view of the 4×4 chunk columns of one 64³ cube. A
     * column that is not loaded reads as not loaded; its sections are never
     * obtained by a loading chunk getter.
     */
    /**
     * The already-loaded chunk view a build reads its columns through: only
     * {@code ServerChunkCache.getChunkNow} (null = not loaded) and the
     * dimension's minimum section. There is no loading getter here either.
     */
    interface ColumnSource {
        /** The chunk column (chunkX, chunkZ) if it is already loaded, else null (never loads it). */
        LevelChunk chunkNow(int chunkX, int chunkZ);

        /** The dimension's minimum section index. */
        int minSection();

        /** The view of a {@link ServerLevel} (already-loaded chunks only). */
        static ColumnSource of(ServerLevel level) {
            return new ColumnSource() {
                @Override public LevelChunk chunkNow(int chunkX, int chunkZ) {
                    return level.getChunkSource().getChunkNow(chunkX, chunkZ);
                }
                @Override public int minSection() { return level.getMinSection(); }
            };
        }
    }

    interface LoadedChunks {
        boolean columnLoaded(int col, int row);

        /** The section at (col, row, sectionIndex), or null when not available. */
        LevelChunkSection section(int col, int row, int sectionIndex);

        int minSection();

        /**
         * The parsed section data the builder consumes: by default the
         * {@link #section(int, int, int)} parsed through {@link
         * #sectionData(LevelChunkSection)}; null when the section is absent or
         * empty (only air). A unit-test view may override this to supply data
         * directly (the JUnit VM cannot build a Minecraft block state).
         */
        default SectionData sectionData(int col, int row, int sectionIndex) {
            LevelChunkSection s = section(col, row, sectionIndex);
            if (s == null || s.hasOnlyAir()) return null;
            return WorldQueryService.sectionData(s);
        }
    }

    /**
     * Builds a cube from the already-loaded chunk view: a {@link
     * WorldQueryStore.CubeBuilder} that obtains the cube's {@link LoadedChunks}
     * and fills it ({@link #fillCube(LoadedChunks, CoarseCube)}).
     */
    @FunctionalInterface
    interface LoadedColumns {
        LoadedChunks forCube(int cx, int cy, int cz);
    }

    /**
     * The already-loaded view of a level the query reads through. The build
     * and the query use only the in-memory view — {@code getChunkNow} (a null
     * result means the chunk is not loaded) and {@code hasChunk} (a false
     * means not loaded) — and never a loading chunk getter: a chunk outside
     * the loaded area is recorded unloaded, not paged in from disk or generated
     * on the server thread.
     */
    static LoadedLevel viewOf(ServerLevel level) {
        int minSection = level.getMinSection();
        return new LoadedLevel() {
            @Override
            public boolean isChunkLoaded(int chunkX, int chunkZ) {
                return level.hasChunk(chunkX, chunkZ);
            }

            @Override
            public boolean isAirAt(int x, int y, int z) {
                if (!level.hasChunk(x >> 4, z >> 4)) return true;
                return level.getBlockState(new BlockPos(x, y, z)).isAir();
            }

            @Override
            public int minSection() { return minSection; }
        };
    }

    /** The already-loaded view of the chunks of one cube's 4×4 columns. */
    static final class CubeChunks implements LoadedChunks {
        private final LevelChunk[][] chunks = new LevelChunk[4][4];
        private final int minSection;

        CubeChunks(ServerLevel level, int cx, int cy, int cz) {
            this.minSection = level.getMinSection();
            int baseChunkX = cx * 4, baseChunkZ = cz * 4;
            for (int col = 0; col < 4; col++) {
                for (int row = 0; row < 4; row++) {
                    chunks[col][row] = level.getChunkSource().getChunkNow(baseChunkX + col, baseChunkZ + row);
                }
            }
        }

        /** For tests and a view not backed by a level: an explicit 4×4 column table. */
        CubeChunks(LevelChunk[][] chunks, int minSection) {
            this.minSection = minSection;
            for (int col = 0; col < 4; col++) {
                for (int row = 0; row < 4; row++) this.chunks[col][row] = chunks[col][row];
            }
        }

        /** The same over a {@link ColumnSource} (already-loaded lookup only). */
        CubeChunks(ColumnSource view, int cx, int cy, int cz) {
            this.minSection = view.minSection();
            int baseChunkX = cx * 4, baseChunkZ = cz * 4;
            for (int col = 0; col < 4; col++) {
                for (int row = 0; row < 4; row++) {
                    chunks[col][row] = view.chunkNow(baseChunkX + col, baseChunkZ + row);
                }
            }
        }

        @Override
        public boolean columnLoaded(int col, int row) { return chunks[col][row] != null; }

        @Override
        public LevelChunkSection section(int col, int row, int sectionIndex) {
            LevelChunk chunk = chunks[col][row];
            if (chunk == null || sectionIndex < 0 || sectionIndex >= chunk.getSectionsCount()) return null;
            return chunk.getSection(sectionIndex);
        }

        @Override
        public int minSection() { return minSection; }
    }

    /** The per-cube already-loaded chunk view of {@code level}: the builder the store consumes. */
    static WorldQueryStore.CubeBuilder columnsFor(ServerLevel level) {
        return columnsFor(ColumnSource.of(level));
    }

    /** The same builder over a {@link ColumnSource} (already-loaded view only): the tests' seam. */
    static WorldQueryStore.CubeBuilder columnsFor(ColumnSource view) {
        return columnsFor(columnsOf(view));
    }

    /** The same builder over a per-cube {@link LoadedColumns} view: the tests' seam. */
    static WorldQueryStore.CubeBuilder columnsFor(LoadedColumns columns) {
        return cube -> fillCube(columns.forCube(cube.cx(), cube.cy(), cube.cz()), cube);
    }

    /**
     * A {@link ColumnSource} read as the per-cube {@link LoadedColumns} view
     * the builder takes and the production stepper runs over: each column is
     * looked up lazily, the first time one of its slots is fed, through the
     * already-loaded getter {@code chunkNow} only — at most one lookup per
     * column per slice (up to 16 for a full cube), never per section slot.
     */
    static LoadedColumns columnsOf(ColumnSource view) {
        return (cx, cy, cz) -> new LazyCubeChunks(view, cx, cz);
    }

    /**
     * A cube's already-loaded view over a {@link ColumnSource}: each column is
     * looked up the first time a slot of that column is fed ({@link
     * #chunkNow} only, never a loading getter), so a slice cut off mid-cube
     * costs one lookup per column it reached, not sixteen up front.
     */
    static final class LazyCubeChunks implements LoadedChunks {
        private final ColumnSource source;
        private final int baseChunkX, baseChunkZ;
        private final LevelChunk[][] chunks = new LevelChunk[4][4];
        private final boolean[][] looked = new boolean[4][4];

        LazyCubeChunks(ColumnSource source, int cubeCx, int cubeCz) {
            this.source = source;
            this.baseChunkX = cubeCx * 4;
            this.baseChunkZ = cubeCz * 4;
        }

        private LevelChunk chunk(int col, int row) {
            if (!looked[col][row]) {
                looked[col][row] = true;
                chunks[col][row] = source.chunkNow(baseChunkX + col, baseChunkZ + row);
            }
            return chunks[col][row];
        }

        @Override public boolean columnLoaded(int col, int row) { return chunk(col, row) != null; }

        @Override public LevelChunkSection section(int col, int row, int sectionIndex) {
            LevelChunk chunk = chunk(col, row);
            if (chunk == null || sectionIndex < 0 || sectionIndex >= chunk.getSectionsCount()) return null;
            return chunk.getSection(sectionIndex);
        }

        @Override public int minSection() { return source.minSection(); }
    }

    /**
     * The resumable form of {@link #columnsFor(ServerLevel)} (task 3.3): the
     * store hands it the tick budget and the cube is fed one 16³ section per
     * step until the budget runs out; it returns false (not whole yet) and the
     * store continues next tick. The cube stays pending until the last section.
     */
    static WorldQueryStore.ResumableBuilder stepperFor(ServerLevel level) {
        return stepperFor(level, levelBoundColumnStore(level));
    }

    /** The ghost column store of a level (not yet in the service's per-dimension map). */
    static GhostSource.ColumnStore levelBoundColumnStore(ServerLevel level) {
        return new GhostSource.ColumnStore(GhostSource.regionReader(level), SavedSections::parse);
    }

    /**
     * The resumable builder a store is created with: the same as
     * {@link #stepperFor(ServerLevel)}, but each unloaded chunk column whose
     * saved data is ghost-ready is fed from that saved data
     * ({@link #feedGhostColumn}), and each column whose saved data is not
     * ready marks the cube unknown (pending) and asks the column store to read
     * its saved data off the server thread. {@code colStore.tick()} re-queues
     * the cubes that hold an unknown column when a saved read lands.
     */
    static WorldQueryStore.ResumableBuilder stepperFor(ServerLevel level, GhostSource.ColumnStore colStore) {
        return stepperFor(ColumnSource.of(level), colStore);
    }

    /** The resumable ghost stepper over a {@link ColumnSource} (already-loaded view only). */
    static WorldQueryStore.ResumableBuilder stepperFor(ColumnSource level, GhostSource.ColumnStore colStore) {
        return stepperFor(level, colStore, null);
    }

    /**
     * The resumable ghost stepper with a timing seam ({@code ticker} null =
     * {@code System::nanoTime}). The budget is checked before every 16³
     * section, not only before every chunk column (a loaded 16³ section reads
     * 4096 palette entries through the synchronised container getter, so one
     * column of four sections can take several ms — longer than the 2 ms/tick
     * budget on its own). The first section of a cube is always fed so a cube
     * always makes progress; the cursor is per cube instance and a restarted
     * cube starts from column 0.
     */
    static WorldQueryStore.ResumableBuilder stepperFor(ColumnSource level, GhostSource.ColumnStore colStore,
                                                        CoarseQuery.Ticker ticker) {
        return stepperFor(level, colStore, ticker, null);
    }

    /**
     * As above, reporting live chunk columns read: {@code onColumnsRead} is
     * told how many columns were read from the loaded view in each step (one
     * per column whose section slot 0 from a loaded chunk was fed; a column
     * split over two ticks is counted once, at its slot 0). Production passes
     * the store's tick accounting sink; tests pass null.
     */
    static WorldQueryStore.ResumableBuilder stepperFor(ColumnSource level, GhostSource.ColumnStore colStore,
                                                        CoarseQuery.Ticker ticker,
                                                        java.util.function.IntConsumer onColumnsRead) {
        return stepperFor(level, colStore, ticker, onColumnsRead, null);
    }

    /**
     * As above, also reporting the nanoseconds spent in loaded-chunk section
     * feeds ({@code onLiveNs}, one value per step, summed over the step's
     * live slots): the tick accounting line's {@code live_ms} (lead 22:16Z (a)).
     */
    static WorldQueryStore.ResumableBuilder stepperFor(ColumnSource level, GhostSource.ColumnStore colStore,
                                                        CoarseQuery.Ticker ticker,
                                                        java.util.function.IntConsumer onColumnsRead,
                                                        java.util.function.LongConsumer onLiveNs) {
        final CoarseQuery.Ticker clock = ticker != null ? ticker : System::nanoTime;
        return new Stepper(level, null, colStore, clock, onColumnsRead, onLiveNs);
    }

    /**
     * As above over a per-cube {@link LoadedColumns} view instead of a
     * {@link ColumnSource}: the seam a unit test uses to drive a loaded column
     * without a Minecraft {@code LevelChunk} (the JUnit VM cannot bootstrap
     * {@code Blocks}). The stepper reads the cube's already-loaded sections
     * through {@link LoadedChunks} ({@link #feedOneSectionSlot(LoadedChunks,
     * CoarseCube, int, int, ColumnStore)}).
     */
    static WorldQueryStore.ResumableBuilder stepperFor(LoadedColumns columns, GhostSource.ColumnStore colStore,
                                                        CoarseQuery.Ticker ticker,
                                                        java.util.function.IntConsumer onColumnsRead,
                                                        java.util.function.LongConsumer onLiveNs) {
        if (columns == null) throw new IllegalArgumentException("columns");
        final CoarseQuery.Ticker clock = ticker != null ? ticker : System::nanoTime;
        return new Stepper(null, columns, colStore, clock, onColumnsRead, onLiveNs);
    }

    /**
     * The production stepper: feeds section slots under the tick budget, knows
     * its live-column sinks. Production builds it over a {@link LoadedColumns}
     * view — {@code columnsOf(ColumnSource)} gives a {@link LazyCubeChunks},
     * one memoised {@code chunkNow} per column per slice — or a unit test
     * supplies its own loaded view with no {@code LevelChunk}. Built directly
     * over a {@link ColumnSource} ({@code stepperFor(ColumnSource)}, the
     * ghost-load test seam) it looks a column up per section slot instead.
     */
    private static final class Stepper implements WorldQueryStore.ResumableBuilder, SinkAware {
        private final ColumnSource level;
        private final LoadedColumns columns;
        private final GhostSource.ColumnStore colStore;
        private final CoarseQuery.Ticker clock;
        private final java.util.function.IntConsumer onColumnsRead;
        private final java.util.function.LongConsumer onLiveNs;

        Stepper(ColumnSource level, LoadedColumns columns, GhostSource.ColumnStore colStore,
                CoarseQuery.Ticker clock,
                java.util.function.IntConsumer onColumnsRead, java.util.function.LongConsumer onLiveNs) {
            if ((level == null) == (columns == null)) throw new IllegalArgumentException("exactly one of level/columns");
            this.level = level;
            this.columns = columns;
            this.colStore = colStore;
            this.clock = clock;
            this.onColumnsRead = onColumnsRead;
            this.onLiveNs = onLiveNs;
        }

        @Override public java.util.function.IntConsumer sink() { return onColumnsRead; }

            // Per-cube slice cursors, keyed by the cube instance: a restarted
            // cube is a fresh instance and must start from column 0. Keyed by
            // position a restart would resume at the old cursor and never feed
            // the columns before it (reviewer note: in-progress restart).
            // The cursor value is the next 16³ section slot: column*4 + sy
            // (64 slots per cube), so a column can be suspended between its
            // sections by the budget.
            private final java.util.Map<CoarseCube, Integer> cursor =
                    java.util.Collections.synchronizedMap(new java.util.IdentityHashMap<>());

            @Override
            public void restart(CoarseCube cube) {
                cursor.remove(cube);
            }

            @Override
            public boolean step(CoarseCube cube, long budgetNs) {
                long start = clock.nanoTime();
                int next = cursor.getOrDefault(cube, 0);
                if (next >= 64) next = 0;
                // Production steppers are built over a LoadedColumns view
                // (columnsOf(ColumnSource) returns a LazyCubeChunks, which
                // memoises chunkNow once per column per slice); the
                // LoadedChunks view is fetched once per slice. The direct
                // ColumnSource branch is the test seam stepperFor(ColumnSource)
                // and looks a column up per section slot (up to 64 per cube).
                LoadedChunks view = columns != null
                        ? columns.forCube(cube.cx(), cube.cy(), cube.cz())
                        : null;
                int columnsRead = 0;
                long liveNs = 0;
                while (next < 64) {
                    if (next > 0 && clock.nanoTime() - start >= budgetNs) {
                        cursor.put(cube, next);
                        if (columnsRead > 0 && onColumnsRead != null) onColumnsRead.accept(columnsRead);
                        if (liveNs > 0 && onLiveNs != null) onLiveNs.accept(liveNs);
                        return false;
                    }
                    long slotStart = clock.nanoTime();
                    boolean live = view != null
                            ? feedOneSectionSlot(view, cube, next >> 2, next & 3, colStore)
                            : feedOneSectionSlot(level, cube, next >> 2, next & 3, colStore);
                    if (live) {
                        liveNs += clock.nanoTime() - slotStart;
                        if ((next & 3) == 0) columnsRead++;
                    }
                    next++;
                }
                cursor.remove(cube);
                if (columnsRead > 0 && onColumnsRead != null) onColumnsRead.accept(columnsRead);
                if (liveNs > 0 && onLiveNs != null) onLiveNs.accept(liveNs);
                return true;
            }
    }

    /**
     * Feed section slot {@code sy} (0..3) of chunk column {@code index}
     * (col*4 + row) of {@code cube} from the already-loaded view, the ghost
     * and unknown rules of task 3.2. One slot is one 16³ section; the ghost /
     * unknown decision for the column is taken at slot 0 and re-read per slot
     * only for its one section, so a column can be suspended between sections
     * when the tick budget runs out.
     */
    /** Returns true when the slot was fed from a loaded chunk (the live view); false for ghost/pending/absent. */
    static boolean feedOneSectionSlot(ColumnSource level, CoarseCube cube, int index, int sy,
                                      GhostSource.ColumnStore colStore) {
        int col = index >> 2, row = index & 3;
        int chunkX = cube.cx() * 4 + col, chunkZ = cube.cz() * 4 + row;
        int wx0 = chunkX * 16;
        int wz0 = chunkZ * 16;
        int cubeY0 = cube.cy() * ShellGeometry.CUBE;
        int wy0 = cubeY0 + sy * 16;
        LevelChunk chunk = level.chunkNow(chunkX, chunkZ);
        if (chunk != null) {
            feedLiveSection(cube, wx0, wy0, wz0, sy, cube.cy(), chunk, level.minSection());
            return true;
        }
        return feedGhostOrUnknownSlot(cube, col, row, sy, chunkX, chunkZ, wx0, wy0, wz0, colStore);
    }

    /** The unloaded-column half of a section slot: ghost feed, pending, or never-generated. */
    private static boolean feedGhostOrUnknownSlot(CoarseCube cube, int col, int row, int sy,
                                                  int chunkX, int chunkZ, int wx0, int wy0, int wz0,
                                                  GhostSource.ColumnStore colStore) {
        if (colStore == null) {
            cube.feedSection(wx0, wy0, wz0, null, null, false);
            return false;
        }
        GhostSource.State st = colStore.state(chunkX, chunkZ);
        if (st.status() == GhostSource.Status.READY) {
            // Run 11: the column's read landed while this cube's build was
            // mid-column (an earlier slot of THIS pass saw PENDING and marked
            // the column unknown). This slot's section is not the slot 0 that
            // was skipped, so leave the column unknown: the cube stays pending
            // and is rebuilt whole from the now-READY column (a ghost feed here
            // would clear the unknown flag with the saved data's bits missing).
            // A slot 0 (sy == 0) of a column left unknown by an earlier pass IS
            // fed whole here: the stepper is restarting the column from its
            // first section.
            if (sy > 0 && cube.columnUnknown(row * CoarseCube.COLUMNS + col)) return false;
            SavedSections.ParsedSection ps = null;
            if (st.sections() != null) {
                for (SavedSections.ParsedSection s : st.sections()) {
                    if (s != null && s.y() == (wy0 >> 4)) { ps = s; break; }
                }
            }
            if (ps == null) {
                cube.feedGhostSection(wx0, wy0, wz0, null, null);
            } else {
                cube.feedGhostSection(wx0, wy0, wz0, ps.labels(), ps.codes());
            }
            return false;
        }
        if (st.status() == GhostSource.Status.PENDING) {
            colStore.request(chunkX, chunkZ, cube.targets());
            cube.markUnknownColumn(row * CoarseCube.COLUMNS + col, wx0, wz0); // ci = colZ * 4 + colX (B1)
            return false;
        }
        if (st.status() == GhostSource.Status.ABSENT) {
            cube.markNeverGenerated(row * CoarseCube.COLUMNS + col, wx0, wz0);
            return false;
        }
        if (st.status() == GhostSource.Status.UNREADABLE) {
            // Settled after MAX_COLUMN_READ_ATTEMPTS: finished, counted unreadable,
            // never re-requested; the shell can finish and answer with the count.
            cube.markUnreadableColumn(row * CoarseCube.COLUMNS + col, wx0, wz0);
            return false;
        }
        cube.markUnknownColumn(row * CoarseCube.COLUMNS + col, wx0, wz0);
        return false;
    }

    /**
     * As above over the cube's already-loaded section view ({@link
     * LoadedChunks}): a column the view reports loaded is fed from its
     * section ({@link #feedLiveSection}) and counts as a live read, whether or
     * not a Minecraft {@code LevelChunk} stands behind it.
     */
    static boolean feedOneSectionSlot(LoadedChunks view, CoarseCube cube, int index, int sy,
                                      GhostSource.ColumnStore colStore) {
        int col = index >> 2, row = index & 3;
        int chunkX = cube.cx() * 4 + col, chunkZ = cube.cz() * 4 + row;
        int wx0 = chunkX * 16;
        int wz0 = chunkZ * 16;
        int cubeY0 = cube.cy() * ShellGeometry.CUBE;
        int wy0 = cubeY0 + sy * 16;
        if (view.columnLoaded(col, row)) {
            feedLiveSection(cube, wx0, wy0, wz0, sy, cube.cy(), view, col, row, view.minSection());
            return true;
        }
        return feedGhostOrUnknownSlot(cube, col, row, sy, chunkX, chunkZ, wx0, wy0, wz0, colStore);
    }

    /** Feed section {@code sy} of one loaded chunk column from the live chunk. */
    static void feedLiveSection(CoarseCube cube, int wx0, int wy0, int wz0, int sy, int cubeCy,
                                LevelChunk chunk, int minSection) {
        int sectionIndex = (wy0 >> 4) - minSection;
        LevelChunkSection section = (sectionIndex < 0 || sectionIndex >= chunk.getSectionsCount())
                ? null : chunk.getSection(sectionIndex);
        feedLiveSection(cube, wx0, wy0, wz0, sy, section);
    }

    /**
     * As above from a cube's {@link LoadedChunks} view: the section's parsed
     * data is looked up through {@link LoadedChunks#sectionData(int, int,
     * int)} (a view may supply it directly — a unit test has no Minecraft
     * block registry — or parse a {@code LevelChunkSection} via {@link
     * #sectionData(LevelChunkSection)}).
     */
    static void feedLiveSection(CoarseCube cube, int wx0, int wy0, int wz0, int sy, int cubeCy,
                                LoadedChunks view, int col, int row, int minSection) {
        SectionData sd = view.sectionData(col, row, (wy0 >> 4) - minSection);
        if (sd == null || sd.nonAir == 0) {
            cube.feedSection(wx0, wy0, wz0, null, null, true);
            return;
        }
        cube.feedSection(wx0, wy0, wz0, sd.labels, sd.codes, true);
    }

    private static void feedLiveSection(CoarseCube cube, int wx0, int wy0, int wz0, int sy,
                                        LevelChunkSection section) {
        if (section == null || section.hasOnlyAir()) {
            cube.feedSection(wx0, wy0, wz0, null, null, true);
            return;
        }
        SectionData sd = sectionData(section);
        if (sd.nonAir == 0) {
            cube.feedSection(wx0, wy0, wz0, null, null, true);
            return;
        }
        cube.feedSection(wx0, wy0, wz0, sd.labels, sd.codes, true);
    }

    /**
     * Feed chunk column {@code index} (col*4+row) of {@code cube} from the
     * already-loaded view, the ghost and unknown rules of task 3.2, or the old
     * plain unloaded behaviour when {@code colStore} is null:
     * <ul>
     *   <li>loaded: the live sections ({@link #feedOneSection(ServerLevel, CoarseCube, int)});</li>
     *   <li>not loaded, saved data ghost-ready: {@link SavedSections} was parsed
     *       off the server thread when the read landed; its sections are fed as
     *       ghost bits (hint only, the fine probe confirms by a live read);</li>
     *   <li>not loaded, never generated or not read yet: the column is marked
     *       unknown (the cube stays pending for it) and the read is requested;
     *       nothing is created for it.</li>
     * </ul>
     */
    static void feedOneSection(ServerLevel level, CoarseCube cube, int index, GhostSource.ColumnStore colStore) {
        feedOneSection(ColumnSource.of(level), cube, index, colStore);
    }

    /**
     * Feed chunk column {@code index} (col*4+row) of {@code cube} from the
     * already-loaded view, the ghost and unknown rules of task 3.2, or the old
     * plain unloaded behaviour when {@code colStore} is null.
     */
    static void feedOneSection(ColumnSource level, CoarseCube cube, int index, GhostSource.ColumnStore colStore) {
        if (colStore == null) { feedOneSection(level, cube, index); return; }
        for (int sy = 0; sy < 4; sy++) feedOneSectionSlot(level, cube, index, sy, colStore);
    }

    /**
     * The production ghost decision for one chunk column: a ghost-ready
     * column's saved sections become coarse hint bits; an unknown column is
     * requested once and stays unknown (the cube is pending for it); nothing
     * is loaded or created. Shared by {@link #feedOneSection} and the tests so
     * the real decision code is what gets driven.
     */
    static void feedUnloadedColumn(GhostSource.ColumnStore colStore, CoarseCube cube,
                                   int chunkX, int chunkZ, int col, int row, int wx0, int cubeY0, int wz0) {
        GhostSource.State st = colStore.state(chunkX, chunkZ);
        if (st.status() == GhostSource.Status.READY) {
            feedGhostColumn(cube, wx0, cubeY0, wz0, st.sections());
            return;
        }
        if (st.status() == GhostSource.Status.PENDING) {
            colStore.request(chunkX, chunkZ, cube.targets());
            // PENDING: the read is open (a rebuild can still resolve it).
            cube.markUnknownColumn(row * CoarseCube.COLUMNS + col, wx0, wz0); // ci = colZ * 4 + colX (B1)
            return;
        }
        if (st.status() == GhostSource.Status.ABSENT) {
            // ABSENT: never generated, finished-and-empty (settled, not pending),
            // counted per shell as never_generated; nothing is created for it.
            cube.markNeverGenerated(row * CoarseCube.COLUMNS + col, wx0, wz0);
            return;
        }
        if (st.status() == GhostSource.Status.UNREADABLE) {
            // Settled after MAX_COLUMN_READ_ATTEMPTS: finished, counted per shell
            // as unreadable, never re-requested; nothing is created for it.
            cube.markUnreadableColumn(row * CoarseCube.COLUMNS + col, wx0, wz0);
            return;
        }
        // A read still open (or not yet requested) is unknown: the cube stays
        // pending for it and the read is re-issued by the tick sweep.
        cube.markUnknownColumn(row * CoarseCube.COLUMNS + col, wx0, wz0);
    }

    /** Feed the 4 sections of one chunk column from the loaded chunk (no loading getter). */
    static void feedLiveColumn(CoarseCube cube, int wx0, int cubeY0, int wz0, LevelChunk chunk, int minSection) {
        for (int sy = 0; sy < 4; sy++) {
            int wy0 = cubeY0 + sy * 16;
            int sectionIndex = (wy0 >> 4) - minSection;
            LevelChunkSection section = (sectionIndex < 0 || sectionIndex >= chunk.getSectionsCount())
                    ? null : chunk.getSection(sectionIndex);
            if (section == null || section.hasOnlyAir()) {
                cube.feedSection(wx0, wy0, wz0, null, null, true);
                continue;
            }
            SectionData sd = sectionData(section);
            if (sd.nonAir == 0) {
                cube.feedSection(wx0, wy0, wz0, null, null, true);
                continue;
            }
            cube.feedSection(wx0, wy0, wz0, sd.labels, sd.codes, true);
        }
    }

    /**
     * Feed the 4 sections of one unloaded chunk column from its parsed saved
     * NBT ({@link SavedSections}). A section without a target is fed as an
     * empty ghost section (the column is still counted ghost / unloaded).
     */
    static void feedGhostColumn(CoarseCube cube, int wx0, int cubeY0, int wz0, SavedSections.ParsedSection[] sections) {
        for (int sy = 0; sy < 4; sy++) {
            int wy0 = cubeY0 + sy * 16;
            SavedSections.ParsedSection ps = null;
            if (sections != null) {
                for (SavedSections.ParsedSection s : sections) {
                    if (s != null && s.y() == (wy0 >> 4)) { ps = s; break; }
                }
            }
            if (ps == null) {
                cube.feedGhostSection(wx0, wy0, wz0, null, null);
            } else {
                cube.feedGhostSection(wx0, wy0, wz0, ps.labels(), ps.codes());
            }
        }
    }

    /**
     * The {@code index}-th of the cube's 16 chunk columns (col*4+row), plain
     * loaded/unloaded feed (no ghost load): an unloaded column is fed as not
     * loaded (unknown, counted unloaded only).
     */
    static void feedOneSection(ServerLevel level, CoarseCube cube, int index) {
        feedOneSection(ColumnSource.of(level), cube, index);
    }

    /** The plain loaded/unloaded feed (no ghost load): an unloaded column counts unloaded only. */
    static void feedOneSection(ColumnSource level, CoarseCube cube, int index) {
        int col = index >> 2, row = index & 3;
        int cubeY0 = cube.cy() * ShellGeometry.CUBE;
        int chunkX = cube.cx() * 4 + col, chunkZ = cube.cz() * 4 + row;
        int wx0 = chunkX * 16;
        int wz0 = chunkZ * 16;
        LevelChunk chunk = level.chunkNow(chunkX, chunkZ);
        if (chunk == null) {
            for (int sy = 0; sy < 4; sy++) {
                cube.feedSection(wx0, cubeY0 + sy * 16, wz0, null, null, false);
            }
            return;
        }
        feedLiveColumn(cube, wx0, cubeY0, wz0, chunk, level.minSection());
    }

    /**
     * Tick hook: drain the build queues under the per-tick budget. Called from
     * {@code AIPlayerMod.onServerTick} on the server thread.
     */
    public void tick(MinecraftServer server) {
        // A world-query bug must never take down the server tick (2.8 crash):
        // guard the whole tick and log the failure instead of throwing out of
        // onServerTick.
        try {
            tickUnguarded(server);
        } catch (RuntimeException ex) {
            LOGGER.error("world query tick failed (guarded)", ex);
        }
    }

    private void tickUnguarded(MinecraftServer server) {
        warmupIfNeeded(server);
        tickUnguarded(key -> server.getLevel(key) != null);
    }

    /**
     * Run 12 §12g.5 (task 11.7): one throwaway cube build on the first tick
     * with a level, so the first real build does not pay the cold-JIT stall
     * (run 11 measured ~430 ms on the first {@code tickBuildNanos}). Runs once
     * per server start; its time is logged as {@code warmup_ms} and counted in
     * no query's {@code walk_ms}/{@code query_ms}. The store is scratch — it
     * is never registered and never served by the route.
     */
    private void warmupIfNeeded(MinecraftServer server) {
        if (warmupDone) return;
        ServerLevel level = server.overworld();
        if (level == null) return;
        warmupIfNeeded(ColumnSource.of(level), () -> server.getTickCount());
    }

    /** The once-guard of the warm-up (run 12 §12g.5); package-private seam for the tests. */
    void warmupIfNeeded(ColumnSource view, java.util.function.LongSupplier tickClock) {
        if (warmupDone) return;
        warmupDone = true;
        warmupOnce(view, tickClock);
    }

    /**
     * The one throwaway warm-up build (run 12 §12g.5): builds one scratch cube
     * through the production {@code tickBuildNanos} path, logs its measured
     * time as {@code warmup_ms}, and returns that time in nanoseconds. Its
     * scratch store is never registered with the service, so its time lands in
     * no query's {@code walk_ms}/{@code query_ms}. Package-private seam so the
     * tests drive it without a {@code ServerLevel}.
     */
    long warmupOnce(ColumnSource view, java.util.function.LongSupplier tickClock) {
        long w0 = System.nanoTime();
        try {
            GhostSource.ColumnStore scratchCols = new GhostSource.ColumnStore(
                    (cx, cz) -> java.util.concurrent.CompletableFuture.completedFuture(java.util.Optional.empty()),
                    (tag, targets) -> new SavedSections.ParsedSection[0]);
            WorldQueryStore scratch = newStore("warmup", view, scratchCols, () -> tickClock.getAsLong());
            Map<WorldQueryStore.Key, String[]> req = new java.util.LinkedHashMap<>();
            req.put(new WorldQueryStore.Key("warmup", 0, 0, 0), new String[]{"minecraft:stone"});
            scratch.applyQueueRequests(req);
            scratch.tickBuildNanos((long) (TICK_BUDGET_MS * 1_000_000.0));
        } catch (RuntimeException ex) {
            LOGGER.warn("world query warm-up failed (ignored)", ex);
        }
        long ns = System.nanoTime() - w0;
        LOGGER.info("world query warmup_ms={}", ns / 1_000_000.0);
        return ns;
    }

    /** Set true once the one throwaway warm-up build ran (run 12 §12g.5). */
    private volatile boolean warmupDone;

    /**
     * The body of the tick hook: every store drained under the per-tick budget
     * when the server has its dimension ({@code hasLevel} answers whether the
     * dimension lookup found a level). Package-private so the tests drive the
     * exact production accounting wiring ({@link #recordTickAccounting} at the
     * end of the tick) without a {@code MinecraftServer}/{@code ServerLevel}.
     */
    public void tickUnguarded(java.util.function.Predicate<net.minecraft.resources.ResourceKey<net.minecraft.world.level.Level>> hasLevel) {
        tickCount++;
        // The shared fine-read queue (design §12b) is drained on the tick for
        // every store and every query together under ONE shared per-tick
        // budget: a fine read the budget did not reach stays queued for the
        // next tick and its walk stays in-progress. This runs even if no store
        // is registered for a dimension slot yet — a queued walk's fine read is
        // server-thread work that must be answered.
        long budgetStart = System.nanoTime();
        long budgetNs = (long) (TICK_BUDGET_MS * 1_000_000.0);
        long budgetDeadline = budgetStart + budgetNs;
        // Run 13 §12h.2: the whole tick body is under the ONE 2 ms budget.
        // Task 7.2 dirty/unload events are the first slice of the tick body
        // (the deadline is computed before it) and are timed as drain.
        long events0 = System.nanoTime();
        drainStoreEvents();
        long eventsNs = System.nanoTime() - events0;
        // Fine-read drain: run 9 §12e.2 gives every phase ONE shared budget;
        // a phase with no budget left does not run.
        // Run 12 §12g.3: when cubes are queued, the first fine-drain slice is
        // capped so the build gets its reserved slice; the unused part of
        // that slice returns to a second fine-drain slice after the build.
        int fineDrained = 0;
        long fineNs = 0L;
        boolean cubesQueued = false;
        for (WorldQueryStore st : stores.values()) {
            if (st.queueDepth() > 0 || st.hasInProgress() || st.drainInProgress()) {
                cubesQueued = true;
                break;
            }
        }
        long fineSliceNs = cubesQueued
                ? Math.max(0L, budgetNs - (long) (BUILD_RESERVE_MS * 1_000_000.0))
                : budgetNs;
        long remaining = budgetDeadline - System.nanoTime();
        if (remaining > 0L && fineSliceNs > 0L) {
            long f0 = System.nanoTime();
            fineDrained = fineQueue.drain(Math.min(remaining, fineSliceNs));
            if (fineDrained > 0) fineNs += System.nanoTime() - f0;
        }
        long drainNs = eventsNs;
        // A deferred publish from an earlier tick runs before any read of the
        // store (still inside the same budget; a store with time left).
        if (stores.isEmpty()) {
            handBackWalks(budgetDeadline);
            if (fineDrained > 0) {
                recordSearchAccounting(fineNs, 0L, 0, System.nanoTime());
            }
            return;
        }
        // §12h.2: republish stores whose publish was deferred last tick before
        // any query reads them this tick.
        long p0 = System.nanoTime();
        publishDeferredSlice(budgetDeadline);
        drainNs += System.nanoTime() - p0;
        int cubesBuiltThisTick = 0;
        int columnsReadThisTick = 0;
        int pending = 0;
        long buildNs = 0;
        for (Map.Entry<String, WorldQueryStore> e : stores.entrySet()) {
            WorldQueryStore store = e.getValue();
            GhostSource.ColumnStore colStore = columnStores.get(e.getKey());
            if (colStore != null) {
                // Task 8.2 / design §12d.3: the errored-column retry is
                // tick-driven — re-issue due reads with or without a walk
                // alive, and settle columns at the read cap UNREADABLE.
                // Run 13 §12h.2: bounded slice (at most RETRY_SWEEP_BATCH
                // columns a tick, cursor wraps), inside the budget.
                long r0 = System.nanoTime();
                colStore.tickRetrySlice(tickClockNow());
                long remainingDrain = Math.min(budgetDeadline - System.nanoTime(), budgetNs);
                if (remainingDrain > 0L) {
                    store.requeueUnknownSliced(colStore, remainingDrain);
                    store.requeueSettledSliced(colStore.drainSettled(),
                            Math.min(budgetDeadline - System.nanoTime(), budgetNs));
                }
                drainNs += System.nanoTime() - r0;
            }
            if (store.queueDepth() == 0 && !store.hasInProgress() && !store.drainInProgress()) continue;
            if (!hasLevel.test(dimKey(e.getKey()))) {
                continue;
            }
            long remainingBuild = Math.min(budgetDeadline - System.nanoTime(), budgetNs);
            if (remainingBuild > 0L) {
                store.setBuildBudget(() -> budgetDeadline - System.nanoTime() > 0L);
                long b0 = System.nanoTime();
                int built = store.tickBuildNanos(remainingBuild);
                store.setBuildBudget(null);
                buildNs += System.nanoTime() - b0;
                cubesBuiltThisTick += built;
            }
            pending += store.queueDepth();
        }
        // Run 12 §12g.3: what the build slice did not use returns to the fine
        // drain (second slice), so the tick is still ONE 2 ms budget.
        long leftover = budgetDeadline - System.nanoTime();
        if (leftover > 0L && fineSliceNs < budgetNs) {
            long f1 = System.nanoTime();
            int n = fineQueue.drain(leftover);
            fineDrained += n;
            if (n > 0) fineNs += System.nanoTime() - f1;
        }
        // Run 13 §12h.2: the walk hand-back loop is a time-boxed slice inside
        // the same deadline (a walk not reached is retried next tick; its
        // Requests are durable). A store whose publish was deferred at the
        // build slice stays deferred until the NEXT tick's top-of-body
        // publishDeferredSlice (republishing it now would pay the publish
        // cost in this tick, past the deadline the deferral was for).
        long h0 = System.nanoTime();
        handBackWalks(budgetDeadline);
        drainNs += System.nanoTime() - h0;
        long elapsed = System.nanoTime() - budgetStart;
        lastTickBodyMs = elapsed / 1_000_000.0;
        columnsReadThisTick = liveColumnsRead.getAndSet(0);
        long liveNs = liveColumnsReadNs.getAndSet(0);
        recordTickAccounting(elapsed, cubesBuiltThisTick, columnsReadThisTick, pending,
                fineNs, drainNs, buildNs, liveNs, System.nanoTime());
    }

    /** Run 13 §12h.2: publish any store whose last publish was deferred (inside the deadline). */
    private void publishDeferredSlice(long deadline) {
        for (WorldQueryStore st : stores.values()) {
            if (System.nanoTime() >= deadline) return;
            if (st.needsPublish()) st.publish();
        }
    }

    /**
     * Hand every running walk's recorded cube requests back to its store on
     * the server thread (task 6.4): a walk that queues a cube while it runs
     * gets it built on a later tick. Run 13 §12h.2: time-boxed inside the
     * tick's one 2 ms deadline; its time is attributed to {@code drain_ms}.
     */
    private void handBackWalks(long deadline) {
        for (var it = activeWalks.entrySet().iterator(); it.hasNext(); ) {
            var e = it.next();
            QueryEngine.Walk walk = e.getKey();
            if (walk.future().isDone()) { it.remove(); continue; }
            // Run 13 §12h.2: time-boxed — a walk not reached this tick is
            // retried next tick (its Requests are durable).
            if (System.nanoTime() >= deadline) return;
            try {
                QueryEngine.applyRequests(e.getValue(), walk);
            } catch (RuntimeException ignored) {
            }
        }
    }

    /**
     * Apply queued dirty/unload events on the tick (server) thread. Called at
     * the top of {@code tickUnguarded} before any store is touched.
     */
    void drainStoreEvents() {
        StoreEvent ev;
        while ((ev = storeEvents.poll()) != null) {
            switch (ev.kind()) {
                case StoreEvent.BLOCK -> {
                    WorldQueryStore s = stores.get(ev.dimKey());
                    if (s != null) s.markDirty(ev.a(), ev.b(), ev.c());
                }
                case StoreEvent.CHUNK -> {
                    WorldQueryStore s = stores.get(ev.dimKey());
                    if (s != null) s.markColumnDirty(ev.a(), ev.b());
                }
                case StoreEvent.UNLOAD -> {
                    WorldQueryStore s = stores.remove(ev.dimKey());
                    if (s != null) s.clear();
                    columnStores.remove(ev.dimKey());
                }
                default -> { }
            }
        }
    }

    /** Test seam: the active off-thread walk map size. */
    int activeWalksForTest() { return activeWalks.size(); }

    /** Test seam (run 13): register a walk in the active set (hand-back budget test). */
    void putActiveWalkForTest(QueryEngine.Walk walk, WorldQueryStore store) {
        activeWalks.put(walk, store);
    }

    /** Test seam (run 11): the walk most recently started off-thread (null before any). */
    QueryEngine.Walk lastStartedWalkForTest() { return lastStartedWalk; }

    /** Test seam (run 11): replace the walk's clock (null = system clock). */
    void putWalkClockForTest(CoarseQuery.Ticker clock) { walkClockForTest = clock; }

    /** Test seam: a store under its dimension key, as the route/build path registers it. */
    public void putStoreForTest(String dimKey, WorldQueryStore store) {
        stores.put(dimKey, store);
        GhostSource.ColumnStore cs = columnStores.get(dimKey);
        if (cs != null && store != null) store.setReadState(cs);
    }

    /** Test seam: a dimension's ghost column store, as the production level factory registers it. */
    void putColumnStoreForTest(String dimKey, GhostSource.ColumnStore cs) {
        columnStores.put(dimKey, cs);
        WorldQueryStore st = stores.get(dimKey);
        if (st != null && cs != null) st.setReadState(cs);
    }



    /** Test seam: empty the service's stores/column stores without nulling the singleton. */
    public void clearForTest() {
        stores.clear();
        columnStores.clear();
        walkClockForTest = null;
        activeWalks.clear();
        storeEvents.clear();
        // Also zero the current 5 s window's accumulated counters: a prior test
        // that ticked through tickUnguarded would otherwise carry its active
        // ticks into the next test's first accounting line.
        accActiveTicks = 0;
        accTotalNs = 0;
        accMaxNs = 0;
        accCubesBuilt = 0;
        accColumnsRead = 0;
        accDrainNs = 0;
        accBuildNs = 0;
        accLiveNs = 0;
        accQueryNs = 0;
        accWalkNs = 0;
        accOtherNs = 0;
        accWalksExpired = 0;
        fineQueue.drainCarry();
        // Run 13: a prior test's undrained fine reads must not eat the next
        // test's 2 ms tick budget.
        fineQueue.clearForTest();
        accFineBatchCarry = 0;
        liveColumnsRead.set(0);
        liveColumnsReadNs.set(0);
        accountingLog.clear();
        // A test that advanced the window to a synthetic future time (run 12
        // T3 flushes at accWindowStart + interval) must not leave the next
        // test's window start in the future.
        accWindowStart = System.nanoTime();
        warmupDone = false;
    }

    // ---------------------------------------------------------------- dirty

    /**
     * Block change: enqueue a dirty request for the cube holding the position.
     * The event may fire on a region-engine worker thread; it never touches the
     * store (task 7.2) — the tick applies it on the server thread.
     */
    public void onBlockChange(ServerLevel level, int x, int y, int z) {
        if (level == null) return;
        storeEvents.add(new StoreEvent(StoreEvent.BLOCK, dimKey(level), x, y, z));
    }

    /** Chunk load or unload: enqueue a dirty request for that chunk column's cubes. */
    public void onChunkChange(ServerLevel level, int chunkX, int chunkZ) {
        if (level == null) return;
        storeEvents.add(new StoreEvent(StoreEvent.CHUNK, dimKey(level), chunkX, chunkZ, 0));
    }

    /** Chunk load or unload by dimension key (test seam: no ServerLevel needed). */
    void onChunkChange(String dimKey, int chunkX, int chunkZ) {
        storeEvents.add(new StoreEvent(StoreEvent.CHUNK, dimKey, chunkX, chunkZ, 0));
    }

    /** Block change by dimension key (test seam: no ServerLevel needed). */
    void onBlockChange(String dimKey, int x, int y, int z) {
        storeEvents.add(new StoreEvent(StoreEvent.BLOCK, dimKey, x, y, z));
    }

    /** Level unloaded: enqueue the drop; the tick removes the store and clears it on the server thread. */
    public void onLevelUnload(ServerLevel level) {
        if (level == null) return;
        storeEvents.add(new StoreEvent(StoreEvent.UNLOAD, dimKey(level), 0, 0, 0));
    }

    /** Level unloaded by dimension key (test seam: no ServerLevel needed). */
    void onLevelUnload(String dimKey) {
        storeEvents.add(new StoreEvent(StoreEvent.UNLOAD, dimKey, 0, 0, 0));
    }

    // ---------------------------------------------------------------- build

    /** Blocks per section along one axis (16³ = 4096 positions). */
    static final int SECTION_BLOCKS = 16;

    /** A section reduced to palette labels (one per distinct block) and a per-position code. */
    static final class SectionData {
        final String[] labels; // slot 0 = air (""), slot k+1 = label of distinct block k
        final int[] codes;     // per position i (x | z<<4 | y<<8): 0 air, k+1 block k
        final int nonAir;

        SectionData(String[] labels, int[] codes, int nonAir) {
            this.labels = labels;
            this.codes = codes;
            this.nonAir = nonAir;
        }
    }

    /**
     * Fill {@code cube} from an already-loaded chunk view: 4×4 chunk columns,
     * 4 vertical sections per column. An unloaded column (chunk not loaded) is
     * fed as not loaded; a loaded column feeds its sections. The section is
     * read once per position; each distinct block gets one palette slot whose
     * label is resolved once per slot — never a registry-key string per block
     * position.
     */
    static void fillCube(LoadedChunks columns, CoarseCube cube) {
        int cubeX0 = cube.cx() * ShellGeometry.CUBE;
        int cubeY0 = cube.cy() * ShellGeometry.CUBE;
        int cubeZ0 = cube.cz() * ShellGeometry.CUBE;
        int minSection = columns.minSection();
        for (int col = 0; col < 4; col++) {
            for (int row = 0; row < 4; row++) {
                int wx0 = cubeX0 + col * 16;
                int wz0 = cubeZ0 + row * 16;
                if (!columns.columnLoaded(col, row)) {
                    for (int sy = 0; sy < 4; sy++) {
                        cube.feedSection(wx0, cubeY0 + sy * 16, wz0, null, null, false);
                    }
                    continue;
                }
                for (int sy = 0; sy < 4; sy++) {
                    int wy0 = cubeY0 + sy * 16;
                    LevelChunkSection section = columns.section(col, row, (wy0 >> 4) - minSection);
                    if (section == null || section.hasOnlyAir()) {
                        cube.feedSection(wx0, wy0, wz0, null, null, true);
                        continue;
                    }
                    SectionData sd = sectionData(section);
                    if (sd.nonAir == 0) {
                        cube.feedSection(wx0, wy0, wz0, null, null, true);
                        continue;
                    }
                    cube.feedSection(wx0, wy0, wz0, sd.labels, sd.codes, true);
                }
            }
        }
    }

    /**
     * Read a section once: each distinct {@link net.minecraft.world.level.block.Block}
     * gets one palette slot, its registry-key label resolved once per slot (a
     * section has a handful of entries), never per block position.
     */
    static SectionData sectionData(LevelChunkSection section) {
        PalettedContainer<BlockState> states = section.getStates();
        java.util.IdentityHashMap<Object, Integer> slotOf = new java.util.IdentityHashMap<>();
        java.util.ArrayList<String> labels = new java.util.ArrayList<>();
        int[] codes = new int[4096];
        int nonAir = 0;
        for (int i = 0; i < 4096; i++) {
            // PalettedContainer quirk: get(x,y,z), layout x|z<<4|y<<8
            BlockState st = states.get(i & 15, (i >> 8) & 15, (i >> 4) & 15);
            if (st.isAir()) { codes[i] = 0; continue; }
            Object block = st.getBlock();
            Integer slot = slotOf.get(block);
            if (slot == null) {
                slot = labels.size() + 1;
                slotOf.put(block, slot);
                labels.add(BuiltInRegistries.BLOCK.getKey(st.getBlock()).toString());
            }
            codes[i] = slot;
            nonAir++;
        }
        String[] pal = new String[labels.size() + 1];
        pal[0] = "";
        for (int i = 0; i < labels.size(); i++) pal[i + 1] = labels.get(i);
        return new SectionData(pal, codes, nonAir);
    }

    // ---------------------------------------------------------------- query

    /**
     * Direct-path bound (design §12b, task 8.7): a behaviour query's walk (the
     * server-thread path counts its wait toward this bound; the off-thread
     * direct walk carries it as its walk bound) ends cut-off after at most
     * this long and runs its scan fallback. The HTTP route carries its own
     * bound, {@link #ROUTE_BOUND_MS}.
     */
    public static final long DIRECT_BOUND_MS = 50;

    /**
     * The HTTP route's walk bound (design §12b, task 8.7): the off-thread walk
     * ends cut-off after at most this long; the walk bound, not the 50 ms
     * direct-path bound. It equals the configured handler await
     * ({@code HttpApiServer.WORLD_QUERY_CAP_MS}), so a walk that could not
     * finish by the await is already cut off when the handler gives up.
     */
    public static final long ROUTE_BOUND_MS = 400;

    /**
     * Run 11 A (design §12f.1, task 10.3; pinned in the api-http spec): the
     * route handler waits for the walk's own bounded Outcome until
     * {@code walk.startedNs + WORLD_QUERY_CAP_MS + WALK_OUTCOME_GRACE_MS}. The
     * grace is a fixed 50 ms on top of the single configured timeout, not a
     * second configurable timeout: the walk's bound and the handler's wait
     * start on the same clock ({@code walk.startedNs}), and the grace is the
     * time for the worker to hand its Outcome over after its bound ends.
     */
    public static final long WALK_OUTCOME_GRACE_MS = 50;

    /**
     * Resolve the time bound for a query path: the route path (HTTP) uses
     * {@link #ROUTE_BOUND_MS} (400 ms); the behaviour direct path uses
     * {@link #DIRECT_BOUND_MS} (50 ms). An explicit positive bound is honoured
     * as given; a zero/negative bound means "use the path's default", never
     * "no bound" (a bound of 0 must not disable the cap — the 1fe0285 defect
     * let the route's call end at the 50 ms direct bound and still report a
     * 400 ms timeout).
     */
    static long boundMsFor(boolean route, long boundMs) {
        long pathDefault = route ? ROUTE_BOUND_MS : DIRECT_BOUND_MS;
        return boundMs > 0 ? boundMs : pathDefault;
    }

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
        return query(level, originX, originZ, radius, targets, boundMs, false);
    }

    /**
     * Run a query with an explicit bound and path selection: {@code route}
     * true is the HTTP route (bound resolves to {@link #ROUTE_BOUND_MS}
     * when none is given), false is the behaviour direct path
     * ({@link #DIRECT_BOUND_MS}). Returns {@code null} when the bound ended
     * the walk.
     */
    public CoarseQuery.Answer query(ServerLevel level, int originX, int originZ, int radius,
                                    String[] targets, long boundMs, boolean route) {
        WorldQueryStore store = store(level);
        // Reviewer B2: the same fineFor policy as the HTTP route — a loaded
        // chunk reads live, an unloaded chunk's hit comes from saved data and
        // is marked saved (spec delta 12e.1); never loaded to confirm a hit.
        return queryStore(store, fineFor(level, targets), originX, originZ, radius, targets,
                boundMsFor(route, boundMs));
    }

    /**
     * The body of the server-thread query: a bounded walk over an existing
     * store and fine reader, with the walk's wall time folded into the 5 s
     * tick accounting ({@link #recordSearchAccounting}) even when the bound
     * cut it off. Package-private so the tests drive the exact production
     * accounting wiring without a {@code ServerLevel}.
     */
    CoarseQuery.Answer queryStore(WorldQueryStore store, CoarseQuery.FineMatch fine, int originX, int originZ,
                                  int radius, String[] targets, long resolvedBoundMs) {
        QueryEngine.Outcome out = queryStoreOffThread(store, fine, originX, originZ, radius, targets,
                resolvedBoundMs, null);
        // Run 11 A: the Outcome carries a bounded cut-off answer too; the
        // direct path keeps its contract ("a cut-off answer is never 'none'"):
        // a cut-off walk returns null so the caller falls back to its scan.
        CoarseQuery.Answer answer = out.answer();
        return answer == null || answer.cutOff() || answer.partial() ? null : answer;
    }

    /**
     * The off-thread walk (design §11): the walk runs on a worker over the
     * store's published {@link WorldQueryStore.MaskSnapshot}; this (the
     * caller's server-thread) task pumps the deferred fine reads and applies
     * the walk's queue/pending requests in its own turn, waiting at most the
     * bound. The accounting split records the caller's server-thread wait as
     * {@code query_ms} and the worker's walk wall time as {@code walk_ms}
     * (outside the per-tick identity: the walk is no longer tick time).
     */
    /** Whether the last off-thread query was cut off with a deferred fine read still pending (503 reason "in_progress"). */
    private volatile boolean lastQueryInProgress;

    /** Whether the last off-thread query cut off while awaiting a deferred fine read. */
    public boolean lastQueryInProgress() {
        return lastQueryInProgress;
    }

    /**
     * Start the off-thread walk (task 6.2, design §12b): the server-thread
     * task only <b>issues</b> the walk and returns — it never waits, polls or
     * spins for the answer. The walk runs on a worker over the store's
     * published snapshot; its fine reads are queued to the shared fine-read
     * queue and drained by the tick hook under the shared per-tick budget
     * ({@link #FINE_READ_MS_PER_TICK}). The HTTP handler thread awaits the
     * returned walk's future under the configured handler await; the direct
     * path polls {@link #pollDirect}.
     */
    public QueryEngine.Walk startStoreOffThread(WorldQueryStore store, CoarseQuery.FineMatch fine,
                                         int originX, int originZ, int radius, String[] targets,
                                         long boundMs, CoarseQuery.Ticker ticker) {
        return startStoreOffThread(store, fine, originX, originZ, radius, targets, boundMs, ticker, 0L);
    }

    /**
     * Run 11 A (design §12f.1, task 10.3): {@code startedNs} is the walk's
     * bound origin, stamped on the issuing thread before the server-thread
     * hop (0 = stamp now, the moment the walk is issued here), so the walk's
     * bound and the handler's wait are on the same clock.
     */
    public QueryEngine.Walk startStoreOffThread(WorldQueryStore store, CoarseQuery.FineMatch fine,
                                         int originX, int originZ, int radius, String[] targets,
                                         long boundMs, CoarseQuery.Ticker ticker, long startedNs) {
        // Run 8 §12d.2 (task 8.7): the walk carries its caller's bound, not 0.
        // A bound-0 walk never ended (run-8 churn: an alive walk re-applied
        // its request map forever). The caller passes its configured await:
        // ROUTE_BOUND_MS for the route, DIRECT_BOUND_MS for the direct path.
        // Once spent the walk stops and completes cut-off; it leaves
        // activeWalks (it is no longer running) and applies no more requests.
        long walkBoundMs = boundMs > 0 ? boundMs : ROUTE_BOUND_MS;
        CoarseQuery.Ticker t = ticker != null ? ticker : walkClockForTest;
        QueryEngine.Walk walk = QueryEngine.start(store, fineQueue, fine, originX, originZ, radius, targets,
                walkBoundMs, t, startedNs);
        activeWalks.put(walk, store);
        lastStartedWalk = walk;
        return walk;
    }

    /**
     * Bot sight: start a sight walk off the server thread on the shared
     * fine-read queue (the same drain budget as the world-query walks).
     * The caller awaits {@link SightQuery.SightWalk#future()} under its own
     * timeout; the walk's bound is {@code boundMs} on the walk clock.
     */
    public SightQuery.SightWalk startSightOffThread(WorldQueryStore store, SightQuery.KindProbe probe,
                                                    int originX, int originY, int originZ,
                                                    int radius, int top, long boundMs,
                                                    CoarseQuery.Ticker ticker, long startedNs) {
        CoarseQuery.Ticker t = ticker != null ? ticker : walkClockForTest;
        return SightQuery.start(store, fineQueue, probe, originX, originY, originZ,
                radius, top, (int) (boundMs > 0 ? boundMs : ROUTE_BOUND_MS), t, startedNs);
    }

    /**
     * The live kind probe for a level: the block's registry id at a position,
     * null when the chunk is not loaded or the block is air (air/unloaded is
     * never a kind).
     */
    public SightQuery.KindProbe sightProbeFor(ServerLevel level) {
        return (x, y, z) -> {
            if (!level.hasChunk(x >> 4, z >> 4)) return null;
            BlockState st = level.getBlockState(new BlockPos(x, y, z));
            if (st.isAir()) return null;
            return BuiltInRegistries.BLOCK.getKey(st.getBlock()).toString();
        };
    }

    /**
     * The direct behaviour path (task 6.2/6.3, design §12b): issue the query
     * and return immediately with a handle ({@link DirectQuery}); the caller
     * reads the answer on a later tick and uses its existing scan fallback
     * while the handle is still in-progress. There is no in-tick wait and no
     * direct-path time cap: a fine read the per-tick budget did not reach
     * stays queued, the walk stays in-progress, and the caller keeps its scan.
     */
    public static final class DirectQuery {
        final QueryEngine.Walk walk;
        final WorldQueryStore store;
        private boolean settled;
        private CoarseQuery.Answer answer;

        DirectQuery(QueryEngine.Walk walk, WorldQueryStore store) {
            this.walk = walk;
            this.store = store;
        }

        /** Whether the answer is ready (the walk finished). Never blocks. */
        public boolean isDone() { return walk.future().isDone(); }

        /** Test seam: requests still owed by this walk. */
        int reqsSizeForTest() { return walk.reqsSizeForTest(); }

        /**
         * The answer when the walk finished, else null (still in-progress: the
         * caller keeps its scan fallback). Applying the walk's queue requests
         * happens on the caller's next tick here (the server thread).
         */
        public CoarseQuery.Answer answer() {
            if (!settled) {
                if (!walk.future().isDone()) return null;
                settled = true;
                QueryEngine.applyRequests(store, walk);
                if (!walk.future().isCompletedExceptionally()) {
                    QueryEngine.Outcome out = walk.future().getNow(null);
                    CoarseQuery.Answer a = out == null ? null : out.answer();
                    // Run 11 A: a cut-off walk is null here (the caller keeps
                    // its scan fallback; a cut-off answer is never "none").
                    answer = a == null || a.cutOff() || a.partial() ? null : a;
                    // Run 11 §12f.3: walk_ms is recorded once by the worker at
                    // completion (QueryEngine.start), so it is not repeated here.
                    WorldQueryService.get().recordSearchAccounting(0L, 0L,
                            store.queueDepth(), System.nanoTime());
                }
            }
            return answer;
        }

        /** Drop the handle (the caller's scan fallback took over); the walk is cancelled. */
        public void abandon() {
            walk.expire();
        }
    }

    /**
     * The direct behaviour path over a store and fine reader (task 6.2):
     * issues the walk off-thread and returns at once. Package-private so the
     * tests drive the exact direct-path wiring without a {@code ServerLevel}.
     */
    DirectQuery queryDirect(WorldQueryStore store, CoarseQuery.FineMatch fine, int originX, int originZ,
                            int radius, String[] targets) {
        return new DirectQuery(startStoreOffThread(store, fine, originX, originZ, radius, targets,
                DIRECT_BOUND_MS, null), store);
    }

    /** The store for a level (created on first use). */
    public WorldQueryStore storeFor(ServerLevel level) { return store(level); }

    /**
     * The fine reader for a level and target set (package-visible for the route).
     * A loaded chunk reads the live block; an unloaded chunk whose saved data has
     * settled READY is confirmed from that saved section (run 9 §12e.1: a
     * saved-only column answers a common-block query without loading its chunk).
     * A column that is not settled yet is unconfirmed (not a hit).
     */
    public CoarseQuery.FineMatch fineFor(ServerLevel level, String[] targets) {
        return fineFor(level::hasChunk, matchedFine(level, targets), dimKey(level), targets);
    }

    /**
     * Walk-usable fine match for a route: a chunk that is loaded reads live;
     * one that is not is confirmed from its saved data and its hit is marked
     * saved (spec delta: saved data may be stale — an unloaded chunk is never
     * loaded to confirm a hit). Package-visible seam so tests drive this exact
     * path without a ServerLevel.
     */
    CoarseQuery.FineMatch fineFor(java.util.function.BiPredicate<Integer, Integer> chunkLoaded,
                                  CoarseQuery.FineMatch live, String key, String[] targets) {
        return new CoarseQuery.FineMatch() {
            @Override
            public boolean isTarget(int x, int y, int z, int t) {
                if (chunkLoaded.test(x >> 4, z >> 4)) return live.isTarget(x, y, z, t);
                // An unloaded chunk is confirmed from its saved data, never
                // loaded (run 9 §12e.1).
                GhostSource.ColumnStore cs = columnStores.get(key);
                return cs != null && savedTarget(cs.state(x >> 4, z >> 4), y, x, z, targets, t);
            }

            @Override
            public boolean isSaved(int x, int y, int z) {
                // The saved-data path is taken exactly when the chunk is not
                // loaded (a loaded chunk is read live).
                return !chunkLoaded.test(x >> 4, z >> 4);
            }

            @Override
            public boolean knowsLoadedChunks() {
                return true;
            }

            @Override
            public boolean chunkLoaded(int chunkX, int chunkZ) {
                // Already-loaded lookup only (hasChunk); a cold cube whose
                // columns are loaded is built by the store's tick path, never
                // answered from saved data (spec R-12f.4).
                return chunkLoaded.test(chunkX, chunkZ);
            }

            /**
             * Run 12 (design §12g.2, task 11.4): the route's walk match
             * reports the production read cap (4096 positions per fine task)
             * so a CoarseQuery scan driven through this match groups its
             * candidate cells by the cap.
             */
            @Override
            public int maxBatchPositions() { return QueryEngine.FineTask.MAX_BATCH_POSITIONS; }
        };
    }

    /** Confirm target {@code t} at (x,y,z) from a settled saved section (saved-only column). */
    static boolean savedTarget(GhostSource.State st, int y, int x, int z,
                               String[] targets, int t) {
        if (st == null || st.status() != GhostSource.Status.READY || st.sections() == null) return false;
        int sy = y >> 4;
        SavedSections.ParsedSection ps = null;
        for (SavedSections.ParsedSection s : st.sections()) {
            if (s != null && s.y() == sy) { ps = s; break; }
        }
        if (ps == null || ps.codes() == null || ps.labels() == null) return false;
        int idx = ((y & 15) << 8) | ((z & 15) << 4) | (x & 15);
        if (idx < 0 || idx >= ps.codes().length) return false;
        int code = ps.codes()[idx];
        if (code <= 0 || code >= ps.labels().length) return false;
        String label = ps.labels()[code];
        return label != null && !label.isEmpty() && label.equals(targets[t]);
    }

    /** Apply a walk's recorded queue requests on the calling (server) thread. */
    public void applyWalkRequests(WorldQueryStore store, QueryEngine.Walk walk) {
        if (store != null && walk != null) QueryEngine.applyRequests(store, walk);
    }

    /** Convenience for a behaviour: issue a direct query on a bot's level; read the answer on a later tick. */
    public DirectQuery queryDirect(ServerLevel level, int originX, int originZ, int radius, String[] targets) {
        WorldQueryStore store = store(level);
        // Reviewer B2: the behaviour path (MineBehavior / WideSearchBehavior)
        // uses the same fineFor policy as the HTTP route, so an unloaded
        // chunk's hit is reported from saved data and marked saved.
        return queryDirect(store, fineFor(level, targets), originX, originZ, radius, targets);
    }

    /**
     * Synchronous seam used by the walk tests (the route and the direct
     * behaviours never call this — they issue the walk and never wait on the
     * server thread): drives the shared fine-read queue on the calling thread
     * until the walk ends or the bound expires, and applies its requests.
     */
    QueryEngine.Outcome queryStoreOffThread(WorldQueryStore store, CoarseQuery.FineMatch fine,
                                            int originX, int originZ, int radius, String[] targets,
                                            long resolvedBoundMs, CoarseQuery.Ticker ticker) {
        long waitStart = System.nanoTime();
        QueryEngine.Outcome out = null;
        try {
            out = QueryEngine.run(store, fine, originX, originZ, radius, targets,
                    boundMsFor(false, resolvedBoundMs), ticker, store::applyQueueRequests);
            return out;
        } finally {
            lastQueryInProgress = out != null && out.answer() == null && out.inProgress();
            // Run 11 §12f.3: the worker records walk_ms once at completion; the
            // caller's server-thread wait is query_ms only.
            recordSearchAccounting(System.nanoTime() - waitStart, 0L, store.queueDepth(), System.nanoTime());
        }
    }

    /**
     * Record the server-thread fine-read work of a tick (task 6.4): the drain
     * of the shared fine-read queue is the only server-thread query time now
     * ({@code query_ms}); {@code walk_ms} stays the worker's walk wall time
     * outside the per-tick identity.
     */
    void recordFineReadTick(long fineNs, long walkNs, int pending, long nowNs) {
        recordSearchAccounting(fineNs, walkNs, pending, nowNs);
    }

    /**
     * The direct-path bound: an explicit positive bound when one is given,
     * else {@link #DIRECT_BOUND_MS}. A zero/negative bound means "use the
     * default", never "no bound" on the behaviour path.
     */
    static long directBoundMs(long boundMs) {
        return boundMsFor(false, boundMs);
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
        return answer.cutOff() || answer.partial() ? null : answer;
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
            GhostSource.ColumnStore colStore = columnStores.get(e.getKey());
            if (colStore != null) d.put("unknown_columns", colStore.pendingCount());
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

package com.sigmastrain.aiplayermod.worldquery;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;

/**
 * Bot sight (openspec/changes/bot-sight): a read path over the world-query
 * coarse-to-fine map answering "what block kinds are around the bot, out to
 * a radius, how near and how many".
 *
 * <p>It reuses the same 64³ {@link CoarseCube}s and their presence layer
 * ({@link CoarseCube#presenceBit}) and per-kind tally ({@link
 * CoarseCube#tally()}), which the world-query build loop fills from each
 * section's palette. It starts no world scan, rebuilds no cube and keeps no
 * second index.
 *
 * <p>The walk runs on a worker thread (never the server thread), walks the
 * shell ladder from 32 outward ({@link ShellGeometry#shellSequence(int)}) and,
 * within each shell, visits the occupied 8³ cells in distance order. Each
 * such cell is resolved by a <b>bounded fine read</b> posted to the
 * world-query fine-read queue ({@link QueryEngine.FineReadQueue}), which the
 * tick hook drains under the shared per-tick budget. The first confirmed fine
 * hit of a kind in distance order is that kind's nearest; the sum of the
 * walked cubes' tallies for a kind is its rough count (a lower bound while
 * the answer is partial).
 */
public final class SightQuery {

    /** The accepted radius range (api-http Bot Sight Route): above this is clamped. */
    public static final int MAX_RADIUS = 128;
    /** The resulting coarse pass never runs above this (the coarse ceiling for radius), same cap as 512's outer shell 512 only up to 128 here. */
    public static final int MAX_TOP = 12;
    /** Default max kind entries in the answer. */
    public static final int DEFAULT_TOP = 8;
    /** The compact sight answer body is at most this many bytes. */
    public static final int MAX_BODY = 8_192;

    /** A fine read's answer: the block kind (block state id) at a position, null when air/unloaded. */
    @FunctionalInterface
    public interface KindProbe {
        String kindAt(int x, int y, int z);
    }

    /** One kind's entry in the sight answer. */
    public record Kind(String kind, int x, int y, int z, double dist, long count) {
        /** The kind's nearest confirmed distance. */
        public double nearestDist() { return dist; }
    }

    /**
     * The sight answer: kinds ordered by nearest distance ascending (ties by
     * kind id), each with its nearest confirmed position/distance and its
     * rough count (sum of the per-kind tallies of the walked cubes).
     * {@code partial} marks a walk that did not finish its extent;
     * {@code radiusClamped} marks a requested radius above the accepted range.
     */
    public record Answer(List<Kind> kinds, boolean partial, boolean radiusClamped,
                         int radius, int originX, int originY, int originZ, long ms,
                         int unloadedCubes) {
        /** Count of walked-extent cubes with no built cube (unloaded/unknown). */
        public int ringUnloaded() { return unloadedCubes; }
    }

    private SightQuery() {}

    /** The radius the sight walk uses for a requested value: 1..128, clamped above 128. */
    public static int clampRadius(int requested) {
        return Math.max(1, Math.min(MAX_RADIUS, requested));
    }

    /** Whether a requested radius was clamped (above 128; below 1 is rejected, not clamped). */
    public static boolean radiusClamped(int requested) {
        return requested > MAX_RADIUS;
    }

    /**
     * The shell ladder a sight walk reads: the world-query ladder up to the
     * (clamped) sight radius, so 64 → [32, 64], 128 → [32, 64, 128], 100 →
     * [32, 64, 100]. Built off the same {@link ShellGeometry#shellSequence}
     * (its ceiling is the sight range, not the world-query 1024).
     */
    public static int[] shells(int requestedRadius) { return shellSequence(requestedRadius); }

    public static int[] shellSequence(int requestedRadius) {
        int r = clampRadius(requestedRadius);
        List<Integer> shells = new ArrayList<>();
        for (int s : ShellGeometry.shellSequence(r)) {
            if (s <= r) shells.add(s);
        }
        int[] out = new int[shells.size()];
        for (int i = 0; i < out.length; i++) out[i] = shells.get(i);
        return out;
    }

    // ── kind fine task ──

    /**
     * One bounded fine read for sight: the block kinds at a set of positions
     * (each position independent), read on the server thread by the shared
     * fine-read queue's drain under its per-tick budget.
     */
    public static final class KindFineTask {
        final KindProbe probe;
        final int[] xs, ys, zs;
        final String[] kinds;
        final Object lock = new Object();
        int cursor;
        boolean answered;
        boolean cancelled;
        volatile boolean drained;
        /** Set when the walk's bound check ended the await (the walk was not cancelled). */
        volatile boolean boundExpired;

        KindFineTask(KindProbe probe, int[] xs, int[] ys, int[] zs) {
            this.probe = probe;
            this.xs = xs;
            this.ys = ys;
            this.zs = zs;
            this.kinds = new String[xs.length];
        }

        public int positions() { return xs.length; }

        /** Worker side: park until the whole batch is answered, cancelled, or the walk's bound arrives. */
        String[] awaitBatchUntil(CoarseQuery.Ticker boundCheck) {
            synchronized (lock) {
                while (!answered && !cancelled) {
                    long next = boundCheck.nanoTime();
                    if (next == 1L) {
                        cancelled = true;
                        boundExpired = true;
                        lock.notifyAll();
                        return null;
                    }
                    long now = System.nanoTime();
                    long slice = Math.max(1_000_000L, Math.min(25_000_000L, next - now));
                    try {
                        lock.wait(slice / 1_000_000L, (int) (slice % 1_000_000L));
                    } catch (InterruptedException ie) {
                        Thread.currentThread().interrupt();
                        cancelled = true;
                        return null;
                    }
                }
                if (cancelled) return null;
                return kinds.clone();
            }
        }

        /** Server side: run the remaining positions until the deadline; false when cut off mid-batch. */
        boolean runBatch(long deadlineNs) {
            int i;
            synchronized (lock) {
                if (cancelled || answered) return true;
            }
            while (true) {
                synchronized (lock) {
                    if (cancelled || answered) return true;
                    i = cursor;
                    if (i >= xs.length) {
                        answered = true;
                        lock.notifyAll();
                        return true;
                    }
                    cursor = i + 1;
                }
                String k = probe.kindAt(xs[i], ys[i], zs[i]);
                synchronized (lock) {
                    kinds[i] = k;
                    if (cursor >= xs.length) {
                        answered = true;
                        lock.notifyAll();
                        return true;
                    }
                    if (deadlineNs != Long.MAX_VALUE && System.nanoTime() >= deadlineNs) return false;
                }
            }
        }

        boolean isPending() {
            synchronized (lock) {
                return !answered && !cancelled;
            }
        }

        String[] snapshotKinds() {
            synchronized (lock) {
                return kinds.clone();
            }
        }

        void cancel() {
            synchronized (lock) {
                cancelled = true;
                lock.notifyAll();
            }
        }
    }

    // ── the walk ──

    /** The worker-side sight walk: a future, its cancellation and its best partial answer so far. */
    public static final class SightWalk {
        final java.util.concurrent.CompletableFuture<Answer> future = new java.util.concurrent.CompletableFuture<>();
        final QueryEngine.FineReadQueue fineQueue;
        final WorldQueryStore store;
        final KindProbe probe;
        final int originX, originY, originZ, requestedRadius;
        final int top;
        final int boundMs;
        final CoarseQuery.Ticker clock;
        volatile Thread worker;
        volatile long startedNs = System.nanoTime();
        volatile long boundAt = Long.MAX_VALUE;
        /** The handler called expire() (as opposed to the worker's own bound exit). */
        volatile boolean cancelling;
        volatile Answer partialAnswer;
        volatile KindFineTask currentFine;
        /** Largest single kind fine batch posted (positions) — a test seam. */
        volatile int maxPostedPositions;
        /**
         * The walk's lifecycle (read by the route handler's debug trace): the
         * phase counter (0 started, 1 tally pass, 2 nearest pass, 3 finished),
         * the exit path (one of the PATH_* values), the last fine-batch wait
         * outcome, the end text and the trace keys a finished walk recorded.
         */
        volatile int phase;
        volatile String path = "";
        volatile String waitOutcome = "";
        volatile int stopCell = -1;
        volatile String endText = "";
        /** Fine batches answered in the nearest pass (for the expire snapshot). */
        volatile int batches;
        /** The first unread cell's lower bound, formatted, or "" when none is left. */
        volatile String nextLbValue = "";
        /** The first cell's lower-bound distance (blocks) that the walk has not read in distance order; -1 = none left. */
        volatile double nextLb = -1.0;
        /** Cells the tally pass collected for the nearest pass (for the expire snapshot). */
        volatile int cellCount;
        /** The trace keys of the completed walk; empty until it finishes or expires. */
        volatile java.util.Map<String, Object> trace = java.util.Map.of();

        SightWalk(QueryEngine.FineReadQueue fineQueue, WorldQueryStore store, KindProbe probe,
                  int originX, int originY, int originZ, int requestedRadius, int top, int boundMs,
                  CoarseQuery.Ticker clock) {
            this.fineQueue = fineQueue;
            this.store = store;
            this.probe = probe;
            this.originX = originX;
            this.originY = originY;
            this.originZ = originZ;
            this.requestedRadius = requestedRadius;
            this.top = top;
            this.boundMs = boundMs;
            this.clock = clock;
        }

        public java.util.concurrent.CompletableFuture<Answer> future() { return future; }

        public long startedNs() { return startedNs; }

        /** The best partial answer so far, or null when nothing has been walked yet. Never blocks. */
        public Answer partialAnswer() { return partialAnswer; }

        public boolean cancelling() { return cancelling; }

        public int originX() { return originX; }

        public int originY() { return originY; }

        public int originZ() { return originZ; }

        public int requestedRadius() { return requestedRadius; }

        /** The walk's lifecycle keys (a snapshot when it expired before recording any). */
        public java.util.Map<String, Object> trace() {
            return trace;
        }

        /** The trace keys of a finished walk: its recorded keys plus the outcome, ready for the handler's log line. */
        Answer finish(Answer answer, Map<String, Object> endTrace) {
            trace = java.util.Collections.unmodifiableMap(new java.util.LinkedHashMap<>(endTrace));
            return answer;
        }

        /** Why the walk ended: answered (its own logic), bound, or cancelled (the handler expired it). */
        public String outcome() {
            if (cancelling) return OUTCOME_CANCELLED;
            return boundSpent() ? OUTCOME_PARTIAL : OUTCOME_COMPLETE;
        }

        /**
         * The walk's best partial answer so far: what the handler reads when
         * its await runs out (the run 13 §12h.3 pattern: a walk that published
         * a partial by the deadline answers 200 with it; a cancelled walk
         * publishes nothing further, so the first partial stays).
         */
        void publishPartial(Answer a) {
            synchronized (this) {
                if (!cancelling) partialAnswer = a;
            }
        }

        /** The handler's expire: after this no partial may be published (and expire returns what was published). */
        private synchronized Answer cancelForExpire() {
            cancelling = true;
            return partialAnswer;
        }

        /** The walk's own bound exit: publish its final partial (refused after the handler's cancel). */
        synchronized void publishAtBound(Answer a) {
            if (!cancelling) partialAnswer = a;
        }

        /**
         * Expire at the caller's await: cancels any queued fine task, stops
         * the worker, completes the future exceptionally, and returns whether
         * a fine read was still queued for the tick (the 503 "in_progress"
         * reason; false when the worker was still walking with nothing queued).
         */
        public boolean expire() {
            Answer published = cancelForExpire();
            KindFineTask t0 = currentFine;
            boolean inProgress = t0 != null && !t0.drained && !t0.answered;
            KindFineTask t = currentFine;
            if (t != null) t.cancel();
            // The walk never recorded its end keys: snapshot them now (the
            // handler's timeout log line reads them). The path says whether
            // the handler had a partial to answer with (the race where the
            // walk published at its bound just as the handler's await ran
            // out) or nothing (the 503).
            String endedPath = published != null ? PATH_PARTIAL_AT_EXPIRE : PATH_CANCELLED;
            if (trace.isEmpty()) {
                // The walk had not recorded its end keys yet: the handler's
                // timeout log line reads this snapshot. The walk itself stays
                // on PATH_CANCELLED if it is still running (it was cancelled).
                synchronized (this) {
                    if (!trace.isEmpty()) return inProgress; // the walk finished meanwhile: keep its trace
                    path = endedPath;
                    Map<String, Object> snap = new java.util.LinkedHashMap<>();
                    snap.put(TRACE_WALK_PATH, endedPath);
                    snap.put(TRACE_WALK_OUTCOME, OUTCOME_CANCELLED);
                    snap.put(TRACE_BATCH_WAIT, waitOutcome.isEmpty()
                            ? WAIT_STALL : waitOutcome);
                    String next = nextLbValue.isEmpty() ? (cellCount == 0 ? "none" : "?") : nextLbValue;
                    snap.put(TRACE_END, "ms=" + (clock.nanoTime() - startedNs) / 1_000_000L
                            + " phase=" + phase + " cells=" + cellCount + " done=" + stopCell
                            + " batches=" + batches + " next=" + next);
                    trace = java.util.Collections.unmodifiableMap(snap);
                }
            }
            future.completeExceptionally(new QueryEngine.Expired());
            return inProgress;
        }

        boolean boundSpent() {
            return boundMs > 0 && clock.nanoTime() >= boundAt;
        }

        boolean isCancelling() { return cancelling; }
    }

    /**
     * Start a sight walk off the server thread. The walk runs on a worker and
     * completes its future with the answer; the caller awaits that future
     * under its own timeout. Never blocks the server thread.
     */
    public static SightWalk start(WorldQueryStore store, QueryEngine.FineReadQueue fineQueue,
                                  KindProbe probe, int originX, int originY, int originZ,
                                  int requestedRadius, int top, int boundMs,
                                  CoarseQuery.Ticker clock, long startedNs) {
        SightWalk walk = new SightWalk(fineQueue, store, probe, originX, originY, originZ,
                requestedRadius, top, boundMs, clock != null ? clock : System::nanoTime);
        walk.startedNs = startedNs != 0L ? startedNs : walk.clock.nanoTime();
        walk.boundAt = boundMs > 0 ? walk.startedNs + boundMs * 1_000_000L : Long.MAX_VALUE;
        Thread t = new Thread(() -> run(walk), "sight-walk");
        t.setDaemon(true);
        walk.worker = t;
        t.start();
        return walk;
    }

    /**
     * Synchronous sight read (tests and direct callers): runs a walk and
     * drains its own fine-read queue on the calling thread until the walk
     * completes, then returns the answer. The timed route path uses
     * {@link #start} and the service's shared queue instead.
     */
    public static Answer run(WorldQueryStore store, KindProbe probe,
                             int originX, int originY, int originZ, int radius, int top) {
        QueryEngine.FineReadQueue queue = new QueryEngine.FineReadQueue();
        SightWalk walk = start(store, queue, probe, originX, originY, originZ, radius, top,
                0, System::nanoTime, 0L);
        long until = System.nanoTime() + 30_000_000_000L;
        while (!walk.future().isDone() && System.nanoTime() < until) {
            queue.drain(50_000_000L);
            try { walk.future().get(java.util.concurrent.TimeUnit.MILLISECONDS.toNanos(1),
                    java.util.concurrent.TimeUnit.NANOSECONDS); } catch (Exception ignored) {}
        }
        try {
            return walk.future().get(1, java.util.concurrent.TimeUnit.SECONDS);
        } catch (Exception e) {
            throw new IllegalStateException("sight walk did not finish", e);
        }
    }

    // ── walk lifecycle trace (the route handler logs one line per request) ──

    /** The walk's exit path, one of the PATH_* values. */
    public static final String TRACE_WALK_PATH = "trace.walk.path";
    /** Why the walk ended: OUTCOME_COMPLETE (finished its extent), OUTCOME_PARTIAL (its bound cut it short), OUTCOME_CANCELLED (the handler expired it). */
    public static final String TRACE_WALK_OUTCOME = "trace.walk.outcome";
    /** How the last fine-batch wait ended: WAIT_ANSWERED, WAIT_BOUND, WAIT_STALL or WAIT_CANCELLED. */
    public static final String TRACE_BATCH_WAIT = "trace.batch.wait";
    /** The walk's end text: ms= radius= cells= done= batches= kinds= counts= unloaded= partial= stop=@ next=. */
    public static final String TRACE_END = "trace.end";

    /** The walk completed its extent and its top-N nearest pass (or stopped once the top N were settled). */
    public static final String PATH_COMPLETE = "complete";
    /** The walk's bound arrived during the tally pass; it published a partial by its own bound. */
    public static final String PATH_PARTIAL_AT_TALLY = "partial-at-tally";
    /** The walk's bound arrived during the nearest pass; it published a partial by its own bound. */
    public static final String PATH_PARTIAL_AT_NEAREST = "partial-at-nearest";
    /** The handler expired the walk after it had published a partial (the await found no answer in time). */
    public static final String PATH_PARTIAL_AT_EXPIRE = "partial-at-expire";
    /** The handler expired the walk with no partial answer: the 503 (cut_off). */
    public static final String PATH_CANCELLED = "cancelled";
    /** The walk's scan finished its extent within the bound: complete answer (partial=false). */
    public static final String OUTCOME_COMPLETE = "complete";
    /** The walk's own bound cut its scan short: the answer it returned says partial=true (published at the bound). */
    public static final String OUTCOME_PARTIAL = "partial";
    /** The handler expired (cancelled) the walk at its await deadline. */
    public static final String OUTCOME_CANCELLED = "cancelled";
    /** The last fine batch was answered by the tick. */
    public static final String WAIT_ANSWERED = "answered";
    /** The last fine batch was still un-answered when the walk's fine-read deadline arrived (withdrawn). */
    public static final String WAIT_BOUND = "bound";
    /** The last fine batch was still un-answered when the handler expired the walk. */
    public static final String WAIT_STALL = "stall";
    /** The last fine batch was cancelled by the worker (never the handler's expire). */
    public static final String WAIT_CANCELLED = "cancelled";
    /** The nearest pass stopped because the top N kinds were settled (the next cell cannot enter the top). */
    public static final String STOP_TOP = "top";
    /** The nearest pass stopped at the walk's bound. */
    public static final String STOP_BOUND = "bound";
    /** The nearest pass stopped because the handler expired the walk. */
    public static final String STOP_CANCELLED = "cancelled";

    /** One key=value token of a trace end text ("ms=12 cells=400 ..."), or "?" when absent. */
    public static String traceField(Object endText, String key) {
        if (endText == null) return "?";
        for (String tok : endText.toString().split(" ")) {
            if (tok.startsWith(key + "=")) return tok.substring(key.length() + 1);
        }
        return "?";
    }

    private static void run(SightWalk walk) {
        try {
            Answer answer = walk(walk);
            if (!walk.future.isDone()) walk.future.complete(answer);
        } catch (Throwable e) {
            if (!walk.future.isDone()) walk.future.completeExceptionally(e);
        }
    }

    private static int cmpCell(int ax, int ay, int az, int bx, int by, int bz, int ox, int oy, int oz) {
        // Lower-bound distance of the 8³ cell (origin clipped to the box),
        // matching CoarseQuery.minCellD2: a min-corner distance orders the
        // cell holding a farther block before the one holding the nearer.
        long da = CoarseQuery.minCellD2(ax, az, ox, oz);
        long db = CoarseQuery.minCellD2(bx, bz, ox, oz);
        if (da != db) return Long.compare(da, db);
        if (ay != by) return Integer.compare(ay, by);
        if (ax != bx) return Integer.compare(ax, bx);
        return Integer.compare(az, bz);
    }

    private static long dist2(int x, int y, int z, int ox, int oy, int oz) {
        long dx = x - ox, dy = y - oy, dz = z - oz;
        return dx * dx + dy * dy + dz * dz;
    }

    /** Positions per occupied 8³ cell (8×8×8). */
    static final int CELL_POSITIONS = 512;

    /**
     * Publish reserve: the walk's bound stops the fine reads this long before
     * walk.boundAt (halved when less is left), leaving the worker time to
     * publish its partial and complete its future before the handler's 450 ms
     * deadline (400 ms bound + 50 ms grace).
     */
    static final long PUBLISH_RESERVE_NS = 20_000_000L;

    /** One server tick (50 ms at 20 TPS): the route walk posts at most one cell per tick. */
    static final long LOCKSTEP_TICK_NS = 50_000_000L;

    /**
     * Cells fine-read in one posted batch. 1 for a route walk ({@code boundMs > 0}):
     * one 8³ cell is 512 positions, a few µs of reads on the drain path, so a
     * tick answers it inside its 2 ms budget and the walk advances a cell per
     * tick round trip (~9 cells in the route's 400 ms bound, nearest shell
     * first). A multi-cell batch cut by the budget, or parked behind other
     * fine work, can answer nothing for the whole bound (run-1 measurement).
     * The synchronous {@link #run} (no bound) posts the 8-cell / 4,096-position
     * batches the world-query read cap allows.
     */
    static int batchCells(long boundMs) {
        return boundMs > 0 ? 1 : QueryEngine.FineTask.MAX_BATCH_POSITIONS / CELL_POSITIONS;
    }

    /**
     * A bound-check ticker for {@link KindFineTask#awaitBatchUntil}: 1L once
     * the walk's fine-read deadline (or its cancel) has arrived, else the
     * next check time.
     */
    private static CoarseQuery.Ticker boundCheck(SightWalk walk, long fineDeadlineNs) {
        return () -> walk.cancelling || walk.boundSpent() || walk.clock.nanoTime() >= fineDeadlineNs
                ? 1L : Math.min(fineDeadlineNs, walk.clock.nanoTime() + 25_000_000L);
    }

    private static Answer walk(SightWalk walk) {
        int r = clampRadius(walk.requestedRadius);
        int[] shells = shellSequence(r);
        int ox = walk.originX, oy = walk.originY, oz = walk.originZ;
        long t0 = walk.clock.nanoTime();
        int top = Math.max(1, Math.min(MAX_TOP, walk.top));

        // Rough counts: the sum of the tallies of every walked cube, keyed by
        // kind. A cube is counted ONCE (a straddling cube listed by two shells
        // is not double-counted).
        Map<String, Long> counts = new TreeMap<>();
        Map<String, Kind> nearest = new HashMap<>();
        java.util.Set<WorldQueryStore.Key> counted = new java.util.HashSet<>();
        java.util.Set<Long> seenCells = new java.util.HashSet<>();
        java.util.List<CellRef> cells = new java.util.ArrayList<>();
        boolean partial = false;
        int prev = 0;
        int[] unloaded = {0};

        WorldQueryStore.MaskSnapshot snap = walk.store.maskSnapshot();

        // Phase 1 — the tally pass: every shell to the radius (cheap, O(kinds)
        // per cube; no fine reads). Counts cover the full walked extent, so the
        // radius drives the answer. An unbuilt/unknown cube is counted as
        // unknown (partial) and never stops the walk: an unknown cube in the
        // near shell must not cut the walk off before the outer shells.
        shellLoop:
        for (int si = 0; si < shells.length; si++) {
            if (walk.cancelling || walk.boundSpent()) { partial = true; break; }
            int s = shells[si];
            for (int[] c : ShellGeometry.ringCubeCoords(ox, oz, s, prev)) {
                if (walk.cancelling || walk.boundSpent()) { partial = true; break shellLoop; }
                CoarseCube cube = snap.anyCube(c[0], c[1], c[2]);
                if (cube == null) {
                    // Not built / pending / unknown columns: unknown, never absence.
                    partial = true;
                    unloaded[0]++;
                    continue;
                }
                WorldQueryStore.Key k = WorldQueryStore.Key.of(snap.dimension(), c[0], c[1], c[2]);
                if (counted.add(k)) {
                    for (Map.Entry<String, Integer> e : cube.tally().entrySet()) {
                        counts.merge(e.getKey(), (long) e.getValue(), Long::sum);
                    }
                }
                for (int cell : cube.presenceCellIndices()) {
                    int[] o = cube.cellOrigin(cell);
                    CellRef cr = new CellRef(o[0], o[1], o[2]);
                    // Keep only block columns inside the shell's block ring; a
                    // straddling cube lists cells of an earlier shell too.
                    if (cellInShellRing(cr, ox, oz, s, prev) && seenCells.add(cellKey(o[0], o[1], o[2]))) {
                        cells.add(cr);
                    }
                }
            }
            prev = s;
        }
        // The tally pass is done when the shell loop ran to the end (the
        // radius is walked); stopping early inside the loop (bound or cancel)
        // leaves it at 1. An unknown cube makes the answer partial, not the pass.
        boolean tallyCut = walk.cancelling || walk.boundSpent();
        walk.phase = tallyCut ? 1 : 2;

        // Phase 2 — the nearest pass: occupied cells of every shell in lower-
        // bound distance order. A route walk fine-reads ONE 8³ cell (512
        // positions) per posted batch; the synchronous walk reads a batch of
        // batchCells(0) cells. The first confirmed hit of a kind in this
        // order is its nearest; the pass stops once the top N kinds are
        // settled (the next unread cell's lower bound exceeds the top-th
        // nearest) or the extent is walked.
        if (!tallyCut) {
            cells.sort((a, b) -> cmpCell(a.x, a.y, a.z, b.x, b.y, b.z, ox, oy, oz));
            walk.cellCount = cells.size();
            long reserveNs = Math.min(PUBLISH_RESERVE_NS, Math.max(0L, walk.boundAt - walk.clock.nanoTime()) / 2);
            long fineDeadlineNs = walk.boundMs > 0 ? walk.boundAt - reserveNs : Long.MAX_VALUE / 4;
            boolean lockstep = batchCells(walk.boundMs) == 1;
            int per = batchCells(walk.boundMs);
            int i = 0;
            int batches = 0;
            String stop = "";
            int stopCell = -1;
            long waitStartNs = walk.clock.nanoTime();
            while (i < cells.size()) {
                if (walk.cancelling) { stop = STOP_CANCELLED; stopCell = i; partial = true; break; }
                if (walk.boundSpent()) { stop = STOP_BOUND; stopCell = i; partial = true; break; }
                if (nearest.size() >= top) {
                    double nth = nthNearest(nearest, top);
                    CellRef next = cells.get(i);
                    if (Math.sqrt((double) CoarseQuery.minCellD2(next.x, next.z, ox, oz)) > nth) {
                        stop = STOP_TOP;
                        stopCell = i;
                        break;
                    }
                }
                // Lockstep: a route walk posts at most one cell per server tick.
                // The first wait of a pass runs immediately (the tally pass may
                // have taken longer than a tick); every later wait is measured
                // from the previous wait's answer, so a slow tick never
                // accumulates a queue of cells at the head of the queue.
                if (lockstep && batches > 0) {
                    long left = waitStartNs + LOCKSTEP_TICK_NS - walk.clock.nanoTime();
                    if (left > 0L) {
                        long sleep = Math.min(left, 5_000_000L);
                        try { Thread.sleep(sleep / 1_000_000L, (int) (sleep % 1_000_000L)); }
                        catch (InterruptedException ie) { Thread.currentThread().interrupt(); }
                        continue;
                    }
                }
                int end = Math.min(cells.size(), i + per);
                walk.nextLb = Math.sqrt((double) CoarseQuery.minCellD2(cells.get(i).x, cells.get(i).z, ox, oz));
                Map<String, Kind> hits = fineReadCells(walk, cells.subList(i, end), oy, oz, fineDeadlineNs);
                if (hits == null) {
                    stop = walk.boundSpent() ? STOP_BOUND : STOP_CANCELLED;
                    stopCell = i;
                    partial = true;
                    break;
                }
                waitStartNs = walk.clock.nanoTime();
                batches++;
                for (Map.Entry<String, Kind> e : hits.entrySet()) {
                    Kind cur = nearest.get(e.getKey());
                    if (cur == null || e.getValue().dist() < cur.dist()) nearest.put(e.getKey(), e.getValue());
                }
                i = end;
            }
            walk.stopCell = stopCell;
            walk.batches = batches;
            boolean spent = walk.boundSpent();
            if ((spent || walk.cancelling) && !partial) partial = true;
            walk.nextLbValue = stopCell >= 0 && stopCell < cells.size()
                    ? String.format(java.util.Locale.ROOT, "%.1f", walk.nextLb) : "";
            String next;
            if (STOP_TOP.equals(stop)) next = "top-n";
            else if (stopCell >= 0 && stopCell < cells.size()) next = walk.nextLbValue;
            else next = "none";
            Answer a = buildAnswer(nearest, counts, partial, walk.requestedRadius, r, ox, oy, oz,
                    elapsedMs(walk, t0), walk.top, unloaded[0]);
            // The end path: the walk's own bound vs the handler's cancel vs a
            // complete answer.
            if (walk.cancelling) walk.path = PATH_CANCELLED;
            else if (partial) {
                walk.path = PATH_PARTIAL_AT_NEAREST;
                // The partial published at the walk's own bound (run 13
                // §12h.3): when the handler's await runs out just before the
                // future is completed, the handler still answers 200 with it.
                walk.publishAtBound(a);
            } else walk.path = PATH_COMPLETE;
            return endTrace(walk, t0, a, counts, cells.size(), i, batches, unloaded[0], r, next, stop, stopCell);
        }

        // The tally pass was cut short (bound, cancel, or a partial without
        // reaching the nearest pass): no fine read happened.
        if (!partial) partial = true;
        boolean cancelled = walk.cancelling;
        Answer a = buildAnswer(nearest, counts, true, walk.requestedRadius, r, ox, oy, oz,
                elapsedMs(walk, t0), walk.top, unloaded[0]);
        publishIfProgress(walk, nearest, counts, r, oy, oz, t0, unloaded[0]);
        if (!cancelled) walk.publishAtBound(a);
        walk.path = cancelled ? PATH_CANCELLED : PATH_PARTIAL_AT_TALLY;
        walk.stopCell = -1;
        return endTrace(walk, t0, a, counts, cells.size(), 0, 0, unloaded[0], r, "none", cancelled ? STOP_CANCELLED : STOP_BOUND, -1);
    }

    private static long elapsedMs(SightWalk walk, long t0) {
        return Math.max(1L, (walk.clock.nanoTime() - t0) / 1_000_000L);
    }

    /**
     * Record the walk's end text and trace keys on the walk (when its answer
     * completes) and return the answer. The path is already set by the caller;
     * the outcome names whether the walk finished its extent, was cut short by
     * its own bound (partial), or was expired by the handler (cancel).
     */
    private static Answer endTrace(SightWalk walk, long t0, Answer a, Map<String, Long> counts,
                                   int cellsTotal, int cellsDone, int batches, int unloaded,
                                   int radius, String next, String stop, int stopCell) {
        long ms = elapsedMs(walk, t0);
        String stopText = stop.isEmpty() ? "none" : stop;
        walk.endText = "ms=" + ms + " radius=" + radius + " cells=" + cellsTotal + " done=" + cellsDone
                + " batches=" + batches + " kinds=" + a.kinds().size() + " counts=" + counts.size()
                + " unloaded=" + unloaded + " partial=" + a.partial() + " stop=" + stopText + "@" + stopCell
                + " next=" + next;
        String outcome = walk.cancelling ? OUTCOME_CANCELLED
                : (a.partial() ? OUTCOME_PARTIAL : OUTCOME_COMPLETE);
        Map<String, Object> m = new java.util.LinkedHashMap<>();
        m.put(TRACE_WALK_PATH, walk.path);
        m.put(TRACE_WALK_OUTCOME, outcome);
        m.put(TRACE_BATCH_WAIT, walk.waitOutcome.isEmpty() ? "none" : walk.waitOutcome);
        m.put(TRACE_END, walk.endText);
        return walk.finish(a, m);
    }

    /** The {@code k}-th smallest confirmed nearest distance (1-based k), or +inf when fewer. */
    private static double nthNearest(Map<String, Kind> nearest, int k) {
        double[] ds = new double[nearest.size()];
        int n = 0;
        for (Kind h : nearest.values()) ds[n++] = h.dist();
        java.util.Arrays.sort(ds);
        return n >= k ? ds[k - 1] : Double.POSITIVE_INFINITY;
    }

    /** A packed 8³-cell origin key for dedupe across straddling cubes. */
    private static long cellKey(int x, int y, int z) {
        return ((long) (x >> 3) & 0x1FFFFFL) << 42 | ((long) (y >> 3) & 0x1FFFFFL) << 21
                | ((long) (z >> 3) & 0x1FFFFFL);
    }

    private static void publishIfProgress(SightWalk walk, Map<String, Kind> nearest,
                                          Map<String, Long> counts, int r, int oy, int oz, long t0, int unloaded) {
        if (nearest.isEmpty() && counts.isEmpty()) return; // nothing walked: 503 stays
        long ms = Math.max(1L, (walk.clock.nanoTime() - t0) / 1_000_000L);
        walk.publishPartial(buildAnswer(nearest, counts, true, walk.requestedRadius, r,
                walk.originX, oy, oz, ms, walk.top, unloaded));
    }

    /** Whether any block column of the 8³ cell lies in the shell block ring (prev, s]. */
    private static boolean cellInShellRing(CellRef c, int ox, int oz, int s, int prev) {
        int d = ShellGeometry.chebyshevXZ(c.x, c.z, ox, oz);
        // The 8³ cell spans d-7..d+7 in Chebyshev distance to the origin at
        // most: in-ring when its nearest column is <= s and its farthest
        // column is > prev.
        int nearest = Math.max(0, d - 7);
        int farthest = d + 7;
        return nearest <= s && farthest > prev;
    }

    /**
     * The bounded fine read of a batch of occupied 8³ cells ({@link
     * #batchCells(long)} of them; 1 on a route walk): their positions posted
     * as one kind task, awaited until the tick answers it, the walk is
     * cancelled, or the walk's own bound (less the publish reserve) arrives —
     * then the task is cancelled and withdrawn and the drain drops a queued
     * task already cancelled, so a withdrawn cell is never read. Returns the
     * nearest position of each kind present in the batch (the first hit of
     * each position is replaced by any closer one), or null when the walk was
     * cancelled or its bound arrived first.
     */
    private static Map<String, Kind> fineReadCells(SightWalk walk, List<CellRef> cells, int oy, int oz,
                                                   long fineDeadlineNs) {
        int n = cells.size() * CELL_POSITIONS;
        int[] xs = new int[n], ys = new int[n], zs = new int[n];
        int k = 0;
        for (CellRef c : cells) {
            for (int dx = 0; dx < 8; dx++) {
                for (int dy = 0; dy < 8; dy++) {
                    for (int dz = 0; dz < 8; dz++) {
                        xs[k] = c.x + dx;
                        ys[k] = c.y + dy;
                        zs[k] = c.z + dz;
                        k++;
                    }
                }
            }
        }
        KindFineTask task = new KindFineTask(walk.probe, xs, ys, zs);
        walk.maxPostedPositions = Math.max(walk.maxPostedPositions, n);
        if (walk.fineQueue == null) {
            // The synchronous run (no tick hook): read the batch inline, no queue.
            if (!task.runBatch(Long.MAX_VALUE)) throw new IllegalStateException("inline batch cut short");
            walk.waitOutcome = WAIT_ANSWERED;
            return batchHits(walk, task, xs, ys, zs, oy, oz);
        }
        walk.currentFine = task;
        walk.fineQueue.post(task);
        // The bound check (not the clock): a batch parked past the walk's
        // bound returns null here, so the walk publishes its partial at its
        // own bound instead of parking until the handler expires it (the 503
        // class: run 1's sight send-back A was the await handed walk.clock).
        String[] kinds = task.awaitBatchUntil(boundCheck(walk, fineDeadlineNs));
        if (kinds == null) {
            task.cancel();
            walk.fineQueue.withdraw(task);
            walk.currentFine = null;
            walk.waitOutcome = task.boundExpired ? WAIT_BOUND
                    : (walk.isCancelling() ? WAIT_STALL : WAIT_CANCELLED);
            return null;
        }
        walk.waitOutcome = WAIT_ANSWERED;
        walk.currentFine = null;
        return hitsFromKinds(walk, kinds, xs, ys, zs, oy, oz);
    }

    private static Map<String, Kind> batchHits(SightWalk walk, KindFineTask task, int[] xs, int[] ys, int[] zs,
                                               int oy, int oz) {
        return hitsFromKinds(walk, task.snapshotKinds(), xs, ys, zs, oy, oz);
    }

    private static Map<String, Kind> hitsFromKinds(SightWalk walk, String[] kinds, int[] xs, int[] ys, int[] zs,
                                                   int oy, int oz) {
        Map<String, Kind> out = new HashMap<>();
        for (int i = 0; i < kinds.length; i++) {
            String kind = kinds[i];
            if (kind == null || kind.isEmpty()) continue;
            double d = Math.sqrt(dist2(xs[i], ys[i], zs[i], walk.originX, oy, oz));
            Kind cur = out.get(kind);
            if (cur == null || d < cur.dist()) {
                out.put(kind, new Kind(kind, xs[i], ys[i], zs[i], d, 0));
            }
        }
        return out;
    }

    private static final class CellRef {
        final int x, y, z;
        CellRef(int x, int y, int z) { this.x = x; this.y = y; this.z = z; }
    }

    /**
     * Assemble the answer: kinds with a confirmed nearest hit only (api-http
     * Bot Sight Route: "an entry whose nearest is null is NOT emitted — a
     * tallied kind with no confirmed nearest hit has no entry"), ordered by
     * nearest distance ascending, ties by kind id, capped at {@code top}
     * (1..12).
     */
    private static Answer buildAnswer(Map<String, Kind> nearest, Map<String, Long> counts,
                                      boolean partial, int requestedRadius, int radius,
                                      int ox, int oy, int oz, long ms, int top, int unloaded) {
        List<Kind> withNearest = new ArrayList<>();
        for (Map.Entry<String, Kind> e : nearest.entrySet()) {
            Kind h = e.getValue();
            long count = counts.getOrDefault(e.getKey(), 0L);
            withNearest.add(new Kind(h.kind(), h.x(), h.y(), h.z(), h.dist(), Math.max(count, 0L)));
        }
        withNearest.sort(Comparator.comparingDouble(Kind::dist).thenComparing(Kind::kind));
        List<Kind> out = new ArrayList<>();
        int cap = Math.max(1, Math.min(MAX_TOP, top));
        for (Kind h : withNearest) {
            if (out.size() >= cap) break;
            out.add(h);
        }
        return new Answer(out, partial, radiusClamped(requestedRadius), radius, ox, oy, oz, ms, unloaded);
    }
}

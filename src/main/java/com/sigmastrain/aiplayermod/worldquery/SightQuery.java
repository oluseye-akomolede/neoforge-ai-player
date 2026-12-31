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
                        lock.notifyAll();
                        return null;
                    }
                    long slice = Math.max(1_000_000L, Math.min(25_000_000L, next - System.nanoTime()));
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
        volatile boolean cancelled;
        volatile Answer partialAnswer;
        volatile KindFineTask currentFine;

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

        /** The walk's best partial answer so far (a cancelled walk publishes nothing further). */
        void publishPartial(Answer a) {
            if (!cancelled) partialAnswer = a;
        }

        /**
         * Expire at the caller's await: cancels any queued fine task, stops
         * the worker, completes the future exceptionally, and returns whether
         * a fine read was still queued for the tick (the 503 "in_progress"
         * reason; false when the worker was still walking with nothing queued).
         */
        public boolean expire() {
            KindFineTask t0 = currentFine;
            boolean inProgress = t0 != null && !t0.drained && !t0.answered;
            cancelled = true;
            KindFineTask t = currentFine;
            if (t != null) t.cancel();
            future.completeExceptionally(new QueryEngine.Expired());
            return inProgress;
        }

        boolean boundSpent() {
            return boundMs > 0 && clock.nanoTime() >= boundAt;
        }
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

    private static Answer walk(SightWalk walk) {
        int r = clampRadius(walk.requestedRadius);
        int[] shells = shellSequence(r);
        int ox = walk.originX, oy = walk.originY, oz = walk.originZ;
        long t0 = walk.clock.nanoTime();

        // Rough counts: the sum of the tallies of every walked cube, keyed by
        // kind. A cube is counted ONCE (a straddling cube listed by two shells
        // is not double-counted).
        Map<String, Long> counts = new TreeMap<>();
        Map<String, Kind> nearest = new HashMap<>();
        java.util.Set<WorldQueryStore.Key> counted = new java.util.HashSet<>();
        boolean partial = false;
        int prev = 0;
        int[] unloaded = {0};

        WorldQueryStore.MaskSnapshot snap = walk.store.maskSnapshot();
        shellLoop:
        for (int si = 0; si < shells.length; si++) {
            if (walk.cancelled) { partial = true; break; }
            if (walk.boundSpent()) {
                partial = true;
                publishIfProgress(walk, nearest, counts, r, oy, oz, t0, unloaded[0]);
                break;
            }
            int s = shells[si];
            java.util.List<int[]> ring = ShellGeometry.ringCubeCoords(ox, oz, s, prev);
            // Collect the occupied cells of this shell's cubes, in distance order.
            java.util.List<CellRef> cells = new java.util.ArrayList<>();
            boolean unknownInShell = false;
            for (int[] c : ring) {
                if (walk.cancelled || walk.boundSpent()) { partial = true; break; }
                CoarseCube cube = snap.anyCube(c[0], c[1], c[2]);
                if (cube == null) {
                    // Not built / pending / unknown columns: unknown, never absence.
                    unknownInShell = true;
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
                    // Keep only block columns inside the shell's block ring.
                    cells.add(new CellRef(o[0], o[1], o[2]));
                }
            }
            if (partial) {
                publishIfProgress(walk, nearest, counts, r, oy, oz, t0, unloaded[0]);
                break;
            }
            cells.sort((a, b) -> cmpCell(a.x, a.y, a.z, b.x, b.y, b.z, ox, oy, oz));
            // Nearest-first fine reads: still only the cells that are in this
            // shell's block ring (a straddling cube lists cells of the inner
            // shell too, which were already read by that shell — skip those by
            // the shell filter below).
            for (CellRef c : cells) {
                if (walk.cancelled) { partial = true; break shellLoop; }
                if (walk.boundSpent()) {
                    partial = true;
                    publishIfProgress(walk, nearest, counts, r, oy, oz, t0, unloaded[0]);
                    break shellLoop;
                }
                // A cell whose 8³ footprint has no column within the ring of
                // this shell belongs to an earlier shell: skip it (its cube
                // straddles the border and this shell would re-read it).
                if (!cellInShellRing(c, ox, oz, s, prev)) continue;
                Map<String, Kind> hits = fineReadCell(walk, c, oy, oz);
                if (hits == null) {
                    partial = true;
                    publishIfProgress(walk, nearest, counts, r, oy, oz, t0, unloaded[0]);
                    break shellLoop;
                }
                for (Map.Entry<String, Kind> e : hits.entrySet()) {
                    nearest.putIfAbsent(e.getKey(), e.getValue());
                }
            }
            if (unknownInShell) partial = true;
            // A partial answer after each finished shell (best so far).
            if (partial) {
                publishIfProgress(walk, nearest, counts, r, oy, oz, t0, unloaded[0]);
                break;
            }
            prev = s;
        }

        long ms = Math.max(1L, (walk.clock.nanoTime() - t0) / 1_000_000L);
        return buildAnswer(nearest, counts, partial, walk.requestedRadius, r, ox, oy, oz, ms, walk.top, unloaded[0]);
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
     * The bounded fine read of one occupied 8³ cell: the kinds at its
     * positions, returned as the nearest-of-each-kind hits (first hit in the
     * cell's own scanning order) plus the kinds present. Returns null when the
     * walk was cancelled or its bound arrived before the batch answered.
     */
    private static Map<String, Kind> fineReadCell(SightWalk walk, CellRef c, int oy, int oz) {
        // 8³ = 512 positions. Positions are read in a fixed order; the first
        // position of a kind in the cell is not necessarily the cell's nearest
        // to the origin, so a hit of a kind already seen in THIS cell at a
        // closer distance replaces it.
        int n = 8 * 8 * 8;
        int[] xs = new int[n], ys = new int[n], zs = new int[n];
        int k = 0;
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
        KindFineTask task = new KindFineTask(walk.probe, xs, ys, zs);
        walk.currentFine = task;
        walk.fineQueue.post(task);
        String[] kinds = task.awaitBatchUntil(walk.clock);
        if (kinds == null) {
            task.cancel();
            walk.fineQueue.withdraw(task);
            walk.currentFine = null;
            return null;
        }
        walk.currentFine = null;
        Map<String, Kind> out = new HashMap<>();
        for (int i = 0; i < n; i++) {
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

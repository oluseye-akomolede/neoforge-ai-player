package com.sigmastrain.aiplayermod.worldquery;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Pure-Java coarse-to-fine query over a set of coarse cubes (design §5).
 *
 * <p>Walks the shells of {@link ShellGeometry#shellSequence} and for each
 * shell collects the 64³ cubes of the ring (box(s) minus box(prev)). Per
 * target id the coarse masks of those cubes select candidate 8³ cells; only
 * the candidate cells are read at block resolution through {@link FineProbe},
 * and a hit is reported only when the live block states confirm a block of
 * the target inside the shell's block ring.
 *
 * <p>Load state: a cube with no loaded chunk column is counted in the shell's
 * {@code unloaded} and contributes no candidates (unknown, not absent); a
 * mixed cube is read from its loaded columns, counted as {@code unloaded: 1}
 * and as {@code unloaded_mixed}; a fully loaded cube with no mask bit is an
 * absent cube.
 *
 * <p>A cube a shell has not built yet ({@link CubeProvider} returns
 * {@code null} and {@link PendingProbe} says pending) makes the shell answer
 * {@code built:false}, not a false {@code none}.
 */
public final class CoarseQuery {

    /** One fine hit confirmed by the live block states. */
    public record Hit(int x, int y, int z, double dist, int shell, boolean fromSaved) {
        /** A hit with no saved-data mark (the live read confirmed it, or the caller does not distinguish). */
        public Hit(int x, int y, int z, double dist, int shell) {
            this(x, y, z, dist, shell, false);
        }
    }

    /**
     * One shell's answer for one target. {@code neverGenerated} is the number
     * of cubes in the shell whose columns were never generated (no saved data):
     * finished-and-empty, counted for the caller but not pending.
     */
    public record ShellHit(int radius, Hit nearest, int hits, int unloaded, int unloadedMixed,
                           long bytes, int ms, boolean built, boolean pending, int neverGenerated,
                           int unreadable) {
        /** Back-compat constructor without the unreadable count. */
        public ShellHit(int radius, Hit nearest, int hits, int unloaded, int unloadedMixed,
                        long bytes, int ms, boolean built, boolean pending, int neverGenerated) {
            this(radius, nearest, hits, unloaded, unloadedMixed, bytes, ms, built, pending, neverGenerated, 0);
        }
        /** Back-compat constructor without the never-generated count. */
        public ShellHit(int radius, Hit nearest, int hits, int unloaded, int unloadedMixed,
                        long bytes, int ms, boolean built, boolean pending) {
            this(radius, nearest, hits, unloaded, unloadedMixed, bytes, ms, built, pending, 0, 0);
        }
    }

    /** One target's whole answer. */
    public record TargetResult(String target, Hit nearest, int firstShell, int hits,
                               List<ShellHit> shells, boolean built) {}

    /**
     * The whole answer. {@code pendingAny} is true when some shell answered
     * pending; {@code cutOff} is true when the time bound ended the walk (a
     * partial answer: the caller discards it and falls back to its scan).
     */
    public record Answer(Map<String, TargetResult> targets, long plainBytes, int ms,
                         boolean radiusClamped, boolean pendingAny, boolean cutOff,
                         boolean partial) {
        public Answer(Map<String, TargetResult> targets, long plainBytes, int ms,
                      boolean radiusClamped) {
            this(targets, plainBytes, ms, radiusClamped, false, false, false);
        }

        /**
         * Back-compat constructor without the partial flag (run 13 §12h.3).
         * Run 13c: a cut-off answer is partial (the completeness rule), so
         * cutOff implies partial; a non-cut-off caller states it explicitly.
         */
        public Answer(Map<String, TargetResult> targets, long plainBytes, int ms,
                      boolean radiusClamped, boolean pendingAny, boolean cutOff) {
            this(targets, plainBytes, ms, radiusClamped, pendingAny, cutOff, cutOff);
        }
    }

    /** A walk's best answer so far, published after every shell (run 13 §12h.3). */
    public record Partial(Answer answer) {}

    /** Provider of the coarse cube at a coordinate for {@code targets}, or null when not built. */
    @FunctionalInterface
    public interface CubeProvider {
        CoarseCube cube(int cx, int cy, int cz, String[] targets);
    }

    /**
     * Reads live block states at block resolution: the block id at
     * {@code (x, y, z)} or {@code null} when the position is in an unloaded
     * chunk. Called only for candidate 8³ cells.
     */
    @FunctionalInterface
    public interface FineProbe {
        String blockAt(int x, int y, int z);
    }

    /**
     * Live fine layer for the direct query path: compares the block state at
     * {@code (x, y, z)} against a target index (the caller's target table)
     * without formatting a registry-key string per block position. A position
     * in an unloaded chunk returns {@code false}.
     */
    @FunctionalInterface
    public interface FineMatch {
        boolean isTarget(int x, int y, int z, int targetIndex);

        /**
         * Run a whole cell's candidate comparisons at once (run 8 §12d.2,
         * task 8.6): the off-thread walk posts ONE batch task per cell so
         * the tick's drain executes the cell's reads under the 2 ms budget
         * instead of one read per tick. The default answers each position by
         * {@link #isTarget} in order, so an implementation without batching
         * behaves exactly as before; the worker-side deferred match overrides
         * it to post a single batch task.
         *
         * @param xs,ys,zs the candidate positions (same length)
         * @param targetIndex the target index
         * @return one boolean per candidate, in order
         */
        default boolean[] isTargetBatch(int[] xs, int[] ys, int[] zs, int targetIndex) {
            boolean[] out = new boolean[xs.length];
            for (int i = 0; i < xs.length; i++) out[i] = isTarget(xs[i], ys[i], zs[i], targetIndex);
            return out;
        }

        /**
         * Whether the match at this position was confirmed from the chunk's
         * saved data rather than from a live read (run 9 §12e.1: an unloaded
         * chunk's hit is reported from saved data without loading it). Asked
         * only for a position {@link #isTarget} confirmed, on the same thread
         * that ran the read. The default is a live read.
         */
        default boolean isSaved(int x, int y, int z) {
            return false;
        }

        /**
         * Batch form of {@link #isSaved}: fills the first {@code savedOut.length}
         * positions and returns it. The position arrays may be a larger buffer
         * (the 8³ cell: 512 slots) with only the first {@code savedOut.length}
         * entries in use, so the loop is bounded by {@code savedOut.length}, not
         * by {@code xs.length}. The default answers each position by
         * {@link #isSaved}; an implementation that batches its reads overrides
         * it to carry the source with the batch answer.
         */
        default boolean[] isSavedBatch(int[] xs, int[] ys, int[] zs, boolean[] savedOut) {
            int m = Math.min(savedOut.length, Math.min(xs.length, Math.min(ys.length, zs.length)));
            for (int i = 0; i < m; i++) savedOut[i] = isSaved(xs[i], ys[i], zs[i]);
            return savedOut;
        }

        /**
         * Run 11 B2 (design §12f.2): the fine cells one fine round-trip may
         * carry for this match. 1 for a live read (every cell is its own
         * round-trip); the walk's deferred match raises it (1024 cells) so a
         * shell's live candidate cells go in ONE batched task.
         */
        default int maxBatchCells() {
            return 1;
        }

        /**
         * Run 12 (design §12g.2, task 11.3/11.4): the in-ring positions ONE
         * fine round-trip may carry for this match — the read cap. A cell
         * carries up to 512 positions (8 y-levels × up to 64 in-ring (x, z)),
         * so the cell-count cap alone could carry 1024 × 512 = 524,288
         * position reads in one task (measured live: 1.7–2.7 ns per position
         * read, so ~1 s of a 2 ms tick budget). A positive value caps the
         * group by the positions it will actually carry; {@code 0} or less
         * means no position cap (the cell cap alone; every pre-run-12 match
         * and the unit-test lambdas).
         */
        default int maxBatchPositions() {
            return 0;
        }

        /**
         * Run 11 B1 (design §12f.2): whether this match knows which chunks
         * are loaded (the production {@code fineFor} does; a bare test lambda
         * does not). Only a match that knows may take the worker-side
         * saved-cube path for a cold cube: taking it without knowing would
         * answer a cold cube from the column store even when its chunks are
         * loaded (a loaded chunk is read live, spec R-12f.4).
         */
        default boolean knowsLoadedChunks() {
            return false;
        }

        /**
         * The already-loaded view of the fine cell at (x, y, z): the chunk
         * column {@code (x>>4, z>>4)}. May be called on the worker thread:
         * the implementation must be a thread-safe already-loaded lookup
         * (production: {@code ServerLevel.hasChunk}).
         */
        default boolean chunkLoaded(int chunkX, int chunkZ) {
            return false;
        }
    }

    /** Monotonic clock for the query's time bound; {@code nanoTime} when absent. */
    @FunctionalInterface
    public interface Ticker {
        long nanoTime();
    }

    /**
     * Run 11 A (design §12f.1): the walk's options. {@code startedNs} is the
     * walk's bound origin on the same clock the caller waits on (the issuing
     * thread's {@code System.nanoTime()}); 0 means "start now" (the walk's
     * first clock read). {@code cancel} is polled next to the walk's bound
     * checks: a cancelled walk stops at its next check without running further
     * reads.
     */
    public static final class Options {
        public final long startedNs;
        public final java.util.function.BooleanSupplier cancel;
        /** True when {@code startedNs} is the origin even if its value is 0 (a
         *  zero-based test clock: the origin itself read 0). */
        public final boolean hasStart;
        /** Run 13 §12h.3: receives the walk's best partial answer after every
         *  shell it completes (null = no sink). Never called from the walk's
         *  own final assembly. */
        public final java.util.function.Consumer<Answer> partialSink;

        public Options(long startedNs, java.util.function.BooleanSupplier cancel) {
            this(startedNs, cancel, startedNs != 0L, null);
        }

        private Options(long startedNs, java.util.function.BooleanSupplier cancel, boolean hasStart,
                        java.util.function.Consumer<Answer> partialSink) {
            this.startedNs = startedNs;
            this.cancel = cancel;
            this.hasStart = hasStart;
            this.partialSink = partialSink;
        }

        /** Options anchored at {@code startedNs} on the caller's clock, even
         *  when that value is 0. */
        public static Options at(long startedNs, java.util.function.BooleanSupplier cancel) {
            return new Options(startedNs, cancel, true, null);
        }

        /** Options as {@link #at}, with a sink that receives the walk's best
         *  partial answer after every completed shell (run 13 §12h.3). */
        public static Options at(long startedNs, java.util.function.BooleanSupplier cancel,
                                 java.util.function.Consumer<Answer> partialSink) {
            return new Options(startedNs, cancel, true, partialSink);
        }

        public static final Options NONE = new Options(0L, null);
    }

    /**
     * Run 11 B1 (design §12f.2): the fine cells of a walk whose columns are
     * not loaded, answered on the worker from their saved data (the
     * {@link GhostSource.ColumnStore}, never the server thread) and marked
     * {@code "source":"saved"}. {@code matches} fills {@code out[i]} for the
     * first {@code out.length} positions {@code xs[i], ys[i], zs[i]} and
     * returns it. The position arrays may be a 512-slot buffer with only the
     * first {@code out.length} entries in use (the rest are zero fillers), so
     * the loop is bounded by {@code out.length}, not {@code xs.length}.
     */
    @FunctionalInterface
    public interface SavedCells {
        boolean[] matches(int[] xs, int[] ys, int[] zs, int targetIndex, boolean[] out);

        /** Whether the position at (x, y, z) was confirmed from saved data (only asked for a hit). */
        default boolean isSaved(int x, int y, int z) { return true; }
    }

    /**
     * Run 11 B1 (design §12f.2): the saved-data reads of one walk, on the
     * worker thread, through the column store's own landing (so the index
     * build may reuse the result): a column already READY answers at once; a
     * column unknown or PENDING is requested and the walk parks on the store's
     * change signal until it settles or the walk's bound/cancel ends.
     */
    public static final class SavedReader implements SavedCells {
        private final GhostSource.ColumnStore colStore;
        private final String[] targets;
        private final WorldQueryStore store;
        private final CoarseQuery.Ticker clock;
        private final long deadline;
        private final java.util.function.BooleanSupplier cancel;

        public SavedReader(GhostSource.ColumnStore colStore, String[] targets, WorldQueryStore store,
                           CoarseQuery.Ticker clock, long deadline, java.util.function.BooleanSupplier cancel) {
            this.colStore = colStore;
            this.targets = targets;
            this.store = store;
            this.clock = clock;
            this.deadline = deadline;
            this.cancel = cancel;
        }

        @Override
        public boolean[] matches(int[] xs, int[] ys, int[] zs, int t, boolean[] out) {
            java.util.Arrays.fill(out, false);
            if (colStore == null) return out;
            // Group by column (chunk): one saved-data read per column per cell.
            java.util.Map<Integer, java.util.List<Integer>> byCol = new java.util.LinkedHashMap<>();
            int m = Math.min(out.length, Math.min(xs.length, Math.min(ys.length, zs.length)));
            for (int i = 0; i < m; i++) {
                int cx = xs[i] >> 4, cz = zs[i] >> 4;
                int key = (cx << 16) ^ (cz & 0xFFFF);
                byCol.computeIfAbsent(key, k -> new java.util.ArrayList<>()).add(i);
            }
            for (java.util.List<Integer> bucket : byCol.values()) {
                int i0 = bucket.get(0);
                int cx = xs[i0] >> 4, cz = zs[i0] >> 4;
                GhostSource.State st = savedState(cx, cz);
                if (st == null) continue;
                for (int i : bucket) {
                    if (st.status() == GhostSource.Status.READY
                            && WorldQueryService.savedTarget(st, ys[i], xs[i], zs[i], targets, t)) {
                        out[i] = true;
                    }
                }
            }
            return out;
        }

        @Override
        public boolean isSaved(int x, int y, int z) { return true; }

        /** The settled saved state of the column (cx, cz), reading it on this (worker) thread when needed; null when unknown/unreadable/out of bound. */
        private GhostSource.State savedState(int cx, int cz) {
            GhostSource.State st = colStore.state(cx, cz);
            if (st == null) return null;
            if (st.status() != GhostSource.Status.PENDING) return st;
            colStore.request(cx, cz, targets);
            long gen0 = store.changeGenNow();
            long gen = gen0;
            for (;;) {
                st = colStore.state(cx, cz);
                if (st != null && st.status() != GhostSource.Status.PENDING) return st;
                if (cancel != null && cancel.getAsBoolean()) return null;
                long remaining = deadline == Long.MAX_VALUE ? Long.MAX_VALUE : deadline - clock.nanoTime();
                if (remaining <= 0L) return null;
                long slice = Math.min(remaining, 25_000_000L);
                store.waitForChange(gen, java.util.Collections.emptyMap(), slice);
                gen = store.changeGenNow();
            }
        }
    }

    /**
     * Elapsed-time observer for one query call: its wall clock and the count
     * of live fine reads. The cost tests assert on these counters, not on wall
     * time.
     */
    public static final class Stats {
        private long blockReads;
        private int shellsScanned;
        private boolean cutOff;

        public long blockReads() { return blockReads; }
        public int shellsScanned() { return shellsScanned; }
        public boolean cutOff() { return cutOff; }
        void addRead() { blockReads++; }
        void addReads(int n) { blockReads += n; }
        void shell() { shellsScanned++; }
        void cut() { cutOff = true; }
    }

    /**
     * Whether a cube a provider returned null for is still waiting for its
     * build. Run 9 §12e.1: the walk's probe may WAIT (inside the walk's bound)
     * for a pending ring to settle before answering it pending; {@code ring}
     * is the ring's cube coordinates, each an {@code int[]{cx, cy, cz}} a
     * caller may clone.
     */
    @FunctionalInterface
    public interface PendingProbe {
        boolean pending(int cx, int cy, int cz, int shellRadius);

        /**
         * Run 9 §12e.1: the walk's anchored start time and bound, handed to
         * the probe once at the start of the walk. The probe must not call
         * the raw ticker before the walk does: a ticker may be one-shot (its
         * first read is the start, the next is already spent), and the
         * probe's bound has to be relative to the SAME start the walk used.
         */
        default void walkBound(long t0Ns, long boundNs) {}

        /** The anchored clock of the walk (the raw ticker after its first read). */
        default long nowNs() { return System.nanoTime(); }

        /**
         * Run 9 §12e.1: whether this ring is pending, waiting inside the walk's
         * bound. Default: the single-cube probe on each cube's coordinates.
         */
        default boolean ringPending(java.util.List<int[]> ring, int shellRadius) {
            for (int[] c : ring) {
                if (waitable(c[0], c[1], c[2], shellRadius)) return true;
            }
            return false;
        }

        /**
         * Run 9 §12e.1: pending AND something to wait on (queued, in progress,
         * dirty rebuild, unknown column read in flight or due). A cube pending
         * with nothing reading it is not waited on. Default: the pending probe.
         */
        default boolean waitable(int cx, int cy, int cz, int shellRadius) {
            return pending(cx, cy, cz, shellRadius);
        }
    }

    private CoarseQuery() {}

    /**
     * Candidate 8³ cell with its squared distance bounds from the origin:
     * {@code minD2} is the squared distance of the cell's nearest point in XZ
     * (a lower bound on any hit inside it), {@code maxD2} the farthest.
     */
    private record Cand(CoarseCube cube, int cell, int ox, int oy, int oz, long minD2, long maxD2) {}

    /**
     * Squared distance of the cell's nearest point in XZ: a lower bound on any
     * hit in it (0 when the cell spans the origin axis). The cell's x range is
     * {@code [ox, ox+7]}: entirely left → {@code originX - (ox+7)}; entirely
     * right → {@code ox - originX}.
     */
    static long minCellD2(int ox, int oz, int originX, int originZ) {
        int dx = ox + 7 < originX ? originX - (ox + 7) : (ox > originX ? ox - originX : 0);
        int dz = oz + 7 < originZ ? originZ - (oz + 7) : (oz > originZ ? oz - originZ : 0);
        return (long) dx * dx + (long) dz * dz;
    }

    /** Squared distance of the cell's farthest point in XZ: an upper bound on any hit in it. */
    static long maxCellD2(int ox, int oz, int originX, int originZ) {
        int a = ox - originX, b = ox + 7 - originX;
        int dx = Math.max(Math.abs(a), Math.abs(b));
        int c = oz - originZ, d = oz + 7 - originZ;
        int dz = Math.max(Math.abs(c), Math.abs(d));
        return (long) dx * dx + (long) dz * dz;
    }

    /** Squared XZ distance of an exact position (design uses the Euclidean distance). */
    static long d2(int x, int z, int originX, int originZ) {
        long dx = x - originX, dz = z - originZ;
        return dx * dx + dz * dz;
    }

    /**
     * Run a query with no time bound and the string probe (tests, small
     * fixtures).
     */
    public static Answer run(int originX, int originZ, int startRadius, String[] targets,
                             CubeProvider provider, FineProbe fine, PendingProbe pending) {
        return run(originX, originZ, startRadius, targets, provider,
                (x, y, z, t) -> targets[t].equals(fine.blockAt(x, y, z)), pending, 0L, null, null);
    }

    /**
     * Run a query with a string probe and an optional time bound. The bound is
     * an elapsed-time bound (from the call's start; {@code 0} = none): the
     * shell walk stops when it is spent and the answer is marked
     * {@code shellcut} (a partial answer the caller must discard — never a
     * "none").
     */
    public static Answer run(int originX, int originZ, int startRadius, String[] targets,
                             CubeProvider provider, FineProbe fine, PendingProbe pending,
                             long boundMs) {
        return run(originX, originZ, startRadius, targets, provider,
                (x, y, z, t) -> targets[t].equals(fine.blockAt(x, y, z)), pending, boundMs, null, null);
    }

    /** Run with a Block-compare fine layer. */
    public static Answer runMatched(int originX, int originZ, int startRadius, String[] targets,
                                    CubeProvider provider, FineMatch fine, PendingProbe pending) {
        return run(originX, originZ, startRadius, targets, provider, fine, pending, 0L, null, null);
    }

    /** Run with a Block-compare fine layer and a time bound (milliseconds, 0 = none). */
    public static Answer runMatched(int originX, int originZ, int startRadius, String[] targets,
                                    CubeProvider provider, FineMatch fine, PendingProbe pending,
                                    long boundMs) {
        return run(originX, originZ, startRadius, targets, provider, fine, pending, boundMs, null, null);
    }

    /**
     * The one query implementation.
     *
     * <p>Read-cost bounds (spec: World Query Read Cost Is Bounded):
     * <ul>
     *   <li>mask bytes come from the cube's cache primed at build — the call
     *       never deflates;</li>
     *   <li>per target, the walk is <b>settled</b> at the first shell that
     *       holds a hit: later shells are reported with the shell's own
     *       pending/unloaded/bytes counts but no hit scan (no fine reads);</li>
     *   <li>inside a shell, the candidate cells of every target are visited
     *       nearest-first (by the cell's nearest possible distance from the
     *       origin); the scan stops once no remaining candidate can beat the
     *       best confirmed hit (equal-distance candidates are still examined
     *       so the tie-break holds);</li>
     *   <li>a pending shell answers pending with no live reads.</li>
     * </ul>
     *
     * <p>{@code boundMs > 0} bounds the call's wall time (measured with
     * {@code ticker}, or {@link System#nanoTime()} when null): once spent,
     * the shell walk stops, the remaining shells carry no hit, and the answer
     * is flagged cut-off. {@code stats} (optional) counts the block reads and
     * shells scanned.
     */
    public static Answer run(int originX, int originZ, int startRadius, String[] targets,
                             CubeProvider provider, FineMatch fine, PendingProbe pending,
                             long boundMs, Ticker ticker, Stats stats) {
        return run(originX, originZ, startRadius, targets, provider, fine, pending, boundMs, ticker, stats,
                Options.NONE, null);
    }

    /**
     * Run 11 A + B1 (design §12f.1, §12f.2): the one query implementation with
     * the walk's bound origin on the issuing thread and its cancel flag
     * ({@code options}), and the worker-side saved-data cells ({@code saved},
     * may be null).
     *
     * <ul>
     *   <li><b>A</b> — the bound starts at {@code options.startedNs} (0 = start
     *       on this call's first clock read), so the handler's deadline and the
     *       walk's bound are on the same clock; {@code options.cancel} is
     *       polled next to every bound check and stops the walk at its next
     *       check (cut off, no further reads).</li>
     *   <li><b>B1</b> — a candidate cell whose columns are not all loaded is
     *       answered from {@code saved} on this (worker) thread; a cell that
     *       is only partly saved asks {@code fine} for the live positions
     *       only. A cell answered by {@code saved} posts no fine-read task.</li>
     * </ul>
     *
     * <p>Run 11 B2: the fine layer's {@link FineMatch#maxBatchCells()}
     * caps the cells one fine round-trip carries; the scan calls
     * {@code fine.isTargetBatch} once per cap-sized group of cells rather
     * than once per cell.
     */
    public static Answer run(int originX, int originZ, int startRadius, String[] targets,
                             CubeProvider provider, FineMatch fine, PendingProbe pending,
                             long boundMs, Ticker ticker, Stats stats,
                             Options options, SavedCells saved) {
        boolean clamped = ShellGeometry.radiusClamped(startRadius);
        int n = targets.length;
        Ticker clock = ticker != null ? ticker : System::nanoTime;
        Options opts = options != null ? options : Options.NONE;
        long boundNs = boundMs > 0 ? boundMs * 1_000_000L : 0L;
        long t0;
        long boundAt;
        // Run 11 A (12f.1): the origin is the issuing thread's stamp, so the
        // walk's bound is on the handler's clock. A bound already spent at the
        // issuing stamp cuts the walk off at its first check.
        if (opts.hasStart) {
            t0 = opts.startedNs;
            boundAt = boundNs > 0 ? t0 + boundNs : Long.MAX_VALUE;
        } else {
            long now = clock.nanoTime();
            t0 = now;
            boundAt = boundNs > 0 ? t0 + boundNs : Long.MAX_VALUE;
        }
        // Run 11 A: the walk stops when its bound is spent OR the caller
        // cancelled it (an expired route walk ends at its next check).
        java.util.function.BooleanSupplier cancel = opts.cancel;
        // Run 9 §12e.1: the probe shares the walk's anchored start and clock.
        if (pending != null) pending.walkBound(t0, boundNs);

        // The shell sequence is built inside the bound so a spent bound is
        // checked before the ladder is selected (B2: shellSequence(64) must
        // not run past an expired bound).
        int[] shells = ShellGeometry.shellSequence(startRadius);
        // A bound already spent at t0 (run 8 §12d.3): the walk is cut off at
        // once — before any ring is read — and STILL goes through the answer
        // assembly below, so the Answer is one cut-off answer (cutOff=true)
        // built by the single path, not an early-return twin that could drift
        // from it. No shell is recorded: the shell loop is skipped.
        boolean spentAtStart = (boundNs > 0 && clock.nanoTime() >= boundAt)
                || (cancel != null && cancel.getAsBoolean());
        if (spentAtStart) {
            if (stats != null) stats.cut();
        }

        Hit[] overall = new Hit[n];
        int[] firstShell = new int[n];
        int[] totalHits = new int[n];
        @SuppressWarnings("unchecked")
        List<ShellHit>[] shellList = new List[n];
        for (int t = 0; t < n; t++) {
            firstShell[t] = -1;
            shellList[t] = new ArrayList<>();
        }

        long plain = 0;
        int prev = 0;
        boolean anyPending = false;
        boolean cutOff = spentAtStart;
        // Run 13c: shells the ladder left unbuilt (started past the bound at
        // the top of this loop, or left pending mid-ring) are pending in the
        // answer; the ladder inside the radius is always listed. Cut-off (the
        // walk's bound spent) stays the walk's own signal, cutOff=true, and
        // is also an incomplete answer: a cut-off Outcome is marked partial
        // and lists its unsearched ladder shells pending (lead 12:33Z).
        boolean ladderPending = spentAtStart;

        for (int si = 0; si < (spentAtStart ? 0 : shells.length); si++) {
            if ((boundNs > 0 && si > 0 && clock.nanoTime() >= boundAt)
                    || (cancel != null && cancel.getAsBoolean())) {
                cutOff = true;
                boolean byCancel = cancel != null && cancel.getAsBoolean()
                        && !(boundNs > 0 && clock.nanoTime() >= boundAt);
                if (!byCancel) ladderPending = true;
                // Run 13d (lead send-back B): the bound arrived between two
                // shells. Publish the best answer so far when the walk has
                // made progress (a built shell record or a confirmed hit).
                if (opts.partialSink != null && madeProgress(shellList, overall, n)) {
                    opts.partialSink.accept(snapshot(targets, overall, firstShell, totalHits,
                            shellList, shells, false, plain,
                            (int) Math.max(1, (clock.nanoTime() - t0) / 1_000_000L), clamped));
                }
                break;
            }
            int s = shells[si];
            if (stats != null) stats.shell();
            List<int[]> ring = ShellGeometry.ringCubeCoords(originX, originZ, s, prev);
            boolean shellPending = false;
            List<CoarseCube> cubes = new ArrayList<>(ring.size());
            int unloaded = 0;
            int unloadedMixed = 0;
            int neverGenerated = 0;
            int unreadableCubes = 0;
            // Run 9 §12e.1: the ring is checked as a whole first: a pending
            // ring is waited for inside the walk's bound (the probe posts its
            // requests and the walk awaits the store's change signal); it
            // answers pending only when the bound ends while still pending.
            // Re-read the ring's cubes after the wait: the snapshot may have
            // been republished with the ring's cubes now answerable.
            boolean checkedRingPending = false;
            boolean endedPending = false;
            // A target settled in an earlier shell: later shells are reported
            // for their counts only (no hit scan, no fine reads), so a later
            // ring is never waited for — nothing in it can change the answer.
            // Only a shell with an open target waits for a pending ring.
            boolean targetsOpen = false;
            for (int t = 0; t < n; t++) {
                if (overall[t] == null) { targetsOpen = true; break; }
            }
            for (int[] c : ring) {
                if ((boundNs > 0 && clock.nanoTime() >= boundAt)
                        || (cancel != null && cancel.getAsBoolean())) {
                    if (shellPending || checkedRingPending) {
                        // Run 9 §12e.1: the bound ended while this ring was
                        // pending: the ring answers pending (built: false) and
                        // the walk ends at the bound with no further requests.
                        endedPending = true;
                    } else {
                        cutOff = true;
                    }
                    break;
                }
                CoarseCube cube = provider.cube(c[0], c[1], c[2], targets);
                if (!checkedRingPending && (cube == null || pending.pending(c[0], c[1], c[2], s))) {
                    // Run 9 §12e.1: this ring is pending (a cube is not built
                    // or a rebuild is queued / unknown column reading). A
                    // BOUNDED walk waits for a ring with something to wait on
                    // inside its bound: the probe posts the ring's requests
                    // and the walk awaits the store's change signal. An
                    // unbounded walk (boundNs == 0) has no bound to wait
                    // inside: the ring is simply reported pending, as before
                    // run 9. A ring pending only because a cube was never
                    // queued (nothing to wait on) is not waited on.
                    checkedRingPending = true;
                    if (boundNs > 0 && targetsOpen && pending.ringPending(ring, s)) {
                        // Still pending when the bound ran out (or the caller
                        // cancelled): this ring answers pending and the walk
                        // ends at the bound — no further requests.
                        shellPending = true;
                        endedPending = true;
                        break;
                    }
                    // The ring settled while we waited: the snapshot was
                    // republished; re-read this cube and the rest against it.
                    cube = provider.cube(c[0], c[1], c[2], targets);
                    if (cube == null || pending.pending(c[0], c[1], c[2], s)) {
                        shellPending = true;
                        continue;
                    }
                } else if (cube == null || pending.pending(c[0], c[1], c[2], s)) {
                    // Not built, or a rebuild is queued (dirty): the shell is
                    // pending, and nothing in it is served as a final answer.
                    shellPending = true;
                    continue;
                }
                // Run 9 §12e.4: every settled-unreadable column of the shell is
                // carried in the shell's unreadable count (whether the cube
                // has loaded columns or not), alongside never_generated.
                unreadableCubes += cube.unreadableCount();
                // Run 11 B1 (design §12f.2): a cube whose columns are all
                // unloaded-but-saved (ghost columns, ghostCount > 0) is
                // answered from saved data and SCANNED (its cells go to the
                // saved reader / live fine match), never skipped as "unloaded
                // unknown". Only a cube with no loaded and no ghost column
                // (all never-generated / unreadable / never-fed) is the
                // finished-empty or unloaded-unknown case below.
                // A caller with no saved reader (every pre-run-11 caller) keeps
                // the old rule: a ghost-only cube is unloaded, never scanned
                // (a ghost bit is a hint only, confirmed by a loaded read).
                if (cube.noneLoaded() && (saved == null || cube.ghostCount() == 0)) {
                    // A cube whose columns were never generated (no saved data)
                    // is finished-and-empty world: it does not hold the shell
                    // pending and is counted as never_generated, not unloaded
                    // (unloaded is "may hold data not yet read"). A cube whose
                    // unreadable columns settled after the read cap is finished
                    // too: counted as unreadable, not pending and not unloaded.
                    // Run 11 B1 (task 10.4): a never-generated column counts
                    // finished-empty ONLY when nothing else in the cube is
                    // unreadable or unfinished: any unreadable column keeps
                    // the cube unreadable/unknown, not a satisfied empty.
                    if (cube.neverGeneratedCount() > 0 && cube.unreadableCount() == 0) {
                        neverGenerated++;
                    } else if (cube.unreadableCount() == 0) {
                        unloaded++;
                    }
                    continue;
                }
                if (cube.mixed()) {
                    unloaded++;
                    unloadedMixed++;
                }
                cubes.add(cube);
            }
            long shellBytes = 0;
            for (CoarseCube cube : cubes) shellBytes += cube.zlibBytesAll();
            plain += shellBytes;

            if (shellPending || cutOff) {
                // A shell cut off mid-ring (this shell's cubes were not all
                // read) is reported cut off, not partial: the remaining cubes
                // of the ring were never looked at.
                if (shellPending) anyPending = true;
                for (int t = 0; t < n; t++) {
                    shellList[t].add(new ShellHit(s, null, 0, unloaded, unloadedMixed,
                            0, 0, false, true, neverGenerated, unreadableCubes));
                }
                prev = s;
                if (endedPending || cutOff) {
                    // Run 13d (lead send-back B): the bound arrived while a
                    // shell was pending (or the ring scan cut off). Publish the
                    // best answer so far before the walk ends, when it has
                    // made progress: a built shell record or a confirmed hit.
                    // Without this the handler deadline found no partial
                    // answer and answered 503 for a walk that had walked.
                    if (opts.partialSink != null && madeProgress(shellList, overall, n)) {
                        opts.partialSink.accept(snapshot(targets, overall, firstShell, totalHits,
                                shellList, shells, false, plain,
                                (int) Math.max(1, (clock.nanoTime() - t0) / 1_000_000L), clamped));
                    }
                }
                if (endedPending) ladderPending = true;
                if (cutOff || endedPending) break;
                continue;
            }

            // A target settled in an earlier shell pays for no fine reads here.
            boolean[] open = new boolean[n];
            boolean anyOpen = false;
            for (int t = 0; t < n; t++) {
                open[t] = overall[t] == null;
                if (open[t]) anyOpen = true;
            }
            Hit[] shellNearest = new Hit[n];
            int[] shellHits = new int[n];
            if (anyOpen) {
                // Per open target, visit its candidate cells nearest-first by
                // the cell's lower-bound squared distance; stop once no
                // remaining cell can reach the best confirmed hit (equal
                // distance included: the tie-break needs those cells).
                for (int t = 0; t < n; t++) {
                    if (!open[t]) continue;
                    List<Cand> tc = new ArrayList<>();
                    build:
                    for (CoarseCube cube : cubes) {
                        if ((boundNs > 0 && clock.nanoTime() >= boundAt)
                                || (cancel != null && cancel.getAsBoolean())) {
                            cutOff = true;
                            break build;
                        }
                        for (int cell : cube.hitCellIndices(t)) {
                            int[] o = cube.cellOrigin(cell);
                            tc.add(new Cand(cube, cell, o[0], o[1], o[2],
                                    minCellD2(o[0], o[2], originX, originZ),
                                    maxCellD2(o[0], o[2], originX, originZ)));
                        }
                    }
                    if (cutOff) break;
                    tc.sort((a, b) -> {
                        int c = Long.compare(a.minD2, b.minD2);
                        if (c != 0) return c;
                        c = Integer.compare(a.ox, b.ox);
                        if (c != 0) return c;
                        c = Integer.compare(a.oz, b.oz);
                        if (c != 0) return c;
                        return Integer.compare(a.oy, b.oy);
                    });
                    int limit = tc.size();
                    int cap = Math.max(1, fine.maxBatchCells());
                    int posCap = fine.maxBatchPositions();
                    int i = 0;
                    while (i < limit && !cutOff) {
                        if ((boundNs > 0 && clock.nanoTime() >= boundAt)
                                || (cancel != null && cancel.getAsBoolean())) {
                            cutOff = true;
                            break;
                        }
                        // Run 11 B2: up to {@code cap} candidate cells in one
                        // fine round-trip; a live-read match has cap 1 and
                        // keeps one round-trip per cell.
                        // Run 12 (12g.1, 12g.2): the group is also capped by the
                        // in-ring positions it carries — the nearest candidates
                        // go first and the scan stops as soon as the best hit's
                        // reach has been decided, so the next batch is only
                        // read when no already-read or nearer cell can still
                        // beat it. Always at least one cell per round-trip.
                        int groupEnd = Math.min(limit, i + cap);
                        if (posCap > 0) {
                            int pos = 0;
                            int e = i;
                            while (e < limit && e - i < cap) {
                                int cellPos = inRingPositions(tc.get(e).ox, tc.get(e).oz, originX, originZ, s, prev);
                                if (e > i && pos + cellPos > posCap) break;
                                pos += cellPos;
                                e++;
                            }
                            groupEnd = e > i ? e : Math.min(limit, i + 1);
                        }
                        List<Cand> group = tc.subList(i, groupEnd);
                        Hit[] gh = nearestInCellsMatched(group, t, originX, originZ, s, prev,
                                fine, saved, stats);
                        // Run 13d: the fine read of a parked batch ends at the
                        // walk's bound (the batch is withdrawn, so the matched
                        // array comes back all-false). The bound arrived while
                        // this shell was being scanned: the shell is cut off, not
                        // "no hits" — without this check a shell whose only fine
                        // batch withdrew at the bound was recorded built with no
                        // hits and the walk answered complete.
                        if ((boundNs > 0 && clock.nanoTime() >= boundAt)
                                || (cancel != null && cancel.getAsBoolean())) {
                            cutOff = true;
                            break;
                        }
                        boolean widened = false;
                        for (int j = 0; j < gh.length; j++) {
                            Hit h = gh[j];
                            if (h == null) continue;
                            shellHits[t]++;
                            if (better(h, shellNearest[t])) {
                                shellNearest[t] = h;
                                // Stop after the last candidate whose lower
                                // bound can still reach the best hit (equal
                                // distance included: the tie-break needs those
                                // cells). Only ever shrinks the limit.
                                int reach = lastReaching(tc, i + j, d2(h.x(), h.z(), originX, originZ)) + 1;
                                if (reach < limit) { limit = reach; widened = true; }
                            }
                        }
                        i = widened ? Math.min(groupEnd, limit) : groupEnd;
                    }
                    if (cutOff) break;
                }
            }

            long shellMs = (clock.nanoTime() - t0) / 1_000_000L;
            if (cutOff && opts.partialSink != null && madeProgress(shellList, overall, n)) {
                // Run 13d (lead send-back B): the bound arrived during this
                // shell's fine scan (a parked fine read that ended at the
                // bound, or a slow scan). Publish the best answer so far —
                // the built shells before this one — with this shell listed
                // unsearched (pending), so the handler answers the partial
                // 200 at the walk's bound instead of 503 at its own deadline.
                List<ShellHit>[] soFar = new List[n];
                for (int t = 0; t < n; t++) soFar[t] = new ArrayList<>(shellList[t]);
                opts.partialSink.accept(snapshot(targets, overall, firstShell, totalHits,
                        soFar, shells, false, plain, (int) Math.max(1, shellMs), clamped));
            }
            for (int t = 0; t < n; t++) {
                Hit hit = shellNearest[t];
                shellList[t].add(new ShellHit(s, hit, shellHits[t], unloaded, unloadedMixed,
                        shellBytes, (int) shellMs, !cutOff, false, neverGenerated, unreadableCubes));
                totalHits[t] += shellHits[t];
                if (hit != null && overall[t] == null) {
                    overall[t] = hit;
                    firstShell[t] = si;
                }
            }
            prev = s;
            // Run 13 (12h.1): once every target has a confirmed hit, the walk
            // ends at the end of the innermost shell that holds it: a later
            // shell is neither walked nor reported as pending.
            boolean allHit = true;
            for (int t = 0; t < n; t++) {
                if (overall[t] == null) { allHit = false; break; }
            }
            // Run 13 (12h.3) + run 13c (lead 12:33Z): publish the walk's best
            // answer so far after EVERY completed shell - including the
            // all-hit shell that ends the walk - so the route handler can
            // answer it at its deadline without waiting for the walk to
            // finish, and a walk that found hits never ends as 503.
            if (opts.partialSink != null) {
                opts.partialSink.accept(snapshot(targets, overall, firstShell, totalHits, shellList,
                        shells, allHit, plain,
                        (int) Math.max(1, (clock.nanoTime() - t0) / 1_000_000L), clamped));
            }
            if (cutOff || allHit) break;
        }

        int totalMs = (int) Math.max(1, (clock.nanoTime() - t0) / 1_000_000L);
        // Run 13c (lead 12:33Z): the completeness rule applies to the walk's
        // own bounded Outcome too. Complete = every target has a confirmed
        // hit, or every shell of the ladder was built and not pending. Any
        // other Outcome is partial: flagged partial=true, with every shell
        // the walk did not finish listed pending (built:false, nearest:null).
        boolean allHit = true;
        for (int t = 0; t < n; t++) {
            if (overall[t] == null) { allHit = false; break; }
        }
        boolean allBuilt = !cutOff && !anyPending && !ladderPending;
        for (int t = 0; t < n && allBuilt; t++) {
            if (listHasUnfinished(shellList[t])) allBuilt = false;
        }
        boolean complete = allHit || allBuilt;
        // Run 13c: an incomplete Outcome - whether the walk's own bound was
        // spent (cut-off) or it ended early - is partial:true and lists every
        // shell of the ladder without a built record as pending. A complete
        // one keeps its records (an all-hit walk ends at its hit shell).
        boolean holes = !complete;
        Map<String, TargetResult> results = new LinkedHashMap<>();
        for (int t = 0; t < n; t++) {
            List<ShellHit> list = holes ? withPendingHoles(shellList[t], shells) : shellList[t];
            results.put(targets[t], new TargetResult(targets[t], overall[t], firstShell[t],
                    totalHits[t], list, complete));
        }
        if (stats != null && cutOff) stats.cut();
        // An incomplete Outcome is partial: pendingAny stays the walk's own
        // pending-shell signal (an all-hit walk that ended at the hit shell
        // reports none), cutOff as before.
        return new Answer(results, plain, totalMs, clamped, (complete && !cutOff) ? (anyPending && !allHit) : true,
                cutOff, !complete);
    }

    /**
     * Run 13d (lead send-back B): the walk has made progress — at least one
     * built shell record exists in the lists, or a target has a confirmed
     * hit. Only such a walk publishes a partial answer at its bound; a walk
     * that never completed a shell and never confirmed a hit publishes
     * nothing, and the handler deadline still answers 503.
     */
    static boolean madeProgress(List<ShellHit>[] shellList, Hit[] overall, int n) {
        for (int t = 0; t < n; t++) {
            if (overall[t] != null) return true;
            for (ShellHit sh : shellList[t]) {
                if (sh.built() && !sh.pending()) return true;
            }
        }
        return false;
    }

    /** True when a shell record is unfinished: not built, or pending. */
    static boolean listHasUnfinished(List<ShellHit> list) {
        for (ShellHit sh : list) {
            if (!sh.built() || sh.pending()) return true;
        }
        return false;
    }

    /**
     * Run 13c: the shell record list with every shell of {@code shells} (the
     * ladder inside the radius) that has no built record appended as pending
     * (built:false, pending:true, nearest:null). A shell is unfinished when it
     * is absent from the list, not built, or pending.
     */
    static List<ShellHit> withPendingHoles(List<ShellHit> list, int[] shells) {
        // Rebuilt in ladder order: a shell the walk skipped or did not reach
        // is pending; the built/pending records the walk made are kept.
        List<ShellHit> out = new ArrayList<>(shells.length);
        for (int radius : shells) {
            ShellHit found = null;
            for (ShellHit sh : list) {
                if (sh.radius() == radius) { found = sh; break; }
            }
            if (found != null && found.built() && !found.pending()) {
                out.add(found);
            } else if (found != null) {
                // Run 13c reviewer B2: a shell the walk cut off mid-scan has a
                // record with built=false (it is unfinished like any other):
                // list it as pending (pending:true, nearest:null, no hit or
                // hit count), keeping its unloaded/never-generated counts.
                out.add(new ShellHit(radius, null, 0, found.unloaded(), found.unloadedMixed(),
                        0, 0, false, true, found.neverGenerated(), found.unreadable()));
            } else {
                out.add(new ShellHit(radius, null, 0, 0, 0, 0, 0, false, true, 0, 0));
            }
        }
        return out;
    }

    /**
     * Run 13 (12h.3) + run 13c: the walk's best answer after {@code walked}
     * shells (kept for its callers; the completeness test reads the shell
     * records). It is complete (no {@code partial} marker) when every target
     * has a confirmed hit ({@code allHit}) or every shell to the radius was
     * built and none is pending; otherwise it is flagged {@code partial=true}
     * and every shell of the ladder without a built record is listed pending
     * ({@code built:false}, {@code nearest:null}). {@code cutOff} stays false
     * (the walk was not cut off by its own bound).
     */
    public static Answer partialSnapshot(String[] targets, Hit[] overall, int[] firstShell, int[] totalHits,
                                  List<ShellHit>[] shellList, int[] shells, int walked,
                                  long plain, int ms, boolean clamped) {
        boolean allHit = true;
        for (int t = 0; t < targets.length; t++) {
            if (overall[t] == null) { allHit = false; break; }
        }
        return snapshot(targets, overall, firstShell, totalHits, shellList, shells, allHit, plain, ms,
                clamped);
    }

    private static Answer snapshot(String[] targets, Hit[] overall, int[] firstShell, int[] totalHits,
                                   List<ShellHit>[] shellList, int[] shells, boolean allHit,
                                   long plain, int ms, boolean clamped) {
        // Complete when every target has a confirmed hit, or when every shell
        // of the ladder inside the radius was built: taken only from the
        // records (the last ladder shell has a built, non-pending record and
        // nothing is unfinished) - the walked counter alone is not trusted.
        boolean complete = allHit;
        if (!complete && shells.length > 0) {
            complete = true;
            for (int t = 0; t < targets.length && complete; t++) {
                boolean hasLast = false;
                for (ShellHit sh : shellList[t]) {
                    if (sh.radius() == shells[shells.length - 1] && sh.built() && !sh.pending()) {
                        hasLast = true;
                        break;
                    }
                }
                if (!hasLast || listHasUnfinished(shellList[t])) complete = false;
            }
        }
        Map<String, TargetResult> results = new LinkedHashMap<>();
        for (int t = 0; t < targets.length; t++) {
            List<ShellHit> list = complete ? shellList[t] : withPendingHoles(shellList[t], shells);
            results.put(targets[t], new TargetResult(targets[t], overall[t], firstShell[t],
                    totalHits[t], list, complete));
        }
        // The walk has not finished its shells here: remaining shells are
        // pending when the answer is incomplete, and an all-hit answer names
        // no pending shell (the walk ends at the hit shell).
        return new Answer(results, plain, ms, clamped, !complete, false, !complete);
    }

    /**
     * Last index (inclusive) of a candidate whose lower bound {@code minD2}
     * can still reach {@code d2} — the position of the last element with
     * {@code minD2 <= d2} in the {@code minD2}-sorted list. Returns -1 when
     * no candidate reaches.
     */
    static int lastReaching(List<Cand> cands, int from, long d2) {
        int lo = 0, hi = cands.size() - 1, ans = -1;
        while (lo <= hi) {
            int mid = (lo + hi) >>> 1;
            if (cands.get(mid).minD2 <= d2) {
                ans = mid;
                lo = mid + 1;
            } else {
                hi = mid - 1;
            }
        }
        return ans;
    }

    /**
     * Run 12 (design §12g.2): the number of in-ring positions a candidate cell
     * at {@code (ox, oz)} carries — 8 y-levels × the 8×8 (x, z) columns of the
     * cell that lie in the block ring for shell {@code s}/{@code prev}.
     */
    static int inRingPositions(int ox, int oz, int originX, int originZ, int s, int prev) {
        int cols = 0;
        for (int dz = 0; dz < 8; dz++) {
            for (int dx = 0; dx < 8; dx++) {
                if (ShellGeometry.inBlockRing(ox + dx, oz + dz, originX, originZ, s, prev)) cols++;
            }
        }
        return cols * 8;
    }

    /**
     * Run 11 B2 (design §12f.2): the nearest confirmed hit of target index
     * {@code t} in each of the candidate cells {@code group}, in one fine
     * round-trip for the live positions and, when {@code saved} is given, the
     * saved-data check on this (worker) thread for the positions of unloaded
     * columns.
     *
     * <p>A cell is "saved" when any column under it is not loaded (the fine
     * layer answers saved data for those; {@link FineMatch#isSavedBatch} marks
     * them). The rule (run 9 §12e.1): an unloaded chunk is never loaded to
     * confirm a hit — its positions are answered from saved data on the
     * worker, no live read is posted for them. A loaded position is read live
     * through {@code fine} (the deferred batched task). A caller that passes no
     * {@code saved} reader (every pre-run-11 caller) sends every position to
     * {@code fine}, as before.
     */
    static Hit[] nearestInCellsMatched(List<Cand> group, int t, int originX, int originZ,
                                       int s, int prev, FineMatch fine, SavedCells saved, Stats stats) {
        Hit[] out = new Hit[group.size()];
        if (saved == null) {
            // Pre-run-11 path: one fine round-trip per cell, the fine layer
            // answers saved or live data itself.
            for (int gi = 0; gi < group.size(); gi++) {
                Cand c = group.get(gi);
                out[gi] = nearestInCellMatched(c.ox, c.oy, c.oz, t, originX, originZ, s, prev, fine, stats);
            }
            return out;
        }
        // Run 11 B1: a candidate cell over unloaded columns is answered from
        // saved data on this (worker) thread — no fine-read task is posted
        // for it; a cell entirely inside loaded columns takes the batched
        // live path (B2: ONE fine round-trip for the whole group).
        int[] live = new int[group.size()];
        int liveN = 0;
        for (int gi = 0; gi < group.size(); gi++) {
            Cand c = group.get(gi);
            // A cell the covering index answered from saved NBT (a ghost-fed
            // column) is confirmed from saved data on the worker too; that
            // answer is marked source "saved". Only a column whose mask bits
            // came from a live read (loadedLive) takes the live fine path.
            if (c.cube.cellLoaded(c.cell) && !c.cube.cellGhost(c.cell)) {
                live[liveN++] = gi;
            } else {
                out[gi] = nearestInCellSaved(c.cube, c.ox, c.oy, c.oz, t, originX, originZ, s, prev, saved, stats);
            }
        }
        if (liveN > 0) nearestLiveGroup(group, live, liveN, t, originX, originZ, s, prev, fine, stats, out);
        return out;
    }

    /**
     * The saved-data answer for one 8³ candidate cell (run 11 B1): the
     * in-ring positions the arm's saved data says are target {@code t}; the
     * block check runs on this (worker) thread through {@code saved}.
     */
    static Hit nearestInCellSaved(CoarseCube cube, int ox, int oy, int oz, int t, int originX, int originZ,
                                  int s, int prev, SavedCells saved, Stats stats) {
        int[] xs = new int[512], ys = new int[512], zs = new int[512];
        int n = 0;
        for (int dy = 0; dy < 8; dy++) {
            for (int dz = 0; dz < 8; dz++) {
                for (int dx = 0; dx < 8; dx++) {
                    int x = ox + dx, y = oy + dy, z = oz + dz;
                    if (!ShellGeometry.inBlockRing(x, z, originX, originZ, s, prev)) continue;
                    xs[n] = x;
                    ys[n] = y;
                    zs[n] = z;
                    n++;
                }
            }
        }
        if (n == 0) return null;
        if (stats != null) stats.addReads(n);
        // matches writes out[i] for i in [0, out.length); the first n
        // positions are in the ring, the rest of the 512-slot buffer are zero
        // fillers and are not passed on.
        boolean[] hits = saved.matches(xs, ys, zs, t, new boolean[n]);
        Hit best = null;
        for (int i = 0; i < n; i++) {
            if (!hits[i]) continue;
            double d = ShellGeometry.distance(xs[i], zs[i], originX, originZ);
            Hit h = new Hit(xs[i], ys[i], zs[i], d, s, true);
            if (better(h, best)) best = h;
        }
        return best;
    }

    /** One batched live fine task for the given cells (run 11 B2). */
    static void nearestLiveGroup(List<Cand> group, int[] idx, int idxN, int t, int originX, int originZ,
                                 int s, int prev, FineMatch fine, Stats stats, Hit[] out) {
        // Per cell, the in-ring positions; one flat array for the whole batch.
        int[] xs = new int[idxN * 512], ys = new int[idxN * 512], zs = new int[idxN * 512];
        int[] cellStart = new int[idxN + 1];
        int n = 0;
        for (int k = 0; k < idxN; k++) {
            cellStart[k] = n;
            Cand c = group.get(idx[k]);
            for (int dy = 0; dy < 8; dy++) {
                for (int dz = 0; dz < 8; dz++) {
                    for (int dx = 0; dx < 8; dx++) {
                        int x = c.ox + dx, y = c.oy + dy, z = c.oz + dz;
                        if (!ShellGeometry.inBlockRing(x, z, originX, originZ, s, prev)) continue;
                        xs[n] = x;
                        ys[n] = y;
                        zs[n] = z;
                        n++;
                    }
                }
            }
        }
        cellStart[idxN] = n;
        if (n == 0) return;
        int[] bx = java.util.Arrays.copyOf(xs, n), by = java.util.Arrays.copyOf(ys, n),
                bz = java.util.Arrays.copyOf(zs, n);
        if (stats != null) stats.addReads(n);
        boolean[] hits = fine.isTargetBatch(bx, by, bz, t);
        boolean[] saved = null;
        for (int i = 0; i < n; i++) {
            if (hits[i]) { saved = fine.isSavedBatch(bx, by, bz, new boolean[n]); break; }
        }
        for (int k = 0; k < idxN; k++) {
            Hit best = null;
            for (int i = cellStart[k]; i < cellStart[k + 1]; i++) {
                if (!hits[i]) continue;
                double d = ShellGeometry.distance(bx[i], bz[i], originX, originZ);
                Hit h = new Hit(bx[i], by[i], bz[i], d, s, saved != null && saved[i]);
                if (better(h, best)) best = h;
            }
            out[idx[k]] = best;
        }
    }

    /** Nearest confirmed hit of target index {@code t} in the 8³ cell, comparing the block state. */
    static Hit nearestInCellMatched(int ox, int oy, int oz, int t, int originX, int originZ,
                                    int s, int prev, FineMatch fine, Stats stats) {
        // Collect the cell's in-ring candidates, then ask the fine layer for
        // the whole batch in one call (run 8 §12d.2): on the off-thread walk
        // that is one posted batch task per cell, not one task per block.
        int[] xs = new int[512], ys = new int[512], zs = new int[512];
        int n = 0;
        for (int dy = 0; dy < 8; dy++) {
            for (int dz = 0; dz < 8; dz++) {
                for (int dx = 0; dx < 8; dx++) {
                    int x = ox + dx, y = oy + dy, z = oz + dz;
                    if (!ShellGeometry.inBlockRing(x, z, originX, originZ, s, prev)) continue;
                    xs[n] = x;
                    ys[n] = y;
                    zs[n] = z;
                    n++;
                }
            }
        }
        if (n == 0) return null;
        if (stats != null) stats.addReads(n);
        boolean[] hits = fine.isTargetBatch(xs, ys, zs, t);
        boolean[] saved = null;
        for (int i = 0; i < n; i++) {
            if (hits[i]) { saved = fine.isSavedBatch(xs, ys, zs, new boolean[n]); break; }
        }
        Hit best = null;
        for (int i = 0; i < n; i++) {
            if (!hits[i]) continue;
            double d = ShellGeometry.distance(xs[i], zs[i], originX, originZ);
            Hit h = new Hit(xs[i], ys[i], zs[i], d, s, saved != null && saved[i]);
            if (better(h, best)) best = h;
        }
        return best;
    }

    /** Nearest confirmed hit of {@code target} in the 8³ cell at {@code (ox, oy, oz)}, inside the ring. */
    static Hit nearestInCell(int ox, int oy, int oz, String target, int originX, int originZ,
                             int s, int prev, FineProbe fine) {
        Hit best = null;
        for (int dy = 0; dy < 8; dy++) {
            for (int dz = 0; dz < 8; dz++) {
                for (int dx = 0; dx < 8; dx++) {
                    int x = ox + dx, y = oy + dy, z = oz + dz;
                    if (!ShellGeometry.inBlockRing(x, z, originX, originZ, s, prev)) continue;
                    if (!target.equals(fine.blockAt(x, y, z))) continue;
                    double d = ShellGeometry.distance(x, z, originX, originZ);
                    Hit h = new Hit(x, y, z, d, s);
                    if (better(h, best)) best = h;
                }
            }
        }
        return best;
    }

    /** Distance, then lower x, then lower z, then lower y (design §5.2). */
    public static boolean better(Hit a, Hit b) {
        if (a == null) return false;
        if (b == null) return true;
        if (a.dist() != b.dist()) return a.dist() < b.dist();
        if (a.x() != b.x()) return a.x() < b.x();
        if (a.z() != b.z()) return a.z() < b.z();
        return a.y() < b.y();
    }
}

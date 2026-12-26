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
                         boolean radiusClamped, boolean pendingAny, boolean cutOff) {
        public Answer(Map<String, TargetResult> targets, long plainBytes, int ms,
                      boolean radiusClamped) {
            this(targets, plainBytes, ms, radiusClamped, false, false);
        }
    }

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
    }

    /** Monotonic clock for the query's time bound; {@code nanoTime} when absent. */
    @FunctionalInterface
    public interface Ticker {
        long nanoTime();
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
        boolean clamped = ShellGeometry.radiusClamped(startRadius);
        int n = targets.length;
        Ticker clock = ticker != null ? ticker : System::nanoTime;
        long t0 = clock.nanoTime();
        long boundNs = boundMs > 0 ? boundMs * 1_000_000L : 0L;
        long boundAt = boundNs > 0 ? t0 + boundNs : Long.MAX_VALUE;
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
        boolean spentAtStart = boundNs > 0 && clock.nanoTime() >= boundAt;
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

        for (int si = 0; si < (spentAtStart ? 0 : shells.length); si++) {
            if (boundNs > 0 && si > 0 && clock.nanoTime() >= boundAt) {
                cutOff = true;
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
                if (boundNs > 0 && clock.nanoTime() >= boundAt) {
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
                if (cube.noneLoaded()) {
                    // A cube whose columns were never generated (no saved data)
                    // is finished-and-empty world: it does not hold the shell
                    // pending and is counted as never_generated, not unloaded
                    // (unloaded is "may hold data not yet read"). A cube whose
                    // unreadable columns settled after the read cap is finished
                    // too: counted as unreadable, not pending and not unloaded.
                    if (cube.neverGeneratedCount() > 0) {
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
                        if (boundNs > 0 && clock.nanoTime() >= boundAt) {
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
                    for (int i = 0; i < limit; i++) {
                        if (boundNs > 0 && clock.nanoTime() >= boundAt) {
                            cutOff = true;
                            break;
                        }
                        Cand c = tc.get(i);
                        Hit h = nearestInCellMatched(c.ox, c.oy, c.oz, t, originX, originZ,
                                s, prev, fine, stats);
                        if (h == null) continue;
                        shellHits[t]++;
                        if (better(h, shellNearest[t])) {
                            shellNearest[t] = h;
                            // Stop after the last candidate whose lower bound
                            // can still reach the best hit (equal distance
                            // included: the tie-break needs those cells).
                            limit = Math.min(limit, lastReaching(tc, i, d2(h.x(), h.z(), originX, originZ)) + 1);
                        }
                    }
                    if (cutOff) break;
                }
            }

            long shellMs = (clock.nanoTime() - t0) / 1_000_000L;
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
            if (cutOff) break;
        }

        int totalMs = (int) Math.max(1, (clock.nanoTime() - t0) / 1_000_000L);
        Map<String, TargetResult> results = new LinkedHashMap<>();
        for (int t = 0; t < n; t++) {
            results.put(targets[t], new TargetResult(targets[t], overall[t], firstShell[t],
                    totalHits[t], shellList[t], !anyPending && !cutOff));
        }
        if (stats != null && cutOff) stats.cut();
        return new Answer(results, plain, totalMs, clamped, anyPending, cutOff);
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

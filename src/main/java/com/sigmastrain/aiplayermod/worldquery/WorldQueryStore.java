package com.sigmastrain.aiplayermod.worldquery;

import java.util.ArrayList;
import java.util.Iterator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Pure-Java cube store and bounded builder for the coarse-to-fine query
 * (design §5): the LRU of built 64³ coarse cubes, a build queue drained by a
 * per-tick time budget (≤ 2 ms of build work per server tick, about one
 * 16³ section), dirty marking on block change / chunk load-unload, and a
 * re-verify stamp (a cube older than {@link #REVERIFY_TICKS} is re-built in
 * the background; its current mask keeps answering while the rebuild waits,
 * stale-while-revalidate — the fine layer is read live, so a stale mask can
 * only miss a candidate, never report a false hit).
 *
 * <p>Pending means waiting for a build that may change what the shell would
 * answer:
 * <ul>
 *   <li>never built — the first build is queued;</li>
 *   <li>built for other targets — the union is queued;</li>
 *   <li>dirty (a block change or chunk load/unload hook saw it) — the rebuild
 *       is queued and the cube reads not built until it lands: the old mask is
 *       known stale, so the shell is reported pending, never answered;</li>
 *   <li>a re-verify (past the stamp) queues the rebuild but does not make the
 *       cube pending: the current mask is served meanwhile.</li>
 * </ul>
 *
 * <p>The Minecraft glue implements {@link CubeBuilder} (fills a cube from a
 * level's chunk sections); the tests pass a fake builder and a fake clock,
 * so the store logic is exercised with no world.
 */
public final class WorldQueryStore {

    /** A cube older than this many ticks is re-verified (design §5, task 2.2). */
    public static final int REVERIFY_TICKS = 100;
    /** LRU ceiling on built cubes (each cube is a few hundred bytes of masks). */
    public static final int MAX_CUBES = 8192;

    /** Fills {@code cube} from the world's chunk sections at its coordinate. */
    @FunctionalInterface
    public interface CubeBuilder {
        void build(CoarseCube cube);
    }

    /**
     * A builder that can stop at the tick budget and resume later (task 3.3):
     * a cube is built over one or more slices of at most its budget, never a
     * whole cube past the cap.
     */
    public interface ResumableBuilder {
        /**
         * One slice of work on {@code cube}'s build. Returns true once the cube
         * has been fed whole; false means the slice ended inside the budget and
         * the build is continued on a later tick (the cube is still pending).
         */
        boolean step(CoarseCube cube, long budgetNs);

        /**
         * A cube that was being built over ticks is restarted from its first
         * slice with fresh data (a landed saved read restarts it on the next
         * tick). Any per-cube slice cursor the builder kept for the old
         * instance must be dropped, or the fresh cube would resume past the
         * columns the restart is meant to re-read.
         */
        default void restart(CoarseCube cube) {}
    }

    /** Current server tick. */
    @FunctionalInterface
    public interface Clock {
        long tick();
    }

    /** Key of a cube: dimension + cube coordinate. */
    public record Key(String dimension, int cx, int cy, int cz) {
        public static Key of(String dimension, int cx, int cy, int cz) {
            return new Key(dimension, cx, cy, cz);
        }
        public int cx() { return cx; }
        public int cy() { return cy; }
        public int cz() { return cz; }
    }

    private final String dimension;
    private final CubeBuilder builder;
    /** Optional resumable form of {@link #builder}; when non-null, ticks use it. */
    private final ResumableBuilder stepper;

    /** Package-private: the stepper this store was built with (wiring tests). */
    ResumableBuilder stepperForTest() {
        return stepper;
    }
    /** The cube being built over several ticks, with its queued targets. */
    private Key inProgressKey;
    private CoarseCube inProgressCube;
    private String[] inProgressTargets;
    private final Clock clock;
    private final CoarseQuery.Ticker ticker;
    private final int maxCubes;

    // Insertion-ordered, not access-ordered (run 7, task 7.2): every publish()
    // on the server thread iterates it while a region-engine worker can call
    // markDirty/cube/pending, whose built.get would move the entry to the tail
    // (afterNodeAccess) and throw CME in publish. Eviction still takes the
    // oldest entry (first in iteration order).
    private final LinkedHashMap<Key, Entry> built = new LinkedHashMap<>(256, 0.75f, false);
    private final LinkedHashMap<Key, String[]> queued = new LinkedHashMap<>();
    /**
     * Run 8 §12d.1 priority (task 8.4): keys requested by a pending query (a
     * live off-thread walk's shell). {@link #tickBuildNanos} builds these
     * before the background queue so a small shell answers while the
     * background queue is large; {@code priority_builds} counts them.
     */
    private final java.util.HashSet<Key> priority = new java.util.HashSet<>();
    /** Sum of {@link Entry#bytes} over {@code built}; maintained by {@link #put}/{@link #evict}. */
    private long builtBytes;

    /** A built cube with its targets and build tick. */
    static final class Entry {
        final CoarseCube cube;
        final String[] targets;
        long builtTick;
        /** Cached total mask bytes of the cube, computed once at build. */
        final long bytes;
        boolean dirty;
        /** Re-queued because it was found dirty and not rebuilt yet: the query reports pending. */
        boolean rebuildPending;
        /**
         * Re-queued because an unknown chunk column's saved-data read landed
         * (task 3.2): the ghost rebuild is queued and the cube stays pending
         * until it lands, so the coarse mask is never served without the
         * column's saved bits.
         */
        boolean staleUnknown;
        /**
         * True once this key has been built at least once in this store's
         * lifetime (never set by a queued-but-not-yet-built key or a dropped
         * in-progress cube). A never-generated column is marked on the cube by
         * the builder ({@code CoarseCube.markNeverGenerated}) once a build has
         * looked at the chunk; a key that was never built has had nothing
         * marked yet, so the walk treats it as pending.
         */
        boolean everBuilt;

        Entry(CoarseCube cube, String[] targets, long builtTick) {
            this.cube = cube;
            this.targets = targets;
            this.builtTick = builtTick;
            this.bytes = cube.cachedBytesAll();
            this.everBuilt = true;
        }
    }

    public WorldQueryStore(String dimension, CubeBuilder builder, Clock clock) {
        this(dimension, builder, clock, MAX_CUBES);
    }

    public WorldQueryStore(String dimension, CubeBuilder builder, Clock clock, int maxCubes) {
        this(dimension, builder, null, clock, maxCubes);
    }

    /** A store whose builder can be driven in slices (see {@link ResumableBuilder}). */
    public WorldQueryStore(String dimension, CubeBuilder builder, ResumableBuilder stepper, Clock clock) {
        this(dimension, builder, stepper, clock, MAX_CUBES);
    }

    public WorldQueryStore(String dimension, CubeBuilder builder, ResumableBuilder stepper,
                           Clock clock, int maxCubes) {
        this(dimension, builder, stepper, clock, maxCubes, null);
    }

    /**
     * A store with a timing seam for the per-tick build budget ({@code ticker}
     * null = {@code System::nanoTime}). The seam lets a test drive the budget
     * measurement without wall-clock sleeps: the tick's build work must stay
     * within the budget measured on this clock.
     */
    public WorldQueryStore(String dimension, CubeBuilder builder, ResumableBuilder stepper,
                           Clock clock, int maxCubes, CoarseQuery.Ticker ticker) {
        this.dimension = dimension;
        this.builder = builder;
        this.stepper = stepper;
        this.clock = clock;
        this.maxCubes = maxCubes;
        this.ticker = ticker != null ? ticker : System::nanoTime;
    }

    public String dimension() { return dimension; }

    /** Mark the cube holding world position {@code (x, y, z)} dirty (block change). */
    public void markDirty(int x, int y, int z) {
        Key k = Key.of(dimension, ShellGeometry.cubeIndex(x), ShellGeometry.cubeIndex(y),
                ShellGeometry.cubeIndex(z));
        Entry e = built.get(k);
        if (e != null && !e.dirty) {
            e.dirty = true;
            publish();
        }
    }

    /** Mark a chunk column's cube column dirty (chunk load/unload). */
    public void markColumnDirty(int chunkX, int chunkZ) {
        int cx0 = Math.floorDiv(chunkX, 4), cz0 = Math.floorDiv(chunkZ, 4);
        boolean changed = false;
        for (int cy = 0; cy < ShellGeometry.Y_CUBES; cy++) {
            Entry e = built.get(Key.of(dimension, cx0, cy, cz0));
            if (e != null && !e.dirty) {
                e.dirty = true;
                changed = true;
            }
        }
        if (changed) publish();
    }

    private static boolean fresh(Entry e, long now) {
        return now - e.builtTick < REVERIFY_TICKS;
    }

    /** The entry's re-verify stamp (build tick), as stored. */
    long builtTickOf(int cx, int cy, int cz) {
        Entry e = built.get(Key.of(dimension, cx, cy, cz));
        return e == null ? -1 : e.builtTick;
    }

    private static boolean covers(Entry e, String[] targets) {
        for (String t : targets) {
            boolean found = false;
            for (String have : e.targets) if (have.equals(t)) { found = true; break; }
            if (!found) return false;
        }
        return true;
    }

    /**
     * The cube for the query, or {@code null} when it is not built yet. A built
     * cube that does not cover the requested targets is re-queued for the union
     * and reads not built. A <b>dirty</b> cube (an event hook saw a block change
     * or a chunk load/unload) is re-queued for a rebuild and reads as not built
     * ({@link #pending} is true) until the rebuild lands, so the shell is
     * reported pending rather than answering from a mask known to be stale. A
     * cube past its {@link #REVERIFY_TICKS} stamp is re-queued in the background
     * and its current mask is served in the meantime (stale-while-revalidate:
     * the fine layer is read live, so a stale mask can only miss a candidate,
     * never report a false hit; design §10).
     */
    public CoarseCube cube(int cx, int cy, int cz, String[] targets) {
        Key k = Key.of(dimension, cx, cy, cz);
        if (k.equals(inProgressKey)) return null; // cut off mid-build: not whole yet
        Entry e = built.get(k);
        if (e == null) {
            queue(k, targets, REQ_WALK);
            return null;
        }
        if (e.dirty) {
            // A known-stale cube is rebuilt; until it lands the query reports
            // the shell pending (the old mask is not an answer, see #pending).
            e.dirty = false;
            e.rebuildPending = true;
            queue(k, e.targets, REQ_DIRTY);
            return null;
        }
        if (e.staleUnknown) {
            // A read landed for one of this cube's unknown columns: the cube
            // was already re-queued by requeueUnknownCubes, read it as pending
            // until the rebuild lands.
            return null;
        }
        if (e.cube.hasUnknownColumns()) {
            // An unknown column (its saved-data read is still open, or the
            // chunk has never been generated): the cube cannot prove absence,
            // so it reads as pending until its read lands (requeueUnknownCubes
            // then re-queues the cube once, on new information: a landing
            // read). Re-queuing it here on every query would rebuild a cube
            // with settled never-generated columns forever.
            return null;
        }
        if (!covers(e, targets)) {
            queue(k, union(e.targets, targets), REQ_WALK);
            return null;
        }
        if (!fresh(e, clock.tick())) {
            queue(k, e.targets, REQ_REVERIFY);   // stale-while-revalidate: the mask below still answers
        }
        return e.cube;
    }

    /**
     * Whether the cube is waiting for a build. A cube is pending after it was
     * queued by a query (not built yet) or re-queued because it was dirty; a
     * cube past its re-verify stamp is re-queued in the background while its
     * current mask is still served (stale-while-revalidate).
     */
    public boolean pending(int cx, int cy, int cz, int shellRadius) {
        Key k = Key.of(dimension, cx, cy, cz);
        if (k.equals(inProgressKey)) return true; // a cube cut off mid-build is not whole
        String[] queuedTargets = queued.get(k);
        Entry e = built.get(k);
        if (e == null) return queuedTargets != null; // never built: waiting for the first build
        // A stale (past its re-verify stamp) built cube keeps answering from its
        // mask (stale-while-revalidate, see cube()): it is not pending, and a
        // probe never re-queues it (the walk does, through the server thread).
        if (e.dirty || e.rebuildPending) return queuedTargets != null && containsAll(queuedTargets, e.targets);
        if (e.staleUnknown || e.cube.hasUnknownColumns()) return true; // unknown column: saved data not in the mask yet
        if (queuedTargets != null && !covers(e, queuedTargets)) return true; // new targets: not built for them yet
        return false;                     // re-verify queues silently
    }

    private void queue(Key k, String[] targets) {
        queue(k, targets, REQ_WALK);
    }

    private void queue(Key k, String[] targets, String reason) {
        // §12d.1 accounting: only a queue() on an already-built cube is a
        // re-queue (cubes_requeued); a first build is counted as
        // cubes_first_built in put().
        if (built.containsKey(k)) countRequeue(reason);
        if (REQ_WALK.equals(reason)) priority.add(k);
        String[] existing = queued.get(k);
        if (existing == null) {
            queued.put(k, targets.clone());
            publish();
        } else if (!containsAll(existing, targets)) {
            queued.put(k, union(existing, targets));
            publish();
        }
    }

    private static boolean containsAll(String[] have, String[] want) {
        for (String w : want) {
            boolean found = false;
            for (String h : have) if (h.equals(w)) { found = true; break; }
            if (!found) return false;
        }
        return true;
    }

    private static String[] union(String[] a, String[] b) {
        int n = a.length;
        String[] out = new String[a.length + b.length];
        System.arraycopy(a, 0, out, 0, a.length);
        for (String s : b) {
            boolean found = false;
            for (int i = 0; i < n; i++) if (out[i].equals(s)) { found = true; break; }
            if (!found) out[n++] = s;
        }
        if (n == out.length) return out;
        String[] cut = new String[n];
        System.arraycopy(out, 0, cut, 0, n);
        return cut;
    }

    public int queueDepth() { return queued.size(); }
    public boolean hasPending() { return !queued.isEmpty(); }
    public int size() { return built.size(); }

    /**
     * Built cubes that still read pending: waiting for an unknown chunk
     * column's saved data ({@link Entry#staleUnknown}) or waiting for a queued
     * rebuild ({@link Entry#rebuildPending}/{@link Entry#dirty}). Reported in
     * the 5 s tick-accounting line as {@code pending_unknown}; O(built), called
     * once per accounting flush, not per tick. Not part of the query path.
     */
    public int pendingUnknownCount() {
        int n = 0;
        if (inProgressCube != null && inProgressCube.hasUnknownColumns()) n++; // cut off mid-build on an unknown column
        for (Entry e : built.values()) {
            if (e.staleUnknown || e.rebuildPending || e.dirty || e.cube.hasUnknownColumns()) n++;
        }
        return n;
    }

    /**
     * Test seam: calls to holdsLanded during the last requeueUnknownCubes.
     * Pins the O(landed) requeue: the cheap shape examines the 6 vertical
     * cubes of each landed column (at most 6 per landed column); the old
     * O(built x landed) shape (iterate every built cube, holdsLanded on it)
     * examines every built cube. Count is per landed pair x built-cube or
     * 6 x landed - the test asserts it stays at the landed bound even with
     * many settled built cubes present (reviewer: behaviourally identical
     * shapes cannot be told apart by queueDepth alone).
     */
    private int holdsLandedCalls;

    public int holdsLandedCalls() { return holdsLandedCalls; }

    /** Total zlib bytes of the coarse masks currently held in this store. */
    public long maskBytes() {
        return builtBytes;
    }

    /** An immutable counters snapshot safe to read from any thread. */
    public record Snapshot(int cubes, int pending, long bytes) {}

    /**
     * The published immutable view of one key the query walk reads off the
     * server thread (design §11, B1): the built cube when it is answerable
     * (not dirty, no stale-unknown, no unknown columns, and covering all the
     * targets the walk asks for — a cube with fewer targets has a null
     * {@code cube} here so the walk queues the union), and the pending flag
     * exactly as {@link #pending} would report it. {@code cube} is the
     * immutable {@link CoarseCube} instance (its masks never change once
     * built); the walk never sees the live {@code built}/{@code queued} maps
     * and never mutates the store.
     */
    public record Mask(String[] targets, CoarseCube cube, boolean pending, long builtTick, boolean everBuilt,
                       boolean waitable) {
        /**
         * Run 9 §12e.1: {@code waitable} is whether the pending cube has
         * something the walk can wait on — a queued build, an in-progress
         * build, a dirty rebuild, or a built cube whose unknown column has a
         * saved-data read in flight or a retry due. {@code pending && !waitable}
         * is a cube that is unknown with nothing reading it: the walk does not
         * post or wait on it (it answers the shell pending).
         */
        public Mask(String[] targets, CoarseCube cube, boolean pending, long builtTick, boolean everBuilt) {
            this(targets, cube, pending, builtTick, everBuilt, pending);
        }
    }

    /**
     * The published coarse-mask snapshot (design §11, B1): an immutable map
     * from {@link Key} to {@link Mask}, rebuilt on {@link #publish()} and
     * swapped behind a volatile reference. The walk reads this snapshot only;
     * it never calls the live {@code store.cube}/{#pending} and every mutation
     * (queuing, dirty clear, rebuild pending) stays on the server thread via
     * {@link #applyQueueRequests}.
     */
    public static final class MaskSnapshot {
        private final String dimension;
        private final Map<Key, Mask> masks;
        private final Key inProgress;
        /**
         * Run 9 §12e.1: the saved-data status of every chunk column the column
         * store had a record for when this snapshot was published (key
         * {@code chunkX<<32|chunkZ}); a column with no record is never read
         * (unknown). Null when the store has no saved-data source: an absent
         * cube is then absent world.
         */
        private final java.util.Map<Long, com.sigmastrain.aiplayermod.worldquery.GhostSource.Status> columnStatuses;

        /** Per-key mask generation (run 9 §12e.1); null on the constructor used before generations existed. */
        private long[] maskGenBySlot;
        private final java.util.Map<Key, Integer> slotOf;

        MaskSnapshot(String dimension, Map<Key, Mask> masks, Key inProgress) {
            this(dimension, masks, inProgress, new long[0], java.util.Collections.emptyMap(), null);
        }

        MaskSnapshot(String dimension, Map<Key, Mask> masks, Key inProgress, long[] maskGenBySlot,
                     java.util.Map<Key, Integer> slotOf) {
            this(dimension, masks, inProgress, maskGenBySlot, slotOf, null);
        }

        MaskSnapshot(String dimension, Map<Key, Mask> masks, Key inProgress, long[] maskGenBySlot,
                     java.util.Map<Key, Integer> slotOf, java.util.Map<Long, com.sigmastrain.aiplayermod.worldquery.GhostSource.Status> columnStatuses) {
            this.dimension = dimension;
            this.masks = masks;
            this.inProgress = inProgress;
            this.maskGenBySlot = maskGenBySlot;
            this.slotOf = slotOf;
            this.columnStatuses = columnStatuses;
        }

        /**
         * Run 9 §12e.1: whether a key this snapshot does not hold has saved
         * data on disk that may answer it — any of the cube's 16 chunk columns
         * is unknown (no record: never read) or PENDING (in flight / errored),
         * not settled ABSENT/READY/UNREADABLE. A bounded walk's provider counts
         * such an absent cube as pending and the ring wait queues it; a cube
         * over settled-absent columns is never-generated world (not pending),
         * as is any absent cube when the store has no saved-data source.
         */
        public boolean savedUnknown(Key k) {
            java.util.Map<Long, com.sigmastrain.aiplayermod.worldquery.GhostSource.Status> cols = columnStatuses;
            if (cols == null) return false;
            int cx0 = k.cx() * 4, cz0 = k.cz() * 4;
            for (int dx = 0; dx < 4; dx++) {
                for (int dz = 0; dz < 4; dz++) {
                    com.sigmastrain.aiplayermod.worldquery.GhostSource.Status st = cols.get((long) (cx0 + dx) << 32 | (cz0 + dz) & 0xFFFFFFFFL);
                    if (st == null || st == com.sigmastrain.aiplayermod.worldquery.GhostSource.Status.PENDING) return true;
                }
            }
            return false;
        }

        /** The key's generation in this snapshot; null when the key is not in it. */
        public Long generationOf(Key k) {
            java.util.Map<Key, Integer> sl = slotOf;
            if (sl == null) return null;
            Integer i = sl.get(k);
            if (i == null || maskGenBySlot == null || i < 0 || i >= maskGenBySlot.length) return null;
            return maskGenBySlot[i];
        }

        /** The masks map (read-only view); used by publish to compute the next generation array. */
        java.util.Map<Key, Mask> masksView() { return masks; }

        /** A pending cube's last-known targets from its mask, or null when it has none. */
        public String[] targetsOf(int cx, int cy, int cz) {
            Mask m = masks.get(Key.of(dimension, cx, cy, cz));
            return m != null ? m.targets() : null;
        }

        /** The snapshot's dimension key. */
        public String dimension() { return dimension; }

        /**
         * Bot sight (openspec/changes/bot-sight): the cube at {@code (cx, cy,
         * cz)} when the snapshot has a built, non-pending cube there — any
         * targets — because the presence layer and per-kind tally are filled
         * for every cube's palette walk regardless of its targets. Null when
         * the cube is not built, is pending, or its columns are unknown: the
         * sight walk then treats the cube as unknown, never as absence.
         */
        public CoarseCube anyCube(int cx, int cy, int cz) {
            Mask m = masks.get(Key.of(dimension, cx, cy, cz));
            if (m == null || m.pending() || m.cube() == null) return null;
            return m.cube();
        }

        /**
         * The cube at {@code (cx, cy, cz)} when the snapshot has one answerable
         * for {@code targets}; null otherwise (not built, dirty, unknown
         * columns, targets not covered, or in progress) — the walk queues the
         * request on the server thread and reports the shell pending. Never
         * mutates, never consults the live store.
         */
        public CoarseCube cube(int cx, int cy, int cz, String[] targets) {
            Key k = Key.of(dimension, cx, cy, cz);
            Mask m = masks.get(k);
            if (m == null) return null;
            if (m.pending()) return null;
            if (m.cube() == null) return null;
            if (!coversTargets(m.targets(), targets)) return null;
            return m.cube();
        }

        /**
         * Whether the cube is pending: an in-progress build, a queued
         * first/union build, a dirty rebuild, or an unknown column's saved
         * data (exactly {@link WorldQueryStore#pending} on the published
         * state).
         */
        public boolean pending(int cx, int cy, int cz, int shellRadius) {
            Key k = Key.of(dimension, cx, cy, cz);
            if (k.equals(inProgress)) return true;
            Mask m = masks.get(k);
            return m != null && m.pending();
        }

        /** Run 9 §12e.1: pending AND something to wait on (queued, in progress, dirty rebuild, unknown read in flight). */
        public boolean waitable(int cx, int cy, int cz, int shellRadius) {
            Key k = Key.of(dimension, cx, cy, cz);
            if (k.equals(inProgress)) return true;
            Mask m = masks.get(k);
            return m != null && m.pending() && m.waitable();
        }

        /**
         * The re-verify request for the cube at {@code (cx, cy, cz)}: the
         * mask's own targets when the published cube is answerable but past
         * its {@link WorldQueryStore#REVERIFY_TICKS} stamp ({@code nowTick}
         * captured at the call's start); null otherwise (no mask, not
         * answerable, or fresh). The walk queues this request through
         * {@link #applyQueueRequests} so the stale cube is rebuilt
         * stale-while-revalidate (the mask still answers meanwhile) exactly as
         * the live {@link WorldQueryStore#cube} did. Never mutates.
         */
        public String[] staleTargets(int cx, int cy, int cz, long nowTick) {
            Key k = Key.of(dimension, cx, cy, cz);
            Mask m = masks.get(k);
            if (m == null || m.pending() || m.cube() == null) return null;
            if (nowTick - m.builtTick() < REVERIFY_TICKS) return null;
            return m.targets();
        }

        /**
         * Whether the cube has ever been built (targets or unknown columns):
         * an absent extent whose cubes have all settled to built answers
         * {@code nearest: null} from the snapshot, never pending, for a cube
         * whose never-generated columns are marked empty (task 6.1).
         */
        public boolean everBuilt(int cx, int cy, int cz) {
            Mask m = masks.get(Key.of(dimension, cx, cy, cz));
            return m != null && m.everBuilt();
        }

        private static boolean coversTargets(String[] have, String[] want) {
            for (String w : want) {
                boolean found = false;
                for (String h : have) if (h.equals(w)) { found = true; break; }
                if (!found) return false;
            }
            return true;
        }
    }

    /** The published coarse-mask snapshot; republished by {@link #publish()}. */
    private volatile MaskSnapshot maskSnapshot = new MaskSnapshot("", Map.of(), null);

    /** The last published coarse-mask snapshot; safe to call from any thread. */
    public MaskSnapshot maskSnapshot() { return maskSnapshot; }

    // ── Run 9 §12e.1 (task 9.2): a walk waits for a pending ring inside its bound ──

    /** Guards {@link #changeGen} and {@link #changeCondition}; held only briefly, never across work. */
    private final java.util.concurrent.locks.ReentrantLock changeLock = new java.util.concurrent.locks.ReentrantLock();
    private final java.util.concurrent.locks.Condition changeCondition = changeLock.newCondition();

    /** Bumped on every published change (under {@link #changeLock}); a walk records it before it posts its requests. */
    private volatile long changeGen;

    /**
     * Wait for a change to this store's published mask since {@code sinceGen},
     * or for any key in {@code posted} (key → the mask generation the walk saw
     * before it posted that key's read) to move to a newer generation.
     *
     * <p>Returns at once when {@link #changeGen} has moved past {@code sinceGen}
     * or when any posted key's generation differs from the one recorded before
     * posting. Otherwise awaits the store's change signal for at most
     * {@code maxSliceNanos} (the walk passes min(remaining bound, 25 ms)), then
     * re-checks the same conditions: the caller re-reads
     * {@link #maskSnapshot()} and re-checks its ring.
     */
    public void waitForChange(long sinceGen, Map<Key, Long> posted, long maxSliceNanos) {
        changeLock.lock();
        try {
            if (changed(sinceGen, posted)) return;
            // One await: a signal (a published change) or the slice expiring
            // both return at once; the walk re-checks its ring either way.
            try {
                changeCondition.awaitNanos(Math.max(1L, maxSliceNanos));
            } catch (InterruptedException ie) {
                Thread.currentThread().interrupt();
            }
        } finally {
            changeLock.unlock();
        }
    }

    private boolean changed(long sinceGen, Map<Key, Long> posted) {
        if (changeGen != sinceGen) return true;
        if (posted == null) return false;
        for (Map.Entry<Key, Long> en : posted.entrySet()) {
            long now = maskGenOf(en.getKey());
            Long was = en.getValue();
            // A key posted while absent (gen 0L) is unchanged while it stays
            // absent; only a moved generation counts as a change.
            if (was == null || was.longValue() != now) return true;
        }
        return false;
    }

    /** Per-key mask generation (bumped on a pending/answerable change; 1 at first publish while pending). */
    private final java.util.Map<Key, Long> maskGen = new java.util.HashMap<>();

    /** Current store change generation (read before posting a read; a bump means something published). */
    public long changeGenNow() { return changeGen; }

    /** Current mask generation of a key, or 0L when the key is not in the published mask. */
    public long maskGenOf(Key k) {
        Long g = maskSnapshot.generationOf(k);
        return g == null ? 0L : g.longValue();
    }

    /** Generations of every key in {@code keys} that is in the published mask (a fresh map the walk owns). */
    public Map<Key, Long> generationsOf(Iterable<Key> keys) {
        MaskSnapshot s = maskSnapshot;
        Map<Key, Long> out = new java.util.LinkedHashMap<>();
        for (Key k : keys) {
            Long g = s.generationOf(k);
            if (g != null) out.put(k, g);
        }
        return out;
    }

    /** Run 9 §12e.3: the ghost read state (set by the tick from the store's ghost source); null = no skip. */
    private volatile GhostSource readState;

    /**
     * Set the ghost read state consulted by {@link #applyQueueRequests} (run 9
     * §12e.3) and published into the mask snapshot's column statuses (12e.1:
     * so a walk can tell a saved-only cube from never-generated world). A
     * fresh store has published nothing yet; publish once here so the very
     * first snapshot a walk reads carries the column statuses (all columns
     * unknown: never read, PENDING) instead of a null map that would make
     * every absent cube look like never-generated world.
     */
    public void setReadState(GhostSource rs) {
        this.readState = rs;
        publish();
    }

    /**
     * Run 11 B1 (design §12f.2): the column store behind this store's read
     * state, for the off-thread walk's worker-side saved-data answers (null
     * when none is wired).
     */
    public com.sigmastrain.aiplayermod.worldquery.GhostSource.ColumnStore readStateColumnStore() {
        GhostSource rs = readState;
        return rs == null ? null : rs.columnStoreForWalk();
    }

    /** Called by the build before it first stores the cube (run 9 §12e.2): the shared per-tick budget check. */
    private volatile java.util.function.BooleanSupplier buildBudget = () -> true;

    /** The tick's build-budget gate (never past its remaining budget: a cube builds only while time remains). */
    public void setBuildBudget(java.util.function.BooleanSupplier gate) { this.buildBudget = gate != null ? gate : () -> true; }

    /** True when the build budget still allows building the next cube (no gate = always). */
    boolean buildAllowed() { return buildBudget.getAsBoolean(); }

    /**
     * The store clock's current tick (the re-verify stamp's "now"). A plain
     * read of the clock, no store mutation; the caller captures it once at the
     * start of an off-thread query so the walk can test snapshot staleness.
     */
    public long nowTick() { return clock.tick(); }

    /**
     * Published counters, written on the server thread by {@link #publish()}
     * (after every mutation) and read from the HTTP thread by the index
     * route. At 94396a8 the route read the live {@code built} and
     * {@code queued} maps while the tick thread mutated them, raising
     * ConcurrentModificationException; this volatile snapshot is the fix.
     */
    private volatile Snapshot snapshot = new Snapshot(0, 0, 0);

    /**
     * O(1) publish from the cached per-cube byte totals. The zlib cache was
     * primed when each cube was built ({@link #tickBuildNanos}), so this never
     * deflates and never iterates a map on the HTTP thread's behalf.
     */
    public void publish() {
        publishDeferred = false;
        snapshot = new Snapshot(built.size(), queued.size(), builtBytes);
        // Rebuild the immutable coarse-mask snapshot off the same publish: the
        // map is fresh each time and immutable once built (immutable CoarseCube
        // masks; targets arrays cloned; pending computed from the state just
        // written). The walk reads only this reference.
        Map<Key, Mask> masks = new LinkedHashMap<>();
        for (Map.Entry<Key, Entry> en : built.entrySet()) {
            Key k = en.getKey();
            Entry e = en.getValue();
            boolean isPending = isPendingState(k, e);
            boolean answerable = !e.dirty && !e.staleUnknown && !e.cube.hasUnknownColumns();
            masks.put(k, new Mask(e.targets.clone(), answerable ? e.cube : null, isPending, e.builtTick,
                    e.everBuilt || e.cube.hasUnknownColumns() || e.staleUnknown, isWaitableState(k, e)));
        }
        for (Key k : queued.keySet()) {
            if (!masks.containsKey(k)) masks.put(k, new Mask(new String[0], null, true, -1L, false));
        }
        // Run 9 §12e.1: the per-key generation moves when the key's pending
        // bit or answerability changed since the last publish, and every key
        // first published while pending starts at 1L.
        MaskSnapshot prev = maskSnapshot;
        int n = masks.size();
        long[] gens = new long[n];
        java.util.Map<Key, Integer> slots = new java.util.HashMap<>(Math.max(16, n * 2));
        int i = 0;
        for (Map.Entry<Key, Mask> en : masks.entrySet()) {
            Key k = en.getKey();
            Mask m = en.getValue();
            slots.put(k, i);
            boolean pending = m.pending();
            boolean answerable = m.cube() != null;
            Mask pm = prev.masksView().get(k);
            Long pg = prev.generationOf(k);
            long g;
            if (pg == null) {
                g = pending ? 1L : 0L;
            } else {
                boolean pChanged = pm == null || pm.pending() != pending;
                boolean aChanged = pm == null || (pm.cube() != null) != answerable;
                g = (pChanged || aChanged) ? pg + 1L : pg;
            }
            gens[i++] = g;
        }
        // Run 9 §12e.1: a cube absent from the snapshot whose column's saved
        // data is still unknown to the store (never read, in flight or due) is
        // something a bounded walk waits for: publish the column store's
        // column statuses with the snapshot so the walk can tell a saved-only
        // cube from never-generated world. Null when the store has no
        // saved-data source (any absent cube is then absent world).
        GhostSource rs = readState;
        java.util.Map<Long, com.sigmastrain.aiplayermod.worldquery.GhostSource.Status> cols = rs != null ? rs.columnStatuses() : null;
        MaskSnapshot next = new MaskSnapshot(dimension, java.util.Collections.unmodifiableMap(masks), inProgressKey,
                gens, slots, cols == null ? null : java.util.Collections.unmodifiableMap(cols));
        maskSnapshot = next;
        changeLock.lock();
        try {
            changeGen++;
            changeCondition.signalAll();
        } finally {
            changeLock.unlock();
        }
    }

    /**
     * Run 9 §12e.1: a pending cube the walk can wait on — a queued first build,
     * a queued rebuild (dirty/in progress), or a built cube with an unknown
     * column whose saved-data read is in flight or due ({@link GhostSource#readInFlightOrDue}).
     * A built cube pending only because its unknown column has nothing reading
     * it (never requested, errored with retry not yet due, or at cap) is
     * pending but not waitable: the walk answers the shell pending without
     * posting or waiting on it.
     */
    boolean isWaitableState(Key k, Entry e) {
        if (k.equals(inProgressKey)) return true;
        String[] queuedTargets = queued.get(k);
        if (e == null) return queuedTargets != null;
        if (e.dirty || e.rebuildPending) return queuedTargets != null && containsAll(queuedTargets, e.targets);
        if (e.staleUnknown) return true;
        if (e.cube.hasUnknownColumns()) {
            // A read in flight or a retry due is something to wait on; isPendingState
            // already returned true (unknown columns). An unknown column with
            // nothing reading it answers pending without waiting.
            GhostSource rs = readState;
            return rs != null && rs.readInFlightOrDue(k);
        }
        if (queuedTargets != null && !covers(e, queuedTargets)) return true;
        return false;
    }

    /** Run 9 §12e.1: true when key is queued for a build (first or rebuild) on the live store. */
    public boolean isQueued(Key k) { return queued.containsKey(k); }

    /** Pending decision by the same rules as {@link #pending} (used by publish). */
    private boolean isPendingState(Key k, Entry e) {
        if (k.equals(inProgressKey)) return true;
        String[] queuedTargets = queued.get(k);
        if (e == null) return queuedTargets != null;
        if (e.dirty || e.rebuildPending) return queuedTargets != null && containsAll(queuedTargets, e.targets);
        if (e.staleUnknown || e.cube.hasUnknownColumns()) return true;
        if (queuedTargets != null && !covers(e, queuedTargets)) return true;
        return false;
    }

    /**
     * Apply the queue/pending requests the walk returned, on the server
     * thread in the caller's own turn (design §11 part 1): for each requested
     * key, queue it for the requested targets (the union) through the live
     * store. The walk itself never mutated the store. Returns the keys that
     * needed no work (already built, healthy and covering the targets) so the
     * caller can drop them from the walk's request map.
     */
    public List<Key> applyQueueRequests(Map<Key, String[]> requests) {
        List<Key> skipped = new ArrayList<>();
        if (requests == null || requests.isEmpty()) return skipped;
        boolean changed = false;
        for (Map.Entry<Key, String[]> r : requests.entrySet()) {
            Key k = r.getKey();
            if (!k.dimension().equals(dimension)) continue;
            // Run 8 §12d.1 (task 8.5): a cube already built (any age, inside
            // or past REVERIFY_TICKS) with no dirty flag, no rebuild pending,
            // no unknown columns and covering the requested targets is not
            // re-added; the caller prunes it from the walk's request map. A
            // stale cube is still served from its mask (stale-while-revalidate,
            // cube() :281-283): the fine layer is read live, so a stale mask
            // can only miss a candidate, never report a false hit — a walk
            // request for it is a no-op, not a rebuild. (A live walk that
            // re-queued a cube it had itself just had built, once the cube
            // passed REVERIFY_TICKS while the walk waited on fine reads,
            // rebuilt it again: run 8 re-verify churn.)
            Entry b = built.get(k);
            if (b != null && !b.dirty && !b.rebuildPending && !b.staleUnknown
                    && !b.cube.hasUnknownColumns() && containsAll(b.targets, r.getValue())) {
                skipped.add(k);
                continue;
            }
            // Run 9 §12e.3: a key already in `queued` whose queued targets
            // cover the request is not re-added (and not counted as
            // walk-requested); the caller drops it from the walk's request map.
            String[] existing = queued.get(k);
            if (existing != null && containsAll(existing, r.getValue())) {
                skipped.add(k);
                continue;
            }
            // Run 9 §12e.3: a built cube whose unknown columns have a saved-data
            // read in flight, or a retry due (attempts < cap, retry delay
            // elapsed, no read in flight), is not re-added; wait on the read
            // rather than churn. A column at cap with no read in flight settles
            // unreadable and the cube is re-queued once (unknown-landed).
            boolean unknownInFlightOrDue = b != null && (b.cube.hasUnknownColumns() || b.staleUnknown)
                    && !b.dirty && readState != null && readState.readInFlightOrDue(k);
            if (unknownInFlightOrDue) {
                skipped.add(k);
                continue;
            }
            // A built cube is never promoted to priority-build: only first builds are.
            priority.add(k);
            // §12d.3: only a queue() on an already-built cube counts as a
            // re-queue; an absent cube here is a first build. A dirty cube is
            // counted under REQ_DIRTY.
            if (b != null) countRequeue(b.dirty || b.rebuildPending ? REQ_DIRTY : REQ_WALK);
            if (existing == null) {
                queued.put(k, r.getValue().clone());
                changed = true;
            } else if (!containsAll(existing, r.getValue())) {
                queued.put(k, union(existing, r.getValue()));
                changed = true;
            }
        }
        if (changed) publish();
        return skipped;
    }


    /** The last published counters; safe to call from any thread. */
    public Snapshot snapshot() { return snapshot; }

    /**
     * Drain the build queue for up to {@code budgetMs} milliseconds of wall
     * time: build cubes until the budget is spent, then stop (the rest waits
     * for the next tick). Returns the number of cubes built. Called from the
     * server tick hook; the world is only read here.
     */
    public int tickBuild(int budgetMs) {
        return tickBuildNanos(budgetMs * 1_000_000L);
    }

    /**
     * Drain the build queue for up to {@code budgetNs} nanoseconds. The budget
     * is measured on every cube: a cube (or a reminder of it) is only finished
     * while time remains, never a whole cube past the cap (task 3.3). A cube
     * that the budget cuts off is continued on the next tick and stays pending
     * (its {@link #pending} is true) until it is whole. When the store has a
     * {@link ResumableBuilder} the cube is fed in slices; otherwise a cube
     * starts only when the whole budget is still ahead.
     */
    /**
     * Run 13 §12h.2: true when the last publish was deferred because the build
     * slice's budget was spent (the service republishes it in its next tick's
     * publish slice before any read of the store). {@link #publish()} clears it.
     */
    private volatile boolean publishDeferred;

    /** Run 13 §12h.2: true when a publish was deferred and is owed (test seam). */
    public boolean needsPublish() { return publishDeferred; }

    /**
     * Run 13 §12h.2: the end-of-build publish stays inside the build slice's
     * measured buildNs; when the slice's budget is already spent the publish
     * is deferred (marked dirty) instead of running past the deadline.
     */
    public int tickBuildNanos(long budgetNs) {
        if (queued.isEmpty() && inProgressKey == null) return 0;
        long start = ticker.nanoTime();
        int builtNow = 0;
        // 1. Continue a cube cut off by an earlier tick's budget.
        if (inProgressKey != null) {
            long remaining = budgetNs - (ticker.nanoTime() - start);
            boolean done = buildAllowed() && continueInProgress(Math.max(0, remaining));
            if (done) builtNow++;
            else {
                if (ticker.nanoTime() - start >= budgetNs) publishDeferred = true; else publish();
                return builtNow;
            }
        }
        // 2. Priority keys first (run 8 §12d.1, task 8.4): a pending query's
        //    shell builds before the background queue. Snapshot the priority
        //    keys present in queued (bounded by the shell cube count).
        java.util.ArrayList<Key> prioOrder = priority.isEmpty() ? null : new java.util.ArrayList<>();
        if (prioOrder != null) {
            for (Map.Entry<Key, String[]> en : queued.entrySet()) {
                if (priority.contains(en.getKey())) prioOrder.add(en.getKey());
            }
        }
        int pi = 0;
        // Two passes: pass 0 = priority keys (if any), pass 1 = the rest.
        for (int pass = 0; pass < 2; pass++) {
            if (pass == 0 && prioOrder == null) continue;
            if (pass == 1) {
                // Background pass: skip keys already visited in the priority pass.
                Iterator<Map.Entry<Key, String[]>> it = queued.entrySet().iterator();
                while (it.hasNext()) {
                    if (ticker.nanoTime() - start >= budgetNs) break;
                    Map.Entry<Key, String[]> en = it.next();
                    Key k = en.getKey();
                    if (pass == 1 && wasPriority(prioOrder, k)) continue;
                    if (!k.dimension().equals(dimension)) { it.remove(); priority.remove(k); continue; }
                    if (!buildAllowed()) break;
                    String[] targets = en.getValue();
                    if (stepper != null) {
                        it.remove(); priority.remove(k);
                        inProgressKey = k;
                        inProgressCube = CoarseCube.create(k.cx(), k.cy(), k.cz(), targets);
                        inProgressTargets = targets;
                        long remaining = budgetNs - (ticker.nanoTime() - start);
                        if (continueInProgress(Math.max(0, remaining))) builtNow++;
                        else break;
                    } else {
                        it.remove(); priority.remove(k);
                        CoarseCube c = CoarseCube.create(k.cx(), k.cy(), k.cz(), targets);
                        builder.build(c);
                        put(k, new Entry(c, targets, clock.tick()));
                        builtNow++;
                    }
                }
            } else {
                while (pi < prioOrder.size()) {
                    if (ticker.nanoTime() - start >= budgetNs) break;
                    Key k = prioOrder.get(pi++);
                    String[] targets = queued.get(k);
                    if (targets == null) { priority.remove(k); continue; }
                    if (!k.dimension().equals(dimension)) { queued.remove(k); priority.remove(k); continue; }
                    if (!buildAllowed()) break;
                    queued.remove(k); priority.remove(k);
                    priorityBuildCount++;
                    if (stepper != null) {
                        inProgressKey = k;
                        inProgressCube = CoarseCube.create(k.cx(), k.cy(), k.cz(), targets);
                        inProgressTargets = targets;
                        long remaining = budgetNs - (ticker.nanoTime() - start);
                        if (continueInProgress(Math.max(0, remaining))) builtNow++;
                        else break;
                    } else {
                        CoarseCube c = CoarseCube.create(k.cx(), k.cy(), k.cz(), targets);
                        builder.build(c);
                        put(k, new Entry(c, targets, clock.tick()));
                        builtNow++;
                    }
                }
            }
        }
        boolean spent = ticker.nanoTime() - start >= budgetNs;
        // §12h.2: a publish that would exceed the slice is deferred (the
        // service republishes it in its next slice before any read of the
        // store). A cube completed with nothing left to build publishes now so
        // its answer is visible this tick.
        if (spent && (builtNow == 0 || !queued.isEmpty() || inProgressKey != null)) {
            publishDeferred = true;
        } else {
            publish();
        }
        return builtNow;
    }

    /** One slice on the in-progress cube; true when it is now whole (and stored). */
    private static boolean wasPriority(java.util.ArrayList<Key> prioOrder, Key k) {
        if (prioOrder == null) return false;
        for (Key p : prioOrder) if (p.equals(k)) return true;
        return false;
    }

    private boolean continueInProgress(long budgetNs) {
        boolean done = stepper.step(inProgressCube, budgetNs);
        if (done) {
            put(inProgressKey, new Entry(inProgressCube, inProgressTargets, clock.tick()));
            inProgressKey = null;
            inProgressCube = null;
            inProgressTargets = null;
        }
        return done;
    }

    /** True when a cube is being built over ticks (pending until whole). */
    boolean hasInProgress() { return inProgressKey != null; }

    /**
     * Saved-data reads that landed since the last call (task 3.2): the store
     * is told which (dimension, chunk column) are ghost-ready now.
     */
    @FunctionalInterface
    public interface GhostSource {
        /** Drain the reads that landed: chunk column keys ({@code (chunkX, chunkZ)} pairs). */
        int[] drainLanded();
        /**
         * Drain columns that settled UNREADABLE at the read cap (design
         * §12d.3, task 8.2): same {@code (chunkX, chunkZ)} pairs; the drain
         * re-queues each holding cube once so it rebuilds and carries the
         * unreadable count. Default empty: sources without a settle state
         * need nothing.
         */
        default int[] drainSettled() { return new int[0]; }
        /**
         * Run 9 §12e.3: any column of cube {@code k} has a saved-data read in
         * flight, or a retry due. Default false (sources without columns).
         */
        default boolean readInFlightOrDue(WorldQueryStore.Key k) { return false; }
        /**
         * Run 9 §12e.1: the saved-data status of every chunk column this source
         * has a record for (key {@code chunkX<<32|chunkZ}), copied into the
         * mask snapshot at publish so the walk's provider can tell an absent
         * cube whose saved data may still answer it from never-generated
         * world. Default null (no saved-data source: absent cubes are absent).
         */
        default java.util.Map<Long, com.sigmastrain.aiplayermod.worldquery.GhostSource.Status> columnStatuses() { return null; }
        /**
         * Run 11 B1 (design §12f.2): the column store behind this read state,
         * so the off-thread walk can answer unloaded columns from saved data
         * on the worker (cold cubes, saved cells). Null for sources without
         * columns (the walk falls back to the store's pending path).
         */
        default com.sigmastrain.aiplayermod.worldquery.GhostSource.ColumnStore columnStoreForWalk() { return null; }
    }

    /**
     * Re-queue every built cube holding an unreadable-settled column once
     * (design §12d.3, task 8.2): the cube rebuilds, its unreadable column is
     * marked settled (not unknown), and it is no longer pending. Bounded and
     * resumable like {@link #requeueUnknownSliced}: the drained settled
     * columns are held in {@link #drainCursor} with a column / vertical-cube
     * position, so a slice that stops at the budget resumes on the next tick
     * and a settled column is never left behind. {@code settled[2i]} is
     * chunkX, {@code settled[2i+1]} chunkZ. Returns the cubes touched in this
     * slice.
     */
    public int requeueSettledSliced(int[] settled, long budgetNs) {
        boolean changed = false;
        int touched = 0;
        // The queue of settled columns awaiting their holding cube's re-queue:
        // the columns of the pass in progress plus, appended at the tail, any
        // column that settled while it was resuming. drainSettled() polls the
        // settled queue every tick, so a freshly settled column arrives as a
        // non-empty array during a pass; it must be merged, never discarded
        // (reviewer round-6 B1, REVIEW-code-85cbda7.md).
        if (settled != null && settled.length >= 2) {
            if (drainCursor.settled == null) {
                drainCursor.settled = settled;
                drainCursor.settledCol = 0;
                drainCursor.settledCy = 0;
            } else {
                int have = drainCursor.settled.length;
                int[] merged = java.util.Arrays.copyOf(drainCursor.settled, have + settled.length);
                System.arraycopy(settled, 0, merged, have, settled.length);
                drainCursor.settled = merged;
            }
        }
        if (drainCursor.settled == null) return 0;
        long start = System.nanoTime();
        outer:
        while (drainCursor.settledCol < drainCursor.settled.length / 2) {
            int[] s = drainCursor.settled;
            int lx = s[drainCursor.settledCol * 2];
            int lz = s[drainCursor.settledCol * 2 + 1];
            int ccx = lx >> 2, ccz = lz >> 2;
            while (drainCursor.settledCy < ShellGeometry.Y_CUBES) {
                int cy = drainCursor.settledCy;
                Key k = Key.of(dimension, ccx, cy, ccz);
                Entry e = built.get(k);
                if (e != null && (e.staleUnknown || e.cube.hasUnknownColumns())
                        && holdsLanded(k, e.cube, new int[]{lx, lz})) {
                    e.staleUnknown = true;
                    queue(k, e.targets, REQ_UNKNOWN_LANDED);
                    changed = true;
                    touched++;
                }
                drainCursor.settledCy++;
                if (budgetNs != Long.MAX_VALUE && System.nanoTime() - start >= budgetNs) {
                    if (drainCursor.settledCy >= ShellGeometry.Y_CUBES) {
                        drainCursor.settledCy = 0;
                        drainCursor.settledCol++;
                    }
                    break outer;
                }
            }
            if (drainCursor.settledCy >= ShellGeometry.Y_CUBES) {
                drainCursor.settledCy = 0;
                drainCursor.settledCol++;
            } else {
                break;
            }
        }
        if (drainCursor.settledCol >= drainCursor.settled.length / 2) drainCursor.settled = null; // pass complete
        if (changed) publish();
        return touched;
    }

    /**
     * Re-queue every built cube that holds an unknown chunk column and whose
     * column's saved-data read has landed: the cube is rebuilt (ghost feed)
     * and stays pending until the rebuild is whole. Also re-queues an
     * in-progress cube whose unknown columns just landed (it is restarted).
     */
    public void requeueUnknownCubes(GhostSource source) {
        requeueUnknownSliced(source, Long.MAX_VALUE);
    }

    /**
     * Tick drain state for a resumable {@link #requeueUnknownSliced} pass
     * (task 6.5): the landed columns of the pass being drained, the column
     * index reached, and the vertical cube index reached within it. Held by
     * the tick's drain side (the store service's per-store state), never per
     * call, so a slice that stops between cubes resumes exactly where it
     * stopped on the next tick.
     */
    public static final class DrainCursor {
        int[] landed;
        int col;   // next chunk column index (pair offset i = col * 2)
        int cy;    // next vertical cube index within that cube column
        // Settled (UNREADABLE) columns awaiting their holding cube's re-queue:
        // the same resumable shape as the landed pass (reviewer B2). The
        // drained array is held here, so a slice that stops at the budget
        // resumes on the next tick and no settled column is ever dropped.
        int[] settled;
        int settledCol;
        int settledCy;
        void clear() { landed = null; col = 0; cy = 0; settled = null; settledCol = 0; settledCy = 0; }
    }

    private final DrainCursor drainCursor = new DrainCursor();

    /** Test seam: the drain cursor's position (column pair index, vertical cube index); -1 = idle. */
    int[] drainCursorForTest() {
        if (drainCursor.landed == null) return new int[]{-1, -1};
        return new int[]{drainCursor.col, drainCursor.cy};
    }

    /**
     * The drain/rebuild path, budgeted per tick (task 6.5): every built cube
     * holding an unknown chunk column whose saved-data read has landed is
     * rebuilt (ghost feed) and stays pending until the rebuild is whole. The
     * work is sliced across ticks under {@code budgetNs} and resumes from the
     * held {@link DrainCursor}: a slice that stops between cubes leaves later
     * cubes' {@code staleUnknown} unset and unqueued until the resume; the
     * write is idempotent ({@code staleUnknown} already true) so a resumed
     * slice never double-queues. Returns the number of cubes it touched in
     * this slice.
     */
    public int requeueUnknownSliced(GhostSource source, long budgetNs) {
        long start = System.nanoTime();
        holdsLandedCalls = 0;
        // Resume a pass already in progress; otherwise take the landed columns
        // that queued up since the last drain (one bounded snapshot).
        if (drainCursor.landed == null) {
            int[] landed = source.drainLanded();
            if (landed == null || landed.length == 0) return 0;
            drainCursor.landed = landed;
            drainCursor.col = 0;
            drainCursor.cy = 0;
        }
        int[] landed = drainCursor.landed;
        int cols = landed.length / 2;
        boolean changed = false;
        int touched = 0;
        while (drainCursor.col < cols) {
            int lx = landed[drainCursor.col * 2];
            int lz = landed[drainCursor.col * 2 + 1];
            int ccx = lx >> 2, ccz = lz >> 2;
            while (drainCursor.cy < ShellGeometry.Y_CUBES) {
                int cy = drainCursor.cy;
                Key k = Key.of(dimension, ccx, cy, ccz);
                Entry e = built.get(k);
                if (e != null && !e.staleUnknown && e.cube.hasUnknownColumns()
                        && holdsLanded(k, e.cube, new int[]{lx, lz})) {
                    e.staleUnknown = true;
                    queue(k, e.targets, REQ_UNKNOWN_LANDED);
                    changed = true;
                    touched++;
                }
                drainCursor.cy++;
                // Check the budget between cubes only: the slice cursor never
                // depends on a cube's internals, and a tick that did work stops.
                if (budgetNs != Long.MAX_VALUE && System.nanoTime() - start >= budgetNs) {
                    if (drainCursor.cy >= ShellGeometry.Y_CUBES) {
                        drainCursor.cy = 0;
                        drainCursor.col++;
                    }
                    break;
                }
            }
            if (drainCursor.cy >= ShellGeometry.Y_CUBES) {
                drainCursor.cy = 0;
                drainCursor.col++;
            } else {
                break; // budget spent mid-column; resume here next tick
            }
        }
        boolean passDone = drainCursor.col >= cols;
        if (passDone) {
            // The whole pass was reached: settle the in-progress cube too and
            // reset the cursor for the next pass.
            int[] all = landed;
            if (inProgressKey != null && inProgressCube.hasUnknownColumns()
                    && holdsLanded(inProgressKey, inProgressCube, all)) {
                Key k = inProgressKey;
                String[] targets = inProgressTargets;
                CoarseCube old = inProgressCube;
                inProgressKey = null;
                inProgressCube = null;
                inProgressTargets = null;
                if (stepper != null) stepper.restart(old);
                queue(k, targets, REQ_UNKNOWN_LANDED);
                changed = true;
                touched++;
            }
            drainCursor.clear();
        }
        if (changed) publish();
        return touched;
    }

    /** Whether a resumable drain/rebuild pass is in progress (must keep the store ticked until it finishes). */
    public boolean drainInProgress() {
        return drainCursor.landed != null || drainCursor.settled != null;
    }

    /** Test seam: whether a resumable drain pass is in progress. */
    boolean drainInProgressForTest() {
        return drainCursor.landed != null || drainCursor.settled != null;
    }

    // ── Run 8 §12d.1/§12d.3 accounting (task 8.3): who re-queued a cube ──
    // Counted per reason at the single {@link #queue(Key,String,String)}
    // entry point the spec names: dirty (:250 + applyQueueRequests dirty),
    // walk-requested (cube() fresh-requeue :242, covers/re-verify :269/:273,
    // applyQueueRequests :539, sweep :749), unknown-landed (:713),
    // re-verify (:273). firstBuilt counts the first build of a key.
    private final java.util.Map<String, Integer> requeueCounts = new java.util.LinkedHashMap<>();
    private int firstBuiltCount;
    private int priorityBuildCount;

    public static final String REQ_DIRTY = "dirty";
    public static final String REQ_WALK = "walk-requested";
    public static final String REQ_UNKNOWN_LANDED = "unknown-landed";
    public static final String REQ_REVERIFY = "re-verify";

    private void countRequeue(String reason) {
        requeueCounts.merge(reason, 1, Integer::sum);
    }

    /** Drain and reset this store's requeue-reason counters (service accounting, task 8.3). */
    public java.util.Map<String, Integer> drainRequeueCounts() {
        if (requeueCounts.isEmpty()) return java.util.Collections.emptyMap();
        java.util.Map<String, Integer> out = new java.util.LinkedHashMap<>(requeueCounts);
        requeueCounts.clear();
        return out;
    }

    /** Drain and reset the count of keys built for the first time in this store. */
    public int drainFirstBuiltCount() {
        int n = firstBuiltCount;
        firstBuiltCount = 0;
        return n;
    }

    /** Drain and reset the count of priority builds (a pending query's shell built ahead). */
    public int drainPriorityBuildCount() {
        int n = priorityBuildCount;
        priorityBuildCount = 0;
        return n;
    }

    private boolean holdsLanded(Key k, CoarseCube cube, int[] landed) {
        holdsLandedCalls++;
        for (int i = 0; i + 1 < landed.length; i += 2) {
            int col = landed[i] - k.cx() * 4;
            int row = landed[i + 1] - k.cz() * 4;
            if (col < 0 || col >= 4 || row < 0 || row >= 4) continue;
            if (cube.columnUnknown(row * 4 + col)) return true; // ci = colZ * 4 + colX (B1)
        }
        return false;
    }

    /** Test seam: mark the built cube (and its current mask) past its re-verify stamp, so a stale cube can be posed without ticking the clock. */
    void ageBuiltForTest(int cx, int cy, int cz) {
        Key k = Key.of(dimension, cx, cy, cz);
        Entry e = built.get(k);
        if (e == null) throw new IllegalStateException("no built cube at " + cx + "," + cy + "," + cz);
        e.builtTick = clock.tick() - REVERIFY_TICKS - 1000;
    }

    private void put(Key k, Entry e) {
        Entry old = built.put(k, e);
        if (old == null) firstBuiltCount++;
        if (old != null) builtBytes -= old.bytes;
        e.staleUnknown = false; // a fresh build replaces any stale-unknown state
        builtBytes += e.bytes;
        while (built.size() > maxCubes) {
            Iterator<Map.Entry<Key, Entry>> it = built.entrySet().iterator();
            if (!it.hasNext()) break;
            Entry oldest = it.next().getValue();
            it.remove();
            builtBytes -= oldest.bytes;
        }
    }

    /** Drop all built cubes (world unload / dimension reset). */
    public void clear() {
        built.clear();
        queued.clear();
        if (stepper != null && inProgressCube != null) stepper.restart(inProgressCube);
        inProgressKey = null;
        inProgressCube = null;
        inProgressTargets = null;
        builtBytes = 0;
        publish();
    }
}

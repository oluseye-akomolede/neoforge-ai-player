package com.sigmastrain.aiplayermod.worldquery;

import net.minecraft.nbt.CompoundTag;
import net.minecraft.nbt.Tag;
import net.minecraft.resources.ResourceKey;
import net.minecraft.resources.ResourceLocation;
import net.minecraft.server.level.ServerChunkCache;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.world.level.ChunkPos;

import java.io.IOException;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ConcurrentLinkedQueue;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.function.Function;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Ghost load of unloaded chunk columns (task 3.2, spec "World Query Never
 * Loads a Chunk"): for a chunk column the build finds not loaded, its saved
 * NBT is read off the server thread from the region storage and parsed into
 * the coarse mask entry for that column, then the parsed data is dropped.
 * The chunk is never loaded, ticked or generated; a column with no saved data
 * (never generated, ABSENT) is finished-and-empty: once its read lands the
 * cube is rebuilt and the column is counted never-generated (it settles the
 * cube), and nothing is created for it. A column whose read errors stays
 * PENDING and unknown.
 *
 * <p>The read is the 1.21.1 chunk-storage path (design §9b):
 * {@code ChunkStorage.read(ChunkPos)} → {@code IOWorker.loadAsync} →
 * {@code RegionFileStorage.read}; {@code ChunkStorage.read} returns
 * {@code Optional.empty()} when the region holds no saved chunk. The result is
 * parsed on a worker thread, never on the server tick.
 */
final class GhostSource {

    private GhostSource() {}

    /** One chunk column's saved-data state, as the server thread sees it. */
    enum Status {
        /** The saved NBT is being read (or was never requested). */
        PENDING,
        /** Parsed sections of the column's saved data are available. */
        READY,
        /** The region holds no saved data for the column: never generated. */
        ABSENT,
        /**
         * The saved-data read failed {@code MAX_COLUMN_READ_ATTEMPTS} times:
         * settled (never re-requested again), counted {@code unreadable} in
         * the shell answer, and it does not hold its cube pending.
         */
        UNREADABLE
    }

    /** The saved-data state of one chunk column. */
    record State(Status status, SavedSections.ParsedSection[] sections) {
        static final State PENDING = new State(Status.PENDING, null);
        static final State ABSENT = new State(Status.ABSENT, null);
        static final State UNREADABLE = new State(Status.UNREADABLE, null);
    }

    /** Reads one chunk column's saved NBT off the server thread. */
    @FunctionalInterface
    interface SavedReader {
        /** Saved NBT of the chunk column (cx, cz), or empty when there is none. */
        CompletableFuture<Optional<CompoundTag>> read(int cx, int cz);
    }

    /** Parses a saved chunk NBT for the requested target block ids (off the server thread). */
    @FunctionalInterface
    interface SavedParser {
        SavedSections.ParsedSection[] parse(CompoundTag tag, String[] targets);
    }

    /**
     * The region-storage reader of a level: {@code ChunkStorage.read} on the
     * chunk map (the 1.21.1 API, design §9b). Callers are the build's tick
     * path, which never waits: the returned future completes on the IO worker.
     */
    static SavedReader regionReader(ServerLevel level) {
        ServerChunkCache cache = level.getChunkSource();
        return (cx, cz) -> cache.chunkMap.read(new ChunkPos(cx, cz));
    }

    /**
     * Per-dimension store of ghost column states, request dedupe and reads
     * that landed since the last server tick. The read and parse run on the
     * IO/worker threads; the maps are rebuilt on completion and drained on the
     * server thread by {@link #drainLanded()}.
     */
    static final class ColumnStore implements WorldQueryStore.GhostSource {
        private final SavedReader reader;
        private final SavedParser parser;

        /** Column key (cx, cz) → state. Read on the server thread; PENDING checked first so a completed state is never overwritten. */
        private final Map<Long, AtomicColumn> columns = new ConcurrentHashMap<>();
        /** Column keys whose read landed since the last drain. Concurrent: the IO worker adds while the server thread drains. */
        private final ConcurrentLinkedQueue<Long> landed = new ConcurrentLinkedQueue<>();
        /** Columns with a read in flight or a PENDING state (never-generated included). */
        private final AtomicInteger pendingCount = new AtomicInteger();

        ColumnStore(SavedReader reader, SavedParser parser) {
            this.reader = reader;
            this.parser = parser;
        }

        /** One column's state; {@link #state} publishes PENDING before anything else is written. */
        static final class AtomicColumn {
            volatile State state = State.PENDING;
            final AtomicBoolean requested = new AtomicBoolean();
            /** Reads issued for this column so far (cap {@link #MAX_COLUMN_READ_ATTEMPTS}). */
            final AtomicInteger attempts = new AtomicInteger();
            /** Tick clock value when the last read failed; -1 = never failed. */
            volatile long lastErrorTick = -1L;
            /** Last error's class/simple message, for the once-per-cause log. */
            volatile String lastError = "";
            /** Targets of the latest request, so a tick retry parses the same palette. */
            volatile String[] lastTargets = new String[0];

            AtomicColumn() {}
        }

        /**
         * Tick-clock backoff before an errored column read is re-issued
         * (design §12d.3, task 8.2).
         */
        static final int COLUMN_RETRY_TICKS = 100;

        /**
         * Maximum reads of one column (first try + retries) before it settles
         * {@link Status#UNREADABLE} and is never re-requested (design §12d.3).
         */
        static final int MAX_COLUMN_READ_ATTEMPTS = 3;

        /** Distinct error causes logged so far (test seam). */
        private final java.util.Set<String> loggedErrorCauses = ConcurrentHashMap.newKeySet();

        /** Total errored reads seen (the 5 s line's {@code column_read_errors}). */
        private final AtomicInteger readErrors = new AtomicInteger();

        /** Columns settled UNREADABLE so far (the 5 s line's {@code unreadable}). */
        private final AtomicInteger unreadableCount = new AtomicInteger();

        /** Distinct error causes logged so far (test seam). */
        int loggedErrorCauses() { return loggedErrorCauses.size(); }

        /** Errored reads seen so far (the 5 s line's {@code column_read_errors}). */
        int readErrorCount() { return readErrors.get(); }

        /** Drain and reset the errored-read count (per-window accounting, task 8.3). */
        int drainReadErrorCount() {
            return readErrors.getAndSet(0);
        }

        /** Columns settled UNREADABLE so far (the 5 s line's {@code unreadable}). */
        int unreadableTotal() { return unreadableCount.get(); }

        /** Tick clock driven by the tick hook; the retry sweep reads it. */
        private volatile java.util.function.LongSupplier tickClock = () -> 0L;

        /** The tick hook hands the column store the tick clock (test seam / production tick). */
        void setTickClock(java.util.function.LongSupplier clock) { if (clock != null) this.tickClock = clock; }

        /**
         * Log one distinct error cause once (class + simple message) and count
         * it; returns the cause key (test seam).
         */
        private String recordError(Throwable err) {
            readErrors.incrementAndGet();
            String cause;
            if (err == null) {
                cause = "null";
            } else {
                String msg = err.getMessage();
                cause = err.getClass().getName() + ": " + (msg == null ? "" : msg);
            }
            if (loggedErrorCauses.add(cause)) {
                LOGGER.warn("world_query column_read_errors: first cause: {}", cause);
            }
            return cause;
        }

        private static final org.slf4j.Logger LOGGER =
                org.slf4j.LoggerFactory.getLogger("aiplayermod.worldquery.GhostSource");

        /** State of the chunk column (cx, cz); unknown columns are PENDING until requested. */
        State state(int cx, int cz) {
            AtomicColumn c = columns.get(key(cx, cz));
            return c == null ? State.PENDING : c.state;
        }

        /** Number of columns whose saved data is not known yet (PENDING or in flight). */
        int pendingCount() { return pendingCount.get(); }

        /**
         * Reads actually in flight on the IO worker (requested, not yet
         * completed) — the tick line's {@code ghost_in_flight} (lead 22:16Z
         * (a)). Unlike {@link #pendingCount()}, a never-generated column
         * (ABSENT) drops out when its read completes: it is no longer in
         * flight and, once the landing is applied, it is counted never
         * generated and the cube settles (the errored read is the one that
         * stays PENDING and unknown for good).
         */
        private final AtomicInteger inFlight = new AtomicInteger();

        int inFlightTotal() { return inFlight.get(); }

        /**
         * Request the saved-data read of a column the build found unloaded and
         * not ready. The read runs off the server thread; nothing is waited
         * for here. A never-generated chunk returns {@code Optional.empty()}
         * → ABSENT (finished-and-empty: the landing settles the cube, nothing
         * is created).
         */
        void request(int cx, int cz, String[] targets) {
            long k = key(cx, cz);
            AtomicColumn col = columns.computeIfAbsent(k, x -> new AtomicColumn());
            // Settled columns (ABSENT, READY, UNREADABLE) are never re-requested.
            State cur = col.state;
            if (cur != null && cur.status() != Status.PENDING) return;
            // A cap-reached column with no read in flight can still be settled by land() (in the
            // instant between the last failing read and land()'s write); never re-request past the cap.
            if (col.attempts.get() >= MAX_COLUMN_READ_ATTEMPTS) return;
            if (!col.requested.compareAndSet(false, true)) return; // a read is in flight/queued
            issueRead(cx, cz, k, col, targets);
        }

        /** Issue one saved-data read (requested flag already set to true). */
        private void issueRead(int cx, int cz, long k, AtomicColumn col, String[] targets) {
            col.attempts.incrementAndGet();
            pendingCount.incrementAndGet();
            inFlight.incrementAndGet();
            String[] t = targets == null ? new String[0] : targets.clone();
            col.lastTargets = t;
            CompletableFuture<Optional<CompoundTag>> fut;
            try {
                fut = reader.read(cx, cz);
            } catch (RuntimeException ex) {
                // A failed read leaves the column unknown (PENDING), never created;
                // land it so pendingCount is decremented too.
                land(k, col, Optional.empty(), ex, t);
                return;
            }
            if (fut == null) { land(k, col, Optional.empty(), null, t); return; }
            fut.whenComplete((opt, err) -> land(k, col, opt, err, t));
        }

        /**
         * The tick-driven retry sweep (design §12d.3, task 8.2, reviewer B1):
         * re-issue the read of every errored column whose last error is at
         * least {@link #COLUMN_RETRY_TICKS} ticks old, with or without a walk
         * alive. After {@link #MAX_COLUMN_READ_ATTEMPTS} reads the column is
         * settled UNREADABLE (never re-requested; its cube stops pending) and
         * its key is queued in {@link #settled} for the drain to re-queue the
         * holding cube once. Returns the number of reads re-issued.
         */
        int retryErrored() {
            long now = tickClock.getAsLong();
            int retried = 0;
            for (Map.Entry<Long, AtomicColumn> en : columns.entrySet()) {
                if (examineRetryEntry(en, now)) retried++;
            }
            return retried;
        }

        /**
         * Run 13 §12h.2: the retry sweep examines at most this many columns
         * per tick, with a cursor that wraps round, so an all-errored map is
         * never walked in one tick. Every errored column is still revisited
         * within ceil(n / 64) ticks, far inside the retry interval.
         */
        static final int RETRY_SWEEP_BATCH = 64;

        /** Cursor into the last snapshot taken by {@link #tickRetrySlice}; wraps round. */
        private int retryCursor = 0;
        /** Columns examined by the last {@link #tickRetrySlice} call (test seam). */
        private int lastRetryExamined = 0;

        /** Columns examined by the last {@link #tickRetrySlice} call (test seam). */
        int lastRetryExamined() { return lastRetryExamined; }

        /** Total columns in the column map (test seam). */
        int columnCount() { return columns.size(); }

        /**
         * Run 13 §12h.2: one bounded slice of the retry sweep — examines at
         * most {@link #RETRY_SWEEP_BATCH} columns from a snapshot of the
         * column keys, starting at the cursor, wrapping round; the remaining
         * columns are examined on later ticks. Returns the number of reads
         * re-issued (and the number examined is {@link #lastRetryExamined}).
         */
        int tickRetrySlice(long nowTick) {
            tickClock = () -> nowTick;
            long now = nowTick;
            List<Long> keys = new ArrayList<>(columns.keySet());
            int n = keys.size();
            int retried = 0;
            if (n == 0) { lastRetryExamined = 0; retryCursor = 0; return 0; }
            if (retryCursor < 0 || retryCursor >= n) retryCursor = 0;
            int examined = Math.min(RETRY_SWEEP_BATCH, n);
            int i = retryCursor;
            for (int j = 0; j < examined; j++) {
                long k = keys.get(i);
                AtomicColumn col = columns.get(k);
                if (col != null && examineRetryColumn(k, col, now)) retried++;
                i++;
                if (i >= n) i = 0;
            }
            retryCursor = i;
            lastRetryExamined = examined;
            return retried;
        }

        /** One column of the retry sweep; returns true when a read re-issued. */
        private boolean examineRetryEntry(Map.Entry<Long, AtomicColumn> en, long now) {
            return examineRetryColumn(en.getKey(), en.getValue(), now);
        }

        private boolean examineRetryColumn(long k, AtomicColumn col, long now) {
            if (col.state != State.PENDING) return false;
            long errTick = col.lastErrorTick;
            if (errTick < 0) return false;                     // never failed: in flight or never requested
            // A cap-reached column whose last read is still in flight is NOT
            // settled here: land()'s failure path settles it once, when the
            // attempt actually fails (reviewer B1 — settling while the 3rd
            // read is in flight would settle twice and mark the column
            // UNREADABLE before its last attempt failed).
            if (col.requested.get()) return false;             // a read is already in flight/queued
            // Run 9 §12e.4: a column at the read cap with NO read in flight
            // is settled UNREADABLE here (single settle point): never
            // re-requested, counted unreadable, its holding cube queued in
            // `settled` so the drain re-queues it once and pending_unknown
            // reaches 0 at idle. An in-flight cap-reached read is left to
            // land()'s failure path (its single settle).
            if (col.attempts.get() >= MAX_COLUMN_READ_ATTEMPTS) {
                col.state = State.UNREADABLE;
                unreadableCount.incrementAndGet();
                settled.add(k);
                return false;
            }
            if (now - errTick < COLUMN_RETRY_TICKS) return false;
            if (!col.requested.compareAndSet(false, true)) return false;
            issueRead((int) (k >> 32), (int) (long) k, k, col, col.lastTargets);
            return true;
        }

        /** Columns newly settled UNREADABLE, awaiting the drain to re-queue their holding cube (server thread polls). */
        private final ConcurrentLinkedQueue<Long> settled = new ConcurrentLinkedQueue<>();

        /** Take the columns newly settled UNREADABLE since the last call (server thread). */
        @Override public int[] drainSettled() {
            int n = settled.size();
            if (n == 0) return new int[0];
            int[] out = new int[n * 2];
            int i = 0;
            Long k;
            for (int taken = 0; taken < n && (k = settled.poll()) != null; taken++) {
                out[i++] = (int) (k >> 32);
                out[i++] = (int) (long) k;
            }
            return java.util.Arrays.copyOf(out, i);
        }

        /** Test seam: tick clock value the retry sweep reads. */
        long nowTickForTest() { return tickClock.getAsLong(); }

        /**
         * Test seam (run 9 §12e.4 scenario "A column left PENDING at the read
         * cap settles on the next sweep"): put a column into the state that
         * scenario names literally — at the read cap, no read in flight, state
         * still PENDING. That state is not reachable by running the normal
         * read path (land()'s failure path settles the cap column itself), so
         * the sweep's own cap branch needs this seam to be exercised.
         */
        void putCapReachedPendingForTest(int cx, int cz, long lastErrorTick) {
            long k = key(cx, cz);
            AtomicColumn col = columns.computeIfAbsent(k, x -> new AtomicColumn());
            col.state = State.PENDING;
            col.requested.set(false);
            col.attempts.set(MAX_COLUMN_READ_ATTEMPTS);
            col.lastErrorTick = lastErrorTick;
            // pendingCount counts reads in flight, not errored columns; the
            // column has no read in flight, so it is left unchanged.
        }

        /**
         * Run 9 §12e.3: any column of cube {@code k} has a saved-data read in
         * flight, or a retry is due (errored before the cap, retry delay
         * elapsed, no read in flight). A column with no state (never
         * requested) is not "due": the walk's hand-back queues a first read.
         */
        @Override
        public boolean readInFlightOrDue(WorldQueryStore.Key k) {
            if (k == null) return false;
            int ccx = k.cx() >> 2, ccz = k.cz() >> 2;
            long now = tickClock.getAsLong();
            for (int dx = 0; dx < 4; dx++) {
                for (int dz = 0; dz < 4; dz++) {
                    AtomicColumn col = columns.get(key(ccx * 4 + dx, ccz * 4 + dz));
                    if (col == null) continue;
                    if (col.requested.get()) return true;
                    if (col.state.status != Status.PENDING) continue;
                    long errTick = col.lastErrorTick;
                    if (errTick >= 0 && col.attempts.get() < MAX_COLUMN_READ_ATTEMPTS
                            && now - errTick >= COLUMN_RETRY_TICKS) return true;
                }
            }
            return false;
        }

        /**
         * Run 9 §12e.1: the saved-data status of every column the store has
         * a record for (chunk-column key {@code chunkX<<32|chunkZ} → state's
         * status at the call), copied for the mask snapshot. A column with no
         * record is never read: its saved data is unknown.
         */
        @Override
        public Map<Long, Status> columnStatuses() {
            Map<Long, Status> out = new HashMap<>();
            for (Map.Entry<Long, AtomicColumn> en : columns.entrySet()) {
                out.put(en.getKey(), en.getValue().state.status());
            }
            return out;
        }

        /** Run 11 B1 (design §12f.2): the walk's worker-side saved-data source. */
        @Override
        public ColumnStore columnStoreForWalk() { return this; }

        /** Completion of one saved-data read (worker thread): the read is no longer in flight. */
        private void land(long k, AtomicColumn col, Optional<CompoundTag> opt, Throwable err, String[] targets) {
            State s;
            Throwable failure = null;
            if (err != null) {
                s = State.PENDING; // unknown until retried; never created
                failure = err;
            } else if (opt == null || opt.isEmpty()) {
                s = State.ABSENT;  // no saved data: never generated, settles the cube
            } else {
                try {
                    s = new State(Status.READY, parser.parse(opt.get(), targets));
                } catch (RuntimeException ex) {
                    s = State.PENDING; // malformed: unknown until retried; never created
                    failure = ex;
                }
            }
            inFlight.decrementAndGet();
            if (failure != null) {
                col.lastErrorTick = tickClock.getAsLong();
                col.lastError = recordError(failure);
                col.requested.set(false); // a retry (request or tick sweep) may issue the next read
                pendingCount.decrementAndGet();
                if (col.attempts.get() >= MAX_COLUMN_READ_ATTEMPTS) {
                    // Cap reached: settle UNREADABLE (never re-requested; the holding cube
                    // stops pending and rebuilds to carry the unreadable count).
                    // The single settle point: requested stays false and the state
                    // is UNREADABLE, so request() (status != PENDING), the sweep
                    // (state != PENDING) and re-request paths all skip it.
                    col.state = State.UNREADABLE;
                    unreadableCount.incrementAndGet();
                    settled.add(k);
                } else {
                    col.state = State.PENDING;
                }
            } else {
                col.state = s;
                pendingCount.decrementAndGet();
                landed.add(k);
            }
        }

        /**
         * Retry/settle driver for the tick hook (task 8.2): set the tick
         * clock, re-issue due errored reads. Returns the number of retried
         * reads.
         */
        int tickRetry(long nowTick) {
            tickClock = () -> nowTick;
            return retryErrored();
        }

        /**
         * Drain the columns whose read landed since the last call: pairs
         * {@code (chunkX, chunkZ)} as ints. Called on the server thread.
         */
        /** Test seam: run once after the drain sizes its output, to land a key mid-drain. */
        Runnable beforePoll = null;

        @Override
        public int[] drainLanded() {
            // The IO worker adds while this loop runs, so never size from a
            // snapshot of the queue: poll at most the entries seen at the start
            // (a streaming producer could otherwise keep the loop unbounded on
            // the server tick).
            int n = landed.size();
            if (n == 0) return new int[0];
            int[] out = new int[n * 2];
            int i = 0;
            Runnable hook = beforePoll;
            if (hook != null) hook.run(); // a read landing after the size snapshot
            Long k;
            for (int taken = 0; taken < n && (k = landed.poll()) != null; taken++) {
                out[i++] = (int) (k >> 32);
                out[i++] = (int) (long) k;
            }
            return java.util.Arrays.copyOf(out, i);
        }

        /** Drop all remembered column states (dimension unload). */
        void clear() {
            columns.clear();
            landed.clear();
            pendingCount.set(0);
            inFlight.set(0);
        }

        private static long key(int cx, int cz) {
            return ((long) cx << 32) | (cz & 0xffffffffL);
        }
    }
}

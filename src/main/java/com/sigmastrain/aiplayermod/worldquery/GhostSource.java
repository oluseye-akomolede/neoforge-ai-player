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
        ABSENT
    }

    /** The saved-data state of one chunk column. */
    record State(Status status, SavedSections.ParsedSection[] sections) {
        static final State PENDING = new State(Status.PENDING, null);
        static final State ABSENT = new State(Status.ABSENT, null);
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

            AtomicColumn() {}
        }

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
            if (!col.requested.compareAndSet(false, true)) return; // already requested once
            pendingCount.incrementAndGet();
            inFlight.incrementAndGet();
            String[] t = targets.clone();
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

        /** Completion of one saved-data read (worker thread): the read is no longer in flight. */
        private void land(long k, AtomicColumn col, Optional<CompoundTag> opt, Throwable err, String[] targets) {
            State s;
            boolean failed;
            if (err != null) {
                s = State.PENDING; // unreadable: unknown, never created
                failed = true;
            } else if (opt == null || opt.isEmpty()) {
                s = State.ABSENT;  // no saved data: never generated, settles the cube
                failed = false;
            } else {
                try {
                    s = new State(Status.READY, parser.parse(opt.get(), targets));
                    failed = false;
                } catch (RuntimeException ex) {
                    s = State.PENDING; // malformed: unknown, never created
                    failed = true;
                }
            }
            col.state = s;
            inFlight.decrementAndGet();
            if (failed) {
                // A failed read leaves the column unknown (PENDING, never created). It
                // is not re-requested (requested flag stays set) and nothing landed, but
                // it is no longer in flight: release its pending slot.
                pendingCount.decrementAndGet();
            } else {
                pendingCount.decrementAndGet();
                landed.add(k);
            }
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

package com.sigmastrain.aiplayermod.worldquery;

import java.util.LinkedHashMap;
import java.util.Map;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicLong;

/**
 * The query walk off the server thread (design §11).
 *
 * <p>One walk runs per call on a worker thread. The worker reads only the
 * store's published immutable {@link WorldQueryStore.MaskSnapshot} — never the
 * live {@code store.cube}/{@code pending} maps, and it mutates no store state.
 * The queue/pending requests the walk needs are collected in {@link Requests}
 * and applied by the caller on the server thread in its own turn
 * ({@link WorldQueryStore#applyQueueRequests}).
 *
 * <p>Fine reads ({@code ServerLevel.hasChunk}/{@code getBlockState}) are
 * <b>deferred</b> back to the server thread: the worker announces the request
 * and parks; the caller's own server-thread task pumps it (executes the read)
 * and resumes the walk with the answer. A walk step may contain several
 * candidate cells, so the pump executes every deferred read the worker has
 * queued for the current step (a batch) before handing it back.
 *
 * <p>The caller keeps its synchronous bounded wait: it waits at most its
 * bound, pumping deferred fine reads as they arrive; on expiry the worker is
 * cancelled, no further deferred read runs, and the caller reports the walk as
 * cut off ({@link Outcome#inProgress()} says whether a deferred read was still
 * pending at expiry — the route names {@code "reason": "in_progress"} vs
 * {@code "reason": "cut_off"}).
 */
public final class QueryEngine {

    /** Result of a bounded call: the answer (null = cut off), the server-thread wait and the worker walk wall time. */
    public record Outcome(CoarseQuery.Answer answer, long waitNs, long walkNs, boolean inProgress) {}

    private static final AtomicLong LABEL = new AtomicLong();
    private static final ExecutorService WORKERS = Executors.newCachedThreadPool(r -> {
        Thread t = new Thread(r, "world-query-walk-" + LABEL.incrementAndGet());
        t.setDaemon(true);
        return t;
    });

    /** The queue requests the walk recorded: key → targets (union of requests for that key). */
    public static final class Requests {
        private final Map<WorldQueryStore.Key, String[]> queue = new LinkedHashMap<>();

        synchronized void queue(WorldQueryStore.Key k, String[] targets) {
            String[] existing = queue.get(k);
            if (existing == null) {
                queue.put(k, targets.clone());
                return;
            }
            for (String w : targets) {
                boolean found = false;
                for (String h : existing) {
                    if (h.equals(w)) { found = true; break; }
                }
                if (!found) {
                    String[] grown = new String[existing.length + 1];
                    System.arraycopy(existing, 0, grown, 0, existing.length);
                    grown[existing.length] = w;
                    existing = grown;
                    queue.put(k, grown);
                }
            }
        }

        /**
         * A consistent snapshot of the recorded requests. The worker may still
         * be walking after the caller cancels at its bound (it calls
         * {@code queue} from its own thread), so the map is copied under this
         * object's monitor instead of handing back the live map for the
         * caller to iterate.
         */
        synchronized Map<WorldQueryStore.Key, String[]> queueMap() {
            return new LinkedHashMap<>(queue);
        }
    }

    private QueryEngine() {}

    /** The worker-side part: the walk, calling back into a cooperative channel for every step's fine reads. */
    private static final class World {
        // the walk reads these on the worker thread
        final String dimension;
        final WorldQueryStore.MaskSnapshot snap;
        final long nowTick;
        final Requests reqs = new Requests();
        final FineChannel fine;

        World(String dimension, WorldQueryStore.MaskSnapshot snap, long nowTick, FineChannel fine) {
            this.dimension = dimension;
            this.snap = snap;
            this.nowTick = nowTick;
            this.fine = fine;
        }

        CoarseQuery.Answer walk(int originX, int originZ, int startRadius, String[] targets,
                                long boundMs, CoarseQuery.Ticker ticker, AtomicLong walkNs) {
            long start = System.nanoTime();
            try {
                CoarseQuery.CubeProvider provider = (cx, cy, cz, ts) -> {
                    CoarseCube c = snap.cube(cx, cy, cz, ts);
                    WorldQueryStore.Key key = WorldQueryStore.Key.of(dimension, cx, cy, cz);
                    if (c == null) {
                        reqs.queue(key, ts);
                    } else {
                        // Reveal-while-stale: a cube past its re-verify stamp
                        // is re-queued silently and keeps answering from the
                        // snapshot, exactly as live WorldQueryStore.cube() did.
                        String[] stale = snap.staleTargets(cx, cy, cz, nowTick);
                        if (stale != null) reqs.queue(key, stale);
                    }
                    return c;
                };
                CoarseQuery.PendingProbe pending = (cx, cy, cz, s) -> snap.pending(cx, cy, cz, s);
                CoarseQuery.FineMatch fineMatch = (x, y, z, t) -> fine.step(x, y, z, t);
                return CoarseQuery.run(originX, originZ, startRadius, targets,
                        provider, fineMatch, pending, boundMs, ticker, null);
            } finally {
                walkNs.addAndGet(System.nanoTime() - start);
            }
        }
    }

    /**
     * Cooperative fine-read channel between the worker and the caller's
     * server-thread task. One step = one batch of fine reads (the walk's
     * {@link CoarseQuery.FineMatch} is called once per candidate cell, so a
     * batch is carried cell by cell: the worker queues cell 0, the caller
     * executes it, the worker resumes; the caller's pump loop keeps pumping
     * each cell as it arrives, so every fine read executes on the server
     * thread in the caller's own turn). A {@link FineMatch} call cannot batch
     * without changing the coarse walk, so the batch is exactly one read per
     * hand-off and the hand-off is a low-overhead rendezvous.
     */
    private static final class FineChannel {
        private final Object lock = new Object();
        private boolean requestPending;   // worker posted a cell read for the caller
        private boolean answerPending;    // caller posted the answer for the worker
        private int x, y, z, target;
        private boolean answer;
        private boolean cancelled;

        /** Worker side: post one fine read and park until the caller executes it. */
        boolean step(int x, int y, int z, int t) {
            synchronized (lock) {
                if (cancelled) return false;
                this.x = x; this.y = y; this.z = z; this.target = t;
                requestPending = true;
                answerPending = false;
                lock.notifyAll();
                while (!answerPending && !cancelled) {
                    try {
                        lock.wait();
                    } catch (InterruptedException ie) {
                        Thread.currentThread().interrupt();
                        cancelled = true;
                        return false;
                    }
                }
                if (cancelled) return false;
                return answer;
            }
        }

        /** Caller side: execute a posted fine read (on the server thread) and resume the worker. */
        boolean pumpOne(CoarseQuery.FineMatch fine) {
            synchronized (lock) {
                if (cancelled || !requestPending) return false;
                int fx = x, fy = y, fz = z, ft = target;
                requestPending = false;
                // Execute the live read on the caller's server thread.
                answer = fine.isTarget(fx, fy, fz, ft);
                answerPending = true;
                lock.notifyAll();
                return true;
            }
        }

        /** Whether the worker is parked on a posted fine read right now. */
        boolean waitingOnFine() {
            synchronized (lock) {
                return requestPending && !cancelled;
            }
        }

        void cancel() {
            synchronized (lock) {
                cancelled = true;
                lock.notifyAll();
            }
        }
    }

    /** The worker's walk result, published once the worker finishes. */
    private static final class WalkResult {
        volatile CoarseQuery.Answer answer;
        volatile boolean done;
    }

    /**
     * Run a bounded query off the server thread. The worker walks over the
     * store's published snapshot; the caller's own task pumps deferred fine
     * reads (on its server thread) up to the bound; the walk's queue requests
     * are applied through {@code applyRequests} in the caller's own turn.
     */
    public static Outcome run(WorldQueryStore store, CoarseQuery.FineMatch fine,
                              int originX, int originZ, int startRadius, String[] targets,
                              long boundMs, CoarseQuery.Ticker ticker,
                              java.util.function.Consumer<Map<WorldQueryStore.Key, String[]>> applyRequests) {
        long waitStart = System.nanoTime();
        WorldQueryStore.MaskSnapshot snap = store.maskSnapshot();
        long nowTick = store.nowTick();
        FineChannel channel = new FineChannel();
        World world = new World(store.dimension(), snap, nowTick, channel);
        WalkResult result = new WalkResult();
        AtomicLong walkNs = new AtomicLong();
        WORKERS.execute(() -> {
            try {
                result.answer = world.walk(originX, originZ, startRadius, targets, boundMs, ticker, walkNs);
            } catch (Throwable t) {
                result.answer = null;
            } finally {
                result.done = true;
                synchronized (channel.lock) {
                    channel.lock.notifyAll();
                }
            }
        });
        long deadline = waitStart + boundMs * 1_000_000L;
        boolean inProgress = false;
        boolean aborted = false;
        while (true) {
            // If the bound is spent: stop now. A deferred fine read still
            // posted by the worker is the "in_progress" cut-off (the walk was
            // waiting on a live read when the bound expired); never execute a
            // fine read past the bound.
            if (System.nanoTime() >= deadline) {
                inProgress = channel.waitingOnFine();
                aborted = true;
                channel.cancel();
                break;
            }
            // Execute any deferred fine read on this (the caller's server) thread.
            channel.pumpOne(fine);
            if (result.done) break;
            synchronized (channel.lock) {
                if (!result.done && !channel.requestPending) {
                    try {
                        channel.lock.wait(0, 200_000); // up to 200 µs hand-off
                    } catch (InterruptedException ie) {
                        Thread.currentThread().interrupt();
                        inProgress = channel.waitingOnFine();
                        aborted = true;
                        channel.cancel();
                        break;
                    }
                }
            }
        }
        long waitNs = System.nanoTime() - waitStart;
        // The walk's queue/pending requests are applied on the server thread
        // in the caller's own turn (never on the worker).
        if (applyRequests != null) {
            try {
                applyRequests.accept(world.reqs.queueMap());
            } catch (RuntimeException ignored) {
                // a request-apply failure must not lose the answer
            }
        }
        CoarseQuery.Answer answer = result.answer;
        if (aborted || answer == null || answer.cutOff()) {
            return new Outcome(null, waitNs, walkNs.get(), inProgress);
        }
        return new Outcome(answer, waitNs, walkNs.get(), false);
    }
}

package com.sigmastrain.aiplayermod.worldquery;

import java.util.LinkedHashMap;
import java.util.Map;
import java.util.Queue;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ConcurrentLinkedQueue;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicLong;

/**
 * The query walk off the server thread (design §11, §12b).
 *
 * <p>One walk runs per call on a worker thread. The worker reads only the
 * store's published immutable {@link WorldQueryStore.MaskSnapshot} — never the
 * live {@code store.cube}/{@code pending} maps, and it mutates no store state.
 * The queue/pending requests the walk needs are collected in
 * {@link Requests} and applied on the server thread in the caller's turn
 * ({@link WorldQueryStore#applyQueueRequests}).
 *
 * <p>Fine reads ({@code ServerLevel.hasChunk}/{@code getBlockState}) are
 * <b>deferred</b> to the server thread as small tasks: the worker posts a
 * {@link FineTask} to the shared {@link FineReadQueue} and parks on it. The
 * shared queue is drained by the tick hook (and, for a synchronous seam unit
 * test, by whoever drives it) under ONE shared per-tick budget; draining a task
 * executes the live read on the server thread and resumes the worker with the
 * answer. A task the budget did not reach stays queued for the next tick —
 * the walk stays in-progress, never cut off by the budget.
 *
 * <p>Each call has its own {@link Walk} handle: its result future completes
 * with the answer when the walk finishes, or exceptionally when the caller's
 * await expires ({@link Walk#expire()} → {@link Outcome#inProgress()} says
 * whether a fine read was still queued at expiry — the route names
 * {@code "reason": "in_progress"} vs {@code "reason": "cut_off"}).
 */
public final class QueryEngine {

    /** Result of a finished walk: the answer (also a cut-off one, its {@code cutOff} flag set), the server-thread fine-read work, the worker walk wall time. */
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

        synchronized Map<WorldQueryStore.Key, String[]> queueMap() {
            return new LinkedHashMap<>(queue);
        }

        /** Drop a key the store skipped (fresh built cube covering it): only applied keys remain. */
        public synchronized void drop(WorldQueryStore.Key k) {
            queue.remove(k);
        }

        /** Keys still pending hand-back (test seam). */
        synchronized int size() { return queue.size(); }

        /**
         * Run 9 §12e.1: key → the mask generation the walk saw just before it
         * posted that key's read. The walk removes a key once its generation
         * moved (the published mask answers it) or the store's changeGen moved.
         */
        private final Map<WorldQueryStore.Key, Long> posted = new LinkedHashMap<>();

        synchronized void post(WorldQueryStore.Key k, Long gen) {
            if (gen != null) posted.put(k, gen);
        }

        synchronized Map<WorldQueryStore.Key, Long> postedMap() {
            return new LinkedHashMap<>(posted);
        }

        synchronized void unpost(WorldQueryStore.Key k) { posted.remove(k); }

        synchronized int postedSize() { return posted.size(); }

        /**
         * Run 9 §12e.1: the walk's re-check after waitForChange. A posted key
         * whose published generation differs from the one recorded before
         * posting is answered/claimable in the fresh snapshot: remove it (and
         * the matching queued request) from the walk's requests. The rest stay.
         */
        synchronized void retainPosted(WorldQueryStore store) {
            java.util.Iterator<Map.Entry<WorldQueryStore.Key, Long>> it = posted.entrySet().iterator();
            while (it.hasNext()) {
                Map.Entry<WorldQueryStore.Key, Long> en = it.next();
                long now = store.maskGenOf(en.getKey());
                Long was = en.getValue();
                // Run 9 §12e.1: a key is outstanding only while its mask
                // generation is UNCHANGED. A ring cube that was absent when
                // posted has posted gen 0L; it moves only when a publish
                // first gives it a generation (or answers it). Comparing
                // "now == 0 means gone" would drop every not-yet-queued ring
                // cube from Requests.queue right after the first publish
                // (the hand-back accepting a sibling cube), so only the
                // moved generation drops it.
                if (was == null || was.longValue() != now) {
                    it.remove();
                    queue.remove(en.getKey());
                }
            }
        }
    }

    /**
     * One deferred fine read: the live check to run on the server thread and
     * the worker waiting for its answer.
     */
    public static final class FineTask {
        /**
         * Run 11 B2 (design §12f.2): one batched fine task carries at most this
         * many fine cells (a fine cell is a candidate 8³ cell, up to 512
         * positions); one fine task is one round-trip to the server thread and
         * one drain unit on the tick.
         */
        public static final int MAX_BATCH_CELLS = 1024;

        /**
         * Run 12 (design §12g.2, task 11.3): the most in-ring positions one
         * batched fine task may carry. A cell is up to 512 positions, so a
         * cell-only cap of 1024 cells is up to 524,288 position reads in one
         * task — orders of magnitude past a 2 ms tick budget. Measured live in
         * run 11: 1.7–2.7 ns per position read on the drain path, so this cap
         * is ~4–11 µs of getBlockState work per task (a few ticks at the 2 ms
         * budget when queued behind other work, and one early-exit check per
         * task so the nearest hit stops the scan).
         */
        public static final int MAX_BATCH_POSITIONS = 4096;

        final CoarseQuery.FineMatch fine;
        final int[] xs, ys, zs;
        final int target;
        final boolean[] hits;
        /** Per-position source of a hit: true = confirmed from saved data (not a live read). */
        final boolean[] saved;
        final Object lock = new Object();
        /** Next position in the batch for the tick's drain to run (resumes across ticks). */
        int cursor;
        boolean answered;
        boolean answer;
        boolean cancelled;
        /** Set by the tick when it picks this task from the queue and starts it: the queued state is over. */
        volatile boolean drained;

        FineTask(CoarseQuery.FineMatch fine, int[] xs, int[] ys, int[] zs, int target) {
            this.fine = fine; this.xs = xs; this.ys = ys; this.zs = zs;
            this.target = target;
            this.hits = new boolean[xs.length];
            this.saved = new boolean[xs.length];
        }

        FineTask(CoarseQuery.FineMatch fine, int x, int y, int z, int target) {
            this(fine, new int[]{x}, new int[]{y}, new int[]{z}, target);
        }

        /** Worker side: the per-position saved-data marks of the answered batch (null when cancelled). */
        boolean[] awaitSaved() {
            synchronized (lock) {
                if (cancelled || !answered) return null;
                return saved.clone();
            }
        }

        /** Worker side: post this task and park until the server thread answers or the walk is cancelled. */
        boolean awaitAnswer() {
            boolean[] r = awaitBatch();
            return r != null && r.length > 0 && r[0];
        }

        /**
         * Run 13d (lead send-back B): worker side: park until the whole batch
         * is answered, the walk is cancelled, or the walk's own bound
         * arrives ({@code boundCheck.nanoTime()} returns 1 once the bound is
         * spent, else the next slice end). Null when cancelled or when the
         * bound arrived first — the task is then marked cancelled (the
         * caller withdraws it from the queue) and the walk ends cut-off by
         * its own bound.
         */
        boolean[] awaitBatchUntil(CoarseQuery.Ticker boundCheck) {
            synchronized (lock) {
                while (!answered && !cancelled) {
                    long next = boundCheck.nanoTime();
                    long slice = next == 1L ? 25_000_000L
                            : Math.max(1_000_000L, Math.min(25_000_000L, next - System.nanoTime()));
                    if (next == 1L) {
                        cancelled = true;
                        lock.notifyAll();
                        return null;
                    }
                    try {
                        lock.wait(slice / 1_000_000L, (int) (slice % 1_000_000L));
                    } catch (InterruptedException ie) {
                        Thread.currentThread().interrupt();
                        cancelled = true;
                        return null;
                    }
                }
                if (cancelled) return null;
                return hits.clone();
            }
        }

        /** Worker side: park until the whole batch is answered; null when cancelled. */
        boolean[] awaitBatch() {
            synchronized (lock) {
                while (!answered && !cancelled) {
                    try {
                        lock.wait();
                    } catch (InterruptedException ie) {
                        Thread.currentThread().interrupt();
                        cancelled = true;
                        return null;
                    }
                }
                if (cancelled) return null;
                return hits.clone();
            }
        }

        /** Whether the worker is parked with the batch not yet answered (for the drain's budget check). */
        boolean isPending() {
            synchronized (lock) {
                return !answered && !cancelled;
            }
        }

        /**
         * Server side (Run 13d, send-back B): withdraw a task the walking
         * worker gave up on at its bound, so the tick's drain never runs a
         * batch no one is waiting for. Safe at any point: a tick that already
         * picked the task up sees the cancel and stops after its current cell.
         */
        void withdraw() {
            synchronized (lock) {
                cancelled = true;
                lock.notifyAll();
            }
        }

        /**
         * Server side: run the remaining positions of the batch until
         * {@code deadlineNs} (nanoTime), at least one. Returns true when the
         * whole batch is answered (the worker is resumed), false when the
         * budget cut it off mid-batch and it resumes on the next tick. A task
         * already answered or cancelled returns true (nothing left to run).
         */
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
                boolean r = fine.isTarget(xs[i], ys[i], zs[i], target);
                // The source of a hit travels with its answer (run 9 §12e.1):
                // asked right after the read, on the read's own thread.
                boolean s = r && fine.isSaved(xs[i], ys[i], zs[i]);
                synchronized (lock) {
                    hits[i] = r;
                    saved[i] = s;
                    if (cursor >= xs.length) {
                        answered = true;
                        lock.notifyAll();
                        return true;
                    }
                    if (deadlineNs != Long.MAX_VALUE && System.nanoTime() >= deadlineNs) return false;
                }
            }
        }

        /** Single-position compatibility (tests): run this task to completion. */
        boolean run() {
            return runBatch(Long.MAX_VALUE);
        }

        void cancel() {
            synchronized (lock) {
                cancelled = true;
                lock.notifyAll();
            }
        }
    }

    /**
     * The shared fine-read task queue (one per service, across all stores and
     * all queries): walks post {@link FineTask}s here; the tick hook drains
     * them under one shared per-tick budget ({@link #drain(long)}).
     */
    public static final class FineReadQueue {
        private final Queue<FineTask> tasks = new ConcurrentLinkedQueue<>();
        /**
         * Bot sight (openspec/changes/bot-sight): the kind fine reads share
         * this queue's drain budget (one budget across every query and
         * sight); each returns the block kind at its positions rather than
         * per-target booleans.
         */
        private final Queue<SightQuery.KindFineTask> kindTasks = new ConcurrentLinkedQueue<>();
        private final AtomicLong drained = new AtomicLong();
        /**
         * Run 11 B2 (design §12f.2 / task 10.5): the batches cut by the
         * per-tick budget and carried to the next tick, counted once per cut
         * (not per cell). The accounting line reports it as
         * {@code fine_batch_carry}.
         */
        private final AtomicLong carry = new AtomicLong();
        /**
         * Run 12 §12g.2: the largest batch (in positions) posted since the
         * last reset, and how many batches were posted — the read cap's test
         * seam (a route walk never posts a batch bigger than
         * {@link FineTask#MAX_BATCH_POSITIONS}).
         */
        private final AtomicLong maxPostedPositions = new AtomicLong();
        private final AtomicLong posted = new AtomicLong();

        void post(FineTask t) {
            posted.incrementAndGet();
            maxPostedPositions.accumulateAndGet(t.xs.length, Math::max);
            tasks.add(t);
        }

        /** Bot sight: post a kind fine read on the same queue and budget. */
        void post(SightQuery.KindFineTask t) {
            posted.incrementAndGet();
            maxPostedPositions.accumulateAndGet(t.positions(), Math::max);
            kindTasks.add(t);
        }

        /** Bot sight: drop a kind task the sight walk gave up on at its bound (no-op once drained; a task mid-drain is cancelled and skipped). */
        void withdraw(SightQuery.KindFineTask t) {
            t.cancel();
            kindTasks.remove(t);
        }

        /** Run 13d (send-back B): drop a task the walk gave up on at its bound (no-op once drained). */
        void withdraw(FineTask t) {
            tasks.remove(t);
        }

        /** The largest batch (positions) posted since the last reset (test seam). */
        public int maxPostedPositions() { return (int) maxPostedPositions.get(); }

        /** Number of batches posted since the last reset (test seam). */
        public long postedCount() { return posted.get(); }

        /** Reset the posted-batch counters (test seam). */
        public void resetPostedStatsForTest() { maxPostedPositions.set(0); posted.set(0); }

        /** Number of tasks drained so far (test seam). */
        public long drainedCount() { return drained.get(); }

        /** Batches cut by the per-tick budget and carried to the next tick (test seam). */
        public long carryCount() { return carry.get(); }

        /** Drain and return the carry count (per-window accounting). */
        public long drainCarry() { return carry.getAndSet(0L); }

        /** Number of tasks still queued (test seam). */
        public int depth() { return tasks.size() + kindTasks.size(); }

        /**
         * Run 13 test seam: drop queued fine-read tasks. {@link WorldQueryService#clearForTest}
         * calls this so a prior test's undrained fine reads do not consume the
         * next test's 2 ms tick budget (a leftover task could drain past the
         * deadline and starve that test's build slice).
         */
        public void clearForTest() {
            tasks.clear();
            kindTasks.clear();
        }

        /**
         * Drain queued fine-read tasks on the calling (server) thread until
         * the shared per-tick budget {@code budgetNs} is spent or the queue is
         * empty. Each task runs its live read and resumes its worker. Returns
         * the number of tasks drained. The queue is shared by every query: the
         * budget is one budget across all of them.
         */
        public int drain(long budgetNs) {
            long start = System.nanoTime();
            long deadline = budgetNs == Long.MAX_VALUE ? Long.MAX_VALUE : start + budgetNs;
            int n = 0;
            // Bot sight: kind fine reads share this same drain loop and
            // deadline; alternate with the world-query tasks so neither kind
            // starves the other under one budget.
            while (true) {
                FineTask t = tasks.poll();
                if (t != null) {
                    t.drained = true;
                    // Run the task's batch until the per-tick deadline. A task cut
                    // off mid-batch (run 8 §12d.2) is re-queued at the tail, so the
                    // next tick resumes it at its cursor after any queued tasks and
                    // no walk starves: reads per tick are bounded by time, not a count.
                    boolean done = t.runBatch(deadline);
                    if (!done) {
                        // Run 11 B2 (task 10.5): the budget cut this batch off
                        // mid-batch — the remainder carries to the next tick from
                        // the position reached, counted once per cut (not per cell).
                        carry.incrementAndGet();
                        tasks.add(t);
                        break;
                    }
                    drained.incrementAndGet();
                    n++;
                    if (budgetNs != Long.MAX_VALUE && System.nanoTime() >= deadline) break;
                }
                SightQuery.KindFineTask k = kindTasks.poll();
                if (k != null) {
                    if (!k.isPending()) continue; // cancelled at the walk's bound: never read
                    boolean done = k.runBatch(deadline);
                    if (!done) {
                        carry.incrementAndGet();
                        kindTasks.add(k);
                        break;
                    }
                    n++;
                    if (budgetNs != Long.MAX_VALUE && System.nanoTime() >= deadline) break;
                }
                if (t == null && k == null) break;
            }
            return n;
        }
    }

    private QueryEngine() {}

    /** A running walk: its result future, worker-side requests and fine-read work. */
    public static final class Walk {
        final CompletableFuture<Outcome> future = new CompletableFuture<>();
        final Requests reqs = new Requests();
        final AtomicLong walkNs = new AtomicLong();
        final FineReadQueue fineQueue;
        final WorldQueryStore store;
        volatile Thread worker;
        volatile long startedNs = System.nanoTime();
        volatile long fineWaitNs;
        volatile boolean cancelled;

        Walk(FineReadQueue fineQueue, WorldQueryStore store) {
            this.fineQueue = fineQueue;
            this.store = store;
        }

        /** The walk's result: completes with the Outcome when the walk ends, or exceptionally after expire(). */
        public CompletableFuture<Outcome> future() { return future; }

        /** Test seam: recorded requests still owed. */
        int reqsSizeForTest() { return reqs.size(); }

        /** Test seam: pending-ring keys the walk has posted and is waiting on (12e.1). */
        int postedSizeForTest() { return reqs.postedSize(); }

        /** Whether the walk is still running (has not finished and has not been expired). */
        public boolean isRunning() { return !future.isDone(); }

        /** The worker's walk wall time so far (for accounting while running). */
        public long walkNsSoFar() { return walkNs.get(); }

        /**
         * Run 11 A (design §12f.1): the walk's bound origin, stamped on the
         * issuing thread when the walk is issued — the handler deadline and
         * the walk's bound are on the same clock ({@code nanoTime}).
         */
        public long startedNs() { return startedNs; }

        /**
         * Expire this walk at its caller's await: cancels any queued fine
         * task (no live read runs after the await), stops the worker, completes
         * the future exceptionally, and returns whether a fine read was still
         * queued at expiry (the route's {@code "in_progress"} reason) — false
         * when the worker was still walking with no fine read pending ({@code "cut_off"}).
         */
        public boolean expire() {
            // Only the queued state is in-progress: the fine-read task is
            // posted and the tick budget has not reached it yet. A task the
            // tick already drained (the worker-reply state) is not.
            FineTask t0 = currentFine;
            boolean inProgress = t0 != null && !t0.drained && !t0.answered;
            cancelled = true;
            finished = true;
            FineTask t = currentFine;
            if (t != null) t.cancel();
            future.completeExceptionally(new Expired());
            return inProgress;
        }

        volatile boolean finished;
        volatile FineTask currentFine;
        /** Run 13 §12h.3: the walk's best partial answer so far (published
         *  after every completed shell), or null when no shell finished yet. */
        volatile CoarseQuery.Answer partialAnswer;

        /** The walk's best partial answer so far, or null when no shell has
         *  completed (run 13 §12h.3). Never blocks. */
        public CoarseQuery.Answer partialAnswer() { return partialAnswer; }

        /** Publish the walk's best partial answer after a completed shell
         *  (run 13 §12h.3); a cancelled walk publishes nothing further. */
        void publishPartial(CoarseQuery.Answer a) {
            if (!cancelled) partialAnswer = a;
        }

        /** Test seam (run 13c): the last published answer, whatever the cancel flag. */
        public CoarseQuery.Answer lastPublishedForTest() { return partialAnswer; }
    }

    /** Thrown to the route when its await expired on a walk. */
    public static final class Expired extends Exception {}

    /**
     * Start a walk off the server thread (non-blocking): the walk runs on a
     * worker over the store's published snapshot, posts its fine reads to the
     * shared {@code fineQueue}, and completes its future with the
     * {@link Outcome}. The caller awaits {@link Walk#future()} (the route, on
     * the HTTP thread) or polls {@link Walk#isRunning()} (the direct path, on
     * a later tick) — neither ever waits on the server thread.
     */
    public static Walk start(WorldQueryStore store, FineReadQueue fineQueue, CoarseQuery.FineMatch fine,
                             int originX, int originZ, int startRadius, String[] targets,
                             long boundMs, CoarseQuery.Ticker ticker) {
        return start(store, fineQueue, fine, originX, originZ, startRadius, targets, boundMs, ticker, 0L);
    }

    /**
     * Run 11 A (design §12f.1): the walk's bound origin is {@code startedNs}
     * when given (stamped on the issuing thread before the server-thread hop
     * that issues the walk), else the moment the walk is issued here. The
     * walk's completion wall time is recorded exactly once, on the worker
     * (`WorldQueryService.recordWalkAccounting`) — whether the caller reads
     * the Outcome or not (design §12f.3).
     */
    public static Walk start(WorldQueryStore store, FineReadQueue fineQueue, CoarseQuery.FineMatch fine,
                             int originX, int originZ, int startRadius, String[] targets,
                             long boundMs, CoarseQuery.Ticker ticker, long startedNs) {
        Walk walk = new Walk(fineQueue, store);
        long origin = startedNs != 0L ? startedNs : walk.startedNs;
        walk.startedNs = origin;
        WorldQueryStore.MaskSnapshot snap = store.maskSnapshot();
        long nowTick = store.nowTick();
        final long boundOrigin = startedNs;
        WORKERS.execute(() -> {
            walk.worker = Thread.currentThread();
            long w0 = System.nanoTime();
            try {
                // Run 11 A: the walk clock is the caller's (System.nanoTime in
                // production); the bound origin is startedNs (stamped on the
                // issuing thread, same clock) or, when none was given, the
                // clock's first read at the walk's start.
                CoarseQuery.Answer answer = walkSync(snap, store, nowTick, walk.reqs, fineQueue,
                        fine, originX, originZ, startRadius, targets, boundMs, ticker, walk, boundOrigin);
                long walkTime = System.nanoTime() - w0;
                // Run 11 (design §12f.3, task 10.6): the worker records the
                // walk's wall time once at its completion, before the Outcome
                // is published, whether the handler read the Outcome or
                // expired the walk at its deadline (a walk with no Outcome at
                // the deadline is counted once in walks_expired and once in
                // walk_ms — the two fields are independent).
                WorldQueryService.get().recordWalkAccounting(walkTime);
                if (!walk.cancelled) {
                    walk.finished = true;
                    // Run 11 A (api-http spec, "Bounded walk answers are 200"):
                    // the Outcome carries the walk's own answer whether its
                    // bound ended it in a pending shell (cutOff = false) or
                    // cut it off mid-shell (cutOff = true); the answer's own
                    // cutOff flag tells the two apart.
                    walk.future.complete(new Outcome(answer,
                            walk.fineWaitNs, walkTime, false));
                }
            } catch (Throwable t) {
                if (!walk.future.isDone()) walk.future.completeExceptionally(t);
            }
        });
        return walk;
    }

    /** Apply the walk's recorded queue requests on the server thread (the caller's turn). */
    public static void applyRequests(WorldQueryStore store, Walk walk) {
        Map<WorldQueryStore.Key, String[]> reqs = walk.reqs.queueMap();
        if (reqs.isEmpty()) return;
        // Run 8 §12d.1 / N2: keys the store skipped (already built fresh and
        // covering the targets) are dropped from the walk's map by the caller
        // — the walk reads an immutable snapshot and never observes freshness.
        for (WorldQueryStore.Key k : store.applyQueueRequests(reqs)) walk.reqs.drop(k);
    }

    /**
     * Run 9 §12e.1: record the key's mask generation just before posting its
     * request, then post the request on the server thread through the same
     * applyRequests path the tick's hand-back loop uses.
     */
    private static void postAndRecord(WorldQueryStore store, Requests reqs, WorldQueryStore.Key key,
                                      String[] ts) {
        // A key the walk already dropped may have moved again since its
        // generation changed: re-post it with its current generation.
        reqs.queue(key, ts);
        long g = store.maskGenOf(key);
        reqs.post(key, g);
    }

    private static CoarseQuery.Answer walkSync(WorldQueryStore.MaskSnapshot snap0, WorldQueryStore store,
                                               long nowTick, Requests reqs, FineReadQueue fineQueue,
                                               CoarseQuery.FineMatch fine, int originX, int originZ,
                                               int startRadius, String[] targets, long boundMs,
                                               CoarseQuery.Ticker ticker, Walk walk, long startedNs) {
        String dimension = store.dimension();
        CoarseQuery.Ticker clock = ticker != null ? ticker : System::nanoTime;
        // Run 9 §12e.1: the walk re-reads the store's published snapshot after
        // each waitForChange (a pending ring settles while the walk is inside
        // its bound), so the provider and pending probe read a holder, not the
        // snapshot captured at start.
        java.util.concurrent.atomic.AtomicReference<WorldQueryStore.MaskSnapshot> snapRef =
                new java.util.concurrent.atomic.AtomicReference<>(snap0);
        // Run 11 B1 (§12f.2): the walk answers unloaded columns' cells on the
        // worker from the column store's saved data. The store's read state
        // is the ColumnStore the route/build path registered.
        GhostSource.ColumnStore colStore = store.readStateColumnStore();
        // Run 11 A: one cancel flag for the walk (the handler's walk.expire()
        // sets walk.cancelled), polled by the engine and the saved reader.
        java.util.function.BooleanSupplier cancel = () -> walk.cancelled;
        CoarseQuery.CubeProvider provider = (cx, cy, cz, ts) -> {
            WorldQueryStore.MaskSnapshot snap = snapRef.get();
            CoarseCube c = snap.cube(cx, cy, cz, ts);
            WorldQueryStore.Key key = WorldQueryStore.Key.of(dimension, cx, cy, cz);
            if (c == null) {
                // Run 11 B1 (§12f.2): a cold cube is answered from saved data
                // on this (worker) thread when every column it spans is
                // settled in the column store (READY saved sections, ABSENT
                // never-generated, UNREADABLE): no tick-budgeted build is
                // waited for. A cold cube with any PENDING column falls back
                // to the store's pending path (request + wait inside the
                // bound). Only a match that knows which chunks are loaded may
                // take this path, and only when NONE of the cube's columns is
                // loaded (a loaded chunk is read live, spec R-12f.4).
                CoarseCube cold = fine.knowsLoadedChunks() && !anyColumnLoaded(fine, cx, cz)
                        ? savedCubeOnWorker(colStore, cx, cy, cz, ts) : null;
                if (cold != null) return cold;
                // Run 11 B1: a cold cube whose columns were requested by the
                // ring wait but are not settled yet (a read still in flight)
                // is pending; it is not posted to the server thread — the
                // ring wait keeps waiting inside the bound and the walk ends
                // pending there when the bound passes.
                if (fine.knowsLoadedChunks() && colStore != null && !anyColumnLoaded(fine, cx, cz)) {
                    return null;
                }
                postAndRecord(store, reqs, key, ts);
            } else {
                // Reveal-while-stale: a cube past its re-verify stamp is
                // re-queued silently and keeps answering from the snapshot.
                String[] stale = snap.staleTargets(cx, cy, cz, nowTick);
                if (stale != null) postAndRecord(store, reqs, key, stale);
            }
            return c;
        };
        // The pending probe: a pending ring posts its cubes' requests and the
        // walk waits inside its bound (min(remaining, 25 ms) slices) for the
        // store to publish, re-checking the ring on the fresh snapshot. The
        // ring answers pending only when the bound ends while still pending
        // (or the caller cancelled).
        // Run 11 A: the bound origin is startedNs (stamped on the issuing
        // thread) when the route gave one; otherwise the walk's own clock at
        // its issue (one read, shared with CoarseQuery and the saved reader
        // so all three use the same t0).
        long t0 = startedNs != 0L ? startedNs : clock.nanoTime();
        CoarseQuery.Options options = CoarseQuery.Options.at(t0, cancel,
                walk::publishPartial);
        // Run 11 B1: the worker-side saved reader shares the walk's bound
        // (t0 + boundMs) and its cancel flag.
        long deadlineNs = boundMs > 0 ? t0 + boundMs * 1_000_000L : Long.MAX_VALUE;
        CoarseQuery.SavedReader saved = colStore == null ? null
                : new CoarseQuery.SavedReader(colStore, targets, store, clock, deadlineNs, cancel);
        return CoarseQuery.run(originX, originZ, startRadius, targets, provider,
                deferredFine(fine, fineQueue, walk, () -> {
                    // Wait slices expire at the walk's own bound (t0 + boundMs
                    // on the walk's clock, never extended).
                    long now = clock.nanoTime();
                    return now >= deadlineNs ? 1L : now + 25_000_000L;
                }),
                pendingProbe(store, reqs, targets, snapRef, clock, walk, colStore, fine), boundMs,
                clock, null, options, saved);
    }

    /** Whether any of the cube's 16 chunk columns is loaded (already-loaded lookup on the match). */
    private static boolean anyColumnLoaded(CoarseQuery.FineMatch fine, int cubeX, int cubeZ) {
        int baseX = cubeX * 4, baseZ = cubeZ * 4;
        for (int col = 0; col < 4; col++) {
            for (int row = 0; row < 4; row++) {
                if (fine.chunkLoaded(baseX + col, baseZ + row)) return true;
            }
        }
        return false;
    }

    /**
     * Run 11 B1 (design §12f.2): build the cube at (cx, cy, cz) on this
     * (worker) thread from the column store's saved data — no tick-budgeted
     * build waited for, no chunk loaded. Every column the cube spans is read
     * through the same ghost decision as the builder ({@link
     * WorldQueryService#feedGhostOrUnknownSlot} is the live builder's; here
     * only its settled branches apply):
     * <ul>
     *   <li>READY: the column's saved sections become ghost hint bits
     *       ({@code feedGhostSection}); a saved block at a cell the mask
     *       holds is confirmed by {@link CoarseQuery.SavedCells} on this
     *       thread (never a live read).</li>
     *   <li>ABSENT: the column is never-generated (finished-and-empty);</li>
     *   <li>UNREADABLE: settled unreadable (finished, counted per shell);</li>
     *   <li>PENDING: the saved read is not known yet — the cube is NOT
     *       answered here (returns null; the store's pending path requests
     *       and waits inside the walk's bound).</li>
     * </ul>
     * A cube whose columns are all never-generated returns the never-generated
     * cube (none loaded, finished-and-empty). Returns null when any column is
     * PENDING.
     *
     * <p>A column never requested is PENDING: it is requested here first (the
     * read runs off the server thread, on the IO worker). When the read has
     * already landed synchronously (a completed future) the state is settled
     * by the time it is re-read; an asynchronous read leaves the cube to the
     * store's pending path.
     */
    static CoarseCube savedCubeOnWorker(GhostSource.ColumnStore colStore, int cx, int cy, int cz,
                                        String[] targets) {
        if (colStore == null) return null;
        for (int row = 0; row < CoarseCube.COLUMNS; row++) {
            for (int col = 0; col < CoarseCube.COLUMNS; col++) {
                int chunkX = cx * 4 + col;
                int chunkZ = cz * 4 + row;
                GhostSource.State st = colStore.state(chunkX, chunkZ);
                if (st != null && st.status() == GhostSource.Status.PENDING) {
                    colStore.request(chunkX, chunkZ, targets);
                }
            }
        }
        CoarseCube cube = CoarseCube.create(cx, cy, cz, targets);
        int cubeY0 = cy * com.sigmastrain.aiplayermod.worldquery.ShellGeometry.CUBE;
        for (int row = 0; row < CoarseCube.COLUMNS; row++) {
            for (int col = 0; col < CoarseCube.COLUMNS; col++) {
                int chunkX = cx * 4 + col;
                int chunkZ = cz * 4 + row;
                int wx0 = chunkX * 16;
                int wz0 = chunkZ * 16;
                int ci = row * CoarseCube.COLUMNS + col;
                GhostSource.State st = colStore.state(chunkX, chunkZ);
                if (st != null && st.status() == GhostSource.Status.PENDING) {
                    // A column the ring's request just issued may land while
                    // this cube is being built (asynchronous store): ask once
                    // more before leaving the cube to the pending path.
                    colStore.request(chunkX, chunkZ, targets);
                    st = colStore.state(chunkX, chunkZ);
                }
                if (st == null || st.status() == GhostSource.Status.PENDING) {
                    // Not settled: leave the cube to the store's pending path.
                    return null;
                }
                if (st.status() == GhostSource.Status.READY) {
                    for (int sy = 0; sy < 4; sy++) {
                        int wy0 = cubeY0 + sy * 16;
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
                    }
                } else if (st.status() == GhostSource.Status.ABSENT) {
                    cube.markNeverGenerated(ci, wx0, wz0);
                } else {
                    cube.markUnreadableColumn(ci, wx0, wz0);
                }
            }
        }
        return cube;
    }

    private static CoarseQuery.PendingProbe pendingProbe(WorldQueryStore store, Requests reqs, String[] targets,
                                                         java.util.concurrent.atomic.AtomicReference<WorldQueryStore.MaskSnapshot> snapRef,
                                                         CoarseQuery.Ticker clock, Walk walk,
                                                         GhostSource.ColumnStore colStore, CoarseQuery.FineMatch fine) {
        String dimension = store.dimension();
        return new CoarseQuery.PendingProbe() {
            private volatile long t0;
            private volatile long boundNs;
            @Override public void walkBound(long t0Ns, long boundMsNs) { this.t0 = t0Ns; this.boundNs = boundMsNs; }
            @Override public long nowNs() { return clock.nanoTime(); }
            private long deadline() { return boundNs > 0 ? t0 + boundNs : Long.MAX_VALUE; }

            @Override
            public boolean pending(int cx, int cy, int cz, int s) {
                WorldQueryStore.MaskSnapshot snap = snapRef.get();
                if (!snap.pending(cx, cy, cz, s)) return false;
                // Run 9 §12e.1: only a cube with something to wait on (queued,
                // in progress, dirty rebuild, unknown-column read in flight or
                // due) is waited for; an unknown column with nothing reading it
                // is pending (build: false, shell pending) but not waited on.
                if (!snap.waitable(cx, cy, cz, s)) return true;
                WorldQueryStore.Key key = WorldQueryStore.Key.of(dimension, cx, cy, cz);
                String[] ts = snap.targetsOf(cx, cy, cz);
                if (ts == null || ts.length == 0) ts = targets;
                postAndRecord(store, reqs, key, ts);
                long gen0 = store.changeGenNow();
                long dl = deadline();
                while (!walk.cancelled) {
                    long remaining = dl == Long.MAX_VALUE ? Long.MAX_VALUE : dl - clock.nanoTime();
                    if (remaining <= 0L) break;
                    long slice = Math.min(remaining, 25_000_000L);
                    store.waitForChange(gen0, reqs.postedMap(), slice);
                    reqs.retainPosted(store);
                    snapRef.set(store.maskSnapshot());
                    if (walk.cancelled || !snapRef.get().waitable(cx, cy, cz, s)) break;
                    long left = dl == Long.MAX_VALUE ? Long.MAX_VALUE : dl - clock.nanoTime();
                    if (left <= 0L) break;
                    gen0 = store.changeGenNow();
                }
                return snapRef.get().pending(cx, cy, cz, s);
            }

            @Override
            public boolean waitable(int cx, int cy, int cz, int s) {
                return snapRef.get().waitable(cx, cy, cz, s);
            }

            @Override
            public boolean ringPending(java.util.List<int[]> ring, int s) {
                if (boundNs <= 0) return ringIsPending(snapRef.get(), ring, s, dimension, targets);
                if (colStore != null && fine.knowsLoadedChunks()) {
                    // Run 11 B1 (design §12f.2): a cold ring is answered on
                    // this (worker) thread from the column store when every
                    // cube of it can be (no column of the ring is loaded: a
                    // loaded column takes the store's build path). The ring's
                    // columns are requested at once (the store's landing is
                    // inline when the read is complete) and the walk waits
                    // inside its bound for them to settle on the store's
                    // change signal; the ring's cubes are then built cold by
                    // the provider, which scans the snapshot cube when the
                    // index already built that cube. No cube is posted to the
                    // server thread for such a ring. A cube the index knows
                    // as waiting on a server-side read (waitable) keeps the
                    // store's wait.
                    boolean cold = true;
                    for (int[] c : ring) {
                        if (anyColumnLoaded(fine, c[0], c[2])) { cold = false; break; }
                    }
                    if (cold) {
                        for (int[] c : ring) {
                            for (int row = 0; row < 4; row++) for (int col = 0; col < 4; col++) {
                                int chunkX = c[0] * 4 + col, chunkZ = c[2] * 4 + row;
                                GhostSource.State st = colStore.state(chunkX, chunkZ);
                                if (st == null || st.status() == GhostSource.Status.PENDING) {
                                    colStore.request(chunkX, chunkZ, targets);
                                }
                            }
                        }
                        for (int[] c : ring) {
                            if (snapRef.get().waitable(c[0], c[1], c[2], s)) {
                                return waitRing(ring, s, store, reqs, targets, snapRef, deadline(), clock, walk);
                            }
                        }
                        long dl = deadline();
                        long gen = store.changeGenNow();
                        for (;;) {
                            boolean unsettled = false;
                            for (int[] c : ring) {
                                if (cubeColdUnsettled(c[0], c[2], colStore)) { unsettled = true; break; }
                            }
                            if (!unsettled) return false;
                            if (walk.cancelled) return true;
                            long remaining = dl == Long.MAX_VALUE ? Long.MAX_VALUE : dl - clock.nanoTime();
                            if (remaining <= 0L) return true;
                            store.waitForChange(gen, java.util.Collections.emptyMap(), Math.min(remaining, 25_000_000L));
                            gen = store.changeGenNow();
                        }
                    }
                }
                return waitRing(ring, s, store, reqs, targets, snapRef, deadline(), clock, walk);
            }
        };
    }

    /** Run 11 B1: whether any of the cube's 4x4 chunk columns is not settled in the column store. */
    private static boolean cubeColdUnsettled(int cx, int cz, GhostSource.ColumnStore colStore) {
        for (int row = 0; row < 4; row++) for (int col = 0; col < 4; col++) {
            GhostSource.State st = colStore.state(cx * 4 + col, cz * 4 + row);
            if (st == null || st.status() == GhostSource.Status.PENDING) return true;
        }
        return false;
    }

    private static boolean ringIsPending(WorldQueryStore.MaskSnapshot snap, java.util.List<int[]> ring, int s,
                                         String dimension, String[] targets) {
        for (int[] c : ring) {
            WorldQueryStore.Key key = WorldQueryStore.Key.of(dimension, c[0], c[1], c[2]);
            if (snap.pending(c[0], c[1], c[2], s)) return true;
            if (snap.cube(c[0], c[1], c[2], targets) == null && snap.savedUnknown(key)) return true;
        }
        return false;
    }

    private static boolean waitRing(java.util.List<int[]> ring, int s, WorldQueryStore store, Requests reqs,
                                    String[] targets,
                                    java.util.concurrent.atomic.AtomicReference<WorldQueryStore.MaskSnapshot> snapRef,
                                    long deadline, CoarseQuery.Ticker clock, Walk walk) {
        String dimension = store.dimension();
        // Run 9 §12e.1: post each pending ring cube ONCE. Re-posting every
        // ring cube on every slice (every 25 ms, for every shell the walk
        // reaches) replays the hand-back on the server thread and stalls the
        // tick — the walk posted 54 then 126 then 390 ring cubes while the
        // previous ring's hand-back was still being applied. Keep the posted
        // keys and post only a ring cube not already posted.
        java.util.Set<WorldQueryStore.Key> postedRing = new java.util.HashSet<>();
        for (;;) {
            WorldQueryStore.MaskSnapshot snap = snapRef.get();
            boolean anyPending = false;
            for (int[] c : ring) {
                WorldQueryStore.Key key = WorldQueryStore.Key.of(dimension, c[0], c[1], c[2]);
                boolean pendingNow = snap.pending(c[0], c[1], c[2], s)
                        || (snap.cube(c[0], c[1], c[2], targets) == null && snap.savedUnknown(key));
                if (!pendingNow) continue;
                anyPending = true;
                if (!postedRing.add(key)) continue;
                // Post every pending ring cube — a queued, in-progress or
                // dirty cube, a built cube with an unknown column, and an
                // absent cube whose saved data is not known ABSENT (an
                // unloaded column never read: the saved-only case). The tick's
                // hand-back queues it (skipping a key already queued or with a
                // read in flight, 12e.3) and the next ticks build it.
                String[] ts = snap.targetsOf(c[0], c[1], c[2]);
                if (ts == null || ts.length == 0) ts = targets;
                postAndRecord(store, reqs, key, ts);
            }
            if (!anyPending) return false;
            if (walk.cancelled) return true;
            long remaining = deadline == Long.MAX_VALUE ? Long.MAX_VALUE : deadline - clock.nanoTime();
            if (remaining <= 0L) return true;
            long gen0 = store.changeGenNow();
            long slice = Math.min(remaining, 25_000_000L);
            store.waitForChange(gen0, reqs.postedMap(), slice);
            reqs.retainPosted(store);
            snapRef.set(store.maskSnapshot());
        }
    }

    private static CoarseQuery.FineMatch deferredFine(CoarseQuery.FineMatch fine, FineReadQueue fineQueue, Walk walk,
                                                     CoarseQuery.Ticker boundCheck) {
        return new CoarseQuery.FineMatch() {
            @Override
            public boolean isTarget(int x, int y, int z, int t) {
                return isTargetBatch(new int[]{x}, new int[]{y}, new int[]{z}, t)[0];
            }

            /**
             * Run 11 B2 (design §12f.2, task 10.5): all of a shell's live
             * fine cells go in ONE batched fine task capped at
             * {@link FineTask#MAX_BATCH_CELLS} fine cells (the CoarseQuery
             * scan groups the candidate cells by this cap).
             */
            @Override
            public int maxBatchCells() { return FineTask.MAX_BATCH_CELLS; }

            /**
             * Run 12 (design §12g.2, task 11.3): the walk's fine round-trips
             * are capped by the positions they carry, not only by cells.
             */
            @Override
            public int maxBatchPositions() { return FineTask.MAX_BATCH_POSITIONS; }

            @Override
            public boolean knowsLoadedChunks() { return fine.knowsLoadedChunks(); }

            @Override
            public boolean chunkLoaded(int chunkX, int chunkZ) { return fine.chunkLoaded(chunkX, chunkZ); }

            @Override
            public boolean[] isTargetBatch(int[] xs, int[] ys, int[] zs, int targetIndex) {
                boolean[] out = new boolean[xs.length];
                if (walk.cancelled) return out;
                FineTask task = new FineTask(fine, xs, ys, zs, targetIndex);
                walk.currentFine = task;
                long f0 = System.nanoTime();
                fineQueue.post(task);
                // Run 13d (lead send-back B): the park on the shared fine-read
                // queue ends at the walk's bound too, not only on an answer or
                // a cancel. A tick that has not reached this batch by the
                // bound (e.g. a busy tick cycle) left the worker parked past
                // its bound until the handler deadline expired the walk with
                // no partial answer (503). The bound is the walk's own (from
                // startedNs on the walk's clock, never extended here); on its
                // expiry the worker un-posts the task (cancelled: the tick
                // never runs it) and the walk ends cut-off by its own bound.
                boolean[] r = task.awaitBatchUntil(boundCheck);
                if (r == null) {
                    // Run 13d (send-back B): the bound arrived while the batch
                    // was parked un-run — withdraw it from the fine queue.
                    task.withdraw();
                    fineQueue.withdraw(task);
                }
                lastSaved = r != null ? task.awaitSaved() : null;
                lastXs = xs;
                lastYs = ys;
                lastZs = zs;
                walk.fineWaitNs += System.nanoTime() - f0;
                walk.currentFine = null;
                return r != null ? r : out;
            }

            /** Saved marks of the last answered batch (run 9 §12e.1); only read right after isTargetBatch. */
            private boolean[] lastSaved;
            private int[] lastXs, lastYs, lastZs;

            @Override
            public boolean isSaved(int x, int y, int z) {
                if (lastSaved == null) return false;
                for (int i = 0; i < lastXs.length; i++) {
                    if (lastXs[i] == x && lastYs[i] == y && lastZs[i] == z) return lastSaved[i];
                }
                return false;
            }

            @Override
            public boolean[] isSavedBatch(int[] xs, int[] ys, int[] zs, boolean[] savedOut) {
                // The batch just answered by isTargetBatch: carry its marks over
                // (the walk calls isSavedBatch with the same arrays right after).
                // For a partial 8³ cell the task answered a 512-slot buffer but
                // savedOut is the length-n view (n < 512): copy the shared prefix.
                boolean[] src = lastSaved;
                if (src == null) return savedOut;
                int m = Math.min(src.length, savedOut.length);
                System.arraycopy(src, 0, savedOut, 0, m);
                return savedOut;
            }
        };
    }


    /**
     * Run a bounded query to completion, driving the shared fine-read queue on
     * the calling thread (the single-caller seam used by unit tests of the
     * walk itself: the calling thread is the "server thread" that drains the
     * fine-read tasks as they arrive). Never used by the route or the
     * behaviours (they never wait on the server thread).
     */
    public static Outcome run(WorldQueryStore store, CoarseQuery.FineMatch fine,
                              int originX, int originZ, int startRadius, String[] targets,
                              long boundMs, CoarseQuery.Ticker ticker,
                              java.util.function.Function<Map<WorldQueryStore.Key, String[]>, java.util.List<WorldQueryStore.Key>> applyRequests) {
        long waitStart = System.nanoTime();
        FineReadQueue queue = new FineReadQueue();
        Walk walk = start(store, queue, fine, originX, originZ, startRadius, targets, boundMs, ticker);
        long deadline = waitStart + boundMs * 1_000_000L;
        boolean expired = false;
        while (!walk.future.isDone()) {
            queue.drain(Long.MAX_VALUE);
            if (walk.future.isDone()) break;
            if (System.nanoTime() >= deadline) {
                // Grace for the worker to post its first fine read before the
                // expiry is stamped: with a 0 ms bound the worker may not be
                // scheduled yet. A task already drained by this loop's
                // queue.drain above is not in-progress (worker-reply state);
                // expire() reads the task's own drained/answered state.
                long grace = System.nanoTime() + 200_000_000L;
                while (walk.currentFine == null && !walk.future.isDone() && System.nanoTime() < grace) {
                    try { Thread.sleep(0, 100_000); } catch (InterruptedException ignored) { break; }
                    queue.drain(Long.MAX_VALUE);
                }
                expired = true;
                walk.expire();
                break;
            }
            // The single-caller test seam: let the worker post its next fine
            // read (a bounded park, never on a production server thread — the
            // route and the behaviours never call run()).
            try {
                Thread.sleep(0, 100_000);
            } catch (InterruptedException ie) {
                Thread.currentThread().interrupt();
                expired = true;
                walk.expire();
                break;
            }
        }
        long waitNs = System.nanoTime() - waitStart;
        if (applyRequests != null) {
            Map<WorldQueryStore.Key, String[]> reqs = walk.reqs.queueMap();
            // A consumer that skips fresh built keys returns them (run 8 §12d.1,
            // N2): the walk's map only holds requests still owed.
            java.util.List<WorldQueryStore.Key> skipped = null;
            try { skipped = applyRequests.apply(reqs); } catch (RuntimeException ignored) {}
            if (skipped != null) for (WorldQueryStore.Key k : skipped) walk.reqs.drop(k);
        }
        Outcome out = null;
        if (walk.future.isDone() && !walk.future.isCompletedExceptionally()) {
            try { out = walk.future.getNow(null); } catch (RuntimeException ignored) {}
        }
        CoarseQuery.Answer answer = out == null ? null : out.answer();
        // Run 11 A: every Outcome the worker produced is the walk's answer,
        // cut off by its own bound or not (the direct path's caller reads
        // the answer's cutOff flag). Null only when the walk was expired or
        // produced no Outcome.
        if (expired || out == null || answer == null) {
            boolean queuedAtExpiry = false;
            if (expired) {
                FineTask t = walk.currentFine;
                queuedAtExpiry = t != null && !t.drained && !t.answered;
            }
            return new Outcome(null, waitNs, walk.walkNs.get(), queuedAtExpiry);
        }
        return new Outcome(answer, out.waitNs(), out.walkNs(), false);
    }
}

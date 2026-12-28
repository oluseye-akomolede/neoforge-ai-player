# world_query run 11 (af5f895 live): why every route walk ended 503 cut_off

Report for the lead's row `qitem-20261228043648-89b9322d44fd16ae` (12-28 04:36Z).
Analysis only — no code change; the lead picks the fix.

Sources (read from the two evidence files, identical to my copies —
`afb24fe2…`, `271d625a…`):

- `~/minecraft/docs/world-query-run11-af5f895.log` — server log 04:20:30–04:32:15Z,
  119 `world_query tick accounting` lines (04:22:27–04:32:15; one duplicate at 04:24:48
  from two threads flushing the same window).
- `~/minecraft/docs/world-query-run11-af5f895-http.txt` — HTTP results, 2 origins ×
  R 64/128/256/512, 3 target sets each (all-hit, rare, absent) plus the cold probe.
- code at `faccf00` (javadoc-only above the live `af5f895`; line numbers below are
  `faccf00`).

## 1. Verdict in one paragraph

The route path at `af5f895` works as designed only when the tick hook gets enough of
its 2 ms budget to do the work a walk waits on. The server itself ran at a healthy
20 tps (region engine `ticks=200` every 10 s lines, 04:21:38–04:22:20). The tick hook
runs on every server tick, but it has ONE 2 ms budget per tick, and the fine-read
drain runs FIRST and can spend all of it (`fineQueue.drain(Math.min(remaining,
budgetNs))`, `WorldQueryService.java:1262`, budget `TICK_BUDGET_MS=2.0` line 65). Once
walks are in their fine-scan phase, each tick's 2 ms is eaten by the fine-read backlog
(`fine_batch_carry` 60–93 cuts per 5 s window, never 0 while queries run) and the
per-tick accounting `max_ms` sits at 2.18–2.28 ms — the full budget. The cube build
(`store.tickBuildNanos`, line 1303) comes AFTER the fine drain in the same budget, so
when the drain spends it the build gets 0 ms: `cubes_built=0` in 36 of 119 windows,
including the whole 04:22:47–04:23:32 and 04:24:02–04:24:48 stretches — and in those
same 36 windows `cubes_requeued={}`: no cube was queued either, because the walks were
already past their ring and parked in the fine scan.

The fine scan is the wait that produces the 450 ms cut_off. A batched fine task
(`deferredFine.isTargetBatch`, `QueryEngine.java:851-866`) carries up to
`FineTask.MAX_BATCH_CELLS=1024` candidate cells, each expanded to up to 512 in-ring
positions (`CoarseQuery.nearestLiveGroup`, `CoarseQuery.java:909-933`) — up to
524,288 position reads — and it is answered only by the tick's
`FineReadQueue.drain` (`QueryEngine.java:300-325`). The walk worker parks in
`task.awaitBatch()` (line 858) until the whole batch is answered or the walk is
cancelled. The tick runs 2 ms per tick at 20 tps = ~40 ms of drain work per second,
shared by every live walk's queued batch, and a cut batch is re-queued at the tail
and breaks, so the queue does not catch up. The walk's 400 ms bound passes while its
batch is still cut: `CoarseQuery.run` sees the bound/cancel at the next check
(`CoarseQuery.java:739-742`) and returns a cut-off Answer, or the handler deadline
(450 ms) passes first and the handler raises `BoundedWait.Timeout(450, "cut_off")`
(`HttpApiServer.java:2465-2467`) — the 503 body the evidence shows: `"timeout_ms":
450, "reason": "cut_off"`, wall median 452–453 ms. It is NOT the issue-hop timeout
(`timeout_ms: 400`, `HttpApiServer.java:2392`): the cold probes and the 200s in the
second origin run show the issue hop completes (server ms 400, status 200 with a
pending shell).

So the failure is a tick-budget starvation (fine drain vs. build) + fine-batch size
problem, not a request-application bug. Why the 200 counts are tiny and "built: False"
everywhere: section 4.

## 2. One R=64 all-hit call, live path, step by step (second origin run, first R=64)

| # | step | thread | code |
|---|---|---|---|
| 1 | `GET /api/world_query` → `handleWorldQuery` → `handleWorldQueryInner` → `dispatchWorldQuery` | pool thread | `HttpApiServer.java:228, 2380-2394` |
| 2 | `issueWorldQuery(server,…)`: stamps `fStartedNs = System.nanoTime()` on the pool thread; `server.execute(...)` runs `svc.storeFor(level)`, `svc.fineFor(level, targets)`, then `issueWalkFor(…, fStartedNs)` (`ROUTE_BOUND_MS = 400`, `WorldQueryService.java:1563`); the pool thread waits `issued.get(leftNs, …)` with `leftNs = fStartedNs + 400 ms − now` | pool thread waits; issue task on Server thread | `HttpApiServer.java:2528-2552` |
| 3 | `issueWalkFor` → `svc.startStoreOffThread(store, fine, ox, oz, radius, targets, 400, null, startedNs)` → `QueryEngine.start(…, 400, t, startedNs)`; `activeWalks.put(walk, store)` | Server thread | `WorldQueryService.java:1680-1712`, `QueryEngine.java:400-460` |
| 4 | Handler gets the `Issued` (the evidence shows the issue hop completes: the 200 answers carry `ms` ≈ 400 and shells), then waits `walk.future().get(deadlineNs − now)` where `deadlineNs = walk.startedNs() + (400 + 50) ms` | pool thread | `HttpApiServer.java:2423-2430` |
| 5 | Worker enters `walkSync` → `CoarseQuery.run(…, boundMs=400, ticker=null→System::nanoTime, Options.at(startedNs, cancel))`; bound is `startedNs + 400 ms` | worker | `CoarseQuery.java:517-524` |
| 6 | Shell 64 → `ringCubeCoords` → for each ring cube `provider.cube(cx,cy,cz)` (`QueryEngine.java:507-540`). Cold cube (no snapshot entry): `savedCubeOnWorker(...)` on the worker (`QueryEngine.java:602-660`) — every column `PENDING` → `colStore.request(...)`; the column store reads run ASYNCHRONOUSLY on its own readers, not on the tick. If any column is still `PENDING` (not settled), or the cube is not a pure cold cube (`anyColumnLoaded` true — the cube overlaps a loaded chunk), `provider.cube` returns `null` after `postAndRecord(store, reqs, key)` (queues the cube, `HttpApiServer`/`QueryEngine` `Requests`) | worker | |
| 7 | `cube == null` for the first ring cube → `pending.pending(cx,cy,cz,64)` → `snap.pending` true, `snap.waitable` true only if the store shows it queued/in progress (`WorldQueryStore.java:538-543`); then `waitForChange(gen0, …, slice≤25 ms)` loop until `waitable` is false, cancelled, or the bound ends (`QueryEngine.java:663-700`). The request the worker posted is NOT in the store until the server thread applies it (`handBackWalks`, step 9) | worker waits | |
| 8 | Tick hook each server tick: `drainStoreEvents`; `fineQueue.drain(min(remaining, TICK_BUDGET_MS=2 ms))` FIRST; then per store `requeueUnknownSliced`/`requeueSettledSliced`; then `store.tickBuildNanos(remainingBuild)` only if `remainingBuild = budgetDeadline − now > 0` | Server thread | `WorldQueryService.java:1247-1307` |
| 9 | End of tick (unbudgeted, cost in `other_ms`): `handBackWalks()` → `QueryEngine.applyRequests(store, walk)` → `store.applyQueueRequests(reqs)` queues the walk's cubes; builds happen on a LATER tick | Server thread | `WorldQueryService.java:1312, 1325-1335` |
| 10 | Handler deadline passes with no Outcome → `svc.recordWalkExpired(now)`; `walk.expire()` cancels the walk; `throw new BoundedWait.Timeout(450, inProgress ? "in_progress" : "cut_off")` → `BoundedHandler` writes 503 `{"error":"server thread did not respond within 450 ms","timeout_ms":450,"reason":"cut_off"}` | pool thread | `HttpApiServer.java:2455-2467`, `BoundedHandler.java:51-71` |
| 11 | Worker's `CoarseQuery.run` sees `cancel` at its next check (`CoarseQuery.java:540-541, 563, 594`), returns an Answer with `cutOff`/spent shells; `QueryEngine.start` records `walk_ms` (every walk's wall time) and completes the future, but the handler has already returned 503 — the Outcome is discarded | worker | `QueryEngine.java:436-455` |

## 3. What the accounting lines say (the numbers the lead asked about)

Decoding the fields (`WorldQueryService.java:386-392`): `active_ticks` = ticks in the
5 s window that **completed** a fine-read task (`fineNs > 0`, i.e. at least one
`FineTask` finished), built a cube, or read a live column — `accumulateAccounting`
is called only when `cubesBuiltDelta > 0 || columnsReadDelta > 0 || fine > 0`
(line 263), and also on the walk-finish path (line 298); `fineNs` is
`fineDrained > 0 ? now - f0 : 0` (line 1263); **it is not
the server tick rate** (region engine: `ticks=200` per 10 s = 20 tps throughout); a
tick that cut a batch (`fineDrained == 0`) is not counted as active at all, its elapsed
is dropped from the window; `walks_expired` = route walks with no Outcome at the
handler deadline (`HttpApiServer.java:2462`); `fine_batch_carry` = fine batches cut by
the per-tick budget (`QueryEngine.drain`, line 316), cumulative counter drained once per
window flush (line 408-410); `cubes_built` = cubes built by `tickBuildNanos` (the tick
build only, not the worker's `savedCubeOnWorker`); `cubes_requeued` = requeue reasons
(`walk-requested` = a walk's request applied by `handBackWalks`, `unknown-landed`,
`dirty`); `query_ms` = fine drain time (`fineNs`) plus handler wait;
`walk_ms` = worker walk wall time summed (`recordWalkAccounting`, line 313).

| window (Z) | active_ticks | avg_ms | other_ms | query_ms | walk_ms | exp | carry | built | cols | req |
|---|---|---|---|---|---|---|---|---|---|---|
| 04:22:27 | 90 | 2.25 | 5.43 | 0.00 | 3.38 s | 0 | 0 | 70 | 787 | unknown-landed=7, walk-requested=4 |
| 04:22:32 | 15 | 1.11 | 0.69 | 0.02 | 3.47 s | 1 | 5 | 9 | 96 | walk-requested=9 |
| 04:22:37 | 22 | 1.51 | 0.71 | 0.05 | 3.15 s | 4 | 27 | 6 | 84 | walk-requested=6 |
| 04:22:42 | 9 | 0.36 | 0.23 | 1.83 | 3.39 s | 7 | 60 | 1 | 4 | walk-requested=1 |
| 04:22:47 | 8 | 0.04 | 0.25 | 0.03 | 3.42 s | 8 | 60 | 0 | 0 | — |
| 04:22:52 | 9 | 0.03 | 0.21 | 0.02 | 3.94 s | 9 | 68 | 0 | 0 | — |
| 04:22:57 | 8 | 0.03 | 0.19 | 0.02 | 3.35 s | 8 | 65 | 0 | 0 | — |
| 04:23:02 | 8 | 0.55 | 0.35 | 4.01 | 3.46 s | 8 | 60 | 0 | 0 | — |
| 04:23:07 | 8 | 0.03 | 0.21 | 0.02 | 3.51 s | 8 | 68 | 0 | 0 | — |
| 04:23:12 | 8 | 0.03 | 0.16 | 0.02 | 3.40 s | 8 | 71 | 0 | 0 | — |
| 04:23:17 | 8 | 0.14 | 0.17 | 0.94 | 3.42 s | 8 | 60 | 0 | 0 | — |
| 04:23:22 | 8 | 0.08 | 0.19 | 0.46 | 3.40 s | 8 | 61 | 0 | 0 | — |
| 04:23:27 | 11 | 0.03 | 0.25 | 0.02 | 4.68 s | 11 | 90 | 0 | 0 | — |
| 04:23:32 | 11 | 0.22 | 0.33 | 2.02 | 4.85 s | 11 | 92 | 0 | 0 | — |
| 04:23:37 | 35 | 1.83 | 3.91 | 0.02 | 4.63 s | 8 | 59 | 129 | 72 | unknown-landed=65, walk-requested=3 |

Whole log (119 lines): `walks_expired` 0–12 per window (0 in 8 windows, median 7);
`fine_batch_carry` 0–93 (0 only in the 8 windows with no walk); `cubes_built` 0–239,
**0 in 36 of 119 windows**, contiguous zero-build stretches 04:22:47–04:23:32 (≈45 s),
04:24:02–04:24:48 (≈45 s), 04:26:08–04:27:14 (≈65 s); `unreadable` 0 and `column_read_errors`
0 in every window.

Reading each column:

- **`active_ticks` 7–12 per 5 s is NOT the tick rate.** The server ticked at 20 tps
  throughout (`sigma_region_engine` `ticks=200` per 10 s, 04:21:38–04:22:20). The hook
  runs every tick; `active_ticks` counts only the ticks that completed a fine task
  (`fineNs > 0`), built a cube, or read a live column (line 263). In the zero-build
  windows `active_ticks` 8 and `fine_batch_carry` 60–70 sum to ~68–78 of the ~100
  ticks per 5 s: 8 ticks finished a fine task, ~60 ticks cut a batch mid-way and are
  NOT in the accounting at all (their elapsed is dropped). Quiet-window `avg_ms`
  0.03–0.7 ms is the elapsed of those 8 active ticks only; the cut ticks' elapsed
  is invisible in the line. The per-tick `max_ms` 2.18–2.28 ms is the one hard number:
  the 2 ms `TICK_BUDGET_MS` is fully spent.
- **`cubes_built=0` in the 36 zero-build windows: the budget was spent by the fine
  drain, and in those same windows `cubes_requeued={}`** — no cube was queued either.
  (`fineQueue.drain(Math.min(remaining, budgetNs))` at line 1262 can consume the whole
  2 ms; then `remainingBuild = budgetDeadline − now ≤ 0` → `tickBuildNanos` never
  ran.) These are the windows where the walks had already left the ring phase and
  are parked in the fine scan: the fine queue posts come only from
  `deferredFine.isTargetBatch` (`QueryEngine.java:854-857`, the fine scan of a built
  shell). `carry` 60–93 in exactly those windows = batches cut mid-batch and
  re-queued (`runBatch` returns false when the deadline passed, line 245, 311-318;
  re-added at the tail and `break`s). `columns_read=0` in those windows is expected:
  the route's `fineFor`→`matchedFine` reads `level.getBlockState` directly and does
  NOT increment `liveColumnsRead` (only `stepperFor`, the non-route path, does).
- **`walk_ms` ≈ 3.4 s per 5 s window with ~8 expired walks** = ~425 ms per walk (400 ms
  bound + the wait until `cancel` is observed; the worker's cooperative cancel check
  runs at the next `CoarseQuery` check or after the current `waitForChange` slice).
  A walk that never gets an Outcome still records its full wall time at completion
  (`QueryEngine.java:445`) — the two fields are independent by design (run 11 task
  10.6). `walk_ms` ≈ bound per walk is exactly "the walk spent its whole bound
  waiting and was expired", not "the walk answered".
- **`walk-requested` only in the leading burst windows** (04:22:32–04:22:42: 9, 6, 1);
  the 36 zero-build windows show `cubes_requeued={}` (and most others show only
  `dirty=N` from block events). So `handBackWalks` applied the ring requests at the
  start of the burst and those cubes were built in 04:22:27–04:22:37 (`cubes_built`
  70, 9, 6, 1), after which the walks were in the fine scan. In 04:23:37
  `unknown-landed=65` and `cubes_built=129` when the fine queue briefly drained: the
  build path works when the drain does not eat the budget.
- **`fine_batch_carry` "never drains to 0 while queries run"**: it is reset at every
  window flush (line 408-410) and re-raised; its 0 windows are the 8 windows with
  no walks. The carry does not drain because every tick's 2 ms budget is spent before
  the head batch finishes and the walk bound (400 ms) keeps cancelling walks whose
  batch is still in the queue. It is not a second bug: it is the fine-scan backlog of
  the same walks.

## 4. Why "no hits" and `built=False` at every R

- `built=False` in a shell tuple is the pending-shell exit: `CoarseQuery.run`
  `endedPending` when the bound ends while the ring is pending (`CoarseQuery.java:594-604`),
  `cutOff=false`, `shellPending=true` — a valid pending Answer (that is the 200 with
  `"shells":[(64, False, 6, 0, 0, True)]`). It is produced when the walk's ring cube
  is `null` and the walk waited out its bound. Per the evidence the 200s come from the
  second origin run (R 64 → 4–6 of 12 calls 200, R 128 → 1–6, R 256 → 3, R 512 → 0),
  where the first R's cold calls "probably wrote some cubes into the store" — so the
  few 200s are queries whose ring hit an already-built cube or whose walk's columns
  were all settled on the worker (`savedCubeOnWorker`) and whose bound ended pending
  instead of expiring at the handler deadline. The timing is knife-edge: the handler
  deadline is `startedNs + 450 ms` and the walk's bound is `startedNs + 400 ms`; the
  Outcome only reaches the handler if the worker's wall time from `walkSync` entry
  to `future.complete` is under 450 ms, which in a loaded server it is not when the
  walk is waiting on a ring (the pending probe's `waitForChange` slices up to 25 ms
  plus the cancel observation push it past 450 ms). Then 503 `cut_off`.
- `nearest=None, hits=0` for ALL queries incl. all-hit at R64: with `cubes_built=0`
  during the bursts and each expired walk cancelled after its first wait, no shell
  ever reaches the fine scan (`endedPending` skips the scan and records zero counts).
  A 200 pending Answer is "no hit yet, shell not built" by definition; the 200s are
  not "built and scanned".
  Note the evidence's R64 cold probes return 200 with `still_pending=[True, True, True]`
  after 61 s: the column reads are asynchronous and settle (`cols` 787 in the first
  window), but the CUBE build never happens while queries renew the drain pressure,
  and with no further query the store is idle (pending 0) — the shell stays
  `pending=True, built=False` as long as the build is starved.
- `R512` 503 on every request incl. cold: its first ring is the outer ladder shell
  (`shellSequence(512)` starts at 512); the cold cube needs columns settled on the
  worker or a build on the tick; neither arrives inside 450 ms → expired →
  `cut_off`. (Cold R 64/128/256 got 200 because their first shell's columns settled
  enough within the issue hop for the walk to return a pending Answer before the
  handler deadline.)

## 5. Why the real-route 50 ms-tick test passed (task 10.x) while live fails

`WorldQueryRun11Test` (real `HttpApiServer` + real `WorldQueryService` +
`WorldQueryStore` + `FineReadQueue`, ghost column store, a test ticker that runs
`svc.tickUnguarded` every 50 ms — 20 tps; the driver is `startDriver`,
`WorldQueryRun11Test.java:104-115`).
Differences from the live server:

1. **The live server ticks 20/s too — the difference is what else is in the 2 ms
   budget.** The test ticks 20/s on a virtual/real 50 ms period, but its fine queue
   is empty at the start and its walks post their batches one at a time; the test
   does not have a backlog. Live, 3 cold probes + 9 timed calls per radius across 2
   origins overlap: 8–12 walks alive at once, 60–93 carried batches per 5 s. The tick
   hook's 2 ms budget is one shared budget (`TICK_BUDGET_MS=2.0`,
   `WorldQueryService.java:65`), fine drain first (`:1262`), build after (`:1303`);
   the test's walk never meets a fine queue that is already full, so its
   `tickBuildNanos` always gets budget.
2. **Fine batch size.** A batch is up to 1024 cells × up to 512 in-ring positions
   (`CoarseQuery.nearestLiveGroup`, `CoarseQuery.java:909-933`) — up to 524,288
   position reads, each `level.getBlockState` on the live path — answered only by
   the tick's drain. The test's batches are tiny (one or two cells, one shell); live
   the first shell's all-hit batch is hundreds of cells. At 2 ms/tick the drain does
   ~2 ms of reads per tick; the walk's 400 ms bound is 8 ticks ≈ 16 ms of drain work
   for ALL walks, far less than one batch.
3. **Nothing else on the server thread.** In the test `tickUnguarded` is the only
   work on the thread; live the server thread also runs the modpack
   (`sigma_region_engine` ~444 mutations/tick) and boot. The hook's own measurement
   is small (`avg_ms` 0.03 in quiet windows) — it is not the lag; the hook is
   running every tick and its budget is spent.
4. **The test's ghost column store answers `state()` synchronously from a map**;
   live the column store reads saved sections asynchronously (first window `cols=787`,
   `unreadable=0`). In the test, cold cubes are settled on the worker
   (`savedCubeOnWorker`) before the first `waitForChange`, so the ring never waits;
   live the first shell's columns are still `PENDING`, so the ring falls to the
   pending path and the walk waits — the path the test never exercises with
   simultaneous load.
5. The test's ticker is `CoarseQuery.Ticker` injected into both the service and the
   walk, so the walk's bound is on the same clock as the tick; live both clocks are
   `System.nanoTime()` (consistent) but the handler deadline (450 ms) vs walk bound
   (400 ms) margin is 50 ms, and the pending-probe's `waitForChange` slice of 25 ms
   plus cancel observation can consume it (section 6).

## 6. Proposed fix (lead picks; spec unchanged until then)

The mechanism is: a walk's fine scan is one `FineTask` of up to 1024 cells × up to
512 positions (≤ 524,288 live `getBlockState` reads), drained on the tick at 2 ms/tick
shared with everything else, while the walk's bound is 400 ms. Two changes address it:

1. **Bound the fine batch by work, not just by cells, and let the walk's bound cover
   its own batch.** `FineTask.MAX_BATCH_CELLS=1024` bounds cells, not positions
   (`QueryEngine.java:144`); `nearestLiveGroup` expands each to up to 512 positions
   (`CoarseQuery.java:909-933`). Propose a position cap per task (e.g. `MAX_BATCH_READS`
   ~4096–8192 positions per task, still ≥ 8 cells) so one task completes in a few
   ticks instead of tens. Also consider the route's `fineFor`→`matchedFine` read path:
   `level.getBlockState` per position with no chunk-column cache; a 524k-read batch at
   ~1 µs/read is ~0.5 s of server-thread time, which cannot fit in any single walk's
   400 ms bound.
2. **Reserve a build slice before the fine drain (budget order).** In
   `WorldQueryService.tickUnguarded` (`:1257-1307`) the fine drain runs first
   (`:1262`) and can spend the whole 2 ms (`Math.min(remaining, budgetNs)` is the same
   budget), so `tickBuildNanos` (`:1303`) gets 0 ms whenever a batch is queued. Reserve
   e.g. the first 0.5–1 ms of the budget for `tickBuildNanos`, then drain the fine
   queue with the rest. This is what makes the 200-with-`built=False` shell actually
   build when rings are queued; it does not by itself fix (1) for the fine scan.
3. **Start latency of a route walk vs. its bound.** Consider stamping the walk's
   bound at `QueryEngine.start` on the worker (or after the store snapshot is taken in
   `walkSync`) instead of at `fStartedNs` on the pool thread, or widen the handler
   deadline margin (`WALK_OUTCOME_GRACE_MS` 50 → 100 ms). The 200s with `server ms=400`
   show the issue hop's 400 ms wait was fully used; the knife-edge between a partial
   200 and a 503 cut_off is the 50 ms margin. This does not fix the root cause.
4. **Startup warm-up.** The first `tickBuildNanos` on a cold store took 430 ms in
   earlier runs (cold JIT; see memory "Cold JIT swallows a bounded wait"). Warm the
   store with one throwaway build on a server start tick, and log a warning when a
   tick's `build_ms` is 0 while `walks_expired>0` and `fine_batch_carry>0` (the
   starvation signature).

## 7. Failing-first test that reproduces THIS live failure

`WorldQueryRun11Test.a_route_walk_fine_batch_survives_a_shared_tick_budget`
(new test; should FAIL at `faccf00`, pass after fix 1):

- Same harness as `WorldQueryRun11Test` (real `HttpApiServer` + `WorldQueryService` +
  `WorldQueryStore` + `FineReadQueue`, the 50 ms tick hook driven by `startDriver`),
  with two changes that make it the live shape:
  - A fine queue that is already busy: drive **several concurrent route walks**
    (one per origin in the test's loaded area, or seed several `FineTask`s through
    the `FineTask` seam) over a shell that yields hundreds of hit cells (a common
    target like `minecraft:stone`/`oak_log` across a loaded area), so the first
    tick's `fineQueue.drain` is cut at 2 ms and `fine_batch_carry` is > 0.
  - Assert the live precondition in the first window: `carry > 0` and
    `build_ms == 0.0` while a walk is parked, i.e. the build starves exactly as live.
- Assertions (the live symptoms): the target's nearest is found (`nearest != null`)
  or, at minimum, the shell tuple is `built == True` and `walks_expired` does not
  increment while the fine batch is pending; a walk whose batch is cut keeps its
  Outcome before the 450 ms handler deadline. At `faccf00` the first tick's
  `remainingBuild ≤ 0` and the walk parks in `task.awaitBatch()` through its 400 ms
  bound → 503 `cut_off`: red.
- Also assert the per-window starvation signature at the fix: after the fix, a
  window with `carry > 0` still has `cubes_built > 0`.

## 8. Open items the lead may want separately

- The `fineQueue.drain(Math.min(remaining, budgetNs))` at line 1262 passes the SAME
  budget as the global deadline; the intent comment at line 1255-1256 says "a phase
  with no budget left does not run" — it runs but can consume all. That is the
  mechanism of the starvation; fix 1 above.
- `recordWalkAccounting(walkTime)` runs outside `if (!walk.cancelled)` (line 445):
  a cancelled walk still adds its wall time. Intended per comment (task 10.6), but
  it makes `walk_ms` look like "the walk answered in 425 ms" — it is "the walk ran
  to bound then cancelled".
- The evidence file `…http.txt` reports the 200 bodies with `ms` 400 server-side;
  the 503s are handler-deadline (450), never the issue-hop (400). If the lead wants
  the issue hop to fail visibly (it never did in run 11), the 400 body's
  `"reason"` would be `cut_off` too; not seen.

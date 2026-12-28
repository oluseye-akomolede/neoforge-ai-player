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

The route path at `af5f895` works as designed only when the tick hook gets CPU time
with an EMPTY query queue. On the live server the tick hook ran at ~1.5 ticks/s in
quiet windows (`active_ticks` 7–12 per 5 s) and, once a route walk was running, spent
its whole 2 ms budget on the fine-read backlog (`fine_batch_carry` 60–93, never 0).
The cube build (`store.tickBuildNanos`, `WorldQueryService.java:1303`) comes AFTER the
fine drain in the same budget (`WorldQueryService.java:1262`), so during every query
burst it got 0 ms: `cubes_built=0` in 36 of 119 windows, including the whole 04:22:47–04:23:32
and 04:24:02–04:24:48 stretches. A route walk NEVER builds its own cubes (the route
cannot: the worker posts cube requests, and `handBackWalks` at the END of the tick
applies them, `WorldQueryService.java:1312→1325-1335`, 2 ticks later at ~1.5 tps). A
walk that cannot get its ring cubes built waits inside its own 400 ms bound for
`waitForChange` slices (`QueryEngine.java:663-700`) that never publish, and ends with
NO Outcome at the handler deadline (450 ms): the handler then raises
`BoundedWait.Timeout(450, "cut_off")` (`HttpApiServer.java:2465-2467`). That is the
503 body the evidence shows: `"timeout_ms": 450, "reason": "cut_off"`, wall median
452–453 ms. It is NOT the issue-hop timeout (`timeout_ms: 400`, `HttpApiServer.java:2392`):
the cold probes and the few 200s in the second origin run show the issue hop completes
(server ms 400, status 200 with a pending shell).

So the failure is a budget-ORDER + start-latency problem, not a request-application bug.
Why the 200 counts are tiny and "built: False" everywhere: section 4.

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
5 s window that did any accounted work (budget elapsed > 0 or a build/read happened —
`accumulateAccounting`, line 349-357); `walks_expired` = route walks with no Outcome at
the handler deadline (`HttpApiServer.java:2462`); `fine_batch_carry` = fine batches cut
by the per-tick budget, carried to the next tick (`QueryEngine.java:312-318`, cumulative
counter drained once per window flush, line 408-410; it is the value at the flush, so
the reported number is the count since the previous flush); `cubes_built` = cubes built
by `tickBuildNanos` (the tick build only, not the worker's `savedCubeOnWorker`);
`cubes_requeued` = requeue reasons (`walk-requested` = a walk's request applied by
`handBackWalks`, `unknown-landed`, `dirty`); `query_ms` = pool threads' wait time;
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

- **`active_ticks` 7–12 per 5 s = 1.4–2.4 ticks/s.** Vanilla is 20/s. Quiet-window
  `avg_ms` is 0.03–0.7 ms and `other_ms` 0.2–2.4 ms, so the hook itself is NOT slow;
  the server thread is busy elsewhere (`sigma_region_engine` stats: ~444 mutations
  per tick across the pack; the 04:22:20 line shows ~436 600 mutations in 1000 ticks
  — this is the tps the test server runs at independent of world_query). With
  ~1.5 tps a 400 ms walk bound is only ~0.6 server ticks: the walk gets at most one
  tick between its start and its expiry.
- **`cubes_built=0` while `walks_expired` equals `active_ticks`** (31 of 38 windows
  with `active_ticks` ≤ 11): those ticks spent the whole 2 ms budget on the fine drain
  (`fineQueue.drain(min(remaining, 2 ms))` is `Math.min(remaining, budgetNs)` at line
  1262, with `remaining` = the same budget, so the drain can consume all of it), then
  `remainingBuild = budgetDeadline − now ≤ 0` → `tickBuildNanos` never ran. `carry`
  60–93 in exactly those windows = batches cut mid-batch and re-queued (`runBatch`
  returns false when the deadline passed, line 245, 311-318). A cut batch at the
  HEAD of the queue holds the queue: `drain` polls it, runs it to the deadline,
  re-adds it at the tail and `break`s (line 311-318), so every following tick starts
  with the same unfinished batch, one cell per tick if one cell takes ≥ the budget.
  `cols=0` in those windows means the fine drain did 0 cells (no live read done) — its
  cost is inside `fineNs`, not in `columns_read`; with `build_ms=0.0` the whole budget
  went there (the `query_ms` 0.02–4.0 ms is the handler's wait, outside the tick).
- **`walk_ms` ≈ 3.4 s per 5 s window with ~8 expired walks** = ~425 ms per walk (400 ms
  bound + the wait until `cancel` is observed; the worker's cooperative cancel check
  runs at the next `CoarseQuery` check or after the current `waitForChange` slice).
  A walk that never gets an Outcome still records its full wall time at completion
  (`QueryEngine.java:445`) — the two fields are independent by design (run 11 task
  10.6). `walk_ms` ≈ bound per walk is exactly "the walk spent its whole bound
  waiting and was expired", not "the walk answered".
- **`walk-requested=9` then 8, 8, 8, … per window** = the `handBackWalks` loop ran
  every tick and applied the walks' cube requests to the store (so request
  application is NOT what is missing) — but `cubes_built=0` says none of those
  queued cubes was built in that window. In 04:23:37 `unknown-landed=65` and
  `cubes_built=129` when the fine queue happened to be empty: the build path works
  when the drain does not eat the budget.
- **`fine_batch_carry` "never drains to 0 while queries run"**: it is reset at every
  window flush (line 408-410) and re-raised; its 0 windows are the 8 windows with
  no walks. The carry does not drain because the server thread gets ~1.5 ticks/s
  and each tick's 2 ms budget is spent before the head batch finishes. It is the
  fine-read backlog of the same walks, not a second bug.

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

`WorldQueryRun11Test.a_route_walk_on_a_50ms_tick_hook_answers_its_own_bounded_partial`
(real `HttpApiServer` + real `WorldQueryService` + `WorldQueryStore` + `FineReadQueue`,
ghost column store, a test ticker that runs `svc.tickUnguarded` every 50 ms — 20 tps).
Differences from the live server:

1. **Tick rate.** The test ticks 20/s; the live server ran at ~1.5 tps in the
   windows above. A 400 ms walk bound = 8 ticks in the test, ~0.6 ticks live. In the
   test the tick `tickBuildNanos` runs between the walk's request and its expiry; live
   there is usually NO tick inside the bound, and the first tick after `handBackWalks`
   has `remainingBuild ≤ 0` because the fine drain took the budget.
2. **Fine queue size.** The test issues one query: the fine queue holds at most one
   cut batch (test asserts `carry` with 1024-cell batches on its own). Live, 3 cold
   probes + 9 timed calls per radius across 2 origins overlap: 8–12 walks alive at
   once, 60–93 carried batches per 5 s; the head batch eats the 2 ms tick budget and
   `tickBuildNanos` never runs (section 3).
3. **Nothing else on the server thread.** In the test `tickUnguarded` is the only
   work on the thread; live the server thread is saturated by the modpack
   (`sigma_region_engine` ~444 mutations/tick, plus boot). The tick hook's own
   measurement is small (`avg_ms` 0.03 in quiet windows), so the hook is not the
   lag — it is simply STARVED of ticks and of budget.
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

Two independent changes, in order of importance:

1. **Build before fine-drain, or give the build a reserved slice.** In
   `WorldQueryService.tickUnguarded` (`:1257-1307`) the order is fine-drain (line
   1262) → build (line 1303) under one 2 ms budget. Swap for a small order change:
   run the per-store `tickBuildNanos` for walks that have queued cubes FIRST (e.g.
   reserve half the budget: 1 ms for builds, 1 ms for the fine drain) and only then the
   fine drain with the rest. Rationale: a walk that has a cube queued is one
   `tickBuildNanos` away from scanning a shell; a fine batch is an already-started
   scan of a built cube and can wait a tick. The fine drain's carry then drains
   next tick.
2. **Do not let a cut batch hold the head of the queue.** In
   `QueryEngine.FineReadQueue.drain` (`:300-325`) a task cut by the deadline is
   re-added at the TAIL and `break`s — every tick starts with the same unfinished
   task. Re-add at the tail and CONTINUE to the next queued task if the budget is
   not exhausted is not possible (budget is exhausted by definition when cut), so
   the real fix is the budget split (1) plus fairness: rotate the cut task to the
   tail and drain at least the next task for a minimum slice next tick (e.g. 250 µs
   each) so no single task can occupy every tick.
3. **Start latency of a route walk vs. its bound.** Consider stamping the walk's
   bound at `QueryEngine.start` on the worker (or at least after the store snapshot
   is taken in `walkSync`) instead of at `fStartedNs` on the pool thread, or widen
   the handler deadline margin (`WALK_OUTCOME_GRACE_MS` 50 → 100 ms). With ~1.5 tps
   the server-thread hop (`server.execute`) alone can exceed the 50 ms margin; the
   200s with `server ms=400` show the issue hop's 400 ms wait was fully used. This
   does not fix the root cause (1); it removes the knife-edge between a pending
   Answer and a 503.
4. **Startup warm-up.** The first `tickBuildNanos` on a cold store took 430 ms in
   earlier runs (cold JIT; see memory "Cold JIT swallows a bounded wait"). Warm the
   store with one throwaway build on a server start tick, and log a warning when a
   tick's `build_ms` is 0 while `walks_expired>0` and `fine_batch_carry>0` (the
   starvation signature).

## 7. Failing-first test that reproduces THIS live failure

`WorldQueryRun11Test.a_route_walk_on_a_loaded_tick_hook_answers_its_own_bounded_partial`
(new test; should FAIL at `faccf00`, pass after fix 1):

- Same harness as `a_route_walk_on_a_50ms_tick_hook_answers_its_own_bounded_partial`
  but with the tick hook driven the way the live server behaved, not at 20 tps:
  - Drive `svc.tickUnguarded(hasLevel)` from a thread at **1.5 tps** (every 667 ms
    sim — a virtual clock `CoarseQuery.Ticker` shared by service and walk,
    advanced by the test, or real time with `ROUTE_BOUND_MS` via the existing
    `putWalkClockForTest` seam).
  - Pre-load the fine queue with **60 carried batches** (e.g. 3 parallel walks'
    worth of 1024-cell batches, or seed the queue through the `FineTask` seam) so
    the first tick's 2 ms budget is consumed by `fineQueue.drain` exactly as live
    (assert `carry > 0` and `build_ms == 0.0` in the precondition).
  - Issue an R=64 all-hit route call through `WorldQueryRouteDriver.post`.
- Assertions (the live symptoms): `status == 200`; `nearest != null` for at least
  one target within its shell; the shell tuple is `built == True`; `walks_expired`
  never increments for this walk. At `faccf00` the first tick's `remainingBuild ≤ 0`
  and at 1.5 tps the walk expires at its 450 ms handler deadline → 503 `cut_off`:
  red.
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

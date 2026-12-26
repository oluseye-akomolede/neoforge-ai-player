# world_query run 10 (82254c0): why every route call answered 503

Report for the lead's row `qitem-20261226004358-206c191522add483` (12-26 00:43Z).
Analysis only — no fix commit; the lead decides the fix from this report.

Sources: `~/minecraft/docs/world-query-run10-82254c0.log` (118 `world_query tick
accounting` lines, 00:30:36–00:40:24Z) and
`~/minecraft/docs/world-query-run10-82254c0-http.txt` (264 route calls total — 24
cold probes plus 240 grouped calls; 263 × 503, 1 × 200 pending shell), plus the code
at `82254c0` and a local repro (section 3).

## 1. One R=64 all-hit call, live path, step by step

| # | step | thread | code |
|---|---|---|---|
| 1 | `GET /api/world_query` handler calls `dispatchWorldQuery` → `issueWorldQuery(server, level, r, ox, oz, targets)` | HTTP handler thread (Jetty) | `HttpApiServer.java:2386–2394` |
| 2 | `issueWorldQuery` posts the issue task with `server.execute(...)` and then waits for the issued handle `issued.get(WORLD_QUERY_CAP_MS)` — `WORLD_QUERY_CAP_MS = 400` | HTTP handler thread waits; the task runs on the server thread | `HttpApiServer.java:130`, `:2475`, `:2486` |
| 3 | Server-thread task: `issueWalkFor(...)` → `svc.startStoreOffThread(..., ROUTE_BOUND_MS=400, ...)` → `QueryEngine.start(...)` builds the `Walk` and submits `walkSync` to the `WORKERS` executor; `issued.complete(walk)` | server thread (≤ 50 ms at 20 TPS; the measured wall minus server time is ~20–90 ms) | `HttpApiServer.java:2498–2504`; `WorldQueryService.java:1574–1592`; `QueryEngine.java:375–395` |
| 4 | Handler gets the walk at ~t+hop and waits `walk.future().get(WORLD_QUERY_CAP_MS = 400 ms)` — **handler deadline = wait-start + 400 ms** | HTTP handler thread | `HttpApiServer.java:2411` |
| 5 | Worker thread enters `CoarseQuery.run`; **the walk's own bound starts here**: `t0 = clock.nanoTime(); boundAt = t0 + boundNs` (boundNs = 400 ms) | walk worker (`WORKERS`) | `CoarseQuery.java:319–321` |
| 6 | Each 8³ fine cell: `nearestInCellMatched` calls the deferred fine `isTargetBatch(...)`; `deferredFine` posts a `FineTask` to the shared `fineQueue` and **blocks on `task.awaitBatch()`** until a tick drains it | walk worker blocks; server tick drains | `CoarseQuery.java:601`; `QueryEngine.java:590–607` |
| 7 | Tick: `tickUnguarded` → fine drain first, then store build under the 2 ms budget, then `recordTickAccounting` | server thread | `WorldQueryService.java:1169–1238` |
| 8 | At its own bound the walk takes the pending-ring exit: `endedPending = true` → `shellPending = true`, breaks with **`cutOff = false`** — a valid pending-shell `Answer` | walk worker | `CoarseQuery.java:383–398`, `:408–413`, `:467` |
| 9 | `walkSync` → `walk.future.complete(new Outcome(answer, fineWaitNs, walkNs, false))` | walk worker | `QueryEngine.java:383–385` |

**Where it stops: step 4, before step 8's `Outcome` can be read.** Let H be when the
server-thread task runs, ε the time from `issued.complete(walk)` to the handler's
`get()` starting, and W ≥ H when the worker thread actually starts the lambda and
takes `w0 = System.nanoTime()` (`QueryEngine.java:381`). The handler deadline is
H + ε + 400; the walk's bound is W + 400. The handler deadline is earlier whenever
W − H > ε — the worker's thread start (a fresh thread from the cached pool, under
load) minus the handler's wake-up from `issued.get` (microseconds). In the run-10
shape that difference is sub-millisecond, so the handler loses almost every time:
**the walk's bound clock starts after the handler's deadline clock, and the handler
expires a hair before the walk's own answer exists.** This is a race, not a
construction: when the worker starts inside ε the handler does read the outcome.
The 8 walk-accounting records of section 2 are the walks that reached the handler's
success branch; the 263 503s lost the race. When
the walk produces its pending answer at its bound (step 8), the handler has already
thrown:

- `walk.future().get(WORLD_QUERY_CAP_MS, MILLISECONDS)` → `TimeoutException`
  (`HttpApiServer.java:2428–2437`);
- `walk.expire()` (`QueryEngine.java:345–356`) cancels the walk and completes its
  future exceptionally — `inProgress = currentFine != null && !drained && !answered`;
- `throw new BoundedWait.Timeout(400, inProgress ? "in_progress" : "cut_off")`
  (`HttpApiServer.java:2438`) → **HTTP 503**;
- the worker's `Outcome` is delivered to a future nobody reads. That is the 503 seen
  on every route call.

Note the expiry does not stop the worker at once: `expire()` sets `cancelled`,
calls `FineTask.cancel()` — which wakes a parked `awaitBatch()` and makes it
return null (`QueryEngine.java:186`, `:249`) — and completes the future
exceptionally. `waitRing` checks `walk.cancelled` between slices
(`QueryEngine.java:492`, `:499`; the `pending` probe also checks it, `:575`) and
`deferredFine` checks it when a batch is posted (`QueryEngine.java:596`).
But `CoarseQuery.run` itself only looks at its own `boundAt`
(`CoarseQuery.java:385`, `:489`, `:512`); a walk that is between batches can keep
building its cell list until its own `boundAt`. The outcome is discarded either
way: the handler already threw.

The 503 reasons follow from where the walk was at expiry:

- **`in_progress`**: the walk had a fine batch posted on `fineQueue` that no tick had
  drained (`currentFine != null && !drained && !answered`, `QueryEngine.java:348–349`).
  At 20 TPS the tick round-trip is 50 ms; the fine scan needs many calls per call.
- **`cut_off`**: the walk was in `waitRing` (25 ms slices, `CoarseQuery.java:408`) or
  had no batch outstanding (`currentFine == null`), so `expire()` returned false.
  The 200 and 503-`cut_off` in the http file have exactly this shape (a walk still
  inside its own bound at the moment the handler expired).

The walk's own answer at its bound is a *pending shell with `cutOff=false`* — a
normal 200 (`CoarseQuery.java:383–398`). **Nothing in the run-10 log shows the walk
failing to produce one; 111 of 118 accounting lines have `walk_ms=0` and 7 lines
carry the accounting of the 8 walks that did reach the handler in time** (section 2).

### Why the unit tests pass, and which seams bypass step 4

The unit tests do not drive the real route task (`dispatchWorldQuery` →
`issueWorldQuery` → `server.execute` hop → handler wait):

- `HttpApiServerWorldQueryRouteTest` calls `srv.issueWalkFor(...)` **directly** with
  `server = null` and then `awaitAndAnswerWorldQuery(exchange, null, issued)`
  (`HttpApiServer.java:2404` is package-visible "so the route accounting test drives
  this exact code with an already-issued walk and a fake exchange (no MinecraftServer
  in the unit test)"). With `server == null`: (a) **there is no `server.execute`
  hop** — no hop delay before the handler's wait, so the handler deadline never
  starts before the walk bound; (b) `applyWalkRequests` is skipped
  (`if (server != null)`, `HttpApiServer.java:2416`); (c) there is no real server
  tick clock.
- `WorldQueryRun9Test` (run-9 pass case,
  `a_saved_only_column_answers_r64_common_block_without_loading_its_chunk`) uses
  `queryStoreOffThread` with a ticker that applies requests synchronously on the
  calling thread (`store::applyQueueRequests`) and a **1 ms ticker**, so the ring
  builds in ~60 ticks ≈ 60–110 ms and the fine lambda is a synchronous `stone.equals(...)`
  call, not a tick-gated `FineTask` round-trip (`deferredFine`). At 20 TPS a ring cube
  needs a tick each and a fine cell needs a tick round-trip.
- `WorldQueryRun9Test` also asserts the saved-only path at unit level, i.e. a walk
  that can take as many ticks as it needs; the live route has 8 ticks in 400 ms.
- `HttpApiServer` seams: `issueWorldQuery` (the half that does the `server.execute`
  hop), `issueWalkFor`, `awaitAndAnswerWorldQuery` and `WORLD_QUERY_CAP_MS` are all
  package-private, and the test class lives in the same package, so it can call the
  halves directly — and does: `issueWalkFor` + `awaitAndAnswerWorldQuery`, skipping
  `issueWorldQuery` and with `server = null`.

**No unit test runs the `server.execute` hop**, and that hop is where the 400 ms
race is built: the handler's wait includes it, the walk's bound starts after it.

## 2. The `walk_ms=0` / `pending=0` / `in_progress` combination

From the 118 tick-accounting lines (parsed; 00:30:36–00:40:24Z):

| field | count | definition (code at 82254c0) |
|---|---|---|
| `walk_ms` | 111 × 0.0, **7 non-zero** (400.07, 800.27, 400.12, 400.14, 400.11, 400.11, 400.12) | `accWalkNs += walkNs` where `walkNs` is `walk.fineWaitNs` / wall time reported in `Outcome.walkNs()` (`WorldQueryService.java:281–284`), added **only** by `recordSearchAccounting(...)` from `awaitAndAnswerWorldQuery` when the handler got the outcome before its 400 ms cap (`HttpApiServer.java:2416–2425`) or the direct path (`WorldQueryService.java:1628`). |
| `pending` | 85 × 0, 33 non-zero | `pending += store.queueDepth()` at `WorldQueryService.java:1229`, **before** `handBackWalks()` at `:1233`. Same tick, same value flushed (`recordTickAccounting` `:1237`). |
| `in_progress` (503 reason) | 120 `cut_off` + 110 `in_progress` of the 240 grouped calls (the 24 cold probes print only their status, no body; 9 of the 240 are the `R=256 absent` line's 503s whose reason is not printed, that line carries the one 200 body), mixed (`in_progress` earlier, `cut_off` later) | `walk.expire()` return: `currentFine != null && !drained && !answered` (`QueryEngine.java:348–349`) — a fine batch posted to the shared `fineQueue` that the tick has not drained; `cut_off` = `currentFine == null` (walk in `waitRing`). |

Why each reads that way:

- **`walk_ms=0`**: `recordSearchAccounting` is reached only in the success branch of
  the handler. On a handler `TimeoutException` (`HttpApiServer.java:2428`) the code
  goes to `walk.expire()` and throws 503; **no accounting is recorded for that walk**
  at all. The walk's own `Outcome` (produced at its bound, step 8) completes the
  future after the handler has left; nothing reads it. So `walk_ms` only counts the
  walks that beat the handler — the 8 walks behind the 7 non-zero lines (one line
  has two walks in one 5 s window: 800.27 ms). `query_ms>0` in 83 lines is the fine
  drain (`accQueryNs += fine`, `WorldQueryService.java:255`, `:281–282`) and the
  synchronous accounting call, not the walk.
  **Open discrepancy in the evidence:** the route success branch that records
  `walk_ms` writes 200 (`writeWorldQueryAnswer`, `HttpApiServer.java:2440`), so 8
  success records imply 8 route 200s, but the http summary counts **1** × 200. A
  walk's bound is 400 ms only for route walks (direct `queryDirect` is 50 ms;
  `WorldQueryService.java:1466`), so the 8 cannot be direct-path. I could not
  reconcile the two from the files I have — the http summary holds one status per
  group, not per call, and no route-level log line exists. It does not change the
  root cause (the 263 503s lost the sub-millisecond race), but the lead should read
  the 8 as "the walk accounting fired", not as measured 200 responses.
- **`pending=0`**: `pending += store.queueDepth()` runs before `handBackWalks()`
  (`WorldQueryService.java:1229` vs `:1233`). The walk's ring requests are applied
  by the *hand-back after* the count, so a ring the walk just queued is not in that
  line's `pending`; it shows in the next window if still queued, or has been built
  away. The 85 zero lines are windows where the queue was empty at the build point
  but a walk was still posted/blocked (its fine batch or its ring requests already
  handed back and drained).
- **`in_progress`**: the 503 reason names the *fine-batch* state at the instant the
  handler expires, not the build queue: a walk that has a fine `FineTask` posted and
  the tick has not drained it. `cut_off` is the ring-wait state (`waitRing`, no
  current fine task). Both are the same expiry; the reason only says which half of
  the walk was mid-step.

The tick-table context from the same log (118 lines): 00:30:36–00:30:51 first R64
ring build (`cubes_built` 75, 9, 8, 5); 00:30:56–00:31:41 fine-drain only (fine
10–21 ms/window); 00:32:06–00:32:52 steady `cubes_built=12 priority_builds=12
columns_read=0 live_ms=0 walk_ms=0 pending=0 pending_unknown=1`, `requeued
{walk-requested=7..23}` every 5 s; 00:38:13–00:38:49 unknown-column storm
(`active_ticks` 5–7, `pending_unknown` 246→898, `unknown-landed` 92–140); last
drain 00:39:29–00:40:24. `column_read_errors=0 unreadable=0` all run.

## 3. Why the ring cannot be built inside 400 ms at 20 TPS (the budget half)

The expiry alone would be survivable if the walk could finish: the pass bar is R64
saved-only common block → 200 with nearest non-null under 400 ms. It cannot at the
live budget:

- **R64 ring = 54 cubes** (9 columns of `ShellGeometry.ringCubeCoords(0, 0, 64, 0)`
  × `Y_CUBES` 6; the repro's first hand-back showed `queueDepth=54`). At 20 TPS
  only ~8 ticks fit in 400 ms.
- Per tick the store builds **~1–2 cubes** in the shared 2 ms budget
  (`TICK_BUDGET_MS = 2.0`, `WorldQueryService.java:65`; repro: 1 of 54 built in
  400 ms). One cube's step is 64 slots (4×4 columns × 4 section slots,
  `Stepper.step`), and an in-progress cube blocks all queued cubes
  (`tickBuildNanos`: only `inProgressKey` resumes — `WorldQueryStore.java:913–994`).
- A saved-only cube takes **2 builds**: first build feeds PENDING columns (unknown),
  gets requeued (`requeueUnknownSliced`, `holdsLanded`), then rebuilt when the column
  lands READY. That is what the `walk-requested=12..23` / `pending_unknown=1` steady
  lines show.
- Each fine cell is a `FineTask` posted to a shared queue and drained by a tick;
  the walk blocks on `task.awaitBatch()` (`QueryEngine.java:596–602`), so the
  closest cell costs one tick round-trip (50 ms). A walk at 400 ms can do about 8
  cells, and the fine scan must visit the candidate cells nearest-first.

Repro (local, at `82254c0`, `LivePathReproScratchTest`, real `issueWalkFor` +
`awaitAndAnswerWorldQuery` halves, world = all columns unloaded, saved sections all
stone, production `svc.fineFor((cx,cz)->false, liveFine, "minecraft:overworld",
targets)`, tick thread `tickUnguarded(50 ms)`, JVM warmed):

| case | outcome | queueDepth | pendingUnknown | walk done at |
|---|---|---|---|---|
| tick 50 ms, call 1 | 503 `cut_off`, wall 402 ms | 53 | 0 | 402 ms |
| tick 50 ms, call 2 | 503 `cut_off`, wall 401 ms | 53 | 0 | 400 ms |
| ring settled first (queueDepth 0, pendingUnknown 0), call 1 | 503 `cut_off`, wall 401 ms | 0 | 0 | 401 ms |
| ring settled first, call 2 | 503 `cut_off`, wall 401 ms | 0 | 0 | 400 ms |

So **even a fully settled ring** over saved-only columns returns 503 within 400 ms:
the fine scan at one tick round-trip per cell cannot finish in the handler's 400 ms.
The ring build adds on top when cold.

**Local repro caveat**: `RouteProbe` calls `issueWalkFor` directly and
`awaitAndAnswerWorldQuery` with `server = null` — the same seam the unit tests use —
because in a unit test there is no `MinecraftServer` to run `server.execute` and no
real tick. The repro therefore shows the *bound* race and the *budget* race without
the hop; the hop only makes the handler deadline earlier (worse). The fix's
failing-first test (section 4) closes this: it must drive the task path the route
uses, not this seam.

## 4. Proposed fix (lead decides)

Two independent changes; the pass bar needs both:

**A. Align the deadlines (fixes the race, not the budget).**
The walk's bound must expire strictly *inside* the handler's wait, with the
handler still able to read the outcome. Options:

- take the walk's `t0` on the **server thread** when the walk is issued
  (`QueryEngine.start` already has `walk.startedNs = System.nanoTime()` on the
  issuing thread, `QueryEngine.java:313`) and pass it into `CoarseQuery.run`
  instead of re-reading the clock on the worker (`CoarseQuery.java:319`); and/or
- have the handler wait `WORLD_QUERY_CAP_MS + hop budget` (or start the handler's
  400 ms after the walk bound), so `handlerDeadline = waitStart + 400` is strictly
  after `t0 + 400`.

With A, the walk's bounded pending-shell answer (`cutOff=false`, step 8) reaches
the handler as a 200 instead of a 503. It does **not** make the answer non-null —
for that the scan must finish (B).

**B. Make the R64 saved-only common block answer within the 400 ms walk bound.**
The budget shows the per-tick path cannot build a 54-cube ring and scan its cells in
8 ticks at 20 TPS. The options to weigh:

1. **Answer the ring from the saved index without waiting for tick-budgeted builds**
   (the walk reads saved columns / a saved-index view directly for the ring and
   returns `nearest` + `"source":"saved"`, the run-9 §12e.1 policy). The saved
   columns exist on disk; the walk does not have to wait for cubes to be *built*
   from them by the tick.
2. **Build the ring off the tick budget** for a route walk (a larger slice or a
   worker-side build) while keeping the shared 2 ms tick budget for the steady
   state.
3. **Un-gate the fine scan**: let the walk's `FineTask` run without a tick
   round-trip per cell (e.g. allowed to complete within the same tick, or budgeted
   like the direct path) — only reduces the 50 ms/cell cost, does not fix the ring
   build time.

My recommendation: **A + B1** — fix the deadline ordering first (it is a defect: the
handler expires before the walk's own answer exists), then make the saved-only path
answer from the saved index inside the bound (which is the run-9 spec direction
"a hit in an unloaded chunk is reported from saved data"). B2 is the fallback if
B1's read path is too slow.

**The failing-first test (no reflection, no seam on the step named in 1):**

- Drive the **real dispatch task** the route uses — the `server.execute` task body
  (`issueWorldQuery`'s runnable → `issueWalkFor` → `QueryEngine.start`) and the
  handler's `awaitAndAnswerWorldQuery` — with a stand-in `MinecraftServer`-shaped
  executor that runs `execute(Runnable)` on a tick-paced thread (the same 50 ms
  tick the server has) so the hop delay is real, and a real tick driver calling
  `tickUnguarded` every 50 ms (not the 1 ms tight loop the unit tests use).
- World: the run-10 pass case — settled index, R64, common block near spawn,
  saved-data only (all columns unloaded, saved sections all stone). Assert HTTP
  **200** with **`nearest` non-null** within 400 ms wall (and `source:"saved"` on
  the hit per run-9 §12e.1).
- At `82254c0` this test fails with 503 `cut_off` (the repro above is the same
  shape through the seam; the test must go through the task + handler and fail at
  the line named in section 1).

## 5. Note on the older accounting doc

`docs/world-query/tick-accounting-and-off-thread.md` (run-2.8) describes `query_ms`
as "the `/api/world_query` walk ..., folded in by `recordSearchAccounting` in its
finally, even when the 400 ms bound cut it". Since the walk moved off-thread (run
9) that is stale: `query_ms` now also includes the tick's fine drain
(`accQueryNs += fine`), and a cut-off walk records **nothing** (`walk_ms=0`, the
handler leaves before the outcome). The field definitions in this report's section 2
are the current ones.

## 6. Evidence pointers

- `~/minecraft/docs/world-query-run10-82254c0.log` — 118 tick lines; 7 non-zero
  `walk_ms` lines = 8 walks; 83 lines `query_ms>0`; `column_read_errors=0
  unreadable=0`.
- `~/minecraft/docs/world-query-run10-82254c0-http.txt` — 263 × 503, 1 × 200
  pending shell.
- Code: `HttpApiServer.java:130, 2386–2394, 2404, 2411, 2416–2425, 2428–2438, 2475, 2486,
  2498–2504`; `CoarseQuery.java:319–321, 383–398, 408–413, 601`; `QueryEngine.java:137,
  306–356, 375–395, 586–612`; `WorldQueryService.java:54–65, 255–284, 1169–1238, 1246–1256,
  1464–1501, 1574–1592, 1628`; `WorldQueryStore.java:913–994`.
- Local repro: `LivePathReproScratchTest` (scratch, not committed at 82254c0) —
  table in section 3.

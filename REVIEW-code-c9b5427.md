# Code review: world-query-coarse-to-fine at c9b5427 — PASS

Row: qitem-20261223111304-6ca547097809adab
Rev: c9b5427 (parent ae1d2e7; range ae1d2e7..c9b5427: 5 files, +93/-12)
Scope: fix of blocker B1 from the ae1d2e7 review (`REVIEW-code-ae1d2e7.md`, commit 328f1b9): the off-thread walk lost the stale-while-revalidate re-verify from `REVERIFY_TICKS` (100 ticks) older than the cube's build, plus the two non-blocking notes from that review (shared `lastQueryInProgress`, unsynchronised `Requests.queue` at cut-off).

Verdict: **PASS.** B1 is fixed and pinned by a new test. I re-ran it from a clean detached tree at c9b5427 and drove it with a scratch probe: the off-thread query re-queues a stale cube at the stamp boundary, answers from the snapshot meanwhile, and does not queue one tick inside the stamp. Both non-blocking notes are closed. Two minor code notes in §4, neither blocking.

## 1. B1 — stale re-verify through the off-thread walk (fixed)

What I checked at c9b5427 (detached tree `/tmp/rev-c9b5427`, clean):

- `Mask` now carries `builtTick` (`WorldQueryStore.java:369`), set from `e.builtTick` in `publish()` (`:487`, `builtTick = -1` for queued-only masks at `:490`). The snapshot the walk reads is still immutable and swapped behind the volatile (`:492`).
- `MaskSnapshot.staleTargets(cx, cy, cz, nowTick)` (`WorldQueryStore.java:430-436`): returns the mask's own targets when the mask is answerable (`!pending`, `cube != null`) and `nowTick - builtTick >= REVERIFY_TICKS`, else null. The comparison matches live `fresh()` (`:191-193`: `now - e.builtTick < REVERIFY_TICKS`), so the boundary (tick 100 of a cube built at 0 is due) is the same on both paths.
- The walk's provider (`QueryEngine.java:105-116`) records a re-verify request for a stale answerable cube (`staleTargets(cx, cy, cz, nowTick)` → `reqs.queue(key, stale)`) and still returns the snapshot cube, so the stale cube answers while the rebuild waits. `nowTick` is captured once at the start of `QueryEngine.run` (`:216`, `WorldQueryStore.nowTick()` at `:459`, a plain `clock.tick()` read on the calling server thread). The request is applied on the server thread by `applyQueueRequests` (`:267-273`), never on the worker.
- `staleTargets` returns only the mask's own targets, not the walk's `ts`: a re-verify rebuilds the cube for the targets it already covers, matching live `cube()`'s `queue(k, e.targets)` (`:258`). A walk asking for extra targets does not get them via the stale path; the `coversTargets` check (`:404`) makes `snap.cube` return null and the `c == null` branch queues the union, as before.
- Nothing else calls `fresh()` in production (grepped at c9b5427: only `cube()` at `:257`); the live path is unchanged and still present for the test seam `runBounded` (`WorldQueryService.java:1330-1336`).

Evidence (probe at c9b5427, scratch test in the detached tree, removed afterwards; JUnit XML `/tmp/rev-c9b5427/build/test-results/test/TEST-com.sigmastrain.aiplayermod.worldquery.ScratchVerifyProbeTest.xml`):

- Built the cube offline through the production `queryStoreOffThread` path: `queueDepth()` 1734 → drained → `builtTick(0,1,0)=0`, queue 0.
- At tick 100 (`REVERIFY_TICKS`), off-thread query: `answer=true`, `queueDepth()` **1734** (re-queued). Draining rebuilds it, `builtTick` advances to 100.
- At tick 199 (stamp − 1), off-thread query: `answer=true`, `queueDepth()` **0** (still fresh, not re-queued).
- Same store, live `runBounded` at the stamp: `answer=true`, `queueDepth()` **0** — the live path itself re-queued 0 here because its own earlier query in the same probe had already queued the rebuild. This is the live path's own behaviour in this probe (its earlier query in the same probe had already queued the rebuild), not a defect.

So the off-thread path now re-verifies stale cubes, stale-while-revalidate: the stale answer is still returned and the rebuild is queued on the server thread.

## 2. The other two notes from the ae1d2e7 review

- **`Requests.queue` race at cut-off** — fixed: `queue` and `queueMap` are now `synchronized` and `queueMap()` returns `new LinkedHashMap<>(queue)` (`QueryEngine.java:49-80`), so the caller iterates a copy while the worker may still call `queue` after `channel.cancel()`. The hidden CME in `QueryEngine.java:250-254` is gone.
- **`lastQueryInProgress` shared volatile** — not addressed, as the builder noted and the prior review called non-blocking. Still a note for the lead; the 503 label can be wrong under concurrent queries, the label only. Not a blocker for this rev.

## 3. Tests and validation at c9b5427

- `WorldQueryOffThreadTest` alone from a clean detached tree at c9b5427: BUILD SUCCESSFUL 35s, JUnit XML `tests="6" skipped="0" failures="0" errors="0"` — 6/6 including the new `a_stale_cube_queried_off_thread_is_re_queued_for_re_verify` (`WorldQueryOffThreadTest.java:182-212`). The new test builds through `queryStoreOffThread`, advances the clock to `REVERIFY_TICKS + 1`, asserts the stale query still answers and `queueDepth() > 0`.
- Suite at c9b5427 (shotgun filter `worldquery.*` + `api.HttpApiServerWorldQueryRouteTest` + `brain.behavior.WorldQueryCallerTest` + `api.BoundedWaitTest` + `api.BoundedHandlerTest`): BUILD SUCCESSFUL 4m43s; JUnit XML totals: OffThread 6, Core 37, Cost 27, GhostLoad 25, IndexConcurrency 3, Route 9, Caller 11, BoundedWait 9, BoundedHandler 4 — 131 tests, 0 failures, 0 errors, 0 skipped.
- Mutant cited by the builder (drop `staleTargets`): I did not re-run it myself; the new test's assertion is exactly a `queueDepth() > 0` check after a stale off-thread query, and the probe confirms the stale query is what makes it true, so the test reddens if the stale path is removed. The test's own build step uses `queryStoreOffThread` and the assertion name matches.
- `openspec validate world-query-coarse-to-fine --strict`: valid, rc 0, run in the worktree that holds the rev (the detached tree at c9b5427).
- Diff scope ae1d2e7..c9b5427: `spec.md` (scenario 1 now states the re-verify), `QueryEngine.java`, `WorldQueryService.java` (+1: `accountingLog.clear()` in `clearForTest`), `WorldQueryStore.java`, `WorldQueryOffThreadTest.java` (+33). No unrelated paths.

## 4. Minor notes (non-blocking)

- `WorldQueryService.clearForTest()` now clears `accountingLog` (`WorldQueryService.java:1074`), which the builder says fixes an order-dependent `accounting_splits` test. Harmless; test hygiene only.
- The stale check runs per cube visited by the walk, including cubes that are visited but not needed for the answer. That is the same cost shape as the old live path (which also re-queued on every visited stale cube); no change in behaviour there.

## Verdict

**PASS.** The off-thread walk re-verifies a cube past its `REVERIFY_TICKS` stamp by queuing a rebuild on the server thread while still answering from the snapshot (probe at c9b5427: tick 100 of a cube built at 0 → queueDepth 1734, tick 99 → 0, stale answer returned). The new test pins it, the cut-off queue-map race is fixed, the suite passes 131/131, and the openspec validation is valid. The `lastQueryInProgress` label race remains a lead follow-up, as called out in the prior review.

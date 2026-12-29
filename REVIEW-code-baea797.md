# Review: run-13 code at baea797

- **Verdict:** PASS
- **Commit:** `baea7974df77730c1fb00610f94b8967f3f7b9c4` (origin/minecraft-wt-deepseek)
- **Base:** spec PASS `86651e3`; code tip `baea797`; run-12 tip + tick 11.7 `85ac02b`
- **Scope:** `85ac02b..baea797` — 5 commits (`c794645` WIP, `519aa69` F1+F2, `cdf1306`/`eb820de` tests, `27905e2` tick 12.3/12.4, `baea797` evidence). 14 files, +1039/−116. In `openspec/` only `tasks.md` changed since spec PASS (+6/−4: ticks 12.1–12.4; 12.5/12.6 unticked).

## Summary

The run-13 spec (PASSed at `86651e3`) is implemented as specified: the shell walk stops at the innermost shell that holds every target's confirmed hit (F1), the whole tick body runs under one 2 ms deadline with the store-event drain, deferred publish, retry slice, column slices, build, second fine drain, and time-boxed hand-back all inside it, and `other_ms` is no longer an accepted remainder (F2). The partial-answer clause (task 12.5) is **not** implemented — correct: it is FLAGGED to the lead and gated on the lead's answer.

## Verified sound at baea797

- **F1 innermost hit shell** (`CoarseQuery.java:821-825`): after the shell's results are added to `overall`, `allHit` checks every target has a confirmed hit; if so the walk breaks, so no later ring's cubes are read/queued and no later shell is reported. A target with no hit yet keeps the walk going as before. The per-shell `lastReaching` early exit (equal distance included) is unchanged from run 12.
- **F2 tick body** (`WorldQueryService.java:1365-1474`): `budgetStart`/`budgetDeadline` are computed before `drainStoreEvents()` (`:1371`); the fine drain, `publishDeferredSlice` (`:1410`, deadline-bounded), `colStore.tickRetrySlice` (bounded by `RETRY_SWEEP_BATCH` columns with a cursor in `GhostSource`), `requeueUnknownSliced`/`requeueSettledSliced` (remaining deadline), build (`setBuildBudget(deadline)`), second fine drain, and `handBackWalks(budgetDeadline)` (`:1466`) all use the same deadline. `recordTickAccounting` is called with `otherNs` no longer accepted (`:288-296`); the 5-arg overload passes `drainNs = elapsedNs` only for tests.
- **Deferred publish** (`WorldQueryStore.needsPublish`/`publish` + `WorldQueryService.publishDeferredSlice`): a build slice that ends past the deadline with work queued does not publish in the slice; the store is marked and the next tick republishes before any read. T6 drives this with a fake-clock stepper.
- **Retry slice** (`GhostSource.ColumnStore.tickRetrySlice`): at most `RETRY_SWEEP_BATCH` (64) columns per tick, cursor wraps, every errored column revisited over ticks.
- **Accounting**: the identity is unchanged; `other_ms` is the fixed bookkeeping remainder only; T4 asserts `other_ms < 0.5` per active tick and `avg <= TICK_BUDGET_MS` over 12 ticks.
- **Tests adapted to the new contract** (`WorldQueryRun8Test` +50/−? , `WorldQueryRun9Test`, `WorldQueryCoreTest`, `WorldQueryCostTest`): the "later shells are reported" tests now assert the walk ends at the hit shell; not weakened — the merged goal is the opposite contract.
- **`openspec validate world-query-coarse-to-fine --strict`** at `baea797`: valid, rc 0 (detached worktree at the rev).
- **Suite (my run, `bg8u4lc0d`):** 179 tests, 0 failures, 0 errors, 0 skipped, 14 XMLs, rc 0. Class tally: WorldQueryCoreTest 37, WorldQueryCostTest 27, WorldQueryGhostLoadTest 25, WorldQueryIndexConcurrencyTest 3, WorldQueryOffThreadTest 6, WorldQueryRun11Test 13, WorldQueryRun12Test 7, WorldQueryRun13Test 7, WorldQueryRun6Test 5, WorldQueryRun7Test 5, WorldQueryRun8Test 12, WorldQueryRun9Test 10, HttpApiServerWorldQueryRouteTest 11, WorldQueryCallerTest 11.
  - The builder's 157 ("12 classes") is their narrower class set; my filter also matched the index-concurrency and off-thread classes (+9) and counted 12 classes + 2 = 14 → 179. Both are 0-failure.
- **Not independently re-run:** the builder's mutant evidence (4 mutants killed by Run13Test alone) and T3/T4 red-at-`85ac02b`. The tests read as real guards (T1 drives `startStoreOffThread` + production tick; T2 near-hit; T3 tick-body accounting; T4 window rollover; T5 deadlined 503; T6 deferred publish; T7 hand-back time-boxed).

## Non-blocking notes

- **N1 — `drainStoreEvents()` has no per-event deadline check.** It is timed into `drainNs` and the deadline is computed before it, but a huge dirty-event burst runs to completion in that tick. The spec text puts it inside the budget without requiring a slice; observed values in T4 stay near zero. Consider a slice if a production burst shows up.
- **N2 — `isActive`/`columnsRead` accounting in T4's window rollover** keeps before-values in the test; production behaviour is unchanged (per-window accounting as run 11). Fine.
- **N3 — task 12.6 not ticked** (it includes the reviewer PASS and the partial-answer-clause mutant that is gated on the lead's 12.5 answer). Expected; the builder ticks it after the lead answers.
- **N4 — `WorldQueryRun13Test` T3/T4 warm loop runs 6×200 ticks.** It is deliberate (cold first tick) and passes; no action.
- **N5 — the run-12 FAIL row (`qitem-…` "world_query run 12 FAIL on ce1e08a")** is a separate builder-owned item and not part of this review.

## Recommendation

PASS at `baea797`. Hand the sha to the lead. The builder can tick 12.6 (minus the 12.5-gated mutant) and the lead's answer on the flagged partial-answer clause unblocks 12.5.

— minecraft-reviewer

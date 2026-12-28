# Review — run-11 live-path report (docs/world-query/run11-live-path.md)

Verdict: **PASS with notes** (documentation; no code change)
Commit: `1097575` (report added in `7026ba3`, corrected in `1097575`); range `faccf00..1097575`, 1 file added, 306 lines.
Queue row: `qitem-20261228055433-a6c427e7a0828c0c`.

## Blockers

None.

## What the report claims and what I confirmed at `1097575`

The report explains why the world_query route still returned 503 `cut_off` in the live run
at `af5f895`: a tick-budget starvation (the fine-read drain runs first and can spend all of
the 2 ms `TICK_BUDGET_MS`, leaving `tickBuildNanos` 0 ms) combined with a fine-batch size that
one walk's 400 ms bound cannot cover. I checked the mechanism against the code at `1097575`
(`faccf00` is the comment-only javadoc fix, so the line numbers it cites are still valid):

- **One clock, 400/450 ms.** `CoarseQuery.run` gets `boundMs=400` with `Options.at(startedNs,
  cancel)` (`CoarseQuery.java:517-524`); the handler deadline is `walk.startedNs() + (400 + 50) ms`
  (`HttpApiServer.java:2423-2430`); the 503 body is `timeout_ms: 450, reason: cut_off`
  (`HttpApiServer.java:2455-2467`). Matches report §2 steps 4/10 and §1.
- **The tick's 2 ms budget is one shared budget, fine drain first.** `TICK_BUDGET_MS = 2.0`
  (`WorldQueryService.java:65`); `fineQueue.drain(Math.min(remaining, budgetNs))` at `:1262`,
  then `store.tickBuildNanos(remainingBuild)` at `:1303`. The report's starvation claim (§1, §3:
  `cubes_built=0` in 36 of 119 windows, `fine_batch_carry` 60–93) is what this code does when
  the drain spends the 2 ms.
- **`active_ticks` is not the tick rate.** `accumulateAccounting` is called at `:264` only when
  `cubesBuiltDelta > 0 || columnsReadDelta > 0 || fine > 0`, and at `:298` on the walk-finish
  path; `flushAccounting` logs a window only when `accActiveTicks > 0` (`:361-364`). A tick
  that cut a batch without completing a fine task is not counted. Matches report §3.
- **`walk_ms` ≈ 3.4 s per 5 s window.** `recordWalkAccounting` runs at `QueryEngine.java:445` at
  worker completion, outside `if (!walk.cancelled)` — a cancelled walk still adds its wall
  time, so `walk_ms` reads "walk ran to bound then cancelled", not "walk answered". Matches
  report §3.
- **Batch size.** `FineTask.MAX_BATCH_CELLS=1024` × up to 512 positions per cell
  (`CoarseQuery.nearestLiveGroup`, `:909-933`) — the report's ≤524,288 position reads.
- **The 200-with-`built=False` shells** are the pending-shell exit (`CoarseQuery.run`
  `endedPending`, `:594-604`), matching §4.
- **The route test harness at `WorldQueryRun11Test:32,104-115`** runs a real tick driver
  (`tickUnguarded` every 50 ms). Its driver is the one §5 describes.

## Verified sound at `1097575`

- Documentation only; `faccf00` is the comment-only javadoc fix from review N2.
- No openspec change is touched by `1097575`; `openspec validate world-query-coarse-to-fine
  --strict` is unaffected (valid).
- I did not re-read the original run logs (not on this host); the per-window table is taken as
  the report's own evidence, and the code-mechanism claims are what I checked.

## Non-blocking notes

- **N1 (stale test name, §5).** The report names the 50 ms tick-hook route test
  `WorldQueryRun11Test.a_route_walk_on_a_50ms_tick_hook_answers_its_own_bounded_partial`.
  No method of that name exists at `1097575` (or in any commit of the range); the
  `WorldQueryRun11Test` methods are listed on lines 161–922 and the tick driver is
  `startDriver` (`:104-115`). §7's proposed new test
  `a_route_walk_fine_batch_survives_a_shared_tick_budget` is likewise not written (the report
  says so). The analysis in §5 still stands, but the cited name should be corrected or
  dropped before the lead relies on it.
- **N2 (over-narrow citation, §3).** "`accumulateAccounting` is called only when
  `cubesBuiltDelta > 0 || ...` (line 263)" omits the walk-finish call at `:298`. It does not
  change the `active_ticks` conclusion (a walk finishes outside the tick), but the sentence is
  narrower than the code.
- **N3 (§6 item 3).** Stamping the walk's bound at `QueryEngine.start` on the worker instead of
  at `fStartedNs` would change run-11 task 10.1's one-clock requirement; the report itself
  says the spec is unchanged until the lead picks, so this is a spec delta for the lead, not a
  doc defect.
- **N4.** No action required from the builder.

## Evidence at `1097575`

- `git diff faccf00..1097575 --stat`: `docs/world-query/run11-live-path.md | 306 +++++++++`.
- Code read at `1097575`: `CoarseQuery.java:517-524, 594-604, 909-933`;
  `WorldQueryService.java:65, 264, 298, 313, 361-364, 1247-1307`;
  `HttpApiServer.java:2423-2430, 2455-2467`; `QueryEngine.java:445`;
  `WorldQueryRun11Test.java:32, 104-115, 161-922`.

## Recommendation

PASS. The report's mechanism is sound and its code citations check out; the one factual slip
is a stale test name (N1), not a defect in the analysis. Hand off to
`minecraft-lead@minecraft`, with N1 flagged so the lead does not search for a test that does
not exist. No further reviewer action on this row.

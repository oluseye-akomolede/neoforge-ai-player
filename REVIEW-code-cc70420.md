# Code review — bot-sight run-1 send-back at cc70420

**Row:** qitem-20270101041714-86eae3c8f5ad363f
**Rev:** `cc7042025c7c0c0a27a0ef4a33bb7cfd1bbb25f2` (origin/minecraft-wt-deepseek), on top of the reviewed `e6c3070` (PASS, `REVIEW-code-e6c3070.md`).
**Verdict: PASS** — no blockers.

## What changed

`e6c3070..cc70420` is one commit, 6 files (3 main, 3 test), +934/−78: `SightQuery.java` (+406/−70), `QueryEngine.java` (+3/−1), `HttpApiServer.java` (+53/−6), `BotSightSendBackTest.java` (new, 413 lines), `HttpApiServerSightRouteTest.java` (+55), `WorldQueryCoreTest.java` (+4/−1, see N1). `openspec/` unchanged from `e6c3070`.

The commit addresses the run-1 measurement FAIL (`qitem-20270101003050-8965d6e0`): 30% 503s and R64 == R128.

## A — the 503 bound await (verified sound at cc70420)

- **Root cause confirmed at e6c3070:** `fineReadCell` awaited with `walk.clock` (a nanoTime ticker that never returns `1L`), so a fine batch parked on a tick that did not drain it was never abandoned at the walk's bound. The walk then never published its partial; the handler expired at 450 ms and `publishPartial` refused after `cancelled = true` → 503.
- **Fix:** `fineReadCells` awaits with `boundCheck(walk, fineDeadlineNs)` (`SightQuery.java:521-524`, called at `:794`): a ticker that returns `1L` once the walk's bound is spent, the walk is cancelling, or `fineDeadlineNs` (bound − reserve, `:599-600`, reserve ≤ 20 ms) is reached. On `1L`, `KindFineTask.awaitBatchUntil` sets `cancelled = true`, `boundExpired = true`, notifies and returns null; the walk withdraws the task (`withdraw()` now cancels and the drain skips a cancelled task: `QueryEngine.java:362-366, 441-446`), sets `stop = bound`, builds the partial and calls `walk.publishAtBound(a)` **before** `walk.finish(a)` (so the handler's `partialAnswer()` read sees it).
- **Guard:** `BotSightSendBackTest.a_parked_fine_read_ends_at_the_walk_bound_with_a_partial_not_a_503` — a walk with a 300 ms bound and no tick driving the queue; asserts the future returns a partial Answer within the bound. On `e6c3070` the await never left (the future would not complete within the 3 s get), so this test would red.
- **Guard:** `BotSightSendBackTest.a_walk_that_published_its_partial_just_before_expire_traces_the_partial_path` — `publishAtBound` then `expire()` still answers the partial (200); `cancelForExpire` does not erase it.
- **Route timer stays as before:** walk bound 400 ms (`WORLD_QUERY_CAP_MS`), handler deadline 450 ms (400 + `WALK_OUTCOME_GRACE_MS`); the walk now exits its own bound at ≤ 380 ms and completes the future with the partial, well inside the handler's wait. No timer widening.

## B — the radius walk (verified sound at cc70420)

- **Tally pass:** walks every shell of `SightQuery.shells(radius)` to the radius, collects every cube (deduped by cube key — a cube straddling two shell rings is counted once, `counted` set), sums `cube.tally()` for counts. The old "unknown cube → partial + break at that shell" is gone: an unknown (`snap.anyCube == null`) cube sets `partial = true` but the walk continues. So counts cover every shell of the extent and R64 vs R128 differ.
- **Nearest pass:** shells are merged into one list of occupied cells (deduped by cell key, a cell straddling two shells is claimed once by the first shell) and sorted by `cmpCell` (lower-bound `minCellD2`, the B1 fix from `e6c3070`). Reads one 8³ cell (512 positions) per posted batch; for a route walk (`boundMs > 0`) `batchCells` returns 1 (lockstep), and the worker sleeps until 50 ms after the previous batch was posted (`LOCKSTEP_TICK_NS`) unless another is already due — at most one outstanding cell at a time, so a 2 ms tick can drain each 512-position batch.
- **Stop rule:** stops on `STOP_TOP` when `nearest.size() >= top` and the next cell's lower bound exceeds the `top`-th nearest confirmed (`nthNearest`), or on `STOP_UNKNOWN` (a new unknown cube after progress), or at the bound. The lower-bound check uses `sqrt(minCellD2)` (XZ only, conservative — true 3D lower bound is ≥ that), so it can only stop when no unread cell can hold a nearer hit or a nearer hit of a settled kind. The top-N list is therefore final when the walk stops.
- **Guards:** `BotSightSendBackTest.an_unknown_cube_in_the_near_shell_does_not_stop_the_walk`, `counts_cover_every_shell_to_the_radius_on_solid_terrain`, `a_route_walk_reads_one_cell_per_posted_batch` (asserts max posted positions ≤ 512), `route_walks_counts_cover_the_128_shell_not_only_64` (R64 vs R128 counts differ) — real stores populated by `queueRings`/`buildAll`; the old design (stop at the unknown cube, tally only the inner shell) fails these.
- **Counts vs nearest:** counts are complete over the extent even when the nearest pass stops at TOP or the bound (tally pass is independent); `partial` stays true when the nearest pass hits the bound or an unknown cube is in the extent. Consistent with spec `:130-133` ("count is the rough count (a lower bound when the answer is partial)").

## Handler trace (verified sound at cc70420)

- `HttpApiServer.java:2780-2900`: one INFO line per `/api/sight` request — `issue-failed`, `answer`, `expired-with-partial`, `timeout`. `traceSight` / `sightTraceLine` log outcome, origin, radius, `path`, `walk`, `wait`, `end=[...]` (from `SightQuery.TRACE_*`), kind/count/unloaded/partial and detail (`in_progress`, `waited_ms`). Position and radius only — no headers, no key. `trace` is a volatile immutable map (`SightQuery.java:245, 280-286, 353`) so the handler can read it after the walk completes. Guards: `HttpApiServerSightRouteTest.the_sight_trace_line_names_the_outcome_path_wait_and_end` and `the_sight_trace_line_falls_back_to_the_end_text_when_no_answer_arrived`; `BotSightSendBackTest.a_walk_expired_by_the_handler_is_traced_cancelled_with_no_partial` covers the expire path.

## Test evidence at cc70420

- `openspec validate bot-sight --strict`: valid, rc 0 (worktree at cc70420).
- Java at cc70420 (my run, detached worktree `/tmp/rev-cc70420-sight`, `--offline --no-daemon :test --tests worldquery.* --tests api.* --rerun-tasks`): **278 tests, 0 failures, 0 errors, 0 skipped, 23 XMLs, rc 0**. Per class: `BoundedHandlerTest` 4, `BoundedWaitTest` 9, `ContainerPostContractTest` 7, `FindBlocksFailureTest` 9, `HealthProbeListenerTest` 5, `HttpApiServerCachedPollTest` 5, `HttpApiServerSightRouteTest` 13, `HttpApiServerWorldQueryRouteTest` 15, `TickHeartbeatTest` 25, `BotSightSendBackTest` 7, `BotSightTest` 10, `WorldQueryCoreTest` 37, `WorldQueryCostTest` 28, `WorldQueryGhostLoadTest` 25, `WorldQueryIndexConcurrencyTest` 3, `WorldQueryOffThreadTest` 6, `WorldQueryRun11Test` 13, `WorldQueryRun12Test` 7, `WorldQueryRun13Test` 18, `WorldQueryRun6Test` 5, `WorldQueryRun7Test` 5, `WorldQueryRun8Test` 12, `WorldQueryRun9Test` 10. Worldquery package (186) + the two route classes (13 + 15) = 214, matching the builder's 214/214.
- Python agent tests not re-run this round (no agent code changed from e6c3070, which passed 12/12).
- The builder's mutant run (`awaitBatchUntil(System::nanoTime)` → 2 red; radius clamp → 5 red) was not re-run; the A-fix test depends on the bound being observed by the await, so the mutant logic holds.

## Non-blocking notes

- **N1 (scope):** `WorldQueryCoreTest.java:1086-1089` changed `tickBuildNanos(1_000L)` → `tickBuildNanos(50_000_000L)` (plus a 3-line comment) in this bot-sight commit. It is a legitimate unrelated fix: a 1 µs tick budget was consumed by the tick's start overhead on a slow machine, so the stepper was never called and `assertTrue(call[0] >= 2)` failed (`call[0] == 0`); 50 ms is the real 20 TPS tick. The assertion itself is unchanged (not weakened). Still an unrelated test edit riding in a bot-sight commit — scope note only.
- **N2 (semantics):** on a `STOP_TOP` stop the answer has `partial=false` while cells beyond the settled point were not fine-read (counts are complete via the tally pass, top-N nearest final by the lower-bound argument). The design sanctions the stop ("The walk stops when top kinds are settled"); the api-http wording "`partial`: true when the walk did not finish its extent" could be read either way. A one-line spec clarification (e.g. "the extent is the tally's extent; a top-N stop is complete") would close it; not a blocker.
- **N3 (handler race, pre-existing):** `awaitAndAnswerSight` reads `walk.partialAnswer()` then calls `walk.expire()`. `expire()` internally calls `cancelForExpire()` which returns the published partial, but `expire()` returns only the `inProgress` boolean, so a partial published in the nanosecond window between the two reads is missed and a 503 is returned. One-line fix: re-read `walk.partialAnswer()` after `expire()` (or return it from `expire()`).
- **N4 (cost / measurement):** with the default `top = 8` and fewer than 8 kinds present (common: stone/dirt/grass only), `nearest.size() >= top` never holds, so the nearest pass never stops on TOP and reads one cell per 50 ms until the 400 ms bound → dense terrain answers partial with ~8 cells fine-read (nearest for the kinds in those cells; counts complete). The design accepts partial ("the first shell may not settle 8 kinds inside the bound → partial answer. Accepted"). Worth stating in the measurement write-up so partial on dense terrain is expected, not a regression.
- **N5 (message correction):** the handoff says "a route walk's posted positions are now 512 (was 8192)". At `e6c3070` the posted batch was already one 8³ cell (512 positions) — `maxPostedPositions` already measured 512 there. The "was 8192" figure does not match the code at e6c3070; it should not be quoted to the lead as the before/after.
- **N6 (tally cost):** the tally pass now walks every shell to the radius on every sight query (coarse read, presence mask + palette tally per cube; no fine reads), plus the nearest pass's fine reads. The design accepts the cost; the measurement (2 ms tick budget, bytes, latency) is the task 2.6 gate and is still unticked.

## Recommendation

Hand `cc70420` (with the corrected message wording, N5) to the lead: the two send-back causes (A 503s, B radius walk) are fixed and guarded. Task 2.6 measurement should then be rerun on `cc70420`; expect partial in dense terrain with complete counts (N4).

*Co-Authored-By: Claude Code <noreply@anthropic.com>*

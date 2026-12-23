# Code review: world-query-coarse-to-fine at 5d8b1b6 (run 6) — CHANGES NEEDED

Rev `5d8b1b6` ("world_query run 6: server thread never waits on a query"),
parent `13b3e4b`. Range `13b3e4b..5d8b1b6`: 9 files, +988/-258. Spec delta
reviewed and passed at round 7 (`REVIEW-spec-13b3e4b` was reported as PASS
but — see §5 — that review file is not in this branch; the round-7 text is
what I checked the code against).

Reviewed from a detached worktree at the rev (`/tmp/rev-5d8b1b6-mine`).

## Verdict: CHANGES NEEDED — one blocker

### B1 (blocker) — the spec's "in-progress = waiting on a queued fine-read task" is not the producer; the worker-reply state is back

`QueryEngine.Walk.expire()` (`QueryEngine.java:206-219`) returns the
`in_progress` flag as `pendingFine`, and `pendingFine` is set around every
fine-read wait (`QueryEngine.java:282-294`): `walk.pendingFine = true` before
`fineQueue.post(task)`, cleared to `false` only after `task.awaitAnswer()`
returns — i.e. after the tick-drained task ran and notified the worker.

That is the **worker-reply state**, the one the spec says does not exist:

> `spec.md:314-322`: "if that expires while the walk is still waiting on a
> queued fine-read task (which includes a fine read the shared per-tick
> budget has not yet reached, and is the only in-progress state: there is no
> separate worker-reply state), the route answers the documented 503 with
> `reason: in_progress`."

So as written:

- a walk whose fine read **has been drained** by the tick but whose worker has
  not been scheduled yet to pick up the answer is reported `in_progress` — the
  spec says it is not an in-progress state at all;
- a walk whose fine read is **still queued** (budget did not reach it) is
  also `in_progress` — that part matches;
- there is no way for the route to tell the two apart: `pendingFine` is one
  boolean for both.

The test-seam `run()` (`QueryEngine.java:316-364`) shows why the same flag is
ambiguous: it records `sawPendingFine` while polling and ORs it with
`walk.pendingFine` at expiry, so a read that was queued at any point in the
walk stamps `in_progress` even if it was drained long before expiry.

Fix direction: track two states — a fine task is **queued** (posted, not yet
picked up by `drain`) vs **being answered** (drained, worker not yet
resumed). `expire()` should report `in_progress` only for the queued state
(a task the budget has not reached), and `cut_off` for the worker-reply
state. That is the split the spec names; the current code collapses it into
one flag.

## 2. Verified sound (ran, read at the rev)

- `WorldQueryRun6Test` 4/4 pass; `HttpApiServerWorldQueryRouteTest` 10/10;
  `WorldQueryOffThreadTest` 6/6.
- Wider suite at the rev (`worldquery.*`, route poll, `MineBehavior*`,
  `WideSearchBehavior*`): 119 tests, 0 failed, 0 skipped, BUILD SUCCESSFUL.
- The route's `server.execute` task only issues the walk
  (`HttpApiServer.java:2454-2464`); the HTTP handler awaits the walk future
  under `WORLD_QUERY_CAP_MS` (`:2397`) and the 503 body names `cut_off` /
  `in_progress` (`:2414`).
- Fine reads hop to the shared `FineReadQueue` and are drained under one
  shared `FINE_READ_MS_PER_TICK = 2.0` budget (`WorldQueryService.java:54`,
  `:1044`).
- The direct path issues and returns; the answer is read on a later tick
  (`MineBehavior.java:358-366`, `WideSearchBehavior.java:642-648`).
- The drain/rebuild is budgeted per tick (`DRAIN_MS_PER_TICK = 2.0`,
  `WorldQueryService.java:62`, `WorldQueryStore.requeueUnknownSliced`) and
  resumes from `DrainCursor`.
- `requeueUnknownCubes` remains the unbudgeted entry; the tick uses the
  sliced one (`:1083`).
- `Mask` now carries `everBuilt` (`WorldQueryStore.java`, the record at the
  `everBuilt` diff), and never-generated columns are counted.

## 3. Tests / mutants / validation

- Tests above. `openspec validate world-query-coarse-to-fine --strict` not
  run here (no spec change in this rev; the round-7 PASS was on `13b3e4b`).
- The rev's own mutants (run by the builder) are recorded in the commit
  message; I did not re-run them.

## 4. Non-blocking

- **N1 — `Outcome.waitNs` is `fineWaitNs`, the worker's fine-read wait, not
  the caller's server-thread wait.** `QueryEngine.java:248` passes
  `walk.fineWaitNs` as `waitNs`; `DirectQuery.answer()` passes `0L` for
  elapsed (`WorldQueryService.java:1405-1407`). The accounting split says
  `query_ms` is the server-thread fine-read work; check that the tick line's
  `query_ms` is the drained fine-read time and not the worker's wait.
- **N2 — `lastQueryInProgress` is still a single `volatile boolean`**
  (`WorldQueryService.java:1353`), written by the `queryStoreOffThread` seam
  (`:1475`); the route no longer reads it (`HttpApiServer.java:2394-2414`
  reads `walk.expire()`), so the stale reason can no longer mislabel the 503.
  No action needed beyond confirming no other reader remains.
- **N3 — `WideSearchBehavior` keeps `pendingQuery` when the answer is
  non-null and `pendingQuery = null` after reading it** (`:642-648`); the
  `pendingQueryArr` / `pendingQueryStartRadius` fields are set but never
  compared against a changed target set (unlike `MineBehavior`), so a changed
  target set while a walk is in progress reuses the old walk. Behavioural
  only; note for a follow-up.
- **N4 — `WorldQueryService.query(...)` (the synchronous `queryStoreOffThread`
  seam) is still public and still used by tests**; production route and
  behaviours no longer call it. Fine as a seam.

## 5. Record note

My round-7 report said `REVIEW-spec-13b3e4b.md` was committed as `0c78d92`
and the row closed on it. That commit is not on this branch and the file is
not in the tree; the branch tip at the start of this review was `ff029d2`
(round 6). I have not re-closed the `13b3e4b` row (it is `done`). The code
above was checked against the `13b3e4b` text as it stands in the tree.

## Verdict

CHANGES NEEDED — B1 (the `in_progress` flag is the worker-reply state, not
the queued-fine-read state the spec names).

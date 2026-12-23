# Code review: world-query-coarse-to-fine at dc2e790 — PASS

**Verdict: PASS.** Re-review of the B1 fix for `5d8b1b6` (row
`qitem-20261223141640-78fb3294a9c5c814`). Parent `5d8b1b6`; range
`5d8b1b6..dc2e790` touches 3 files (+89/-29), no spec change:
`QueryEngine.java`, `WorldQueryOffThreadTest.java`, `WorldQueryRun6Test.java`.

## 1. B1 from REVIEW-code-5d8b1b6 — fixed

The blocker was that `expire()` counted the worker-reply state as
`in_progress`. At this rev:

- `FineTask` carries `volatile boolean drained` (`QueryEngine.java:91`), set by
  `FineReadQueue.drain` when the tick picks the task and **before** `t.run()`
  (`QueryEngine.java:164-165`).
- `Walk.expire()` (`QueryEngine.java:209-221`) returns
  `t0 != null && !t0.drained && !t0.answered` (`:214`). A drained task is the
  worker-reply state and now reports `cut_off`; only a posted, still-queued
  task reports `in_progress`. This is the split the round-7 spec text
  requires: `specs/bot-behaviors/spec.md:316-321` says the queued fine-read
  task is "the only in-progress state: there is no separate worker-reply
  state", and `spec.md:371-373` says `in_progress` is a walk still waiting on
  a queued fine-read task "the per-tick budget has not drained yet".
- The walk-level `pendingFine` flag is gone. The `run()` test seam derives the
  same answer from the task's own state (`QueryEngine.java:361-369`).
- The route (`api/HttpApiServer.java:2414`) takes the reason from
  `walk.expire()`; `lastQueryInProgress` is no longer read on any production
  path (only the `WorldQueryOffThreadTest:166` default assertion reads it).

## 2. Verified sound at dc2e790

- `expire()` reads `drained` (volatile, written before `t.run()` at
  `QueryEngine.java:164-165`) and `answered` (written under `lock` in `run()`
  at `:121`, before the worker resumes). A task drained by the tick is never
  counted in-progress.
- `run()` covers both ends of the split: queued, never drained → `in_progress`;
  drain started (live read blocked on the tick) → `cut_off` (`WorldQueryRun6Test:228`).
- The direct path calls `abandon()` → `walk.expire()` and ignores the return
  value; the fix cannot change direct-path behaviour.
- The route 503 reason (`in_progress` vs `cut_off`) is now derived per request
  from the walk's own task state, not from a shared field.

## 3. Tests at dc2e790 (run by me, detached worktree, offline)

- `WorldQueryOffThreadTest` 6/6, `WorldQueryRun6Test` 5/5 (run separately, then
  again inside the wider run).
- Wider suite — `worldquery.*`, `HttpApiServerWorldQueryRouteTest`,
  `BoundedWaitTest`, `BoundedHandlerTest` — **126 tests, 0 failures, 0 errors**,
  BUILD SUCCESSFUL 4m41s.
- The new split test is `WorldQueryRun6Test.in_progress_is_the_queued_fine_task_state_not_the_worker_reply_state`
  (`:228`). Note the row body names it
  `expire_is_in_progress_only_for_a_queued_undrained_fine_task`, which is not the
  method name in the diff on disk; the test the builder's mutant killed is the
  `:228` one.
- `openspec validate world-query-coarse-to-fine --strict` valid (no spec change
  in this rev; re-checked to confirm the tree is clean).

## 4. Non-blocking

- **N1 — the row body's test name is not the one in the tree.** Written above;
  the citation that matters is `WorldQueryRun6Test:228`.
- **N2 — `lastQueryInProgress` is now dead on production paths.** The only
  reader left is the `WorldQueryOffThreadTest:166` default assertion. It can be
  removed or kept as an unused public accessor; either is fine.
- **N3 — `expire()`'s javadoc** still says "when the worker was still walking
  with no fine read pending (`cut_off`)" (`QueryEngine.java:207`), which is
  true but no longer mentions the drained-task case; the inline comment at
  `:210-212` is accurate. Cosmetic.

## Verdict

PASS. The B1 finding is fixed and pinned by a test that exercises both sides of
the split; the wider suite is green at the rev. Ship the code with the round-7
spec delta.

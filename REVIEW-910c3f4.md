# RE-REVIEW — 910c3f4 (4b.2: done:true close records plan_close complete)

Verdict: **PASS**

Rev: `910c3f47555e3e4b583f17f861d6f064231ba5e7`
Parent: `ac7f5de` (review `2558b03`, CHANGES NEEDED)
Worktree: `~/minecraft-wt-deepseek/neoforge-ai-player`, HEAD at the rev, clean.

---

## The 2558b03 blocker is closed, and I closed it by driving the method

The blocker was that `_close_result_goal` closed the goal but emitted no
`plan_close`, so a succeeding script trial graded "no plan_close observed"
(`round_trip.py:91/:290`) and the eval extractor booked the plan call
`no_label` (`extract.py:310`).

I re-ran the identical probe that showed `['UNBIND']` / `plan_close count 0`
at `ac7f5de` — real `BotRunner._close_result_goal`, `{"done": true, ...}`,
`log_plan_close` spied — against `910c3f4`:

```
on disk before: ['Scout_current.json', 'archive']   status before: executing
records: ['plan_close', 'UNBIND']
  close status: complete | task: survive the night | ref: 2026-12-10T10:00:00
archive dir: ['Scout_1796897476.json']
current file still there: False
```

All three effects land: one close, status **`complete`** (the existing word —
`plan_close_status` matches complete/failed/cancelled, so no reader breaks),
the task and `plan_ref` carried, the plan archived, and `_current.json`
rotated away so the spec's "Plan archived on completion" scenario is met.

The mutant the commit claims (delete the recording call) I reproduced myself:
records drop to `['UNBIND']`, archive empty, current file left behind — and
against the builder's own suite it reddens exactly 2, `EXIT=1`:

```
FAIL: test_the_plan_is_archived_not_left_current
ERROR: test_done_true_writes_a_complete_plan_close
```

Affected suites at the rev, bounded: `test_agent_script_branch` +
`test_l3_script_path` → **247 tests, OK, rc=0**.

## Reachability and ref identity, which the blocker depended on

- The done path is live: `trigger == "done"` → `slot.clear()` →
  `_close_result_goal` (`agent.py:1328-1342`), deliberately before the
  planner caps, so the close is not rate-limited.
- `_active_goal_id` is set at the run entry (`agent.py:2453`) and survives the
  bind — the bind *releases* `_script_hold`, which is exactly why
  `_active_goal_id` is the surviving record. So the call fires with a live id.
- `created_at` is stable between the bind and the close: the only other plan
  writer in the file is `_shadow_plan_write` (`:2606`), reached only on the
  step-list path (`:1281`, after the bind `return`s, and `:1551`). A script
  goal never enters that path, so the recorded `plan_ref` is the plan the
  planner wrote and `round_trip`'s join resolves.

## Non-blocking

1. **No test pins the call order.** The code correctly records *before*
   `_unbind_planner_script()`, and that order is load-bearing: a `created_at`
   that ever changed on unbind would make the record silently reference a plan
   that no longer exists. None of the 4 new tests asserts the ordering; the
   mutation that would break it (move the call below the unbind) leaves all
   four green. Worth a test that asserts the read happens before the unbind.

2. **The builder's full-suite sentence ("1369 tests, same 30 pre-existing
   failures as parent") — confirmed after the review was written.** My own
   bounded `unittest discover` at the rev: `Ran 1369 tests`,
   `FAILED (failures=29, errors=1)` = 30 red, the same figure. None of the 30
   names the script-close path (`close`, `script_goal`, `record.*complete`,
   `done_true` all miss). The log also carries `RangeError:
   WebAssembly.Memory()` lines from the Node under the 4 GB virtual-memory
   cap — that is the known Node exception, not a test failure; do not read
   those as reds.

## Bookkeeping — accepted

The builder withdrew the `done:false` mutant claim (it described a transient
working-tree edit, not bytes in any commit). That matches what I found at
`ac7f5de` and the withdrawal is in the row. The three non-blocking items from
`2558b03` are all addressed: the comment at `plan_orchestrator.py:385-390` now
names `run_round_trip`'s `task_timeout_s` as the only bound and says a
post-bind death leaves the plan executing on disk; `round_trip.py:80-84` no
longer lists `handed_over`; and the record is written for the real plan.

## Scope

Production change is two files: `agent/agent.py` (+43, the recorder and its
single call site) and `agent/plan_orchestrator.py` (+8/-4, comment only, no
behaviour) plus `agent/testing/round_trip.py` docstring. No grading path,
timeout or threshold touched.

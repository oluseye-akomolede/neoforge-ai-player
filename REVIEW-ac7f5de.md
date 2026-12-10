# CODE REVIEW — ac7f5de (4b: a bind is not completion)

Verdict: **CHANGES NEEDED** — one blocker.

Reviewed rev: `ac7f5de23550a9a3d9448236fb923e1944e54baf` (builder worktree
`~/minecraft-wt-deepseek/neoforge-ai-player`, clean, detached at the rev).
Spec PASS carried from `0053fad` (spec rev `436eb4e`).

---

## What the change gets right

The r8s1 root cause is correctly named and correctly fixed. At the old code
`plan.status = "handed_over"` + `plan_store.archive(plan)` + `on_finalized`
closed the goal at the *bind*, one tick in. Now (`plan_orchestrator.py:387`)
the plan stays `"executing"`, is not archived, and `on_finalized` does not fire,
so `agent.py:1395`'s unbind-on-terminal cannot reach it and the re-tick keeps
the script alive. That is the spec's "A bound script keeps running until it
reports done" and it is the right shape.

The builder's scope finding is confirmed: `plan_orchestrator.py:375-390` was
the only live site. The loop already re-ticks (`:512`) and `_step`'s wait
already declines to unbind. I checked rather than took it.

The reverted line is right. The builder added an unbind on the `done:false`
wait and removed it; removing it is correct — a `done:false` script is still
running and must keep its binding (spec: the bind is necessary and not
sufficient).

Suites at the rev, run bounded: `test_agent_script_branch` +
`test_l3_script_path` → **243 tests, OK, rc=0**. Both builder mutants are
plausible defects; see the mutant note below for the one I could not reproduce
as stated.

---

## BLOCKER — the goal closes, but nothing records it as complete

The commit message (and the new comment at `:394`) say the script's own
`done:true` path "closes the goal **and reports it** (`agent.py:_close_result_goal`),
which is the one place that knows the wait finished." The close happens; the
**report does not**. The only `plan_close` for a script goal is the one this
same commit deleted.

What I drove, and what it produced:

- `_close_result_goal` (`agent.py:1367-1394`) pushes a `goal_done_by_script`
  event, chats to the player, and calls `_unbind_planner_script`. It does **not**
  call `trajectory_log.log_plan_close`, does not set `plan.status = "complete"`,
  and does not fire `on_finalized`.
- I drove the real `BotRunner._close_result_goal` with `{"done": True,
  "text": ...}` and stubbed `log_plan_close`. Records emitted: **`['UNBIND']`**.
  `plan_close` count: **0**.
- The only `log_plan_close` sites in `plan_orchestrator.py` are the old bind
  site (`:372`, now deleted), the decline/truncate synthetic-failure sites
  (`:296`, `:320`, status `failed`), and the step-list paths (`:472`, `:504`,
  `:565`). None of them runs for a script goal closed by `done:true` — the
  step loop is never entered (the script returns before it), and the finalize
  at `:554-565` only runs on the step-list return.

Why it blocks:

- `agent/testing/round_trip.py:91` and `:290` adjudicate the trial on
  `plan_close.status == "complete"`. No `plan_close` → `rt.plan_close is None`
  → `"no plan_close observed for this order's task text"` → `passed False`.
  A script-mode survive_night trial that *succeeds* grades as a failure.
- `agent/output_evals/extract.py:310` → `census.no_label[kind] += 1`; the plan
  call is `no_label`, so the historical plan rate loses it. Note the precedence
  already in play: `extract.py` `plan_close_status` is **complete/failed/
  cancelled only** — adding a third status word would break every reader that
  matches on those three.
- The plan is never archived on the `done:true` path (the spec's "Plan
  archived on completion" scenario, `v15-bot-chat-stop-clarify` spec `:239-242`,
  needs the file moved to `agent_plans/archive/...`). It is left written as
  `_current.json` after the unbind, i.e. a stale "executing" plan file with no
  archive.

The fix shape (one place, both effects): at `_close_result_goal`, write +
archive the plan and `log_plan_close(status="complete", ...)` — status
`complete`, not a new word, so `round_trip.py:91/290` and
`extract.py`'s three-way match both keep working. That also satisfies the
archive scenario. Do **not** simply reinstate the bind-site close; that is
the defect this commit removed.

## Non-blocking

1. **A script goal that gets *no* result sits `"executing"` forever.** The
   comment at `:386` promises the goal ends "when the script reports done or
   the goal's deadline arrives"; the only bound is `task_timeout_s` at
   `run_round_trip.py:796`. If the runner dies after the bind, the plan is
   never closed and the trial fails at its ceiling. Acceptable for now —
   `on_finalized` no longer announces FAILED for a live goal — but the
   comment and the code say different things.

2. **`round_trip.py:82-83`'s docstring** still lists `handed_over` among the
   statuses that "is not a bot that did the task". `handed_over` is no longer
   produced anywhere; a reader comes away with a status that cannot occur.

3. **`plan.status = "executing"`** is a string no other path writes to a
   *status field* (the enum is reached only via the loop guard) — confirm
   `Plan.status` has no validator that treats `"executing"` as terminal.
   I did not find one; flagging so it is checked, not assumed.

---

## Mutant notes (for the builder)

- *"unbinding on done:false reddens 1"* — **could not reproduce as stated**;
  I did not find a reverted line to remove in the reviewed bytes (the diff
  carries only the bind-site deletion). If the mutant lives in the builder's
  working tree rather than in `ac7f5de`, it is not covered by the commit and
  the claim should be re-run against the pushed rev. Not a blocker; a
  bookkeeping correction.
- *"restoring handed_over + archive reddens 2"* — consistent with what I read.

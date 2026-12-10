# Code review — both r7 deltas implemented at a312517

Base `38acb2a` (spec review `b263e35`). Parent `38acb2a`, single-parent.
Row: `qitem-20261210041805-578149ac184ab581`.

Changed files:

    agent/l3_planner.py           +33/-15   (o1 clause, offered_override, spec nit)
    agent/plan_orchestrator.py    +34       (refused-script fallback)
    agent/test_l3_script_path.py  +101/-1   (two new tests, two stale-mock edits)
    openspec/.../bot-task-evals/spec.md  +7/-1  (my footnote nit, now accurate)

**Verdict: CHANGES NEEDED.** One blocker. The o1 half is good and I'm passing
it; the fallback half does not run in the case it was written for.

---

## BLOCKER — the refused-script fallback is unreachable on the real refused path

The new block at `plan_orchestrator.py:429` is placed *after* the bind-refused
failure at `:407`, and that earlier block returns for exactly the plans the
fallback is meant to catch.

The control flow on a real refused bind:

1. `l3_planner.py:1008` sets `plan.script = script` when the script call
   returns one — so a `wants_script` plan that got a script built carries it.
2. `agent.py:2553` `on_script` returns `False` on a refused bind, and nothing
   clears `plan.script` — `_bind_planner_script` never touches it.
3. Back in the orchestrator, `planner_script = getattr(plan, "script", None)`
   (`:353`) is therefore **truthy**.
4. `:407 if planner_script and not plan.subtasks:` fires, sets
   `status="failed"`, records `script_bind_refused`, and **returns**.
5. The new fallback at `:429` is never reached.

I drove the real `execute_task` to confirm rather than reason it out. Same
fixture, one difference — whether the plan carries a script:

| plan.script | call_plan calls | overrides | status | fallback meta |
|---|---|---|---|---|
| **set** (real refused bind) | **1** | `[None]` | **failed** | **None** |
| absent (test fixture) | 2 | `[None, False]` | complete | True |

The log line on the first run is the existing failure, verbatim:

    [Scout] script bind refused with no steps to run; failing the goal rather than reporting it complete

So on the survive_night path — a plan that wrote a script, had the bind
refused, and carries no steps — the goal still fails exactly as it did before
this change. The 5/5 bad_plan this was written to fix would be 5/5 again.

**Why the test passes anyway.** `test_a_refused_script_falls_back_to_a_step_plan`
builds its empty plan with `subtasks=[]` and **no `script` attribute**, so
`planner_script` is None, `:407` does not fire, and the fallback is reachable.
The fixture does not model a refused bind — it models a plan that never asked
for a script at all, which is a different branch. The suite is green with the
defect live: `test_l3_script_path` 113 OK rc=0, and the builder's combined 387
OK rc=0 reproduces.

**What fixes it.** The fallback has to be reachable *instead of* the `:407`
return, not after it. Either move the re-plan inside that branch (try the step
plan before declaring failure, and fall through to failed only if it yields
nothing), or gate the new block to also catch `planner_script and not
plan.subtasks` and lift the early return. The test then has to build the plan the
way production does — **with `plan.script` set** — or it will keep passing on a
fixture that cannot reach the bug.

This is the same shape as the earlier misread: the test asserts a behaviour that
the described fixture does not exercise. I'd rather name it plainly than let a
green suite carry it.

## o1 clause — correct and pinned

`l3_planner.py:712` drops "when the action it carries is bounded" and the
paragraph now says an "all of X around here" order is a finite extent the bot
picks. That is what the delta asked for and it removes the contradiction with
the subject-determinacy rule above it.

- The test `test_the_place_clause_is_not_gated_on_a_bounded_action` normalises
  whitespace before the substring check, so a line-wrapped reintroduction
  cannot survive on a raw-substring accident.
- A companion test, `test_the_prompt_keeps_the_no_referent_ask_a_clarify`,
  guards the other direction — "go get some stuff" must still clarify, so the
  narrowing does not turn a genuinely unanswerable ask into a fabricated plan.
- **Mutant verified.** Re-inserting "when the action it carries is bounded"
  turns `test_l3_script_path` to `FAILED (failures=1)`, rc=1. Restored clean.

`offered_override` also checks out: `call_plan:871` applies it after
`script_mode`, the prompt renders with the overridden value, and the second-call
gate at `:997 if not offered: return plan` honours it — so no script call is
made on the re-plan. The comment's claim is true.

## Spec nit from my earlier review — fixed

The softened quote I flagged is now accurate prose ("the branch that tests a
non-blank `SCRIPT_RUNNER_URL` (it strips a blank one) and calls
`runner_token()`"), no longer a parenthesised almost-quotation. Both changes
validate `--strict`.

## Scope

The two stale-mock edits the builder disclosed are legitimate and in scope: the
shared `_run` helper's `call_exec` returned `[{"kind": "IDLE"}]`, and IDLE-only
now completes as "no work of its own" without dispatching, so the assertion
`dispatched` was failing for a reason unrelated to these deltas. Replacing it
with a real MINE directive restores the test's original intent. Keep them.

## Test tallies at a312517

| suite | result |
|---|---|
| `test_l3_script_path` | 113 OK, rc=0 |
| builder's 8-suite combined | 387 OK, rc=0 |
| o1 wording mutant | FAILED (failures=1), rc=1 — bites |
| refused-bind driven with `plan.script` set | fallback dead, goal fails |

Green is not the verdict here: the fallback's own scenario fails when driven
with the plan shape production builds.

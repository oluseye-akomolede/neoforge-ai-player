# Review — d2a94f5 "agent: an IDLE in flight does not take the pass from its script"

Row: qitem-20261210105228-90af689efe421602 · task 4c · base 92135a3 (spec) ·
spec: `openspec/changes/survive-night-reachable`,
requirement "An IDLE order in flight does not take the pass from its script".

**VERDICT: PASS**, with two non-blocking notes.

## What the rev does

`agent/agent.py`, 17/4, one predicate:
`_directive_in_progress()` now delegates to
`_directive_type_in_progress(st) not in (None, _IDLE_TYPE)`, with
`_IDLE_TYPE = "IDLE"`. An ACTIVE IDLE no longer owns the pass; every other
ACTIVE type still does.

## The blocker candidate, and why it is not one

The claim is an ordering fix, so I checked the ordering on the bytes rather
than taking the message's word. In `_run_script_tick`:

- `agent.py:4285` `if self._directive_in_progress(st):` — the branch that
  yields under the 9000 default;
- `agent.py:4322` `if _reported_a_wait(getattr(st, "last_result", None)):` —
  the reported-wait branch, **below** it.

So making IDLE not-in-progress is what lets an r9s1 tick reach the wait
branch. That is the stated mechanism, and it is where the diff puts it.

### Driven, not read

Replayed the r9s1 tick shape (ACTIVE `IDLE`, `last_result` =
`{done:false, reason:"night still active; holding position"}`) through the
real `_run_script_tick`, with `_script_active_run` parked one tick below the
bound:

| code | `_directive_in_progress` | `_script_active_run` after | yields |
|---|---|---|---|
| d2a94f5 | **False** | held (no accrual) | 0 |
| old predicate (mutant) | True | 9000 | **1** |

The mutant column was confirmed with `_yield_script_to_planner` wrapped in a
Mock: `yield_calls = 1`, `orchestrator_calls = 1`. So the test's
`call_count == 0` assertion is a real check and not a vacuous one — it can
see the yield it forbids.

### The wire value is the one the code compares

This rests on the type string arriving upper-case from the mod. Traced end to
end:

- `brain/DirectiveType.java:22` declares `IDLE`;
- `brain/Directive.java:62` emits `type.name()` — upper-case by construction;
- `snapshot.py:140` passes the whole `get_directive` body through as
  `state["task"]`;
- `script_tick.py:1280` stores it as `last_task`;
- `_directive_type_in_progress` reads `directive.get("type")`.

`brain/behavior/IdleBehavior.java:18-19` returns `BehaviorResult.RUNNING`
unconditionally, so an IDLE stays ACTIVE forever — which is exactly why it
held the pass for 400 passes, and why excluding it is the right shape rather
than a timer.

### Scope is genuinely one branch

`_directive_in_progress` has exactly one non-test caller, `agent.py:4285`,
inside `_run_script_tick`, which only runs for a script-bound goal. A
planner-driven IDLE never consults it, so nothing outside the script path
changes.

## The four spec scenarios

1. **Evaluated while only an IDLE is in flight (r9s1)** — driven above; the
   script is re-evaluated and the wait is read. Met.
2. **A real work directive still blocks** — `test_a_real_work_directive_still_blocks_the_script`
   asserts `_script_active_run` 4000 → 4001 under an ACTIVE `GOTO`. Met.
3. **done:true after an IDLE closes complete** — driven on a real
   `ResultSlot`: the tick stores the result (`trigger = done`, pending goal
   `g-1` = current goal), and with no plan in progress `_maybe_plan_on_result`
   calls `_close_result_goal('g-1', …)` exactly once. That is the 910c3f4 path
   (records `plan_close` `complete` + archives), intact here. Met.
4. **A script that keeps dispatching IDLE is still bounded** — `IDLE` is
   absent from `SCRIPT_DIRECTIVE_MAX_BY_TYPE` and `_directive_max_ticks("IDLE")`
   still returns `SCRIPT_DIRECTIVE_MAX_TICKS` = 9000; no timer was added or
   lowered. The goal's own per-task deadline (not this bound) is what ends it.
   Met by construction, and pinned by
   `test_a_repeated_idle_is_bounded_by_the_goal_deadline_not_a_new_timer`.

## Mutants

Both reproduced on the pushed bytes, `rc` captured unpiped:

- IDLE counts as work again (`is not None`) → `FAILED (failures=2)`, rc=1,
  naming `test_an_active_idle_is_not_a_directive_in_progress` and
  `test_the_r9s1_shape_does_not_hold_the_goal_for_9000_ticks`.
- nothing counts as work (`return False`) → `FAILED (failures=2)`, rc=1.

Note on method: my first mutant-2 attempt silently did not apply (the file
still held mutant 1's line, and the apply asserted), so its "2 red" was
mutant 1 again. I restored from a saved copy, verified the target line was
back to one occurrence, re-applied, and re-ran. Both figures above are from
that second, verified application. `agent/agent.py` was restored and
`git status --porcelain agent/agent.py` is empty.

## Tests run

- `test_agent_script_branch.IdleInFlightDoesNotTakeThePassTest`: 4 tests, OK.
- `test_agent_script_branch` (whole module): **139 tests, OK**, rc=0.
- Full agent suite at the rev: **Ran 1374 tests, `FAILED (failures=29,
  errors=1)`** = the builder's 30, rc=1.
- Full agent suite at parent 92135a3: **Ran 1370 tests, `FAILED (failures=29,
  errors=1)`** — the same 30, rc=1. The rev adds exactly the 4 new tests and
  no red.

### The 30 reds are pre-existing — checked, not taken on trust

The builder says "identical failure names at parent 92135a3, diffed both ways,
both empty". I reproduced that rather than accepting it, and the first attempt
was invalid: I checked the parent out in `/tmp`, where
`test_scout_script._runner_root()` (`test_scout_script.py:82-101`) cannot see
the sibling `agent-script-runner` checkout, so its `NoSilentSkipTest` guard
went red there for a reason that has nothing to do with the rev. That showed a
30-vs-29 difference and nearly became a false finding.

Re-checked with the parent worktree placed as a sibling of
`minecraft-wt-deepseek/agent-script-runner`, i.e. where the lookup works:

| tree | result |
|---|---|
| parent 92135a3, `test_scout_script` | 27 tests, 29 failures |
| rev d2a94f5, `test_scout_script` | 27 tests, 29 failures |
| diff of red names | **IDENTICAL** (empty both ways) |

So the module's red set is exactly the parent's. None of the 30 in the full
suite names `_run_script_tick`, `IdleInFlightDoesNotTakeThePassTest`, or
`_directive_in_progress`. The four "idle"-naming reds are all in
`test_scout_script` and red at the parent too.

## Non-blocking notes

1. **Scenario 1's last clause is a meta-requirement** — "a test asserting the
   r9s1 log shape … reddens on today's code". The test reddens on *yesterday's*
   code (the mutant above), which is the useful property; it cannot redden on
   the code that ships with it. Read as written it can never be satisfied.
   Worth a wording fix in a later spec pass so a future reader does not try to
   make it literal.

2. **`_IDLE_TYPE` is defined 4,500 lines above its one use** (`agent.py:193`
   vs `:4750`), in a constant block about tick bounds. It is not a bound. The
   docstring above it is good and explains why IDLE is absent from the table;
   consider moving the constant beside `_directive_type_in_progress` in a
   later tidy. Not worth a revision of its own.

## What this does not prove

No real trial has run. Whether `survive_night` now reaches dawn is unproven
until a pod runs the lead's build — the builder says so and I agree. r9s1's
own log (`/tmp/eval-trial-logs/r9s1-survive_night/agent.log`) confirms the
symptom: `:146` the `done:false`, `:151` `dispatch: IDLE seq=4`, then exactly
400 `Standing by` lines and the 845.5 s timeout. Grading is unchanged.

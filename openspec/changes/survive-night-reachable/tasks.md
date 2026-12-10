# Tasks

## 1. Spec first
- [x] 1.1 Proposal + delta for `bot-task-evals` (ADDED dusk start and night-sized window; MODIFIED the zero-subtask plan rule).
- [x] 1.2 `openspec validate survive-night-reachable --strict` passes. Note: `bot-task-evals` has no live spec yet (it is a pending capability), so every requirement is ADDED; the validator rejects MODIFIED here and archive would refuse it.

## 2. Harness: the trial starts at dusk
- [ ] 2.1 In the `survive_night` arena setup, set the world clock to `DUSK_TICK` (13000) before `start_daytime` is captured. Use the same RCON path as other world setup; do not invent a second mechanism.
- [ ] 2.2 Read `start_daytime`, then read it back and require `DUSK_TICK`. A readback that is not dusk is a failed setup naming the value read, not a dusk start.
- [ ] 2.3 Leave `survive_night_ok` untouched. A test asserts it still fails a short night and still fails any death.

## 3. Harness: the wait window is the night plus a margin
- [ ] 3.1 Add a per-task close wait: `survive_night` gets `_SURVIVE_NIGHT_WAIT_S`, every other task keeps its current window. Compute it as `(24000 - DUSK_TICK + DAWN_TICK) / measured_tps + margin`, importing `DUSK_TICK`/`DAWN_TICK` from `agent/testing/world_checks.py` rather than repeating 13000/1000/12000 as literals. At the vanilla 20 ticks/s that is 600 s plus a margin, but the constant is written from the formula so it moves with the bounds.
- [ ] 3.2 Measure the server's real tick rate in-trial before the constant is relied on: record the wall-clock seconds for the clock to advance a known tick count, compute tps, and write that measured value beside the constant with the date. If it differs from 20, the window is recomputed from the measurement.
- [ ] 3.3 A test asserts the window is strictly greater than the derived night at the measured tps and that no other task's window changed.

## 3b. Harness: the survival deadline is sized at creation from a tps floor
- [x] 3b.1 Size `task_timeout_s` BEFORE the pod is created, from a worst-case tps FLOOR. Add `TICKS_PER_SECOND_FLOOR` and `survive_night_task_timeout_s(tps) = 2 * survive_night_wait_s(tps)` in `eval_world.py`; `run_round_trip.py` passes `max(plan_timeout, close_timeout, survive_night_task_timeout_s())` to `create_eval_world`. The pod is created ONCE for the run and its `activeDeadlineSeconds` is baked at creation, so mutating `task_timeout_s` afterwards cannot raise the running pod (10-41Z: pod 2400, report claimed 3600). The floor bounds how slow a server may be; a faster measured rate only needs less. Every other task keeps what the harness computes today: `max(plan_timeout, close_timeout)` = 900 (`run_round_trip.py:317-318`; the create call is `:413-415`, 10-49Z line drift) and the 1800 dataclass default. NOT 618 — that figure is a comment at `plan_orchestrator.py:846`, not a constant; an earlier draft of this task cited it and was wrong.
- [x] 3b.2 Record the deadline ACTUALLY baked into the pod (`pod_deadline_baked_s`, captured at submit in `patch_pod`), never a recomputed property, and at trial time compare the night at the MEASURED rate against it, failing `setup_failed` loudly if the night outgrows it (server slower than the floor). The demand MUST be computed the same way the pod is sized (`night_deadline_needed_s(tps) = EVAL_BOOT_MARGIN_S + 2 * survive_night_task_timeout_s(tps)`, i.e. `boot + 4*wait`), NOT the single-night `boot + 2*wait`, which refused 2-3.9 tps servers the pod could survive (10-54Z note 2); a test pins the crossover to the named floor. A test asserts BOTH halves: the creation-time `task_timeout_s` covers the night at the floor AND no other task gained anything — asserted against the 900/1800 the code reads, so the test reddens if either default moves. Further tests: the baked value is captured at submit (not just at construction) and does not follow a later `task_timeout_s` change.
- [ ] 3b.3 Confirm on a real trial that the runner no longer kills `survive_night` before dawn; a close wait longer than the deadline is not a fix, and a report that claims a raise the pod did not get is not a fix either.

## 4. Agent: a zero-subtask plan never closes complete
- [ ] 4.1 In `l3_planner`/`plan_orchestrator`: when the plan has no subtasks and no usable script was bound, do not close complete. Replan if a replan is available, else fail the plan with a reason.
- [ ] 4.2 A bound script drives the goal, but the bind alone is NOT completion: the plan does not close `complete` until the script reports `done: true`. (Narrowed 12-10 after r8s1: the earlier wording said a bound script "may complete", which read the bind as finished work.)
- [ ] 4.3 Tests: (a) `wants_script` + empty subtasks + no script does not close complete; (b) the same with a bound script does not close complete on the bind, and does on `done: true`; (c) a normal step-list plan is unaffected. Each reddens on its named mutant.

## 4b. Agent: a bound script keeps running until it reports done
- [ ] 4b.1 The tick loop re-enters a bound planner script on every pass while its goal is unfinished, regardless of what the previous pass returned; a held script (`_script_hold`) is not re-entered.
- [ ] 4b.2 A goal whose script reported `done: false` is not finalized at the bind: it closes on `done: true`, or fails when the existing per-task deadline arrives. No timeout added or raised.
- [ ] 4b.3 Tests, each reddening on a named mutant: (a) a `done: false` script is evaluated again on the next pass and its goal stays open; (b) the r8s1 shape — one tick, then a `handed_over` close — fails; (c) a script that never reports done closes as a failure at the existing deadline, naming that; (d) a held script is not dispatched twice. The r8s1 log (`/tmp/eval-trial-logs/r8s1-survive_night/agent.log:201-213`) is the failing shape (b) must reproduce.

## 4c. Agent: a script's IDLE is sent but not waited on
- [x] 4c.1 A script-dispatched `IDLE` is still sent to the mod, so the bot really stands idle, but the dispatch returns once the directive is accepted instead of polling it to completion. A directive that is real work is still sent and polled exactly as today. Do not touch `SCRIPT_DIRECTIVE_MAX_BY_TYPE` or `SCRIPT_DIRECTIVE_MAX_TICKS`.
- [x] 4c.2 An `IDLE` is not re-sent while one is already active. A later non-`IDLE` directive replaces it and is polled normally; an `IDLE` is not sent again until that work directive settles.
- [x] 4c.3 A script that asks to idle and reports `done: false` forever is bounded only by the existing per-task deadline; no `IDLE`-specific timer is added or lowered.
- [x] 4c.4 Tests, each reddening on a named mutant: (a) the r10s1 shape — one `IDLE` dispatch line and exactly one result line beginning `SENT`, never `COMPLETED` — reddens both if the `IDLE` is routed back through `_poll_directive` and if the result word is restored to `COMPLETED`; (b) a second consecutive idle sends no second `IDLE`; (c) a work directive after an idle replaces it and is polled; (d) a real work directive in flight still keeps the script from taking the pass; (e) `done: true` on a pass after an `IDLE` closes the goal `complete` with a recorded `plan_close` and archived plan. The r10s1 log (`/tmp/eval-trial-logs/r10s1-survive_night/agent.log:168-170`) is the failing shape (a) must reproduce.

## 5. Close out
- [ ] 5.1 Run the affected suites locally, bounded (`nice -n 19`, `ulimit -v 4194304`), and record the counts.
- [x] 5.2 Reviewer PASS against this spec at 850ca1b (review 72fd0aa).
- [ ] 5.3 Run `survive_night` x5 on the reviewer-passed rev and report per trial on row `qitem-20261209045052-f82d8ac1ae898038`.

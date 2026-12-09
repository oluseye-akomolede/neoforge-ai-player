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

## 3b. Harness: the survival deadline is bounded per task
- [ ] 3b.1 Raise `task_timeout_s` for `survive_night` only, to at least `window + close_margin`, as a per-task override on the field at `eval_world.py:228`. Every other task keeps what the harness computes today: `max(plan_timeout, close_timeout)` = 900 (`run_round_trip.py:317-318`, `:409`) and the 1800 dataclass default. NOT 618 — that figure is a comment at `plan_orchestrator.py:846`, not a constant; an earlier draft of this task cited it and was wrong.
- [ ] 3b.2 A test asserts BOTH halves: `survive_night`'s `task_timeout_s` is at least the derived bound, AND no other task's gained anything — asserted against the 900/1800 the code reads, so the test reddens if either default moves. A test checking only `survive_night` is not sufficient.
- [ ] 3b.3 Confirm on a real trial that the runner no longer kills `survive_night` before dawn; a close wait longer than the deadline is not a fix.

## 4. Agent: a zero-subtask plan never closes complete
- [ ] 4.1 In `l3_planner`/`plan_orchestrator`: when the plan has no subtasks and no usable script was bound, do not close complete. Replan if a replan is available, else fail the plan with a reason.
- [ ] 4.2 Keep the one legitimate zero-subtask case: a script that was produced and bound drives the goal and may complete.
- [ ] 4.3 Tests: (a) `wants_script` + empty subtasks + no script does not close complete; (b) the same with a bound script does; (c) a normal step-list plan is unaffected. Each reddens on its named mutant.

## 5. Close out
- [ ] 5.1 Run the affected suites locally, bounded (`nice -n 19`, `ulimit -v 4194304`), and record the counts.
- [x] 5.2 Reviewer PASS against this spec at 850ca1b (review 72fd0aa).
- [ ] 5.3 Run `survive_night` x5 on the reviewer-passed rev and report per trial on row `qitem-20261209045052-f82d8ac1ae898038`.

# Tasks

## 1. Spec first
- [x] 1.1 Proposal + delta for `bot-task-evals` (ADDED dusk start and night-sized window; MODIFIED the zero-subtask plan rule).
- [x] 1.2 `openspec validate survive-night-reachable --strict` passes. Note: `bot-task-evals` has no live spec yet (it is a pending capability), so every requirement is ADDED; the validator rejects MODIFIED here and archive would refuse it.

## 2. Harness: the trial starts at dusk
- [ ] 2.1 In the `survive_night` arena setup, set the world clock to `DUSK_TICK` (13000) before `start_daytime` is captured. Use the same RCON path as other world setup; do not invent a second mechanism.
- [ ] 2.2 Read `start_daytime`, then read it back and require `DUSK_TICK`. A readback that is not dusk is a failed setup naming the value read, not a dusk start.
- [ ] 2.3 Leave `survive_night_ok` untouched. A test asserts it still fails a short night and still fails any death.

## 3. Harness: the wait window is the night plus a margin
- [ ] 3.1 Add a per-task close wait: `survive_night` gets `_SURVIVE_NIGHT_WAIT_S`, every other task keeps its current window. Derivation beside the constant: 24000 − 13000 + 1000 = 12000 ticks; at 20 ticks/s = 600 s; plus a stated margin.
- [ ] 3.2 Verify the 20 ticks/s assumption against the running server before relying on it: measure how many wall-clock seconds advance the clock 12000 ticks. Record the measurement; if it differs, recompute the constant from it.
- [ ] 3.3 A test asserts the window is strictly greater than the 600 s night and that no other task's window changed.

## 4. Agent: a zero-subtask plan never closes complete
- [ ] 4.1 In `l3_planner`/`plan_orchestrator`: when the plan has no subtasks and no usable script was bound, do not close complete. Replan if a replan is available, else fail the plan with a reason.
- [ ] 4.2 Keep the one legitimate zero-subtask case: a script that was produced and bound drives the goal and may complete.
- [ ] 4.3 Tests: (a) `wants_script` + empty subtasks + no script does not close complete; (b) the same with a bound script does; (c) a normal step-list plan is unaffected. Each reddens on its named mutant.

## 5. Close out
- [ ] 5.1 Run the affected suites locally, bounded (`nice -n 19`, `ulimit -v 4194304`), and record the counts.
- [ ] 5.2 Reviewer PASS against this spec.
- [ ] 5.3 Run `survive_night` x5 on the reviewer-passed rev and report per trial on row `qitem-20261209045052-f82d8ac1ae898038`.

# Make survive_night reachable, and stop a zero-subtask plan closing as success

## Why

`survive_night` fails 5/5 in every eval round, and it cannot pass as built. Two
independent defects, both proven from the r5 trial logs and the code:

1. **The trial never spans a night, so the grader rejects it by construction.**
   `world_checks.survive_night_ok` (`world_checks.py:338`) returns False when
   `start_daytime < DUSK_TICK` (13000): "a trial that did not span night cannot
   have survived one". Nothing in the harness sets the world clock before the
   start mark is read (`eval_world.py:1784 read_daytime`, `:2015` for the end).
   All five r5 trials started at daytime 0/1/2/1000 — plain morning — so every
   trial was failed on the start-time check alone, whatever the bot did. A
   vanilla day is 24000 ticks = 20 real minutes, so a night is about 13000 ticks
   ≈ 10.8 minutes, which is longer than the 618 s the close wait allows anyway.

2. **The planner answers this goal with a zero-subtask script plan, and L2
   closes it as success.** In 4 of 5 r5 trials the plan call returned
   `{"wants_script": true, "subtasks": []}` — `eval_count=24` in all four, i.e.
   the same reply every time — and the script call then produced nothing.
   `l3_planner.py:961` accepts an empty step list as "the script is the work",
   and `:978` only stores the script `if script:`, so an empty script still
   leaves `subtasks == []`. `plan_orchestrator.py:337` logs
   `plan written with 0 subtasks`, the plan has nothing to run, and it closes
   `complete`. A plan that does nothing must not be a success.

## What Changes

- **Harness: set the clock to dusk before the start mark.** The arena setup for
  this task runs `time set 13000` (as `DUSK_TICK`) before `start_daytime` is
  captured, through the same verified RCON path other world setup uses. This
  changes only where the trial starts, not what it must achieve.
- **Harness: give this task its own night-sized wait window.** The close wait
  for `survive_night` is sized from the night length plus a margin, per task, so
  the trial can actually run dusk → dawn. This is not a general timeout raise;
  every other task keeps its current window.
- **`survive_night_ok` is NOT changed.** It still requires the wrap past dawn
  (`end_daytime < DAWN_TICK`) with zero deaths. The fix makes the task
  *reachable*; it does not loosen what counts as success.
- **Agent: a zero-subtask plan is never success.** When the plan call produces
  no subtasks and the script call produces no usable script, L2 does not close
  the plan `complete`. It takes the existing honest path for a plan that cannot
  do its work — replan if a replan is available, otherwise fail the plan. It
  never logs `plan written with 0 subtasks` and then closes complete.

## Impact

- Affected spec: `bot-task-evals` (ADDED "A survival trial starts at dusk and
  is given the night to survive"; MODIFIED the zero-step plan rule).
- Affected code: `agent/testing/eval_world.py` (arena setup / daytime capture),
  `agent/testing/round_trip.py` (per-task close wait), `agent/testing/task_suite.py`
  (the task's wait window), `agent/l3_planner.py` + `agent/plan_orchestrator.py`
  (zero-subtask plan).
- Tests: dusk is set before the start mark; the window is sized from the
  constant; a zero-subtask plan does not close complete and the suite reddens on
  a mutant that restores the silent close.

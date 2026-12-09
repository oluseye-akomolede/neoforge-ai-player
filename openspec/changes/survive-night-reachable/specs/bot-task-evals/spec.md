# Delta for bot-task-evals

## ADDED Requirements

### Requirement: A survival trial starts at dusk and is given the night to survive

The `survive_night` task MUST be reachable: a trial MUST begin with the world
clock at dusk, and it MUST be given long enough to wait out the night, so that a
bot that does survive is able to pass and one that does not still fails.

`world_checks.survive_night_ok` rejects any trial whose `start_daytime` is below
`DUSK_TICK`, so a trial that starts in the morning is failed before the bot acts.
Setting the clock to dusk before the start mark is therefore part of setting up
the task, not part of grading it.

The arena setup for this task MUST set the world clock to `DUSK_TICK` and read
`start_daytime` back through the same daytime reader used for the end mark, so
the start value is the clock the trial actually began on and not an assumed one.
A setup whose readback is not `DUSK_TICK` MUST be reported as a failed setup, not
treated as a dusk start.

`survive_night_ok` MUST NOT change. A pass still requires the clock to wrap past
dawn (`0 <= end_daytime < DAWN_TICK`) with zero deaths (and, when read, health
above zero at dawn). This requirement makes success attainable; it does not lower
the bar for it.

#### The wait window is sized from the night, not raised generally

The trial's close wait for this task MUST be sized to the night it has to span
plus a margin, and it MUST be derived from the world's night length rather than
chosen by feel. The derivation, recorded so it can be re-checked:

- A pass needs the clock to travel from `DUSK_TICK` to a value below
  `DAWN_TICK`. Both bounds are read from the grader's own constants
  (`world_checks.py`: `DUSK_TICK = 13000`, `DAWN_TICK = 1000`); the
  implementation MUST reference those constants rather than repeat a literal,
  so a change to either moves this window with it.
- The night length in ticks is therefore
  `24000 - DUSK_TICK + DAWN_TICK` = **12000 ticks**.
- The window in real seconds is `night_ticks / measured_tps + margin`, where
  `measured_tps` is observed on the running server during the trial (task 3.2),
  NOT assumed. At the vanilla 20 ticks per second that is 600 s; if the server
  runs slower, the window follows the measurement and grows with it.
- A bot that stands still still spans that clock; a bot that fights mobs adds no
  game time, but the agent's own polling and the plan's close handshake do. The
  margin MUST therefore be positive and MUST be stated in the code beside the
  constant, together with the measured tps it was computed from.

### Requirement: The survival deadline is bounded, per task, and provable

The harness's trial deadline MUST be raised for `survive_night` and it MUST be
raised only for `survive_night`. A general raise would hide stalls in tasks that
have nothing to do with the night, so the change is expressed as a per-task
override, not a constant bump.

The knob is `task_timeout_s` on `EvalWorld` (`agent/testing/eval_world.py:228`,
dataclass default 1800), which `create_eval_world` accepts per run
(`eval_world.py:536`) and which the pod's `activeDeadlineSeconds` is computed
from as `EVAL_BOOT_MARGIN_S + 2 * task_timeout_s` (`eval_world.py:263`, with
`EVAL_BOOT_MARGIN_S = 600` at `eval_world.py:68`). `run_round_trip.py:409`
currently sets it to `max(args.plan_timeout, args.close_timeout)` from two
defaults of 900 each (`run_round_trip.py:317-318`), i.e. 900 today. These are
the numbers the override MUST be expressed against. There is no 618 s constant
in the harness; the only "~618 s" in the tree is a comment at
`agent/plan_orchestrator.py:846` narrating a timeout one run happened to hit,
and it MUST NOT be used as a configured value.

The `survive_night` deadline MUST be at least the night window above plus the
close margin: a night-sized close wait is useless if the runner kills the trial
before the night has elapsed. The bound is derived, not chosen:
`task_timeout_s(survive_night) >= window + close_margin`, with `window` computed
as above. Every other task MUST keep the value the harness computes for it today
(`max(plan_timeout, close_timeout)` = 900, and the dataclass default 1800 where
that default is what is read).

The override MUST be provable from a test: a test MUST assert that no task other
than `survive_night` gained a deadline, and that the `survive_night` deadline is
at least the derived bound. A test that only checks `survive_night`'s own value
does not establish the per-task bound and is not sufficient. The "every other
task" half MUST be asserted against the 900 / 1800 values the code actually
reads, at the lines above, so that the test reddens if either default moves —
not against a literal that nothing else in the tree depends on.

#### Scenario: A survival trial begins at dusk
- GIVEN the `survive_night` task is about to start
- WHEN the arena is prepared and the start mark is captured
- THEN the world clock has been set to `DUSK_TICK`
- AND the captured `start_daytime` reads `DUSK_TICK`, not morning
- AND a bot that reaches dawn without dying can pass the task

#### Scenario: A setup that did not reach dusk is not treated as dusk
- GIVEN the clock was set but the readback is not `DUSK_TICK`
- WHEN the start mark is captured
- THEN the setup is reported failed, naming the value read
- AND the trial is not scored as a legitimate survival attempt

#### Scenario: The window is the night plus a margin, for this task only
- GIVEN the close wait and the trial deadline for `survive_night`
- WHEN they are computed
- THEN both are derived from `24000 - DUSK_TICK + DAWN_TICK` and the tps
  measured on the server, not from a literal or a vanilla guess
- AND the window carries a positive, stated margin
- AND `task_timeout_s` for `survive_night` is at least the window plus that margin
- AND every other task's `task_timeout_s` is unchanged, asserted against the
  900 that `run_round_trip.py:409` computes and the 1800 dataclass default at
  `eval_world.py:228`

#### Scenario: A slower server lengthens the window
- GIVEN the measured tps is below 20
- WHEN the window is computed
- THEN it is larger than 600 s, following the measurement
- AND it is not silently clamped to the vanilla figure

#### Scenario: Surviving the night still requires reaching dawn
- GIVEN a trial that started at dusk and whose bot never died
- WHEN the clock is short of dawn at the end mark
- THEN `survive_night_ok` still fails, as it does today
- AND the larger window did not turn a partial night into a pass

### Requirement: A plan with no steps does not close as success

A plan that has no subtasks and no usable script MUST NOT be closed `complete`.
It has no work to run, so reporting success is a false result regardless of the
task.

When the plan call returns `wants_script: true` with an empty step list, the
script call is the plan's only work. If that call yields no usable script (none
returned, a truncated reply, or a reply that is not a bindable program), the plan
still has zero subtasks. L2 MUST then take the honest path already used for a
plan that cannot do its work: replan if a replan is available for the goal, and
otherwise fail the plan with a reason. It MUST NOT log `plan written with 0
subtasks` and then close the plan `complete`.

A zero-subtask plan MAY still close `complete` in one case and only this one: a
script was produced and was bound, in which case the script is the work and the
step list was never the thing that ran.

#### Scenario: A script plan that produced no script fails honestly
- GIVEN the plan call returns `wants_script: true` and `subtasks: []`
- AND the script call returns no usable script
- WHEN L2 handles the plan
- THEN the plan is not closed `complete`
- AND it is replanned if a replan is available, otherwise failed with a reason
- AND the log does not read `plan written with 0 subtasks` followed by a
  complete close

#### Scenario: A script plan that was bound may complete
- GIVEN the plan call returns `wants_script: true` and `subtasks: []`
- AND the script call returns a bindable program that is accepted
- WHEN L2 handles the plan
- THEN the script drives the goal and the plan may close `complete`
- AND this is the only zero-subtask shape that may

#### Scenario: A step-list plan is unaffected
- GIVEN a plan call whose reply carries one or more subtasks and no script
- WHEN L2 handles the plan
- THEN it runs those steps exactly as it does today
- AND the zero-subtask rule does not apply

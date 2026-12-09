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

- A pass needs the clock to travel from `DUSK_TICK` (13000) through the midnight
  wrap to a value below `DAWN_TICK` (1000): 24000 − 13000 + 1000 = **12000
  ticks**.
- At the vanilla rate of 20 ticks per real second that is **600 s** of wall
  clock for the night alone.
- A bot that stands still still spans that clock; a bot that fights mobs adds no
  game time, but the agent's own polling and the plan's close handshake do. The
  window MUST therefore exceed 600 s, and the margin MUST be stated in the code
  beside the constant.

This window MUST apply to `survive_night` only. Other tasks MUST keep their
current close window: a general timeout raise would hide stalls in tasks that
have nothing to do with the night.

The derivation assumes the server runs the vanilla daylight cycle at 20 ticks
per second. The implementation MUST verify that assumption against the running
server (the clock advances 12000 ticks in ~600 s of wall clock) before the window
is relied on; if the server's rate differs, the constant is recomputed from the
measured rate rather than adjusted by guesswork.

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
- GIVEN the close wait for `survive_night`
- WHEN the window is computed
- THEN it is at least the 600 s the night takes at 20 ticks per second, plus a
  stated margin
- AND every other task's close window is unchanged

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

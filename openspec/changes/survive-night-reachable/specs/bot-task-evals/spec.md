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

### Requirement: The survival deadline is sized at creation from a tps floor, and provable

The harness's trial deadline MUST cover a full `survive_night` night, and it MUST
do so without hiding a stall in a task that has nothing to do with the night.

The pod is created ONCE for the whole run (`create_eval_world`), and its
`activeDeadlineSeconds` is written into the pod spec at creation
(`agent/testing/eval_world.py`, `pod["spec"]["activeDeadlineSeconds"] =
world.pod_deadline_s`) as `EVAL_BOOT_MARGIN_S + 2 * task_timeout_s`
(`EVAL_BOOT_MARGIN_S = 600` at `eval_world.py:68`; the `pod_deadline_s`
property). The API server then enforces exactly that value. A deadline therefore
CANNOT be raised after the pod exists: mutating `world.task_timeout_s` once
`create_eval_world` has returned moves the Python property while the running pod
keeps the value it was created with, and a report that quotes the recomputed
property then claims a raise that never reached the pod (shown at 10-41Z, at
10 tps: pod created with 2400, report claimed 3600). So the deadline MUST be
sized BEFORE the pod is created, and MUST NOT be sized from a measurement that
does not exist yet.

Because the real tick rate can only be measured once the pod is running, the
creation-time deadline MUST be sized from a worst-case tick-rate FLOOR —
`TICKS_PER_SECOND_FLOOR`, the slowest rate the harness will run `survive_night`
at. `survive_night_task_timeout_s(tps)` returns `2 * survive_night_wait_s(tps)`
(the night may run in the plan phase and again in the close wait, the same 2x as
`pod_deadline_s`), and `run_round_trip.py` passes
`max(plan_timeout, close_timeout, survive_night_task_timeout_s())` to
`create_eval_world`, so the baked `activeDeadlineSeconds` already covers the
night at the floor. A faster measured rate only ever needs less and never
rejects the trial.

The floor names the rate the deadline is SIZED at. The `setup_failed` demand
MUST be computed the SAME way the pod is sized at creation — `EVAL_BOOT_MARGIN_S
+ 2 * task_timeout_s`, i.e. `boot + 4 * wait(tps)` — so the rate at which the
guard refuses a trial equals the named floor. Demanding only `boot + 2 * wait`
(the single-night shape) made the guard refuse 2–3.9 tps servers whose pods were
in fact sized to survive them: a false `setup_failed` on a healthy slow server,
which the direction hides (it never reaps a healthy pod) but is still wrong. A
test pins the crossover to the named floor, so halving the demand again reddens.

At trial time the harness MUST compare the night at the MEASURED rate against
the deadline ACTUALLY baked into the pod (`pod_deadline_baked_s`, captured when
the template is submitted), not against a recomputed property, and MUST fail the
trial loudly as `setup_failed` if the measured night outgrows the baked deadline
(the server is slower than the floor) rather than let a live runner reap it
mid-night. The report MUST record the baked value, not a recomputed property.

The close wait MUST still be sized from the MEASURED rate (`survive_night_wait_s(tps)`).
The two existing knobs that bound every other task MUST NOT move: the
`EvalWorld` dataclass default `task_timeout_s = 1800` (`eval_world.py:307`) and
the per-phase defaults `--plan-timeout` / `--close-timeout` = 900 each
(`run_round_trip.py:317-318`). The pod-level `max(plan_timeout, close_timeout)`
the runner computes is now also floored by `survive_night_task_timeout_s()`
(`run_round_trip.py:413-415`); that floor is what sizes the SHARED pod deadline,
so it is stated here as the only place the night reaches a deadline that every
task shares — the per-task close wait above is what stays specific to
`survive_night`.
There is no 618 s constant in the harness; the only "~618 s" in the tree is a
comment at `agent/plan_orchestrator.py:846` narrating a timeout one run happened
to hit, and it MUST NOT be used as a configured value.

The bound MUST be provable from tests: a test MUST assert that the creation-time
`task_timeout_s` covers the night at the FLOOR, that the baked deadline is
captured at submit and does not follow a later field change, and that no task
other than `survive_night` gained a deadline. The "every other task" half MUST
be asserted against the 900 / 1800 values the code actually reads, at the lines
above, so that the test reddens if either default moves. A test that only checks
`survive_night`'s own value does not establish the per-task bound and is not
sufficient.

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

#### Scenario: The deadline is sized at creation, before any tick rate is known
- GIVEN the pod is created before the world clock exists to be measured
- WHEN `create_eval_world` is called
- THEN `task_timeout_s` is at least `survive_night_task_timeout_s()` at the
  `TICKS_PER_SECOND_FLOOR`
- AND the pod's baked `activeDeadlineSeconds` already covers the night at the floor
- AND no field is mutated after creation in an attempt to raise it

#### Scenario: The window is the night plus a margin, for this task only
- GIVEN the close wait and the trial deadline for `survive_night`
- WHEN they are computed
- THEN the close wait is derived from `24000 - DUSK_TICK + DAWN_TICK` and the
  tps MEASURED on the server, not from a literal or a vanilla guess
- AND the window carries a positive, stated margin
- AND every other task's `task_timeout_s` is unchanged, asserted against the
  `--plan-timeout` / `--close-timeout` defaults of 900 (`run_round_trip.py:317-318`)
  and the 1800 dataclass default at
  `eval_world.py:307`

#### Scenario: A server slower than the floor fails loudly, not silently reaped
- GIVEN the measured tick rate is so low that the night outgrows the baked deadline
- WHEN the trial compares the night at the measured rate to `pod_deadline_baked_s`
- THEN the trial is reported `setup_failed`, naming the measured rate and the
  needed seconds
- AND it is not run to a mid-night reap or reported as passed
- AND a rate at or above `TICKS_PER_SECOND_FLOOR` is NOT refused: the pod was
  sized to cover it, so refusing it would be a false `setup_failed`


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

### Requirement: A bot offered script mode must be able to run the script it is offered

A plan is only as good as the runner that executes it. When `script_mode(bot_name)`
reports `offered=True` (`agent/planner.py:271` — the bot is named in `SCRIPT_BOTS`
and a `SCRIPT_RUNNER_URL` is set), the runner MUST also carry the token the runner
requires, or the script call fails at execution with
`no runner token configured (RUNNER_TOKEN unset)`. The decision is the branch at
`agent/script_tick.py:1319-1320` — the branch that tests a non-blank
`SCRIPT_RUNNER_URL` (it strips a blank one) and calls `runner_token()`, returning
`False, ...` when the token is absent; `:881` is only the wording function
`no_token_detail()`, so cite the branch when pointing at where the call is refused.

That failure is silent to the planner: the model, seeing `offered=True`, plans a
`wants_script: true` reply; the runner then refuses the bind, the plan has zero
subtasks, and the trial fails `bad_plan` — not because the bot cannot survive the
night, but because the harness offered a surface it could not execute. In the r7
run this fired in all five trials: `RUNNER_TOKEN unset` 5 of 5
(`/tmp/eval-trial-logs/r7s*/agent.log`) and `script bind refused` 5 of 5.

The eval deployment MUST satisfy ONE of these, and the choice MUST be recorded so
a reader can tell which one was taken:

1. **Provide the token to the eval pod.** The token already exists as the K8s
   secret `agent-script-runner-token` key `minecraft` (referenced in the production
   deployment at `deploy/agent-deployment.prod-step4.yaml:76`). Bind the same
   secret into the eval pod's `RUNNER_TOKEN` env by `secretKeyRef`. NO value is
   copied into any file, patch, or report: the binding is a reference, and the
   secret stays the single source of truth. This is the recommended path — it
   keeps the script surface the plan was measured with and removes the mismatch.

2. **Turn script mode off for the eval pod.** Leave `RUNNER_TOKEN` unset AND make
   `script_mode` return `offered=False` for the eval bot (unset `SCRIPT_BOTS`, or
   do not name the eval bot in it). Then the plan prompt never offers a script
   (`agent/l3_planner.py:863` passes `offered` into `render_plan_prompt`, whose
   script section is empty when `offered` is false), so the model plans steps and
   never reaches the runner refusal.

Option 1 is recommended because the eval's purpose is to measure the shipped
surface, and the shipped bots run with scripts. Option 2 measures a different
product than production ships. Whichever is chosen, the invariant that matters is
the next requirement: a script the runner refuses must never be the reason a plan
fails.

The deployment MUST also be self-checking: when `script_mode` would report
`offered=True`, the runner's token MUST be present, so the offer and the ability
to honour it are decided together rather than a week apart. A single startup
assertion — `offered implies token present` — reddens the pod at boot instead of
turning into five `bad_plan` trials.

#### Scenario: Offered script mode with no token is refused at startup, not silently
- GIVEN `script_mode(bot)` would return `offered=True`
- AND `RUNNER_TOKEN` is empty
- WHEN the bot starts
- THEN the mismatch is reported at startup, naming that script mode is offered
  but the runner token is unset
- AND it is not deferred to a `script bind refused` at the first script plan

#### Scenario: The eval pod carries the runner token by secret reference
- GIVEN the eval deployment uses option 1
- WHEN the pod spec is read
- THEN `RUNNER_TOKEN` is bound by `secretKeyRef` to
  `agent-script-runner-token`/`minecraft`
- AND no token value appears in the pod spec, the repo, or any trial report

### Requirement: A refused script falls back to a step plan instead of failing

When a plan asks for a script (`wants_script: true`) and the runner refuses the
bind — because the token is absent, the program is not bindable, or the surface is
off — the plan MUST NOT fail outright. The zero-subtask requirement above says a
plan with no work never closes `complete`; it does not say the plan must fail. The
plan layer MUST first give the goal a second, script-free chance.

The fallback, in order: re-ask the plan call with the script surface withheld
(`offered=False`), so the model produces a step plan for the same goal; run that
step plan exactly as any other. Only if that second plan ALSO yields no work does
the plan fail, with a reason naming the refused script. This keeps the honest-fail
rule — a plan with genuinely nothing to do still fails — while not discarding a
goal the bot can achieve with steps just because one transport was unavailable.

This is the smallest change that turns the r7 `bad_plan` failures into trials the
bot actually attempts: the first plan is already a valid plan of the goal; the
fallback simply re-derives it through the surface that is available. It moves
`survive_night` from "failed because the harness offered a script it could not run"
to "attempted on the step surface", which is what a player-side production bot with
no runner does today.

#### Scenario: A script refused by the runner is re-planned without a script
- GIVEN the plan call returns `wants_script: true`
- AND the script call is refused (no token, or not bindable)
- WHEN L2 handles the plan
- THEN it re-asks the plan with the script surface withheld
- AND it runs the resulting step plan if it has steps
- AND it does not exit the trial on the first refusal

#### Scenario: A fallback with no work still fails honestly
- GIVEN a script plan is refused and the script-free re-plan also yields no steps
- WHEN L2 handles the second plan
- THEN the plan fails with a reason that names the refused script
- AND it is not closed `complete`

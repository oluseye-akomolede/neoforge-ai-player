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
script was produced, was bound, and has since reported `done: true`. The bind is
necessary and not sufficient. A bound script that has not reported `done: true`
is still the work and the step list is still not the thing that ran, but the plan
MUST NOT close until that script reports done or the task's deadline arrives.

#### Scenario: A script plan that produced no script fails honestly
- GIVEN the plan call returns `wants_script: true` and `subtasks: []`
- AND the script call returns no usable script
- WHEN L2 handles the plan
- THEN the plan is not closed `complete`
- AND it is replanned if a replan is available, otherwise failed with a reason
- AND the log does not read `plan written with 0 subtasks` followed by a
  complete close

#### Scenario: A bound script is not assumed to be finished work
- GIVEN the plan call returns `wants_script: true` and `subtasks: []`
- AND the script call returns a bindable program that is accepted
- WHEN L2 handles the plan
- THEN L2 does not close the plan `complete` on the acceptance alone
- AND the goal's outcome is decided by the script's own verdict, not by the
  bind (see "A bound script keeps running until it reports done")
- AND the plan may close `complete` only once that verdict is `done: true`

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

### Requirement: A bound script keeps running until it reports done

Binding a script must start it, not discharge the goal. A goal whose script has
reported `done: false` — the script is working and has not finished — MUST stay
open, and the bot MUST keep evaluating that script on every tick loop pass until
it reports `done: true` or the goal reaches its deadline.

The r8s1 trial (`survive_night` on image `a31305c`, `/tmp/eval-trial-logs/
r8s1-survive_night/agent.log`) shows the failure this requirement prevents. The
script bound at `:201`, delivered its `say` lines and dispatched one `IDLE` at
`:203-204` — and then was never called again. The log's remaining lines
(`:206-213`) are eight L1 `Standing by` passes before the run closed at 93.5 s
with the plan `handed_over`, `0/0` subtasks and no dawn (`end daytime 14750`
against a `13025` dusk). The script's logic was correct for the world it saw
(its live chat says `Night has fallen. Seeking shelter... No clear shelter
found. Staying put and avoiding mobs.`, and the trial recorded `deaths 0`,
`end_health 20.0`); it was simply not asked a second question during a 775 s
night.

`_run_script_tick` returning `False` for a tick that dispatched no actions and
reported a wait (`agent/agent.py:4312-4335`) is correct and stays as it is: the
tick genuinely did not handle the pass, so L1 must be free to run. The result
slot carries the intended contract — a `done: false` result is delivered nowhere
and the binding is kept (`agent/agent.py:4064-4116`) — so the contract holds only
while a later tick reaches it.

So the loop MUST re-enter the script for every pass while the goal is
unfinished, regardless of what the previous pass returned. A held script (a goal
owning the script, `_script_hold`) MUST NOT be re-entered: the hold's own
requirement governs, and the hold and a bound planner script are mutually
exclusive by construction because the bind releases the hold.

Re-entry alone is not sufficient, and the r9s1 trial showed why: the loop did
call the script each pass, but an `IDLE` directive in flight diverted the pass
before the script's reported result was read (see "An IDLE order in flight does
not take the pass from its script"). Both requirements are needed; this one
guarantees the call, the other guarantees the call is reached.

The goal MUST NOT be finalized as if it were complete at the bind. Closing it
`complete` is forbidden for the same reason it is forbidden for a zero-subtask
plan; closing it `handed_over` while nothing holds it open is the r8s1 shape and
is also forbidden while the script has reported `done: false`. It closes once,
on the script's `done: true` verdict, or as a failure when the goal's deadline
arrives first.

No timeout is added or raised by this requirement. The per-task deadline that
already sizes the night (see "The survival deadline is sized at creation from a
tps floor, and provable") is the bound, and grading is unchanged: a trial still
passes only by reaching dawn alive.

#### Scenario: A script that reports done: false is asked again next tick
- GIVEN a bound script under an unfinished goal
- AND its last result was `done: false`
- WHEN the tick loop runs another pass
- THEN the script is evaluated again on that pass
- AND the goal is still open
- AND the `done: false` result did not close it

#### Scenario: A script is evaluated once and then the goal is closed (r8s1 shape) MUST FAIL
- GIVEN a bound script that has dispatched its first actions and reported
  `done: false`
- WHEN the next tick loop passes run
- THEN it is not the case that the script is never evaluated again
- AND it is not the case that the plan closes `handed_over` with the goal
  neither finished nor bounded
- AND a test asserting the r8s1 log shape (one tick, then a close) reddens on
  today's code

#### Scenario: The night is spent, not one tick of it
- GIVEN `survive_night` starting at dusk with a bound script that holds until
  `is_night` is false
- WHEN the night runs its full length at the measured tick rate
- THEN the script is evaluated on each pass through that night
- AND the goal closes on the script's `done: true`, not before
- AND a trial that died while its script was waiting is not reported as passed

#### Scenario: A goal-owned script is not driven twice
- GIVEN a goal holds the script (`_script_hold` names it)
- WHEN a tick loop pass runs
- THEN the held script is not dispatched
- AND this requirement does not create a second driver for that goal

#### Scenario: A script that never reports done ends on the existing deadline
- GIVEN a bound script that reports `done: false` forever
- AND the goal's per-task deadline arrives
- WHEN the goal is finalized
- THEN it closes as a failure, naming that the script never reported done
- AND no new timeout was introduced or existing one raised to reach that end

### Requirement: An IDLE order in flight does not take the pass from its script

An `IDLE` directive means the bot is doing nothing and waiting. A bound script
that asks to idle MUST NOT have its tick pass held for that idle to finish: the
`IDLE` is sent, so the bot really does stand idle, but the script's pass
completes and its own reported result — not the idle directive's lack of one —
decides what happens next. A directive that is real work is still waited on and
still keeps the script from running, exactly as it does today. This requirement
changes only the `IDLE` case.

The r9s1 and r10s1 trials (`survive_night` on images `c11a9e3` and `d2a94f5`,
`/tmp/eval-trial-logs/r9s1-survive_night/agent.log` and
`r10s1-survive_night/agent.log`) show the failure this requirement prevents. The
script bound, delivered its `say` lines, dispatched one `IDLE` — and was never
called again. In r9s1 the same tick had already reported `{done: false, reason:
'night still active; holding position'}` (`:146`); the following 400 lines are L1
`Standing by` passes to an 845.5 s trial timeout. r10s1 shows the identical shape
at 860.3 s.

The mechanism is a blocking wait, not a missing call. The loop does re-enter the
script, but the tick that dispatches `IDLE` never returns. `_run_script_tick`
dispatches each action through `_l3_orchestrator_dispatch`
(`agent/agent.py:4434`), which calls `_run_directive` (`:3314`, which sends the
directive then polls it at `:3372`). `_poll_directive` waits for the directive to
reach a terminal state, and an `IDLE` directive never does: by design it is
"stand by" and stays running (`agent/plan_orchestrator.py:765`). So the first
pass blocks inside the poll until `DIRECTIVE_MAX_SECONDS`
(`agent/agent.py:2915`), and no later pass ever runs.

The earlier reading of this failure — that an `ACTIVE` `IDLE` directive held the
goal under a 9000-tick bound — does not fit the evidence and is superseded. If
the script were re-evaluated each pass it would dispatch an `IDLE` each pass and
log one dispatch line each pass; the r10s1 trial shows exactly one dispatch line
and then only the poll loop's own status reporting.

The r10s1 trial (`survive_night` on image `d2a94f5`, digest `142ad9c5`,
`/tmp/eval-trial-logs/r10s1-survive_night/agent.log`) shows this. `:168` is the
script's single dispatch line for `IDLE`; `:169` is `_run_directive`'s
"Directive sent: IDLE ... accepted (id=1)"; `:170` onward are `L1 Standing by`
lines produced by the poll loop reporting the still-running directive. The log
contains no `COMPLETED` or `FAILED` dispatch result at all, which is the
signature of a dispatch that never returned. The trial ended at
`elapsed_s = 860.3`, just under the 900 s directive deadline, so the harness
killed the pod mid-wait before the deadline could fire.

The fix: a script-dispatched `IDLE` is still sent to the mod, so the bot
genuinely stands idle, but it is not waited on. The dispatch of an `IDLE`
completes as soon as the directive is accepted, and the tick continues. That
dispatch logs a single result line beginning `SENT`, never `COMPLETED`: an idle
that was sent and not awaited has not finished, and reporting `COMPLETED` for it
would claim work that never happened. An
`IDLE` is not re-sent while one is already active; a later non-`IDLE` directive
replaces it and is polled normally, exactly as any other work directive.

This rule is scoped to an `IDLE` dispatched by a bound script. An `IDLE` that
comes from the L3 planner or from an L1 step keeps the behaviour it had before
this change: it is sent and then polled like any other directive. Those callers
share `_run_directive` with the script path, so the distinction is carried by
an explicit argument from the script dispatch site, not inferred from the
directive's type — keying it on the type alone silently changed both, which is
the regression the scoping scenario below pins.

An `IDLE` that was sent but not awaited MUST NOT count toward the script's spin
counter. `_run_script_tick` counts every dispatch that is not `FAILED` toward
`SCRIPT_REPEAT_MAX` (`agent/agent.py:125`), so that a script re-issuing one
identical action whose completion check never fires is stopped
(`:4525`). Before this change an `IDLE` dispatch blocked and so never reached
that counter; because it now returns at once, counting it would make five
consecutive idle ticks — a script correctly standing still while it waits —
indistinguishable from a script spinning, and would yield a goal that is
working. A dispatch of any other kind counts as it does today, and a non-`IDLE`
action resets the counter as it does today. The r11s1 trial
(`survive_night` on image `76f1c44`, digest `6c1b5022`,
`/tmp/eval-trial-logs/r11s1-survive_night/agent.log`) is the case this
clause is measured against: the script idled for five ticks and was yielded as
a spin with "the same action completed 5 times in a row" (`:199`), the
orchestrator re-planned with zero subtasks, and the trial timed out at 865.2 s.
What must differ from r11s1 is not the absence of a yield but what the script
reported when it idled, and what the log now shows: an `IDLE` a script issues
while reporting `done: false` is a wait, and the tick is then exempt from the
spin counter. A tick whose only actions are `IDLE` directives that were sent and
not awaited, and whose script reports `done: false`, is a reported wait and is
exempt from `SCRIPT_IDLE_MAX` as well: the run is reset and the bound is not
reached, exactly as in the silent reported-wait branch. Such a tick MUST NOT
accrue toward `SCRIPT_IDLE_MAX`, and MUST NOT yield the goal for idling. The
wait's bound is the goal's per-task deadline, not five ticks; a five-tick bound
would end a script that is correctly waiting for night long before dawn. The
r11s1 trial above reached its yield without the script
ever having been recorded as waiting; with this exemption neither bound — spin
or idle — ends a reported wait, so what the two trials now differ in is what the
script reported and whether the log shows it, not whether a yield happened.

The bound stays the goal's existing per-task deadline.

The bounds in `SCRIPT_DIRECTIVE_MAX_BY_TYPE` and `SCRIPT_DIRECTIVE_MAX_TICKS`
MUST NOT be changed by this requirement: an `IDLE` that never finishes is not
made acceptable by a shorter timer for it, and a repeated `IDLE` is bounded by
the goal's existing per-task deadline rather than by a new one. No timeout is
added or raised, and grading is unchanged.

#### Scenario: A script is not held waiting for its IDLE (r10s1 shape)
- GIVEN a bound script whose tick dispatches an `IDLE` and reports `done: false`
- WHEN that tick finishes
- THEN the `IDLE` has been sent to the mod
- AND the tick has returned rather than waiting for the idle to complete
- AND the dispatch reports exactly one result line, whose leading word is
  `SENT` — neither `COMPLETED` nor `FAILED`, because nothing was awaited and
  nothing is claimed to have finished
- AND a test asserting that shape (one `IDLE` dispatch line, one result line
  beginning `SENT`, and no `COMPLETED` or `FAILED` result for the `IDLE`)
  reddens both if the `IDLE` is routed back through the directive poll and if
  the result word is restored to `COMPLETED`

#### Scenario: An IDLE is not re-sent while one is active
- GIVEN a bound script that dispatches an `IDLE` on consecutive passes
- WHEN a later pass again asks to idle
- THEN no second `IDLE` directive is sent while the first is still active
- AND the script's pass completes as in the previous scenario

#### Scenario: A later work directive replaces the idle and is polled
- GIVEN a bound script that dispatched an `IDLE`
- AND the bot is currently idle
- WHEN a later pass dispatches a directive that is real work
- THEN that directive replaces the idle
- AND it is polled for completion exactly as any other work directive
- AND an `IDLE` is not sent again until the work directive settles

#### Scenario: A planner or L1 IDLE is still polled
- GIVEN an `IDLE` directive that no bound script dispatched — it came from the
  L3 planner's `dispatch_fn` or from an L1 step
- WHEN it is sent
- THEN the caller still waits for it to complete, as before this change
- AND its result is the polled result, not the script path's `SENT` line
- AND a test asserting this reddens if the scoping argument is dropped from
  the two guards in `_run_directive`, so that the rule applies to every `IDLE`

#### Scenario: A real work directive still blocks the script
- GIVEN a bound script under an unfinished goal
- AND a directive other than `IDLE` is in flight for that goal
- WHEN a tick loop pass runs
- THEN the script does not take the pass
- AND the directive in flight keeps it, as before

#### Scenario: A script reporting done: true after an IDLE closes the goal complete
- GIVEN a bound script whose last tick dispatched an `IDLE`
- WHEN a later pass evaluates the script and it reports `done: true`
- THEN the goal closes `complete`
- AND a `plan_close` with status `complete` is recorded and the plan archived

#### Scenario: A script that never reports done is still bounded
- GIVEN a bound script that asks to idle and reports `done: false` forever
- AND the goal's per-task deadline arrives
- WHEN the goal is finalized
- THEN it closes as a failure, naming that the script never reported done
- AND no `IDLE`-specific timer was added or existing one lowered to reach that end

#### Scenario: A script that keeps idling stays bound (r11s1 shape)
- GIVEN a bound script under an unfinished goal
- WHEN its tick dispatches an `IDLE` that is sent but not awaited, for N > 5
  consecutive passes
- THEN the script is still bound to the goal after the N-th pass
- AND no spin yield was recorded for it
- AND a test asserting this reddens if an unawaited `IDLE` is counted toward the
  spin counter again

#### Scenario: Real work still trips the spin bound
- GIVEN a bound script that dispatches the identical non-`IDLE` action
- WHEN that action completes `SCRIPT_REPEAT_MAX` times in a row
- THEN the script is yielded with the spin reason, as before this change
- AND a test asserting this reddens if the spin counter stops counting non-`IDLE`
  completions

#### Scenario: A wait that is reported alongside a non-awaited IDLE is still a wait
- GIVEN a bound script whose daytime tick dispatches only the not-awaited `IDLE`
  and reports `done: false` with a reason
- WHEN that repeats for fewer than `SCRIPT_IDLE_MAX` consecutive passes
- THEN the script is still bound to the goal
- AND the idle run is reset on each such pass, exactly as the silent
  reported-wait case does, so the idle bound is never reached while the script
  keeps reporting that it is waiting
- AND a test asserting this reddens if such a pass accrues toward the idle bound
  instead of resetting it

#### Scenario: A reported wait on an IDLE-only pass does not accrue at any count
- GIVEN a bound script whose daytime tick dispatches only the not-awaited `IDLE`
  and reports `done: false` with a reason
- WHEN the same such pass occurs `SCRIPT_IDLE_MAX + 2` times in a row
- THEN the script is still bound to the goal and no idle yield is recorded
- AND the idle run is reset on every such pass, so no count of such passes can
  reach the bound

#### Scenario: A wait reported alongside a non-awaited IDLE is not bounded by the idle bound
- GIVEN a bound script whose tick dispatches only the not-awaited `IDLE` and
  reports `done: false`, forever
- WHEN it passes `SCRIPT_IDLE_MAX` consecutive such passes
- THEN the script is still bound to the goal and has not been yielded for idleness
- AND its wait is bounded by the goal's per-task deadline, not by
  `SCRIPT_IDLE_MAX`, so an IDLE reported alongside a wait cannot be discarded
  for idleness before the condition it waits for can arrive
- AND a test asserting this reddens if the idle run accrues across such passes
- AND the silent reported-wait branch is unchanged by this requirement: its own
  reset-and-return is the exemption, not a defect

### Requirement: A script tick records the world clock it was decided on

Every script tick MUST log, once per tick, the world clock values the script's
decision was made against: the snapshot's `world.day_time` and
`world.is_night`, in a line distinguishable from the script's own source text.
This exists because r11s1 could not be diagnosed: the agent log printed
`isNight = s.state.world.is_night` only as lines of the script source it
dumped, so no log recorded what the snapshot actually held, and "the world
stayed night" was an assertion nothing measured. Reading these values MUST NOT
change the snapshot or the script's behaviour, and the line MUST distinguish a
null or absent value from `false`, so that a snapshot that fails to report the
clock is visible rather than reading as daytime.

#### Scenario: A tick records day_time and is_night
- GIVEN a bound script tick runs against a snapshot
- WHEN the tick logs
- THEN exactly one line per tick reports that snapshot's `day_time` and
  `is_night`
- AND the line is not part of the dumped script source

#### Scenario: A missing clock is visibly missing
- GIVEN a snapshot whose `world.is_night` is null or absent
- WHEN the tick logs
- THEN the log distinguishes that from `is_night: false`
- AND the tick otherwise behaves as it does today

### Requirement: A script tick records the result the script returned

Every script tick that produces a result MUST log, once for that tick, the
`done` flag and the reason text, in
a line distinguishable from the script's own source text. The goal id the
result will be held under is logged by the agent's consumer instead, on the
line that consumes or declines the result, because `ScriptTick` does not own
the goal and cannot know which one the result will be held under.
This exists because
r12s1 could not be diagnosed: the script ran past dawn with the world clock
reported as `is_night=False` and produced no visible result at all, so nothing
recorded whether it returned `done:true`, returned `done:false`, returned
nothing, or returned a result that was discarded before it could be held.
Reading the result MUST NOT change the result, the snapshot or the script's
behaviour, and the line MUST distinguish an absent reason from an empty one.

#### Scenario: A tick records the result it returned
- GIVEN a bound script tick that returns a result
- WHEN the tick completes
- THEN exactly one line reports that result's `done` and reason
- AND the line is not part of the dumped script source
- AND the goal id it is held under appears on the consumer's line, not this one

#### Scenario: A tick that returns no result is visibly silent
- GIVEN a bound script tick whose script returns no result
- WHEN the tick completes
- THEN the log distinguishes that from a result whose `done` is `false`
- AND the tick otherwise behaves as it does today

### Requirement: A result discarded before it is held is reported

When the agent path that consumes a script's held result declines to act on it,
it MUST print one line naming which check declined, for each of the checks that
can reject a held result before it is acted on: no result slot, a planner
already running, and a goal id that no longer matches. Only the goal-mismatch
check has goal ids to name; the other two name the check and nothing more, and
none of them may return silently. This exists because
r12s1's log contained no result-consumer line at all, so a discarded result and
an absent result were indistinguishable. Reporting MUST NOT change what is
discarded or held.

#### Scenario: An early return in the result consumer is reported
- GIVEN a held result that the consumer declines before reaching the
  goal-id comparison
- WHEN the consumer returns
- THEN one line names the check that declined
- AND that line names no goal ids, because that check resolves none
- AND a held result that is discarded for a goal-id mismatch is reported as it
  is today

### Requirement: A survival trial keeps watching after the bot stops at sunrise

`survive_night_ok` grades on the harness's clock, where dawn is daytime in
`[0, DAWN_TICK)`. A bot that ends its plan when the game's own `is_night` first
reads false has stopped for a reasonable reason, but it has stopped BEFORE the
wrap: the clock is then still climbing through the last of the night, not yet in
the morning window. A trial that grades at that instant measures a sunrise
against a dawn predicate and fails a bot that did nothing wrong.

When a `survive_night` trial's plan closes while the clock is not yet in the
morning window, the harness MUST keep watching the world until one of these
ends the tail:

- the clock enters `[0, DAWN_TICK)` — the tail ends a success and grading
  proceeds;
- the bot dies — the tail ends a failure, because the order is to survive;
- the EXISTING `survive_night` deadline expires — the tail ends and the trial is
  graded with `survive_night_ok` unchanged, which fails it.

The tail MUST NOT send the bot new orders, and it MUST NOT relax or raise any
existing bound. `survive_night_ok`, `DAWN_TICK`, `DUSK_TICK` and the trial
deadlines are unchanged; what changes is only WHEN the end readings are taken.

The tail MUST sample the clock every few seconds — well under the `DAWN_TICK`
window's duration at the fastest tick rate the harness accepts — so that
entering `[0, DAWN_TICK)` cannot be missed in practice, and it MUST record each
sample's daytime so the wait is visible in the log rather than inferred.

If every sample steps over `[0, DAWN_TICK)` without one landing inside it, the
harness missed the window: that MUST be reported as a harness error, never as a
bot failure, because no reading establishes that the bot failed to survive. This
is the same rule as an unreadable world reading — a missing measurement is not a
measurement of failure.

The trial record MUST name the daytime at which the bot's plan closed and that
the harness waited past it, so a report can say the bot stopped at sunrise and
the harness carried the trial to dawn.

#### Scenario: A plan that closes at sunrise is carried to dawn (r15s1 shape)
- GIVEN a `survive_night` trial whose bot closes its plan at daytime 23015,
  before the wrap
- WHEN the harness reads the end mark
- THEN the harness does not grade at 23015
- AND it keeps watching until the clock enters `[0, DAWN_TICK)` or the existing
  deadline expires
- AND a bot that stays alive through that tail is graded by `survive_night_ok`
  on a daytime inside `[0, DAWN_TICK)`

#### Scenario: A death in the tail fails the trial
- GIVEN a bot whose plan closed before the morning window
- WHEN the bot dies while the harness is still watching
- THEN the trial fails, naming the death
- AND the tail does not continue past the death to look for a dawn the bot did
  not see

#### Scenario: The deadline still bounds the tail
- GIVEN a tail that is still not in the morning window
- WHEN the existing `survive_night` deadline arrives
- THEN the tail ends
- AND the trial is graded with `survive_night_ok` as today, which fails it
- AND no deadline was raised and no grading rule was loosened to reach dawn

#### Scenario: A tail that steps over the morning window is a harness error
- GIVEN a tail whose samples all land outside `[0, DAWN_TICK)`
- WHEN the clock has passed the morning window without a sample inside it
- THEN the trial is reported as a harness error
- AND it is not reported as a bot failure
- AND each tail sample's daytime is in the log, so the miss can be seen

#### Scenario: The record shows the bot stopped at sunrise
- GIVEN a plan that closed before the morning window and a tail that ran
- WHEN the trial is written
- THEN the record names the daytime at which the plan closed
- AND it records that the harness waited past it
- AND the logged samples show the clock crossing into `[0, DAWN_TICK)`

#### Scenario: A close already past the wrap is graded at once
- GIVEN a plan that closes at a daytime at or after `DUSK_TICK`, where the next wrap is this night's dawn
- WHEN the close is already on the far side of the wrap when the tail would start
- THEN the result is read from the close, without waiting for the next dawn
- AND no tail is entered, because the dawn being waited for is the wrong one
- AND the record does not report a wait that was never made

#### Scenario: A close before dusk does not enter the tail
- GIVEN a plan that closes at a daytime before `DUSK_TICK`, in the middle of the day
- WHEN the trial is graded
- THEN no tail is entered, because the next morning window is a full day
away and belongs to a night the goal was never about
- AND the result is read from the close itself
- NOTE: the boundary is `DUSK_TICK` and it is inclusive. A close at exactly
`DUSK_TICK` is night and MUST enter the tail; a close one tick earlier is day
and MUST NOT. This is pinned by a test driven either side of the boundary,
because a guard whose boundary is never exercised can be shifted by one tick
without any test reddening.

### Requirement: A survival trial keeps the source it graded

The trial directory MUST keep the full text of every script bound during the
trial as its own file, named by the script's revision digest, so that a trial
can be explained after the pod is gone. The text MUST be taken from the point
where the agent binds the script, not reconstructed from the agent's log,
because the log's source dump is deliberately clipped and a planner-authored
script has no file on the pod at all. Writing the file MUST NOT change the
script's behaviour, its memory or its revision, and a failure to write it MUST
NOT fail the trial.
This exists because r16s3 could not be diagnosed from its artefacts: the
bound script was planner-authored, the agent's own log recorded
`bound (planner, in memory)` with nothing to read, and the dump was a clipped
fragment whose surviving branches did not include the one that ran. The
question "where is `waiting for night` set" had no answer in any file the trial
kept, so the failure could only be guessed at.

#### Scenario: A bound script's text is kept under its digest
- GIVEN a script bound during a trial
- WHEN the trial is written
- THEN the trial directory holds the script's full text in a file named by its digest
- AND the digest is the same value the bind line prints
- AND the file's content hashes to the digest in its name

#### Scenario: A planner-authored script is kept too
- GIVEN a script handed to the agent as text rather than read from a file
- WHEN that script is bound
- THEN its text is kept as its own file like any other
- AND the absence of a source path does not leave the trial with no copy

#### Scenario: A script that cannot be written does not fail the trial
- GIVEN a trial whose script text cannot be written out
- WHEN the trial completes
- THEN the trial's verdict is unaffected
- AND the record shows that the script text was not kept, distinctly from
  a script that was kept and was empty

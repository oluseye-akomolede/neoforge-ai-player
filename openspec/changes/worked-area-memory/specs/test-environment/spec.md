## ADDED Requirements

### Requirement: A Two-Order Trial Runs Both Orders in One Pod and One Agent

An eval task that measures recall of an earlier action MUST run both orders in a
single pod, against a single agent process: first the order that does the work,
waiting for it to close, then the order that refers back to it. Splitting them
across pods or processes would not exercise the memory under test, because the
record it depends on does not survive a restart.

The `o3` task ("go to the area that you cleared") MUST also perform a real
`clear_area` before the order that refers back to it. A `o3` pass where the bot
never cleared anything measures a guess, not recall, and MUST NOT be counted as
a pass.

#### Scenario: o3 clears before it is asked to return
- GIVEN the `o3` task
- WHEN its trial runs
- THEN the pod first receives the `clear_area` order and waits for it to close
- AND only then is the bot displaced and the "go to the area that you cleared"
  order sent
- AND both orders run in the same pod and the same agent process

### Requirement: A Two-Order Trial Reports Its Setup Phase

A trial that runs a setup order before the order under test MUST report the
setup order's outcome in its result. When the setup order does not reach
`COMPLETED`, the trial MUST be booked with the distinct cause `setup_clear_failed`
rather than as a failure of the behaviour under test. Reporting it as a behaviour
failure would attribute a harness fault to the planner.

#### Scenario: A failed setup is booked as setup_clear_failed
- GIVEN an `o3` trial whose `clear_area` setup phase did not complete
- WHEN the harness classifies the trial
- THEN the trial's cause is `setup_clear_failed`
- AND it is shown in the results table as its own cause, not as an `o3`
  behaviour failure

### Requirement: A Failed Boot Records Its Cause in the Trial

When a trial does not boot, its result MUST record why the pod failed, not only
that it did. The harness MUST read each init container's termination — from
`lastState.terminated` in preference to the current `state`, because a
container the kubelet is still retrying carries the real termination (an
`OOMKilled`, exit 137) under `lastState` while `state` may show a fresh,
unrelated attempt — and MUST record, per init container, its name, the state
the values came from, the termination `reason`, `exitCode`, whether it was
OOM-killed, the memory limit it was killed against, and the last few lines of
the previous attempt's log.

Reading this MUST NOT change the trial's verdict and MUST NOT raise: this code
runs on the failure path, where raising would replace the `boot failed` outcome
with a harness error and lose the evidence it was fetched to add. A pod that
cannot be read, or that carries no init containers, MUST record that fact in
place of the cause rather than recording an empty or zero result.

The boot-failure cause was previously reachable only by forensics against the
pod after the fact: of 19 failed trials in one run, the cause (`mod-sync`
OOMKilled against a 128Mi limit) was established by hand for one trial and
unknown for the rest.

#### Scenario: A boot failure names the container that died
- GIVEN a trial whose pod never reaches all-containers-ready
- WHEN the harness records its result
- THEN the result carries the reason, exit code and memory limit of each init
  container that terminated
- AND an `OOMKilled` init container with exit code 137 against a 128Mi limit is
  recorded as exactly that

#### Scenario: An init container that restarted reports its real termination
- GIVEN an init container whose `state` shows a retry attempt and whose
  `lastState` shows the `OOMKilled` termination that caused the retry
- WHEN the harness records the boot failure
- THEN the recorded reason is `OOMKilled` with its exit code, not the retry's

#### Scenario: An unreadable pod does not turn a boot failure into a harness error
- GIVEN a pod that has been deleted, or that the API will not return
- WHEN the harness records the boot failure
- THEN the trial's outcome remains `boot failed`
- AND the cause is recorded as unreadable, with the reason it could not be read

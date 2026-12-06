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

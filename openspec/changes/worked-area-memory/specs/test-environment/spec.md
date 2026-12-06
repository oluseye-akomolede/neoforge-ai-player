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

### Requirement: A Volume Named by Two Corners Reaches the Mod as a Corner and an Extent

A `BUILD` directive whose `extra` carries a pair of opposite corners (`box_x0..box_z1`,
or `x0..z1`) MUST be converted, before dispatch, into the mod's own contract: `x/y/z`
carrying the MINIMUM corner and `extra.size`/`height` carrying the extents. The
conversion MUST take the minimum of the two corners on each axis, so a planner that
names its corners in either order still starts at the low corner the mod requires,
and MUST compute the extents inclusively (an `N`-wide box from `x0..x1` has
`size = x1 - x0 + 1`).

A `BUILD` directive that already carries `x/y/z` with `extra.size`/`height` MUST be
passed through unchanged, and a directive whose corner pair is incomplete or contains
an unreadable value MUST be passed through rather than half-converted. The conversion
MUST NOT mutate the caller's parameters, because the retry path re-copies them and a
mutation would make a second attempt start from an already-converted volume.

The mod reads `x/y/z` as the minimum corner and applies offsets `0..size-1` /
`0..height-1` (`BuildBehavior.java:102, :168, :354`); it does not accept two corners.
L3 plans a volume by naming its two corners. Without this conversion the bot clears a
box of the right shape that is offset from the box the order named: on 2026-12-06 the
order named `(-2,116,-2)..(2,120,2)` and the bot cleared `(0,118,0)..(4,122,4)`, in
five of five trials, after clarifying with the user five times.

#### Scenario: Two corners become the low corner plus an inclusive extent
- GIVEN a `BUILD` directive whose `extra` names `(-2,116,-2)` and `(2,120,2)`
- WHEN it is dispatched
- THEN the mod receives `x,y,z = -2,116,-2` with `size = 5` and `height = 5`
- AND the corner keys are absent from the extras that reach the mod
- AND the set of blocks cleared equals exactly the box the order named

#### Scenario: Corners given high-first still start at the low corner
- GIVEN the same volume with its corners named in the reverse order
- WHEN it is dispatched
- THEN the mod still receives the minimum corner and a positive extent

#### Scenario: A target plus a size is not moved
- GIVEN a `BUILD` directive carrying `x/y/z` and `extra.size`/`height`
- WHEN it is dispatched
- THEN its coordinates and extras reach the mod unchanged

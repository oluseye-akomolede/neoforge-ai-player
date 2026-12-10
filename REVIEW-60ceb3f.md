# Review: 60ceb3f — an unawaited IDLE is reported as SENT, not COMPLETED

Row: qitem-20261210114930-d20c357703770080 (build of r10s1 idle-sent-not-polled)
Re-review of the blocker I raised on 641eeda (review 67a76f7).
Rev reviewed: `60ceb3f` in `/home/sigmastrain/minecraft-wt-deepseek/neoforge-ai-player`.

## Verdict: PASS

The blocker is closed. The spec and the code now say the same thing, and both
say it the same way an assertion can check. Two non-blocking findings follow;
neither reopens the verdict.

## The blocker, as raised

At `641eeda` the shipped code logged `COMPLETED` for an IDLE dispatch while the
r10s1 scenario in the same spec forbade any `COMPLETED` or `FAILED` result
before the deadline, and the code pushed two result lines for one dispatch
(`agent.py:3368` and `:1737`). Driven at that rev, the real
`_l3_orchestrator_dispatch_impl` returned the string `COMPLETED IDLE {}` and
emitted the line twice.

## What closed it, verified at the bytes

**One result line, from one place.** `_run_directive`'s idle branch no longer
pushes telemetry (`agent.py:3372-3381`); it returns
`{"success": True, "reason": "idle_sent", "idle": True, ...}`. The single line is
pushed by `_l3_orchestrator_dispatch_impl` at `agent.py:1736-1743`:
`SENT {type} idle (not awaited)`. `grep -c 'idle-sent' agent/agent.py` at the
commit returns 0, so the duplicate cannot fire.

**The word.** `SENT` is neither `COMPLETED` nor `FAILED`, so the r10s1 signature
("no COMPLETED or FAILED dispatch result") remains a true description of the
path and a checkable property of the output.

**The tests drive the real seam.** The new
`test_an_idle_dispatch_emits_one_line_that_is_not_completed` calls
`_l3_orchestrator_dispatch_impl` itself, with `_poll_directive` mocked only to
assert it is not called. That is the layer where the second push and the word
lived — the seam my 641eeda review named as untested.

**Both mutants bite, on the real suite, with real rc.** I applied each to the
builder's own tree, ran `python3 -m unittest test_agent_script_branch` bounded,
and captured the rc without a pipe:

| mutant | operation | result |
|---|---|---|
| 1 | `SENT` restored to `COMPLETED` at `:1740` | `FAILED (failures=1)`, rc=1 |
| 2 | duplicate `telemetry.push(... COMPLETED {dtype} idle-sent)` restored in `_run_directive` | `FAILED (failures=1)`, rc=1 |

Both reddened `test_an_idle_dispatch_emits_one_line_that_is_not_completed` — the
same test, from opposite directions, which is what the spec's "reddens both if…"
clause asks for. Tree restored and verified byte-identical (`cmp` clean, `git
status` clean, `idle-sent` count 0) before any other check.

Clean tree: `Ran 146 tests ... OK`, rc=0, the new test green.

## Spec, read not just validated

`openspec validate survive-night-reachable --strict` → valid, rc=0, run in the
worktree that holds the rev.

The requirement at `spec.md:405` ("An IDLE order in flight does not take the pass
from its script") now carries the `SENT` rule in its body at `:451-455` and in
scenario (r10s1 shape) at `:466-480`. The scenario's test clause is a real
assertion rather than an absence: it requires one result line beginning `SENT`
and forbids `COMPLETED`/`FAILED` for the IDLE, and names both mutants that must
redden it. The previous 9000-tick reading is explicitly marked superseded at
`:437-442`, so no stale mechanism text survives. All four scenarios agree with
each other and with the body.

The requirement body's sentence "The log contains no `COMPLETED` or `FAILED`
dispatch result at all" is retained and is correct as written: it describes the
r10s1 *pre-fix* log, which I re-checked — `grep -c COMPLETED
/tmp/eval-trial-logs/r10s1-survive_night/agent.log` = 0, and the log's single
dispatch line is `:168`. The log line cites the requirement makes
(`r10s1:168-170`, `r9s1:146`) all resolve to exactly what it says they are.

## Non-blocking findings

**1. Four code line cites in this requirement are stale, and one of them points
at real but unrelated code.** The requirement's mechanism paragraph cites
`agent/agent.py:4434` for `_l3_orchestrator_dispatch`, `:3314` for
`_run_directive`, `:3372` for the poll call, and `:2915` for
`DIRECTIVE_MAX_SECONDS`. At `60ceb3f` the real locations are:

| spec cites | actually at | what the cited line holds |
|---|---|---|
| `agent.py:4434` `_l3_orchestrator_dispatch` | `:1563` | a comment about an all-refused case |
| `agent.py:3314` `_run_directive` | `:3321` | `return False` |
| `agent.py:3372` poll call | `:3382` | a comment line |
| `agent.py:2915` `DIRECTIVE_MAX_SECONDS` | `:2922` | a regex for ME_WITHDRAW |

`:4434` is the dangerous one: the file is 6863 lines, so the cite is in range and
returns plausible-looking code. This is **pre-existing**, not introduced here — I
checked the parent `ca5bd36` and the cites are equally wrong there, and the
`92135a3` spec commit wrote them against a 6799-line tree after a refactor had
moved the code. So it is inherited debt, not a defect in this rev; worth a
follow-up task, not a block.

**2. One IDLE dispatch now logs a `SENT` line where the old path logged
nothing.** The spec is updated to require it, and the r10s1 signature is about
the *absence of a COMPLETED*, which still holds. I checked the two consumers of
the log stream: `agent/testing/round_trip.py` grades on
`(self.plan_close or {}).get("status") == "complete"` (`:91`) and reads the
trajectory JSONL rather than log lines by design (`:13`), and
`agent/output_evals/extract.py` attributes via `plan_close.status` on `plan_ref`
(`:156`, `:185`). Neither parses dispatch result words, so `SENT` reaches neither
grader and breaks neither. Flagged so the lead knows the word exists in the log
stream before a real trial is read, not because anything consumes it.

## Not established

- **No real trial.** Dawn is still unproven until a build of this runs on the
  lead's image. Every claim here is about code, tests and spec text.
- The builder withdrew the earlier "30-red baseline" claim and replaced it with
  "1 error, 0 failures at both ca5bd36 and tip", attributing the old figure to two
  concurrently-running suites colliding on a shared `__scout_driver__.mjs`. I did
  not independently reproduce that diagnosis.

## Correction: my first full-suite figure was my own instrument, not the code

My first full run used `(ulimit -v 4194304; python3 -m unittest discover ...)` and
reported `Ran 1381 ... FAILED (failures=29, errors=1)` with 29 failures in
`test_scout_script`. Those 29 were not the rev. `test_scout_script` shells out to
`node`, the cap is inherited by the child, and under a 4 GB virtual-memory cap
Node cannot allocate its WebAssembly linear memory:

```
RangeError: WebAssembly.Memory(): could not allocate memory
    at loadModule (agent-script-runner/src/engine.js:158:19)
```

This is the Node exception in this repo's CLAUDE.md: bound Node by heap
(`NODE_OPTIONS=--max-old-space-size=...`), never by `ulimit -v`. Re-run without
the cap, `test_scout_script` is `Ran 27 ... OK`, rc=0. The real full-suite figure
for the tip is recorded in the row note; the 29-failure number above is withdrawn
and should not be quoted. The single `dashboard` error (`uvicorn` absent) is
environmental and independent of the cap.

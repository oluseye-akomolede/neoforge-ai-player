# REVIEW b6855f0 — survive_night: an IDLE-only reported wait resets, it does not accrue

**Verdict: CHANGES NEEDED** (one blocker, both parts in the spec delta; the code is
correct as far as it goes).

Parent: `30149b3`. Review of the parent: `REVIEW-30149b3.md` (CHANGES NEEDED there).
This rev answers one of those three findings.

---

## The code change is right, and I drove it

`agent/agent.py:4477-4494`. A tick whose ONLY actions are not-awaited IDLE directives,
and whose script reported `done: false`, now resets `_script_idle_run` to 0 and
**returns** before the idle bound is consulted. That is the shape of the silent
reported-wait branch at `:4418`.

Driven through the real `_run_script_tick` with the rev's own fixture
(`AnIdleOnlyTickThatReportsAWaitIsAReportedWaitTest._idle_script`), 15 ticks with
`SCRIPT_IDLE_MAX = 5` (`agent/agent.py:136`):

    yields: []      idle_run: 0

Mutants, applied to `agent/agent.py` and reverted (tree clean at `b6855f0` after each):

| mutant | shape | result |
|---|---|---|
| 1 | `self._script_idle_run += 1` at `:4487` (accrue, the `30149b3` shape) | `FAILED (failures=1)` rc=1 — `test_an_idle_that_reports_a_wait_never_accrues` |
| 2 | delete the `return False` at `:4490` (fall through to accrue) | `OK` — **survives** |
| 2b | delete the reset **and** the `return False` | `OK` — **survives** |

Mutant 2 surviving is expected and is not a defect: with the reset intact and the
return deleted, execution falls through to `self._script_idle_run = 0` a few lines
below, so the counter is still 0 at the bound. The comment calling the RETURN
"load-bearing" is therefore stronger than the code needs — the reset is what
actually carries the exemption, and the return only stops the rest of the tick body
(trace text, `_hold_script_result`) from running. Not a blocker; worth knowing that
the test named for the pass returning is not actually pinning the return.

Affected suites at `b6855f0`, each printed its own tally:

- `agent/test_agent_script_branch` — `Ran 165 tests`, `OK`, rc=0
- `agent/test_script_tick` — `Ran 73 tests`, `OK`, rc=0
- `agent/test_l3_script_path`, `agent/test_l3_fallback_prompt` — `OK`

`openspec validate survive-night-reachable --strict` — valid, rc=0.

---

## BLOCKER 1: the r12s1 sentence describes an artefact that does not contain it

`openspec/changes/survive-night-reachable/specs/bot-task-evals/spec.md:489-492`:

> The wait's bound is the goal's per-task deadline, not five ticks; a five-tick bound
> would end a script that is correctly waiting for night long before dawn, **which is
> the r12s1 failure.**

**r12s1 is not a five-tick failure.** It is a no-plan, no-night failure that timed out
before any bound could fire.

From `/tmp/eval-trial-logs/r12s1-survive_night/`:

- `report.json`: `"cause": "timeout"`, `"elapsed_s": 845.9`,
  `"night_wait_s": 782`, `"night_start": 13024`,
  `"outcome": "incomplete: no plan_close observed for this order's task text; world_check: did not reach dawn (end daytime 5797, want 0..999)"`.
- `agent.log:170` — the first script (`ed6f5db3`) dispatches **one** IDLE, at
  `day_time=13832`, after `:167` records night already active.
- `agent.log:178` — it is yielded by the **spin** bound ("the same action completed 5
  times in a row"), not the idle bound, and the yield happens before `:172`'s next clock
  line.
- `agent.log:291-292` — the planner's script (`64b15e69`) is bound at `day_time=13912`.
  From there to the end of the log it prints the clock every tick and never reports a
  result and never dispatches an IDLE.

So r12s1 was a script that finished its night on tick 1 and then waited out the rest of
the world's night without reporting, then timed out. It was not earlier on the same log:
the script sha differs (`ed6f5db3` vs `64b15e69`), the phases differ (day `13832` vs
night `13912`), and the yield reason differs (spin, not idle).

Replay of the rev's own state machine over that log:

    INSTANCE under the spec's claimed premise -> {'ticks': 1, 'exempt': 0, 'hits': 0}
    COUNTERFACTUAL (silent IDLE x5)            -> {'ticks': 5, 'exempt': 0, 'hits': 1}

One idle dispatch cannot reach a five-tick bound. The failure the sentence names has
no instance in the artefact it names.

This matters beyond the wording: mutual-spec agreement does not test a clause against
its counterfactual. The r11s1 paragraph two lines above shows the discipline — it says
what must differ is the script's report, not the absence of a yield — and this sentence
contradicts it by claiming the fix actually occurred in r12s1.

**Required:** either cite the trial that really yielded a script at five idle ticks
(the spec has not named one, and `30149b3`'s message and the lead's ruling both assert
that happened for script 1 — if that is from a log, point at it and quote the line), or
drop the r12s1 attribution and restate the requirement on its own terms without a
trial instance it does not have.

---

## BLOCKER 2: the scenario claims the opposite of what its test asserts

`spec.md:585-587`, Scenario "A wait that is reported alongside a non-awaited IDLE is
still a wait":

> AND the idle run is reset on each such pass **and the pass returns immediately**,
> exactly as the silent reported-wait case does, so the idle bound is never reached
> while the script keeps reporting that it is waiting
> AND a test asserting this reddens if such a pass **accrues toward the idle bound
> instead of returning**

Test: `agent/test_agent_script_branch.py:3632`
`test_an_idle_that_reports_a_wait_never_accrues`, whose own docstring says KILLS
"making an idle+wait tick accrue toward `SCRIPT_IDLE_MAX`".

Mutation, per the table above:

- mutant 1 (accrue, return kept): **reddens** — this is what the test pins.
- mutant 2 (reset kept, return deleted — the pass no longer "returns immediately"):
  **stays green**.
- mutant 2b (no reset, no return): **stays green**.

The scenario's first bullet ("the pass returns immediately") and its last bullet ("a
test asserting this reddens if such a pass ... instead of returning") both name the
return as the thing under test. The test does not pin the return at all. An archive
reader comparing the scenario to the suite would expect a red that does not exist.

The requirement body at `:486-488` states it correctly — "the run is reset and the
bound is not reached" — so this is the same shape as the `30149b3` finding: body and
scenario disagree, and the scenario is the one that overclaims.

**Required:** make the scenario say what is actually pinned (the reset / no accrue), or
add a test that genuinely reddens when the return is removed (trace text or
`_hold_script_result` would be the observable), or drop the "returns immediately"
language from the scenario. Do not leave the assertion pointing at a behaviour no test
covers.

---

## Not a finding, recorded so the next reader does not repeat it

- My first read of `agent.log` looked for the harness's consumed-result lines and found
  none; that is because this trial's two scripts each ended in **no result at all** on
  the phase they were in, which is itself the r12s1 diagnosis. It is not evidence of a
  logging gap in this rev.
- `test_l3_planner` does not exist in this tree; the planner modules are
  `test_l3_script_path`, `test_l3_fallback_prompt`, `test_l3_path_per_bot`,
  `test_l3_frontier_arm`. My earlier review of `30149b3` cited "113 OK" for
  `test_l3_planner` — that module name was mine, not the tree's. Corrected there.
- No trial has been run on `b6855f0`; nothing here says a night was survived.

# Review: 30149b3 — survive_night: per-tick result log, consumer lines, IDLE+wait exemption

- Row: `qitem-20261210132143-0d5147783e66e47b` (duplicate `qitem-20261210132141-2bae38b7f59a9f50`
  closed `superseded` — same handoff, same rev, one minute apart)
- Rev: `30149b3c7084dbb2430ebbc8898a5e7e1ae36a39`, parent `79d3712`, HEAD == origin at review time
- Reviewed in a detached worktree at the rev (`~/minecraft-wt-qwen/rev-30149b3`, 35 files under
  `agent/testing/`), not in my review branch
- Verdict: **CHANGES NEEDED** — one spec blocker, two spec gaps. Code: no blocker found.

## What holds up (driven, not read)

**The exemption and its bound.** The new branch at `agent/agent.py:4477-4494` runs before the
dispatch-reset at `:4499`, so the idle run accrues instead of being zeroed. Driven through the real
`_run_script_tick` with a script that is produced by the real translate+bind path
(`{"kind": "IDLE"}`), not a hand-written fixture:

| ticks | yields | `_script_idle_run` |
|---|---|---|
| `SCRIPT_IDLE_MAX - 1` = 4 | 0 | 4 (accrued, not reset) |
| 5 | 1 | 0 (restarted before the yield) |
| 6 more (11 total) | 2 | — |

**The branch is live, not inert.** The new block sits inside `if actions:` (`agent.py:4453`), so it
is unreachable for a tick that dispatched nothing; a silent waiting tick is still handled by the
older branch at `:4419`. The two cannot shadow each other, which is why the new one has to be
tested on an `actions`-non-empty tick — and it is (`_idle_script` builds the action through
`translate_runner_actions` + `bind_actions` and asserts `bound == [{"kind": "IDLE"}]`).

**The verdict gate is real.** `_reported_a_wait` goes through `result_verdict`, so `done: true` and
plain text do not accrue; two subtests cover both.

**The consumer lines fire.** Driven on the real `_maybe_plan_on_result` for a held `done` result:
`[Scout/result] consumed done result for goal 'goal-1'`, and the goal closed. The `delivering` and
`dropped: goal changed` lines predate this change; the empty-slot and planner-running lines are new
and are the two that were silent for all of r12s1.

**Mutants (my own, on a scratch copy, `cmp`-restored):**

| mutant | result |
|---|---|
| drop the reset-before-yield | 1 red (`test_an_unbounded_wait_still_yields_eventually`) |
| remove the word `consumed` from the new line (revert to what I first suspected) | 1 red (`test_a_consumed_result_names_the_goal_it_was_matched_to`) |
| remove the `_reported_a_wait` gate from the new branch | 2 red (both subtests) |

The second one matters: I first read the test as asserting a pre-existing line and would have
called it vacuous. It does not, and the mutant proves it.

**Suites at the rev:** `test_agent_script_branch test_script_tick test_script_planner_parity`
= `Ran 243 tests … OK`, rc=0. `openspec validate survive-night-reachable --strict` valid, rc=0.

## BLOCKER — the new bounds clause contradicts its own scenario

`spec.md:467-481` (added by `79d3712`) is a new normative clause inside
"Requirement: A bound script keeps running until it reports done". It says, in full:

> …the script idled for five ticks, was yielded with "the same action completed 5 times in a row"
> (`:180-199`), the orchestrator re-planned with zero subtasks, and the trial timed out at 865.2 s.

The clause describes the r11s1 outcome as **the failure this clause prevents**. It is now the
**required behaviour**: the two scenarios added by this rev (`spec.md:570-587`) say the same
five idle ticks MUST yield the goal — for the exact shape in that paragraph, a script that sends
`IDLE` while waiting.

The two are not reconcilable as written:

- If the clause's wording is the part that is right about the r11s1 shape, then the new scenarios
  describe a regression.
- If the new scenarios are right (and the code, the tests, the lead's ruling and the mutant evidence
  all say they are), the clause sentence must say so, naming that the *yield* is intended and that
  the difference from r11s1 is what the script reports (`done:false` + reason) and the log that now
  proves it — not the absence of a yield.

I am not asking for a judgment call about whether yielding at five is correct; the lead ruled and
the scenarios pin it. I am asking that the paragraph added in the same change not keep calling that
outcome the failure.

**Why `validate --strict` did not catch it.** The change is under `## ADDED Requirements` and is
unarchived, so the carry-check never fires and the body is not compared to the scenarios. rc=0
means only that the delta parses. This has to be read. (Same structural reason as the earlier
`9984f0b` placement finding.)

## Gap 1 — the per-tick result requirement names the goal id, the tick line does not carry it

"Requirement: A script tick records the result the script returned" (`spec.md:609-615`) requires,
per tick: `done`, the reason text, **and the goal id the result will be held under**. Its scenario
(`:624`) repeats all three.

The goal id is printed one path over — by the consumer, `agent.py:1357`. Driven:

```
[Scout/script] result: done=True ok=True reason='survived the night'     <- no goal id
[Scout/result] consumed done result for goal 'goal-1'                   <- goal id here
```

Two paths never reach the consumer: the empty slot (`agent.py:1331` prints `idle: slot empty` and
returns) and the planner-running hold (`:1335`). On those, the tick line has no goal id anywhere.
Since the hold is a normal state for a waiting script, that is a reachable absence, not a corner.

The `_log_script_result` docstring states this deliberately: "The goal id is NOT logged here:
ScriptTick does not own the goal. The agent's consumer logs it, where it is actually resolved."
That is a sound design argument, and it is the spec sentence that has to move to match it (or the
line has to carry the id). Either is fine; they cannot stay as they are.

## Gap 2 — "for every such early return" does not cover the consumer's early returns

"Requirement: A result discarded before it is held is reported" (`spec.md:633-639`) requires one
line "for every such early return". Three of the consumer's five returns print lines that generic
`/result]` assertions accept, but do not say *what* fired:

| line | says |
|---|---|
| `idle: slot empty` | what, not which check |
| `held: planner already running` | what, no goal id |
| `dropped: goal changed` | what, no goal ids |
| `consumed …` | goal id |
| `refused by caps: {reason}` | which check |

The scenario at `:653` requires the line to name "the check that declined"; the requirement body
wants "the goal ids involved". Three tests in `TheResultConsumerIsNotSilentTest` assert only
`assertIn("/result]", text)`, which passes on any line with that prefix — including a line that
named neither. So the requirement body is stricter than the code and looser than any test.

I have not driven these three as defects in behaviour — they are honest lines. The finding is that
the spec says more than the change does, and the tests would not notice the difference.

## Minor

- The new scenario's `- AND the idle run restarts from zero` says nothing about *where*. The
  restart is before the yield (`:4490`), and that order is what the scenario's own "one further
  period yields once more" depends on. My mutant shows the distinction is tested, so the wording
  could say "before the yield" to match what is pinned.
- `AnIdleOnlyTickThatReportsAWaitIsAReportedWaitTest`'s docstring (`test_agent_script_branch.py:3569`)
  quotes a spec requirement — "A tick that only idles and reports a wait is a reported wait" —
  that does not exist in the spec. The scenarios are additions to "A bound script keeps running
  until it reports done". Quoted text reads as quotation; drop it or quote the real header.
- I could not independently confirm two of the builder's operational claims: the r11s1 log at
  `/tmp/eval-trial-logs/r11s1-survive_night/agent.log` (`:180-199`) is not in my worktree, and I did
  not re-measure `865.2 s`. The spec cites both, so whoever archives the change should confirm the
  path exists on the machine that will read it.

## Not established

- **No trial on this rev.** Dawn is still unproven on a built image; every finding here is about
  the code and the spec, not about whether the night is survived.
- **The full suite was not run.** Affected modules only (243, rc=0). The earlier full-suite figures
  for this branch (parent 1385 / rev 1392, one environmental `dashboard`/uvicorn error at both) are
  from `9984f0b` and do not transfer to this rev.

## Scope checks I ran because the row claimed them

- `not_awaited_idle` defaults `False`; the planner (`agent.py:2642`) and L1 (`:5107`) call sites
  pass no flag, so only the script path takes the no-poll branch.
- The spin counter is untouched by the new exemption: a tick that only sends `IDLE` accrues to the
  idle run, and the spin path at `:4525` needs `ran_keys`.
- All logging is read-only; nothing printed is fed back into the script envelope.

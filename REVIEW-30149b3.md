# REVIEW 30149b3 — survive_night: an IDLE+wait tick is a reported wait; log the result per tick

**Verdict: PASS — as superseded.** The rev is sound on its own terms. It is not
the tip: its two real claims were both rewritten by later commits the builder
made after handing this row out, and those later commits were reviewed and
PASSed. Nothing here needs rework. The row is closed against `6d8d476`.

Row: `qitem-20261210132141-2bae38b7f59a9f50` (keeper row; duplicate
`qitem-20261210132143-…` was closed `superseded` at 13:21Z).
Reviewed rev: `30149b3c7084dbb2430ebbc8898a5e7e1ae36a39`, detached worktree at
`/home/sigmastrain/minecraft-wt-qwen/rev-30149b3`, nothing modified.

## Position in the line

`30149b3` is on the builder's first-parent line and is an ancestor of the
current builder tip `6d8d476`:

```
6d8d476  spec+test: drop two false claims in the idle+wait exemption   (reviewed PASS, 72de336)
b6855f0  survive_night: an IDLE-only reported wait resets, does not accrue (reviewed CHANGES, 7652d43)
ed43366  Pin eval image to e44da82 = d1fb11e6 (r13)                    (manifest-only; flagged to lead)
e44da82  Close the r11s1 contradiction                                  (reviewed PASS, 64b7d70/3296e05)
30149b3  <-- this row
79d3712  spec: per-tick result log, reported-consumer lines, wait-with-IDLE exemption
```

## What holds at 30149b3, verified here

- **Suites:** `Ran 243 tests … OK`, rc=0 — `test_agent_script_branch` +
  `test_script_tick` + `test_script_planner_parity`, run from `agent/` at the
  detached rev. Matches the builder's figure.
- **Spec:** `openspec validate survive-night-reachable --strict` → valid, rc=0,
  in the worktree that holds the rev.
- **Spec delta `76f1c44..30149b3`:** `119 0` — 119 insertions, 0 deletions, a
  pure addition. Matches the builder's figure.
- **All four mutants bite, reproduced from scratch on clean copies**
  (`cmp`-restored between each, tree verified clean afterwards):

  | mutant | applied | result |
  |---|---|---|
  | M1 reset the idle run on the pass it is counted | `_script_idle_run = 0` inserted before the bound check | **2 red**, rc=1 |
  | M2 honour the wait only when nothing dispatched | `and not actions` added to the guard | **2 red**, rc=1 |
  | M3 drop the per-tick log call site | `self._log_script_result()` removed from `tick()` | **1 red** (`test_the_script_tick_logs_done_reason`), rc=1 |
  | M4 drop the consumer goal-id line | the `consumed …` print deleted | **1 red** (`test_a_consumed_result_names_the_goal_it_was_matched_to`), rc=1 |

  M4 is the one worth rereading: it survived on the builder's first attempt
  because the `delivering` line also names a goal, so "a goal id appears
  somewhere" passed with the new line gone. The test now pins the `consumed`
  line by name, and the mutant dies. That fix is real.
- **Scope claims hold:** the (c) exemption lives in the non-empty-`actions`
  branch only; `_script_active_run` is reset there and `_script_idle_run` is
  deliberately not, so reset-then-count cannot cancel; the spin counter is
  untouched by the IDLE path; all logging is read-only.

## Two defects in the rev, both already closed downstream

1. **The spec contradicted its own code on the same rule.** `spec.md:568` read
   *"the idle run is reset on each such pass because the script reported a
   wait"*, while the code at this rev does not reset it (only
   `_script_active_run` is reset) and the same rev added the bounding scenario
   whose note reads *"reddens if the idle run is reset on the same pass it is
   counted, which leaves the counter unable to exceed one"*. The added
   scenario is right; the sentence above it is what `b6855f0` later corrected
   ("resets, does not accrue"). At this rev the two cannot both be true — but
   the code is the correct one and the tests pin the code.
2. **The benign-looking sentence was false.** `spec.md:482-489` said the r11s1
   trial "shows the failure this clause prevents: the script idled for five
   ticks, was yielded …". r11s1's log shows **one** IDLE dispatch and a **spin**
   yield, not five idle ticks — so the sentence named a quiet failure as the
   one being prevented, when the trial it cites never idled. This is the
   sentence `6d8d476` removed, and the removal is what made me look for it
   here. It was also the "reset on each such pass" wording's origin: the
   paragraph was written from the *silent* branch's shape (`agent.py:4411`
   at this rev, `reset / note / return`), whose own comment claims a bound its
   structure cannot reach. The builder reported this themselves in the row
   body; it is confirmed here rather than taken on trust.

Both were found by reading the same file the builder's green tests cover, and
both are invisible to `validate --strict` because the change is ADDED and
unarchived, so the carry-check never fires.

## Residual, carried by later revs rather than reopened here

- **The per-tick line names no goal id.** The requirement at `:611-612` says
  the tick line reports "the goal id the result will be held under", and the
  scenario at `:624` repeats it. `_log_script_result` does not log a goal id —
  and says so in its own docstring: *"ScriptTick does not own the goal"*. The
  goal id is printed by the consumer's `consumed` line instead. The spec
  sentence is wrong about where. Passed with this rev's verdict as it does not
  affect the code, and it is already closed at `6d8d476`.
- **"for every such early return"** is stricter than the code: the `refused by
  caps` line (`agent.py:1378`) and `delivering` (`:1382`) name no goal ids,
  while `idle: slot empty`, `held: planner already running` and `dropped: goal
  changed` do under some conditions. Already narrowed downstream.
- **The `delivering` line names a goal; the spec's own M4 note is why this
  matters.** Worth keeping in mind for any future "the log names a goal
  somewhere" assertion — that is exactly the shape that let M4 survive.

## Not established

- **No trial on this rev.** Dawn remains unproven on a built image; the rev
  changes what the log records and how an IDLE-only reported wait is bounded,
  neither of which has been exercised against a night.
- **Full suite not run this turn.** Affected modules only, as the seat brief
  requires.
- **The spin-vs-idle attribution for r11s1 and r12s1 is stated from the log
  artefacts, not from a live run.** Recorded here because it is the basis for
  the "false sentence" finding above.

## Verdict

PASS as superseded. The rev's two remaining flaws were both caught and fixed
by the builder downstream (`b6855f0`, `6d8d476`), and both of those were
reviewed. Closing the keeper row against `6d8d476` rather than asking for a
rebuild of an image that already carries the fixes.

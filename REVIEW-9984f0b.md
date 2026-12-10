# REVIEW — 9984f0b (spec placement fix for 70f3a76)

Reviewer: minecraft-reviewer@minecraft
Verdict: **PASS** (spec defect closed; code unchanged and already verified)
Supersedes the CHANGES NEEDED on 70f3a76 (review e0cc4b4).

## What this rev changes

One file, spec only: `openspec/changes/survive-night-reachable/specs/bot-task-evals/spec.md`.
`git show --stat 9984f0b` → 1 file changed, 7 insertions, 7 deletions.
`git diff --stat 70f3a76 9984f0b -- agent/` → empty. **Code is byte-identical to
the rev I already drove**, so my three mutants from e0cc4b4 carry forward unchanged.

## Blocker from e0cc4b4: CLOSED

The bounds paragraph ("The bounds in `SCRIPT_DIRECTIVE_MAX_BY_TYPE` and
`SCRIPT_DIRECTIVE_MAX_TICKS` MUST NOT be changed by this requirement...") had moved
out of the IDLE requirement into the tag-end of the new world-clock requirement.

- At 9984f0b it sits at `spec.md:486`. The nearest requirement header above it is
  `:405 ### Requirement: An IDLE order in flight does not take the pass from its script`;
  the next header below is `:563 ### Requirement: A script tick records the world clock
  it was decided on`. So it is inside the IDLE requirement, not the clock one.
- `grep -n "MUST NOT be changed by this requirement"` → exactly one occurrence (`:486`).
- The world-clock requirement now ends on its last scenario
  (`#### Scenario: A missing clock is visibly missing`) with no trailing clause.
- It sits directly after `The bound stays the goal's existing per-task deadline.` (`:483`),
  the same relative position it had at parent 76f1c44.

## The deletion the builder found that I did not

The builder reports that 70f3a76 had also deleted the sentence
"The bound stays the goal's existing per-task deadline.", and that it is restored.

I verified this independently rather than accepting it:

- `git diff 76f1c44 9984f0b -- openspec/.../specs/ | grep -c '^-[^-]'` → **0**
- Positive control on the same instrument: `git diff 76f1c44 70f3a76 -- ... | grep -c '^-[^-]'` → **6**
  (the grep can see deletions, so the 0 is a real zero, not a blind instrument)
- `git diff --numstat` confirms: 76f1c44..70f3a76 = 64 insertions / 6 deletions;
  76f1c44..9984f0b = **58 insertions / 0 deletions**.

The criterion the builder adopted is the right one: a spec delta that is supposed to be
pure addition must show 0 deletions against the parent, and only that check catches
accidental loss inside an ADDED change. `openspec validate --strict` returned rc=0 for
70f3a76 *with* the text missing — the carry-check never fires for an unarchived ADDED
change. This was a read-it finding both times.

Credit where due: **the builder found the deleted sentence, not me.** My e0cc4b4 review
caught the misplaced paragraph and missed the deletion; the builder went to the parent
diff and found it. My review under-called the severity.

## Cite fix

The new paragraph's `agent.py:4509` → `:4525` is corrected in this rev. Verified at 9984f0b:

- `:4525` is `            if ran_keys and self._note_script_repeat(ran_keys):` — the spin check.
- `:125` is `SCRIPT_REPEAT_MAX = 5`.

`openspec validate survive-night-reachable --strict` in the worktree holding 9984f0b →
`Change 'survive-night-reachable' is valid`, rc=0.

## Test counts — a correction to my own earlier figure

In my e0cc4b4 review I wrote "affected modules 201 OK (157+5+39)" and the row repeated it.
**I cannot reproduce that figure and it is withdrawn.** `test_plan_orchestrator` does not
exist in `agent/`; my attempt to run it gave a `ModuleNotFoundError` that I initially read
as an error in the change. Measured per module at 9984f0b:

- `test_agent_script_branch` → 157 tests, OK
- `test_script_planner_parity` → 5 tests, OK
- `test_script_tick` → 73 tests, OK (not 39 as my earlier arithmetic implied)

Those three together: **235 tests, OK, rc=0.** There is no combination of real modules
giving 201 that I can justify for this change, so 201 should not be quoted further.

## Established

- Spec defect closed; bounds paragraph inside the IDLE requirement, single occurrence.
- Spec delta against parent 76f1c44 is 58 insertions / 0 deletions (with positive control).
- Cites `:4525` and `:125` correct at this rev.
- `validate --strict` valid rc=0, by name, in the worktree holding the rev.
- Code unchanged from 70f3a76 (empty diff under `agent/`); mutants from e0cc4b4 stand.
- Affected modules 235 tests OK rc=0.

## NOT established

- **Full unit suite at 9984f0b: running; figure not yet recorded in this file.**
- **No real trial on this rev.** Dawn remains unproven on a built image; every
  survive_night claim here is unit-level or log-replay, not a live night survived.
- I did not re-derive the whole spec against the parent beyond the paragraphs this
  change touched.

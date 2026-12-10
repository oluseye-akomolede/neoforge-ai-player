# Tasks

## 1. Spec first
- [x] 1.1 Proposal + delta: `l3-spec-driven-planning` MODIFIED "Clarify or Refuse Instead of Inventing" (bounded interpretation of an undelineable place; all live scenarios carried).
- [x] 1.2 `openspec validate bounded-interpretation-of-vague-orders --strict` passes.

## 2. Prompt rule
- [ ] 2.1 In the plan prompt (`l3_planner.py`), extend the answerable-order rule: a place the bot cannot delineate is read as a bounded neighbourhood of its own position, with the radius stated to the player. General wording only.
- [ ] 2.2 Confirm by grep that the rendered prompt contains no eval task name, no `task_suite.py` order text, and no `island`. Record the command and its output in the tick.
- [ ] 2.3 Keep the boundaries: indeterminate subject still clarifies, impossible still refuses.

## 3. Tests
- [ ] 3.1 A prompt test asserts the rendered plan prompt carries the place-bounded rule and none of the forbidden strings.
- [ ] 3.2 A planner test drives an order naming an undelineable place with a determinate subject and asserts no clarify; a mutant that removes the new rule reddens it.
- [ ] 3.3 A control test asserts a genuinely indeterminate order still clarifies, so the new rule did not become a blanket no-clarify.

## 4. Close out
- [ ] 4.1 Run the affected suites locally, bounded (`nice -n 19`, `ulimit -v 4194304`), and record the counts.
- [ ] 4.2 Reviewer PASS against this spec.
- [ ] 4.3 Note on row `qitem-20261209045052-f82d8ac1ae898038`.

## 5. M1s: promote a structured default reading (2026-12-10, lead pick M1 structured)
- [ ] 5.1 Delta: the clarify object gains an optional `default_reading: {what, bound}`; the seam promotes it once; refuse and no-default clarifies unchanged; terrain summary logged once per call; the no-default class documented as unfixed by design.
- [ ] 5.2 Prompt: the clarify example shows filling `default_reading` when a safe finite reading exists and leaving it out when none does. General wording only; no order text.
- [ ] 5.3 `PlanClarification` carries `default_reading` (validated: both non-empty strings, else absent).
- [ ] 5.4 Orchestrator: at the decline seam, clarify + present reading -> one re-call with the reading as the stated premise; subtasks run and the choice is said in chat; else today's failed-plan path unchanged.
- [ ] 5.5 No mechanism parses/matches the reason text to recover a reading.
- [ ] 5.6 One info log line per plan call reporting the local terrain summary (or that it was unavailable).
- [ ] 5.7 Mutants: (a) drop the promotion -> an r17o1-shaped clarify with a default reading fails again; (b) ignore the field -> red; (c) a refuse carrying the field must still fail; (d) a clarify without the field must still ask.
- [ ] 5.8 Affected suites locally, bounded; record counts. Reviewer PASS.

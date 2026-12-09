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

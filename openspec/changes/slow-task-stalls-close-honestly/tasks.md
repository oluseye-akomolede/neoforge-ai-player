# Tasks

## 1. Spec first
- [x] 1.1 Write the change (proposal + spec delta for the three modified requirements of `l3-spec-driven-planning`), scenario per cause, base scenarios carried.
- [x] 1.2 `openspec validate slow-task-stalls-close-honestly --strict` passes.

## 2. R1 — a trailing stand-by step closes once the work is done
- [x] 2.1 Add a predicate that a subtask has "no work of its own": all directives IDLE, or its dispatch produced no `Directive sent` and returned a failure string (`unknown_kind` refusal, `DISPATCH_ERROR`, or a `FAILED ...` from the dispatch call).
- [x] 2.2 In `_step`, when a subtask has no work of its own AND every earlier subtask is `complete`, close it: announce through the existing chat path if the text asks, mark complete, advance, write the plan. Do not retry, do not replan.
- [x] 2.3 Guarantee the rule cannot fire when an earlier subtask is not complete — a dispatch error on real work must still fail honestly through the existing attempts/replan path.
- [x] 2.4 Keep the existing IDLE-only guard at its current behaviour (it is the all-IDLE special case of 2.2; collapsing it into 2.2 is fine if the all-IDLE tests still bite). Done: the IDLE-all case is the first branch of the same close, and test_dispatch_must_start cases 1-4 still pass.
- [x] 2.5 Tests: drive the real `_step` for each of A1 (unknown-kind CHAT trailing step), A2 (`FAILED`/no-directive trailing step), the unmet-earlier-work control, and the dispatch-error-on-real-work control. Each was run against a mutant; all four mutants reddened the suite. In `test_dispatch_must_start.py` cases 5a-5f.

## 3. R2 — criteria never demand air at unbreakable cells, and the D2 gate sees them
- [x] 3.1 Excuse the unbreakable cell at EVALUATION time rather than skipping it at derivation: in `criteria_eval._eval_clause`, a clause wanting `air` at a cell that reads unbreakable is satisfied-by-nature (the bot cannot change it), and every breakable cell is still judged. Implemented here, not in `_derive_build_criteria`, because unbreakableness depends on live world state (the same box is breakable in one dimension and roofed in another) and only the evaluation read knows it. Deviation from the original 3.1 wording, recorded for the reviewer.
- [x] 3.2 The "verify in the box's own dimension" half is NOT implemented as a dimension-carrying read: the mod's `bot.blockAt` is level-scoped (`player.level()`), and adding a dimension argument is a mod change. Instead the evaluation reads exactly where the bot is, which is the same dimension the box was grounded in — so a Nether box is judged on Nether blocks consistently. What was actually wrong was that the box was grounded in the WRONG dimension (no return teleport from the Nether), which is planner/return-teleport work the lead scoped out (row 8be7d12a). Recorded here so the reviewer can check the reasoning rather than assume a fix exists.
- [x] 3.3 Extend the D2 impossible-criterion gate so an in-world unbreakable cell is recognised (it previously covered only out-of-world `void_air` positions). Now `_criterion_impossible` returns a reason when an `air` clause targets a cell reading bedrock/barrier/etc.
- [x] 3.4 Tests: a clear whose top layer sits on unbreakable cells still completes (`test_clear_volume`); a breakable block still fails it; a non-air want at an unbreakable cell is not excused; the D2 gate reports an in-world unbreakable cell and still reports void. Each reddens on its named mutant.

## 4. R3 — a truncated replan does not kill the plan
- [x] 4.1 Raise `call_replan`'s budget from a literal 384 to `_REPLAN_NUM_PREDICT = 768`, following the measured precedent recorded for `_PLAN_NUM_PREDICT` (thinking blocks are not stripped by the gateway and consume the budget). 768 is the EXEC call's budget, the nearest peer shape (a replan reply is one Subtask). The number and its evidence are recorded in a comment at the constant.
- [x] 4.2 Handle a length-truncated replan reply as "no replacement produced": `_replan` now catches `l3_planner.TruncatedAnswer`, fails the plan cleanly, and does not let the exception escape to the evaluator ("crashed:"), which is what stalled the trial to its deadline.
- [x] 4.3 Tests: a truncated replan does not raise and ends the plan as failed; it spends no replan or attempt. Both redden on the mutant that removes the `except TruncatedAnswer` clause.

## 5. Close out
- [x] 5.1 Run the affected suites locally, bounded (`nice -n 19`, `ulimit -v 4194304`), and record the counts. 135 tests across 7 suites, 0 failures.
- [ ] 5.2 Reviewer PASS against this spec.
- [ ] 5.3 Tell the lead the change is ready for an image build (work row c8a2fa46).
- [ ] 5.4 After the lead's image: run only build_hut, smelt_iron, mine_stone 5x each, one pod at a time, and report per-trial against the TABLE numbers.

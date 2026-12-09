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
- [x] 3.2 The "verify in the box's own dimension" half is NOT implemented and is NOT shipped as a guarantee: the requirement body marks it DEFERRED. The mod's `bot.blockAt` is level-scoped (`player.level()`), and adding a dimension argument is a mod change. So the block-at evaluator reads the cell where the bot stands; if the bot is not in the box's dimension it reads the wrong blocks. The two build_hut failures did not need it — there the bot went to the Nether for quartz and never returned, so the box was grounded and read in the same (Nether) dimension, self-consistent, and failed only on the Nether bedrock roof (handled by 3.1). The underlying defect is the missing return teleport: planner work, proposed to the lead separately. PROPOSAL ONLY, not a scoped row — an earlier draft of this file cited a row id that does not exist, which was an error.
- [x] 3.3 Extend the D2 impossible-criterion gate so an in-world unbreakable cell is recognised (it previously covered only out-of-world `void_air` positions). Now `_criterion_impossible` returns a reason when an `air` clause targets a cell reading bedrock/barrier/etc.
- [x] 3.4 Tests: a clear whose top layer sits on unbreakable cells still completes (`test_clear_volume`); a breakable block still fails it; a non-air want at an unbreakable cell is not excused; the D2 gate reports an in-world unbreakable cell and still reports void. Each reddens on its named mutant.

## 4. R3 — a truncated replan does not kill the plan
- [x] 4.1 Raise `call_replan`'s budget from a literal 384 to `_REPLAN_NUM_PREDICT = 768`. Measured, not guessed: across 105 replan calls in the r3/r4 logs the 103 completed calls returned `eval_count` 7..288 (median 75, p90 137), so 384 was already ample for a normal replan; 768 is 2.7x the largest completed reply. The two calls that hit the cap (build_hut r4q1/r4q5) were the only two with `prompt_eval_count` 6089/6092 against ~500-680, i.e. a prompt-size failure, not a budget one, and their reasoning was `None` — so the thinking-block precedent recorded for `_PLAN_NUM_PREDICT` does NOT apply here. The budget rise is defence in depth; the lever that removes the cause is the prompt bound in 4.7.
- [x] 4.2 Handle a length-truncated replan reply as "no replacement produced": `_replan` now catches `l3_planner.TruncatedAnswer`, fails the plan cleanly, and does not let the exception escape to the evaluator ("crashed:"), which is what stalled the trial to its deadline.
- [x] 4.3 Tests: a truncated replan does not raise and ends the plan as failed; it spends no replan or attempt. Both redden on the mutant that removes the `except TruncatedAnswer` clause.

- [x] 4.6 Lead review of 7ff54e2 (A): the dispatch-never-started close now requires a reason beyond "earlier steps done" — the step's directives were never work (empty, all IDLE, or kinds outside both vocabularies) OR the step's own criteria already evaluate True. A never-started trailing MINE/CRAFT/PLACE fails honestly instead of closing as complete. Mutant test asserts a trailing MINE that never starts does NOT close.
- [x] 4.7 Lead review of 7ff54e2 (B): `_REPLAN_NUM_PREDICT` set from measurement, not guessed. 105 replan calls across r3/r4: successful `eval_count` 48..288 (max 288, median 75); the only 2 failures (build_hut r4q1/r4q5) had `prompt_eval_count` 6089/6092 vs ~550-680 for successes and hit the 384 cap, `done_reason=length`. 768 is 2.7x the observed max. The failed subtask's error text is bounded on the replan prompt (`_bound_error` in `_compact_subtask`) so one huge error cannot blow the budget again. `TruncatedAnswer` is caught so a truncated replan fails the plan cleanly.
- [x] 4.8 `_UNBREAKABLE_BLOCKS` widened to the omitted hardness-(-1) blocks; test asserts an explicit list (not the set itself, which cannot see an entry go missing).

## 4b. Trailing IDLE after real work (2026-12-09, mine_stone r5q1/r5q5, d709bb1)
- [x] 4b.1 `_step` strips TRAILING `IDLE` directives from a step that is not IDLE-only, so `[CHANNEL, IDLE]` dispatches the CHANNEL and is then judged, instead of dispatching an IDLE that never returns and dying at the 618 s deadline. Scenario (a).
- [x] 4b.2 The work directives still dispatch and the step is still evaluated: a CHANNEL that fails or never starts fails the step honestly, no closing on an IDLE that was never dispatched. Scenarios (b) and (c: IDLE-only unchanged).
- [x] 4b.3 Tests drive the real `_step`. Mutants killed: never strip (4 checks), strip any IDLE anywhere (1), compute but not apply (4). One equivalent mutant recorded rather than claimed: bypassing the IDLE-only guard leaves an all-IDLE step closing through the existing no-directives path with the same outcome, so no test can separate them.

## 5. Close out
- [x] 5.1 Run the affected suites locally, bounded (`nice -n 19`, `ulimit -v 4194304`), and record the counts. 135 tests across 7 suites, 0 failures.
- [ ] 5.2 Reviewer PASS against this spec.
- [ ] 5.3 Tell the lead the change is ready for an image build (work row c8a2fa46).
- [ ] 5.4 After the lead's image: run only build_hut, smelt_iron, mine_stone 5x each, one pod at a time, and report per-trial against the TABLE numbers.

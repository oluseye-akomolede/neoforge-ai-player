# Slow tasks finish — or fail honestly — instead of stalling

## Why

Three eval tasks are bimodal: every pass is fast, every fail sits on the trial
deadline. That is a stall, not a slow task, and it makes the score swing run to
run. Read from the trial logs (rerun3 + rerun4), there are three distinct
causes.

**Cause A — a trailing stand-by step loops after the goal is met.**
Every failing `smelt_iron` plan has a subtask 2 that evaluates False while
subtask 1 (the work) is True; every passing plan either has one subtask, or a
subtask 2 that is IDLE-only and closes at once (`subtask 2 is IDLE-only:
completing at once`, r4q1 smelt log:79). Two sub-shapes:

- *A1, unknown kind.* r4q2: `subtask 2 not dispatched, unknown kind CHAT
  (kinds=['CHAT'])` x3. The planner emitted a trailing say-step as `CHAT`,
  which is in neither `AGENT_SIDE_KINDS` nor `MOD_DIRECTIVE_KINDS`
  (`action_binding.py:29-50`), so it is refused, retried and re-planned until
  the deadline.
- *A2, dispatch that never reached the mod.* r4q5 and r3q3: for subtask 2 the
  log shows the L3 EXEC call and then straight to `criteria: False
  (result_text) — last directive result contained failure token`, x3, with no
  `Directive sent` line. `_strategy_result_text` (`criteria_eval.py:336`)
  returns None on empty text, so a `result_text` verdict requires a non-empty
  string: it is a dispatch-layer failure string (`DISPATCH_ERROR` family,
  `plan_orchestrator.py:597-603, 828`), not a mod result. It loops the same
  attempt → replan → deadline path.

The existing IDLE-only guard (`plan_orchestrator.py:752`) fires only when *all*
directives are IDLE. A1 and A2 both miss it, so a trailing step with no work
left in it still holds the plan open for the full directive timeout.

**Cause B — a clear is verified against cells that can never be air, in the
wrong dimension.** `build_hut` fails only in the two trials whose bot ended in
`minecraft:the_nether` (r4q1 840.3 s, r4q5 836.0 s; `end_state.bot_pos`
dimension `the_nether`, inventory `quartz_block:100 quartz:25`). r4q1 log:81 is
the bot's **own** TELEPORT to the Nether for quartz: TELEPORT(x 0,y 70,z 0,
dimension the_nether) → MINE nether_quartz_ore → CRAFT quartz_block 100 →
subtask 1 passes. There is **no return teleport**. Subtask 2's BUILD clear at
`(0,118,0)` is therefore executed and verified **in the Nether**, where y=124 is
the Nether's bedrock roof, so
`block at (0,124,0) is minecraft:bedrock (wanted minecraft:air)` can never
pass; three attempts, then a replan. Two defects are visible here: the criteria
demand air at an unbreakable cell, and a box grounded in one dimension is
verified in another. (The eval world is `minecraft:normal`, seed 20261130;
`reset_arena` places no blocks. Nothing in the harness puts bedrock at y=124 —
this is bot behaviour plus criteria, not world setup.)

**Cause C — an oversized replan prompt exhausts the reply budget and kills the
plan.** r4q1 log:111-113: `L3 REPLAN call — subtask 2 (attempts=3)`,
`eval_count=384`, then `crashed: call_replan hit the token limit before
finishing (done_reason=length, eval_count=384)`. `call_replan`'s budget is 384
(`l3_planner.py:1554`).

The measured cause is prompt size, not a thinking block. Across 105 replan
calls in the r3/r4 logs, the 103 completed calls returned `eval_count` 7..288
(median 75, p90 137), so 384 was already ample for a normal replan. The only two
calls that hit the cap — build_hut r4q1 and r4q5 — were also the only two with
`prompt_eval_count` 6089/6092, against ~500-680 for every completed call. Their
prompt carried the failing subtask's criteria error **whole**: that string is
21,950 chars on the build_hut path. A ~12x prompt is what consumed the budget.
A replan on these calls reports `reasoning=None`, so the older thinking-block
explanation recorded for `_PLAN_NUM_PREDICT` does not apply here.

The lever that actually removes the cause is bounding that error string on the
replan prompt (to 1,200 chars). The budget rise to 768 is defence in depth:
2.7x the largest completed replan observed (288). Containing the truncation is
what stops a repeat from taking the plan down.

Goal: the bot finishes the work it can finish, or fails honestly and quickly.
No timeout is raised and no grader is loosened.

## What Changes

- **R1.** A trailing step that has no work of its own (its directives are
  IDLE, or are a non-dispatchable/say-only step whose dispatch did not reach
  the mod) closes the plan at once **only when every earlier subtask's criteria
  are already True**. It says its announcement through the existing chat path,
  then completes. A dispatch error or unknown kind on a step that still has
  unmet work MUST still fail honestly — it is never closed by this rule.
- **R2.** A clear's derived criteria never demand `air` at a cell that is
  unbreakable, and a box is verified in the dimension it was grounded in. A hut
  built in the Nether MUST NOT pass on overworld coordinates, and an overworld
  hut MUST NOT be failed for Nether bedrock.
- **R3.** The replan prompt is bounded so one oversized error string cannot
  exhaust the reply budget, `call_replan`'s budget is raised to 2.7x the largest
  completed replan observed, and a length-truncated replan no longer crashes the
  plan: it is treated as a no-op that leaves the plan able to finish honestly.

Explicitly out of scope (proposed, not built here): teaching the planner to
send a return TELEPORT after a Nether excursion. Recorded as an open question
in the spec rather than widened into this change.

## Impact

- Spec: `l3-spec-driven-planning` (MODIFIED "Subtask Lifecycle State Machine"
  for R1, "Criteria Evaluation Strategies" for R2; MODIFIED "Replan on Repeated
  Failure" for R3).
- Code: `agent/plan_orchestrator.py` (R1, R2 criteria derivation),
  `agent/l3_planner.py` (R3 budget and the truncation path).
- Tests: unit tests that drive the real code paths and redden on a mutant for
  each cause, both the passing and the failing side of R1.
- Sibling: `openspec/changes/idle-only-step-completes/` is unarchived though
  its code shipped in 64eb023. R1 states the wider rule; that change is left
  untouched and flagged for archive, not edited here.

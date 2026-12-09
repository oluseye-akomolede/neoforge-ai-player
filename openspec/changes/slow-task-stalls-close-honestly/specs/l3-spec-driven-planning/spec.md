# Delta for l3-spec-driven-planning

## MODIFIED Requirements

### Requirement: Subtask Lifecycle State Machine
L2 MUST drive subtasks through this state machine:

```
pending → executing → (complete | failed)
failed (attempts < MAX_ATTEMPTS) → pending (retry)
failed (attempts >= MAX_ATTEMPTS) → triggers replan
```

`MAX_ATTEMPTS` defaults to 3.

A subtask whose directives are all `IDLE` MUST complete immediately without
dispatching them. An `IDLE` directive is a "stand by" directive that the mod's
`IdleBehavior` never finishes (its tick always returns `RUNNING`), so
dispatching one would hold the plan open until the directive timeout. When such
a subtask's text asks the bot to announce, report or tell, the bot MUST say it
through the existing chat path as the step completes. This rule is deterministic
in L2 and does not change the planner prompt.

A subtask that carries **no work of its own** MUST also complete at once, and
MUST do so ONLY when every earlier subtask of the plan has already evaluated
True. "No work of its own" means its directives are all `IDLE`, or its
directives are non-dispatchable (a directive that produced an `unknown_kind`
refusal, or a dispatch that never reached the mod and returned a failure string
such as a `DISPATCH_ERROR`). In that case L2 MUST announce through the existing
chat path if the subtask text asks it to, mark the subtask complete, advance the
plan, and MUST NOT retry or replan it.

This closing rule MUST NOT apply when any earlier subtask has not evaluated
True. A dispatch error or an unknown kind on a subtask that still has unmet work
MUST fail honestly: it keeps its attempt-and-retry behaviour, and once its
attempts reach `MAX_ATTEMPTS` it follows the replan path. The rule closes a
step that has nothing left to do; it never masks work that did not happen.

#### Scenario: Successful subtask flow
- GIVEN subtask 2 status=pending
- WHEN Phase 2 runs and L1 reports completion meeting the criterion
- THEN subtask 2 transitions pending → executing → complete
- AND `current_subtask_id` advances to 3
- AND the plan file is rewritten

#### Scenario: Retry on failure
- GIVEN subtask 2 status=pending, attempts=0
- WHEN L1 reports failure
- THEN subtask 2 transitions pending → executing → failed
- AND attempts increments to 1
- AND if attempts < MAX_ATTEMPTS, status flips back to pending for retry

#### Scenario: An IDLE-only step completes immediately
- GIVEN subtask 2 is "Announce completion in chat." and L3 returned only `IDLE`
- WHEN Phase 2 processes the subtask
- THEN the IDLE directive is not dispatched to the mod
- AND subtask 2 transitions pending → complete at once
- AND the bot says the announcement through the existing chat path
- AND `current_subtask_id` advances and the plan file is rewritten

#### Scenario: A step whose only remaining directives are IDLE closes when the work ahead of them completed (2026-12-09, mine_stone r5q1, r5q5)
- GIVEN subtask 2 holds `[CHANNEL {target: stone, count: 16}, IDLE]`
- AND L1 reports the CHANNEL COMPLETED (`items_channeled: 16`)
- WHEN Phase 2 processes subtask 2
- THEN the trailing `IDLE` is not dispatched to the mod
- AND subtask 2 is evaluated and completes once its own criteria are met
- AND the plan is not held open to the 900 s directive timeout

#### Scenario: Work ahead of a trailing IDLE that did not complete still fails honestly
- GIVEN subtask 2 holds `[CHANNEL {...}, IDLE]`
- AND the CHANNEL fails, or its dispatch never starts
- WHEN Phase 2 processes subtask 2
- THEN the trailing `IDLE` is still not dispatched, and the step fails on the
  CHANNEL's own failure, not on an IDLE that was never dispatched
- AND it is retried, and at `MAX_ATTEMPTS` follows the replan path

#### Scenario: An IDLE-only step without announce text also closes
- GIVEN subtask 3 has only `IDLE` directives and its text says nothing to report
- WHEN Phase 2 processes the subtask
- THEN subtask 3 transitions to complete at once
- AND no chat announcement is sent
- AND the plan advances rather than waiting on the directive timeout

#### Scenario: A trailing unknown-kind say-step closes when the work is done (2026-12-08, smelt_iron r4q2)
- GIVEN subtask 1 holds 3/3 iron ingots and evaluated True
- AND subtask 2 is a say-step whose only directive is `{"kind": "CHAT"}`
- WHEN Phase 2 processes subtask 2
- THEN `CHAT` is not dispatched to the mod (it is not a known directive kind)
- AND subtask 2 completes at once instead of retrying to the directive timeout
- AND the plan finalizes complete
- AND the bot announces through the existing chat path if the text asks it to

#### Scenario: A trailing step whose dispatch never reached the mod closes when the work is done (2026-12-08, smelt_iron r4q5, r3q3)
- GIVEN subtask 1 evaluated True
- AND subtask 2's dispatch produced no `Directive sent` line and returned a
  failure string (`DISPATCH_ERROR` family) that the result-text strategy would
  read as a failure token
- WHEN Phase 2 processes subtask 2
- THEN subtask 2 completes at once instead of being retried three times and
  replanned
- AND the plan is not held open to the trial deadline

#### Scenario: Unmet earlier work is not closed by the trailing-step rule (2026-12-08)
- GIVEN subtask 1 is the work step and its criteria are NOT yet True
- AND subtask 2 is IDLE-only
- WHEN Phase 2 processes subtask 2
- THEN the trailing-step rule does not apply
- AND the plan does not finalize complete

#### Scenario: A dispatch error on a step with unmet work still fails honestly
- GIVEN subtask 2 carries an unknown kind and is the step that still has to do
  the work (subtask 1 is not True)
- WHEN Phase 2 processes subtask 2
- THEN the attempt fails with `unknown_kind:<KIND>`
- AND it is retried, and at `MAX_ATTEMPTS` it follows the replan path
- AND it is NOT closed complete by the trailing-step rule

### Requirement: Criteria Evaluation Strategies

L2 MUST evaluate subtask completion criteria by trying these strategies in this
order, stopping at the first that returns a verdict:

1. **Deterministic world-state query** — if the criterion is structural (e.g.
   "block placed at X,Y,Z", "inventory has 16 wheat", "bot in dimension D"),
   L2 queries world state via the mod API directly. Compound criteria joined by
   AND/&& MUST be split and EVERY clause evaluated: any checkable clause failing
   fails the criterion; all clauses checkable and passing passes it; anything
   less abstains to the later strategies.
2. **Kill-stat delta** — if the criterion names a kill count, L2 compares the
   bot's current `mob_kills` stat against `plan.meta["kills_at_start"]`;
   satisfied iff `current − baseline ≥ target`. If no baseline was captured,
   the strategy MUST report not-satisfied with the lifetime count in the reason
   rather than defer to LLM judgment. If the mod does not expose the stat, the
   strategy abstains.
3. **L1 result check** — L1 directive returns a result with status / context;
   L2 checks the result string against the criterion heuristically.
4. **L3 evaluation fallback** — if none of (1)–(3) is conclusive, L2 calls L3
   with criterion + evidence and asks for a boolean.

If no strategy decides, the evaluation returns `inconclusive` and the subtask is
NOT treated as complete.

The evaluator returns, alongside the verdict, the name of the strategy that
decided it. The strategy names are `world_state`, `kill_stat`, `result_text`,
`l3_fallback`, and `inconclusive`.

L2 derives block-at criteria for a clear/BUILD order as `air` at every cell of
the named box, and it MUST judge them in a way that a correct build can satisfy:

- It MUST NOT require `air` at a cell whose actual block is unbreakable (for
  example bedrock in the Nether roof or at the world floor). This is settled at
  EVALUATION, not at derivation: the derived criteria still name every cell,
  and the clause evaluator treats "wanted `air`, found an unbreakable block" as
  already satisfied, so the clear is judged on the cells it can actually
  change. Derivation stays a pure function of the order text and cannot depend
  on live world state; unbreakability is a property of the world.

  This reads the cell where the bot stands. It is therefore only sound while
  the box and the bot are in the same dimension, which is the case the clear is
  meant for.

DEFERRED, and not a guarantee this change ships — a box verified in the
dimension it was grounded in. Today the block-at evaluator reads the cell where
the bot stands (`bot.blockAt` is level-scoped, with no dimension argument), so
an overworld box is NOT verified against overworld blocks when the bot is in the
Nether: it is read wherever the bot happens to be. Making it dimension-correct
is a mod-side change (a dimension-scoped block read), not an agent one.

The observed build_hut failures do not need it: there the bot went to the Nether
for quartz and never returned, so the box was grounded and read in the same
(Nether) dimension — self-consistent, and failed only on the Nether bedrock
roof, which the unbreakable-cell rule above now handles. The missing return
teleport is the underlying defect and is planner work, proposed separately.

This deferral is deliberate. The requirement above MUST NOT be read as promising
dimension-scoped verification, because it undermines the unbreakable excuse to
assume it: that excuse reads the cell where the bot stands.

#### Scenario: Inventory check (strategy 1)
- GIVEN a subtask with criterion "inventory has 16 wheat"
- WHEN L2 queries the mod API for the bot's inventory
- THEN if wheat count >= 16, the subtask is marked complete without an L3 call
- AND the deciding strategy is reported as `world_state`

#### Scenario: Position check (strategy 1)
- GIVEN a subtask with criterion "bot at (100, 64, -200)"
- WHEN L2 queries the bot's position
- THEN strategy 1 evaluates immediately

#### Scenario: Kill-count check (strategy 2)
- GIVEN a plan with `meta.kills_at_start = 57` and a subtask with criterion "killed 200 enemies"
- WHEN L2 queries the bot's kill stat and reads `mob_kills = 260`
- THEN the delta is 203 >= 200 and the subtask is marked complete without an L3 call
- AND the deciding strategy is reported as `kill_stat`

#### Scenario: Kill-count check without baseline
- GIVEN a plan whose `meta` lacks `kills_at_start` and a subtask with criterion "killed 200 enemies"
- WHEN L2 queries the kill stat
- THEN the strategy returns NOT satisfied with the lifetime count in the reason
- AND does NOT fall through to L3 judgment

#### Scenario: Kill strategy runs before result-text
- GIVEN a subtask whose criterion names a kill count AND whose last L1 result text also contains a matching number
- WHEN L2 evaluates the criterion
- THEN the kill-stat strategy decides, not the result-text heuristic
- AND the deciding strategy is `kill_stat`

#### Scenario: No strategy decides
- GIVEN a subtask whose criterion no strategy can resolve and no model is available
- WHEN L2 evaluates the criterion
- THEN the result is NOT satisfied
- AND the deciding strategy is reported as `inconclusive`

#### Scenario: L3 fallback (strategy 4)
- GIVEN a subtask with criterion "the structure looks well-built"
- WHEN no earlier strategy can decide
- THEN L2 calls L3 with `{criterion, evidence, world_state_summary}`
- AND L3 returns `{satisfied: bool, reason: str}`
- AND the deciding strategy is `l3_fallback`

#### Scenario: A clear is not failed for an unbreakable cell (2026-12-08, build_hut r4q1, r4q5)
- GIVEN a BUILD clear over a 7x7x7 box whose top layer sits against
  the Nether bedrock roof
- AND the derived criteria name every cell of that box, bedrock included
- WHEN L2 evaluates the block-at criteria for the clear
- THEN a cell that is `bedrock` but was wanted `air` does not fail the criterion
- AND a cell that holds a breakable block the bot has not cleared still fails it
- AND the clear can evaluate True once the breakable cells are cleared
- AND it is not retried three times on a cell no bot can change

#### Scenario: A breakable cell is never excused as unbreakable
- GIVEN a derived clear criterion wanting `air` at a cell
- AND that cell holds a block the bot can break
- WHEN L2 evaluates the criterion
- THEN the cell still fails the criterion, so a clear that skipped it is caught

### Requirement: Replan on Repeated Failure

When a subtask has failed MAX_ATTEMPTS times, L2 MUST call L3 with a replan
prompt providing the failed subtask plus the accumulated error.

A replan MAY change the subtask's description and approach but MUST NOT change
its completion criterion: L2 carries the original criterion through the splice
verbatim, with one evidence-gated exception — if the original criterion is
provably impossible (it targets a position outside the generated world, or a
cell that is unbreakable in the box's dimension) and the replacement is not, the
replacement MAY be accepted, and only an explicit "keep original" escalation
reply blocks it.

The spliced subtask replaces the failed subtask in place, preserving the
subtask `id`. The number of replans is tracked per subtask and bounded: once a
subtask has exhausted `MAX_REPLANS_PER_SUBTASK` replans, the plan is marked
`failed`.

The replan prompt MUST be bounded so that a single oversized input — the failed
subtask's error or criteria text, for example — cannot consume the reply budget.
The replan call's token budget MUST exceed the largest replan reply observed in
practice, so that a normal replan is never truncated by budget alone. A replan
response that is truncated at the token limit MUST NOT crash the plan; L2 MUST
treat it as a replan that produced no replacement, leaving the plan in a state it
can finalize honestly rather than aborting with a crash.

#### Scenario: Replan splices new subtask
- GIVEN subtask 2 has failed and replans=0
- WHEN L2 calls L3 with the replan prompt
- THEN L3 returns a single replacement subtask object
- AND L2 validates it (schema valid, same id)
- AND L2 replaces subtask 2 in-place at the same `id`, restoring the ORIGINAL criteria string
- AND the replacement's replan count is the failed subtask's count plus one

#### Scenario: Replan attempts to weaken criteria
- GIVEN subtask 4 with criterion "killed 200 enemies" has failed
- WHEN L3's replacement subtask carries criterion "dispatched 200 hostile entities"
- THEN L2 keeps "killed 200 enemies" as the spliced subtask's criterion
- AND logs the rejected rewrite

#### Scenario: Replan refused
- GIVEN L3's replan response is invalid or fails schema validation
- WHEN L2 attempts to splice
- THEN the plan is marked `status = failed`

#### Scenario: Replans are bounded
- GIVEN a subtask that has already been replanned MAX_REPLANS_PER_SUBTASK times
- WHEN the subtask fails again
- THEN L2 does NOT replan again
- AND the plan is marked `status = failed`

#### Scenario: A truncated replan does not crash the plan (2026-12-08, build_hut r4q1)
- GIVEN a subtask has reached MAX_ATTEMPTS and L2 calls `call_replan`
- AND the replan reply is truncated at the token limit with no content
  (`done_reason=length`)
- WHEN L2 handles the reply
- THEN the plan is not crashed by the truncation
- AND L2 finalizes the plan honestly (the subtask remains failed, or the plan
  is marked failed) rather than aborting mid-call
- AND the trial does not sit on the deadline

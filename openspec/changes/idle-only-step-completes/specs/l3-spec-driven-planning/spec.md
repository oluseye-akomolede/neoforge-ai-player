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

#### Scenario: An IDLE-only step without announce text also closes
- GIVEN subtask 3 has only `IDLE` directives and its text says nothing to report
- WHEN Phase 2 processes the subtask
- THEN subtask 3 transitions to complete at once
- AND no chat announcement is sent
- AND the plan advances rather than waiting on the directive timeout

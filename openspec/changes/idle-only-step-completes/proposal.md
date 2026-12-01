# An IDLE-only plan step completes immediately

## Why

A plan step whose directives are only `IDLE` never completes. The mod's
`IdleBehavior.tick` always returns `RUNNING` (by design: an IDLE directive
means "do nothing, stand by"), so `agent._poll_directive` waits the full
`DIRECTIVE_MAX_SECONDS` (900 s) and the step times out. A planner routinely
emits such a step when a task asks the bot to *say* something — e.g. the task
"mine 16 stone and tell me when you have it" plans a step 2 "Announce
completion in chat.", which L3 turns into `IDLE {}`. The work step succeeds
(16/16 stone held) and the announce step then burns the trial to the 618 s
timeout. This is a product defect, not a bot failure: production bots hang the
same way on any "tell me / report / announce" order.

## What Changes

- In `agent/plan_orchestrator.py`, a plan step whose directives are **all**
  `IDLE` completes at once: it is not dispatched to the mod, so nothing can
  wait on it.
- When such a step's text asks the bot to announce, report or tell, the bot
  says it through the existing chat path (`api.chat`) as it completes.
- The planner prompt is unchanged: local and frontier models must see the same
  prompt, so the fix is deterministic in L2, not a prompt tweak.

## Impact

- Affected spec: `l3-spec-driven-planning` (MODIFIED "Subtask Lifecycle State
  Machine" — adds the IDLE-only completion scenario).
- Affected code: `agent/plan_orchestrator.py` (`_step`).
- Tests: a new unit test that drives the real `_step` with an IDLE-only step
  and fails on the old code (which dispatched IDLE and waited).

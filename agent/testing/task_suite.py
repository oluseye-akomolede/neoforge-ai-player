"""Task suite for the bot-task eval.

A task here is a real *agent task*, not an assertion about one: a TEXT order is
submitted, the bot plans and executes it, and the subtask settles through the
production `criteria_eval.evaluate` — the same function the agent uses at
runtime. The suite never re-implements a verdict; if it did, the eval would be
scoring a second implementation and could pass while the live bot failed.

WHY THE SUITE CALLS PRODUCTION `evaluate`
-----------------------------------------
`criteria_eval.evaluate(bot, subtask, last_result_text)` returns
`(satisfied, strategy, reason)` and tries, in order: world_state, kill_stat,
result_text, l3_fallback. The suite passes whatever the bot actually reported
as `last_result_text`, so a run is settled by the same three-strategy ladder
the live agent runs. A test that stubs `evaluate` would prove the suite's
plumbing and nothing about whether a task can be met.

TASK SELECTION
--------------
Tasks are chosen so each is decidable by a DIFFERENT strategy, which means a
suite run that goes all-result_text cannot secretly be exercising only one
branch:

    give_and_count   -> world_state (inventory has >= N items)
    move_to_area     -> world_state (bot at (x, y, z))
    placed_block     -> world_state (block at (x, y, z) is <id>)
    talk_and_report  -> result_text (the directive's own result text)

The first three need a live world; `talk_and_report` is decidable from the
agent's report alone and so is the only one runnable without a server. The
suite records WHICH strategy settled each task, so a run where the world-state
tasks silently fell through to result_text is visible rather than averaged in.
"""
from __future__ import annotations

import json
import pathlib
from dataclasses import dataclass, field


@dataclass(frozen=True)
class EvalTask:
    name: str
    order_text: str
    criteria: str
    expects_strategy: str
    needs_world: bool
    note: str = ""


# Criterion strings are written in the exact grammar `criteria_eval` parses
# (_INVENTORY_PATTERN / _POSITION_PATTERN / _BLOCK_PATTERN). A paraphrase here
# would fall through to l3_fallback and be judged by a model instead of the
# world — which is the failure mode this file exists to avoid.
TASKS: tuple[EvalTask, ...] = (
    EvalTask(
        name="give_and_count",
        order_text="take 5 oak_log and tell me when you have them",
        criteria="inventory has at least 5 minecraft:oak_log",
        expects_strategy="world_state",
        needs_world=True,
        note="counts real inventory, so a bot claiming success changes nothing",
    ),
    EvalTask(
        name="move_to_area",
        order_text="come to the marked area",
        criteria="bot at (-1446, 55, -646)",
        expects_strategy="world_state",
        needs_world=True,
        note="the order text is rewritten to coordinates by the mod before "
             "dispatch; the criterion states the destination, not the phrase",
    ),
    EvalTask(
        name="placed_block",
        order_text="place a crafting_table next to you",
        criteria="block at (0, 64, 0) is minecraft:crafting_table",
        expects_strategy="world_state",
        needs_world=True,
        note="reads the block, not the bot's report of the block",
    ),
    EvalTask(
        name="talk_and_report",
        order_text="say in chat that you are ready",
        criteria="say ready",
        expects_strategy="result_text",
        needs_world=False,
        note="decidable without a server; the only task runnable standalone",
    ),
)


@dataclass
class TaskOutcome:
    task: str
    satisfied: bool
    strategy: str
    reason: str
    expected_strategy: str
    order_id: str | None = None
    error: str | None = None

    @property
    def strategy_matched(self) -> bool:
        """Did the deciding strategy match what the task was designed for?

        A world_state task settled by result_text was NOT verified against the
        world. Recording that as a pass without this flag is how a suite
        reports coverage it does not have.
        """
        return self.strategy == self.expected_strategy


def settle(task: EvalTask, bot: str, last_result_text: str, *, criteria_eval=None):
    """Settle one task through the PRODUCTION evaluator.

    `criteria_eval` is injectable only so tests can prove this module calls
    something with the real signature; the default is the live module.
    """
    if criteria_eval is None:
        import criteria_eval as criteria_eval      # the production module
    from plan_schema import Subtask

    subtask = Subtask(id=1, description=task.order_text, criteria=task.criteria)
    satisfied, strategy, reason = criteria_eval.evaluate(
        bot, subtask, last_result_text=last_result_text)
    return TaskOutcome(
        task=task.name, satisfied=bool(satisfied), strategy=strategy,
        reason=reason, expected_strategy=task.expects_strategy)


def runnable_without_world() -> tuple[EvalTask, ...]:
    """The subset a unit test or a no-server run may execute."""
    return tuple(t for t in TASKS if not t.needs_world)


def summary(outcomes: list[TaskOutcome]) -> dict:
    """Aggregate a suite run, separating 'passed' from 'passed as designed'."""
    by_strategy: dict[str, int] = {}
    for o in outcomes:
        by_strategy[o.strategy] = by_strategy.get(o.strategy, 0) + 1
    passed = [o for o in outcomes if o.satisfied]
    return {
        "tasks": len(outcomes),
        "passed": len(passed),
        "passed_as_designed": sum(1 for o in passed if o.strategy_matched),
        "strategy_mismatches": [
            {"task": o.task, "expected": o.expected_strategy,
             "got": o.strategy}
            for o in outcomes if o.satisfied and not o.strategy_matched
        ],
        "inconclusive": sum(1 for o in outcomes if o.strategy == "inconclusive"),
        "by_strategy": by_strategy,
        "results": [
            {"task": o.task, "satisfied": o.satisfied, "strategy": o.strategy,
             "expected": o.expected_strategy, "reason": o.reason,
             "order_id": o.order_id, "error": o.error}
            for o in outcomes
        ],
    }

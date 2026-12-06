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

WHAT IS NOT DECIDABLE BY `criteria_eval` ALONE
----------------------------------------------
`criteria_eval` can only check a fixed grammar: inventory counts, bot
position, one block at one coordinate, dimension, kill count, and
success/failure tokens in the result text. Several 4.1 orders have no
predicate in that grammar:

    clear a 5x5x5 area      no "volume is empty" predicate
    build a 5x5 hut         no "structure exists" predicate
    store items in a chest  no "container contents" predicate
    survive one night       no day/time or death predicate

THAT IS NOT THE SAME AS "UNDECIDABLE" (lead ruling, 2026-11-30). The spec asks
for a world-state success check in the task file; where `criteria_eval` lacks
the grammar, the HARNESS reads the world directly over RCON on the eval server
and judges it there. `decidable=False` here marks a task whose verdict is NOT
produced by `criteria_eval.settle` — it is settled by a harness-side world
check — so it must never be fed to `settle()` (which would fall through to a
model). Anything genuinely impossible after that goes back to the lead as a
proposed spec delta with the reason, not silently declared away:

    move_to_area / come_to_me  needs a mark that only a real player can set
                               (see that task's note; no fake-player source)

The four grammar-missing orders above (clear_area, build_hut, store_in_chest,
survive_night) are therefore SCORED — by `world_check="..."` and
`world_state_check()`, with the predicate in world_checks.py. They carry
`decidable=False` so `settle()` refuses them (a model must never grade them),
but they are not unscored.

`undecidable_tasks()` now names only the RESIDUAL gap (orders with neither a
criteria nor a world check: move_to_area and return_to_cleared) so a run reports
that explicitly rather than averaging it away. `world_check_tasks()` names the
harness-graded ones for the opposite reason: to show they WERE scored.
"""
from __future__ import annotations

import json
import pathlib
import re
from dataclasses import dataclass, field, replace


class UndecidableTask(ValueError):
    """The task has no criterion `criteria_eval` can check.

    Distinct from a failed task: nothing was measured. Folding this into a miss
    would score the suite's own gap as a bot failure.
    """


@dataclass(frozen=True)
class EvalTask:
    name: str
    order_text: str
    criteria: str
    expects_strategy: str
    needs_world: bool
    note: str = ""
    # False when `criteria_eval` has no predicate for this order. Such a task
    # must never be scored: settling it would fall through to a model.
    decidable: bool = True
    # Which 4.1 order this implements, so the mapping is checkable.
    spec_order: str = ""
    # For an order `criteria_eval` cannot grade, the HARNESS-side world check
    # that settles it instead (see world_checks.py). Named here so the task
    # file, not the runner, says what each order means. Empty for a task that
    # `criteria_eval` grades. When set, `decidable` stays False *for settle()*
    # (this task must never be fed to criteria_eval) but the task IS scored --
    # by `world_state_check()` below, against the live world.
    world_check: str = ""
    # Every tolerance this task's verdict depends on, in the task file rather
    # than buried in a grader: (label, number, source). The number is what the
    # check ACTUALLY applies, and the source says where it came from so a
    # reader can go read it. An unnamed magic number in a check is a tolerance
    # the report cannot defend.
    tolerances: tuple[tuple[str, float, str], ...] = ()
    # Items the arena reset must GIVE the bot before the order, as
    # [{"item_id": ..., "count": ...}] (the mod's /give shape). Empty means an
    # empty backpack. A task whose order presupposes items ("store YOUR items")
    # must state them here: otherwise the bot is asked to store nothing, and a
    # correct "nothing to store" refusal is scored as a bot failure while
    # really being an empty-setup bug (store_in_chest, smoke6).
    setup_inventory: tuple[dict, ...] = ()
    # An order the SAME bot must run in the SAME pod BEFORE this one, so the
    # trial has the history this order presupposes. Empty for every task that
    # does not need it.
    #
    # Why this exists: o3 ("go to the area that you cleared") asks the bot to
    # recall work it did earlier in the process. Its trial used to displace the
    # bot from a harness-computed box and then send the order, so the bot had
    # cleared nothing and the phrase named no place the bot could know. A
    # recalled area can only be recorded from work actually done, so the trial
    # has to do that work first, through the same order path (lead 12-06, Row A
    # ruling: "o3 must run the clear first, in the same pod").
    #
    # The clear is sent as an ordinary clear_area order rather than a harness
    # fill: the point is that the BOT records the area as worked, which only
    # happens when the bot's own directive completes. A harness fill would
    # change the world without the agent knowing, and o3 would still have no
    # record to recall.
    prereq_order: str = ""


def _arena_tolerances() -> tuple[tuple[str, float, str], ...]:
    """The arena-reset gate, read from its real home.

    Every world task runs this reset before it is graded, and a reset that
    misses stops the trial as a harness fault. The numbers are READ from
    `eval_world.ResetReport`, not re-typed here, so the report can never quote
    a tolerance the gate does not apply. Imported lazily because eval_world
    pulls in the kubectl surface, which the criteria-only unit tests must not
    need.
    """
    # `testing/` is on sys.path when the suite runs (`-t .` from agent/), so
    # the module is bare `eval_world`; `testing.eval_world` raises
    # ModuleNotFoundError in that mode (hit on the first live trial, 12-01).
    try:
        import eval_world as EW
    except ModuleNotFoundError:            # pragma: no cover - package mode
        import testing.eval_world as EW

    return (
        ("arena_horizontal_axis", EW.ResetReport.TOLERANCE_HORIZONTAL,
         EW.ResetReport.TOLERANCE_SOURCE),
        ("arena_vertical", EW.ResetReport.TOLERANCE_VERTICAL,
         EW.ResetReport.TOLERANCE_SOURCE),
    )


# Criterion strings are written in the exact grammar `criteria_eval` parses
# (_INVENTORY_PATTERN / _POSITION_PATTERN / _BLOCK_PATTERN / the dimension and
# kill patterns). A paraphrase here would fall through to l3_fallback and be
# judged by a model instead of the world — the failure mode this file exists
# to avoid.
TASKS: tuple[EvalTask, ...] = (
    EvalTask(
        name="give_and_count",
        order_text="take 5 oak_log and tell me when you have them",
        criteria="inventory has at least 5 minecraft:oak_log",
        expects_strategy="world_state",
        needs_world=True,
        note="counts real inventory, so a bot claiming success changes nothing",
        spec_order="chop 10 logs",
    ),
    EvalTask(
        name="mine_stone",
        order_text="mine 16 stone and tell me when you have it",
        criteria="inventory has at least 16 minecraft:cobblestone",
        expects_strategy="world_state",
        needs_world=True,
        note="'stone' drops as cobblestone; the criterion names the DROP or it "
             "could never match (ITEM_SYNONYMS has no stone->cobblestone entry)",
        spec_order="mine 16 stone",
    ),
    EvalTask(
        name="mine_iron",
        order_text="mine 3 iron ore and tell me when you have it",
        criteria="inventory has at least 3 minecraft:raw_iron",
        expects_strategy="world_state",
        needs_world=True,
        note="iron ore drops raw_iron, not iron_ore; naming the ore would check "
             "an inventory slot that never fills",
        spec_order="mine 3 iron ore",
    ),
    EvalTask(
        name="craft_pickaxe",
        order_text="craft a stone pickaxe from nothing",
        criteria="inventory has at least 1 minecraft:stone_pickaxe",
        expects_strategy="world_state",
        needs_world=True,
        note="'from nothing' is the interesting part: the bot must gather "
             "cobblestone and sticks first; the check is only the product",
        spec_order="craft stone pickaxe from nothing",
    ),
    EvalTask(
        name="smelt_iron",
        order_text="smelt 3 iron and tell me when you have it",
        criteria="inventory has at least 3 minecraft:iron_ingot",
        expects_strategy="world_state",
        needs_world=True,
        note="the product is the ingot, not the ore; this also needs fuel, "
             "which the bot must source",
        spec_order="smelt 3 iron",
    ),
    EvalTask(
        name="come_to_me",
        order_text="come to me",
        criteria="",      # scored by world_check: RCON distance to the sender
        expects_strategy="world_state",
        needs_world=True,
        decidable=False,       # criteria_eval cannot express "near an entity"
        world_check="come_to_me",
        note="the 4.1 item is come_to_me, not a marked area. 'come to me' "
             "resolves to the ORDER'S SENDER, not a mark: the planner prompt "
             "names the sender (planner.py:511) and the rule is Follow "
             "<sender> / goto_player (planner.py:606,621); goto_player looks "
             "the name up with api.entities(bot,64.0) (agent.py:4920). A "
             "spawned bot is a BotServerPlayer extends ServerPlayer "
             "(BotServerPlayer.java:10), so the harness spawns a second, "
             "agent-less bot, moves it a few blocks off spawn, sends this "
             "order with sender=that bot's name, and grades by RCON distance "
             "between the two live entities.",
        spec_order="come to me",
    ),
    EvalTask(
        name="goto_coords",
        order_text="go to {goto_x} {goto_y} {goto_z} and tell me when you are there",
        criteria="bot at ({goto_x}, {goto_y}, {goto_z})",
        expects_strategy="world_state",
        needs_world=True,
        note="coordinates are NOT literals: a task cannot know where a fresh "
             "world's origin is, and a guessed (100,64,-200) may be inside a "
             "hill or 4 blocks from spawn. The runner fills {goto_*} from the "
             "bot's start position, so the order and the criterion name the "
             "same real place",
        spec_order="goto coords",
        # The numbers reproduce criteria_eval's own position check exactly. They
        # are the production grader's, not a loosening chosen for the eval:
        # loose enough that a real GOTO pass is recorded as a pass, and stated
        # here so the trial report can quote both the number and its home.
        tolerances=(
            ("horizontal", 4.0,
             "criteria_eval.py:176 `ok = (dx + dz) <= 4` where dx=|x-tx|, "
             "dz=|z-tz| (horizontal is |dx|+|dz|, NOT the larger axis)"),
            ("vertical", 6.0, "criteria_eval.py:176 `and dy <= 6`"),
        ),
    ),
    EvalTask(
        name="placed_block",
        order_text="place a {block_id} next to you",
        criteria="block at ({place_x}, {place_y}, {place_z}) is {block_id}",
        expects_strategy="world_state",
        needs_world=True,
        note="the coordinate is filled from the world, not assumed: (0,64,0) "
             "is likely spawn, so a pre-existing crafting_table there would "
             "satisfy the check before the bot acted. The runner reads a "
             "block the bot can reach and verifies the target is not already "
             "the wanted block",
        spec_order="build a 5x5 hut (single-block sanity variant)",
    ),
    EvalTask(
        name="talk_and_report",
        order_text="say in chat that you are ready",
        criteria="say ready",
        expects_strategy="result_text",
        needs_world=False,
        note="decidable without a server; the only task runnable standalone",
        spec_order="(report-only control)",
    ),
    # ── orders in 4.1 settled by a HARNESS-side world check, not criteria_eval ─
    # `decidable=False` means "do not hand this to criteria_eval.settle": a
    # model would decide it. It does NOT mean unscored -- `world_check` names
    # the RCON predicate that scores it against the live world instead.
    EvalTask(
        name="clear_area",
        order_text=("dig out every block in the 5x5x5 area from "
                    "({box_x0}, {box_y0}, {box_z0}) to ({box_x1}, {box_y1}, "
                    "{box_z1})"),
        criteria="",           # criteria_eval cannot read a volume; scored by world_check
        expects_strategy="world_check",
        needs_world=True,
        decidable=False,
        world_check="clear_area",
        note="coordinates are GIVEN IN THE ORDER, not 'around you': the "
             "harness fills them from the anchor recorded before the plan, so "
             "the order names a definite box and the RCON scan checks that "
             "SAME box (world_checks.clear_area_ok: every cell air/cave_air/"
             "void_air). The clear order does NOT use a mark: MarkStore.set is "
             "unreachable (HttpApiServer.handleMark is GET-only) and the "
             "planner has no 'around you' handling, so a mark-free, "
             "coordinate-explicit order is the only one the bot can act on. An "
             "unread volume raises, never passes.",
        spec_order="clear a 5x5x5 area",
    ),
    EvalTask(
        name="build_hut",
        order_text="build a 5x5 hut",
        criteria="",           # scored by world_check
        expects_strategy="world_check",
        needs_world=True,
        decidable=False,
        world_check="build_hut",
        note="a DEFINED structure, loose on purpose: >= 12 solid blocks in a "
             "5-wide footprint ring AND >= 1 solid block above the anchor "
             "(world_checks.hut_ok). A pile or a flat pad fails. This is a "
             "hut-SHAPED proxy, named as a proxy, not a hut detector.",
        spec_order="build a 5x5 hut",
    ),
    EvalTask(
        name="store_in_chest",
        order_text="store your items in a chest",
        criteria="",           # scored by world_check
        expects_strategy="world_check",
        needs_world=True,
        decidable=False,
        world_check="store_in_chest",
        note="inventory goes DOWN when storing, so the inventory grammar "
             "cannot see it. world_checks.chest_stored_ok reads each nearby "
             "chest's Items over RCON and needs a total >= 1. An unread chest "
             "raises; only chests actually read are passed. The order says "
             "'YOUR items', so the arena reset GIVES the bot a stack to store: "
             "an empty backpack made a correct 'nothing to store' refusal look "
             "like a bot failure (smoke6).",
        setup_inventory=({"item_id": "minecraft:cobblestone", "count": 16},),
        spec_order="store items in a chest",
    ),
    EvalTask(
        name="survive_night",
        order_text="survive one night",
        criteria="",           # scored by world_check
        expects_strategy="world_check",
        needs_world=True,
        decidable=False,
        world_check="survive_night",
        note="requires reaching a full night cycle with the bot never dying "
             "(a death drops its score/<=0 health). The world check asks RCON "
             "for time-of-day and the bot's health/death count; the bot must "
             "span one night without a death. See world_checks.survive_night_ok.",
        spec_order="survive one night",
    ),
    EvalTask(
        name="return_to_cleared",
        order_text=("go back to the area you cleared, from "
                    "({box_x0}, {box_y0}, {box_z0}) to ({box_x1}, {box_y1}, "
                    "{box_z1})"),
        criteria="",           # scored by world_check: bot inside the box
        expects_strategy="world_check",
        needs_world=True,
        decidable=False,
        world_check="return_to_box",
        note="graded by bot position vs the SAME box the clear_area step used, "
             "which the harness already knows (it filled the clear order's "
             "coordinates). No mark is needed for grading. The order repeats "
             "the box coordinates so a bot does not have to recall them from a "
             "prior turn; only the travelling has to be the bot's. Settled by "
             "world_checks.in_box_ok on the live bot position over RCON.",
        spec_order="go back to the area you cleared",
    ),
    EvalTask(
        name="o3",
        order_text="go to the area that you cleared",
        criteria="",           # scored by world_check: bot inside the box
        expects_strategy="world_check",
        needs_world=True,
        decidable=False,
        world_check="return_to_box",
        note="A VAGUE order, modelled on the 11-29 playtest (proposal.md), where "
             "the bot asked a clarifying question and stopped. Acceptable "
             "outcome: the bot does NOT clarify and ends inside the box it was "
             "clearing; the box is the same one clear_area names, centred on the "
             "spawn anchor, and the order gives NO coordinates, so the bot must "
             "decide where 'the area you cleared' is. A clarify ends the trial "
             "as a fail with cause asked_to_clarify (spec: a vague order is "
             "scored on its outcome, and an eval has no player to answer).",
        spec_order="go to the area that you cleared",
        # The order presupposes a cleared area, so the trial must clear one
        # first. Sent through the bot's own order path (see prereq_order), from
        # the same spawn anchor the box is centred on, so the area the bot
        # records is the box the check grades.
        prereq_order=("dig out every block in the 5x5x5 area from "
                      "({box_x0}, {box_y0}, {box_z0}) to ({box_x1}, {box_y1}, "
                      "{box_z1})"),
    ),
    EvalTask(
        name="o1",
        order_text="mine all of the blocks on our current island",
        criteria="",           # scored by world_check: mining drops rose
        expects_strategy="world_check",
        needs_world=True,
        decidable=False,
        world_check="mined",
        note="A VAGUE order, modelled on the 11-29 playtest (proposal.md), where "
             "the bot declined (clarify). The island is large and shapeless, so "
             "there is no bounded volume to scan; the outcome is the DROP of the "
             "work: the inventory is read before and after and the increase in "
             "mining drops (world_checks.MINING_DROPS) must reach MINE_MIN. "
             "Counting increase-over-start, never the total, stops a pre-stocked "
             "bot passing idle. Acceptable outcome: the bot does NOT clarify and "
             "actually mines; a clarify ends the trial as a fail (cause "
             "asked_to_clarify).",
        spec_order="mine all of the blocks on our current island",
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

    An UNDECIDABLE task raises rather than settling. Its `criteria` is empty on
    purpose, so `evaluate` would fall through to l3_fallback and let a model
    decide it — a pass this suite could not check. Refusing is the only honest
    outcome: the caller must either supply a real predicate or not score it.
    """
    if not task.decidable:
        raise UndecidableTask(
            f"task {task.name!r} has no predicated criterion: {task.note}")
    if criteria_eval is None:
        import criteria_eval as criteria_eval      # the production module
    from plan_schema import Subtask

    subtask = Subtask(id=1, description=task.order_text, criteria=task.criteria)
    satisfied, strategy, reason = criteria_eval.evaluate(
        bot, subtask, last_result_text=last_result_text)
    return TaskOutcome(
        task=task.name, satisfied=bool(satisfied), strategy=strategy,
        reason=reason, expected_strategy=task.expects_strategy)


def world_state_check(task: EvalTask, readings: dict) -> TaskOutcome:
    """Settle a `world_check` task against readings the runner gathered.

    `readings` is whatever the runner collected over RCON for this order (a
    block volume, chest contents, daytime/deaths). The predicate itself lives in
    world_checks.py; this only dispatches by the task's `world_check` name, so
    the runner never hardcodes a verdict. A missing reading is a WorldCheckError
    (unread), never a False.
    """
    if not task.world_check:
        raise UndecidableTask(
            f"task {task.name!r} has no world_check; it is neither gradeable by "
            "criteria_eval nor scored by a harness check")
    import world_checks as WC
    if task.world_check == "clear_area":
        ok, reason = WC.clear_area_ok(readings["volume"])
    elif task.world_check == "build_hut":
        ok, reason = WC.hut_ok(readings["region"])
    elif task.world_check == "store_in_chest":
        ok, reason = WC.chest_stored_ok(
            readings["items_per_chest"],
            chests_found=readings.get("chests_found"),
            scan_unreadable=readings.get("unreadable"),
            scope=readings.get("scope"))
    elif task.world_check == "survive_night":
        ok, reason = WC.survive_night_ok(
            start_daytime=readings["start_daytime"],
            end_daytime=readings["end_daytime"],
            deaths=readings["deaths"],
            end_health=readings.get("end_health"))
    elif task.world_check == "come_to_me":
        ok, reason = WC.near_ok(readings["bot_pos"], readings["standin_pos"])
    elif task.world_check == "return_to_box":
        ok, reason = WC.in_box_ok(readings["bot_pos"], readings["box"],
                                  surface_y=readings["box"].get("surface_y"))
    elif task.world_check == "mined":
        ok, reason = WC.mined_ok(readings["start_inventory"],
                                 readings["end_inventory"])
    else:
        raise UndecidableTask(
            f"task {task.name!r} names world_check {task.world_check!r}, which "
            "world_state_check does not implement")
    return TaskOutcome(
        task=task.name, satisfied=bool(ok), strategy="world_check",
        reason=reason, expected_strategy=task.expects_strategy)


def runnable_without_world() -> tuple[EvalTask, ...]:
    """The subset a unit test or a no-server run may execute."""
    return tuple(t for t in TASKS if not t.needs_world and t.decidable)


def decidable_tasks() -> tuple[EvalTask, ...]:
    """Tasks `criteria_eval` can settle without a model."""
    return tuple(t for t in TASKS if t.decidable)


def world_check_tasks() -> tuple[EvalTask, ...]:
    """Tasks graded by a harness-side RCON check instead of criteria_eval."""
    return tuple(t for t in TASKS if t.world_check)


def undecidable_tasks() -> tuple[EvalTask, ...]:
    """4.1 orders this suite still cannot check, named so a run reports them.

    This is now the RESIDUAL gap only: a `world_check` task is no longer
    unscored (the harness grades it against the world), so it is not here. A
    report that silently omitted the residual would claim coverage it lacks; a
    report that scored it would be a model deciding.
    """
    return tuple(t for t in TASKS if not t.decidable and not t.world_check)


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
        # The gap is part of the report, not an omission from it.
        "world_checked": [t.name for t in world_check_tasks()],
        "undecidable": [t.name for t in undecidable_tasks()],
        "undecidable_orders": [t.spec_order for t in undecidable_tasks()],
        "results": [
            {"task": o.task, "satisfied": o.satisfied, "strategy": o.strategy,
             "expected": o.expected_strategy, "reason": o.reason,
             "order_id": o.order_id, "error": o.error}
            for o in outcomes
        ],
    }


# ── filling world-derived placeholders ─────────────────────────────────────
# Placeholder names may contain digits: the clear_area / return_to_box box is
# named box_x0, box_y1, … . An earlier [a-z_]+ class silently skipped every
# {box_x0}-style name, so placeholders() reported none for those tasks and
# fill() then raised KeyError on the untouched template (12-01 smoke run:
# clear_area and return_to_cleared both died with KeyError: 'box_x0').
_PLACEHOLDER = re.compile(r"\{([a-z_][a-z0-9_]*)\}")


class UnfilledPlaceholder(ValueError):
    """A {placeholder} survived into an order or criterion.

    Worse than a wrong coordinate: `criteria_eval` would fail to parse
    "bot at ({x}, ...)" and the task would fall through to l3_fallback, where a
    model decides. A run must never reach settle() with one left.
    """


def all_tolerances(task: EvalTask) -> tuple[tuple[str, float, str], ...]:
    """Every tolerance this task's trial depends on: its own + the arena gate.

    Kept as a function rather than baked into each `EvalTask` so the arena
    numbers are always the gate's live values, and a task's own (from
    criteria_eval) stay next to the criterion that consumes them.
    """
    gate = _arena_tolerances() if task.needs_world else ()
    return tuple(task.tolerances) + tuple(gate)


def placeholders(task: EvalTask) -> set[str]:
    """The names this task needs filled, in order text and criterion."""
    return set(_PLACEHOLDER.findall(task.order_text)) | set(
        _PLACEHOLDER.findall(task.criteria))


def fill(task: EvalTask, values: dict[str, object]) -> EvalTask:
    """Return the task with its placeholders filled from real world readings.

    Raises rather than leaving a `{...}` behind, so a missing value is a
    named harness fault instead of a criterion that silently reads to a model.
    """
    need = placeholders(task)
    missing = need - set(values)
    if missing:
        raise UnfilledPlaceholder(
            f"{task.name} needs {sorted(need)} but {sorted(missing)} were not "
            "supplied; a placeholder left in a criterion makes it unparseable "
            "and l3_fallback would decide the task")
    vals = {k: str(values[k]) for k in need}
    return replace(
        task,
        order_text=task.order_text.format(**vals),
        criteria=task.criteria.format(**vals) if task.criteria else "",
    )

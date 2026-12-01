"""A scripted "perfect bot" check for every task (spec 4.3).

Spec 4.3: "Each task passes on a scripted 'perfect bot' check (setup + success
check sanity) before any model trial." This module is that check, and it is
hermetic -- no pod, no model. For each task it builds the reading a bot that
did the task PERFECTLY would leave, and asserts the task's own success check
ACCEPTS it. It also builds the reading a bot that did NOTHING (or the wrong
thing) would leave, and asserts the check REJECTS it.

Why both directions: a check that accepts everything ("clear_area is always
true") would pass every perfect bot and measure nothing -- the exact failure
the lead warned about, a plausible sentence standing in for a world check.
The REJECT case is what proves the check is a check.

For a `criteria_eval` task the "perfect bot" is a stub `api` module that
answers with a satisfying world; the PRODUCTION `criteria_eval.evaluate` runs
against it, so the grammar really parses the criterion and really accepts. For
a `world_check` task the reading goes through `world_state_check` and the
predicate in `world_checks`. A task with neither (the residual gap) has no
perfect-bot case, and `gaps()` names it so a run reports what it could not
check rather than silently skipping it.
"""
from __future__ import annotations

from dataclasses import dataclass

import task_suite as TS


class _StubApi:
    """A satisfied world for `criteria_eval`: inventory, position, dimension.

    Deliberately minimal: it answers only the three reads the grammar uses
    (effective_inventory, status.position, status.dimension) and nothing else,
    so a perfect-bot pass cannot lean on some other path.
    """

    def __init__(self, inventory: dict[str, int] | None = None,
                 position: tuple[int, int, int] | None = None,
                 dimension: str = "minecraft:overworld"):
        self._inv = inventory or {}
        self._pos = position
        self._dim = dimension

    def effective_inventory(self, bot_name: str) -> dict:
        return {"inventory": [
            {"item": item, "carried": n, "vault": 0}
            for item, n in self._inv.items()
        ]}

    def status(self, bot_name: str) -> dict:
        pos = self._pos or (0, 0, 0)
        return {"position": {"x": pos[0], "y": pos[1], "z": pos[2]},
                "dimension": self._dim}


def _perfect_criteria_reading(task: TS.EvalTask) -> dict:
    """The world a perfect completion leaves, decoded from the criterion."""
    import re
    inv = {}
    m = re.search(r"at least (\d+) ([a-z0-9_:]+)", task.criteria)
    if m:
        inv[m.group(2)] = int(m.group(1))
    pos = None
    m = re.search(r"\((-?\d+),\s*(-?\d+),\s*(-?\d+)\)", task.criteria)
    if m:
        pos = (int(m.group(1)), int(m.group(2)), int(m.group(3)))
    return {"inventory": inv, "position": pos}


# A "perfect" reading for each world_check: what a correct completion leaves.
_PERFECT_READINGS = {
    # Every cell air.
    "clear_area": lambda wc: {
        "volume": {(x, y, z): "minecraft:air"
                   for x in range(-wc.CLEAR_RADIUS, wc.CLEAR_RADIUS + 1)
                   for z in range(-wc.CLEAR_RADIUS, wc.CLEAR_RADIUS + 1)
                   for y in range(-wc.CLEAR_HEIGHT, wc.CLEAR_HEIGHT + 1)}},
    # A full 5x5 ring of planks plus a roof block above centre.
    "build_hut": lambda wc: {
        "ring": {(dx, 0, dz): "minecraft:oak_planks"
                 for dx in range(-wc.CLEAR_RADIUS, wc.CLEAR_RADIUS + 1)
                 for dz in range(-wc.CLEAR_RADIUS, wc.CLEAR_RADIUS + 1)
                 if abs(dx) == wc.CLEAR_RADIUS or abs(dz) == wc.CLEAR_RADIUS},
        "above": {(0, 2, 0): "minecraft:oak_planks"}},
    # One chest holding several items.
    "store_in_chest": lambda wc: {"items_per_chest": {(0, 0, 0): 8}},
    # A full dusk->dawn span with no death.
    "survive_night": lambda wc: {
        "start_daytime": wc.DUSK_TICK, "end_daytime": 0, "deaths": 0},
    # The bot came to the sender: both live entities, within the radius.
    "come_to_me": lambda wc: {
        "bot_pos": {"x": 0.5, "y": 64.0, "z": 0.5},
        "standin_pos": {"x": 0.5 + wc.COME_MAX_DIST - 1.0, "y": 64.0, "z": 0.5}},
    # The bot is back inside the cleared box.
    "return_to_box": lambda wc: {
        "bot_pos": {"x": 0.5, "y": 64.0, "z": 0.5},
        "box": {"box_x0": -2, "box_y0": 62, "box_z0": -2,
                "box_x1": 2, "box_y1": 66, "box_z1": 2}},
    # Mined: the inventory rose by well over MINE_MIN in mining drops.
    "mined": lambda wc: {
        "start_inventory": {},
        "end_inventory": {"minecraft:cobblestone": wc.MINE_MIN + 16}},
}


def _wrong_reading(world_check: str) -> dict:
    """What a bot that did nothing / the wrong thing leaves."""
    return {
        "clear_area": {"volume": {(0, 0, 0): "minecraft:stone"}},
        # A FLAT PAD: a full wall ring but nothing above the head. This is the
        # reading that isolates hut_ok's above-head rule — with ring=air the
        # wall check fires first and the above-head check is never reached, so
        # a mutant that drops HUT_HEIGHT_ABOVE would survive.
        "build_hut": {"ring": {(dx, 0, dz): "minecraft:oak_planks"
                               for dx in range(-2, 3) for dz in range(-2, 3)
                               if abs(dx) == 2 or abs(dz) == 2},
                      "above": {(0, 2, 0): "minecraft:air"}},
        "store_in_chest": {"items_per_chest": {(0, 0, 0): 0}},
        "survive_night": {"start_daytime": 13000, "end_daytime": 0,
                          "deaths": 1},   # died
        # Did nothing: still at spawn, the stand-in moved several blocks away.
        "come_to_me": {"bot_pos": {"x": 0.5, "y": 64.0, "z": 0.5},
                       "standin_pos": {"x": 3.5, "y": 64.0, "z": 3.5}},
        # Wandered off: outside the cleared box.
        "return_to_box": {"bot_pos": {"x": 40.5, "y": 64.0, "z": 40.5},
                          "box": {"box_x0": -2, "box_y0": 62, "box_z0": -2,
                                  "box_x1": 2, "box_y1": 66, "box_z1": 2}},
        # Stood still: inventory unchanged, no mining drops gained.
        "mined": {"start_inventory": {"minecraft:cobblestone": 64},
                  "end_inventory": {"minecraft:cobblestone": 64}},
    }[world_check]


@dataclass
class PerfectBotRecord:
    task: str
    kind: str
    accepts_perfect: bool | None
    rejects_wrong: bool | None
    perfect_reason: str = ""
    wrong_reason: str = ""

    @property
    def ok(self) -> bool:
        return self.accepts_perfect is True and self.rejects_wrong is True


def _check_world_check(task: TS.EvalTask) -> PerfectBotRecord:
    import world_checks as WC
    perfect = _PERFECT_READINGS[task.world_check](WC)
    good = TS.world_state_check(task, perfect)
    bad = TS.world_state_check(task, _wrong_reading(task.world_check))
    return PerfectBotRecord(
        task=task.name, kind=f"world_check:{task.world_check}",
        accepts_perfect=good.satisfied, rejects_wrong=not bad.satisfied,
        perfect_reason=good.reason, wrong_reason=bad.reason)


def _perfect_result_text(task: TS.EvalTask) -> str:
    """What a perfect bot SAYS that the result_text strategy accepts.

    `_strategy_result_text` is TOKEN-based (`_SUCCESS_TOKENS =
    COMPLETED/DONE/SUCCESS`), not a match on the criterion's own words, so the
    perfect bot's last result must contain a success token. World-state tasks
    never reach this branch (the stub satisfies them first), but returning a
    true success line keeps the record honest for any task that does.
    """
    return "COMPLETED: done"



def _check_criteria(task: TS.EvalTask) -> PerfectBotRecord:
    """Drive the PRODUCTION evaluate against a satisfied and an empty world."""
    import criteria_eval as CE
    from unittest import mock
    reading = _perfect_criteria_reading(task)

    def run(stub, result_text):
        with mock.patch.object(CE, "api", stub):
            return CE.evaluate(
                bot_name="PerfectBot",
                subtask=CE.Subtask(id=1, description=task.order_text,
                                   criteria=task.criteria),
                last_result_text=result_text)

    # result_text tasks (e.g. talk_and_report) settle on what the bot SAYS, so
    # the perfect bot must say the thing the criterion looks for, and the wrong
    # bot must not. World tasks ignore the text; a satisfying/empty world
    # decides them.
    perfect_text = _perfect_result_text(task)
    good_stub = _StubApi(inventory=reading["inventory"],
                         position=reading["position"])
    empty_stub = _StubApi(inventory={}, position=None)
    g_ok, g_strategy, g_reason = run(good_stub, perfect_text)
    b_ok, b_strategy, b_reason = run(empty_stub, "nothing to report")
    return PerfectBotRecord(
        task=task.name, kind=f"criteria:{task.expects_strategy}",
        accepts_perfect=bool(g_ok), rejects_wrong=not bool(b_ok),
        perfect_reason=f"{g_strategy}: {g_reason}",
        wrong_reason=f"{b_strategy}: {b_reason}")


def check_task(task: TS.EvalTask) -> PerfectBotRecord:
    """Run the perfect-bot check for one task."""
    if task.world_check:
        return _check_world_check(task)
    if task.decidable:
        return _check_criteria(task)
    return PerfectBotRecord(task=task.name, kind="gap",
                            accepts_perfect=None, rejects_wrong=None,
                            perfect_reason="no criterion and no world check")


def run_all() -> list[PerfectBotRecord]:
    return [check_task(t) for t in TS.TASKS]


def gaps() -> list[TS.EvalTask]:
    """Tasks with no perfect-bot case (the residual, unscored orders)."""
    return [t for t in TS.TASKS if not t.decidable and not t.world_check]

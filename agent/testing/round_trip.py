"""One real order round-trip: submit -> plan -> settle, as a report.

This is the 2.x review point: an order SENT, the bot ACTING on it, a
`plan_close` in the trajectory log, `criteria_eval` settling it. Each step is
read back from where the product writes it — this module orchestrates and
reports, it does not re-decide anything:

  submit   order_path.submit_order        (POST /telemetry/orders)
  plan     the agent log's l3_plan_created (order_path.wait_for_plan)
  close    the trajectory JSONL's plan_close (recognition, below)
  settle   task_suite.settle -> criteria_eval.evaluate, run IN THE POD

Why `plan_close` is read from the JSONL and not from a log line: the
trajectory log is the only artifact this eval is supposed to produce, so a
pass that never touches it would be a pass the eval did not earn.

WHY THE HARNESS MUST NOT BE THE JUDGE OF ITS OWN ROUND-TRIP: every check here
reports what it OBSERVED and whether the observation is the one the design
expects (`strategy_matched`). A round-trip where criteria_eval settles by
`result_text` instead of `world_state` is recorded as a settlement that did
NOT verify the world — never silently counted as coverage of the world path.
"""

import json
import time
from dataclasses import asdict, dataclass, field

import eval_world as EW
import order_path as OP
import task_suite as TS

# The block `placed_block` asks the bot to put down. crafting_table is chosen
# because a fresh world has none in inventory, so a pass requires the bot to
# actually craft and place one; a block it spawns holding would be a pass it
# never earned.
PLACE_BLOCK_ID = "minecraft:crafting_table"


@dataclass
class RoundTrip:
    task: str
    trial: str
    bot: str
    order_text: str
    order_id: str | None = None
    accepted: bool = False
    plan_found: bool = False
    plan_matched: bool = False
    plan_line: str = ""
    plan_waited_s: float | None = None
    plan_close: dict | None = None
    close_status: str = ""
    # Set when L3 declined (refused or asked a clarifying question) instead of
    # planning. In an eval that IS the bot's answer to the order: terminal,
    # counted against the bot, with the question kept as evidence.
    declined: str = ""
    decline_reason: str = ""
    decline_waited_s: float | None = None
    settled: bool | None = None
    strategy: str | None = None
    strategy_matched: bool | None = None
    settle_reason: str = ""
    errors: list = field(default_factory=list)

    def as_dict(self) -> dict:
        return asdict(self)

    @property
    def observed(self) -> bool:
        """Every step of the 2.x path was SEEN. Not the same as 'passed'."""
        return bool(self.accepted and self.plan_found and self.plan_close
                    and self.settled is not None)

    @property
    def passed(self) -> bool:
        """The round-trip succeeded AND the settlement is the designed one.

        Four things can each make a green run a lie, so each is required
        separately rather than folded into "a settlement exists":
          * the plan is THIS order's plan, not another bot's or a stale one
            (plan_matched),
          * the plan closed COMPLETE — `plan.status` may also be failed,
            cancelled, handed_over or still executing, and a close carrying
            any of those is not a bot that did the task,
          * criteria_eval judged it satisfied,
          * it settled by the strategy the task was built for. A world_state
            task settled by result_text did not verify the world.
        """
        return bool(self.observed
                    and self.plan_matched
                    and (self.plan_close or {}).get("status") == "complete"
                    and self.settled is True
                    and self.strategy_matched is True)


def read_trajectory(world) -> list[dict]:
    """Every record the pod's trajectory log holds, in write order.

    Read from the pod with `cat`, which the agent image has (it has no curl or
    wget, but `cat` and `sh` are busybox). A missing directory is an empty list;
    a malformed line is kept as an error record rather than dropped, so a
    corrupt log cannot masquerade as a clean one.
    """
    from eval_world import TRAJECTORY_DIR

    script = (f"for f in $(find {TRAJECTORY_DIR} -name 'trajectory-*.jsonl' 2>/dev/null "
              "| sort); do cat \"$f\"; done")
    proc = OP._exec_in_pod(world, script)
    if proc.returncode != 0:
        raise OP.HarnessError(
            "could not read the trajectory log from the pod "
            f"(rc={proc.returncode}): {(proc.stderr or '').strip()[-300:]}")
    records = []
    for ln in (proc.stdout or "").splitlines():
        if not ln.strip():
            continue
        try:
            records.append(json.loads(ln))
        except json.JSONDecodeError:
            records.append({"_unparsed": ln[:300]})
    return records


def wait_for_close(world, bot: str, task_substring: str,
                   timeout_s: int = 900, poll_s: int = 10) -> tuple[dict | None, "OP.Decline | None"]:
    """Wait for the plan to settle: a `plan_close` OR a declined plan.

    Why the decline is a terminal signal of its own: L3 refusing or asking a
    clarifying question IS the bot's answer to the order, and in an eval there
    is no player to answer a question. Waiting only for a plan_close made the
    harness sit out its whole ceiling on a decision the bot had already made
    and written to the plan archive (store_in_chest smoke6: 1580s for a
    clarify that arrived in seconds). The archive read is the agent's own
    record, not an inference from silence; silence is still not an answer, so
    a timeout is still a timeout.

    Returns (plan_close, decline); at most one is non-None. Raises
    OP.HarnessError if the archive cannot be read -- an unreadable record must
    not be reported as "no decision".
    """
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        for rec in read_trajectory(world):
            if (rec.get("type") == "plan_close"
                    and str(rec.get("bot", "")).lower() == bot.lower()
                    and _needle(task_substring) in str(rec.get("task", "")).lower()):
                return rec, None
        # Match the decline on the order text. The archived plan's task is the
        # text the planner was handed, which for this path is unchanged by the
        # marked-area rewrite (the rewrite happens before submission, and the
        # needle is a prefix of both forms -- see _expect_after_rewrite).
        needle = _needle(task_substring)
        for d in OP.read_declines(world):
            if needle and needle in d.task.lower():
                return None, d
        time.sleep(poll_s)
    return None, None


def _needle(task_substring: str) -> str:
    return task_substring.strip().lower()[:60]


def wait_for_plan_close(world, bot: str, task_substring: str,
                        timeout_s: int = 900, poll_s: int = 10) -> dict | None:
    """Wait for a `plan_close` for `bot` whose task contains `task_substring`.

    Matched on the bot AND the task text, because a trial may share the pod
    with other bots and the JSONL holds the whole pod's history. The first
    matching record wins; the log is append-only, so order is time order.
    """
    deadline = time.time() + timeout_s
    needle = task_substring.strip().lower()[:60]
    while time.time() < deadline:
        for rec in read_trajectory(world):
            if (rec.get("type") == "plan_close"
                    and str(rec.get("bot", "")).lower() == bot.lower()
                    and needle and needle in str(rec.get("task", "")).lower()):
                return rec
        time.sleep(poll_s)
    return None


def settle_in_pod(world, task: TS.EvalTask, bot: str,
                  model: str | None = None) -> tuple[bool, str, str]:
    """Run the PRODUCTION criteria_eval.evaluate inside the pod.

    In-pod because `criteria_eval` imports `api`, `brain` and `config` and
    asks the MOD live questions about the world (inventory, blocks). Calling a
    copy of it here would measure this file.

    `last_result_text`: production passes the last DISPATCHED DIRECTIVE's result
    (plan_orchestrator.py:800, `last_result`). That value lives only in the
    agent's process while it is executing; it is not written to the trajectory
    log (an `outcome` record carries the evaluator's verdict, not the text that
    produced it). Re-running the settlement after the plan closed therefore
    cannot recover it, and INVENTING a value here would be the harness judging
    its own round-trip. So it is passed empty — exactly what an agent gets when
    no directive result reached the evaluator — and `result_text` is thereby
    unreachable, which is REPORTED by `strategy_matched` being false for a
    result_text task rather than hidden.

    `model` is passed when known so `l3_fallback` is a live path rather than a
    dead branch; without it that strategy is skipped, and again the mismatch
    shows up in `strategy_matched`.
    """
    source = (
        "import sys, json\n"
        "sys.path.insert(0, '/opt/aibot-agent')\n"
        "from plan_schema import Subtask\n"
        "import criteria_eval\n"
        f"t = Subtask(id=1, description={json.dumps(task.order_text)},"
        f" criteria={json.dumps(task.criteria)})\n"
        "r = criteria_eval.evaluate("
        f"{json.dumps(bot)}, t, last_result_text='', model={json.dumps(model)})\n"
        "print(json.dumps({'satisfied': bool(r[0]), 'strategy': str(r[1]),"
        " 'reason': str(r[2])}))\n"
    )
    rc, out, err = OP._run_python_in_pod(world, source, timeout=120)
    lines = [ln for ln in (out or "").strip().splitlines() if ln.strip()]
    if rc != 0 or not lines:
        raise OP.HarnessError(
            "criteria_eval.evaluate failed inside the pod "
            f"(rc={rc}): {(err or '').strip()[-400:]}")
    r = json.loads(lines[-1])
    return r["satisfied"], r["strategy"], r["reason"]


def run_one(world, task: TS.EvalTask, trial: str = "t1",
            plan_timeout_s: int = 900, close_timeout_s: int = 900,
            model: str | None = None,
            player: str = "eval-harness") -> RoundTrip:
    """Drive one task through the whole 2.x path and report every observation.

    `player` is the order's sender. It is the stand-in bot's name for
    come_to_me so "come to me" resolves to that live entity (the planner names
    the sender: planner.py:511), and the neutral harness identity otherwise.
    """
    rt = RoundTrip(task=task.name, trial=trial, bot=world.bot_name,
                   order_text=task.order_text)
    try:
        order = OP.submit_order(world, world.bot_name, task.order_text,
                                player=player)
    except (OP.OrderRejected, OP.HarnessError) as exc:
        rt.errors.append(f"submit: {type(exc).__name__}: {exc}")
        return rt
    rt.order_id = order.order_id
    rt.accepted = True

    plan = OP.wait_for_plan(world, order, timeout_s=plan_timeout_s)
    rt.plan_found = bool(plan.get("found"))
    rt.plan_matched = bool(plan.get("matched"))
    rt.plan_line = plan.get("line", "")
    rt.plan_waited_s = plan.get("waited_s")

    # The bot may have DECLINED the order instead of planning it. wait_for_plan
    # returns that at once (a declined order never emits l3_plan_created), so we
    # stop here rather than waiting out the close ceiling on an answer already
    # given. Terminal: no plan to close or settle.
    if plan.get("declined") is not None:
        decline = plan["declined"]
        rt.declined = decline.declined
        rt.decline_reason = decline.reason
        rt.decline_waited_s = plan.get("waited_s")
        rt.close_status = "declined"
        rt.errors.append(f"L3 {decline.declined}: {decline.reason[:200]}")
        return rt

    # Close is matched on the text the PLANNER saw (order.text_expected), which
    # is what l3_plan_created and plan_close both carry.
    _wait_started = time.time()
    close, decline = wait_for_close(
        world, world.bot_name, order.text_expected, timeout_s=close_timeout_s)
    rt.plan_close = close
    if decline is not None:
        # Terminal, and before settlement: an order the bot declined has no
        # plan to settle. Evaluating criteria against a world the bot never
        # worked on would be a criterion reading, not a task result.
        rt.declined = decline.declined
        rt.decline_reason = decline.reason
        rt.decline_waited_s = round(time.time() - _wait_started, 1)
        rt.close_status = "declined"
        rt.errors.append(
            f"L3 {decline.declined}: {decline.reason[:200]}")
        return rt
    if rt.plan_close is None:
        rt.errors.append("no plan_close observed for this order's task text")
    else:
        rt.close_status = str(rt.plan_close.get("status", ""))
        if rt.close_status != "complete":
            rt.errors.append(
                f"plan_close status is {rt.close_status!r}, not 'complete' — "
                "the plan did not run to completion")

    try:
        satisfied, strategy, reason = settle_in_pod(
            world, task, world.bot_name, model=model)
        rt.settled = satisfied
        rt.strategy = strategy
        rt.strategy_matched = (strategy == task.expects_strategy)
        rt.settle_reason = reason
    except OP.HarnessError as exc:
        rt.errors.append(f"settle: {exc}")
    return rt


def world_placeholders(world, task: "TS.EvalTask") -> dict:
    """Real world readings for every {placeholder} the task declares.

    Nothing here is a literal: coordinates come from the bot's reported
    position (goto) or from a spot verified EMPTY of the wanted block (place),
    so a pass cannot be earned by a block that was already there.
    """
    need = TS.placeholders(task)
    # `spawn` is not a placeholder any task declares: it is where the arena
    # reset puts the bot before the order. Read it always, from the same
    # reported position the rest of this function trusts, so the reset target
    # and the task's own coordinates describe one world.
    pos0 = EW.read_bot_position(world, world.bot_name)
    spawn = {"x": int(pos0["x"]), "y": int(pos0["y"]), "z": int(pos0["z"])}
    if not need:
        return {"spawn": spawn}
    vals: dict[str, object] = {}
    if any(k.startswith("goto_") for k in need):
        pos = EW.read_bot_position(world, world.bot_name)
        bx, by, bz = int(pos["x"]), int(pos["y"]), int(pos["z"])
        # A few blocks away, so "go to" is an action and not a no-op: a task
        # whose target is where the bot already stands is satisfied by doing
        # nothing, and would report a pass the bot never performed.
        #
        # The offset direction is measured, not assumed: +8 on both axes can
        # be inside a hill or over water, and the bot would then fail for
        # terrain while the report blamed its navigation. Walk the candidate
        # offsets and take the first whose feet AND head are open.
        # KNOWN LIMITATION, stated so it is not mistaken for terrain awareness:
        # the target's Y is the bot's CURRENT Y. Both feet and head must be air
        # there, so the spot is standable at that height, but a gentle slope
        # makes the exact Y wrong and the bot would stop 1-2 blocks off. The
        # position strategy compares with a tolerance; if a run fails within a
        # few blocks, this is why, and the fix is to search vertically here
        # rather than to widen the tolerance.
        picked = None
        for dx, dz in ((8, 8), (8, 0), (0, 8), (-8, 0), (0, -8), (-8, -8),
                       (8, -8), (-8, 8)):
            cx, cz = bx + dx, bz + dz
            feet = EW.read_block_at(world, world.bot_name, cx, by, cz)
            head = EW.read_block_at(world, world.bot_name, cx, by + 1, cz)
            if feet and head and feet.endswith(":air") and head.endswith(":air"):
                picked = (cx, by, cz)
                break
        if picked is None:
            raise EW.WorldReadingError(
                f"no open standable spot within 8 blocks of the bot at "
                f"({bx}, {by}, {bz}); a goto task cannot be staged here")
        vals.update(goto_x=picked[0], goto_y=picked[1], goto_z=picked[2])
    if any(k.startswith("place_") for k in need):
        pos = EW.read_bot_position(world, world.bot_name)
        # A block the bot carries is not required: "next to you" is a place
        # order. crafting_table is chosen because a fresh world has none in
        # inventory, so the pass depends on the bot crafting and placing it,
        # and because it is cheap to recognise in world_state.
        wanted = PLACE_BLOCK_ID
        px, py, pz = int(pos["x"]) + 2, int(pos["y"]), int(pos["z"])
        for dx, dz in ((2, 0), (-2, 0), (0, 2), (0, -2), (2, 2), (-2, -2)):
            cand = (int(pos["x"]) + dx, int(pos["y"]), int(pos["z"]) + dz)
            got = EW.read_block_at(world, world.bot_name, *cand)
            # AIR only: anything else is already occupied, and the wanted
            # block already standing there is a freebie that would pass the
            # check before the bot acted.
            if got and got.endswith(":air"):
                px, py, pz = cand
                break
        else:
            raise EW.WorldReadingError(
                f"no placeable block within 2 of the bot at "
                f"({pos['x']}, {pos['y']}, {pos['z']}) to stage a place into; "
                "the place task cannot be set up in this world")
        vals.update(place_x=px, place_y=py, place_z=pz, block_id=wanted)
    if any(k.startswith("box_") for k in need):
        # The clear_area / return_to_cleared box, from the anchor the arena
        # reset put the bot at. Same radius/height the RCON scan uses
        # (world_checks.CLEAR_RADIUS / CLEAR_HEIGHT) so the order's named
        # coordinates and the grader's scanned cells are ONE box, not two
        # boxes that happen to round the same way.
        import world_checks as WC
        r, h = WC.CLEAR_RADIUS, WC.CLEAR_HEIGHT
        bx, by, bz = spawn["x"], spawn["y"], spawn["z"]
        vals.update(box_x0=bx - r, box_y0=by - h, box_z0=bz - r,
                    box_x1=bx + r, box_y1=by + h, box_z1=bz + r)
    missing = need - set(vals)
    if missing:
        raise EW.WorldReadingError(
            f"task {task.name!r} declares placeholders {sorted(need)} but this "
            f"runner only derives {sorted(vals)}; {sorted(missing)} would be "
            "unfilled and the criterion unparseable")
    return vals

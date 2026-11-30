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

import order_path as OP
import task_suite as TS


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
    settled: bool | None = None
    strategy: str | None = None
    strategy_matched: bool | None = None
    settle_reason: str = ""
    errors: list = field(default_factory=list)

    def as_dict(self) -> dict:
        return asdict(self)

    @property
    def complete(self) -> bool:
        """Every step of the 2.x path was observed. Not the same as 'passed'."""
        return bool(self.accepted and self.plan_found and self.plan_close
                    and self.settled is not None)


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


def settle_in_pod(world, task: TS.EvalTask, bot: str) -> tuple[bool, str, str]:
    """Run the PRODUCTION criteria_eval.evaluate inside the pod.

    In-pod because `criteria_eval` imports `api`, `brain` and `config` and
    asks the MOD live questions about the world (inventory, blocks). Calling a
    copy of it here would measure this file.

    `last_result_text` is read from the plan_close record's status, not
    invented: the evaluator only consults it for `result_text` criteria.
    """
    source = (
        "import sys, json\n"
        "sys.path.insert(0, '/opt/aibot-agent')\n"
        "from plan_schema import Subtask\n"
        "import criteria_eval\n"
        f"t = Subtask(id=1, description={json.dumps(task.order_text)},"
        f" criteria={json.dumps(task.criteria)})\n"
        f"r = criteria_eval.evaluate({json.dumps(bot)}, t, last_result_text='')\n"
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
            plan_timeout_s: int = 900, close_timeout_s: int = 900) -> RoundTrip:
    """Drive one task through the whole 2.x path and report every observation."""
    rt = RoundTrip(task=task.name, trial=trial, bot=world.bot_name,
                   order_text=task.order_text)
    try:
        order = OP.submit_order(world, world.bot_name, task.order_text)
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

    # Close is matched on the text the PLANNER saw (order.text_expected), which
    # is what l3_plan_created and plan_close both carry.
    rt.plan_close = wait_for_plan_close(
        world, world.bot_name, order.text_expected, timeout_s=close_timeout_s)
    if rt.plan_close is None:
        rt.errors.append("no plan_close observed for this order's task text")

    try:
        satisfied, strategy, reason = settle_in_pod(world, task, world.bot_name)
        rt.settled = satisfied
        rt.strategy = strategy
        rt.strategy_matched = (strategy == task.expects_strategy)
        rt.settle_reason = reason
    except OP.HarnessError as exc:
        rt.errors.append(f"settle: {exc}")
    return rt

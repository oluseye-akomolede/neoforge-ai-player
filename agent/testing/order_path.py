"""Order path — submit a task order and prove it reached the L3 planner.

Extension, not orchestrator: the order is driven through the SAME path a
player's chat order takes. `POST /telemetry/orders` with `status` absent is a
SUBMISSION (`HttpApiServer.handleOrders`: "No status = a SUBMISSION"), the agent's
`_order_worker` drains it every 2s and hands it to the planner (agent.py:5897).
Re-implementing any of that here would measure this file instead of the product.

Facts read from source, not assumed (tasks.md 2.1 says "params a JSON object,
not a JSON-encoded string; 429 never means issued"):
  * `params` may arrive as an object or as an object string; the handler
    re-serialises a primitive with getAsString() and an object with toString().
    Sending a proper JSON object is the unambiguous form, so that is what this
    module sends.
  * the queue cap is `OrderStore.MAX_PENDING = 20` and a full queue answers
    429 with `{ok: false, error: "order queue full"}`. A 429 is a refusal, so
    it raises instead of being read as an issued order.
  * `TEXT` orders are passed through `_resolve_marked_area` BEFORE the planner
    sees them (agent.py:5697). The plan's task text is therefore the REWRITTEN
    text, which is why acceptance compares against the rewritten form.
"""

import json
import re
import subprocess
import time
from dataclasses import dataclass

# The mod API, reached from inside the eval pod (same route the agent uses).
MOD_API = "http://localhost:3100"


class OrderRejected(RuntimeError):
    """The queue refused the order. Never read a 429 as 'issued'."""


class HarnessError(RuntimeError):
    """The harness is broken, not the bot.

    Kept separate from `OrderRejected` on purpose: a 401/403 or a non-200 from
    the mod API means the eval is measuring nothing. Folding that into "the
    order was rejected" would score a misconfigured pod as a failed task and
    make a broken harness look like a bot that cannot play.
    """


def assert_no_oom_kill(world, limit_bytes: int | None = None,
                       container: str = "mc-server") -> dict:
    """Fail loudly if the pod's cgroup has OOM-killed anything.

    Why this is a harness error and not a bot failure: a trial whose container
    was OOM-killed did not measure the bot. The bot may have been mid-action
    when the kernel took the process, and every later record is either missing
    or written by a restarted process. Scored as a pass or a miss it would be a
    number about the node's memory, not about the mod.

    No restart inference: `restartCount == 0` is NOT proof of no OOM. A kernel
    kill can land inside a container that then restarts cleanly, and the count
    only increments for pods the kubelet recreates. This reads the cgroup's own
    `memory.events`, where `oom_kill` counts processes the kernel killed for
    that limit and `max` counts times the group hit its ceiling.

    Which container matters. Each container has its OWN cgroup, so a check that
    reads `agent` says nothing about `mc-server` (measured: agent held 66 MB
    anon against a 512Mi cap while mc-server sat at 100% of 8Gi with `max`
    climbing every minute). Memory pressure in this pod lives in `mc-server`
    — the JVM with the 311-mod pack — so that is the default. Anything that
    needs the other container must name it.

    Returns the parsed counters so a caller can report them.
    """
    cmd = (
        "for f in memory.events memory.max memory.peak; do "
        "  echo \"$f=$(cat /sys/fs/cgroup/$f 2>/dev/null | tr '\\n' ' ')\"; "
        "done"
    )
    proc = _exec_in_pod(world, cmd, container=container)
    if proc.returncode != 0:
        raise HarnessError(
            "could not read memory.events from the pod "
            f"(rc={proc.returncode}): {proc.stderr.strip()[-300:]}")
    out = proc.stdout
    counters: dict[str, str] = {}
    for line in out.splitlines():
        key, _, val = line.partition("=")
        if key in ("memory.events", "memory.max", "memory.peak"):
            counters[key] = val.strip()

    events = counters.get("memory.events", "")
    # `memory.events` is one "name count" pair per LINE, and the pod command
    # above joins those lines with spaces into a single string. So the units
    # here are pairs, not "key value" chunks: splitting on the first space
    # yields {"low": "0", "high": "0"}, and "oom_kill 2" becomes a key with no
    # value that is silently dropped — a guard that can never fire. Split on
    # whitespace and zip names with counts instead.
    tokens = events.split()
    fields = dict(zip(tokens[0::2], tokens[1::2]))
    oom_kill = int(fields.get("oom_kill", "0") or 0)
    # `oom` counts attempts; `oom_kill` counts kills. Either means the trial is
    # void, but only `oom_kill` means a process actually died.
    oom = int(fields.get("oom", "0") or 0)
    if oom or oom_kill:
        raise HarnessError(
            f"the eval pod was OOM-killed (oom={oom}, oom_kill={oom_kill}): "
            f"memory.events={events!r} memory.max={counters.get('memory.max')!r}. "
            "This trial measured the node's memory, not the bot. Raise the "
            "limit and re-run; do not score it.")

    max_raw = counters.get("memory.max", "")
    peak_raw = counters.get("memory.peak", "")
    if max_raw.isdigit() and limit_bytes is not None and int(max_raw) != limit_bytes:
        raise HarnessError(
            f"pod memory limit is {max_raw} B, expected {limit_bytes} B — the "
            "template changed and this trial is not on the reviewed limit.")
    return {"events": events, "oom": oom, "oom_kill": oom_kill,
            "memory.max": max_raw, "memory.peak": peak_raw}


@dataclass
class OrderResult:
    order_id: str
    bot: str
    text_sent: str
    text_expected: str
    accepted: bool
    http_status: int
    body: dict


def _exec_in_pod(world, cmd: str, timeout: int = 30,
                 container: str = "agent") -> subprocess.CompletedProcess:
    """Run a shell command in one container of the eval pod.

    `container` defaults to `agent` because that is where orders are submitted
    from; callers that are asking about a DIFFERENT container's resources must
    name it, since each container has its own cgroup.
    """
    # stdin bound, not inherited: an inherited background stdin reaches the
    # remote kubectl over ssh and blocks the call at EOF (see
    # eval_world._kubectl, 2026-12-01). No exec here carries input.
    return subprocess.run(
        ["kubectl", "exec", "-n", world.namespace, world.pod_name,
         "-c", container, "--", "sh", "-c", cmd],
        capture_output=True, stdin=subprocess.DEVNULL, text=True,
        timeout=timeout)


def submit_order(world, bot: str, text: str, player: str = "eval-harness") -> OrderResult:
    """Submit one TEXT order and return the id the mod assigned it.

    `player` is a deliberate, non-officer identity: orders from an officer can
    fan out to a squad, which would run the task on bots the trial is not
    measuring.

    The call is made with Python + `requests` inside the agent container
    because that image has NEITHER curl NOR wget (measured: `wget: not found`,
    no curl on PATH). Python over stdin avoids both the missing binary and the
    quoting layers that a shell one-liner would add.
    """
    payload = json.dumps({"bot": bot, "kind": "TEXT",
                          "params": {"text": text}, "player": player})
    source = (
        "import json, os, requests\n"
        "h = {'Content-Type': 'application/json'}\n"
        "k = os.getenv('MOD_API_KEY')\n"
        "if k:\n    h['X-API-Key'] = k\n"
        f"r = requests.post('{MOD_API}/telemetry/orders', json=json.loads({payload!r}),"
        " headers=h, timeout=15)\n"
        "print(json.dumps({'status': r.status_code, 'body': r.text[:1000]}))\n"
    )
    rc, out, err = _run_python_in_pod(world, source)
    lines = [ln for ln in out.strip().splitlines() if ln.strip()]
    if rc != 0 or not lines:
        # The pod could not be reached or the call crashed: that is the
        # harness, not a refusal of the order. OrderRejected is reserved for an
        # actual 429 from a reachable queue.
        raise HarnessError(
            f"could not reach the mod API from the pod (rc={rc}): {err.strip()[-300:]}")
    reply = json.loads(lines[-1])
    status = int(reply["status"])
    try:
        body = json.loads(reply["body"])
    except json.JSONDecodeError:
        body = {"_unparsed": reply["body"]}

    if status == 429:
        raise OrderRejected(f"order queue full (429) for bot {bot!r}: {body}")
    # A 401 here is NOT a rejected order — it means the harness is reaching a
    # world with auth enabled, which the eval path must never have. Scored as
    # a harness error so it can't be read as "the bot failed the task".
    if status in (401, 403):
        raise HarnessError(
            f"mod API rejected the harness (HTTP {status}): {body}. The eval pod "
            "must run with an EMPTY AIPLAYER_API_KEY on the server (HttpApiServer "
            "skips auth when the key is empty); a non-empty key means the pod "
            "template changed and every order would silently fail.")
    if status != 200 or not body.get("id"):
        raise HarnessError(
            f"order not accepted: status={status} body={body!r}. Any non-200 "
            "from /telemetry/orders is a harness fault, never a scored miss.")

    return OrderResult(order_id=str(body["id"]), bot=bot, text_sent=text,
                       text_expected=_expect_after_rewrite(world, text),
                       accepted=True, http_status=status, body=body)


def _run_python_in_pod(world, source: str, timeout: int = 60) -> tuple[int, str, str]:
    """Run Python in the agent container by piping source to `python3 -`.

    NOT `python3 -c "<source>"`: the source crosses ssh, kubectl and sh before
    it reaches Python, and a `-c` string survived none of those layers intact
    when this was first written (three real SyntaxErrors). Stdin has no
    quoting layer.
    """
    proc = subprocess.run(
        ["kubectl", "exec", "-i", "-n", world.namespace, world.pod_name,
         "-c", "agent", "--", "python3", "-B", "-"],
        input=source, capture_output=True, text=True, timeout=timeout)
    return proc.returncode, proc.stdout, proc.stderr


@dataclass
class Decline:
    """An L3 refuse/clarify for this order, read from the plan archive.

    The agent archives every plan it writes, and a declined plan carries
    `meta = {"declined": "clarify"|"refuse", "reason": <the question>}`
    (plan_orchestrator.call_plan's PlanClarification branch). The archive is
    therefore the record of the bot's OWN decision -- the harness does not
    guess it from chat or from a missing plan.

    `task` is the archived plan's task text, so the caller can refuse to read
    a decline that belongs to some earlier order.
    """
    path: str
    declined: str          # "clarify" | "refuse"
    reason: str
    task: str


def read_declines(world) -> list[Decline]:
    """Every archived declined plan, newest last.

    Unreadable archive -> HarnessError. An empty list is a fact ("nothing
    declined yet"), a failed read is not: treating them the same would let a
    pod we cannot read look like a bot that planned fine.
    """
    source = (
        "import glob, json, os\n"
        "d = os.path.join(os.getenv('AIBOT_PLANS_DIR', '/tmp/eval-plans'), 'archive')\n"
        "out = []\n"
        "for p in sorted(glob.glob(d + '/*.json'), key=os.path.getmtime):\n"
        "    try:\n"
        "        j = json.load(open(p))\n"
        "    except Exception:\n"
        "        continue\n"
        "    m = j.get('meta') or {}\n"
        "    if m.get('declined') in ('clarify', 'refuse'):\n"
        "        out.append({'path': p, 'declined': m.get('declined'),\n"
        "                    'reason': str(m.get('reason') or ''),\n"
        "                    'task': str(j.get('task') or '')})\n"
        "print(json.dumps(out))\n"
    )
    rc, out, err = _run_python_in_pod(world, source)
    lines = [ln for ln in out.strip().splitlines() if ln.strip()]
    if rc != 0 or not lines:
        raise HarnessError(
            "could not read the plan archive in the pod, so whether the bot "
            f"declined is unknown (rc={rc}): {err.strip()[-300:]}")
    return [Decline(**d) for d in json.loads(lines[-1])]


def _expect_after_rewrite(world, text: str) -> str:
    """The text the planner should see, after `_resolve_marked_area`.

    MEASURED behaviour: "come to the marked area" becomes
    "come to the -1446 55 -646" against the live mark buffer, so the rewrite is
    real and order-dependent. The expected text is therefore computed by
    calling the SAME function the agent calls, inside the pod — never by
    re-implementing the rewrite here (test-must-not-rebuild-the-render) and
    never by assuming the text passes through unchanged.
    """
    source = (
        "import sys, json\n"
        "sys.path.insert(0, '/opt/aibot-agent')\n"
        "import agent\n"
        f"print(json.dumps(agent._resolve_marked_area({json.dumps(text)})))\n"
    )
    rc, out, err = _run_python_in_pod(world, source)
    lines = [ln for ln in out.strip().splitlines() if ln.strip()]
    if rc != 0 or not lines:
        # Falling back to the unrewritten text would let the later comparison
        # pass vacuously whenever a rewrite did happen. Raise instead — and as
        # a HarnessError, because not being able to ask the pod is the
        # harness's fault, not the bot's.
        raise HarnessError(
            "could not evaluate _resolve_marked_area in the pod, so the expected "
            f"plan text is unknown (rc={rc}): {err.strip()[-300:]}")
    return json.loads(lines[-1])


def wait_for_plan(world, order: OrderResult, timeout_s: int = 180,
                  poll_s: int = 5) -> dict:
    """Wait for the plan this order produced, and return what was observed.

    READS THE EVENT STREAM, not the log: `l3_plan_created` is pushed to the
    dashboard's shared state (agent.py:2062) and served at GET /api/events.
    Nothing prints it to stdout, so grepping `kubectl logs` for that string can
    never match — an earlier version of this function did exactly that and
    would have reported "no plan" for every successful order.

    The event carries `bot` and `task`, so it is filtered on BOTH: the pod runs
    five bots and the event ring is shared, and matching on text alone would
    let another bot's plan (or a stale event before the reset) satisfy this
    order.

    Returns {"found", "line", "matched", "waited_s", "events_seen"}.
    """
    deadline = time.time() + timeout_s
    t0 = time.time()
    needle = order.text_expected.strip().lower()[:60]
    seen: list[dict] = []
    source = (
        "import json, urllib.request\n"
        "url = 'http://localhost:5000/api/events?since=0'\n"
        "r = urllib.request.urlopen(url, timeout=10)\n"
        "print(json.dumps(json.loads(r.read().decode())))\n"
    )
    while time.time() < deadline:
        # A DECLINED order never produces an l3_plan_created event, so waiting
        # only on the event stream would burn the whole plan ceiling on an order
        # the bot already refused or asked about -- the 1580s store_in_chest
        # hang. A decline is the bot's answer: stop now and report it, SCOPED to
        # this order's task text so a decline left by an earlier order in the
        # same pod cannot satisfy it (the archive is append-only).
        try:
            for d in read_declines(world):
                if needle and needle in d.task.lower():
                    return {"found": False, "matched": False, "declined": d,
                            "line": "", "waited_s": round(time.time() - t0, 1),
                            "events_seen": len(seen)}
        except HarnessError:
            pass            # a failed decline read is not "declined"; keep waiting
        try:
            rc, out, _err = _run_python_in_pod(world, source, timeout=30)
        except subprocess.SubprocessError:
            rc, out = 1, ""
        if rc == 0:
            for ln in out.strip().splitlines():
                if not ln.strip():
                    continue
                try:
                    payload = json.loads(ln)
                except json.JSONDecodeError:
                    continue
                for ev in payload.get("events", []):
                    if ev.get("type") != "l3_plan_created":
                        continue
                    if str(ev.get("bot", "")).lower() != order.bot.lower():
                        continue
                    seen.append(ev)
                    task = str(ev.get("task", "")).lower()
                    if needle and needle in task:
                        return {"found": True, "matched": True,
                                "line": json.dumps(ev)[:400],
                                "waited_s": round(time.time() - t0, 1),
                                "events_seen": len(seen)}
        time.sleep(poll_s)
    return {"found": bool(seen), "matched": False,
            "line": json.dumps(seen[-1])[:400] if seen else "",
            "waited_s": round(time.time() - t0, 1),
            "events_seen": len(seen)}


def order_correlation_gap() -> str:
    """What task 2.2 says is missing, stated so it is not mistaken for done.

    `l3_plan_created` carries no order id and lives in a 200-event ring. So
    `wait_for_plan` above correlates by BOT plus TEXT, which is weaker: two
    orders with the same text to the same bot in one run are
    indistinguishable. Closing that needs an order id on the event — a separate
    agent change, not something the harness can supply.
    """
    return ("l3_plan_created carries no order id; the harness correlates by bot "
            "plus plan text, so two identical texts to one bot in a run cannot "
            "be told apart")

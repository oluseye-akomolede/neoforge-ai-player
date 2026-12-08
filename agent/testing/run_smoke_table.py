"""Drive one eval trial per task, one pod at a time, and print the smoke table.

The lead's order (12-01 10:10Z, item 2): "one trial per task, all 12 + 2 vague,
one pod at a time; columns task, pass/fail, cause, seconds". This script is that
driver, and it lives here rather than in a shell one-liner because a number
quoted from an untracked command cannot be re-derived later
(see memory: measurement-must-live-in-the-repo).

WHAT IT DOES PER TASK
---------------------
1. sweep any leftover eval pod + DB from an earlier task (the same
   `eval_world.sweep_leftovers` the runner's own start-of-run uses), so a crash
   in task N never contaminates task N+1. Printed with its own arithmetic.
2. run `run_round_trip.py --task <t> --trial <tag> --json` in a subprocess, one
   at a time, capturing stdout (the JSON report) and stderr (the log).
3. read the report's `outcome` (== "passed" means pass) / `elapsed_s` /
   `trajectory.cause`. The runner has no top-level `ok` boolean.
4. accumulate a row and move on. A task that crashes the runner (non-zero exit
   with no JSON) is a row too: "ERROR", with the tail of stderr as the cause.

A row is NOT a verdict on the bot. A task whose plan fails is a legitimate
"fail" row; the suite's job here is to report what happened per task, not to
average it. `--report-dir` keeps each task's full JSON for diagnosis.

USAGE (from agent/, with the kubectl shim on PATH):
    PATH=/tmp/evalbin:$PATH nice -n 19 python3 testing/run_smoke_table.py \
        --trial smoke1 --report-dir /tmp/smoke1 [--only task1,task2] [--tasks ...]

It is safe to Ctrl-C: an interrupted run leaves the current pod, and the next
invocation's start-of-run sweep deletes it.
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import subprocess
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import eval_world as EW          # noqa: E402
import task_suite as TS          # noqa: E402

DEFAULT_TASK_ORDER = [
    # Criteria-decidable tasks first (fast sanity), then the world-check ones.
    "talk_and_report",     # report-only control, no world needed? still a pod today
    "give_and_count",
    "mine_stone",
    "mine_iron",
    "craft_pickaxe",
    "smelt_iron",
    "goto_coords",
    "placed_block",
    # world-check tasks (harness-side predicates over RCON)
    "come_to_me",
    "clear_area",
    "build_hut",
    "store_in_chest",
    "survive_night",
    "return_to_cleared",
    # vague orders (spec 4.2): scored on the measured outcome; a clarify is a
    # fail with cause asked_to_clarify, not a hang.
    "o3",   # "go to the area that you cleared" -- return_to_box, no coords
    "o1",   # "mine all of the blocks on our current island" -- mined, drops
]


def _sweep() -> dict:
    """Delete any leftover eval pod + DB; return the sweep's own arithmetic."""
    return EW.sweep_leftovers()


def _run_one(task: str, trial: str, plan_timeout: int, close_timeout: int,
             report_dir: pathlib.Path, ledger: str = "",
             frontier: bool = False) -> dict:
    """Run one task to completion; return its row (never raises on task failure)."""
    tag = f"{trial}-{task}"
    cmd = [sys.executable, str(HERE / "run_round_trip.py"),
           "--task", task, "--trial", tag, "--name", tag, "--json",
           "--plan-timeout", str(plan_timeout),
           "--close-timeout", str(close_timeout)]
    if ledger:
        cmd += ["--ledger", ledger]
    if frontier:
        cmd += ["--frontier"]
    t0 = time.time()
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=plan_timeout + close_timeout + 900)
    wall = round(time.time() - t0, 1)
    (report_dir / f"{tag}.json").write_text(proc.stdout or "")
    (report_dir / f"{tag}.err").write_text(proc.stderr or "")
    # stdout is the JSON report; stderr is the human log.
    report = None
    if proc.stdout.strip():
        try:
            report = json.loads(proc.stdout)
        except json.JSONDecodeError:
            # The report may be preceded by log lines on stdout in some paths;
            # take the last balanced JSON object.
            report = _last_json_object(proc.stdout)
    row = {"task": task, "trial": tag, "rc": proc.returncode, "wall_s": wall}
    # A pod that disappeared mid-trial IS teardown by the runner, whatever
    # asked for the position: read_bot_position raises this when exec says
    # NotFound past its grace, and nothing in the harness deletes the pod
    # except teardown. Relabelling it "verdict recovered from disk" (r5q1
    # give_and_count, 434s) hid the cause behind a word for something else.
    pod_lost = "pod" in (proc.stderr or "") and "is gone (NotFound" in (proc.stderr or "")
    if report is None:
        # #2: the runner saves the graded verdict to disk BEFORE teardown, so a
        # teardown failure (e.g. `kubectl delete pod` timing out) can lose the
        # stdout JSON but not the grade. Read the durable report; a real PASS
        # followed by a teardown error must read as pass with a teardown note.
        saved = EW.TRIAL_LOG_DIR / tag / "report.json"
        if saved.is_file():
            try:
                report = json.loads(saved.read_text())
                row["cause_extra"] = (
                    "unscored: pod lost mid-trial (no grade was taken; the "
                    "saved report has no outcome)"
                    if report.get("outcome") is None and pod_lost
                    else "verdict recovered from disk after teardown error")
            except (OSError, json.JSONDecodeError):
                report = None
    if report is None:
        tail = "\n".join((proc.stderr or "").strip().splitlines()[-6:])
        # The round-trip runner deliberately refuses a needs_world=False task
        # (rc=2, "a round-trip is pointless for it"). That is a routing fact,
        # not a measured failure: its criterion is result_text, and the in-pod
        # settle never passes a last_result_text, so a round-trip can never
        # settle it. Record it as not-round-trippable, not ERROR, so it stops
        # inflating the harness-error count.
        if proc.returncode == 2 and "come_to_me is dropped from v1" in (proc.stderr or ""):
            # Owner dropped come_to_me from v1 (12-01 13:52Z): it needs a real
            # second player, and bots cannot see other bots
            # (BotPlayer.java:97-100). The runner refuses it; record the exact
            # reason as not-measured, never as a pass/fail/error.
            row["verdict"] = "not measured"
            row["cause"] = ("no real player on the eval server; bots cannot "
                            "see other bots (BotPlayer.java:97-100)")
            row["seconds"] = wall
            return row
        if proc.returncode == 2 and "needs_world=False" in (proc.stderr or ""):
            row["verdict"] = "not round-trippable"
            row["cause"] = "needs_world=False: criterion is result_text, which " \
                           "the in-pod settle cannot reproduce"
            row["seconds"] = wall
            return row
        row["verdict"] = "ERROR"
        row["cause"] = f"runner produced no JSON (rc={proc.returncode}); {tail}"
        row["seconds"] = wall
        return row
    # The round-trip runner records success as outcome == "passed" (see
    # run_round_trip.py: since {rt.passed} -> outcome "passed"). It has no
    # top-level "ok" boolean, so reading one silently marked every genuine
    # pass as "fail". Pass iff outcome is exactly "passed".
    #
    # F-1 (reviewer, 12-01 18:25Z): a HARNESS failure is not a bot failure.
    # `run_round_trip.py` emits "harness error: <msg>" when the harness itself
    # broke (no grade exists) and "boot failed" when the pod never produced a
    # memory peak (infrastructure). Counting either as "fail" corrupts the
    # arm comparison -- the grading-integrity requirement excludes harness
    # errors from success rates. Bucket them as ERROR (the existing
    # harness-failure verdict), never "fail". Only a graded bot outcome
    # ("observed but NOT passed: ..." / "incomplete: ...") is a "fail".
    outcome = report.get("outcome")
    if _is_harness_outcome(outcome):
        row["verdict"] = "ERROR"
    elif outcome == "passed":
        row["verdict"] = "pass"
    else:
        row["verdict"] = "fail"
    # ONE SOURCE OF TRUTH (lead, 12-02): the runner now mirrors the cause to
    # the report's top-level `cause` (from trajectory.cause / harness_error /
    # outcome). Render that first so the table and the JSON can never disagree
    # on the cause (was: table "bad_plan", JSON `cause` None).
    cause = report.get("cause")
    if not cause:
        cause = (report.get("trajectory") or {}).get("cause")
    if cause:
        row["cause"] = (cause.get("reason") if isinstance(cause, dict)
                        else str(cause))
    else:
        row["cause"] = "-" if row["verdict"] == "pass" else (outcome or "-")
    # Surface WHY a row needed disk recovery: a teardown error can lose the
    # stdout JSON while the durable report.json still holds a partial grade.
    # Without this the row reads a bare "-" and looks like an unexplained
    # harness ERROR (seen on store_in_chest, 2026-12-02).
    if row.get("cause_extra") and row.get("cause") in (None, "-"):
        row["cause"] = row["cause_extra"]
    row["seconds"] = report.get("elapsed_s", wall)
    row["outcome"] = report.get("outcome", "-")
    # F (lead 12-01 20:41Z): the bot's OWN end-of-trial inventory read is the
    # arbiter for item-count tasks (mine_stone). The bot's self-grade is not
    # ground truth; the count it actually holds is. Put it in the row so a
    # mine_stone fail can be read as "real bot fail (<16)" vs "grade wrong
    # (>=16)" without re-opening the pod log.
    inv = report.get("inventory")
    if inv:
        row["inventory"] = inv
    # E (lead 12-01 22:48Z): score a world_state task by the SPEC'S SEPARATE
    # FIELDS, not one folded pass. smelt_iron can meet its goal in the world
    # (3 ingots settled True) while its plan never emits a plan_close -- a
    # product gap we are NOT fixing in v1. Showing "goal met in world" next to
    # "plan closed" keeps the arms comparable: a bot that makes the ingots is
    # distinguishable from one that never did, regardless of the close path.
    traj = report.get("trajectory") or {}
    if traj.get("strategy") is not None or traj.get("settled") is not None:
        row["goal_met_in_world"] = (traj.get("settled") is True)
        row["plan_closed"] = (traj.get("close_status") == "complete")
    # SPAWN GUARD (lead 12-02 10:33Z): each trial's start terrain is seed-fixed,
    # but the spawn is the bot's reported position, not a pinned coordinate. If a
    # trial spawned somewhere other than the reference (0,118,0) it faced a
    # possibly different world; flag it so the table never compares trials across
    # worlds without saying so. This does not change the verdict -- it annotates.
    spawn = report.get("start_spawn")
    if isinstance(spawn, dict):
        row["start_spawn"] = [spawn.get("x"), spawn.get("y"), spawn.get("z")]
        row["spawn_ok"] = (row["start_spawn"] == [0, 118, 0])
        if not row["spawn_ok"]:
            row["spawn_note"] = (f"spawn {row['start_spawn']} != reference "
                                 f"[0, 118, 0]: different start world")
    return row


def _yn(v) -> str:
    return "yes" if v else "no"


def _inventory_cause(inv: dict) -> str:
    """One-line item-count summary for the cause column (F)."""
    if not isinstance(inv, dict):
        return ""
    items = inv.get("items")
    if not isinstance(items, dict):
        return ""
    # Criterion-relevant items first, then the rest by count.
    want = ("minecraft:cobblestone", "minecraft:stone",
            "minecraft:raw_iron", "minecraft:iron_ingot")
    parts = [f"{k.replace('minecraft:', '')}={items[k]}" for k in want
             if isinstance(items.get(k), int) and items.get(k)]
    if not parts:
        return "inventory: (no criterion item)"
    return "inventory: " + " ".join(parts)


def _exclude_not_measured(order, not_measured):
    """Drop any task named in --not-measured from the run order.

    A --not-measured task already gets a stub row (so it is never silently
    omitted). If it were also left in `order` the loop would run it and append
    a SECOND, real row, and the table would list the task twice and miscount the
    footer (build_hut, 2026-12-02: rendered "not measured" AND "pass", 17 tasks
    for 16). Exclusion makes the stub the only row.
    """
    excluded = {s.split(":", 1)[0].strip() for s in not_measured
                if ":" in s or s.strip()}
    return [t for t in order if t not in excluded]


def _is_harness_outcome(outcome) -> bool:
    """True if `outcome` is a harness/infra failure, not a graded bot result.

    Producer strings (see run_round_trip.py): "harness error: <msg>" when the
    harness broke (no grade exists); "harness refusal: <msg>" for the
    displacement safety refusal; "boot failed" when the pod never came up
    (infrastructure); "setup_clear_failed: <msg>" when a two-order trial's
    SETUP order did not complete, so the order under test was never sent and
    no grade of it exists. None of these is a bot outcome, so none may count as
    a task failure in the arm comparison (F-1, reviewer 12-01 18:25Z).
    """
    if not isinstance(outcome, str):
        return outcome is None
    return (outcome.startswith("harness error")
            or outcome.startswith("harness refusal")
            or outcome.startswith("setup_clear_failed")
            or outcome == "boot failed")


def _last_json_object(text: str):
    """Best-effort: parse the last top-level {...} block in `text`."""
    end = text.rfind("}")
    while end != -1:
        start = text.rfind("\n{", 0, end)
        if start == -1:
            start = text.find("{")
        chunk = text[start:end + 1]
        try:
            return json.loads(chunk)
        except json.JSONDecodeError:
            end = text.rfind("}", 0, end)
    return None


def _agent_digest() -> str:
    """The agent image the run used, read from the pod template.

    Read, never hand-typed: the table must name the exact image it ran
    against (a digest typed into a doc can drift from the pinned template).
    """
    tpl = HERE / "pod-template.yaml"
    try:
        for line in tpl.read_text().splitlines():
            s = line.strip()
            if s.startswith("image:") and "/agent@" in s:
                return s.split("image:", 1)[1].strip()
    except OSError:
        pass
    return "(agent image not found in pod-template.yaml)"


def _fmt_table(rows: list[dict]) -> str:
    head = f"{'task':20s} {'pass/fail':9s} {'seconds':>8s}  cause"
    lines = [f"agent image: {_agent_digest()}", head, "-" * len(head)]
    for r in rows:
        cause = r['cause']
        # E: world_state tasks show goal-in-world and plan-closed side by side,
        # so a bot that met the goal but whose plan never closed is not hidden.
        if "goal_met_in_world" in r:
            cause = (f"goal met in world: {_yn(r['goal_met_in_world'])} | "
                     f"plan closed: {_yn(r['plan_closed'])}  |  {cause}")
        inv = _inventory_cause(r.get("inventory"))
        if inv:
            cause = f"{cause}  |  {inv}"
        if r.get("spawn_ok") is False:
            cause = f"{cause}  |  SPAWN DIVERGED: {r.get('spawn_note', '')}"
        lines.append(f"{r['task']:20s} {r['verdict']:20s} {str(r['seconds']):>8s}  {cause}")
    npass = sum(1 for r in rows if r["verdict"] == "pass")
    nfail = sum(1 for r in rows if r["verdict"] == "fail")
    nerr = sum(1 for r in rows if r["verdict"] == "ERROR")
    nnm = sum(1 for r in rows if r["verdict"] == "not measured")
    nrt = sum(1 for r in rows if r["verdict"] == "not round-trippable")
    lines.append("-" * len(head))
    tail = f"{len(rows)} tasks: {npass} pass, {nfail} fail, {nerr} error"
    if nnm:
        tail += f", {nnm} not measured"
    if nrt:
        tail += f", {nrt} not round-trippable"
    ndiv = sum(1 for r in rows if r.get("spawn_ok") is False)
    if ndiv:
        tail += f", {ndiv} spawned off-reference (0,118,0)"
    lines.append(tail)
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--trial", default="smoke1")
    ap.add_argument("--report-dir", default="/tmp/smoke")
    ap.add_argument("--tasks", default="", help="comma list; default = full order")
    ap.add_argument("--only", default="", help="comma list; run only these")
    ap.add_argument("--plan-timeout", type=int, default=1200)
    ap.add_argument("--close-timeout", type=int, default=600)
    ap.add_argument("--not-measured", action="append", default=[],
                    metavar="TASK:REASON",
                    help="emit a 'not measured' row for TASK with REASON, "
                         "without running it (e.g. come_to_me:'no player "
                         "stand-in possible'). Repeatable.")
    ap.add_argument("--ledger", default="",
                    help="run ledger file of metered $ per completed trial; the "
                         "spend gate reads its sum before every trial. Each "
                         "trial is a fresh pod, so this file is the only "
                         "cross-trial spend record.")
    ap.add_argument("--frontier", action="store_true",
                    help="run trials on the paid frontier arm")
    args = ap.parse_args(argv)

    order = [t.strip() for t in args.tasks.split(",") if t.strip()] or list(DEFAULT_TASK_ORDER)
    known = {t.name for t in TS.TASKS}
    # Validate the names the user TYPED, before filtering: a typo in --only
    # used to filter to an empty set and print a zero-row table as if that were
    # a result (a silent no-op that reads like success). Names are valid if the
    # suite knows them, whether or not they are in the default order.
    wanted = [t.strip() for t in args.only.split(",") if t.strip()]
    typed = list(order) + wanted
    unknown = [t for t in typed if t not in known]
    if unknown:
        print(f"unknown task(s): {unknown}; known: {sorted(known)}", file=sys.stderr)
        return 2
    if wanted:
        order = [t for t in wanted]

    report_dir = pathlib.Path(args.report_dir)
    report_dir.mkdir(parents=True, exist_ok=True)
    print(f"trial={args.trial} tasks={len(order)} report_dir={report_dir}", file=sys.stderr)

    rows: list[dict] = []
    # "not measured" rows first: a task we deliberately do NOT run still gets a
    # row so the table never silently omits it (an absent row reads as "passed
    # by omission", which is the same silent-no-op class as an empty --only).
    for spec in args.not_measured:
        if ":" not in spec:
            print(f"--not-measured needs TASK:REASON, got {spec!r}",
                  file=sys.stderr)
            return 2
        nm_task, nm_reason = spec.split(":", 1)
        nm_task = nm_task.strip()
        if nm_task not in known:
            print(f"--not-measured unknown task {nm_task!r}; "
                  f"known: {sorted(known)}", file=sys.stderr)
            return 2
        rows.append({"task": nm_task, "trial": f"{args.trial}-{nm_task}",
                     "verdict": "not measured", "seconds": "-",
                     "cause": nm_reason.strip()})
        print(f"[{nm_task}] not measured: {nm_reason.strip()}", file=sys.stderr)

    # A --not-measured task is EXCLUDED from scoring: do not run it, or the
    # loop appends a second, real row for the same task and the table shows it
    # twice (seen on 2026-12-02: build_hut rendered as both "not measured" and
    # "pass", and the footer counted 17 tasks for 16).
    order = _exclude_not_measured(order, args.not_measured)

    for task in order:
        before = _sweep()
        print(f"[{task}] pre-sweep pods_deleted={before.get('pods_deleted')} "
              f"dbs_deleted={before.get('dbs_deleted')}", file=sys.stderr)
        print(f"[{task}] running ...", file=sys.stderr, flush=True)
        try:
            row = _run_one(task, args.trial, args.plan_timeout,
                           args.close_timeout, report_dir,
                           ledger=args.ledger, frontier=args.frontier)
        except subprocess.TimeoutExpired:
            row = {"task": task, "trial": f"{args.trial}-{task}",
                   "verdict": "ERROR", "cause": "runner wall-clock timeout",
                   "seconds": "-", "verdict_detail": "timeout"}
        rows.append(row)
        print(f"[{task}] -> {row['verdict']} ({row.get('seconds')}s) {row['cause']}",
              file=sys.stderr, flush=True)
        # Persist after every row so an interrupt still leaves the table so far.
        (report_dir / "table.json").write_text(json.dumps(rows, indent=2))
        (report_dir / "TABLE.txt").write_text(_fmt_table(rows) + "\n")

    after = _sweep()
    print(f"[final] sweep pods_deleted={after.get('pods_deleted')} "
          f"dbs_deleted={after.get('dbs_deleted')}", file=sys.stderr)
    table = _fmt_table(rows)
    print(table)
    return 0


if __name__ == "__main__":
    sys.exit(main())

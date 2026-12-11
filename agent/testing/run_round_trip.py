#!/usr/bin/env python3
"""Run ONE eval task end-to-end against a live eval pod and print the report.

The 2.x review point, as a command:
  python3 run_round_trip.py --task give_and_count --trial t1

It creates the pod, waits for boot, resets the trial's plan/trajectory roots,
submits one order, waits for the plan and the plan_close, settles it with the
pod's own criteria_eval, and prints every observation plus the world/memory
evidence the report must carry.

Why `--model` is a parameter and not inherited: the agent loads EVERY
`profiles/*.json` as a bot, and the image ships five bots already on
`qwen3.8:27b-q4_K_M`. A pod created from the template alone would run this
eval bot on the code's DEFAULT (`qwen3-coder:30b`). So the eval bot's model is
written into its profile in the pod and read back before the order is sent —
an arm asserted from the file the agent will read, not from an env assumption.

Local model, by construction: `--model qwen3.8:27b-q4_K_M` with `L4_ENABLED`
false, so the only model on the path is the cluster's own Ollama.
"""

import argparse
import json
import os
import pathlib
import re
import sys
import time

# `l3_planner` lives in the PARENT directory (agent/), while this module and the
# rest of the runner's imports live here in agent/testing/. The live 5x driver
# runs `cd agent/testing && python3 run_smoke_table.py`, so the parent is NOT on
# sys.path there. Without this, a bare `import l3_planner` only resolves when the
# process happens to be started from the repo root -- which is exactly how a
# stale host worktree and the shipped image came to disagree during the
# 2026-12-03 5x. Put the parent on the path explicitly, independent of cwd.
_AGENT_DIR = str(pathlib.Path(__file__).resolve().parent.parent)
if _AGENT_DIR not in sys.path:
    sys.path.insert(0, _AGENT_DIR)

import eval_world as EW
import failure_reasons as FR
import l3_planner as _L3  # noqa: E402  (needs _AGENT_DIR on sys.path first)
import metrics as M
import order_path as OP
import round_trip as RT
import task_suite as TS


def _why(w) -> dict:
    """A `failure_reasons.Why` as plain fields. `Why` is a frozen dataclass
    with no as_dict, and a tuple would put an unnamed reason in the report."""
    return {"reason": w.reason, "label": w.label, "detail": w.detail,
            "measured": w.measured, "promoted": w.promoted}


def failure_cause_for(rt, records, task, *, classify) -> dict | None:
    """The classifier's verdict, or None for a PASSING trial.

    `failure_reasons.classify` answers "why did this fail" and has no success
    exit: a passing trial falls to its last branch and comes back as
    `action_failed`. Asking it about a pass is how a clean world_state pass
    (v1b) was labelled an action failure. A pass has no failure reason, so this
    returns None for one and never calls the classifier at all. `classify` is
    injected so a test drives the real decision without the module.
    """
    if rt.passed:
        return None
    return _why(classify(records, order_text=task.order_text,
                         timed_out=bool(rt.plan_found and not rt.plan_close)))


def _set_bot_model(world, model: str) -> dict:
    """Prove the eval bot's model AND that the server really serves that tag.

    Two separate facts, both required:
      * what the agent's OWN `load_profiles()` resolves for this bot — the
        profile the ConfigMap mounted actually took effect (a wrong dir or
        bad JSON would otherwise surface as a mystery default at plan time);
      * what `/api/tags` lists RIGHT NOW. The profile naming a tag is a
        request; only the tags endpoint is the fact. A renamed or removed
        model would otherwise fail mid-plan and be read as a bot failure.

    Both are read at trial time and both go in the report.
    """
    # The ConfigMap's files land in the mount a moment after the mount exists,
    # and the loader can lag the file: read the loader itself until it
    # resolves, so the wait and the read are the same call (runs t6/t8/t9).
    names = EW.read_profiles_in_pod(world)
    if not names:
        raise OP.HarnessError(
            f"the agent's loader never resolved any profile from "
            f"{EW.EVAL_PROFILES_MOUNT} within 120s — the ConfigMap did not "
            "mount where PROFILES_DIR points, or the JSON was rejected")
    got = {"model": names.get(world.bot_name), "bots": sorted(names)}
    if got.get("model") != model:
        raise OP.HarnessError(
            f"eval bot {world.bot_name!r} would run model {got.get('model')!r}, "
            f"not the arm's {model!r} — the mounted profile did not take")

    # Second fact, read now: the server's own tag list.
    tags = EW.model_tags(world)
    if model not in tags["names"]:
        raise OP.HarnessError(
            f"the arm asks for {model!r} but /api/tags lists {tags['names']!r}. "
            "A tag the server does not serve is a harness fault, not a bot "
            "failure — re-run against a tag in that list.")
    got["server_tags"] = tags
    got["server_has_model"] = True
    return got


class _PrereqTask:
    """A task's grading fields wearing a different order text.

    `run_one` keys everything it submits on `task.order_text`, so running a
    prerequisite through it needs an EvalTask-like object whose order is the
    prerequisite. Everything else -- criteria, world_check, expectations --
    stays the task under test's, so the settlement this prerequisite records
    is read the same way a normal trial's is. Only the order text differs,
    which is the point: the bot must be made to do the work, not be told the
    result.
    """

    def __init__(self, task, order_text):
        self._task = task
        self.name = task.name
        self.order_text = order_text
        self.criteria = task.criteria
        self.expects_strategy = task.expects_strategy
        self.decidable = task.decidable
        # The prerequisite is graded only on whether the bot completed the
        # order (close_status); the task's own world check (e.g. return_to_box)
        # describes the order *under test* and would be meaningless here. A
        # world check that ran against the prerequisite would put a bogus
        # result in `report["prereq"]` that reads like evidence about the bot.
        self.world_check = ""
        self.setup_inventory = task.setup_inventory
        self.prereq_order = ""      # never recursive

    def __getattr__(self, item):
        # world_placeholders() and friends read fields off the task; anything
        # not overridden above comes from the task under test.
        return getattr(self._task, item)


def _json_safe(obj):
    """Return `obj` with every dict key a str and every container JSON-safe.

    json.dumps(default=str) only converts VALUES, never dict KEYS, so the raw
    world readings -- keyed by (x, y, z) tuples for store_in_chest and
    build_hut (_read_cells) -- raised "keys must be str" and NO report file was
    written for exactly the tasks the end-state block exists for. Tuple keys
    become "x,y,z"; tuples elsewhere become lists. Never raises.
    """
    if isinstance(obj, dict):
        return {(k if isinstance(k, str) else ",".join(str(p) for p in k)
                 if isinstance(k, tuple) else str(k)): _json_safe(v)
                for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_safe(v) for v in obj]
    if isinstance(obj, (str, int, float, bool)) or obj is None:
        return obj
    return str(obj)


# `frontier` is a verdict, not a default: a trial that has not been labelled
# from its own call records must not read as either arm.
_ARM_PENDING = "pending"

# The per-call usage line l3_planner.log_usage writes for every L3 call, on
# success and on error. Kept as ONE pattern: the log producer and this reader
# disagreeing is how a trial gets labelled from a line that no longer exists.
_L3_USAGE_LINE = re.compile(
    r"L3 (?P<phase>PLAN|EXEC|REPLAN) usage .*?arm=(?P<arm>frontier|local)\b")


def _arm_from_call_records(log_text: str) -> tuple[bool | None, dict]:
    """The arm that SERVED this trial's L3 calls, from the calls themselves.

    Returns `(frontier, evidence)`. The lead's rule (12-03):

      * every call served local            -> False
      * every call served by the frontier  -> True
      * any mix of the two                 -> None, flagged
      * no L3 call at all                  -> None, flagged

    `None` is "we could not say", and the caller must keep it that way: an
    unlabelled trial that borrowed a default is the bug this replaces.
    """
    arms = [m.group("arm") for m in _L3_USAGE_LINE.finditer(log_text or "")]
    ev = {"calls": len(arms),
          "local": arms.count("local"),
          "frontier": arms.count("frontier")}
    if not arms:
        return None, {**ev, "why": "no L3 call in this trial's log"}
    if ev["local"] and ev["frontier"]:
        return None, {**ev, "why": "mixed: both arms served L3 calls"}
    return (ev["frontier"] > 0), ev


def _metered_usd_from_log(text: str) -> float | None:
    """Sum the pod's own `COST $x (call)` ledger lines in its agent log.

    Returns None when the log holds no COST line at all: a trial that made no
    frontier call (or whose log was truncated) has no evidence of spend, and
    that must be visible as "unknown", never silently read as $0 -- an
    undercount that never surfaces is exactly how a cap gets blown.
    """
    total = 0.0
    seen = False
    for line in text.splitlines():
        # e.g. "L3 PLAN COST $0.001019 (call) cumulative=$0.0010 of cap $5.00"
        m = re.search(r"\bCOST\s+\$([0-9]+(?:\.[0-9]+)?)\s+\(call\)", line)
        if m:
            total += float(m.group(1))
            seen = True
    return total if seen else None


def _append_ledger(ledger_path, row: dict) -> None:
    """Append one completed trial's spend to the run ledger, fsync'd.

    The ledger is the ONLY cross-trial spend record that survives a trial:
    each trial runs in a fresh pod whose in-process meter dies with it, so the
    host-side sum has to be rebuilt from a file after every trial.
    """
    p = pathlib.Path(ledger_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a") as fh:
        fh.write(json.dumps(row, sort_keys=True) + "\n")
        fh.flush()
        os.fsync(fh.fileno())


def _ledger_total_usd(ledger_path) -> float:
    """Sum every completed trial's metered dollars. Fail closed on a bad file.

    A ledger that exists but cannot be parsed is NOT treated as empty: that
    would reset the running total to zero and let a spent run keep going.
    """
    p = pathlib.Path(ledger_path)
    if not p.exists():
        return 0.0
    total = 0.0
    for lineno, line in enumerate(p.read_text().splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            total += float(row["usd"])
        except (ValueError, TypeError, KeyError) as exc:
            raise OP.HarnessError(
                f"spend ledger {p} unreadable at line {lineno}: {exc}") from exc
    return total


def _label_arm_from_calls(report: dict) -> None:
    """Fold the served arm into `report["arm_model"]` from the pod's own log.

    Reads the captured log FILE (pod_logs points at a path; the text is not in
    the report), and never invents a label when the log is missing.
    """
    am = report.get("arm_model") or {}
    logs = report.get("pod_logs") or {}
    info = logs.get("agent") if isinstance(logs, dict) else None
    path = info.get("path") if isinstance(info, dict) else None
    if not path:
        report["arm_model"] = {**am, "frontier": None,
                               "arm_evidence": {"why": "no agent log to read"}}
        return
    try:
        text = pathlib.Path(path).read_text(errors="replace")
    except OSError as exc:
        report["arm_model"] = {**am, "frontier": None,
                               "arm_evidence": {"why": f"log unreadable: {exc}"}}
        return
    frontier, ev = _arm_from_call_records(text)
    report["arm_model"] = {**am, "frontier": frontier, "arm_evidence": ev}


def _save_report_durably(report: dict, name: str) -> str:
    """Write the trial report to TRIAL_LOG_DIR/<name>/report.json, fsync'd.

    Called in the `finally` BEFORE teardown, so a graded verdict survives any
    teardown failure. Returns the path written. Sorted keys + a trailing newline
    so the file is stable and diffable across runs; the content is the same
    report that is later printed to stdout, so the on-disk copy and the
    stdout copy cannot disagree.
    """
    out_dir = EW.TRIAL_LOG_DIR / name
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "report.json"
    # Marshal first, so a non-serialisable object fails here (and is recorded)
    # rather than leaving a half-written file.
    blob = json.dumps(_json_safe(report), indent=2, sort_keys=True,
                     default=str)
    with open(path, "w", encoding="utf-8") as f:
        f.write(blob)
        f.write("\n")
        f.flush()
        import os
        os.fsync(f.fileno())
    return str(path)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--task", default="give_and_count")
    ap.add_argument("--trial", default="t1")
    ap.add_argument("--name", default="")
    ap.add_argument("--model", default="qwen3.8:27b-q4_K_M",
                    help="the local model the eval bot must run on")
    ap.add_argument("--bot", default="Evaluator")
    ap.add_argument("--seed", type=int, default=20261130)
    ap.add_argument("--keep", action="store_true", help="leave the pod running")
    ap.add_argument("--plan-timeout", type=int, default=900)
    ap.add_argument("--close-timeout", type=int, default=900)
    ap.add_argument("--json", action="store_true")
    # The frontier arm is OFF by default and costs real money, so it is an
    # explicit opt-in with the model and URL NAMED on the command line rather
    # than baked into the template. Neither is a secret: the API key reaches
    # the pod by valueFrom (codesystem-deepseek:api-key) and never passes
    # through this process. Both must be given, or the arm is not enabled.
    ap.add_argument("--frontier", action="store_true",
                    help="serve L3 calls from the paid frontier arm")
    ap.add_argument("--frontier-model", default="deepseek-flash",
                    help="the frontier model tag (default: deepseek-flash)")
    ap.add_argument("--frontier-url", default="https://api.deepseek.com/v1",
                    help="the frontier chat-completions base URL")
    # Cross-trial spend record. Each trial runs in its own pod, so the
    # in-process meter cannot see earlier trials; the gate reads THIS file.
    # One path per run, shared by every trial in it (see run_smoke_table.py).
    ap.add_argument("--ledger", default="",
                    help="run ledger file of metered $ per completed trial")
    args = ap.parse_args(argv)

    task = next((t for t in TS.TASKS if t.name == args.task), None)
    if task is None:
        print(f"no task named {args.task!r}; known: "
              f"{[t.name for t in TS.TASKS]}", file=sys.stderr)
        return 2
    if not task.needs_world:
        print(f"task {task.name!r} needs_world=False; a round-trip is pointless "
              "for it — run it with task_suite directly", file=sys.stderr)
        return 2
    if task.world_check == "come_to_me":
        # Owner decision (12-01 13:52Z): come_to_me is DROPPED from v1. "Come to
        # me" resolves to the order's sender, which requires a real second
        # player on the eval server. A spawned stand-in cannot substitute: a bot
        # is inserted into playersByUUID only, not getPlayers() or the level
        # (BotPlayer.java:97-100), so the follower and RCON never see it. Rather
        # than spawn a doomed stand-in, refuse and let the report say so.
        print("come_to_me is dropped from v1: no real player on the eval server; "
              "bots cannot see other bots (BotPlayer.java:97-100) — not measured",
              file=sys.stderr)
        return 2
    if not task.decidable and not task.world_check:
        # Refuse before spending a 10Gi pod and ~20 minutes: the task has
        # neither a criterion nor a harness world check, so nothing could settle
        # it and a round-trip would measure nothing. A world_check task IS
        # scored (decidable=False only keeps it out of criteria_eval.settle), so
        # it is NOT refused here.
        print(f"task {task.name!r} is unscored (no criteria_eval criterion and "
              "no harness world check) — nothing would settle it, so a "
              "round-trip would measure nothing", file=sys.stderr)
        return 2

    name = args.name or f"o2-{task.name}-{args.trial}"
    report: dict = {"task": task.name, "trial": args.trial, "run": name,
                    "model_requested": args.model, "steps": []}

    def step(label, value=None):
        report["steps"].append({"step": label, "ok": None, "detail": value})
        return report["steps"][-1]

    # Start clean: a killed earlier run leaves a 10Gi pod and a database that
    # no deadline reclaims. Runs BEFORE create so the new pod cannot be swept,
    # and is reported (not silent) so a run that swept nothing says so.
    try:
        sweep = EW.sweep_leftovers(keep=f"eval-{name.replace('_', '-').lower()}")
    except Exception as exc:  # a broken sweep must not stop the measurement
        sweep = {"pods_found": [], "pods_deleted": [], "dbs_found": [],
                 "dbs_deleted": [], "errors": [f"sweep raised: {exc}"]}
    report["sweep"] = sweep
    s = step("sweep leftovers")
    s["detail"] = sweep
    # A sweep that could not list is reported but does not block: the pod's own
    # deadline still bounds the leak, and refusing to run would trade a
    # cluster-hygiene problem for a lost trial.
    s["ok"] = True

    # Reviewer note (12-03): the spend gate was called inside _run_against_world,
    # i.e. AFTER this line -- so a refusal still stood up a 10Gi pod and its
    # databases before stopping. "Don't start the next trial" means before the
    # world exists. Raised here it still runs after the sweep, so a refusal
    # leaves the cluster cleaner than it found it.
    _L3.assert_can_start_trial(
        prior_usd=(_ledger_total_usd(args.ledger) if args.ledger else None))
    s = step("frontier spend gate")
    s["ok"] = True
    s["detail"] = _L3.spend_snapshot()
    if args.ledger:
        s["ledger"] = {"path": args.ledger,
                       "prior_usd": _ledger_total_usd(args.ledger)}

    # The pod deadline is fixed at creation and the API server enforces exactly
    # that value, so survive_night's night-sized window has to be sized HERE,
    # before the pod exists -- it cannot be raised later by mutating a field on
    # the running world (that moves the property, not the pod). Sized from a
    # worst-case tps FLOOR so it holds at the slowest rate we accept without a
    # measurement that is impossible yet. Measured tps sizes the close wait only.
    pod_task_timeout_s = max(
        args.plan_timeout, args.close_timeout,
        EW.survive_night_task_timeout_s())
    world = EW.create_eval_world(
        name, args.bot, seed=args.seed,
        task_timeout_s=pod_task_timeout_s,
        frontier_model=(args.frontier_model if args.frontier else ""),
        frontier_url=(args.frontier_url if args.frontier else ""))
    report["pod"] = world.pod_name
    # The deadline ACTUALLY baked into the pod at creation (captured onto
    # pod_deadline_baked_s when the template was submitted), never a recomputed
    # property -- so the report cannot claim a window the API server is not
    # enforcing.
    report["pod_deadline_s"] = world.pod_deadline_baked_s
    report["db"] = world.test_db
    s = step("create_eval_world")
    # Reaching here means create_eval_world returned a world and did not raise,
    # so the step really did succeed.
    s["ok"] = True
    rc = 1
    harness_error = None
    try:
        rc = _run_against_world(world, task, args, report, step, name)
    except OP.HarnessError as exc:
        # A harness fault (arena that did not reset, dead DBs, a model arm
        # that did not take) is a RESULT, not a crash: it goes in the report
        # with the rest of the evidence and exits 1. Letting it escape would
        # print a traceback and lose every step measured before it.
        harness_error = str(exc)
        rc = 1
    finally:
        # Logs FIRST, then destroy: the containers' own lines are the only
        # record of WHY a stall stalled, and they die with the pod. Captured on
        # every exit path (including an exception this function never returns
        # from), because the interesting failures are the ones that raise.
        try:
            report["pod_logs"] = EW.capture_pod_logs(world, name)
        except Exception as exc:  # log capture must never block teardown
            report["pod_logs"] = {"error": f"capture raised: {exc}"}
        # The SCRIPTS the trial actually bound, pulled out while the pod still
        # exists. A planner-authored script lives only in the agent's memory
        # and its log dump is clipped, so without this the trial cannot be
        # explained afterwards (r16s3). Same must-not-block-teardown rule.
        try:
            report["script_sources"] = EW.capture_script_sources(world, name)
        except Exception as exc:
            report["script_sources"] = {"error": f"capture raised: {exc}"}
        # The ARM is folded in HERE, before the save, because it is derived
        # from the same pod log that was just captured (lead ruling 12-03:
        # take it from what SERVED the calls, never from the env or the
        # startup line). Doing it before _save_report_durably means the
        # verdict on disk is the labelled one, not a pending placeholder.
        try:
            _label_arm_from_calls(report)
        except Exception as exc:  # a label failure must not lose the report
            report["arm_model"] = {"tag": (report.get("arm_model") or {}).get("tag"),
                                   "frontier": None,
                                   "arm_error": f"{type(exc).__name__}: {exc}"}
        # SPEND FOR THE NEXT GATE, recorded while the pod log still exists.
        # Only frontier trials spend money, so only they need a ledger row;
        # a local trial appends an explicit 0 so the ledger stays one row per
        # trial and the sum can be audited against the run.
        if args.ledger:
            try:
                agent_path = None
                logs = report.get("pod_logs") or {}
                info = logs.get("agent") if isinstance(logs, dict) else None
                if isinstance(info, dict):
                    agent_path = info.get("path")
                if args.frontier:
                    if not agent_path:
                        raise OP.HarnessError(
                            "frontier trial has no captured agent log; spend "
                            "unknown, refusing to continue the run")
                    usd = _metered_usd_from_log(
                        pathlib.Path(agent_path).read_text(errors="replace"))
                    if usd is None:
                        # Fail closed: a frontier trial with no COST line is
                        # unmeasured, and an unmeasured trial must stop the run
                        # rather than be assumed free.
                        raise OP.HarnessError(
                            "frontier trial ended with no COST line in its "
                            "agent log; spend unknown, refusing to continue "
                            "the run")
                else:
                    usd = 0.0
                _append_ledger(args.ledger, {"trial": args.trial, "task": task.name,
                                             "usd": usd})
                report["ledger_usd"] = usd
            except OP.HarnessError:
                raise
            except Exception as exc:
                raise OP.HarnessError(
                    f"could not record spend for {task.name}: "
                    f"{type(exc).__name__}: {exc}") from exc
        # THE VERDICT IS SAVED BEFORE TEARDOWN. Before this, the report lived
        # only in memory and was printed to stdout after the finally -- so a
        # teardown that raised (clear_area smoke5: `kubectl delete pod` timed out
        # at 30s AFTER the task had passed with criteria True) escaped the
        # finally, skipped the print, and discarded a fully graded PASS. Writing
        # the report to disk here means no teardown failure can ever lose a
        # verdict: the file survives even if destroy_eval_world raises.
        try:
            _save_report_durably(report, name)
            report["report_saved"] = True
        except Exception as exc:  # a failed save must not block the destroy
            report["report_saved"] = False
            report["report_save_error"] = f"{type(exc).__name__}: {exc}"
        # Everything after create_eval_world is inside this. Before it, an OOM
        # raise, a rejected order or a crashed boot left a 10Gi pod and its
        # database behind -- measured twice (t8, t9), both requiring a manual
        # kubectl delete. A harness that leaks cluster state on its own error
        # path is not a harness anyone can run repeatedly.
        if not args.keep:
            try:
                EW.destroy_eval_world(world)
                report["destroyed"] = True
            except Exception as exc:
                # A teardown failure is recorded, NEVER raised past this point:
                # the verdict is already on disk, and an uncaught exception here
                # would also skip the stdout print below.
                report["destroyed"] = False
                report["destroy_error"] = f"{type(exc).__name__}: {exc}"

    if harness_error is not None:
        report["harness_error"] = harness_error
        report["outcome"] = "harness error: " + harness_error
    # Printed HERE, after the finally, so pod_logs and destroyed are in the
    # output. Printing inside the body (where the steps are built) would omit
    # both -- a report that silently lacks the evidence it was added to carry.
    if args.json:
        # Same normalisation as the on-disk save: without it this print --
        # outside any try -- raised on tuple keys and killed the process.
        print(json.dumps(_json_safe(report), indent=2))
    else:
        _print_report(report, task, args, name)
    return rc


def _print_report(report, task, args, name) -> None:
    rt = report.get("round_trip") or {}
    boot = report.get("boot") or {}
    mr = report.get("model_resolved") or {}

    def g(key, default=None):
        return rt.get(key, default)

    print(f"run {name}  task {task.name}  trial {args.trial}")
    print(f"  pod       {report.get('pod')}")
    print(f"  boot      {boot.get('boot_s')}s  peak {boot.get('memory_peak_bytes')} B  "
          f"anon {boot.get('memory_anon_bytes')} B  "
          f"inactive_file {boot.get('memory_inactive_file_bytes')} B")
    print(f"  mods      {(report.get('mods') or {}).get('count')} jars  "
          f"hash {((report.get('mods') or {}).get('mod_set_hash') or '')[:16]}")
    print(f"  model     {mr.get('model')}")
    l3 = report.get("l3_path") or {}
    print(f"  l3 path   {l3.get('found')}  {(l3.get('line') or '')[:90]}")
    print(f"  order     {g('order_id')}  accepted={g('accepted')}")
    print(f"  plan      found={g('plan_found')} matched={g('plan_matched')} ({g('plan_waited_s')}s)")
    print(f"  close     {json.dumps(g('plan_close')) if g('plan_close') else 'NONE'}")
    print(f"  settle    satisfied={g('settled')} strategy={g('strategy')} "
          f"expected={task.expects_strategy} matched={g('strategy_matched')}")
    print(f"  reason    {g('settle_reason')}")
    cause = (report.get("trajectory") or {}).get("cause") or {}
    print(f"  cause     {cause.get('reason')}  {cause.get('detail') or ''}")
    print(f"  oom       {report.get('oom')}")
    print(f"  outcome   {report.get('outcome')}")
    for e in (g("errors") or []):
        print(f"  error     {e}")
    logs = report.get("pod_logs") or {}
    for container, info in logs.items():
        if isinstance(info, dict) and info.get("ok"):
            print(f"  logs      {container}: {info.get('lines')} lines -> {info.get('path')}"
                  f"{'  (TAIL-CAPPED)' if info.get('truncated') else ''}")
        else:
            print(f"  logs      {container}: NOT CAPTURED ({info})" if isinstance(info, dict)
                  else f"  logs      {container}: NOT CAPTURED ({info})")
    print(f"  pod deleted" if report.get("destroyed") else "  pod KEPT (--keep)")


def _gather_world_readings(world, task, anchor, night_start, box=None,
                           inventory_start=None,
                           night_tail_until=None, tps=None,
                           tail_clock=None, tail_sleep=None) -> dict:
    """Collect, over RCON, whatever `task.world_check` needs to decide.

    Every read raises WorldReadingError if the world cannot be read; that
    propagates as a harness fault, never a False verdict. `anchor` is the
    spawn coordinate the task filled from the world, so the scan is centred on
    where the bot actually is, not an assumed origin. `box` is the clear box for
    return_to_box (gathered by the caller from the world it already read).
    come_to_me, which needed a stand-in player position, is dropped from v1 and
    refused before this runs, so it is not handled here.
    """
    if task.world_check == "return_to_box":
        if not box:
            raise OP.HarnessError("return_to_box: no clear box was captured")
        # CARRY THE CALLER'S BOX, not a fresh one. The box built above carries
        # `surface_y` (the spawn feet position) so the y band is anchored on
        # the terrain the bot started on. Rebuilding it here from
        # world_placeholders produced a box WITHOUT that key, so
        # `in_box_ok` fell back to `box_y0 - 1` and graded every bot against a
        # band that did not contain its own start surface -- pass 1 of the 5x
        # run booked a bot standing dead-centre at (1.3,114.4,0.0) as "not back
        # in the box" (lead ruling, 12-03). The anchored box is the only one
        # that describes the order the bot was given.
        return {"bot_pos": EW.read_bot_position(world, world.bot_name),
                "box": dict(box)}
    if task.world_check == "mined":
        if inventory_start is None:
            raise OP.HarnessError(
                "mined: no starting inventory was captured before the plan ran")
        return {"start_inventory": inventory_start,
                "end_inventory": EW.read_inventory_counts(world)}
    x, y, z = anchor.get("x"), anchor.get("y"), anchor.get("z")
    if x is None:
        raise OP.HarnessError(
            f"world_check {task.world_check!r} needs an anchor coordinate, "
            "but the task filled no spawn placeholder")
    if task.world_check == "clear_area":
        return EW.read_clear_area_volume(world, x, y, z)
    if task.world_check == "build_hut":
        return EW.read_hut_regions(world, x, y, z)
    if task.world_check == "store_in_chest":
        # The scoped read never raises: a failed scan comes back as
        # `unreadable`, which the caller books as a harness error (lead call
        # (4)(b), 12-02), with the scan's own scope and any chest it found, so
        # the next run says whether the chest is out-of-box instead of just
        # raising. A chest BLOCK with an unreadable Items read keeps
        # read_chests' old meaning (found, contents unread).
        # The result is handed back EVEN WHEN THE SCAN FAILED, so the report
        # carries the chest cells found before the failure; only the verdict
        # is withheld (the check treats it as a harness fault).
        return EW.read_chests_scoped(world, x, y, z, extra_half_height=1)
    if task.world_check == "survive_night":
        if night_start is None:
            raise OP.HarnessError(
                "survive_night: no start daytime was captured before the plan ran")
        # The tail: a bot that closed its plan at sunrise (before the wrap) has
        # not failed; the harness watches on until dawn so the grade is taken
        # in the window survive_night_ok accepts. Bounded by the EXISTING
        # survive_night deadline (`night_tail_until`), so no bound is raised.
        # `tail_clock`/`tail_sleep` are injected by tests so the dawn tail is
        # driven by a scripted clock instead of the wall clock; production
        # leaves them None and `read_night_readings` uses time.time/time.sleep.
        tail_kw = {}
        if tail_clock is not None:
            tail_kw["clock"] = tail_clock
        if tail_sleep is not None:
            tail_kw["sleep"] = tail_sleep
        return EW.read_night_readings(world, world.bot_name, night_start,
                                      tail_until=night_tail_until,
                                      tail_ticks_until_wrap=EW.ticks_to_wrap(
                                          night_start),
                                      tps=tps,
                                      **tail_kw)
    raise OP.HarnessError(f"unknown world_check {task.world_check!r}")


def night_deadline_needed_s(tps: float) -> int:
    """ActiveDeadlineSeconds needed to cover the night at `tps` ticks/second.

    Mirrors how the pod is actually sized at creation: `activeDeadlineSeconds`
    is `EVAL_BOOT_MARGIN_S + 2 * task_timeout_s`, and `task_timeout_s` is
    `survive_night_task_timeout_s(tps) = 2 * survive_night_wait_s(tps)`. So the
    deadline a rate `tps` needs is `boot + 4 * wait(tps)` -- twice the single
    `boot + 2 * wait` this check demanded before the 10-54Z review, which is why
    the guard fired at ~1.94 tps while the floor named 4. Sizing the demand the
    same way the pod is sized makes the crossover equal the named floor.
    Pure so a test pins it without driving the whole trial seam.
    """
    return EW.EVAL_BOOT_MARGIN_S + 2 * EW.survive_night_task_timeout_s(tps)


def _baked_deadline_covers(baked_s: int, tps: float) -> bool:
    """True when the deadline actually written to the pod covers this night."""
    return baked_s >= night_deadline_needed_s(tps)


def _run_against_world(world, task, args, report, step, name, *,
                       tail_clock=None, tail_sleep=None) -> int:
    """The body of `main` once the world exists. Kept separate so the whole
    thing can sit inside one try/finally without re-indenting the report code.
    """
    boot = EW.measure_boot(world, timeout_s=1800)
    report["boot"] = boot
    s = step("boot")
    s["ok"] = boot.get("memory_peak_bytes") is not None
    if not s["ok"]:
        report["outcome"] = "boot failed"
        return 1

    oom = OP.assert_no_oom_kill(world)
    report["oom"] = oom
    s = step("oom guard")
    # assert_no_oom_kill RAISES on an OOM, so returning means no kill; but a
    # missing memory.max (unreadable cgroup) must not read as a clean pass.
    s["ok"] = bool(str(oom.get("memory.max", "")).isdigit())

    report["mods"] = {k: v for k, v in EW.mod_set_identity(world).items() if k != "entries"}

    # A trial whose agent cannot reach its databases measures a bot without
    # semantic memory or terrain data. That is a harness fault, not a bot
    # failure, so it raises here — before an order is submitted — instead of
    # being scored and misread. Every pre-2026-11-30 trial was in that state.
    report["db_reachable"] = EW.assert_db_reachable(world)
    s = step("eval DBs reachable")
    s["detail"] = report["db_reachable"]
    s["ok"] = True

    # 3.2: a provider call outside the gateway would escape the arm's model
    # tag, so the two switches that allow one are asserted off BEFORE any
    # order is submitted. Read from the running agent's config, not the
    # template (see read_scoring_flags_in_pod).
    flags = EW.assert_scoring_flags(world)
    report["scoring_flags"] = flags
    s = step("gateway-bypass flags off")
    s["detail"] = flags
    s["ok"] = True

    report["model_resolved"] = _set_bot_model(world, args.model)
    s = step("model arm")
    # The arm is proven by reading the model back through the agent's OWN
    # profile loader; ok only if that readback exists and is the requested one.
    mr = report["model_resolved"] or {}
    s["ok"] = bool(mr.get("model")) and (
        args.model is None or mr.get("model") == args.model)
    # The arm's model tag per trial (spec: "Same harness, different model").
    # `tag` is what the pod was asked for; `frontier` says which arm answered.
    # It is filled in below from the POD's own "planning path" line: reading
    # L3_FRONTIER_* from os.getenv here would describe the HOST running this
    # harness, not the pod, so a local harness driving a frontier pod (or the
    # reverse) would be labelled with the wrong arm.
    report["arm_model"] = {"tag": mr.get("model"), "frontier": _ARM_PENDING,
                           "frontier_requested": bool(
                               getattr(args, "frontier", False))}

    # 1.2: the eval bot must reach L3 the way prod's bots do. The agent prints
    # one "planning path:" line per bot from planner.l3_path_enabled, so this
    # is a readback of the product's own decision, not an env assumption.
    report["l3_path"] = EW.agent_startup_evidence(world)
    # The arm is NOT derivable from the startup line (lead ruling, 12-03):
    # "L3 path on: USE_L3_PLAN_LAYER is set deployment-wide" says the L3 layer
    # is REACHABLE, not which model served it. All five 5x passes printed that
    # line while every call logged arm=local, so the old derivation labelled
    # them frontier:true -- the exact conflation the lead named.
    #
    # `frontier` is now folded in AFTER the run from the per-call usage records
    # this trial's own pod log carries (see _arm_from_call_records). Until
    # then it is `_ARM_PENDING`, which is not a verdict.

    s = step("L3 path for the eval bot")
    s["ok"] = bool(report["l3_path"].get("found"))

    report["reset"] = EW.reset_plan_memory(world, args.trial)
    s = step("reset plan/trajectory roots")
    s["ok"] = report["reset"].get("clean", False)

    # Coordinates a criterion names must be READ from this world. A guessed
    # (0,64,0) is likely spawn, so a block already there would satisfy the
    # check before the bot acted -- a pass the bot never earned.
    task = TS.fill(task, RT.world_placeholders(world, task))
    report["task_filled"] = {"order": task.order_text, "criteria": task.criteria}
    # Every number this trial's verdict hangs on, with its home. The task's own
    # (from criteria_eval) plus the arena gate (from eval_world) are quoted, so
    # the report never asserts a pass without showing the tolerance behind it.
    report["tolerances"] = [
        {"applies_to": w, "value": v, "source": src}
        for (w, v, src) in TS.all_tolerances(task)
    ]
    s = step("fill world-derived placeholders")
    s["detail"] = report["task_filled"]
    s["ok"] = "{" not in task.order_text and "{" not in task.criteria

    # The arena, not just the plan roots. Every trial must start from the same
    # inventory and position, or a task whose criterion is about what the bot
    # ENDS with (craft from nothing, place a block) can pass on state the bot
    # did not create. reset_arena reads both back and names any miss; a miss
    # is a harness fault, so the trial stops here instead of measuring a stale
    # arena and calling the number a bot result.
    # The owner's cost cap now runs at the earlier trial boundary, before
    # create_eval_world (reviewer note 12-03): a refusal there means no pod and
    # no databases are ever stood up. It is deliberately NOT repeated here --
    # one gate, one place, so a reordering cannot leave the check on a path
    # that a later early-return skips.

    spawn = RT.world_placeholders(world, task).get("spawn")
    if spawn:
        # Record the trial's ACTUAL start spawn (lead 12-02 10:33Z): the 5x run
        # flags any trial whose spawn differs from the reference (0,118,0), so a
        # task judged on a differently-spawned world is visible rather than
        # silently compared across worlds. This is the position the arena reset
        # teleports to AND the anchor the world checks centre on.
        report["start_spawn"] = {"x": spawn["x"], "y": spawn["y"],
                                 "z": spawn["z"]}
        arena = EW.reset_arena(world, x=spawn["x"], y=spawn["y"], z=spawn["z"],
                               inventory=list(task.setup_inventory) or None)
        report["arena"] = arena.__dict__
        s = step("reset arena (inventory + position)")
        s["detail"] = arena.__dict__
        s["ok"] = arena.ok
        if not arena.ok:
            raise OP.HarnessError(
                "arena reset did not take: " + "; ".join(arena.failures))

    t0 = time.time()
    # For a world_check task the plan is still run (so the bot really attempts
    # the order), but its verdict is NOT criteria_eval: the harness reads the
    # world over RCON and decides. We capture the daytime BEFORE for
    # survive_night, run the plan, then read and settle.
    night_start = None
    night_tail_until = None
    # The close wait and the task deadline are per-task: survive_night must span
    # a whole night, every other task keeps the shared ceiling (lead 10:05Z).
    close_timeout_s = args.close_timeout
    if task.world_check == "survive_night":
        # Put the clock at dusk BEFORE the start mark. Without this the trial
        # starts at whatever time the server is at, and world_checks rejects a
        # start before DUSK_TICK -- so the task was unpassable unless a trial
        # happened to begin near dusk.
        try:
            night_start = EW.set_dusk(world)
        except EW.DuskStartFailure as exc:
            # A SETUP fault, distinct from failed survival: the world never
            # reached dusk, so this trial says nothing about the bot.
            report["outcome"] = f"setup_failed: {exc}"
            report["cause"] = "setup_failed"
            print(f"    [night] SETUP FAILED: {exc}")
            return 1
        report["night_start"] = night_start
        # Size the window from the MEASURED rate, not an assumed 20 tps.
        try:
            tps = EW.measure_tick_rate(world)
        except EW.WorldReadingError as exc:
            report["outcome"] = f"setup_failed: tick-rate probe: {exc}"
            report["cause"] = "setup_failed"
            print(f"    [night] SETUP FAILED: tick-rate probe: {exc}")
            return 1
        night_wait_s = EW.survive_night_wait_s(tps)
        report["tick_rate_tps"] = round(tps, 3)
        report["night_wait_s"] = night_wait_s
        close_timeout_s = max(close_timeout_s, night_wait_s)
        # The dawn tail's bound, anchored to when the night began: the EXISTING
        # survive_night wait, not a new or raised one. A bot that closes early
        # is watched until this expires, then graded as today.
        night_tail_until = time.time() + night_wait_s
        # The pod's activeDeadlineSeconds was fixed at creation from a tps FLOOR
        # (see EW.survive_night_task_timeout_s), so it must already cover the
        # night measured at the REAL rate -- a faster rate than the floor only
        # needs less. It CANNOT be raised now: the API server enforces the value
        # the pod was created with, and mutating world.task_timeout_s here would
        # move the property while the running pod kept the old deadline -- the
        # report then claimed a raise that never landed (10-41Z review). So
        # VERIFY the baked deadline covers this trial and fail honestly if the
        # server is slower than the floor we accept, rather than pretend.
        needed_deadline = night_deadline_needed_s(tps)
        if not _baked_deadline_covers(world.pod_deadline_baked_s, tps):
            report["outcome"] = (
                f"setup_failed: pod deadline {world.pod_deadline_baked_s}s "
                f"cannot cover the night at {tps:.2f} tps "
                f"({needed_deadline}s needed); server slower than the "
                f"{EW.TICKS_PER_SECOND_FLOOR:g} tps floor")
            report["cause"] = "setup_failed"
            print(f"    [night] SETUP FAILED: {report['outcome']}")
            return 1
        report["pod_deadline_covers_night_s"] = needed_deadline
        print(f"    [night] start {night_start}, {tps:.2f} tps, "
              f"close wait {close_timeout_s}s")
    # o1 "mine all the island": the starting inventory, read BEFORE the plan,
    # so the verdict is the INCREASE in mined drops over what the bot began
    # with, not the absolute total (a pre-stocked bot must not pass idle).
    inventory_start = None
    if task.world_check == "mined":
        inventory_start = EW.read_inventory_counts(world)
    # The anchor for clear_area / build_hut / store_in_chest is the position
    # the bot stands at when it is TOLD to act, captured BEFORE the plan runs.
    # Reading it after would judge the volume wherever the bot wandered to —
    # for "clear a 5x5x5 area around you" that could be a different column the
    # bot never touched, and the check would pass or fail for the wrong place.
    world_anchor = None
    if task.world_check in ("clear_area", "build_hut", "store_in_chest"):
        world_anchor = RT.world_placeholders(world, task).get("spawn") or {}

    # The BOX for clear_area/return_to_cleared is the anchor +/- the same radius
    # the RCON scan uses, so the order's named coordinates and the scanned cells
    # are ONE box. (come_to_me is dropped from v1 and refused above, so there is
    # no stand-in to spawn; orders go through the player path as "eval-harness".)
    box = None
    if task.world_check in ("clear_area", "return_to_box"):
        import world_checks as WC
        sp = RT.world_placeholders(world, task).get("spawn") or {}
        r, h = WC.CLEAR_RADIUS, WC.CLEAR_HEIGHT
        cx, cy, cz = sp.get("x", 0), sp.get("y", 64), sp.get("z", 0)
        # `spawn` is the bot's REPORTED position, which a freshly joined bot
        # gives before falling onto the terrain: pass 1 reported y=118 over a
        # column that reads 114.4, and anchoring there rejected the bot standing
        # back on its own start surface. Anchor on the surface the WORLD reads
        # under that column instead, so the box and the bot describe one place.
        cy = EW.read_surface_y(world, world.bot_name, cx, cy, cz)
        # The y band is anchored on the LOWEST surface over the whole footprint,
        # not just the spawn column (12-03 5x grid: spread 5, min 114, max 119).
        # Anchoring on one column rejected a bot standing at 114.4 on another
        # column of the SAME box. box_y1 stays at the top (cy + h) so a bot that
        # returned on the higher columns is still inside; only the band's BOTTOM
        # moves down to min - 1 (in_box_ok computes that from `surface_y`).
        print(f"  surface_source: anchor column read {cy}; measuring footprint "
              f"radius {r} for the lowest surface")
        try:
            footprint_min = EW.read_footprint_min_surface_y(
                world, world.bot_name, cx, cy, cz, r)
        except EW.WorldReadingError as exc:
            # read_surface_y raises when a footprint column has no readable
            # floor. Before this read the anchoring touched ONE column; the
            # footprint read touches all (2r+1)^2, so an edge column can raise
            # where it never was read before. Left unhandled the exception
            # escapes this function (only `main`'s `except OP.HarnessError`
            # catches harness faults, and a WorldReadingError is not one) and
            # the trial lands with no outcome and no harness_error. Book it a
            # harness ERROR here, exactly as the sibling world-check read does,
            # so a report still lands and the smoke classifier books ERROR.
            # The helper's raise is correct (a fabricated surface is worse);
            # only the caller handles it.
            report["harness_error"] = f"return_to_box: footprint: {exc}"
            report["outcome"] = "harness error: " + report["harness_error"]
            return 1
        # `surface_y` is the feet position the check anchors its y band on:
        # band [surface_y - 1, box_y1]. Use the footprint minimum so every
        # returned position on the box's own terrain is accepted.
        box = {"box_x0": cx - r, "box_y0": cy - h, "box_z0": cz - r,
               "box_x1": cx + r, "box_y1": cy + h, "box_z1": cz + r,
               "surface_y": footprint_min}
        report["surface_source"] = {"reported_y": sp.get("y"), "read_y": cy,
                                    "footprint_min_y": footprint_min}
        report["box"] = box

    # The prerequisite order, when the task declares one (o3). It is sent to the
    # SAME bot in this SAME pod, before anything else touches the world or the
    # bot's position, and it goes through the ordinary order path so the bot's
    # own agent does the work and records it. Only then does the order under
    # test have the history it presupposes -- "the area that you cleared" names
    # something the bot itself cleared and remembers.
    #
    # A failure here is a harness fault, not a result about the bot: the trial
    # was supposed to be set up and was not, so grading the order afterwards
    # would measure the bot on a precondition it was never given.
    if task.prereq_order:
        pre_text = task.prereq_order.format(**(box or {}))
        print(f"    [prereq] sending first: {pre_text[:80]}")
        pre = RT.run_one(world, _PrereqTask(task, pre_text), trial=args.trial,
                         plan_timeout_s=args.plan_timeout,
                         close_timeout_s=args.close_timeout,
                         model=(report.get("model_resolved") or {}).get("model"),
                         player="eval-harness")
        report["prereq"] = {"order": pre_text, "round_trip": pre.as_dict()}
        if pre.close_status != "complete":
            report["outcome"] = (
                f"setup_clear_failed: prerequisite order did not complete "
                f"(close_status={pre.close_status!r}); the order under test was "
                "not sent, so its result would measure a precondition the bot "
                "never had")
            # Its OWN cause, not `harness_error` (lead 21:14Z): the harness
            # worked, but the precondition the order under test presupposes was
            # never established. Booked separately so the table shows a setup
            # fault rather than an o3 behaviour failure.
            report["cause"] = "setup_clear_failed"
            print(f"    [prereq] FAILED: close_status={pre.close_status!r}")
            return 1
        print(f"    [prereq] complete; order under test follows")

    # 4.6: return_to_box is trivially passable if the bot starts INSIDE the box
    # (do nothing -> in_box_ok True). So displace the bot clearly outside BEFORE
    # the order and refuse to submit if it is still inside after read-back. A
    # trial whose bot never left cannot show it travelled back (lead 22:48Z).
    if task.world_check == "return_to_box" and box is not None:
        disp = EW.displace_for_return(world, x=cx, y=cy, z=cz, box=box)
        report["displacement"] = disp
        if not disp["ok"]:
            report["outcome"] = ("harness refusal: bot could not be placed "
                                 "outside the return box before the order: "
                                 + "; ".join(disp["failures"]))
            report["cause"] = "harness_error"
            print(f"    [displace] REFUSED order: {disp['failures']}")
            return 1

    rt = RT.run_one(world, task, trial=args.trial,
                    plan_timeout_s=args.plan_timeout,
                    # Per-task: survive_night's night-sized window, the shared
                    # ceiling for every other task (see the night block above).
                    close_timeout_s=close_timeout_s,
                    model=(report.get("model_resolved") or {}).get("model"),
                    player="eval-harness")
    report["round_trip"] = rt.as_dict()

    # The bot's end-of-trial inventory, in the units the criteria count, so a
    # disagreement between the bot's checker and the world check can be read
    # from the report instead of re-run (mine_stone smoke6). Evidence only: the
    # verdict below stays with the world check.
    try:
        report["inventory"] = EW.read_inventory_counts(world)
    except EW.WorldReadingError as exc:
        report["inventory"] = {"_unreadable": str(exc)[:300]}

    if task.world_check:
        import world_checks as WC
        s = step(f"world-check: {task.world_check}")
        anchor = world_anchor or RT.world_placeholders(world, task).get("spawn") or {}
        readings = _gather_world_readings(world, task, anchor, night_start,
                                          box=box,
                                          inventory_start=inventory_start,
                                          night_tail_until=night_tail_until,
                                          tps=report.get("tick_rate_tps"),
                                          tail_clock=tail_clock,
                                          tail_sleep=tail_sleep)
        if isinstance(readings, dict) and "chest_cells" in readings:
            # Where the scan looked and every chest block it saw, kept even
            # when the verdict is withheld: the 12-02 chase needs to answer
            # "was the chest placed outside the box?" from the report.
            report["chest_scan"] = {
                k: readings.get(k) for k in
                ("scope", "chest_cells", "chests_found", "items_per_chest",
                 "unreadable")}
        try:
            wc = TS.world_state_check(task, readings)
        except WC.WorldCheckError as exc:
            # A WorldCheckError means the world could not be read (harness
            # fault), never "the bot did not do it". Book it as a harness
            # error (not a bot FAIL) via the same report fields the boot-fault
            # path sets, so _is_harness_outcome books ERROR, and so a report
            # still lands and teardown still runs instead of the process dying.
            report["harness_error"] = f"world_check: {exc}"
            report["outcome"] = "harness error: " + report["harness_error"]
            wc = TS.TaskOutcome(
                task=task.name, satisfied=False, strategy="world_check",
                reason=f"harness fault, world not read: {exc}",
                expected_strategy=task.expects_strategy)
        report["world_check"] = {
            "kind": task.world_check, "satisfied": wc.satisfied,
            "reason": wc.reason, "readings": _json_safe(readings),
        }
        # The END state the check graded, kept in the report so a later check
        # fix can be re-graded host-side from this JSON without re-running the
        # pod (lead 12-02 14:32Z, for the 5x tables). Never-raise: a failed
        # read here must not turn a settled trial into a crashed one.
        report["end_state"] = {}
        try:
            report["end_state"]["bot_pos"] = EW.read_bot_position(
                world, world.bot_name, timeout_s=60)
        except Exception as exc:
            report["end_state"]["bot_pos"] = {
                "read_error": f"{type(exc).__name__}: {exc}"}
        try:
            report["end_state"]["inventory"] = EW.read_inventory_counts(world)
        except Exception as exc:
            report["end_state"]["inventory"] = {
                "read_error": f"{type(exc).__name__}: {exc}"}
        # Fold the harness verdict into the round-trip result so the rest of the
        # report (passed/outcome/cause) speaks one language. `passed` is a
        # computed property: set the fields it reads, not `passed` itself.
        rt.settled = wc.satisfied
        rt.strategy = "world_check"
        rt.strategy_matched = True       # the task WAS built for world_check
        rt.settle_reason = wc.reason
        if not wc.satisfied:
            rt.errors = list(rt.errors or []) + [f"world_check: {wc.reason}"]
        report["round_trip"] = rt.as_dict()
        s["detail"] = report["world_check"]
        s["ok"] = wc.satisfied

    records = RT.read_trajectory(world)
    report["trajectory"] = {
        "records": len(records),
        "types": sorted({r.get("type", "_unparsed") for r in records}),
        "unparsed": sum(1 for r in records if "_unparsed" in r),
    }
    # The cause is 5.1's FAILURE classifier: it answers "why did this trial
    # fail", and has no success exit -- a passing trial falls through to its
    # last branch and is labelled `action_failed`. So it is run ONLY for a
    # trial that did not pass. Running it unconditionally labelled v1b (a
    # world_state PASS) `action_failed`, which would have made every pass look
    # like a failure in the report. A pass records no failure reason, by
    # construction, rather than a "not really a failure" reason we then ignore.
    report["trajectory"]["cause"] = failure_cause_for(
        rt, records, task, classify=FR.classify)
    # ONE SOURCE OF TRUTH (lead, 12-02): the table and the JSON must not
    # disagree about the cause. The classifier result lives at
    # trajectory.cause; mirror its reason to the top-level `cause` so any
    # aggregator reading report["cause"] sees the same answer the table
    # renders (was None while the table showed "bad_plan"). A pass records
    # None on both, never a spurious reason.
    _cause = report["trajectory"]["cause"]
    if report.get("harness_error"):
        report["cause"] = "harness_error"
    elif isinstance(_cause, dict) and _cause.get("reason"):
        report["cause"] = _cause["reason"]
    elif not rt.passed and report.get("outcome"):
        report["cause"] = report["outcome"]
    report["oom_after"] = OP.assert_no_oom_kill(world)
    report["elapsed_s"] = round(time.time() - t0, 1)

    s = step("round-trip")
    # ok is PASSED, not merely observed: a run that reached every step but
    # failed the task, or settled by a strategy the task was not built for, is
    # not a success. `observed` is kept separately so the distinction shows.
    s["ok"] = rt.passed
    if report.get("harness_error"):
        # The world could not be read (a WorldCheckError above): this is a
        # harness ERROR, not a bot verdict. Keep the "harness error: ..."
        # outcome so _is_harness_outcome books it as such, rather than letting
        # the settle block relabel it "observed but NOT passed" (a bot miss).
        # Lead call (4)(b): a raised read is a harness error, never a bot FAIL.
        pass
    elif rt.declined:
        # A DECLINED ORDER IS A FAILURE OF THE MODEL, NOT AN UNFINISHED TRIAL.
        # There is no player in an eval to answer a clarifying question, so a
        # clarify can never complete; and a refuse is a decision the bot made.
        # Both are the bot's answer to the order, scored against the arm, with
        # the question kept verbatim. Bucketed as "fail" (not harness error:
        # the harness worked). This branch must come before `observed`, which
        # is False for a declined plan by construction and would otherwise
        # bury a model failure under "incomplete".
        report["outcome"] = (f"observed but NOT passed: bot "
                             f"{rt.declined} instead of planning: "
                             f"{rt.decline_reason[:300]}")
        report["decline"] = {"kind": rt.declined,
                             "question": rt.decline_reason,
                             "waited_s": rt.decline_waited_s}
    elif rt.passed:
        report["outcome"] = "passed"
    elif rt.observed:
        report["outcome"] = ("observed but NOT passed: " + "; ".join(
            rt.errors or ["plan/settlement did not meet the designed path"]))
    else:
        report["outcome"] = ("incomplete: " + "; ".join(
            rt.errors or ["see steps"]))

    return 0 if rt.passed else 1


if __name__ == "__main__":
    sys.exit(main())

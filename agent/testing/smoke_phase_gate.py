#!/usr/bin/env python3
"""Gate a smoke run on PER-PHASE planner usage, not on call lines.

Why this exists (live failure, 2026-12-03, image eval-6ebf29d / digest
5bcf3bea). call_exec and call_replan passed `phase=` to l3_post after its
signature became (url_suffix, payload, *, timeout), so every EXEC raised
TypeError. The reviewer had driven call_plan - the one correct site - so the
plan path passed twice while EXEC and REPLAN were dead on arrival.

A naive gate on `L3 EXEC call` would have passed that image, because the call
line is logged BEFORE l3_post is invoked:

    [Evaluator] L3 EXEC call — subtask 1/2          <- printed, call dies here
    [Evaluator] subtask 1 exec failed: l3_post() got an unexpected keyword...

`L3 EXEC usage` is logged AFTER `resp.json()` (l3_planner.py:1434 for EXEC,
:1529 for REPLAN, :852 for PLAN), so a usage line exists only if the POST
actually returned and was metered. That is what this gate counts.

Population is derived from the report directory's own trial names. A bare
glob of the log root spans every run ever made on this VM (154 directories at
the time of writing), which silently mixes other images into the counts - the
first draft of this script did exactly that and reported 308 EXEC calls for a
4-task smoke.

Usage:
    smoke_phase_gate.py <report-dir> <digest> [--log-root DIR]

Exit 0 = PASS (exec>=1, replan>=1, crashes==0, every trial measured),
1 = FAIL, 2 = cannot measure (no logs at all, or any trial unmeasurable).

The verdict is deliberately EXEC/REPLAN-specific: PLAN needs no minimum here
because the live failure was that PLAN worked while EXEC and REPLAN did not,
and a PLAN minimum is already covered by any trial that reaches an exec. PLAN
usage is still printed for the record.
"""
import argparse
import os
import sys


def _trials(report_dir, suite=None):
    """Trial names this report dir actually produced. `table.json` is the
    aggregate and is never a trial.

    Trials whose task is not round-trippable BY DESIGN are excluded from the
    denominator. This is a rule about task SHAPE, taken from the suite's own
    definition, not a list of names: `run_smoke_table` writes a report json for
    every task unconditionally (run_smoke_table.py:87, before any return), but
    `run_round_trip` refuses a task with needs_world=False and writes no
    agent.log. Counting such a task made every default smoke "measured N-1 of
    N" and rc=2 forever - a gate that always refuses is as useless as one that
    always passes (reviewer 2026-12-03 11:18Z).

    The excluded task is named in the output, so an exclusion can never hide.
    """
    if not os.path.isdir(report_dir):
        return []
    names = sorted(
        n[:-5] for n in os.listdir(report_dir)
        if n.endswith(".json") and n != "table.json")
    if suite is None:
        return names
    keep = []
    for t in names:
        task = suite.get(_task_of(t, suite)) if isinstance(suite, dict) else None
        if task is None:
            keep.append(t)          # unknown task: measure it, never assume
        elif getattr(task, "needs_world", True) is False or \
                getattr(task, "expects_strategy", "") == "result_text":
            continue                # not round-trippable by construction
        else:
            keep.append(t)
    return keep


def _task_of(trial, suite):
    """The suite task a report file came from. The report name is a TAG
    (`smoke-9cd3963-give_and_count`, or `T-talk_and_report` in fixtures), not a
    bare task name, so a plain suite.get(trial) always misses and nothing is
    ever excluded. Match the longest task name the trial name ends with; fall
    back to the trial name itself."""
    best = None
    for name in suite:
        if trial == name or trial.endswith(name):
            if best is None or len(name) > len(best):
                best = name
    return best if best is not None else trial


def _round_trip_suite():
    """The suite's own task definitions, keyed by name, or None if the suite
    cannot be imported here (then every report is measured, as before)."""
    try:
        # Python puts the SCRIPT's directory on sys.path, not the cwd. The gate
        # normally sits beside task_suite.py, but importing explicitly from its
        # own directory means it does not depend on where the file was copied.
        here = os.path.dirname(os.path.abspath(__file__))
        if here not in sys.path:
            sys.path.insert(0, here)
        import task_suite as TS
    except Exception as exc:                      # noqa: BLE001
        print(f"WARNING: task_suite import failed: {type(exc).__name__}: {exc}")
        return None
    return {t.name: t for t in TS.TASKS}


def _logs(report_dir, log_root, suite=None):
    """(found, missing). A log is only *found* if it has bytes: a zero-byte
    agent.log is a pod that came up and never wrote anything, which measures
    exactly as little as a log that is absent entirely (reviewer
    2026-12-03 11:15Z, must-fix 2)."""
    found, missing = [], []
    for t in _trials(report_dir, suite):
        p = os.path.join(log_root, t, "agent.log")
        try:
            ok = os.path.getsize(p) > 0
        except OSError:
            ok = False
        (found if ok else missing).append(p if ok else t)
    return found, missing


def _count(paths, needle):
    n = 0
    for p in paths:
        try:
            with open(p, "r", errors="replace") as fh:
                n += sum(1 for line in fh if needle in line)
        except OSError:
            pass
    return n


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("report_dir")
    ap.add_argument("digest")
    ap.add_argument("--log-root", default="/tmp/eval-trial-logs")
    ap.add_argument("--no-suite", action="store_true",
                    help="ignore task shape; measure every report json "
                         "(debugging only - a discarded talk_and_report trial "
                         "will then make this refuse)")
    a = ap.parse_args(argv)

    suite = None if a.no_suite else _round_trip_suite()
    print(f"=== IMAGE DIGEST {a.digest} ===")
    if suite is None and not a.no_suite:
        # Loud, because silently measuring every task would refuse every
        # default smoke; silently excluding would be worse.
        print("WARNING: task_suite not importable here, so task shape is "
              "unknown and no task is excluded by shape.")
    logs, missing = _logs(a.report_dir, a.log_root, suite)
    if not logs:
        print(f"FAIL: no agent logs for any trial in {a.report_dir} "
              f"(root={a.log_root}); cannot measure")
        return 2

    trials = _trials(a.report_dir, suite)
    print(f"=== trials in scope: {len(trials)} | agent logs found: "
          f"{len(logs)} | not measured: {len(missing)} ===")

    # Plan B by shape: say WHICH tasks were excluded and why, so an exclusion
    # can never quietly shrink the denominator.
    produced = sorted(
        n[:-5] for n in os.listdir(a.report_dir)
        if n.endswith(".json") and n != "table.json") if os.path.isdir(a.report_dir) else []
    dropped = [t for t in produced if t not in trials]
    for t in dropped:
        print(f"  not round-trippable by construction, excluded: {t}")

    # A trial we could not measure is NOT a trial that passed. A missing or
    # zero-byte log is the signature of a pod that died before writing - the
    # very case this gate exists to catch - so it must stop the verdict rather
    # than shrink the denominator (reviewer 2026-12-03 11:15Z, must-fix 1).
    if missing:
        for m in missing:
            print(f"  not measured (no/empty agent.log): {m}")
        print(f"PARTIAL: measured {len(logs)} of {len(trials)} trials; "
              f"{len(missing)} unmeasurable. Refusing to grade a partial run.")
        return 2

    counts = {}
    for phase in ("PLAN", "EXEC", "REPLAN"):
        c = _count(logs, f"L3 {phase} call")
        u = _count(logs, f"L3 {phase} usage")
        counts[phase] = (c, u)
        print(f"{phase:<7} call={c:<4} usage={u}")

    crashes = _count(logs, "unexpected keyword argument")
    print(f"crashes (unexpected keyword argument, MUST be 0): {crashes}")

    eu = counts["EXEC"][1]
    ru = counts["REPLAN"][1]
    print("=== VERDICT ===")
    if eu >= 1 and ru >= 1 and crashes == 0:
        print(f"PASS: {len(logs)} of {len(trials)} trials measured; "
              f"exec_usage={eu}>=1, replan_usage={ru}>=1, crashes=0")
        return 0
    print(f"FAIL: exec_usage={eu}, replan_usage={ru}, crashes={crashes} "
          f"(need exec>=1, replan>=1, crashes=0)")
    return 1


if __name__ == "__main__":
    sys.exit(main())

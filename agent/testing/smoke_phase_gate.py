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

Exit 0 = PASS (exec>=1, replan>=1, crashes==0), 1 = FAIL, 2 = cannot measure.
"""
import argparse
import os
import sys


def _trials(report_dir):
    """Trial names this report dir actually produced. `table.json` is the
    aggregate and is never a trial."""
    if not os.path.isdir(report_dir):
        return []
    return sorted(
        n[:-5] for n in os.listdir(report_dir)
        if n.endswith(".json") and n != "table.json")


def _logs(report_dir, log_root):
    found, missing = [], []
    for t in _trials(report_dir):
        p = os.path.join(log_root, t, "agent.log")
        (found if os.path.isfile(p) else missing).append(p if os.path.isfile(p) else t)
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
    a = ap.parse_args(argv)

    logs, missing = _logs(a.report_dir, a.log_root)
    print(f"=== IMAGE DIGEST {a.digest} ===")
    if not logs:
        print(f"FAIL: no agent logs for any trial in {a.report_dir} "
              f"(root={a.log_root}); cannot measure")
        return 2

    trials = _trials(a.report_dir)
    print(f"=== trials in scope: {len(trials)} | agent logs found: "
          f"{len(logs)} | no log: {len(missing)} ===")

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
        print(f"PASS: exec_usage={eu}>=1, replan_usage={ru}>=1, crashes=0")
        return 0
    print(f"FAIL: exec_usage={eu}, replan_usage={ru}, crashes={crashes} "
          f"(need exec>=1, replan>=1, crashes=0)")
    return 1


if __name__ == "__main__":
    sys.exit(main())

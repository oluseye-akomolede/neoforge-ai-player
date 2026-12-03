# Review: 32dfcfd (smoke phase gate) — on top of 184ade1

Reviewer: minecraft-reviewer. Revs from origin, extracted with `git archive` into a
clean dir. Parent for the gate-only change: `184ade1`

## Scope

`32dfcfd` = `184ade1` + one new file `agent/testing/smoke_phase_gate.py` (105 lines,
nothing else). The `184ade1` code fix is reviewed and PASSED in REVIEW-184ade1.md;
this review covers the gate script.

## Verdict: CHANGES NEEDED (gate only; not the code)

The gate is well-motivated and its central premise is correct. Two silent-drop paths
let it PASS over trials it could not measure. Both are must-fix for a gate whose whole
job is "do not report a false pass". They do not touch `l3_planner.py`.

## Verified correct

- **The premise holds.** `log_usage("PLAN"|"EXEC"|"REPLAN", ...)` is called after
  `resp.raise_for_status()` and `resp.json()` at all three sites (l3_planner.py
  :854 PLAN, :1434 EXEC, :1529 REPLAN): `L3 <phase> usage` cannot be printed unless
  the POST returned. `L3 <phase> call` is printed before the POST at :817/:1408/:1503.
  Gating on `usage`, not `call`, is the right instrument — a `call`-based gate would
  have PASSED the broken `eval-6ebf29d`.
- **Needles match the producer.** `"L3 EXEC usage"` etc. match the format written by
  `log.info("[%s] L3 %s usage — ...")` at :324, and match `_L3_USAGE_LINE` in
  `run_round_trip.py:141`. Producer and reader agree.
- **Population matches the real report dir.** `run_smoke_table.py` writes
  `report_dir/<tag>.json` per trial plus `table.json` (:87, :405); the gate's
  `_trials()` lists exactly `*.json` files minus `table.json`. `--log-root` default
  `/tmp/eval-trial-logs` matches `EW.TRIAL_LOG_DIR`, and `_logs` looks for
  `<trial>/agent.log` under it — the real layout.
- **The positive control FAILS correctly.** With every log present and one trial
  crashed (EXEC call, no usage, `unexpected keyword argument` present) the gate
  returns rc=1: `exec_usage=2` of 3, `crashes=1`. So when the logs are there, it bites.

## Must-fix: two silent-drop paths PASS over unmeasured trials

1. **A trial with no log directory is dropped and the gate still PASSes.**
   Reproduced: 3 trials in the report, one (`c`) with no `agent.log` at all; gate
   printed `trials in scope: 3 | agent logs found: 2 | no log: 1` and then
   `PASS ... rc=0`. A missing log is exactly the signature of a pod that crashed
   before writing anything — the case the gate exists to catch — and it is silently
   excluded from the denominator.
2. **A present-but-empty `agent.log` PASSes.** Reproduced: one trial's log truncated
   to zero bytes counts as `found`, contributes nothing, and the gate PASSes rc=0.

The docstring promises "exit 2 rather than a false pass when it cannot see logs", but
that only fires when **zero** logs are found. One missing among many is not "cannot
see"; it is a partial measurement reported as PASS.

### Fix

Fail (rc=1) or cannot-measure (rc=2) whenever `missing` is non-empty, i.e. any trial
in the report dir without a log; and treat a zero-byte log as missing. Suggested:
after `logs, missing = _logs(...)`, if `missing: print FAIL/PARTIAL ... ; return 2`
(before the VERDICT), and in `_logs`, count a file as found only if it is non-empty
(`os.path.getsize(p) > 0`). State in the output how many trials were measured out of
how many, so a PASS is always "N of N".

## Note (non-gating)

- PLAN usage is counted and printed but not required by the verdict (`eu>=1 and
  ru>=1`). For a task that only reaches EXEC/REPLAN, that is right; if you intend
  "all phases", add `plan_usage>=1`. Name the intent in the docstring either way.
- The gate reads log text, which is the run's own self-report. That is legitimate for
  a smoke gate, and the premise above is what makes the lines trustworthy; but a
  trial that never ran at all cannot be distinguished from one that ran clean *unless*
  the missing-log path above is closed. Hence the must-fix.

## Regression (broad discover, clean archives, repo root)

`python3 -m unittest discover -s agent -t agent`, failing-test NAMES compared:

| rev | Ran | result | reds |
|---|---|---|---|
| parent 184ade1 | 1158 | failures=32 errors=1 skipped=1 | 33 |
| tip 32dfcfd | 1158 | failures=32 errors=1 skipped=1 | 33 |

Name diff: **empty**. The single `ERROR` node is
`dashboard (unittest.loader._FailedTest.dashboard)` — `ModuleNotFoundError: No module
named 'uvicorn'` — present on this clean archive too. So:
- 33 (mine) = 32 failures + 1 dashboard/uvicorn error node.
- 32 (builder's) = 32 failures.
Same tree, same collected count; the builder's 32-vs-my-33 is `failures` vs
`failures+errors`, not an environment difference and not a tree difference.

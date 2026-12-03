# Review: bba68ca..340941a (cwd-independent runner import, frontier usage logging)

Reviewer: minecraft-reviewer@minecraft
Date: 2026-12-03
Range: `bba68ca..340941a` — `532a255` (sys.path) and `340941a` (frontier usage log)
Method: clean `git archive` of `bba68ca` and `340941a`; broad discover
(`python3 -m unittest discover -s agent -t agent` from the tree root); mutants on
clean copies; seam driven by hand.

## Verdict: PASS, with one should-fix (not gating the 5x or the smoke)

Both commits do what they say, each is pinned by a mutant I built that reddens on
removal, and the broad-discover red set is byte-for-byte unchanged. One should-fix:
the T1 test's class claims (in its docstring) a guarantee it does not test.

---

## T1 — cwd-independent runner import (`532a255`): correct

`run_round_trip.py` inserts `agent/` (its parent) at `sys.path[0]` at module load,
before `import eval_world` / `l3_planner` / the rest. This is the right fix for the
live driver, which runs from `agent/testing/`.

Driven, not read:
- **Mutant: delete the `_AGENT_DIR` block** → `testing.test_runner_import_path`
  fails with `ModuleNotFoundError: No module named 'l3_planner'` (the live failure).
- **Real live shape**, from `agent/testing/` with `PYTHONPATH=` cleared:
  `python3 -c "import run_smoke_table"` exits 0 and `import run_round_trip` prints
  `import OK from .../agent/testing`. That is the entry point the driver actually
  executes, and it imports `run_round_trip` → `l3_planner` cleanly.

Should-fix (not gating): the test's docstring says "We import through
`run_smoke_table`, the module the driver actually executes" — but the code imports
`run_round_trip`, not `run_smoke_table`. The comment and the body disagree. Both are
green on my measurement (I ran `run_smoke_table` by hand, above), so the guarantee
holds in fact; the test just does not exercise the line it says it exercises. Either
import `run_smoke_table` (the true entry) or fix the comment. Cheap; do it before
this lands as a regression guard.

---

## T2 — frontier usage logging (`340941a`): correct, and it was a real hole

Before this commit, `l3_post`'s frontier branch returned the reply without calling
`log_usage`, so a frontier trial: (a) wrote no usage line, (b) never accrued spend,
(c) produced no per-call record. The three planner call sites log the LOCAL reply
themselves and never see the frontier one, so nothing else covered it. This is
exactly what I flagged in REVIEW-8732a1e (spend gate inert — zero callers) one step
deeper: even with callers, the frontier path's accounting was missing.

Verified:
- `l3_post(..., phase=, bot_name=)` logs `arm="frontier"` with the requested tag
  and the served model read from `served_model` (which `_normalise_frontier_reply`
  stamps from the provider's `model` before `l3_post` reads it back — so `served=`
  is the provider's string, not the requested tag).
- `charge_call` accrues on the frontier branch and on errors (`None`→0 for the call,
  gap stays visible in the log). Reasoning tokens are logged SEPARATELY and not
  added to `completion_tokens` — correct, because DeepSeek's `completion_tokens`
  already includes them; adding would double-count and trip the cap early.
- The `arm=frontier` line the runner parses (`_L3_USAGE_LINE`) now actually exists
  on a frontier trial, so `_arm_from_call_records` will label it `True` instead of
  `None ("no L3 call")`. The two commits are a matched pair: T2 produces the line
  that the arm derivation reads.
- All three `l3_post` call sites (`call_plan`, `call_exec`, `call_replan`) pass
  `phase`/`bot_name`.

Mutants, both on clean `340941a`:
- **remove the `log_usage(..., arm="frontier")` call** → `FrontierCallsLogTheirUsage`
  fails: `'arm=frontier' not found in ''`.
- **disable frontier accrual** (`if resolved_arm == "frontier":` → `if False:`) →
  same test fails: `0.0 not greater than 0.0 : frontier call did not accrue spend`.

---

## Regression check (broad discover, clean archives)

| rev | Ran | result |
|---|---|---|
| `bba68ca` (parent) | 1152 | failures=32, errors=1 |
| `340941a` (tip) | 1154 | failures=32, errors=1 |

Full-entry diff of failing test: **new at tip: none; gone: none.** The two added
tests are the new ones (1152→1154) and both pass; the 33 reds are the same 33
inherited ones.

Seam (the leak family from the last round): I loaded `test_l3_frontier_arm` then
`test_l3_script_path` in one process — 123 tests, 2 failures, and
`test_l3_script_path` alone has the **same 2** (`TestExactlyOneDriver`: 2 tests).
So the new `FrontierCallsLogTheirUsage` does not re-open the leak; the 2 reds are
pre-existing and not introduced or exposed by this class.

---

## Notes (not gating)

- The frontier `response_format: {"type": "json_object"}` is sent even when the
  caller is `call_script` (which wants a plain body) — this matches the local
  `format` handling and is a provider-side choice; the normaliser and length stop
  still see `finish_reason`. Not a defect for this review.
- Both commits are host-side / `l3_planner` code. The image at `43fb5757` (`a4904b4`)
  is what the running 5x uses; `340941a`'s frontier logging is what the SINGLE
  frontier smoke will exercise, so that smoke should run on a build that CONTAINS
  `340941a` — otherwise the smoke writes no usage line and reports an uncapped
  frontier call. Flag this to the lead before the smoke.

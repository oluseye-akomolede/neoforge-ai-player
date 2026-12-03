# Review: 340941a..6ebf29d — single-logger frontier usage

Verdict: **PASS**. One must-fix from the 340941a review is genuinely closed, and the
requested resolved-arm tag fix is correct. Nothing else changed behaviourally in the
tested paths.

Rev reviewed: `6ebf29d350ee0dab66eccb5354ca7eb89e005195` (parent `340941a`).
Method: clean `git archive` of each rev into its own empty dir; every claim below was
re-derived there, not read from the report. Python run with `-I` where it read the archive.

## The must-fix: frontier call logged and charged TWICE — CLOSED

`340941a` had added `log_usage(...)` inside `l3_post`'s frontier branch, while the three
planner call sites already call it (`l3_planner.py:852` PLAN, `:1435` EXEC, `:1531` REPLAN).
Every frontier planner call therefore wrote two usage lines and charged twice, so the
`$` cap metered at 2x real spend.

At `6ebf29d` there is **no** `log_usage` in `l3_post` (it is replaced by a comment at
`l3_planner.py:153-160` explaining why), and the three call sites are unchanged:

```
$ grep -n "log_usage" agent/l3_planner.py
286:def log_usage(...)
852:    log_usage("PLAN", bot_name, model, body)
1435:    log_usage("EXEC", plan.bot, model, _body)
1531:    log_usage("REPLAN", plan.bot, model, _body)
```

### Driven on the real caller, not the helper

Patched `requests.post` to one frontier reply and called the real
`call_plan("deepseek-flash", "bot1", "mine wood")` with the switch on:

```
POSTS 1
charge calls 1  acc [(1000, 100)]
url https://api.example/chat/completions  auth True
```

One POST, one charge of (1000 prompt, 100 completion). The double-charge is gone at the
real caller.

### The usage line and the resolved-arm tag

```
[bot1] L3 PLAN usage — model=deepseek-flash served=DeepSeek-V4.1 arm=frontier prompt_eval_count=1000 eval_count=100 ...
FRONTIER charges: 1
[bot1] L3 PLAN usage — model=deepseek-flash served=DeepSeek-V4.1 arm=local ...
LOCAL charges: 0
```

The requested tag `model=` is now derived from the **resolved** arm
(`l3_planner.py`, in `log_usage`: `resolved_arm = arm or ("frontier" if
frontier_enabled() else "local")`, then `requested = L3_FRONTIER_MODEL if resolved_arm ==
"frontier" ...`). So a frontier line reads `model=deepseek-flash` rather than the local
tag, while `served=` stays the provider's string. Local arm accrues zero, as before.

## The guard test now drives the real caller

`test_l3_frontier_arm.py::FrontierCallsLogTheirUsage` calls `call_plan` (not `l3_post`),
asserts exactly one `arm=frontier` line, `model=deepseek-flash`, `served=` separate, and
the charge: `calls delta == 1`, `usd delta == 0.000322`.

Mutant — re-add a `log_usage` inside `l3_post`'s frontier branch — **reddens** it:

```
AssertionError: 2 != 1 : exactly ONE frontier usage line per call, got 2 ...
  [mut] ... arm=frontier ... COST $0.000322 cumulative=$0.0003
  [bot] ... arm=frontier ... COST $0.000322 cumulative=$0.0006
```

Unmutated, the class and its neighbours are green (25 tests, OK). The test would have
caught the 340941a defect it was written to guard; the earlier version could not, because
it called the transport directly.

## T1 docstring (should-fix from last review) — corrected

`test_runner_import_path.py` now says it imports `run_round_trip` and explains that
`run_smoke_table.py` is a script whose top-level code runs the driver, so importing the
script would execute the driver rather than exercise only the sys.path fix. That matches
what the test does. Non-issue closed.

## Regression — no change

Broad discover from the repo root (`python3 -m unittest discover -s agent -t agent`) on
clean archives, comparing failing-test **names** (so a duplicated name is not miscounted):

```
parent 340941a:  Ran 1154 tests, FAILED (failures=32, errors=1, skipped=1)   -> 33 names
tip    6ebf29d:  Ran 1154 tests, FAILED (failures=32, errors=1, skipped=1)   -> 33 names
new-at-tip: (none)      gone-at-tip: (none)
```

The red sets are identical. The 33 are pre-existing in this tree (dashboard error,
script-path failures, etc.); none are introduced here.

## The "gone" name from the builder's report

The builder reported `test_a_truncated_script_call_costs_only_the_script` as gone-at-tip
and stated honestly that it does not run at either rev under the ordered run. On my
whole-suite run it is present at neither rev (not in either failing set, and not a pass
whose absence changes a count — total test count is equal at 1154). This is consistent
with the ordering-dependent, pre-existing disappearance the builder described, not
something this change fixed or caused. Not a gating finding; worth a separate chase if
the script-path tests are to be trusted at the whole-suite level. Independent of `6ebf29d`.

## Deployment / smoke note

The image is `Dockerfile: COPY . .`, so the first frontier smoke must run on a build that
contains `6ebf29d`. The pinned digest previously cited (`43fb5757`) predates this fix;
running the smoke there would still double-log and uncap-meter. Build after this tip
before spending a real frontier call.

## Files touched

`agent/l3_planner.py` (remove `l3_post` log; resolved-arm tag), `agent/test_l3_frontier_arm.py`
(test drives `call_plan`, asserts single charge), `agent/testing/test_runner_import_path.py`
(docstring only).

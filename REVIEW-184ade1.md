# Review: 6ebf29d..184ade1 — call_exec/call_replan passed `phase=` to l3_post

Verdict: **PASS**. The fix is correct, minimal, and its new guard genuinely bites on the
live failure. But this review also records a miss in my own 6ebf29d PASS, which is the
reason the bug shipped.

Rev reviewed: `184ade1` (parent `6ebf29d`, pin `b82c71c` ancestor: YES).
Method: clean `git archive` of each rev into its own empty dir; every claim below
re-derived there. All drives below use Python `-I` inside the extracted dirs.

## My previous review was wrong in scope

`REVIEW-6ebf29d.md` said "every frontier planner call therefore wrote two usage lines."
I wrote that about all three call sites (PLAN/EXEC/REPLAN) but I only **drove** one —
`call_plan`. I read the EXEC/REPLAN `log_usage` lines and asserted their behaviour. That
assertion happened to be right about the logging, but driving only PLAN is exactly why I
did not see that `call_exec`/`call_replan` still passed `phase=`/`bot_name=` to a
`l3_post` narrowed to `(url_suffix, payload, *, timeout)`. The live smoke on `5bcf3bea`
found it; the unit suite could not, and neither did my review. The lesson is mine to
carry: drive **every** phase a change touches, not the easiest one.

## The defect and the fix

`l3_post` signature at both revs:
```
agent/l3_planner.py:103:  def l3_post(url_suffix: str, payload: dict, *, timeout: float)
```
`call_exec` (`:1421`) and `call_replan` (`:1516`) passed `phase=` and `bot_name=`, which
`l3_post` does not accept → `TypeError: l3_post() got an unexpected keyword argument
'phase'`, exactly the live error. The fix drops those two kwargs:

```
-        }, timeout=_OLLAMA_TIMEOUT,
-                    phase="EXEC", bot_name=plan.bot)
+        }, timeout=_OLLAMA_TIMEOUT)
-        }, timeout=_OLLAMA_TIMEOUT,
-                    phase="REPLAN", bot_name=plan.bot)
+        }, timeout=_OLLAMA_TIMEOUT)
```

Nothing else changed in `l3_planner.py`. Scope check: `grep -rn "l3_post(" agent/` finds
exactly three callers (829 PLAN, 1421 EXEC, 1516 REPLAN); all three now pass two
positionals plus `timeout=`. No stale caller remains.

## Driven: parent crashes, fix gets past l3_post

Same driver, `requests.post` patched to a plausible reply, calling each phase:

```
PARENT 6ebf29d:
call_exec   ERR TypeError l3_post() got an unexpected keyword argument 'phase'
call_replan ERR TypeError l3_post() got an unexpected keyword argument 'phase'
FIX 184ade1:
call_exec   ERR ValueError L3 EXEC returned no directives
call_replan ERR PlanValidationError subtask missing required field: id
```

At the parent, EXEC/REPLAN die inside `l3_post` with the live TypeError. At the fix they
get past `l3_post` and fail later on my stub's reply shape — i.e. the call path is
reachable and the crash is gone. (PLAN errors identically on both — my stub's plan body
isn't a valid step list; unrelated to this change.)

## The new guard actually bites

`EveryL3CallSiteCanReachL3Post` patches `l3_post` with a fake that mirrors the real
signature and rejects unknown kwargs, then drives `call_plan`, `call_exec`, `call_replan`,
plus `test_the_guard_actually_bites` (proves the fake itself rejects `phase=`). This is the
right shape: the hole was tests that called `l3_post` directly, so the test must go
through the callers.

Verified myself:

- **Green at the fix:** 4 tests OK.
- **Red at the parent** (fix's test file transplanted onto `6ebf29d` code): 2 failures, on
  exactly `test_call_exec_reaches_l3_post` and `test_call_replan_reaches_l3_post`, with
  `a real call site cannot reach l3_post: l3_post() got an unexpected keyword argument
  'bot_name'`. So this test would have caught the live bug.
- **Mutant — re-add `phase=`/`bot_name=` at EXEC:** reddens exactly
  `test_call_exec_reaches_l3_post`, nothing else.
- **Mutant — re-add them at REPLAN:** reddens exactly `test_call_replan_reaches_l3_post`.

Each mutant reddens one and only one test, and the right one. The guard is not inert.

## Regression — no change

Broad discover from repo root (`python3 -m unittest discover -s agent -t agent`) on clean
archives, failing-test **names** compared:

```
parent 6ebf29d:  Ran 1154 tests, FAILED (failures=32, errors=1, skipped=1)  -> 33 names
tip    184ade1:  Ran 1158 tests, FAILED (failures=32, errors=1, skipped=1)  -> 33 names
new-at-tip: (none)      gone-at-tip: (none)
```

1158 − 1154 = 4 = the new test class. The 33 reds are identical to the parent; none are
introduced here. These 33 are the pre-existing tree reds (dashboard error, the script-path
set) that have been red throughout this task.

## On the `utcnow()` warning

The new test constructs a `Plan` whose `created_at` default uses
`datetime.utcnow().isoformat()`, which emits a DeprecationWarning on 3.12. Pre-existing
(the field default, not this test), non-gating; noted only so it is not misattributed to
this change later.

## Still owed (the builder says so too, and I agree)

`184ade1` is unit-proven only. A live smoke on an image built from it is still owed before
the frontier arm is called working: the previous smoke timed out every task, and only a
real run shows PLAN, EXEC and REPLAN all completing with a `plan_close`. My pass is on the
code and its guard; it is not a live-run certification.

## Files touched

`agent/l3_planner.py` (drop two stale kwargs), `agent/test_l3_frontier_arm.py` (new
`EveryL3CallSiteCanReachL3Post`).

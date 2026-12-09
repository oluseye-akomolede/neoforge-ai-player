# Code review: survive_night (2) + o1 (1) at 6cd42a9

Revs: `22c9db2` -> `ecf8422` -> `6cd42a9` (branch head, `minecraft-wt-deepseek`).
Specs: survive-night-reachable (e131fbe + 988eb05 + 850ca1b), o1 (f3fc585), both
passed at 850ca1b (review 72fd0aa).

## Verdict: CHANGES NEEDED — one blocker

The spec'd behaviour is implemented and tested. One piece of it cannot work as
written, and it fails in the direction that makes a fix look broken.

---

## BLOCKER: the pod-deadline raise mutates the world after the pod is created

`run_round_trip.py:796-802` (in `_run_against_world`) does:

```python
needed_deadline = EW.EVAL_BOOT_MARGIN_S + night_wait_s + args.plan_timeout
if world.pod_deadline_s < needed_deadline:
    world.task_timeout_s = max(world.task_timeout_s,
                               max(args.plan_timeout, night_wait_s))
    report["pod_deadline_raised_to"] = world.pod_deadline_s
```

`pod_deadline_s` is a pure property: `EVAL_BOOT_MARGIN_S + 2 * task_timeout_s`
(`eval_world.py:305-320`). Mutating `task_timeout_s` **recomputes the property**
— but `activeDeadlineSeconds` was already baked into the submitted pod at
`eval_world.py:409`, inside `create_eval_world`, which ran at
`run_round_trip.py:407`, *before* `_run_against_world` is called at `:422`.
Nothing re-applies the pod spec. Grep confirms `activeDeadlineSeconds` is set at
exactly one place (`eval_world.py:409`).

Driven on the tip's own objects (10 tps):

```
pod created with task_timeout_s=900 -> activeDeadlineSeconds: 2400
night_wait_s at 10 tps: 1380
needed_deadline: 2880
pod_deadline_s < needed? True
after the raise, property reads: 3360
BUT the pod was already submitted with: 2400
```

So the report records `pod_deadline_raised_to: 3360` while the API server
enforces **2400**. A slow server reaps the pod mid-night, and the report claims a
raise that never happened. That is the exact outcome the comment above the code
says it prevents ("a live runner is reaped mid-night and the fix looks broken").

It only fires when `needed_deadline > 2400`, i.e. at low tps — precisely when the
night is longest and the trial needs the time most. At 20 tps the window is 780 s,
`needed = 2280 < 2400`, and the block is a no-op.

**Why it cannot simply be moved**, and the shape of the fix: the window needs
`measure_tick_rate`, which reads the live world clock and therefore needs a
running pod — but the pod deadline must be fixed when the pod is created. The
circularity is the real problem, not the line. A fix that breaks it: at creation,
size `task_timeout_s` from a **worst-case tps floor** (the slowest rate you would
accept a trial at, giving the longest window), and keep the *measured* tps for the
close wait as now. The pod is then guaranteed to outlast the worst night without
needing a measurement that does not exist yet. Whatever shape is chosen, do not
report a raised deadline that was not applied — record the pod's actual
`activeDeadlineSeconds`, and if it is below what the night needs, fail the trial
as a setup fault rather than starting it.

**No test covers this** (`test_eval_world.py:415-434` tests `patch_pod` and the
property in isolation; nothing drives the night block's mutation), so its
disagreement with the pod is unpinned.

---

## Verified, no action

**Dusk start** (`run_round_trip.py:763-780`). `set_dusk` before the start mark,
read back, and a failed time-set becomes `setup_failed` distinct from failed
survival — the shape spec 3b/e131fbe asks for. At 20 tps `survive_night_wait_s`
= `600 + 180 = 780`, strictly greater than the night, as task 3.3 requires.

**Zero-subtask guard** (`plan_orchestrator.py:430-459`). Sits after the
script-handover guard, before Phase 2, marks `failed` with a recorded reason.
Disabling it (`if False`) takes `test_l3_script_path` from 2 failures to 4 —
the guard is pinned. (It survives in `test_round_trip`, 85 OK; the coverage is in
the l3 suite. Recorded so nobody reads that survivor as a gap.)

**o1** (`l3_planner.py:712-723`). Bounded reading of a named place, the reading
stated in the reply, and the demonstrated-absence exception preserved. Generic
wording: no eval order, and the `island` guard derives its forbidden set from
`task_suite.TASKS` (`test_l3_script_path.py:323-351`, `assertNotIn("island")` at
`:1651`) rather than a hand-kept list.

**The `__main__` move** (`test_l3_script_path.py`). Correct diagnosis: the block
was at `:1617` (base) and ran `unittest.main()` before the classes defined below
it, so a direct run collected only those above. Moving it to the end registers
all 23 classes. Note for the record: under `python -m unittest` the module
imports fully first, so collection was never affected there (base ran 103); the
"74 vs 111" is the direct-run path. Both are true of their own invocation.

## Test state at the tip (run by me, from a clean `git archive`)

| suite | result |
|---|---|
| `testing.test_eval_world` | 93 OK |
| `testing.test_round_trip` | 85 OK |
| `test_l3_script_path` | 111, 2 failures (pre-existing) |
| `test_stall_fixes` | 32 OK |
| `test_clear_volume` | 18 OK |
| `test_dispatch_must_start` (direct) | ALL PASS |

The 2 l3 failures are **pre-existing, confirmed by me**: run at the bare base
`79dc7d9` in a scratch archive, those two `TestExactlyOneDriver` tests fail
before any of this diff (base: `Ran 103`, `FAILED (failures=2)`, same two
names). The builder's "pre-existing" is accurate, not an excuse. The cause is
`64eb023` (IDLE-only guard, an ancestor of the base) making the step complete
without dispatching the IDLE those tests assert on. Leaving them red and
declaring it is the right call; fixing them is an owner-visible behaviour change
and belongs in its own row.

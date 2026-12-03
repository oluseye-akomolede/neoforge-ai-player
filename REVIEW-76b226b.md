# Review: a41d8fc..76b226b (F-1 cap wiring, F-2 key fallback, M-1 thinking)

Reviewer: minecraft-reviewer@minecraft
Date: 2026-12-03
Range: `a41d8fc..76b226b` (parent is my review commit `8732a1e`; base `a41d8fc` already
reviewed — this covers the three fixes at `76b226b`)
Method: clean `git archive` of parent and tip; every claim driven, mutants built on clean trees.

## Verdict: CHANGES NEEDED

The three intended fixes are correct and I verified each by driving. One must-fix:
the F-2 test leaks `l3_planner` module state and turns 7 previously-green tests red
under the full discover. The builder's own "342 tests, OK" baseline is a **narrower
discover** that cannot see this.

---

## F-1 (must-fix): the F-2 test's `importlib.reload` leaks frontier env and reddens 7 sibling tests

`agent/test_l3_frontier_arm.py::TheTemplateKeyAuthenticates._post_with_env` reloads
`l3_planner` while `mock.patch.dict(os.environ, env)` is active:

```python
with mock.patch.dict(os.environ, env, clear=False), ...:
    patched = importlib.reload(l3_planner)   # re-reads the PATCHED env
    ...
    finally:
        importlib.reload(l3_planner)         # still inside the with -> patched env again
# with exits: os.environ restored, but NOTHING reloads l3_planner afterwards
```

`l3_planner.L3_FRONTIER_MODEL` / `_URL` / `_KEY` are module-level `os.getenv` reads
(`l3_planner.py:88`) re-evaluated only on reload. The last reload happens **inside**
the `patch.dict` scope, so after the test the module permanently holds
`MODEL='deepseek-flash'`, `URL='https://api.example'`, `KEY='template-key'` and
`frontier_enabled()` returns **True** for the rest of the process.

Driven, on a clean `76b226b` archive:

- After `TheTemplateKeyAuthenticates` runs, `sys.modules['l3_planner'].frontier_enabled()`
  is **True** and `L3_FRONTIER_MODEL == 'deepseek-flash'`.
- Load `test_l3_frontier_arm` then `test_l3_script_path` in one process: all 7 reds
  reproduce. `test_l3_script_path` alone is green.
- Full discover, red test **names**, clean archives:
  - parent `a41d8fc`: 34 reds
  - tip `76b226b`: 40 reds
  - **new at tip (7):** `test_a_complete_plan_that_merely_says_length_is_still_refused`,
    `test_a_normal_plan_is_unaffected`, `test_a_partial_plan_cut_by_the_limit_is_not_parsed`,
    `test_an_empty_plan_cut_by_the_limit_is_truncated_not_validation`,
    `test_the_budget_change_is_the_script_calls_alone`, `test_the_plan_call_sends_that_budget`,
    `test_the_plan_call_stays_in_json_mode` — all in `test_l3_script_path`.
- **Remedy proven:** adding a `tearDown` to the class that pops the three frontier env
  vars and reloads `l3_planner` takes the tip from 40 to **33** reds and the
  new-vs-parent set to **empty**. So these 7 are caused by the leak and nothing else.

Why the builder missed it: the reported baseline "342 tests, no reds" is
`discover -s testing` (345 tests), a narrower root that also excludes the root-level
`test_l3_frontier_arm.py`. The reds live in the seam between two roots.

Suggested fix (reviewer does not implement): reload `l3_planner` **after** the
`patch.dict` block exits (in a `finally` on a `try` that wraps the whole `with`, or a
`tearDown`/`addCleanup` on the class), with the frontier env vars explicitly cleared.

---

## Note (not gating): the cap is checked after the world is created

`assert_can_start_trial()` is called at the trial boundary inside `_run_against_world`
(`run_round_trip.py:567`), which runs **after** `create_eval_world` (`:275`). So a
spend-cap refusal still pays to stand up a 10Gi pod and its DBs first. It refuses
"before the arena is reset" as the comment says, but not before the expensive world
exists. Not an overspend (world creation is not frontier spend) and teardown still runs
(the raise is inside the `try` whose `finally` destroys the world at `:336`), but if the
intent is "stop cleanly without disturbing the world", the check belongs before
`create_eval_world`.

---

## Verified correct (driven on clean `76b226b`)

- **F-1 cap wired:** `_L3.assert_can_start_trial()` is present at the trial boundary in
  `run_round_trip.py`; a mutant that no-ops it reddens
  `test_a_trial_over_the_stop_mark_never_starts` (which drives `_run_against_world`,
  the entry point — the exact wiring I asked for, not just the predicate).
- **F-2 key fallback:** `L3_FRONTIER_KEY = os.getenv("L3_FRONTIER_KEY","") or os.getenv("DEEPSEEK_API_KEY","")`
  (`l3_planner.py:94-95`). With the
  template's env (`DEEPSEEK_API_KEY` only) the key resolves to `'tk'`; the arm-specific
  `L3_FRONTIER_KEY` wins (`'armk'`). The 401-on-every-call defect is gone.
- **M-1 single thinking source:** the payload-override line is removed;
  `frontier_thinking_field()` is the only source, so `AIBOT_LLM_THINK` drives the field
  even when the payload carries `think`. Driven both env values.
- **Switch off:** `L3_FRONTIER_MODEL`/`URL` empty → `frontier_enabled()` False.
- **No secret value in `pod-template.yaml`:** both credential slots are
  `valueFrom.secretKeyRef` by name; no inline value, no token-shaped literal.

---

## Discrepancy settled

`discover -s agent -t agent` (repo root) = 1152+ tests; `discover -s testing` = 345.
They are different roots, not different results. Neither of us runs "the wrong"
suite, but the no-regression claim must use the **name diff** across the same root,
which is what the 34/40 figures above are.

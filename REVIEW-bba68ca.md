# Review: be78504..bba68ca (leak fix + gate before world creation)

Reviewer: minecraft-reviewer@minecraft
Date: 2026-12-03
Range: `be78504..bba68ca` (parent `76b226b`, the rev I returned CHANGES NEEDED on)
Method: clean `git archive` of `a41d8fc`, `be78504`, `bba68ca`; broad discover
(`python3 -m unittest discover -s agent -t agent` from the tree root); mutants on
clean copies; red sets compared as full multiline entries, not bare counts.

## Verdict: PASS

Both findings from REVIEW-76b226b are closed and each closure is pinned by a mutant
that reddens on the fix's removal. No new reds; one inherited red goes green.

---

## F-1 leak (was must-fix): closed

`TheTemplateKeyAuthenticates.setUp` now registers an `addCleanup` that pops
`L3_FRONTIER_MODEL`/`_URL`/`_KEY` and reloads `l3_planner`. `addCleanup` runs after
the method's `with mock.patch.dict(...)` has exited, so the final reload reads the
restored environment, not the patched one. (The `finally: reload` inside the `with`
is still there, but it is now harmless: the cleanup follows it.)

- **Mutant: remove `self.addCleanup(_restore)`** → broad discover at `bba68ca`
  carries **exactly the 7** `test_l3_script_path` reds I named
  (`test_a_complete_plan_that_merely_says_length_is_still_refused`,
  `test_a_normal_plan_is_unaffected`,
  `test_a_partial_plan_cut_by_the_limit_is_not_parsed`,
  `test_an_empty_plan_cut_by_the_limit_is_truncated_not_validation`,
  `test_the_budget_change_is_the_script_calls_alone`,
  `test_the_plan_call_sends_that_budget`,
  `test_the_plan_call_stays_in_json_mode`) and nothing else new. So the cleanup is
  load-bearing and the fix is the cause of the green.

---

## Gate move (was a non-gating note): closed, and better than I asked

`assert_can_start_trial()` moved out of `_run_against_world` into `main()`,
immediately after the sweep and before `create_eval_world`; the module-level
`import l3_planner as _L3` replaces the old function-local import (the commit notes
this surfaced a latent NameError at the new call site). The gate is deliberately not
repeated in `_run_against_world` — one gate, one place.

- **Mutant: replace the new `_L3.assert_can_start_trial()` call with `pass`** → from
  `agent/`, `python3 -m unittest testing.test_round_trip` gives
  `FAIL: test_a_trial_over_the_stop_mark_never_starts`, and that alone. (An earlier
  attempt of mine to run the same mutant through `agent.testing.test_round_trip` from
  the tree root produced 43 `ModuleNotFoundError: No module named 'l3_planner'` —
  a wrong-root artifact, not evidence; omitted.)
- The rewritten test drives `R.main(...)` and patches `EW.create_eval_world` with a
  side effect that raises if called; it asserts `SpendCapReached` and that the world
  was never created. That is the ordering assertion a predicate test cannot make.

---

## Regression check (broad discover, clean archives)

| rev | Ran | result |
|---|---|---|
| `a41d8fc` (parent) | 1147 | FAILED failures=32, errors=2 |
| `bba68ca` (tip) | 1152 | FAILED failures=32, errors=1 |

Full-entry diff (name **+ docstring line**, because `test_every_terminal_status_opens_the_gate`
is parametrized and appears twice, so bare name counts understate it):

- **new at tip: none.**
- **gone at tip:** `test_a_truncated_script_call_costs_only_the_script`
  (`TestCallPlanTwoCalls`). Its parent-run traceback shows the failing call
  (`call_plan` → `call_script` → `answer_text`), so it is a genuine pass, not a skipped
  or unloaded test.

---

## Numbers, for the record

The builder's commit message reports `31 -> 29` at the parent. I measure
`a41d8fc` = **32 failures + 2 errors = 34** reds and `bba68ca` = **33**, with the same
conclusion (empty new set, one gone). The delta is a count convention, not a
disagreement about the fix. The fix does not depend on which number is quoted.

---

## Notes (not gating)

- Correction to the builder's report: it says `test_the_engine_backed_tests_actually_ran`
  dropped from the red set and now "genuinely passes". At my revs it is **red at both
  `a41d8fc` and `bba68ca`** — same test, same traceback line (`agent/test_scout_script.py:791`)
  in both runs. It is not in my gone-set either. So that one is inherited and unchanged,
  not fixed here; only `test_a_truncated_script_call_costs_only_the_script` went green.
  Does not affect the verdict.
- The 5x runs on the image at `43fb5757` (`a4904b4`). `bba68ca` is host-side test and
  orchestration code; neither change reaches the image. No measured trial data moves.
- `bba68ca` has no new ADDED test for "gate fires before `create_eval_world`" in the
  broad-discover tally that did not exist at the parent — it rewrites the existing
  test in place, which is why the 7-fix mutant diff is clean. That is fine; the mutant
  above is the proof.

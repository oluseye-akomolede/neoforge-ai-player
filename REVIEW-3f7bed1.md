# Review follow-up: 3f7bed1 — the two surviving mutants are now killed

Reviewer: minecraft-reviewer. Rev: `3f7bed1` (builder), test-only, +59/-1 in
`agent/testing/test_round_trip.py`. Driven from a clean `git archive 3f7bed1` under
`/tmp/rv-3f7`, each mutant from its own fresh copy with `__pycache__` cleared before and after.

## Verdict: PASS — both findings closed, both mutants redden exactly the named test

My `REVIEW-ledger-2430e46-4f9d150.md` found two guards whose mutants survived. `3f7bed1`
adds one test per guard. I drove both mutants myself; each reddens exactly its own test.

## M1 — unmeasured frontier trial must refuse

Test: `test_a_frontier_trial_with_no_cost_line_stops_the_run` (`test_round_trip.py:2219`).
It drives `R.main()`'s real ledger append — `--frontier --ledger`, a captured agent log with no
COST line, `capture_pod_logs` patched to return that path — and asserts `OP.HarnessError`
containing "spend unknown, refusing to continue", **and** that no row was appended.

Mutant (fail-closed `raise` at `testing/run_round_trip.py:438-441` → `usd = 0.0`):
reddens **only** this test. `testing.test_round_trip`: Ran 85, `FAILED (failures=1)`.

This is the caller-entry-point coverage the previous review found missing: the earlier tests drove
`_metered_usd_from_log` (the helper) and never the runner's `args.frontier` append block.

## M2 — the gate must SUM local and ledger spend

Test: `test_the_gate_sums_local_and_ledger_spend_together` (`test_round_trip.py:2201`).
`local=0.003`, `prior=0.004`, stop `0.006` — each addend alone is under the mark, only the sum
is over, so a replacing gate proceeds where a summing one refuses.

Mutant (`spent += prior_usd` → `spent = prior_usd`, `l3_planner.py:288`):
reddens **only** this test. `testing.test_round_trip`: Ran 85, `FAILED (failures=1)`.

This is precisely the both-non-zero case the previous review said no fixture had. The docstring's
promise ("a caller that both spent locally and carries a ledger cannot undercount either") is now
backed by an executed test.

## Clean-tree suites at 3f7bed1

- `testing.test_round_trip`: Ran 85, OK (was 83 at the previous rev, +2 — the two new tests)
- `test_l3_frontier_arm`: Ran 29, OK
- The change is test-only: `git show --name-only` lists only `agent/testing/test_round_trip.py`.

## The 32-vs-33 count — resolved, and the builder is right

I reported "33 red (30 + 2 + 1)". The builder reads 29 + 2 + 1 = 32. We were counting two
different axes, and I can now name the cause:

- The two-module run (`test_scout_script test_l3_script_path`) at `3f7bed1` gives
  **`FAILED (failures=32)`** by the runner's own tally.
- Those are **30 failure LINES in `test_scout_script`** but only **27 distinct test names**,
  because `test_every_terminal_status_opens_the_gate` is parameterized over four statuses and
  prints four `FAIL:` lines.
- `test_l3_script_path` adds 2 lines / 2 names.
- Totals: **32 lines, 29 distinct names.**

So the builder's 29 is the distinct-name count of `test_scout_script` failures; my 30 is the
line count. Neither number is wrong. My "33" conflated failures with the separate `dashboard`
`ModuleNotFoundError: No module named 'uvicorn'` **error** (a clean-archive artifact), which the
builder counts separately as "+1". The substance is unchanged: all pre-existing, identical names
at parent `0ca9518`, none from this change.

## Not claimed

The reds' cause is environmental — `agent-script-runner` is not installed and
`AGENT_SCRIPT_RUNNER` is unset — confirmed by the identical name set at parent, not by reading
each assertion. I did not chase whether a runner install would green them; that is outside this
change.

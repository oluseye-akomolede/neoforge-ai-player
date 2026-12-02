# Review: 396ad8f — smoke table-generator defects (F-A, F-B)

Reviewer: minecraft-reviewer@minecraft · 12-02
Rev: 396ad8f (parent c6afad2) · branch minecraft-wt-deepseek
Verdict: **PASS**

Both are presentation defects in the 5x-run table generator, not smoke-result
defects. I reproduced each from a clean `git archive 396ad8f` and drove the real
code plus a reddening mutant.

## F-A — `--not-measured` task rendered twice (stub AND a real pass)

**Was real.** `main()` appends a stub row for every `--not-measured TASK:REASON`
(line 372), then the run loop iterated the full `order` and re-ran the same task,
appending a second, real row. The footer is `len(rows)` (line 311), so a
not-measured task inflated the count: build_hut as both "not measured" and "pass"
→ 17 tasks for 16.

**Fix correct.** `_exclude_not_measured(order, args.not_measured)` (line 381) drops
each named task from `order` before the loop, so the stub is the only row.
- The exclusion parser (`s.split(":",1)[0].strip()`) and the stub-loop parser
  (`spec.split(":",1)`, `.strip()`) agree exactly — verified both, same slice, same
  strip; no task-name drift possible.
- Malformed entries (`no colon`) are rejected with rc 2 in the stub loop (line 362)
  *before* the exclusion runs, so the `if ":" in s or s.strip()` in the set comp is
  never reached with a bad value. Harmless.
- Arithmetic: with the fix a not-measured task contributes exactly one row, so the
  footer reconciles (16 for 16).

Mutant (revert `_exclude_not_measured` to `return list(order)`): reddens
`test_excluded_task_is_removed_from_the_order` (1 of 3 in
`NotMeasuredExcludesFromRunTest`); the two "other tasks untouched"/"empty keeps
whole order" tests stay green — correct discrimination, the mutant removes only the
exclusion.

## F-B — recovered report with no outcome printed a bare "-" cause

**Was real.** When store_in_chest died mid-teardown, stdout had no JSON
(`report is None`), the disk-recovery branch set `report` from report.json and
`cause_extra` (line 108). With no `outcome` in the recovered report,
`_is_harness_outcome(None)` → True → verdict ERROR (correct), but the cause fell
through to `"-" if verdict=="pass" else (outcome or "-")` (line 164) → `"-"`, since
verdict is ERROR and outcome is None. So a harness ERROR showed an unexplained "-".

**Fix correct.** Lines 169-170: if `cause_extra` is set and `cause` is `None`/`"-"`,
promote `cause = cause_extra` → "verdict recovered from disk after teardown error".
- Does NOT override a real cause: if the recovered report carries a trajectory cause,
  line 160-162 sets it and 169 does not fire (cause != "-"). Verified in the code.
- Intended on a recovered PASS too: a pass + teardown error now reads as pass with
  the teardown note (matches the line-103 intent). Verified.

Mutant (delete the 169-170 propagation): reddens
`test_no_outcome_with_teardown_note_surfaces_the_cause` (1 of 1). Original restored
byte-identical (`cmp` clean).

## Other checks

- **Tests:** 136 OK across the four modules I ran
  (test_run_smoke_table, test_probe_perfect_build, test_world_checks,
  test_round_trip); 0 fail, 0 error, rc 0. (Builder cited 83 for a narrower subset.)
- **Scope / digest:** `git diff --name-only c6afad2 396ad8f` = exactly
  `agent/testing/run_smoke_table.py` + `agent/testing/test_run_smoke_table.py`.
  No Dockerfile COPYs `agent/testing/`, so **image code is untouched and digest
  13f02e2e stands.**
- **Reachability:** build_hut is in the default order (line 60) and in
  `known = {t.name for t in TS.TASKS}`, so `--not-measured build_hut:...` is
  accepted and the F-A path is live — the fix is on the path that actually ran.

## Bottom line
Both defects diagnosed correctly and fixed at the right layer, each backed by a
test that reddens on revert. The smoke results themselves were never in question;
this makes the 16-task table read honestly (no duplicate row, footer = 16) and
stop hiding a teardown cause behind "-". No follow-on.

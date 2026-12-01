# Review — eval-harness fixes + criteria_eval product fix @ c0836ad

**Verdict: PASS on #1, #2, #3** (each verified by running it and a mutant
myself). **One required follow-up (F-1)** before the smoke table is used to
grade arms: a harness-error that arrives as JSON is tallied as a task *fail*,
which contradicts the "Grading Integrity" requirement this same change adds.
#4 is correctly recorded as an open question, not code — confirmed untouched.

Reviewed from a clean `git archive` of `c0836ad`; every citation re-checked at
that rev. I did not run cluster trials (that's the builder's step after PASS).

## #1 — criteria_eval KeyError (077431c) — CORRECT, test bites

- Latent bug confirmed: the old `_FALLBACK_PROMPT` had `{"satisfied": …}`
  unescaped inside a `.format()` template, so `.format()` raised
  `KeyError: '"satisfied"'` on every L3 fallback eval regardless of task.
  Reproduced: the pre-fix template raises exactly that KeyError.
- Fix verified: only one JSON literal in the template; doubled to `{{…}}`, the
  `{criterion}/{description}/{result}` fields still substitute. I extracted the
  template via AST at this rev and confirmed `.format(...)` now returns cleanly.
- Test bites: ran `test_l3_fallback_prompt.py` → 4 OK rc=0; reverted the braces
  (double→single) → **4 errors, all `KeyError: '"satisfied"'`**. Drives the real
  `_strategy_l3_fallback` (HTTP stubbed), not a stub of it.

## #2 — never lose a graded verdict / bound delete — CORRECT, M-1 closed

- This closes the leak I required in the harness review (cleanup on the error
  path). Structure confirmed in `run_round_trip.main`: `try:` at :204,
  `harness_error` captured at :211, `finally:` at :213 that (1) captures logs,
  (2) `_save_report_durably` (fsync'd, :230), then (3) `destroy_eval_world`
  (:242) in its own `try` recording `destroyed=False` rather than raising past
  the print. So the verdict is on disk **before** teardown and teardown can't
  discard it. `POD_DELETE_TIMEOUT_S=180` replaces the 30 s default.
- Seam checked: `run_smoke_table._run_one` passes `--name tag` so the producer's
  path (`TRIAL_LOG_DIR/<tag>/report.json`) and the consumer's read are the same
  file. Disk fallback reads it only when stdout had no JSON, sets
  "recovered from disk". Tests cover pass-recovered and no-saved-report→ERROR.

## #3 — bounded DB-ready wait — CORRECT, mutant bites

- `assert_db_reachable` polls to `DB_READY_WAIT_S=300`, raises the failure line
  immediately (a wrong password won't fix by waiting), and names the wait+cap in
  the refusal. Healthy pattern is anchored (`Semantic memory:\s*\d+\s+memories`).
- Test bites: single-read mutant (`deadline = now+0`) reddens
  `test_waits_for_a_late_semantic_line`; restored code green.

## #4 — build_hut geometry — correctly NOT changed

No `build_hut`/`buildShelter`/`read_hut_regions` file touched (confirmed by
diff). tasks.md 4.4 records the diagnosis (directive origin = min corner vs
check's centred ring at spawn feet-y; bot placed 96 quartz, ring read 6) and
says explicitly: **do not loosen the check without the anchor fix.** That is the
right call — redefining `pass` to raise the score would make self-report ground
truth. Decision is the lead's; not a defect in this change.

## F-1 (required follow-up): harness-error-in-JSON is counted as a task FAIL

`run_smoke_table._run_one` classifies `verdict = "pass" if report["outcome"] ==
"passed" else "fail"` (:139). A report whose `outcome` is `"harness error: …"`
(which `run_round_trip` writes at :251-253 whenever `harness_error` is set)
therefore lands as `verdict="fail"` and is counted in `nfail`, not `nerr`
(`nerr` only counts `verdict=="ERROR"`). I drove a disk-recovered report with
`outcome="harness error: DB password rejected"` through `_run_one`:

    verdict= fail | outcome= harness error: DB password rejected

The `cause` text does say "harness error", so a human reading causes sees it —
but the pass/fail/error **count** conflates a harness break with a bot failure.
This **contradicts the new requirement** (spec.md:108-111): "If a grading step
nevertheless fails, the trial MUST be reported as `harness_error` and excluded
from success rates, never scored as a task failure." The ternary predates
c0836ad, but this change adds the requirement and its disk path makes the case
reachable, and no test exercises it.

Fix (small): in `_run_one`, when a JSON report carries `harness_error` (or
`outcome` starts with `"harness error"`), set `verdict="ERROR"` (or a dedicated
`"harness error"` bucket) instead of `"fail"`, and add a test driving such a
report (stdout and disk). Until then, the smoke table's fail count is not a
clean arm comparison.

## Tests (re-run by me)

- `agent/testing`: **225 tests, OK, rc=0** (run with `agent/` on path; a first
  run from `testing/` gave 19 spurious `ModuleNotFoundError: criteria_eval`
  — my cwd, not the code).
- `test_l3_fallback_prompt`: 4 OK; mutant 4 red (KeyError).
- DB-wait single-read mutant: red. All mutants restored byte-identical.
- `openspec validate bot-task-evals --strict` and `idle-only-step-completes
  --strict`: valid.

## Bottom line

#1/#2/#3 are real fixes, each proven by a reddening mutant I ran. Build the
eval image and run the smoke table — but treat F-1 as a gating follow-up before
the table's fail/error counts are read as an arm comparison, since the table as
written can report a harness error as a bot failure.

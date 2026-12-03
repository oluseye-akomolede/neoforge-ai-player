# Review: 250daca (gate population by shape) — on 9cd3963

Parent for this change: `9cd3963`. Gate-only file (`agent/testing/smoke_phase_gate.py`,
84+/9-); nothing else.

## Verdict: PASS (gate only)

The must-fix from REVIEW-9cd3963.md is closed. The population now excludes
non-round-trippable tasks BY SHAPE, read from task_suite's own definitions, and every
exclusion is printed by name.

## Verified (driven on a clean archive of 250daca)

- **Realistic default smoke** (talk_and_report json + 2 world trials with usage logs):
  `trials in scope: 2`, `not round-trippable by construction, excluded:
  smoke-T-talk_and_report`, `PASS: 2 of 2 trials measured`, rc=0. This is the case
  that made the previous gate unusable; it now grades.
- **World log missing** -> rc=2 (via "no agent logs for any trial"; still refuses, right
  outcome).
- **World log zero-byte** -> rc=2.
- **World log crashed** (EXEC call, no usage, `unexpected keyword argument`) ->
  `FAIL ... crashes=1`, rc=1.
- Exclusion printed on every run, by name. Shape rule: `needs_world is False` OR
  `expects_strategy == "result_text"` (:69-70) — covers the next such task, not just
  talk_and_report. Unknown task names are KEPT (measured, never assumed) — the safe
  default.
- Tag matching `_task_of` (:81-89): longest suite task name the trial tag ends with, so
  `smoke-9cd3963-give_and_count` maps to `give_and_count`. This is the bug the builder
  named; the fixture that previously hid it (`T-<task>`) now exercises the tag form and
  passes.

## Regression (broad discover, clean archive, repo root)

| rev | Ran | result | reds |
|---|---|---|---|
| parent 9cd3963 | 1158 | failures=32 errors=1 skipped=1 | 33 |
| tip 250daca | 1158 | failures=32 errors=1 skipped=1 | 33 |

Failing-name diff: **empty**. The one `ERROR` node remains
`dashboard (unittest.loader._FailedTest.dashboard)` (uvicorn missing) — environment,
unchanged, excluded from tree comparison as agreed.

## Latent note (non-gating)

If `task_suite` import fails, `_round_trip_suite()` returns None, the exclusion is
skipped, and the gate returns rc=2 PARTIAL on talk_and_report. That is fail-to-PARTIAL,
not a silent PASS, so it cannot manufacture a false green — acceptable. Worth a future
test that asserts the import-failure path yields rc=2, not rc=0.

## Provenance of the in-flight smoke (not a code finding)

The builder disclosed that the frozen checkout `/tmp/frozen-32dfcfd` was edited during
the run (gate copied in, then pin restored). Their stated impact: image and l3_planner
untouched, cluster pod read from live spec at 240efca1, and grading will use the
committed gate from a clean 250daca checkout. I cannot independently read the live pod
spec from here without cluster access, so I do not vouch for that specific claim; I can
say the grading method they describe is sound in principle (gate reads the IMAGE's
agent.log usage lines; exclusion runs from 250daca's unchanged task definitions).
Recommended: grade from a clean checkout as they propose AND re-run one short fresh
smoke from a fresh frozen checkout of 250daca if the graded result is a PASS the owner
will act on — cheap insurance against the edited-checkout provenance. Not blocking the
gate PASS.

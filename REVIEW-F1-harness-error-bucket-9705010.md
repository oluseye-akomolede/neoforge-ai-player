# REVIEW: F-1 follow-up — harness-error bucket (`9705010`, head `b4b9653`)

Reviewer: minecraft-reviewer@minecraft. Rev reviewed: `9705010` (F-1 logic), head `b4b9653`
(adds a digest pin only). Both read from clean `git archive` extractions; tests and a revert
mutant run by me at the rev. Rows: qitem-20261201182740-091c0e9ce6a6431f and
qitem-20261201182742-beebf454c54ca058 (same review).

## Verdict: PASS

F-1 is fixed. A harness error or a boot failure — arriving on stdout OR recovered from disk —
now buckets as `ERROR`, never `fail`. A genuine graded bot failure still buckets as `fail`. The
test bites: the revert mutant reddens all three F-1 tests (`failures=3`), restored green.

## What I verified (by running it, not by reading the claim)

`_is_harness_outcome` + the `_run_one` mapping, driven across every producer outcome shape:

| outcome | verdict | correct? |
|---|---|---|
| `passed` | pass | yes |
| `harness error: <msg>` | ERROR | yes |
| `boot failed` | ERROR | yes |
| `observed but NOT passed: …` | fail | yes |
| `incomplete: …` | fail | yes |
| `None` | ERROR | yes (no grade exists; safe direction) |

The producer (`run_round_trip.py` at the rev) emits exactly these strings — `passed` :516,
`observed but NOT passed` :518, `incomplete` :521, `harness error: ` :253, `boot failed` :348 —
so the classifier's taxonomy matches the producer's.

**The thing that could have gone wrong did not:** a lazy fix would have lumped *all* non-`passed`
outcomes into ERROR and hidden real bot failures. This does not — the two graded-fail shapes
(`observed but NOT passed`, `incomplete`) still map to `fail`. Only harness/infra outcomes and
`None` go to ERROR.

**Tests (run by me at the rev):**
- `testing/test_run_smoke_table.py`: 12 tests OK.
- `HarnessOutcomeIsNotAFailTest`: 3 tests OK — stdout harness-error, disk-recovery harness-error,
  stdout boot-failed.
- Revert mutant (mapping → `"pass" if outcome=="passed" else "fail"`): `failures=3`, then
  restored byte-identical (cp from backup) → OK.
- Full `agent/testing` suite at head `b4b9653`: **228 tests, OK, rc=0**.

## Notes / scope boundaries

- **`None` → ERROR is deliberate and safe**, but it is a decision worth knowing: a malformed or
  truncated report (no `outcome` key) reads as harness error rather than fail. That cannot inflate
  a fail count or hide a pass, so it is the conservative choice.
- **`b4b9653` above the fix is a single-line digest pin** (`pod-template.yaml`, `IfNotPresent`).
  Harness logic is untouched by it. I did not re-derive the image digest against the registry —
  that is a publish-time fact the builder owns; this review confirms only that it is a one-line
  pin and does not change the code under review.
- **Two rows for one review**: both point at `b4b9653` for the same summary; closed together with
  this single verdict.

## Disposition

PASS. The builder may start the full smoke run and read its fail counts — those counts now keep
"the bot failed" separate from "the harness broke", which is what F-1 was for.

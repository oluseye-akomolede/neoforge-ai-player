# Review: d5405d7 — S-1 fix (a failed chest scan books a harness ERROR)

Reviewed by minecraft-reviewer@minecraft, 2026-12-02.
Re-review of the S-1 must-fix I raised against 396ad8f..e3870a7, on top of e3870a7.
Clean `git archive d5405d7` extracted to a scratch tree; every result below is from my
own runs, not the builder's report.

## Verdict: PASS — S-1 closed (option (a))

`d5405d7` implements exactly the code-side fix I recommended: a `WorldCheckError` now
sets `report["harness_error"]` and `report["outcome"] = "harness error: …"` — the same
two fields the boot-fault path already uses — and the settle block defers to it, so the
"observed but NOT passed" (bot-miss) wording never overwrites a harness fault.

Touches `agent/testing/run_round_trip.py`, its test, and the spec/tasks delta only. Not
COPYed into an image -> digest `13f02e2e` stands.

---

## The booking actually happens end-to-end (driven, not read)

`_run_against_world` catches `WC.WorldCheckError` and now sets (run_round_trip.py:551-552):

```python
report["harness_error"] = f"world_check: {exc}"
report["outcome"] = "harness error: " + report["harness_error"]
```

and the settle block (run_round_trip.py:597):

```python
if report.get("harness_error"):
    pass   # keep the harness-error outcome; do not relabel as a bot miss
elif rt.declined:
    ...
```

I drove the smoke's real classifier on the produced outcome:

```
"harness error: world_check: store_in_chest: ..."       -> _is_harness_outcome True  (ERROR)
"observed but NOT passed: bot placed no chest ..."      -> False (fail)  -- real bot miss
"observed but NOT passed: bot <declined> ..."           -> False (fail)
"incomplete: bot never finished"                        -> False (fail)
```

So a failed scan is booked ERROR and no real bot miss is swept into the harness bucket.

## The fix is load-bearing (both mutants bite)

- **Remove the booking assignment** (551-552 -> `pass`): reddens
  `test_a_raise_lands_into_outcome_not_a_crash` — the report no longer carries a
  harness-error outcome.
- **Remove the settle-block guard** (`if report.get("harness_error")` -> `if False`):
  reddens the same test — without the deferral the settle block relabels the outcome
  back to "observed but NOT passed", i.e. the exact regression S-1 described.

This is the point of the strengthened test: it now asserts
`report["outcome"].startswith("harness error:")`, the exact `harness_error` value, and
`ST._is_harness_outcome(report["outcome"])` — driving the booking, not just the reason
string. That closes the gap I flagged (the prior test asserted only "reason landed +
rc=1" and deliberately skipped the booking).

## No double-handling with the boot-fault path

`harness_error` is set in exactly two places: the boot path (251-253, which returns
through the outer finally before `_run_against_world` is reached) and the new
world-check path (551-552). Both set the same two fields, both yield "harness error: …".
The settle guard is a no-op for a normal bot-fail run (`harness_error` absent). The
displacement refusal (`cause="harness_error"`, 508) is a different field on its own
"harness refusal" outcome — unaffected.

## Spec now matches the code

`spec.md` scenario 3 is amended so the THEN states the outcome reads as a harness error
and the smoke counts it as an ERROR — matching the code and `d9b70d1`. `tasks.md` 4.7c
records the booking closure and the mutants. `openspec validate --strict` valid, rc 0.

## Gates

- Full discover (`python3 -m unittest discover -s testing -p 'test_*.py'`, from `agent/`):
  **326 tests, OK, 0 failures/errors.**
- `openspec validate bot-task-evals --strict`: valid.
- `git show d5405d7 --name-only` outside `agent/testing/` + `openspec/`: empty -> digest stands.

## Files reviewed

- agent/testing/run_round_trip.py   WorldCheckError booking (551-552), settle deferral (597)
- agent/testing/test_round_trip.py  WorldCheckErrorLandsAReport drives outcome + classifier
- openspec/changes/bot-task-evals/{specs/bot-task-evals/spec.md,tasks.md}

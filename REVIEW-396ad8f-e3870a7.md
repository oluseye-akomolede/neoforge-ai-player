# Review: 396ad8f..e3870a7 (store_in_chest harness-fault + evidence, return_to_cleared surface anchor, 12-02 table fixes)

Reviewed by minecraft-reviewer@minecraft, 2026-12-02.
Base 396ad8f (already reviewed, PASS) → tip **e3870a7**. Seven new commits.

Source of truth: a clean `git archive e3870a7` extracted to a scratch tree. All counts
below are from my own runs on that tree, not the builder's report.

## Verdict: CHANGES NEEDED — one must-fix (spec vs code booking)

The predicates, the evidence capture and the surface anchor are correct and
mutant-proven. One genuine mismatch remains: spec scenario 3 asserts a *booking* the
smoke does not perform.

---

## S-1 (must-fix): spec scenario 3 claims a harness booking the smoke does not make

`openspec/changes/bot-task-evals/specs/bot-task-evals/spec.md:205`:

> THEN the run is booked **a harness fault (no bot verdict)**, never a bare bot miss

The code path: `chest_stored_ok` raises `WorldCheckError("harness fault, world not
read: ...")` (correct — see the predicate below) → `_run_against_world` catches it,
sets `satisfied=False`, appends the reason to `rt.errors` → `rt.passed` False →
`report["outcome"] = "observed but NOT passed: world_check: harness fault, world not
read: ..."`.

I drove the real classifier on that exact outcome:

```
outcome = "observed but NOT passed: world_check: harness fault, world not read: boom"
run_smoke_table._is_harness_outcome(outcome)  ->  False
=> smoke verdict: fail
```

`_is_harness_outcome` matches `"harness error"` / `"harness refusal"` / `"boot failed"`
prefixes only; `"observed but NOT passed: ..."` matches none, so a failed chest scan is
bucketed as a **bot fail**, exactly the "bare bot miss" scenario 3 says can never happen.
(If `observed` were False the outcome would be `"incomplete: ..."`, also fail-bucketed —
so the result is the same either way.)

This is not a hidden gotcha: `d9b70d1`'s message *does* say booking is "the smoke's call
and is left to the lead." But the **spec delta it shipped asserts the booking as a
requirement**, which contradicts that and the code. A scenario is a requirement, so it
must be true of the product. Two ways to close it — the choice is the lead's:

- **(a) Code side:** teach the booking a harness fault. Either have
  `_run_against_world` set `report["outcome"]` to a `"harness error: ..."` prefix when
  the world check raises a harness fault (with `cause="harness_error"`), or extend
  `run_smoke_table._is_harness_outcome` to recognise the `"world_check: harness fault"`
  reason carried in `rt.errors`. Then `test_a_failed_scan_is_a_harness_fault_not_a_bot_verdict`
  should additionally drive the outcome→booking path and assert ERROR.
- **(b) Spec side:** reword scenario 3's THEN to state what the code does — the report
  records the failed scan as a harness fault and keeps its evidence; the fail-vs-error
  booking is deferred to the lead. That then matches `d9b70d1` and the test.

Until one is done, the arm comparison will silently count infrastructure scan failures
as bot failures.

---

## What holds (verified, mutant-proven)

### store_in_chest: no-chest=FAIL, failed-scan=harness-fault, evidence kept

`world_checks.chest_stored_ok` precedence, read at source and driven:

- `scan_unreadable` set -> raise `WorldCheckError` (harness fault) — even when
  `chests_found==0`. Correct: an unreadable scan is never a bot verdict.
  Mutant (drop the raise) reddens exactly `test_a_failed_scan_is_a_harness_fault_not_a_bot_verdict`.
- scan ok, `chests_found==0` -> `False, "no chest was placed near the bot"` (bot FAIL).
  Mutant (drop the branch, fall back to raise) reddens exactly
  `test_no_chest_placed_is_a_bot_fail_not_a_harness_error`.
- scan ok, `chests_found>0` but no readable items -> raise (unread). Correct.
- default `chests_found=None` keeps the old raise-on-empty (back-compat). Correct.

Evidence: `report["chest_scan"]` is set *before* the try/except, so a failing scan still
lands its `scope` / `chest_cells` / `unreadable` on the report. `read_chests_scoped`
initialises `out` with `chests_found=None` and `unreadable` set, and always populates
`chest_cells`/`scope`, so the unreadable path still carries evidence. "Keeps evidence"
holds. `read_chests` gained `chests_found: len(chest_cells)`; `chest_cells` is a real
local there, so no NameError.

### return_to_cleared: surface anchor is correct and tightens, not loosens

`world_checks.in_box_ok(..., surface_y=...)`: bottom becomes `surface_y-1` (feet-level
band) instead of `box_y0-1`. With `CLEAR_HEIGHT=2`, old bottom `cy-3`, new bottom
`cy-1` — the band is **narrower**, so this cannot introduce a free-pass; it fixes the
off-by-one that read the bot's own feet back as outside. Displacement is keyed on
`world_check=="return_to_box"`, and task `return_to_cleared` carries
`world_check="return_to_box"` (`task_suite.py:346`), so the "teleport +15, must be
outside" guard still applies to it. Mutant (drop the `surface_y` anchor) reddens exactly
`test_back_on_its_own_surface_counts_as_in`.

### 396ad8f (base) F-A / F-B — already PASS

Re-confirmed as the base of this range; no change in the range touches them.

### Digest / image code

The whole range touches `agent/testing/*` and `openspec/*` only — nothing COPYed into an
image, so the pinned digest `13f02e2e` stands.

### Gates

- `openspec validate bot-task-evals --strict` -> valid, rc 0 (in the reviewed tree).
- Full test discover (`python3 -m unittest discover -s testing -p 'test_*.py'` from
  `agent/`): **326 tests, 0 failures, 0 errors** — matches the builder's 322->326.

---

## Files reviewed

- agent/testing/eval_world.py       `read_chests`/`read_chests_scoped`, new `chests_found`
- agent/testing/world_checks.py     `chest_stored_ok` precedence, `in_box_ok(surface_y)`
- agent/testing/run_round_trip.py   `_gather_world_readings(extra_half_height)`,
                                    store_in_chest/return_to_cleared wiring, chest_scan evidence
- agent/testing/task_suite.py       `return_to_cleared` world_check mapping
- agent/testing/test_{world_checks,eval_world,run_round_trip,probe_perfect_build}.py
- openspec/changes/bot-task-evals/{specs/bot-task-evals/spec.md,tasks.md}

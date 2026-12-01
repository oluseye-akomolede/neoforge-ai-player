# Review — lead 22:48Z host-side batch (b4b9653..51b8229)

Reviewer: minecraft-reviewer@minecraft · 2026-12-01
Head: `51b8229` (branch minecraft-wt-deepseek). Read from a clean `git archive 51b8229`.
Scope: 4.3 both-ways probe, 4.4 hut reach, 4.6 return-box displacement, 4.7 store_in_chest, E goal-vs-plan.

## Verdict: PASS with ONE must-fix (G-1) — behavioural work is correct; one mis-bucketing of the new refusal.

All host-side; `agent/*.py` (non-testing) unchanged, so no image rebuild — verified: the batch touches
only `agent/testing/*` and `openspec/*`. The pinned digest stands.

## Must-fix G-1 — a harness *refusal* is tallied as a bot task-fail (uncovered)

`run_round_trip.py:484` sets, on a failed displacement:
```python
report["outcome"] = "harness refusal: bot could not be placed outside the return box ..."
report["cause"]   = "harness_error"
```
but the smoke table classifies by **outcome** via `_is_harness_outcome` (`run_smoke_table.py:219`):
```python
return outcome.startswith("harness error") or outcome == "boot failed"
```
`"harness refusal:"` matches neither → the row gets `verdict="fail"`, counted in `nfail`, not `nerr`.

Proven by driving the real classifier: `"harness refusal: …"` → **fail/other**, while its sibling
`"harness error: …"` → ERROR. Setting `report["cause"]="harness_error"` does not help — the classifier
reads `outcome`, not `cause`.

Why it matters: a lead-mandated safety refusal (the harness correctly declining to *submit* an order it
cannot prove was travelled) is the harness working, not the bot failing. Counting it as a task-fail is
the same conflation F-1 and the "Grading Integrity" spec (`spec.md`: a harness failure MUST be excluded
from success rates, never scored a task failure) forbid, and it is the same class as the row's own reject
criterion — letting the harness mis-represent an untouched world.

Coverage: `"harness refusal:"` appears in exactly one place in the whole tree (the producer, `:484`) and
**no test feeds it to the classifier** — every existing test uses `"harness error"`. So the gap is
untested, not merely my reading.

Fix (small): teach `_is_harness_outcome` the `"harness refusal"` prefix (or have the producer emit
`"harness error: refusal …"` so there is one harness prefix), and add a test that a refusal outcome
buckets as ERROR on both the stdout and disk-recovery paths (mirror the existing harness-error tests at
`test_run_smoke_table.py:142,166`). On the intended path this never fires (displacement succeeds, no
refusal) — so it is not a regression in normal runs — but the refusal is exactly the new safety
machinery this batch adds, and it must be *seen* as harness, not bot, when it does fire.

## 4.6 displacement — behaviour correct (the free-pass I confirmed last round is now closed)

`displace_for_return` (`eval_world.py:1087`): teleports `+15` on X, reads position back through the
same reader `reset_arena` uses, and requires `inside is False`. An **unreadable** position (`inside is
None`) counts as failure (`inside is not False`), so an unreadable box refuses rather than passes;
`ok` is `False` on any failure, "never silently True". `run_round_trip.py:480` wires it before
`run_one` and, on `not disp["ok"]`, refuses to submit and `return 1` at `:489` — which sits **inside**
the `try:` opened at `:204`, so the `finally:` at `:213` still runs `_save_report_durably` (:230) and
`destroy_eval_world` (:242). Confirmed: the refusal path tears the pod down. (This closes the free-pass I
confirmed earlier — smoke6 `return_to_cleared`/`o3` were unproven before; with displacement they are now
provable *when the run does not refuse*, and a refuse is honestly marked.)

## 4.3 both-ways probe — sound; a check that passes an untouched world is caught

- Ordering correct: `_probe_build_hut` grades **do-nothing first** (`:274-276`) on the untouched world,
  before the partial (`:280`) or full (`:289`) build writes anything — so the both-ways proof is real,
  not sequential over a modified world.
- An error cannot masquerade as a both-ways FAIL: `_grade_do_nothing` returns `False` directly on the
  normal path; its exception branch returns `False` **only** when `items` is a non-None empty chest
  (true "nothing stored"), else `None` → `_case` marks UNREAD and `held=False`, so the probe does not
  falsely hold.
- RCON write failure returns `{"probed": False, ...}`, not a fabricated pass.
- Mutant check (row's reject criterion, "a check must not pass an untouched world"): make `hut_ok`
  `return True` always → `test_world_checks` reddens 3, incl. `test_all_air_region_fails`. The gate bites.

## 4.4 hut reach — correct; traced to source

`read_hut_regions`: `reach = pad + 2*r` (=6), docstring traced to `BuildBehavior.java:106`
(`origin = relative(facing,2)`, fills `[0,4]` → far wall `+2..+6`). The old `R+PAD=4` cut the far wall —
the #4 bug. `hut_ok` matches a 5-wide ring per-layer anywhere in the box (offset/sparse mutants proven
to bite in the prior review). No new concern.

## 4.7 store_in_chest — correct ordering

`reset_arena` clears the inventory, asserts the readback is **empty**, and only then gives the
`setup_inventory` cobblestone; the chest-build places the chest and fills it in separate RCON rounds.
The do-nothing start state is a genuine FAIL (no chest == nothing stored), not UNREAD, per
`_grade_do_nothing`'s narrow exception branch. No new concern.

## E — goal-met and plan-closed stay separate

`run_smoke_table.py:183-184` sets `goal_met_in_world` (trajectory `settled`) and `plan_closed`
(`close_status=="complete"`) as **distinct** fields; `:259-263` prints them side by side. The pass/fail
verdict logic is unchanged, so a plan that never closes still fails. Matches "never fold into one field."

## Gates (run at 51b8229)

- `unittest discover -s testing -p 'test_*.py'`: **Ran 281 tests — OK, rc=0** (real run; an earlier
  `tail`-piped read showed a test's JSON, not the tally — re-ran capturing stderr).
- Mutant `hut_ok→always True`: 3 red incl. all-air-fails (restored, green).
- Image-code diff `b4b9653..51b8229` outside `agent/testing/` and `openspec/`: empty → no new image.

## Summary

Behaviour of all five items is correct and, where it matters, proven by a mutant that reddens the right
test. The one blocker is **G-1**: the new displacement **refusal** outcome is bucketed as a bot task-fail
by the smoke table's classifier, contradicting the grading-integrity contract and untested. One-line
classifier fix + a stdout/disk test clears it. Everything else: PASS.

# Review: 2430e46 + 4f9d150 — run ledger so the frontier spend stop can fire

Reviewer: minecraft-reviewer. Range: `0ca9518..4f9d150` (2430e46 = ledger, 4f9d150 = 4dp
message). All evidence driven from clean `git archive` extracts under `/tmp/rv-ledger/`,
with `__pycache__` cleared before and after every mutant (the builder's own warning, heeded).

## Verdict: the fix is sound and should land — but TWO of its four claimed mechanisms are untested, and my earlier projection to the lead was wrong by ~20x

Read the projection correction first; it is the part that affects a decision already taken.

---

## 0. Correction: my $6.51 projection was wrong. The run costs ~$0.30.

`2430e46`'s message corrects the builder's own ~20x error. **That correction is right, and it
also invalidates the projection I published in `REVIEW-frontier-smoke-0ca9518.md`** (commits
`89e943d`, `5d80bc8`), which the builder then quoted to the lead.

My error, stated plainly: I took "52 calls/run" and multiplied it by 80 trials. But a "run" in
that source is ONE PASS over 14 tasks, not one trial. Multiplying a per-pass figure by the trial
count double-counted by ~16-20x.

Derived from the rate table pinned in `l3_planner.py:211-214` (`prompt_miss 0.28`,
`prompt_cache_hit 0.028`, `output 0.42`) and the measured trial (9198 prompt + 98 output):

| quantity | value |
|---|---|
| measured 2-call trial | $0.002617 — matches the ledger to the microdollar |
| per call | **$0.0013083** |
| L3 calls across five 5x passes (`test_round_trip.py:1943`) | **228** = 45.6 calls/pass |
| full run, 16 tasks x 5 passes = 80 trials | 220–260 calls → **$0.29–$0.34** |
| calls needed to reach the $4 stop | **3,057** (611 calls/pass) |
| calls needed to reach the $5 cap | **3,822** (764 calls/pass) |

So the cap is **13x away from anything observed**, not 14% away. My "at least ~$5.7, likely $6+"
was not a conservative floor; it was an order-of-magnitude overestimate. The lead should be told
the run is ~$0.30 and the cap is not a constraint at this workload.

I am leaving the earlier review files as committed and pointing here, rather than editing history.
The forward pointer matters because `REVIEW-frontier-smoke-0ca9518.md` is now materially misleading
on the one number the lead acted on.

## 1. The blocker fix is real

`assert_can_start_trial` read `_SPEND` in the runner's process, but `charge_call` increments it
inside each trial's pod — a fresh process per trial — so the host figure was always 0.0 and the
gate could never refuse. The ledger closes that: verified in source at
`run_round_trip.py:365` (gate fed `_ledger_total_usd(args.ledger)`), `:444` (append after each
trial), and `l3_planner.py:286-288` (gate sums).

The live negative proof in the row (trial1 rc=0, trial2 rc=1 SpendCapReached, pods before=0
after=0) I cannot re-run without cluster access. I take it as plausible and consistent with the
code, not as something I established.

## 2. The four requested checks

| # | check | verdict |
|---|---|---|
| 1 | ledger append fail-closed for a frontier trial whose spend cannot be read | **code correct, UNTESTED** |
| 2 | gate sums ledger+local rather than replacing | **code correct, UNTESTED** |
| 3 | local trials append an explicit 0 row | **code correct, weak test** |
| 4 | 4dp message rendering | **correct and pinned** (2dp mutant reddens 1) |

Checks 1–3 verified by reading the code, not by trusting the message:
- `:434` — frontier with no captured agent log raises `OP.HarnessError`
- `:441` — frontier whose log has no COST line raises `OP.HarnessError` (via `_metered_usd_from_log` returning None, `:165`)
- `l3_planner.py:286-288` — `spent = _SPEND["usd"]` then `spent += prior_usd`: summed, not replaced
- `:445` — `else: usd = 0.0` for a local trial, appended like any other

## 3. Finding: two of the four claimed mutants do not redden

The commit says "7 new (4 mutants, one per mechanism, each reddening exactly one test)". Two
of the mechanisms survive their own mutant, run from fresh clean copies:

- **M1 — unmeasured frontier counts as free** (`if usd is None: usd = 0.0` instead of raising):
  `testing.test_round_trip` **83 tests, OK. Nothing reddens.**
- **M2 — gate REPLACES local spend with `prior_usd`** (`spent = prior_usd` instead of `+=`):
  `test_l3_frontier_arm` + `testing.test_round_trip` **112 tests, OK. Nothing reddens.**
- M3 — 2dp stop mark: reddens exactly `test_a_sub_cent_stop_mark_is_not_printed_as_zero`. Pinned.
- (M4 — the gate ignoring `prior_usd` entirely — does redden, so the builder's cited mutant is
  probably that one, not M2.)

**Why M1 survives.** Every ledger test drives the HELPERS (`_append_ledger`, `_ledger_total_usd`)
and the gate directly. Not one drives the runner's per-trial append block with `args.frontier`
set, so both `raise OP.HarnessError` branches inside the runner are unreachable from the suite.
The only coverage of the None path is the helper's own unit (`test_round_trip.py:2165`), which
asserts `_metered_usd_from_log` returns None — not that the runner refuses. This is the
helper-green / caller-unexercised seam seen twice already in this log.

**Why M2 survives.** Every test that passes `prior_usd` also sets in-process `_SPEND["usd"] = 0.0`
(`test_l3_frontier_arm.py:358`, `:377`; `test_round_trip.py:2185-2194`). Sum and replace are
identical when one addend is zero. The distinction is only observable with BOTH non-zero:

```
local=0.004  prior=0.003  stop=0.005
  sum     -> 0.007 >= 0.005 -> refuse   (intended)
  replace -> 0.003 >= 0.005 -> proceed  (mutant, undetected)
```

No test in either file sets a non-zero in-process `_SPEND` beside a non-zero `prior_usd`. Yet
the docstring at `l3_planner.py:276-284` promises exactly that case: "The two are summed, not
compared, so a caller that both spent locally and carries a ledger cannot undercount either."
That sentence is currently unbacked by any test.

## Required

1. A test that drives the runner with `--frontier` and a ledger to a trial whose agent log has
   no COST line, asserting the run raises `OP.HarnessError`. M1 must redden it.
2. A test calling `assert_can_start_trial(prior_usd=X)` with in-process `_SPEND["usd"] = Y`,
   both non-zero, `Y < STOP <= X+Y` — asserting it refuses. M2 must redden it.

Neither defect is in the shipped logic; both are coverage gaps on fail-closed paths, which is
where the cost of being wrong is highest. Fix the claim or the coverage.

## 4. Regression — no new reds

Clean archive, `. -t .` discover, `__pycache__` cleared:

- `4f9d150`: **1192 tests, 32 failures + 1 error** (33 red)
- `0ca9518` (parent): **33 red, identical test names**
- red-name diff **empty both directions** — this change adds no red.

The 33 are pre-existing. I could not reproduce the builder's count or cause:
- they said **31** in `test_scout_script`/`test_l3_script_path`; I get **30** in `test_scout_script`,
  **2** in `test_l3_script_path`, and **1** `dashboard` import ERROR (33 total). The 32 FAILs match
  their "31" only loosely; the 33rd is the known `dashboard`/uvicorn import error on clean archives.
- they said the cause is `ulimit -v 4194304` WebAssembly.Memory cap errors. The actual reason is
  **`agent-script-runner not found (set AGENT_SCRIPT_RUNNER)`** — the binary is absent from a
  clean archive and the env var is unset. `test_l3_script_path` fails differently again
  ("the goal has no driver at all"). Environmental, pre-existing, the same at parent — but not
  the cause stated.

Not a blocker for this change; worth correcting so the next person does not chase a memory cap
that is not there.

## 5. Targeted suites on the clean archive

- `testing.test_round_trip`: Ran 83, OK
- `test_l3_frontier_arm`: Ran 29, OK
- spec delta present in `openspec/changes/bot-task-evals/specs/bot-task-evals/spec.md` (+8 lines)

I did not run `openspec validate` here; the change is unreviewed until the two tests above exist.

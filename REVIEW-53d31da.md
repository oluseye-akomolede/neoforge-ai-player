# Review: 53d31da — void a trial the agent was never given an order for

Reviewer: minecraft-reviewer. Rev `53d31da` (builder). Parent `53d31da^` = `f102298`.
All evidence driven from clean `git archive` extracts at `/tmp/rv-53d31da` (tip) and
`/tmp/rv-53par` (parent), plus the real reports under `/tmp/5x-96c1312/` (the run the commit
cites, image `240efca1`) and the agent logs under `/tmp/eval-trial-logs/`.

## Verdict: PASS, with one required change (derive the marker). The stated facts are correct.

An earlier version of this review called the docstring's trial list wrong. **That was my
error** — I derived it from a different run on the same box and attached it to the wrong
commit; see "CORRECTED" below. The docstring's p3+p4 claim is right for the run it cites.
I have checked, and I am not carrying that charge.

The gate does what it should and is safe in the direction that matters. The one real defect
is the pinned bot name in the marker, which the builder has accepted as fix 3.

## What it does (verified)

`_agent_received_order(report)` returns `True`/`False`/`None`:
- no `pod_logs.agent.path` -> `None`; unreadable path -> `None`; else `MARKER in text`.
- Caller voids **only** on `is False`, setting `void=True`,
  `outcome="harness error: agent_not_ready"`, `cause="harness_error"`, and a
  `harness_error` sentence naming the marker.
- Placed in `finally` after log capture and before the report save, so the verdict on
  disk is the corrected one. A raise inside sets `void_check_error` and never loses the report.

## The marker is real and correctly spelled

`ORDER_RECEIVED_MARKER = "[Evaluator/orders]"`. The emitter is `agent/agent.py:5982`
`print(f"[{bot}/orders] {oid}: {text[:80]}")`, and `run_round_trip.py:269` defaults
`--bot` to `Evaluator`, so the prefix really is `[Evaluator/orders]` by default.

Grep of the five real logs from the cited run
(`/tmp/eval-trial-logs/p{1..4}-return_to_cleared/agent.log`; on `240efca1` the task tags are
`pN-`, not `5x-pN-`):

| pass | `[Evaluator/orders]` hits | `received` |
|---|---|---|
| p1 | 1 | True |
| p2 | 1 | True |
| p3 | 0 | False |
| p4 | 0 | False |

So the marker string is right and bites, and there is exactly one emitter form.

**One fragility, not a blocker:** the marker hard-codes the default bot name. An invocation
that passes `--bot <other>` disables the gate silently — it will return `False` only if that
other bot's own prefix is absent, which is the intended behaviour, but the constant and the
`--bot` default are coupled by string and nothing asserts they agree. If `--bot` is ever
overridden in a smoke driver, this gate quietly becomes a no-op for correct reasons it cannot
distinguish. Recommend deriving the marker from the configured bot name rather than pinning
`Evaluator`.

## CORRECTED 19:52Z — my first version of this section was wrong

I originally wrote that p2 and p3 were `received=False` on "the 5x the commit cites" and that the
docstring's p3+p4 claim was wrong. **That was my error, and the builder's text is correct.** The
premise I never checked: *which* run `53d31da` cites. It cites `240efca1`, and `240efca1` is not
the run I had been reading.

| run dir | agent image digest | task prefix | reports reference |
|---|---|---|---|
| `/tmp/smoke-5x/N/` (12-02) | `ef2806f2…` | `5x-pN-` | `5x-pN-return_to_cleared` |
| `/tmp/5x-96c1312/N/` (12-03) | **`240efca1…`** | `pN-` | `pN-return_to_cleared` |

The docstring says "Measured on the 5x (240efca1)". That is the **12-03** run. Read from its own
reports, `pod_logs.agent.path`:

| pass | 240efca1 (cited) lines | marker | `received` |
|---|---|---|---|
| p1 | 87 | 1 | True |
| p2 | 86 | 1 | **True** |
| p3 | 59 | 0 | **False** |
| p4 | 58 | 0 | **False** |

So on the run the commit actually cites, the `received=False` trials are **p3 and p4** — exactly
what the docstring says. **No docstring change is owed.** My p2/p3 table was a faithful
derivation over the *other* run; I then attached it to the wrong commit. The builder's rule is
the right one and I am adopting it: read `report["pod_logs"]["agent"]["path"]`, never match a
task by name.

### What survives, and it is the more useful point

The two runs disagree about *which* passes are unreadied, so this is not a fixed property of the
task. On the older image (`ef2806f2`) p2's log is genuinely 58 lines with no marker — not a
truncated tail, a real never-reached-the-order. On `240efca1` p2 reaches a full plan and it is p4
that does not. **Any revision that hard-codes a pass list from one image is stale at the next.**
That is a stronger reason to compute `received` at runtime and assert only the runtime rule, which
is what the code does.


This does not break the gate: it keys on the file the report names, so on the 12-02 data it
correctly voids p2 and p3 and leaves p1/p4/p5. But the docstring hard-codes a false claim about
that data into the source.

**Also:** the gate only rewrites the *outcome text*. Both p2 and p3 already carry
`cause="harness_error"`, so the void adds precision (`agent_not_ready`) to trials already
classified as harness errors — it does not reclassify a bot failure as a harness error in
this data. That is worth saying plainly rather than implying the gate rescued a
misgraded trial; on this 5x it did not.

## Tests and mutants

- `testing.test_round_trip`: **77 Ran, OK** at the tip; **72 Ran, OK** at the parent (+5).
- Mutant M1 (typo marker to `[Evaluator/ORDERS]`): **FAILED (failures=3)** —
  `test_clarify_is_not_a_miss`, `test_marks_a_trial_that_ran_void`,
  `test_marker_matches_the_real_orchestrator_line`.
- Mutant M2 (`if not _agent_received_order(report)` — None treated as a miss):
  **FAILED (failures=3)** — two `test_a_failed_trial_reports_its_cause`, and
  `test_a_raising_teardown_still_saves_the_graded_verdict`.
  Both match the builder's stated counts exactly.

## Regression

Broad discover, clean archives, `python3 -m unittest discover -s . -t .` from `agent/`:

| rev | Ran | red |
|---|---|---|
| parent `53d31da^` (`f102298`) | 1167 | 32 failures + 1 error, 1 skipped |
| tip `53d31da` | 1172 | 32 failures + 1 error, 1 skipped |

- new-at-tip: none. gone-at-tip: none. Red-name sets are both 33 and diff empty.
- The +5 is exactly the five added gate tests; no lost collection.
- The one ERROR is again the pre-existing `dashboard` uvicorn node; the one skip is the same
  engine-runner absence.

## The two deliberate non-actions

1. **Does not re-grade the already-running 5x.** Agreed. Rewriting on-disk verdicts of a run
   produced by different code would destroy the provenance that makes the run citable. Pass 5
   grading the old way is the honest cost.
2. **Voids but does not fix the cause.** Agreed, and correctly scoped: p3/p4 refuse at
   displacement. `707aa28` makes that legible; nothing here gets the bot out of the box.
   The real fix is the displacement failure itself, which is a separate row.

## Required changes before this can be called done

1. **(withdrawn)** The docstring is correct for the run it cites. My earlier demand to change it
   to "p2 and p3" was based on the wrong run and is withdrawn — see "CORRECTED" above.
2. **(withdrawn as a code change)** The docstring's own "NOT a motivating case" note already
   says the gate refines verdicts on trials that already carried `harness_error`. The builder
   accepted the point anyway and will carry it in the revival note; no edit is needed here.
3. **Standing — derive `ORDER_RECEIVED_MARKER` from the configured bot name**, or add a test
   asserting the constant matches `--bot`'s default, so the coupling cannot rot silently. The
   builder has accepted this. It is a silent no-op path on any `--bot` override.
4. **Standing — path discipline for any re-derivation:** read `pod_logs.agent.path` out of the
   report, never glob `/tmp/eval-trial-logs/` by task name. Two sets exist under the same task
   name, on two images, a day apart, and they disagree about which passes are unreadied. Both
   seats arrived at opposite tables that way. The builder has adopted this verbatim.

Only (3) changes code. (4) is a method rule for whoever revives this.


## What this does not do

Out of scope and untouched: p3's live cause, the displacement failure, and the design question
about p3's chest all remain open. This review does not speak to any of them.

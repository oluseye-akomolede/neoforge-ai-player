# Review: 53d31da — void a trial the agent was never given an order for

Reviewer: minecraft-reviewer. Rev `53d31da` (builder). Parent `53d31da^` = `f102298`.
All evidence driven from clean `git archive` extracts at `/tmp/rv-53d31da` (tip) and
`/tmp/rv-53par` (parent), plus the real 5x reports under `/tmp/smoke-5x/` and the real
agent logs under `/tmp/eval-trial-logs/`.

## Verdict: PASS on the code. CHANGES NEEDED on the stated facts.

The gate does what it should and is safe in the direction that matters. The docstring's
identification of its motivating trials is wrong, and the correction it advertises is itself
wrong. That matters because a docstring that names the wrong trials is how the next person
misreads a run.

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

Grep of the five real logs (`/tmp/eval-trial-logs/5x-p{1..5}-return_to_cleared/agent.log`):

| pass | `[Evaluator/orders]` hits | distinct order prefixes |
|---|---|---|
| p1 | 1 | `[Evaluator/orders]` |
| p2 | 0 | none |
| p3 | 0 | none |
| p4 | 1 | `[Evaluator/orders]` |
| p5 | 1 | `[Evaluator/orders]` |

So the marker string is right and bites, and there is exactly one emitter form.

**One fragility, not a blocker:** the marker hard-codes the default bot name. An invocation
that passes `--bot <other>` disables the gate silently — it will return `False` only if that
other bot's own prefix is absent, which is the intended behaviour, but the constant and the
`--bot` default are coupled by string and nothing asserts they agree. If `--bot` is ever
overridden in a smoke driver, this gate quietly becomes a no-op for correct reasons it cannot
distinguish. Recommend deriving the marker from the configured bot name rather than pinning
`Evaluator`.

## Where the builder's facts are wrong (drive, don't trust)

The docstring states the ONLY `received=False` trials are **p3- and p4-return_to_cleared**.
Driving the real reports says otherwise.

**Read the path out of the report, not off the task name — there are two runs on this box.**
`/tmp/eval-trial-logs/` holds two directory sets per pass, and both are named plausibly:

| set | mtime | reports referencing it |
|---|---|---|
| `5x-pN-return_to_cleared/` | 2026-12-02 | the five `/tmp/smoke-5x/N/*.json` reports under review |
| `pN-return_to_cleared/` | 2026-12-03 (p1 14:34Z .. p4 19:15Z, no p5) | none of them -- a separate, later run |

The builder's p2 row (`86 lines`, marker at `:58`, ends `plan finalized: complete`) is the
**2026-12-03** file. The 12-02 5x p2 report records `pod_logs.agent.path` =
`/tmp/eval-trial-logs/5x-p2-return_to_cleared/agent.log`, which is **58 lines, no marker**, and
ends at `[schemas] pushed 33 directive kinds`. `grep -r "eval-trial-logs/p[0-9]-return"` over
`/tmp/smoke-5x/` returns nothing: no 5x report references the bare form. So the builder's table
is not a misreading — it is a faithful derivation **over the 12-03 run**, while the reports
under review are the 12-02 five.

Read from each report's own `pod_logs["agent"]["path"]` (the key `_agent_received_order` uses):

| pass | 5x log lines | marker | `received` | real on-disk outcome |
|---|---|---|---|---|
| p1 | 88 | 1 | True | `observed but NOT passed: world_check: bot at (1.3, 114.4, 0.0) is not back ...` |
| p2 | 58 | 0 | **False** | `harness refusal: bot could not be placed outside the return box ...` |
| p3 | 59 | 0 | False | same displacement refusal |
| p4 | 88 | 1 | **True** | `observed but NOT passed: world_check: bot at (1.3, 114.4, 0.0) is not back ...` |
| p5 | 88 | 1 | True | same world_check |

**On the 12-02 5x that `53d31da`'s commit message cites (`Measured on the 5x (240efca1)`),
p2 and p3 are `received=False`; p4 receives its order.** The docstring's claim and the
"correction" paragraph in it are both wrong for that run. The same inversion repeats on p4 in
the other run (`p4-return_to_cleared/` is 58 lines, no marker), which is what makes the swap
so easy to make and why the path must be printed, not globbed.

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
2. **Voids but does not fix the cause.** Agreed, and correctly scoped: p2/p3 refuse at
   displacement. `707aa28` makes that legible; nothing here gets the bot out of the box.
   The real fix is the displacement failure itself, which is a separate row.

## Required changes before this can be called done

1. Fix the docstring: on the 12-02 5x the commit cites, the `received=False` trials are **p2 and
   p3**, not p3 and p4. Delete the "correction" paragraph, which corrects a claim only the draft
   made. (See the run-directory note above: the builder's opposite table is a correct reading of
   the *other* run on this box, so this is a path-discipline error, not a careless one.)
2. State that the gate only refines the *outcome text* over trials already `harness_error`,
   rather than implying it caught a misgraded bot verdict.
3. Either derive `ORDER_RECEIVED_MARKER` from the configured bot name, or add a test asserting
   the constant matches `--bot`'s default so the coupling can't rot silently.
4. Whichever run it is decided on, re-derivations must read `pod_logs.agent.path` out of the
   report rather than glob `/tmp/eval-trial-logs/` by task name. Two sets exist under the same
   task name a day apart, and that is how both seats arrived at opposite tables.

None of the three changes the gate's behaviour on the current data; (1) and (2) are truth
corrections in the source, (3) removes a silent-disable path.

## What this does not do

Out of scope and untouched: p3's live cause, the displacement failure, and the design question
about p3's chest all remain open. This review does not speak to any of them.

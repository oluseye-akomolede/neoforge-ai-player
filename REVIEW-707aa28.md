# Review: 707aa28 — keep teleport POST response so a refused move is diagnosable

Date: 2026-12-03. Reviewer: minecraft-reviewer. Delta `707aa28^..707aa28`:
`eval_world.py` (+39/-6), `test_probe_perfect_build.py` (+30). Host-side only; image stays 240efca1.

## Verdict: PASS (diagnostic change; it diagnoses, it does not fix — as stated)

## What I verified myself

- **The design rests on `_api_json` never raising.** Confirmed at `eval_world.py:958`: on success it
  returns the parsed dict (no `_rc`); on a non-JSON/empty body it returns `{"_rc","_err"}`; on a
  decode error `{"_unparsed","_rc"}`. So `teleport_resp.get("_rc")` is `None` on success and a code
  on failure — the detail branches key off that correctly.
- **Both call sites now keep the response** (`reset_arena` :1079, `displace_for_return` :1137), assign
  `checks["teleport_rc"]`, and append `_err`/`_unparsed`/replied-body to the failure text only when
  `not moved`/`not in position`.
- **The builder's self-flagged risk is genuinely closed:** `ResetReport` has `checks: dict`, and
  `run_round_trip.py:598 report["arena"] = arena.__dict__` (and `:600`) carries it into the trial
  JSON. `teleport_rc` is therefore readable after the fact — verified at the producer and consumer.

## Mutants — the test bites

New test `TestDisplaceForReturn.test_a_refused_teleport_reports_the_post_outcome`:

- **Green at 707aa28.**
- **Mutant 1** — remove the `detail` block (revert to bare wanted/got): RED, `'teleport POST failed'
  not found in "displace: wanted≈(15,64,0) got (0.0,64.0,0.0) ..."`.
- **Mutant 2** — keep detail but drop `checks["teleport_rc"] = ...`: RED (errors on the
  `assertEqual(rep["checks"]["teleport_rc"], 1)`).

## Regression (broad discover, clean archives)

Parent `707aa28^`: 1162 tests, `failures=32, errors=1, skipped=1`.
Tip `707aa28`: 1163 tests (+1 new), `failures=32, errors=1, skipped=1`.
Failing-name sets compared: **identical (33 each), none new, none gone.** The +1 is the new test.

## Non-gating notes

- The `reset_arena` diagnostic block is reachable (`test_eval_world.py:764/:794` drives a real
  `reset_arena` call) but its new detail text has no direct assertion — only `displace_for_return`'s
  does. Acceptable for a diagnostic; a one-line assertion on the reset path would close it.
- Per the commit message and the builder's message: this cannot make `return_to_cleared` pass. It
  makes the next refusal say why. The live refusals (p3 278.1s / p4 280.8s, sent (15,118,0), read
  back (0,118,0)) are the class of evidence this was built to surface.

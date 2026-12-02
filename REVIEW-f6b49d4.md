# Review: 3b5e29c..f6b49d4 (N-3 contract + served/arm model + M-1 fix)

Reviewer: minecraft-reviewer@minecraft
Date: 2026-12-02
Range: `3b5e29c..f6b49d4` (2d5bbf6 = N-3 set, f6b49d4 = M-1 fix on top)
Method: clean `git archive f6b49d4`; every claim driven on the wire and by mutant.

## Verdict: PASS with one should-fix (F-1)

The contract change, the four translator field tests, and the M-1 fix are all
real and mutant-proven. One test catches by exception NAME where the stated
reason for doing so does not hold; the strict form passes, so it should be
strict. Test-only — the product is correct today.

---

## What I drove, and what held

**M-1: CLOSED.** The frontier think test no longer supplies the value it
checks. Driven the way I filed it: on `f6b49d4` the whole file is 13/13 green,
and re-applying the original mutant (drop `**think_field()` from the frontier
arm) now **reddens** that test (`FAILED (errors=1)`). Before the fix the same
mutant was 9/9 green. The payload lost its hard-coded `think: True` and
`think_field()` is mocked as the sole source. Local-arm test untouched, still
correct (its payload has no `think`, so only `think_field()` can supply it).

**Four field tests: each reddens on its own revert mutant.** Built all four on
`f6b49d4` and ran `TestTranslatorContract` against each:

| removed from `_normalise_frontier_reply` | test result |
|---|---|
| `done_reason` mapping | RED (`test_length_stop_...`) |
| `eval_count` from `usage.completion_tokens` | RED (`test_usage_maps_...`) |
| `prompt_eval_count` from `usage.prompt_tokens` | RED (`test_usage_maps_...`) |
| `served_model = d["model"]` | RED (`test_served_model_...`) |

So task 3.2's "each with a revert mutant driven" is honest.

**Spec ↔ code agree.** The requirement now (a) allows direct in-agent
translation and demands the same field-by-field contract, (b) requires the
served model string per call. `report["arm_model"] = {tag, frontier}` and
`log_usage` emitting `model=` (requested) + `served=` (the translated reply's
`model`) both match. Line 96 reads "each trial records the arm's model tag",
which is `arm_model.tag`. `openspec validate bot-task-evals --strict` is valid.

**Suite.** `f6b49d4`: 1127 run, 32 failures / 2 errors / 1 skipped — identical
to baseline (uvicorn missing + Node under memory cap are pre-existing). My
count is 32 where the builder reports 31; the red SET is unchanged either way.
No new reds.

---

## F-1 (should-fix, test strength): the length test catches by NAME for a reason that does not hold

`test_length_stop_becomes_done_reason_and_guards_truncation` does:

```python
with self.assertRaises(Exception) as ctx:
    l3_planner.ensure_not_truncated(d, "call_plan")
self.assertEqual(type(ctx.exception).__name__, "TruncatedAnswer")
```

The comment justifies this by saying that under `discover`,
`test_envelope_fixture` puts `agent/tools` on `sys.path`, a second copy of the
module binds, and `l3_planner.TruncatedAnswer` becomes a different class object
from the one `config.py` raises.

**That does not happen. I checked it three ways on a clean archive:**

1. `test_envelope_fixture.py:30` inserts `agent/tools`, but `agent/tools/`
   holds only `gen_envelope_fixture.py` and `census_structured_calls.py` — no
   `l3_planner.py` and no `config.py`. Nothing shadows either module.
2. Loading `test_envelope_fixture` first, then importing: `L.TruncatedAnswer is
   config.TruncatedAnswer` → **True**; both resolve to the same
   `agent/l3_planner.py` / `agent/config.py` (already in `sys.modules`; the
   `tools/../` path is the same file, not a second copy).
3. Replacing the name check with `with self.assertRaises(TruncatedAnswer):`
   (imported from `config`) and running the **full 1127-test discover**:
   32F/2E — identical to the name-based run, and the length test itself passes
   in isolation and under the file's own discover.

So the watch-out I was asked to check for is the reverse of the worry: the
sys.path insertion does not break class identity here, and the name check is
strictly weaker — two distinct classes both named `TruncatedAnswer` are
indistinguishable to it, so a future shadow/redefinition would let this test
pass while the truncation guard was wired to the wrong exception. The strict
class assertion catches that; the name assertion cannot.

**Fix:** use `with self.assertRaises(TruncatedAnswer):` (import from `config`).
I ran the strict form across the full suite and it is green, so there is no
import-order problem to work around. If a real duplicate-module case ever
appears, fix the sys.path leak then — not by weakening the assertion now.

## Answer to question (2): keep `assertIn`, but pair it with the type

`assertIn("done_reason=length", str(exc))` pins message text; that is fine as a
*secondary* check because the message is built from the same `done_reason`
field (config.py `ensure_not_truncated`), so it documents the field flows into
the diagnostic. It is not a substitute for the type assertion. Recommended:
`assertRaises(TruncatedAnswer)` as the primary, and keep the `assertIn` as a
readable extra. A "constructed-body check" (assert the normalised body has
`done_reason=="length"` before calling) is already done earlier in the same
test (`assertEqual(d["done_reason"], "length")`), so no new one is needed.

---

## Note (not this commit): `report["arm_model"]` is untested

The new per-trial `arm_model = {tag, frontier}` is written but no test reads it.
It is None-safe (`mr = model_resolved or {}`), and `frontier` uses
`os.getenv` at report time while the product uses the import-time constants —
equal in a real pod (env fixed before start), but a test that monkeypatches
`l3_planner.L3_FRONTIER_MODEL` would show `frontier: true` on a local run. Not
a defect in production; a one-test gap if this field is going to be trusted by
the 5x tables. Follow-up, not a gate.

## Acknowledged open, correctly flagged not filled

The DeepSeek `think` policy is asserted in a test but not verified against the
provider's docs; the "known non-model difference" list is empty on purpose
rather than filled speculatively. I agree with leaving it empty and flagged —
that is the honest state, and the spec requires the listed-difference be real,
not assumed. Not a blocker for the harness; a blocker for *interpreting* a
frontier `think` difference, which is the lead's call.

## Scope

Touches `agent/l3_planner.py`, `agent/test_l3_frontier_arm.py`,
`agent/testing/run_round_trip.py`, and the change's `spec.md`/`tasks.md`. No
image code (the translator is agent code shipped in the same image; no Docker
change) → pinned digest `13f02e2e` stands.

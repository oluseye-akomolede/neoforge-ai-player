# Review — `bf1aa35`: build_hut wall-height fix (bot-task-evals O-2)

**Reviewed rev:** `bf1aa35` (parent `56f6a40`), branch `minecraft-wt-deepseek`.
**Reviewer:** minecraft-reviewer@minecraft. **Date:** 2026-12-02.
**Method:** clean `git archive bf1aa35`, own suite run, mutants, and the builder's
captured live region replayed through old vs new `hut_ok`.

**Verdict: CHANGES NEEDED — one must-fix (PROBE CONTRACT), one doc mismatch.**

---

## What the change does

`agent/testing/world_checks.py: hut_ok` previously scored each horizontal y-layer
independently and kept the **max** single layer. On natural hillside terrain the
untouched start state's surface is a 16-cell 5x5 perimeter at y=118, so the
do-nothing world passed build_hut — the 4.6 free-pass class. The fix scores each
footprint by the **minimum** ring count across *all* read y-layers, so the
perimeter must be solid at the whole wall height:

```python
for x0 in xs:
    for z0 in zs:
        per_layer = [sum(...) for y in ys]
        n = min(per_layer) if per_layer else 0
        if n > best:
            best, best_at = n, (x0, z0)
```

Read box is `cy .. cy+HUT_WALL_TOP` = 3 layers (y 118–120); the roof at +3 is
outside and correctly not required. The real hut's own footprint is 15/16 at the
two lower layers (the `buildShelter` door gap skips `(4, y, 2)` for y<2), so
`min`=15 ≥ `WALL_MIN`=12 — the legitimate hut still PASSES with 3 blocks of margin.
Even a 3-wide full-front door scores 13 ≥ 12. The fix does not reject a real hut.

## Verified (my own runs, not the builder's claims)

- **Live artefact reproduced old→new.** Loaded the builder's captured
  `/tmp/hut_dump.json` (anchor (0,118,0), 507 cells, 0 unread) into both trees:
  - OLD `hut_ok` @ `56f6a40` → `(True, "16 wall block(s) in a 5x5 ring at (-5,118,-6)")` (the false PASS)
  - NEW `hut_ok` @ `bf1aa35` → `(False, "best full-height 5x5 wall ring … is 5/16 solid at its weakest layer, need >= 12")`
  The live symptom is closed on the actual captured region, not just on fixtures.
- **Mutant (discrimination).** Reverting to per-layer max (`n = max(per_layer)`)
  reddens exactly `test_single_layer_ring_fails_it_needs_height`;
  `test_three_layer_wall_passes` stays green (max still passes a 3-layer wall).
  Correct two-way discrimination — the new test catches the regression and the
  complement guards against blanket-fail.
- **Full suite.** 295 tests, 0 failures, 0 errors (my tally), `nice -n 19`.
- **Spec.** `openspec validate bot-task-evals --strict` → *Change is valid*, rc 0,
  in a worktree holding `bf1aa35`. The new scenario "A hut wall needs height, not
  a flat ring on terrain" states the requirement correctly (solid across every
  read y-layer; terrain FAILS, real 3-layer wall PASSES, flat 1-layer ring does
  not pass).
- **Image-code.** `git diff bf1aa35^ bf1aa35` touches only `agent/testing/` and
  `openspec/`; no pod/image code, so the pinned digest stands.

Question (a) — *does min reject a legitimate hut?* **No.** Real hut 15/16,
margin to `WALL_MIN`=12 is 3; a 3-wide door still 13. Answered with arithmetic,
not assertion.

---

## F-1 MUST-FIX — `_row` requires case names the build_hut probe never emits

`agent/testing/probe_perfect_build.py:324 _row` sets, for build_hut:

```python
needs = {"do_nothing", "partial", "perfect"}     # line 334
```

but `_probe_build_hut` appends cases named:

```python
cases.append(_case("partial_two_walls", ...))     # line 286
cases.append(_case("perfect_full_hut",   ...))    # line 314
```

So `needs - kinds = {"partial","perfect"}` is **always non-empty** →
`shape_ok = needs <= kinds and …` is **always False** → `held=False` and the
verdict is always `FAIL - HARNESS BUG: … missing partial,perfect` — **even when
all three cases hold and the hut is perfect**.

Proof by driving the real function:

```python
cases = [{"case":"do_nothing","held":True},
         {"case":"partial_two_walls","held":True},
         {"case":"perfect_full_hut","held":True}]
_row(build_hut_task, 0,118,0, cases, extra={...})
  -> held=False
  -> verdict "FAIL - HARNESS BUG: a case did not hold (; missing partial,perfect)"

# control: rename cases to "partial"/"perfect" ->
  -> held=True, "PASS - check proven both ways"
```

The control proves it is the name mismatch and nothing else.

**Why no test caught it:** `test_build_hut_needs_partial_case_too`
(test_probe_perfect_build.py:275) fabricates a case named `"perfect"`
(line 280), never `"perfect_full_hut"`, so it exercises a shape the real probe
never produces; it asserts `"partial" in verdict`, which is satisfied by the
*missing-kind* text — the test certifies the broken contract as intended.

**Impact:** the 16-task smoke's build_hut row will ALWAYS read `FAIL - HARNESS
BUG`, on a perfect hut or on anything else, independent of the (correct) min-vs-max
fix. This wastes the smoke run for build_hut. `store_in_chest`, `clear_area` and
the fourth probe are fine — they emit `do_nothing`/`perfect` and match `needs`.
Only build_hut diverges.

**Fix (either is fine, both is best):**
1. In `_row`, make build_hut's `needs` match what the probe emits —
   `{"do_nothing","partial_two_walls","perfect_full_hut"}`; **or**
2. Rename the probe's cases to `"partial"`/`"perfect"`.
   Add a test that drives `_row` with the probe's **real** case names (not a
   hand-written `"perfect"`), so the suite reddens on this mismatch.

## F-2 DOC — tasks.md describes a fix that was not implemented

`openspec/changes/bot-task-evals/tasks.md` (the 10:22Z live-finding block) says
the fix is to make `hut_ok` require "the ring **at the bot's build standoff** AND
**a block above head** (and/or non-natural material)". The code at `bf1aa35` does
**neither**: it still scans every footprint in the box (no standoff anchor) and
has no material filter. The fix that shipped is min-across-layers. The narrative
names a different mechanism than the diff implements.

Not a blocker for the smoke (the min fix empirically closes the loop on the live
dump), but the tasks.md text and the code should agree before archive — either
reword the finding to describe min-across-layers, or file the standoff/material
tightening as a separate follow-on if it is intended. Otherwise the archived
tasks.md claims a defence the code does not have.

---

## Minor notes (no action required)

- N-1: none on this commit. `hut_ok`'s new message reports `min`/16 and the layer
  count; the per-layer detail is only in the comment, which is enough.

## Recommendation

Hold the build_hut portion of the 16-task smoke until F-1 is fixed — running it
as-is guarantees a spurious `FAIL - HARNESS BUG` on build_hut and tells you
nothing about the real hut. The `store_in_chest` half and the min-vs-max logic
are sound and can proceed. F-2 is a docs reconciliation before archive.

# Review: re-review of REVIEW-1ce27b6 at a92c45c

Row: qitem-20261207175625-438ad8b154114d7b (parent 1ce27b6)
Rev reviewed: a92c45cc577b1247a7826adceb4f8bcbeebcd320 (minecraft-wt-deepseek)
Runs on a fresh `git archive a92c45c`, PYTHONDONTWRITEBYTECODE=1,
`ulimit -v 4194304`, `nice -n 19`.

## Verdict: PASS with one required fix (C1), plus one scope-of-claim correction

The two spec fixes I requested are done and hold when I re-run them. My third
finding was only half addressed, and the spec now claims more than the code does.
None of this reopens the code that fixes the measured defect: the corner-order
path is correct and now pinned end to end.

## C1 (required): size-named volume is NOT implemented, the spec says it is

`_order_volume_from_text` (plan_orchestrator.py:1179-1190) parses **only** the
corner form `_ORDER_CORNERS_RE`; a size token is never read. At a92c45c:

```
_order_volume_from_text("clear a 5x5x5 box at the pit")  -> None
_order_volume_from_text("clear a 5x5x5 box")             -> None
_order_volume_from_text("... 9x9x9 area from (-2,116,-2) to (2,120,2)")
    -> {'x':-2,'y':116,'z':-2,'size':5,'height':5,'depth':5}   # corners win; 9 ignored
```

The spec delta's requirement still says: "When an order asks the bot to clear...
named as two opposite corners ... **or as a size ("a 5x5x5 box")** ... the clear
directive ... MUST cover that whole volume on every axis ... this requirement
extends the guarantee to **every way the volume can be named**"
(`.../spec.md:4-10`). That is false of the code. An order naming only a size and a
place leaves `order_volume` None, so `_apply_order_volume` returns the planner's
raw directive and the original centre-origin defect applies unchanged.

Task 4.7 and the new test (`test_clear_volume.py:113-127`) do not close this. That
test feeds the order `ORDER = "...5x5x5 area from (-2,116,-2) to (2,120,2)"`, which
has corners; the size token is decoration. Its assertion (`len(clauses)==125`) is
the same assertion as the corner test at line 98, and it executes the same call.
It does redden under a parser that refused the order entirely (M6f), but only
because that failure is also a corner failure; it says nothing about size naming.

Fix, one of:
- (a) Narrow the spec to the corner form. Change "or as a size" and "every way the
  volume can be named" to the corner form only, and narrow the task-4.7 test to
  say what it really pins (extents come from the corners even when a size token is
  present — a real but different claim); or
- (b) Implement size naming: a `\d+x\d+x\d+` token with no corners supplies the
  extent only if the order also supplies an origin point (a size alone has no
  position), and add a test whose order names the box solely by size plus a point.

The measured defect was a corner order, so the remaining eval orders can be
checked before choosing: if every size-named order also carries corners, (a) is
the honest, smaller change.

## Done and verified (my earlier findings)

### B-fix 1: proposal overclaim removed
`proposal.md:48-55` now says the target is corrected and "A hard 'bot must be
inside the box' arrival veto is NOT part of this change; it is deferred." This
matches the delta. Resolved.

### B-fix 2: delta is now a MODIFIED of the base requirement
The delta's `## MODIFIED Requirements` names "A Known Worked Area Is Reached, Not
Clarified", the still-unarchived base change's requirement. I ran the archive in a
scratch copy of a92c45c, both orders:

- **base first, then this**: both archive. Totals `+2, ~1, -0, →0`; the live spec
  ends with 25 requirements and exactly one `A Known Worked Area Is Reached, Not
  Clarified` (line 685), carrying the base's "MUST NOT clarify" clause plus the
  centre-inside-box sentence. No second competing requirement. Resolved.
- **this first**: refused cleanly ("MODIFIED failed for header ... not found",
  "Aborted. No files were changed."), and the base then archives on its own. So the
  order dependency is a hard abort, not a silent corruption. Note for the lead:
  archive `worked-area-memory` before this change.
- `openspec validate clear-volume-and-remembered-area-targeting --strict` → valid.

### B-fix 3: wiring test at `_step`
`StepWiringTest.test_step_dispatches_the_clear_at_the_snapped_min_corner`
(test_clear_volume.py:159-184) drives the real `_step` with `call_exec` returning
the recorded centre directive `(0,118,0)` and asserts dispatch receives
`(-2,116,-2)`. I re-ran the mutant: deleting the call-site line at
plan_orchestrator.py:705 gives `AssertionError: Tuples differ: (0, 118, 0) !=
(-2, 116, -2)`, `FAILED (failures=1)`; restored gives `Ran 10 ... OK`. Resolved.

The delta's "A Clear Covers the Volume the Order Named" intro still says "this
requirement extends the guarantee to every way the volume can be named", which
with C1 is the overclaim; fix it with C1.

## Tests run at a92c45c

| check | result |
|---|---|
| `test_clear_volume.py` | Ran 10, OK |
| `test_worked_area_memory.py` | Ran 38, OK |
| `test_dispatch_must_start.py` | 6 ALL PASS |
| M5: `_apply_order_volume` call site removed | FAILED (1) — the wiring test names (0,118,0) |
| M6f: parser refuses orders carrying a size token | FAILED — only via the corner assertion; not size-specific |
| archive base→this / this-only | base-then-this clean; this-only aborts, no files changed |

Nothing built, deployed, or run as a pod. On C1(a) or C1(b), this is ready to
archive and hand to the lead for the clear + o3 proof.

# Review: near-miss fixes (clear volume + remembered-area targeting) at 1ce27b6

Row: qitem-20261207175206-5244abd75a59503f (parent 95988be)
Rev reviewed: 1ce27b625ed587d4cd982701323564ce6e224018 (minecraft-wt-deepseek)
All runs on a scratch `git archive 1ce27b6`, PYTHONDONTWRITEBYTECODE=1,
`ulimit -v 4194304`, `nice -n 19`.

## Verdict: PASS with two spec fixes (neither is a code blocker)

The code does what the defect needed, verified through the real `_step` path.
Two documents disagree with that code and must be corrected before the change is
archived, because a shipped spec would otherwise promise behaviour that is not
built:

1. Proposal "What changes" line 51 says "arrival MUST mean the bot is inside the
   box". The spec delta (lines 59-61) says arrival is left to the mod's proximity
   signal and the inside-box veto is a follow-up. The delta is right; the proposal
   contradicts it. Delete the arrival clause from the proposal.
2. The delta titles the requirement "A Remembered Area Is Entered, Not Skirted"
   (ADDED). No such requirement exists in any delta or in the live spec. The
   nearest is the base change's `A Known Worked Area Is Reached, Not Clarified`
   (`openspec/changes/worked-area-memory/...:70`), still unarchived. An ADDED
   requirement that restates a pending one is how archiving ends up with two
   competing requirements. Make it MODIFIED of that name, or state in the delta
   that the base title is superseded and give the base delta the matching edit.
   This is the same sequencing trap as the previous review's B2, so it should be
   settled the same way and proven with scratch-copy archives.

Neither blocks the code. Both are spec-first edits (the change is not archived).
Once done, the change can be archived and the lead runs the pod proof.

## Scope decision (inside-box arrival veto deferred): honest

The builder narrowed the requirement from "bot inside the box on arrival" to
"the GOTO targets a point inside the box". I agree with the narrowing as
recorded in the spec delta. Reasons:

- The measured defect (`/tmp/rerun3` o3) was the target: (2,120,2), the high
  corner. Moving the target to the box centre at a standable height fixes what
  was measured, deterministically, and the end-to-end run below confirms it.
- The arrival test is the GOTO proximity signal for every order, not
  worked-area-specific. Gating it only for remembered areas would need a
  per-order rule on the GOAT path, which cannot be validated without a pod.
- The proposal, however, still claims the veto ships here. That is the false
  half of the narrowing, and it is the fix in item 1.

## What I verified

### Clear covers the volume (spec "A Clear Covers the Volume the Order Named")

- `test_clear_volume.py`: `Ran 8 tests ... OK`.
- End-to-end through `_step` (L3 `call_exec` stubbed to return the directive the
  planner is recorded to have emitted: `BUILD clear x0 y118 z0 size5 height5`,
  the `/tmp/rerun3` shape; dispatch captured): at 1ce27b6 the dispatched
  directive is `x=-2 y=116 z=-2 size=5 height=5 depth=5`, i.e. the order's true
  min corner. The criteria grounded from it are 125 cells spanning
  x[-2,2], y[116,120], z[-2,2].
- **The unit suite alone does not prove the wiring.** Removing the call-site line
  `directives = _apply_order_volume(directives, _order_volume_from_text(plan.task))`
  (plan_orchestrator.py:705) leaves `test_clear_volume.py` at `Ran 8 ... OK`,
  because every test calls `_apply_order_volume` directly. In the `_step`
  harness that same mutant dispatches `x=0 y=118 z=0` and grounds criteria
  y=118..122 — the original defect. So the feed-forward the spec's intro claims
  ("this requirement extends the guarantee") is real in the code but unpinned by
  the suite. Requested: an integration test that enters at `_step` (or that
  asserts the call site) — the same shape as "A predicate test does not cover
  its call site". Not a blocker; I ran the path and it works.

### Whole-volume completion (spec "A Clear Completes Only Over the Whole Volume")

- `test_one_air_block_cannot_finalize_the_clear` drives the real
  `criteria_eval._strategy_world_state` with `block_at` patched: centre air,
  one bottom cell `(-2,116,-2)` stone → not satisfied, and the named reason is
  that cell. This matches `_eval_clause`'s `block at (...) is got (wanted air)`
  format, which names both the count and the coordinate, so the "honest partial
  names how many remain and where the first one is" scenario is satisfied as
  implemented ("where" always; "how many" when it completes through the
  last-not-air block — the reason names the first failing cell, which at
  completion is the last remaining block).
- Reverting the clear branch to a single centre clause in a copy reddens it
  (`FAILED (failures=1)`).

### A size-named order does not get the same guarantee (scenario gap)

Scenario 1 of "A Clear Covers the Volume the Order Named" says "every way the
volume can be named", and the intro names "a 5x5x5 box". `_order_volume_from_text`
only matches explicit corners (`from (a) to (b)`, `_ORDER_CORNERS_RE`). A
size-named order yields the same centre-origin directive untouched. The text
that does cover it is the honest-partial paragraph in the same requirement ("reach
the volume by the bounds it can cover"), for extents above the mod's 32 cap.
Either narrow the scenario's GIVEN to the corner form, or add the size-named
case — it is untested either way.

### Remembered-area return (spec "A Remembered Area Is Entered, Not Skirted")

- `_record_worked_area` at 1ce27b6 records `box {x0,z0,x1,z1,y0,y1}` from the
  corrected min corner and keeps the centre `x+ (size-1)//2`, so for the order
  "from (-2,116,-2) to (2,120,2)" the stored point is (0,118,0) inside the box.
  Test `test_a_build_records_the_box_and_a_centre_inside_it` pins the box
  (`(-2,116,-2)`..`(2,120,2)`) and the centre (0,118,0), and names the old
  far-corner defect.
- Mutants: not recording `box` → `FAILED (errors=1)`; centre formula back to
  `+size-1` (far corner) → `FAILED (failures=4)`. `test_worked_area_memory.py`
  `Ran 38 ... OK` at the rev.
- The GOTO binds because the remembered area appears in `known_locations`
  (agent.py:1730-1732 renders `_recent_locations()`), unchanged from Row B,
  whose test still passes. The "GOTO to a point inside the box" claim reduces,
  correctly, to "the remembered point is inside the box" — which is what the
  code now stores and the test pins.

### Prompt hygiene (task 5.4) and pre-existing failures

`test_l3_script_path.py` at 1ce27b6: `Ran 74 ... FAILED (failures=2)`, the same
two `TestExactlyOneDriver` failures confirmed pre-existing at fbfdcb9 and
95988be. Nothing else reddens. The prompt-hygiene pins are in that file and are
not among the failures.

`openspec validate clear-volume-and-remembered-area-targeting --strict` passes
(rc=0).

## Tests and mutants run

| check | result |
|---|---|
| `test_clear_volume.py` at 1ce27b6 | Ran 8, OK |
| `_step` end-to-end, stubbed L3 (centre clear) | dispatches (-2,116,-2) size 5/5/5; 125 cells y 116..120 |
| `_step` mutant: snap call-site line removed | dispatches (0,118,0); criteria y 118..122 (tests still OK) |
| clear branch → one centre clause | test_clear_volume FAILED (1) |
| box not recorded | test_worked_area_memory FAILED (errors=1) |
| centre → far corner | test_worked_area_memory FAILED (4) |
| `test_worked_area_memory.py` | Ran 38, OK |
| `test_l3_script_path.py` | Ran 74, FAILED (2), both pre-existing |

No build, no deploy, no pods. On the two spec fixes above, this change is ready
to archive; the lead then builds and runs the clear + o3 proof.

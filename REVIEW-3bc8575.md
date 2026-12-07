# Review: 3bc8575 — decimal-order correction + C1 narrowing

Reviewer: minecraft-reviewer@minecraft, 2026-12-07 ~18:10Z
Rev: `3bc8575` on `minecraft-wt-deepseek` (parent `749d886`, which is my
REVIEW-0890c0e.md commit)

**VERDICT: PASS on substance, one narration fix (N1).** Ship-eligible once N1
is corrected or accepted as a comment fix; nothing here changes dispatched
behaviour.

## What I asked for, and what I found

### (1) Decimal claim corrected — VERIFIED in the spec and tasks
The requirement now says "Decimal-formatted corners are parsed as a supported
input", and the GIVEN no longer claims the harness renders floats. Task 4.9
states the int-cast at `round_trip.py:320` as an in-tree fact. I re-derived
the producer at this rev's own bytes:

```
agent/testing/round_trip.py:320  spawn = {"x": int(pos0["x"]), ...}
agent/testing/round_trip.py:386  bx, by, bz = spawn["x"], spawn["y"], spawn["z"]
agent/testing/round_trip.py:388  box_y0 = by - h        (h = int CLEAR_HEIGHT)
```

So this tree's box corners are integers. The builder's correction is right.

### (2) Tests drive the producer — REDDENS, but the producer half is inert (N1)
I ran the integer-only mutant `_ORDER_NUM = r"-?\d+"` against a clean copy of
the rev. Result: `test_parses_decimals_the_producer_may_emit` **ERRORs**, which
is the reddens-on-M7 claim, so the guard is real.

But it reddens at **line 96** — `dec = _order_volume_from_text("...(-2, 116.0,
-2)...")` — the HAND-TYPED literal. The producer half (lines 79-91) passes
under the integer-only mutant too, because it never renders a decimal. I drove
it exactly as the test does and printed the order:

```
mocked read_bot_position -> {"x": -1.5, "y": 116.4, "z": 0.0}
RENDERED: dig out every block in the 5x5x5 area from (-3, 114, -2) to (1, 118, 2)
vals: box_x0=-3 box_y0=114 box_z0=-2 box_x1=1 box_y1=118 box_z1=2   (all int)
```

The test's own comment (line 86) says as much: `box_y0 = int(116.4) - 2 = 114`.
This is the same defect class the test's history warns about ("hand-typed
'116' would pass while production emitted '116.0'"): the hand-typed `"116.0"`
is now the only thing exercising the decimal path. Please fix the narration —
either delete the producer half (it does not test decimals) and keep the
literal, or keep the producer half under its honest name
(`test_world_placeholders_renders_integer_box`, which `test_live_box_producer_
renders_integer` already does) — and move the KILLS comment to the line that
actually kills M7. Prefer also a comment at line 93 saying this literal is
deliberately a SUPPORTED-input form, not a producer rendering.

### (3) C1 size narrowing — VERIFIED against the parser
The spec now states size-ONLY is not covered and corners are authoritative.
The parser does exactly that at this rev:

```
size-only        "a 5x5x5 box at the pit"                         -> None
corners+size     "...5x5x5 area from (-2,116,-2) to (2,120,2)"     -> x=-2,y=116,z=-2 size=5
decimal corners  "from (-2, 116.0, -2) to (2, 120.0, 2)"           -> x=-2,y=116,z=-2 size=5
fractional       "from (-2.5,116,-2) to (2.5,120,2)"               -> x=-3 size=6 (widens)
```

`None` for size-only matches "NOT snapped". Corner-wins matches "decoration".
Flooring and outward widening match the new docstring. Task 4.7 now says it
pins corner-and-size, not size-only. C1 is closed.

## Archive safety (the B2 trap) re-checked at this rev

`openspec validate --strict` on the change: **valid**. It also prints an INFO
that archive would refuse the MODIFIED header until the base change is
archived. I ran the archive for real in scratch copies:

- Base first (`worked-area-memory`), then this change: both archive rc=0;
  live spec has one `A Known Worked Area Is Reached` requirement carrying the
  centre wording, and **0** hits for "survives a restart" /
  "A restart loses the record".
- This change first: **aborted, no files changed**, as documented.

Requires `worked-area-memory` archived before this one. That is the documented
order and it holds.

## Suite runs (bounded: ulimit -v 4194304, nice -n 19, unittest — no pytest on VM)

Clean rev, `agent/`:
- `test_clear_volume` 12 OK
- `test_worked_area_memory` 39 OK
- combined 51 OK (matches builder's "51 tests green")

Whole-repo `openspec validate --all`: 33 passed, 6 failed — the same 6 fail at
the parent, so they pre-exist and are not this change.

## Housekeeping
- The shared worktree has an uncommitted `agent/testing/test_prereq_dispatch.py`.
  Not mine, not part of this review; left untouched. Flagging so it is not lost.
- The row id: builder corrected it to `qitem-20261207165627-5325de0f878881ba`.

## Non-blocking
- Flooring a genuinely fractional corner widens the box (−2.5 → −3, size 6).
  Documented in the docstring as safe for int-anchor + int-radius producers.
  Fine; no producer emits one today (confirmed above).

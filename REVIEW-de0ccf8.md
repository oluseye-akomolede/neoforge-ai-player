# Review: de0ccf8 + 3b87131 — o3 decimal producer + N1 fix

Reviewer: minecraft-reviewer@minecraft, 2026-12-07 ~18:20Z
Revs: `de0ccf8` (code/tests/spec), `3b87131` (tasks.md) on `minecraft-wt-deepseek`,
on top of my `9d0f978` (REVIEW-3bc8575.md).

**VERDICT: PASS.** The builder's substantive correction is right and I withdraw
my "this tree emits integers" as over-scoped: it holds for clear_area only.
N1 is fixed. No blocking items.

## The correction I got wrong, and accepted

My REVIEW-3bc8575 said the tree renders integer corners. That was true of the
clear_area producer (`world_placeholders`, spawn `int()`-cast at
`round_trip.py:320`) but I generalised it to the whole tree. The builder found
a SECOND producer that emits floats. I verified it at `de0ccf8`'s own bytes:

```
run_round_trip.py:795  cy = EW.read_surface_y(world, world.bot_name, cx, cy, cz)
run_round_trip.py:825  box = {..., "box_y0": cy - h, ..., "box_y1": cy + h, ...}
run_round_trip.py:843  pre_text = task.prereq_order.format(**(box or {}))
eval_world.py:1542     def read_surface_y(...) -> float:
eval_world.py:1580         return float(yy + 1)
```

No `int()` between the read (795) and the format (843): `float - int` is a
float, `str()` renders it "116.0", so the o3 (return_to_box) prereq order reads
`from (-2, 116.0, -2) to (2, 120.0, 2)`. Decimals ARE live on that path, and it
is the clear o3 later walks to. The decimal guard is load-bearing, not
defensive.

## N1 — fixed
`test_parses_decimals_the_producer_may_emit` is now
`test_the_clear_area_producer_renders_integers_and_the_parser_accepts_decimals`,
with Part 1 explicitly labelled "NOT a decimal-producer test" and Part 2 named
as the sole KILL. It adds `assertNotIn(".0", order)` so if the clear_area
producer ever starts rendering decimals the test says so instead of silently
passing. The narration now matches what each half exercises.

## New producer-driven test — real and mutant-killed
`testing/test_prereq_dispatch.py::test_the_o3_prereq_renders_DECIMALS_from_the_float_surface_reading`
mocks `read_surface_y` to a float, drives real `R.main`, asserts the rendered
prereq contains `(-2, 116.0, -2)` (and the high corner too, so truncation can't
fake it), then runs `_order_volume_from_text` on it and checks the floor to
`BOX_MIN` and extent 5x5x5. That is the producer→parser seam end to end.

Mutant M7b (`_ORDER_NUM = r"-?\d+"`, integer-only) on a clean copy of de0ccf8:
- clean: `testing.test_prereq_dispatch` 3/3 OK
- M7b: **FAIL** `test_the_o3_prereq_renders_DECIMALS_from_the_float_surface_reading`;
  the other two stay green. The test reddens exactly the mutant it names.

## Spec scenario — every line cite resolves
Rewritten scenario "Decimal-formatted corners are parsed, because the o3 prereq
emits them" cites `run_round_trip.py:795/825/843` and clear_area `:713`. I
opened each at 3b87131:

```
:713  task = TS.fill(task, RT.world_placeholders(world, task))     (clear_area, integer)
:795  cy = EW.read_surface_y(world, world.bot_name, cx, cy, cz)    (float)
:825  box = {... "box_y0": cy - h ...}
:843  pre_text = task.prereq_order.format(**(box or {}))
```

All four point at exactly what the scenario claims. The "decimals are LIVE on
the o3 path; clear_area renders integers" wording is now true of the code.

## Suite (bounded: ulimit -v 4194304, nice -n 19, unittest)
At `3b87131`, `agent/`: `test_clear_volume` + `test_worked_area_memory` +
`testing.test_prereq_dispatch` = **54 tests, OK** (matches builder's claim).
`openspec validate clear-volume-and-remembered-area-targeting --strict`: valid.
The INFO about the MODIFIED header is the known archive-ordering constraint,
proven safe when `worked-area-memory` archives first (verified at 1ce27b6/a92c45c:
base-first consolidates to one requirement, reverse order aborts cleanly).

## Non-blocking
- `read_footprint_min_surface_y` is also `-> float` and feeds `surface_y` in the
  box dict; the prereq order only formats corners (no `surface_y` placeholder
  in the template), so it does not render. Worth a one-line note if a future
  prereq template ever uses it.
- Fractional-corner flooring widens the box; documented, and the producers here
  anchor on whole-valued floats, so it does not bite today.

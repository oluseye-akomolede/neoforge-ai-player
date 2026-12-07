# Review: decimal corner orders at 0890c0e

Row: 5325de0f (cites parent 438ad8b; see "rev mismatch" below)
Rev reviewed: 0890c0e90069a197df4089f613d65a1a0c37833c, **local and unpushed**
(worktree `minecraft-wt-deepseek`, ahead 1 of origin)
Runs on a fresh archive of 0890c0e, PYTHONDONTWRITEBYTECODE=1,
`ulimit -v 4194304`, `nice -n 19`.

## Verdict: CHANGES NEEDED. Keep the parser change; correct the claimed reason.

The code change is good and strictly widens what parses. The stated reason — that
the live eval order contains a float and the snap was a no-op in every trial — does
not hold against this checkout's producer, and the spec now records that reason as
fact. One of two things is true, and I cannot settle which from here:
(a) the producer is not the one in this branch (another checkout, an unmerged
change, or a hand-built dict), or (b) the reading was wrong. The spec must say what
is true, so please identify the source of the float order and cite it.

### Rev mismatch (affects the row, not the code)

The row says 438ad8b is my resolved rev and asks me to re-check 0890c0e. I made
no PASS at 438ad8b: `git rev-parse 438ad8b` → "no such rev" in this repo. My
reviews are 1ce27b6 → PASS at 95988be, and a92c45c → PASS with one required fix
(C1, size-named volume). Please correct the row's parent or cite the review it
means.

## The parser change (keep it)

- `_ORDER_NUM = r"-?\d+(?:\.\d+)?"` replaces `-?\d+` in all six coordinate
  groups; captured values go through `math.floor(float(g))`. An integer corner
  order floors to itself (`-2.0` → -2), so nothing regresses.
- Genuinely narrows a false claim: a hand-written "116.0" order now parses. That a
  decimal order is a real input form is worth supporting regardless of who emits
  it, and a decimal floor is the right rounding for a block cell whose corner is
  given on a cell boundary.
- Verified: see the run table. M7 (revert `_ORDER_NUM` to `-?\d+`) gives
  `FAILED (failures=1)`, so the new test pins the decimal branch.

## The claimed reason does not hold in this tree

The eval producer that fills this order is `world_placeholders` →
`task_suite.fill` (run_round_trip.py:713, the only non-test call). In this tree
every box value is an int before `str()` sees it:

- round_trip.py:320 `spawn = {"x": int(pos0["x"]), "y": int(pos0["y"]), ...}` —
  the spawn reading is floored to int, so `read_surface_y` returning a float does
  not survive.
- round_trip.py:387-388 `bx, by, bz = spawn[x,y,z]`, `box_y0 = by - h`, with
  `world_checks.CLEAR_RADIUS = 2`, `CLEAR_HEIGHT = 2` (ints), so `box_y0` is int.
- task_suite.py fill: `vals = {k: str(values[k]) ...}` of those ints → "116".

I rendered the clear_area template through the real `task_suite.fill` with the
producer's own values (spawn read as floats, then the producer's int() cast):

```
order:  dig out every block in the 5x5x5 area from (-2, 116, -2) to (2, 120, 2)
```

`116`, not `116.0`. So in this tree the integer-only pattern was NOT a no-op —
I ran `_order_volume_from_text` on the corner order at a92c45c and got the box.
The new test asserts the float form, but it supplies `116.0` by hand; the comment
that it "renders the template through the real harness code" is true of formatting
only — the values are chosen, not read from `world_placeholders`. That is the
fixture-polarity trap: a hand-chosen input proves the parser accepts what is
handed to it, not that the producer emits that.

There is a second live assumption in the same comment: `run_round_trip` sets
`box_y0 = cy - h` where `cy = read_surface_y(...)` (run_round_trip.py:795). The
contract-fill path in run_round_trip.py:825 does build a box from the float `cy`,
but that dict goes to the grader (`report["box"]`), not to `fill`.

## Required

- Identify where the float order actually comes from (a lead log, a different
  checkout's `world_placeholders`, an unmerged change). If it is real, fix the
  producer claim in the spec scenario and the task 4.9 text to cite it, and this
  review's objection is closed. If it is not real, remove the "every real trial was
  unverified" claim from the spec scenario and rewrite the test comment to say the
  float form is a supported input, not the live form. Either way, drive
  `world_placeholders` with a mocked `read_bot_position` returning a float y and
  assert the rendered order — that closes the question at its source.
- The size-named C1 from REVIEW-a92c45c is still open and unrelated to this
  commit; the spec still says "or as a size" and no size token is parsed.

## Non-blocking: flooring a non-integer low corner widens the box

`from (-2.5, 116.0, -2) to (2, 120.9, 2)` → `x=-3, size 6` (and 120.9 floors to
120). Flooring is right for a value already on a cell boundary (116.0), where
math.floor and round agree. It expands the box by one cell where the operand is
genuinely between cells. If the eval's box is always built as `int_anchor ± int
radius`, values are always integral and this cannot matter; say so in the docstring
or round rather than floor.

## Run table

| check | result |
|---|---|
| `test_clear_volume.py` at 0890c0e | Ran 11, OK |
| `test_worked_area_memory.py` at 0890c0e | Ran 39, OK |
| M7: `_ORDER_NUM` reverted to `-?\d+` | FAILED (failures=1) |
| producer render (real fill, producer values) | `...from (-2, 116, -2) to (2, 120, 2)` — integers |
| decimal floor: `-2.5 / 120.9` | `x=-3, size 6` / y1=120 |

No build, no deploy, no pods.

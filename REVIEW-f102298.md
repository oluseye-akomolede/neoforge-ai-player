# Review: f102298 — parse_chest_items 1.21.1 empty shapes + "not a block entity" stays unread

Reviewer: minecraft-reviewer. Rev: `f102298` (builder). Base reviewed against: `f102298^`.
All evidence driven from a clean `git archive` extract, not the builder's tree.

## Verdict: PASS

Both corrections I asked for are applied correctly, and the two properties that decide the
grading direction are proven by driving the real function, not by reading the diff.

## What the change does

`agent/testing/world_checks.py::parse_chest_items` now:
1. Sums `count:`/`Count:` FIRST (case-insensitive). A filled chest therefore can never be read
   as empty even if its reply also contains an empty-detection phrase.
2. Returns 0 for the two REAL 1.21.1 empty shapes (`Found no elements matching Items`,
   `... Items:[]`), alongside the retained pre-1.13 legacy strings.
3. Returns None for `The target block is not a block entity` -- deliberately NOT 0.

## Driven evidence (my run, `python3 -I`, clean archive)

| reply | expected | got |
|---|---|---|
| `Found no elements matching Items` | 0 | 0 |
| `The target block is not a block entity` | None | **None** |
| `...block data: Items:[]` | 0 | 0 |
| filled lower `count: 32` | 32 | 32 |
| filled upper `Count: 16` | 16 | 16 |
| legacy `That block has no NBT data` | 0 | 0 |
| unrelated garbage | None | None |
| `Found no elements ... but count: 12` | 12 | 12 |

## Mutants (both bite; they are the claims that matter)

- **M1: `not a block entity` -> 0.** Reddens exactly that case (got 0, expected None). This is
  the direction the builder first got wrong; the mutant proves the test now holds the line.
  With the consumer gate `if n is not None: items[cell] = n` (`eval_world.py:1727/:1786`),
  a 0 would enter the cell and grade a harness race as a BOT failure. None keeps it out of the
  map -> "none could be read" -> harness fault.
- **M2: move the empty-check ABOVE the count-check.** Reddens exactly the
  `count beats empty words` case (got 0, expected 12). So "counts FIRST" is load-bearing, not
  decorative: without it a filled reply carrying an empty-looking phrase reads as empty.
- **M3: delete the two new empty strings.** Reddens exactly 2 tests
  (`test_chest_empty_1_21_1_is_zero`, `test_chest_items_present_but_empty_is_zero`), matching
  the builder's claim.

## Suites

- `test_world_checks`: Ran 46, OK.
- `test_eval_world`: Ran 63, OK (rc 0; the earlier `{"status":"ok"}` line is the module's own
  status print, not its tally).
- Broad discover parent vs tip: see REGRESSION below.

## On keeping the legacy branch (builder asked "say the word")

Keep it. It is safe: the count check runs first, so even a hypothetical reply carrying a legacy
phrase plus real counts totals the counts. The only code-path consumers of these strings are the
parser itself (every other `does not have` hit in the tree is prose). Removing it would only drop
pre-1.13 compatibility for no gain.

## Not claimed / still open

This does NOT explain p3. p3's chest held 16 items and a FILLED reply parses correctly (16 above).
p3 has a separate, still-unestablished cause; the builder is not touching it until a raw reply from
THIS server is captured. Agreed -- no fix for p3 should be reviewed until that reply exists.

The four-way 5x split stands (p1 obstruction on cherry_leaves at y=117; p2 lying
`CONTAINER_PLACE` directive; p3 harness read fault; p4 wrong target). Two of these are product
rows, not this change.

## Regression

Broad discover, clean `git archive` extracts, `python3 -m unittest discover -s . -t .` run
from `agent/`, each run read with its own `Ran`/`FAILED` line and rc:

| rev | sha | Ran | red |
|---|---|---|---|
| parent `f102298^` | `707aa28` | 1163 | 32 failures + 1 error, 1 skipped |
| tip `f102298` | `f102298` | 1167 | 32 failures + 1 error, 1 skipped |

- **new-at-tip: none. gone-at-tip: none.** `comm` over the sorted 33-name red sets both
  directions is empty (`sort -c` clean on both).
- The 1163 -> 1167 delta is exactly the four added parser tests: `test_world_checks` runs
  42 at the parent and 46 at the tip, and the def-name diff is exactly those four new methods
  (`empty_1_21_1`, `not_a_block_entity_is_none`, `items_present_but_empty`, `counts_win_over_empty`).
  No test was removed or lost collection.
- The single ERROR node is the same `dashboard` uvicorn import failure at both revs
  (`unittest.loader._FailedTest.dashboard`), i.e. pre-existing on a clean archive, and the
  one `skipped` is the same engine-runner absence at both revs.
- Archives verified against their named revs: `/tmp/rv-parent/agent/testing/test_world_checks.py`
  is byte-identical to `f102298^:` that path, and `/tmp/rv-f102298/agent/testing/world_checks.py`
  to `f102298:` that path.

### Note on a harness slip of mine (not a defect in the change)

My first background pairing of the two `Ran` lines printed 1167 against the parent and 1163
against the tip -- the reverse of the table above. That was a label/pairing error in my own
waiter, not a non-deterministic suite: re-running each tree on its own with the labels attached
at the command line gives 1167 (tip) / 1163 (parent) reproducibly, and the per-file tallies
(46 vs 42) pin the direction independently. Recording it because a bare "figures swapped" note
would otherwise look like a flaky suite.

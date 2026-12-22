# Review — world-query-coarse-to-fine code re-review (3.1–3.5) at 4735c83

Verdict: **PASS** (the three blockers from 070ad57, review e057df8, are closed).

Rev: `4735c83` — "world_query: fix reviewer B1-B3 on 3.1-3.5 (ghost load)".
Range: `070ad57..4735c83`, 5 files (+256/-20): CoarseCube, GhostSource,
WorldQueryService, WorldQueryStore, WorldQueryGhostLoadTest. No openspec delta —
the delta reviewed at 081c426 is unchanged since.

## Blockers closed

### B1 — column index convention, ci = colZ*4 + colX
- `WorldQueryService.feedUnloadedColumn` (new, at the rev line 343) now calls
  `cube.markUnknownColumn(row * CoarseCube.COLUMNS + col, ...)`.
- `WorldQueryStore.holdsLanded` (line 436) now checks
  `cube.columnUnknown(row * 4 + col)` with the same comment.
- `CoarseCube` is internally z-major throughout (`feedSection` line 102,
  `feedGhostSection` line 124, `markUnknownColumn`/`columnUnknown` doc lines
  139/208), so all three agree on `ci = colZ*4 + colX` (i.e. row*4 + col).
  Grep for other conventions in the package: only these three hits.

Pinned at a non-zero column (col=1, row=0 → ci=1, not 4):
- `the_production_decision_path_requests_ghost_and_marks_unknown_at_a_nonzero_column`
  asserts `columnUnknown(1)` true and `columnUnknown(4)` false through the real
  `feedUnloadedColumn`, then that the landed READY column clears through the
  ghost feed and `pendingCount` returns to 0.
- `a_landed_read_for_a_nonzero_column_requeues_the_cube_that_holds_it` drives the
  store's `requeueUnknownCubes` over a landed chunk (1,0) and asserts the cube
  is re-queued (`queueDepth()==1`).

Mutation-checked at the rev:
- M1 `feedUnloadedColumn` col*4+row instead of row*4+col → the production-decision
  test FAILS (GHOST suite red).
- M2 `holdsLanded` col*4+row → the landed-read requeue test FAILS (GHOST suite red).

### B2 — no test drove the real ghost decision code
- New `WorldQueryService.ColumnSource` interface: only `chunkNow(int,int)` and
  `minSection()` — an already-loaded view with no loading getter;
  `ColumnSource.of(ServerLevel)` is the production wiring.
- `stepperFor(ServerLevel, ColumnStore)` now delegates to
  `stepperFor(ColumnSource, ColumnStore)`, and the `feedOneSection` / plain
  overloads gained `ColumnSource` forms; the `ServerLevel` forms are thin
  `ColumnSource.of(level)` delegations.
- `feedUnloadedColumn` is the real ghost decision extracted from `feedOneSection`
  (PENDING → `request`, READY → `feedGhostColumn`, unknown → `markUnknownColumn`).
- `the_real_ghost_stepper_builds_a_cube_from_its_saved_data_and_never_loads_a_chunk`
  drives the REAL `stepperFor(ColumnSource, ...)`: 16 `chunkNow` calls (one per
  column, all inside its own 4×4), 16 saved reads requested once each, the
  saved column (1,0) lands and becomes one ghost bit at its right coarse cell
  (`hasBit(0, cell)`), the 15 never-generated columns stay unknown
  (`unknownCount()==15`), `loadedColumns()==0`, and a ghost bit alone is not a
  hit (`CoarseQuery.run` with `fineAt → null` → `hits()==0`).
- `FakeLevel` (the dead helper) is removed; no leftover refs.

### B3 — pendingCount leak on a throwing reader
- `GhostSource.ColumnStore.request`: the `catch (RuntimeException ex)` now calls
  `land(k, col, Optional.empty(), ex, t)` instead of returning early.
- `land(...)`: both the failed branch (err != null / parse error) and the success
  branch `decrementAndGet()`; failed columns stay `PENDING` (unknown, never
  created) and are not added to `landed`; the `requested` flag stays set so
  there is no retry.
- `pendingCount` is now an `AtomicInteger` (increment on the server thread,
  decrement on the worker thread / in the catch path on the server thread).
- `a_throwing_saved_reader_does_not_leak_the_pending_count` pins it: request over
  a throwing reader → `pendingCount()==0`, state `PENDING`.
- Mutation-checked at the rev: M3 revert the catch to early return → that test
  FAILS (GHOST suite red).

## Tests at 4735c83 (clean tree, restored after each mutant)

`./gradlew :test --tests 'com.sigmastrain.aiplayermod.worldquery.*'` — BUILD
SUCCESSFUL: Core 37, Cost 14, GhostLoad 12 (was 8, +4), IndexConcurrency 3, all
0 failures / 0 errors.
`--tests 'com.sigmastrain.aiplayermod.api.*'` and
`brain.behavior.WideSearch*`: Route 8, WideSearch 11, plus the other api tests
(4+9+7+9+5+5+25) — all green.
`brain.behavior.WorldQueryCallerTest`: 11, green.
Builder's tally 85 (Core 37, Cost 14, GhostLoad 12, IndexConcurrency 3, Caller
11, Route 8) confirmed; WideSearch 11 is extra.

`openspec validate world-query-coarse-to-fine --strict` → valid (change).
`openspec validate --all --strict` → 38 passed, 7 failed (45 items) — the
baseline.

## Non-blocking notes
- The 4-arg `feedOneSection(ServerLevel, cube, index, colStore)` and the 4-arg
  `stepperFor(ServerLevel, ...)` are still, by construction, only exercised
  through their `ColumnSource` delegates (no real ServerLevel in unit tests);
  the seam is the intended test surface and both delegates are one-line
  `ColumnSource.of(level)` calls.
- `CoarseCube.unknownCount()` is test-only (not called from main sources).
- A failed read (PENDING) or never-generated (ABSENT) column keeps the cube
  pending forever and is never retried — this is the authored rule ("never
  created", requested flag stays set), unchanged from 070ad57.

# Code re-review — world-query-coarse-to-fine 3.1–3.5 at 070ad57

Row: qitem-20261222140253-ee1bde3aa3130179
Range: f129718..070ad57 (ghost-load 3.2 code + tasks tick; 3.1/3.3/3.4 were already in at f129718/2d5ade0)
Verdict: **CHANGES NEEDED**

## Blockers

### B1 — Column index convention mismatch between CoarseCube and the service/store

`CoarseCube` indexes its 16 columns as `ci = colZ * 4 + colX` (documented at
`CoarseCube.java:139` "by `ci = colZ * 4 + colX`", used by `feedSection`
`:102` and `feedGhostSection` `:124`). The service and the store pass
`colX * 4 + colZ`:

- `WorldQueryService.java:294` — `col = index >> 2` (X), `row = index & 3` (Z),
  then `cube.markUnknownColumn(col * COLUMNS + row, ...)` = `colX*4 + colZ`.
- `WorldQueryStore.java:436` (`holdsLanded`) — `cube.columnUnknown(col * 4 + row)`
  with the same `colX*4 + colZ`.

For any column with `colX != colZ` the two conventions pick different slots:
`markUnknownColumn` sets the bit at `colX*4+colZ` while
`feedGhostSection`'s slot for the same column is `colZ*4+colX`. So after the
saved read lands for a ghost column, `feedGhostSection` clears
`unknownColumn[colZ*4+colX]` (a different column) and leaves the
service's slot set — the cube can stay pending with the unknown bit still
set, and `holdsLanded` matches the wrong slot.

Proved with a probe against the production `CoarseCube` + the service's
`markUnknown` convention, column (1,0), index 4:

```
PROBE ciService=4 ownCi=1 columnUnknown(ownCi)=false
PROBE columnUnknown(holdsLanded idx)=true
```

Every existing test passes `ci = 0` (column 0,0), where x and z-major agree,
so the mismatch is invisible to the suite. Fix: pick one convention (the
class's own is `colZ*4+colX`) in `WorldQueryService:294` and
`WorldQueryStore:436` (`row * COLUMNS + col`), and add a nonzero-column test.

### B2 — No test drives the real ghost decision code

`WorldQueryService.stepperFor(ServerLevel, GhostSource.ColumnStore)` and
`feedOneSection(ServerLevel, CoarseCube, int, ColumnStore)` have **zero**
callers in `src/test` (grep at the rev: none). Every test in
`WorldQueryGhostLoadTest` hand-rolls its own stepper that re-implements the
ghost decision (lines ~107 `land`, 185, 212, 297), and `FakeLevel` in the
test is never constructed (it is an unused helper carrying
`getChunkNowCalls`/`fineReads`).

Task 3.5 / requirement line 175–178 ("the world query MUST NOT load, tick or
generate a chunk") is the seam under review, and the one test that claims to
prove it (`the_cube_holding_an_unknown_column_stays_pending_but_never_loads_a_chunk`,
`:297`) drives its own stepper, not `stepperFor`. This is the rule "a
predicate/stepper test does not cover its call site". Fix: one test that calls
the real `stepperFor(level, columnStore)` (or `feedOneSection(level, cube,
index, store)`) with a fake level and a real `GhostSource.ColumnStore`, plus a
nonzero column.

### B3 — `pendingCount` leaks on a throwing reader

`GhostSource.ColumnStore.request` increments `pendingCount++` before
`reader.read(...)` (`GhostSource.java:131`), and on `catch (RuntimeException)`
returns without `land(...)` (`:135-138`), so the count never decrements.
`null` future lands ABSENT and does decrement (probe: 0). The count is the
observable `unknown_columns` in the index status map
(`WorldQueryService.java:642`), and it is permanently inflated after any
reader exception.

Probe at the rev:

```
PROBE pendingCount after null-future read=0
PROBE pendingCount after throwing read=1
```

Also `pendingCount` is a plain `int` incremented on the server thread and
decremented on the worker thread — not atomic. Fix: decrement (or land) in
the catch, and make the counter atomic or confined to one thread.

## Non-blocking

- `WorldQueryGhostLoadTest:265` (`a_ghost_hit_is_only_a_hint…`) asserts the
  unloaded-confirmation case only; the comment promises a loaded-column
  confirmation case that is not asserted.
- `FakeLevel` (`getChunkNowCalls`, `fineReads`) is dead test scaffolding —
  either drive it from a real-path test or remove it.
- `ColumnStore.pendingCount` increments on the server thread while `land`
  runs on the worker; the drain of `landed` is the intended handoff, but a
  probe run could see the count torn.

## What I checked

- `./gradlew :test --tests 'worldquery.*'` at the rev (detached `/tmp/rev-070ad57`):
  **Core 37, Cost 14, Ghost 8, IndexConcurrency 3 — all green, rc 0**.
  Probe (3 tests) green; the probe's `system-out` is quoted above.
- `openspec validate world-query-coarse-to-fine --strict` rc 0;
  `openspec validate --all --strict` 38/7 of 45 (same baseline).
- Ghost parser (`saved_section_block_states_parse_like_the_section_feed`,
  `single_entry_palette_without_data_is_all_that_entry`) matches the section
  feed; `parseBlockStates` padding is sound.
- `stepperFor`/`feedOneSection` production logic (modulo B1): PENDING →
  `request`; ABSENT → `markUnknownColumn`; READY → `feedGhostSection`, then
  hit only via `fineAt` (live) — the "hint, confirmed by a loaded read"
  clause holds.
- Requirement/scenario text (`spec.md:175-235`) matches the design.

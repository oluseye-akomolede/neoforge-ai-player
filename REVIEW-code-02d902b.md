# Review — world-query-coarse-to-fine code re-review at 02d902b (requeue-shape + restart-hook tests)

Verdict: **PASS** — both blockers from 1291f20 are closed, and both closures are
mutation-killed by named tests.

Range: `git diff 1291f20..02d902b` — 2 files (+138/-1): `WorldQueryStore.java`
(`holdsLandedCalls` seam + `holdsLanded` made an instance method), and
`WorldQueryGhostLoadTest.java` (3 new tests).

## Blocker 1 — requeue-cost pin: CLOSED

- The new test `a_landed_read_examines_only_its_own_cube_columns_not_every_settled_cube`
  (`WorldQueryGhostLoadTest.java:745`) builds eight settled cubes at different chunk
  columns, lands one saved read (chunk `(0,0)`), calls `requeueUnknownCubes`, and asserts
  `holdsLandedCalls() <= 6` (`:803`). On the landed-keyed loop `holdsLanded` is called
  only for `(ccx,cy,ccz)` keys that exist in `built` (here one: cube `(0,1,0)`, cy=1)
  → 1 call; on the old `built.entrySet()` loop it is called for every built cube with an
  unknown column → 8 calls.
- **Mutant 1 — the true old shape (built loop, `holdsLanded` KEPT).** Applied to
  `/tmp/rev-02d902b` by exact replacement of the landed-key loop with the 4735c83
  `built.entrySet()` body (keeping the `holdsLanded` guard). `:compileJava` ran, `:test`
  ran over `worldquery.*` + `WorldQueryCallerTest`:
  **1 failed of 90** — `a_landed_read_examines_only_its_own_cube_columns_not_every_settled_cube`
  at `WorldQueryGhostLoadTest.java:803` (the assertion message: "holdsLanded examined 8
  cubes for one landed column …"); BUILD FAILED, EXIT=1 (`m1.txt`). **Killed.**
  The 1291f20 blocker (that exact shape surviving all 88 tests) is closed.
- The test's earlier behavioural assertion stays in place at `:740-742` (`queueDepth()==1`).
- A residual limit, non-blocking: the seam counts `holdsLanded` calls, so a built-scan
  that pre-filters by a cheap check before calling `holdsLanded` would pass this bound —
  not the O(built×landed) shape, and not a shape the old code had.

## Blocker 2 — restart-hook call site: CLOSED

- The new store-driven test
  `a_landed_read_restarting_an_in_progress_cube_calls_the_stepper_restart_hook`
  (`:839`) builds a cube cut off mid-build (`tickBuildNanos` → `step` returns false, one
  unknown column), lands that column's saved read, calls
  `store.requeueUnknownCubes(drain)`, and asserts the store's instrumented stepper
  recorded one `restart(...)` (`:892`). It does not call `step.restart` itself — the
  store's call site is what is measured.
- **Mutant 2 — delete `if (stepper != null) stepper.restart(old);` in
  `requeueUnknownCubes`.** **1 failed of 90** —
  `a_landed_read_restarting_an_in_progress_cube_calls_the_stepper_restart_hook` at
  `WorldQueryGhostLoadTest.java:892` (`expected: <1> but was: <0>`, `m2.txt`), BUILD
  FAILED, EXIT=1. **Killed.** (The mutant that survived 1291f20 now dies.)
- The store-driven test uses a real `GhostSource.ColumnStore` through `TestSource` and a
  real `requeueUnknownCubes`, so it pins the load-bearing call path.

## Builder asks

- **`holdsLandedCalls()`, test-only, reset per requeue call.** Confirmed: `holdsLandedCalls`
  (`WorldQueryStore.java:312`) is read only by the one test (`grep` at the rev: no
  src/main reader); it is reset at `:436`, i.e. on every call that reaches the landed
  array. Note one nuance: the reset is *after* the `landed == null || landed.length == 0`
  early return (`:434-435`), so a subsequent call with no landed entries leaves the
  previous count visible. Harmless for the test (one requeue call), worth a one-line
  comment if kept. `holdsLanded` was made an instance method (`:470`) only to count —
  behaviour unchanged; it is called from the landed loop and the in-progress branch (server
  thread only).
- **Restart-hook test really drives the store's path (not `step.restart` itself).** Yes:
  the test's stepper implements `ResumableBuilder.restart` to record and never calls
  `step.restart`; the recorded call comes from `requeueUnknownCubes`'s in-progress branch
  (`WorldQueryStore.java:455-457`). Mutant 2 reddens exactly this test.
- **O(landed) loop unchanged from 1291f20.** Confirmed by the diff: the landed-key loop
  (`:442-451`) is byte-identical apart from the `holdsLanded` call now going through the
  instance method; the only production change is the counter seam. The store's
  in-progress branch is unchanged apart from the counter.

## Closed / verified at 02d902b

- `openspec validate world-query-coarse-to-fine --strict` — valid, rc=0;
  `--all --strict` — 38 passed, 7 failed of 45 (baseline).
- Clean tally at the rev (fresh `:test`, not cached):
  **WorldQueryCoreTest 37, WorldQueryCostTest 18, WorldQueryGhostLoadTest 21,
  WorldQueryIndexConcurrencyTest 3, HttpApiServerWorldQueryRouteTest 8,
  WideSearchRadiusTest 11, WorldQueryCallerTest 11 = 109 tests, 0 failures, 0 errors**
  (matches the builder's 109; the 1291f20 "Core 39" slip is gone — Core is 37 here).
  - worldquery + caller run: 90 tests, 0 failures (GhostLoad 21, Core 37, Cost 18,
    IndexConcurrency 3, Caller 11).
  - Route + WideSearch run: 8 + 11 = 19 tests, 0 failures.
- Tree at `/tmp/rev-02d902b` restored clean at `02d902b` after each mutant (md5s back to
  the rev's: `WorldQueryStore.java` `aed11036…`, `WorldQueryGhostLoadTest.java`
  `36f9ced7…`).
- No spec/spec-delta files changed in `1291f20..02d902b`.

## Mutants run (same detached tree, restored after each)

| # | mutation | result |
|---|---|---|
| 1 | `requeueUnknownCubes` landed loop → old `built.entrySet()` loop, `holdsLanded` kept | **Killed**: `a_landed_read_examines_only_its_own_cube_columns_not_every_settled_cube` fails at `:803`; 1 of 90; BUILD FAILED, EXIT=1 |
| 2 | delete `if (stepper != null) stepper.restart(old);` in `requeueUnknownCubes` | **Killed**: `a_landed_read_restarting_an_in_progress_cube_calls_the_stepper_restart_hook` fails at `:892`; 1 of 90; BUILD FAILED, EXIT=1 |

Logs: `/tmp/rev-02d902b-mut/m1.txt`, `/tmp/rev-02d902b-mut/m2.txt`,
`/tmp/rev-02d902b-test.txt`, `/tmp/rev-02d902b-test2.txt`, `/tmp/rev-02d902b-test3.txt`.

## Non-blocking notes

- `holdsLandedCalls()` reset sits after the empty-`landed` early return (`:434-436`), so a
  no-landed call shows the previous count; a comment on the getter or moving the reset
  above the early return would make the seam honest.
- `holdsLandedCalls` is a plain `int` — safe only because `requeueUnknownCubes` runs on
  the server thread (`tickUnguarded`); fine as is.
- The count test would also pass against a built-scan that pre-filters before calling
  `holdsLanded` (counts only the calls); not the old shape, none in the tree.
- The direct restart test from 1291f20 (`an_in_progress_cube_restarted_by_a_landed_read_starts_from_column_zero`)
  remains and is unchanged; it restarts the same instance — fine as a cursor-unit test now
  that the store-driven test pins the call site.
- `WorldQueryService.tick(MinecraftServer)` guard still untested (carried over from
  6f46046); unchanged, not part of this round.

Co-Authored-By: Claude Code <noreply@anthropic.com>

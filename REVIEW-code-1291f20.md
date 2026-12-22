# Review — world-query-coarse-to-fine code re-review at 1291f20 (requeue-cost pin, restart cursor, dead openUnknown)

Verdict: **CHANGES NEEDED** — the 6f46046 blocker is **not** closed. The new "pin" test
kills a behavioural mutant (the landed loop without its `holdsLanded` guard) but not the
cost regression it names: the old O(built x landed) loop — iterate every built cube, keep
`holdsLanded` — leaves all 88 worldquery + caller tests green. The restart-cursor fix's
store call site is also unpinned (mutant survives), and the new restart test restarts the
same cube instance, a path production never takes.

Range: `git diff 6f46046..1291f20` — 5 files (+148/-62): `CoarseCube.java`,
`WorldQueryService.java`, `WorldQueryStore.java`, `WorldQueryCoreTest.java`,
`WorldQueryGhostLoadTest.java`.

## Blocker — the requeue-cost fix is still unpinned (same B1 as 7584d46)

- `WorldQueryStore.requeueUnknownCubes` at 1291f20 is unchanged from 6f46046 (the
  builder says so; true): the landed-key loop (lines 427-438) is O(landed x 6).
- What the old cost shape was, at `4735c83` (shown by `git diff 4735c83 6f46046`):

      for (Map.Entry<Key, Entry> en : built.entrySet()) {
          Key k = en.getKey(); Entry e = en.getValue();
          if (!e.cube.hasUnknownColumns() && !e.staleUnknown) continue;
          if (e.staleUnknown) continue;
          if (!holdsLanded(k, e.cube, landed)) continue;   // guard KEPT
          e.staleUnknown = true; queue(k, e.targets); changed = true;
      }

- **Mutant C-real (the true old shape: built loop, `holdsLanded` kept).** Applied to a
  detached tree at 1291f20 by exact string replacement; `:compileJava` + `:test` ran;
  tree restored md5-checked (`d22523df…` WorldQueryStore.java, `d6aab765…`
  WorldQueryService.java).
  - `WorldQueryGhostLoadTest` 19/19 green on the old loop alone
    (`/tmp/rev-1291f20-mut/mut-real.txt`, BUILD SUCCESSFUL, 11s).
  - Full package + caller: `worldquery.*` + `WorldQueryCallerTest` — **88 tests,
    0 failures** (Core 37, Cost 18, GhostLoad 19, IndexConcurrency 3, Caller 11;
    `mut-real-all.txt`, BUILD SUCCESSFUL 3m48s, EXIT=0).
  - Why: the new test `a_landing_read_requeues_only_cubes_that_hold_that_column_not_every_built_cube`
    asserts `queueDepth()==1` after a landed read for chunk (1,0) with two built cubes.
    On the old loop, cube B `(64,1,0)` has an unknown column but `holdsLanded` is false
    for chunk (1,0) → `continue` → not queued. Same observable: `queueDepth()==1`,
    `src.reads==1`. The loop's cost (scan every built cube x every landed column) is
    the only thing that changed; nothing measures it.
- **The builder's "Mutant C" is a different mutant.** Their row says: "revert
  requeueUnknownCubes to the O(built x landed) loop that re-queues every built cube
  with unknown columns, *i.e. without checking holdsLanded* → the new test fails:
  expected 1 queued, got 2." That mutant removes the `holdsLanded` guard as well, so it
  is a *behavioural* mutant (queues the wrong cube), not the old code. I reproduced it
  (old built loop, guard removed): the new test FAILS (`mut-B.txt`, BUILD FAILED, 1
  failed, 19 tests). So the test pins "does not queue a cube that does not hold the
  landed column" — a property the old code already had — and pins nothing about the
  per-tick cost.
  The new test's own comment ("A loop over every built cube that re-queues on a
  wrongly-matched column turns this red") describes the behavioural mutation, not the
  cost shape.
- Also checked: no other test in `WorldQueryCostTest` (grep: no `requeue` / `drainLanded`
  / cost assertions there) or elsewhere touches the requeue loop's cost.
- Ask, as before: a test that reddens when the loop is reverted to the built-iterating
  shape *with* `holdsLanded` kept — e.g. N settled built cubes that hold no landed
  column plus one landed read, and an asserted O(landed) count on an instrumented
  seam (a counting `CoarseCube`-lookup / `holdsLanded`-call counter, or a `GhostSource`
  that reports how many cubes were examined), or a timing bound with a margin.
  The behavioural `queueDepth()==1` assertion cannot tell the two shapes apart.

## Closed / verified

- **Dead state removal (`openUnknown`, `hasOpenUnknowns`, 4-arg `markUnknownColumn`).**
  `CoarseCube.java` diff 6f46046..1291f20 removes the field, the getter and the overload;
  grep of src/main + src/test at the rev shows only the 3-arg `markUnknownColumn` (call
  sites: `WorldQueryService.java:347` and tests 224/286/342/396/475/709, all 3-arg). No
  caller left behind. Behaviour-preserving: the old 4-arg form only set `openUnknown[ci]`,
  which nothing read after 6f46046. `feedGhostSection` still clears `unknownColumn[ci]`
  when setting ghost.
- **Identity-keyed slice cursor + `restart()`.** `WorldQueryService.stepperFor(ColumnSource,
  ColumnStore)` now holds `Collections.synchronizedMap(new IdentityHashMap<>())` cursor
  keyed by cube instance; `restart(cube)` removes the entry; `step` falls back to 0 and
  removes on completion. `ResumableBuilder.restart(CoarseCube)` default no-op added
  (`WorldQueryStore.java:66`). The restart test drives the stepper to cursor 1
  (`step(cube, 0L)` → chunkNowCalls size 1), calls `step.restart(cube)`, and asserts the
  next slice's first chunkNow call is x=0 (`WorldQueryGhostLoadTest.java:745-780`).
  - **Mutant 3 — remove the `stepper.restart(old)` call in
    `requeueUnknownCubes` (line 442-448 branch): GhostLoad 19/19 green**
    (`mut-3.txt`, BUILD SUCCESSFUL, EXIT=0). The direct test calls
    `step.restart(cube)` itself; the store's call is unpinned.
  - The test restarts the **same** instance (`step.restart(cube)` then `step.step(cube,
    0L)`). In production `requeueUnknownCubes` clears `inProgressKey/Cube` and queues the
    key; the next `tickBuildNanos` creates a **fresh** `CoarseCube.create(...)` (lines
    371, 378) whose identity is not in the cursor map — it starts at column 0 with or
    without `restart(old)`. So the direct test pins a path production never takes; the
    production path's only effect of `restart(old)` is dropping the old instance's
    cursor-map entry (hygiene: without it, each restarted cube's entry stays in the map
    for the life of the stepper — the map's only removals are `restart` and completion).
    Note: this is a small leak if the call is removed; it is also a minor finding that
    the fix's stated mechanism (position-keyed cursor resuming at the old cursor) no
    longer exists once the cursor is identity-keyed — a fresh cube starts at 0 anyway.
    A store-driven test (requeueUnknownCubes → tickBuildNanos, assert column 0 first)
    would pin the call site; as is, the call site is unpinned and the leak untested.
- **`restart()` call sites.** All paths that drop/replace the in-progress cube:
  completion (`continueInProgress`, 393-394; cube is whole, cursor removed by `step`),
  `requeueUnknownCubes` (445-448, calls `restart(old)`), `clear()` (483-485, calls
  `restart(inProgressCube)`). No other path assigns `inProgressCube`/`inProgressKey`
  (grep at the rev). The builder's ask "any other path" — none.
- **Builder's "Core 39"** does not match the rev: `WorldQueryCoreTest` has 37 `@Test`
  methods (grep at the rev) and the clean run shows Core 37. Their total 97 vs my 107
  (I included WideSearchRadiusTest 11 + Route 8 + Caller 11 = 30; worldquery 77+... see
  tally below). Counting slip only.
- Tree restored clean at `1291f20` after each mutant; md5s re-checked.

## Tests run (detached worktree /tmp/rev-1291f20 at 1291f20, tree clean)

- Clean run `:test --tests 'com.sigmastrain.aiplayermod.worldquery.*' --tests
  'com.sigmastrain.aiplayermod.brain.behavior.WorldQueryCallerTest' --tests
  'com.sigmastrain.aiplayermod.brain.behavior.WideSearch*' --tests '*WorldQuery*'` —
  run fresh (`Task :test` not cached), BUILD SUCCESSFUL 3m54s, EXIT=0:
  **HttpApiServerWorldQueryRouteTest 8, WideSearchRadiusTest 11, WorldQueryCallerTest 11,
  WorldQueryCoreTest 37, WorldQueryCostTest 18, WorldQueryGhostLoadTest 19,
  WorldQueryIndexConcurrencyTest 3 = 107 tests, 0 failures, 0 errors.**
- `openspec validate world-query-coarse-to-fine --strict` — valid, rc=0;
  `--all --strict` — 38 passed, 7 failed (45) baseline.
- Mutants (all in the same detached tree, restored after each, md5-checked):
  - **C-real** (built loop with `holdsLanded` kept — the old 6f46046-era code):
    GhostLoad 19/19 green; worldquery + Caller 88 tests 0 failures. **Survives** →
    blocker above.
  - **B** (built loop, `holdsLanded` removed — the builder's mutant): GhostLoad
    19 tests, 1 failed (`a_landing_read_requeues_only_cubes_that_hold_that_column_not_every_built_cube`).
    **Killed** — confirms what the new test actually pins.
  - **3** (remove `stepper.restart(old)` in `requeueUnknownCubes`): GhostLoad 19/19
    green. **Survives** → call-site note above.
- Logs: `/tmp/rev-1291f20-test.txt`, `/tmp/rev-1291f20-mut/{mut-real,mut-real-all,mut-2,mut-B,mut-3}.txt`.

## Non-blocking notes

- The new test's name ("requeues only cubes that hold that column, not every built
  cube") describes the selection result, which the old code already satisfied via the
  `holdsLanded` guard; a name matching what it pins (does not queue a cube that does not
  hold the landed column) would not mislead.
- `WorldQueryGhostLoadTest` new restart test asserts "not the old cursor" via first
  chunkNow x==0; on the identity-keyed cursor a fresh instance starts at 0 anyway, so
  the assertion would pass even if `restart()` were a no-op at the store (mutant 3).
  A store-driven test is what would catch a regression to the position-keyed design
  (the position-keyed cursor code is gone, so the old mutant "position-keyed + ignore
  restart" cannot be re-run as such).
- `WorldQueryService.tick(MinecraftServer)` guard (from the 6f46046 review) still
  untested; unchanged.
- `WorldQueryCoreTest.java` comment updated (line ~1062) to name the new cursor — fine.

Co-Authored-By: Claude Code <noreply@anthropic.com>

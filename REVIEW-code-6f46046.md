# Review — world-query-coarse-to-fine code re-review at 6f46046 (crash + drainLanded race, rebuild spin, requeue cost, bounds, nested-shell)

Verdict: **CHANGES NEEDED** — the crash fix, the rebuild-spin fix and the ring bound are closed and mutation-killed; one named fix (requeue cost) is unpinned: reverting `requeueUnknownCubes` to its O(built x landed) loop leaves all 75 worldquery tests green (detached rev tree, clean run).

Rev: `6f46046` — "world_query: fix reviewer B1-B3 on 3.1-3.5 (ghost load)" (range `4735c83..6f46046`, 3 commits: 7cff8c8, e1a73ed, 6f46046), 7 files, +500/-27, no openspec delta. Parent review of 4735c83: `cd69877` (PASS).

## Closed and pinned (mutants killed)

### drainLanded race — the 14:57:30Z server crash
- `GhostSource.ColumnStore.landed` is now `ConcurrentLinkedQueue<Long>` (line 96).
  `drainLanded` snapshots `int n = landed.size()` (line 191) and polls at most
  n entries (`for (int taken = 0; taken < n && (k = landed.poll()) != null; taken++)`,
  line 198), then returns `Arrays.copyOf(out, i)`. A key landing after the
  snapshot waits for the next pass (the test asserts that: `rest.length == 2`).
- `pendingCount` stays `AtomicInteger`; `land` decrements on both the success and
  the failed-reader catch path (B3 from 070ad57 is still closed).
- Tests (GhostLoad 554+): `drainLanded_tolerates_a_read_landing_after_it_sizes_its_output`
  (the `beforePoll` seam lands a key mid-drain) and
  `drainLanded_tolerates_reads_landing_while_it_runs` (4 producers x 3000 reads,
  every key seen exactly once).
- **Mutant A** — replace CLQ with the old ArrayDeque / unbounded drain: both
  drain tests FAIL (run bl1turwor, cost 0). Killed.

### rebuild-forever spin
- `WorldQueryStore.cube()` (lines 217-225) returns null for `e.cube.hasUnknownColumns()`
  without `queue(k, e.targets)`; the cube is re-queued only from
  `requeueUnknownCubes` on a landed read. Comment explains why.
- Test: `a_cube_whose_unknown_column_is_never_generated_is_not_requeued_forever`.
- **Mutant B** — re-insert `queue(k, e.targets)` in the `hasUnknownColumns()` branch:
  `a_cube_whose_unknown_column_is_never_generated_is_not_requeued_forever` and
  `a_cube_with_an_unknown_column_is_pending_and_is_rebuilt_when_the_saved_read_lands`
  FAIL (run byl5g451d). Killed.

### ring-loop bound check (50 ms direct bound overshoot)
- `CoarseQuery.run` (line 260) checks the bound before each ring cube, sets
  `cutOff = true`, and the shell is reported `ShellHit(s, null, ..., built=false, pending=true)`
  (lines 285-296) with the walk breaking there (line 295).
- Test: `a_bound_spent_mid_ring_stops_before_reading_the_rest_of_the_ring`
  (ticker 60 ms at call 2 → cutOff true, 0 block reads, shellsScanned 1).
- **Mutant D** — remove the ring-loop bound check: that test FAILS (run baozg8d0k).
  Killed.

### The other bound sites
- Candidate-build (line 318) and per-cell (line 341) checks added; the
  candidate-build removal is observationally equivalent to the per-cell check
  (builder says so; I agree — `cutOff` is set by the per-cell check right after,
  before any block read). The builder's own surviving mutant for it is honest;
  no finding.

## Blocker

### B1 — the requeue-cost fix is unpinned by any test
- The row names "requeue cost" as one of the fixes: `requeueUnknownCubes`
  (lines 417-431) iterates the landed keys (O(landed x 6)) instead of every built
  cube x every landed column (O(built x landed)). This is the second of the two
  server-thread costs the lead's 15:03Z report tied to the 15 s stall.
- **Mutant C** — revert that loop to iterate every built cube (the old shape,
  behaviourally identical, only the cost changes): all 75 worldquery tests stay
  green on every run (`bylkj30uh` 16:21, EXIT=0; `bdgld7oxg` and `b38mqb4y5`,
  both BUILD SUCCESSFUL, 4m10s/3m54s; the clean-run XMLs show Core 37, Cost 18,
  GhostLoad 17, IndexConcurrency 3, 0 failures; the mutant applied to a
  restored-from-/tmp copy of the file, the tree restored after).
  The builder's own mutant list does not mention this fix; no test measures or
  counts its iteration.
- A regression back to the per-built-cube scan would pass every test in the box.
  Ask: a test that pins the bound — e.g. a counting store/cube (or a built map
  with N settled cubes and one landed column, and a count asserted on
  `holdsLanded`/`hasUnknownColumns` calls, or a `GhostSource` instrumentation
  hook), so `requeueUnknownCubes` is provably O(landed). That is the same
  standard the 50 ms direct bound was held to at e5067ae.

## Non-blocking notes

- **`hasOpenUnknowns()` / `openUnknown[]` is dead code.** Written at
  `CoarseCube` 139 and 169, read only inside `hasOpenUnknowns()` (179-181), and
  `hasOpenUnknowns()` has no callers: none in src/main, none in src/test (grep of both
  trees at the rev). The builder asked — recommendation: remove it; nothing
  keys off it. (The builder's own row says "only the test" — there is no test.)
- **Stale slice cursor on an in-progress restart (pre-existing, unchanged from
  4735c83).** The in-progress branch of `requeueUnknownCubes` (lines 430-440)
  restarts the cube via `queue(k, targets)` and clears `inProgressKey`, but does
  not clear `WorldQueryService.sliceNextColumn` for `k`. A fresh cube on the
  next tick resumes at the old cursor (`getOrDefault(key, 0)`, `WorldQueryService`
  ~:273) and columns `0..next-1` are never fed. Not introduced by 6f46046 (same
  code at 4735c83), so a note; a `remove(key)` on restart or keying the cursor
  by build generation would close it.
- **`WorldQueryService.tick(MinecraftServer)` guard is untested.** The
  try/catch(RuntimeException) + LOGGER.error wrapper is new (`WorldQueryService`
  424-433), has no test (no test calls `tick`); the
  body (`tickUnguarded`) needs a non-null server, but a `tick(null)` with a
  registered store would exercise the catch cheaply if a seam is wanted.
- **Ticker-call comment numbering off by one** in the cost test comment for the
  candidate-build case ("call 1 = ladder check"): at si=0 line 248's `si > 0`
  guard skips the ladder call, so call 1 is the top re-check; the count 26 is
  still right because the candidate-build check does fire on call 26. Comment
  only; the assertions hold.
- **Thread-safety ask (lead):** the IO-worker/server-thread structures checked
  at the rev — `landed` CLQ (worker `add`, server `poll`), `AtomicColumn.state`
  volatile, `pendingCount` AtomicInteger, `columns` CHM; `built` is a server-thread-only
  map (LinkedHashMap)/`queued` touched only in server-thread methods
  (`requeueUnknownCubes`, `tickBuildNanos`, `cube`). The
  "in-progress cube restarts between requeueUnknownCubes and its next tickBuildNanos"
  race: both run on the server thread within one `tickUnguarded` call, with no
  interleaving; a landed key found on the in-progress cube restarts it once
  (queue, null in-progress), and the next tick rebuilds it from scratch. The
  only gap is the stale slice cursor above.
- `landed.size()` on a CLQ is O(n) per drain — fine at this scale.
- (b)/(c)/(d) of the lead's list are the builder's analysis/lead's intent call,
  not code findings; (c) is a real spec tension (never-generated column keeps
  the shell pending vs "the index settles") and belongs to the lead as the
  builder says.

## Tests run (detached worktree at 6f46046, tree clean, restored after each mutant)

- `:test --tests 'com.sigmastrain.aiplayermod.worldquery.*'` — BUILD SUCCESSFUL
  (EXIT=0, 4m23s): **WorldQueryCoreTest 37, WorldQueryCostTest 18,
  WorldQueryGhostLoadTest 17, WorldQueryIndexConcurrencyTest 3 = 75 tests,
  0 failures, 0 errors.**
- Callers at the rev (EXIT=0, 1m05s): HttpApiServerWorldQueryRouteTest 8,
  WideSearchRadiusTest 11, WorldQueryCallerTest 11 = 30 tests, 0 failures —
  total 105 green, same as the builder's tally (route 8, wide 11, core 37,
  cost 18, ghost 17, index 3).
- `openspec validate world-query-coarse-to-fine --strict` → valid, rc 0.
- `openspec validate --all --strict` → 38 passed, 7 failed (45) — the baseline.
- Mutants: A (drainLanded unbounded/ArrayDeque) red; B (requeue in cube())
  red; C (requeue loop O(built x landed)) **SURVIVES**; D (ring bound removed)
  red. Each applied in the rev worktree, run, restored, `git status` clean at
  6f46046.

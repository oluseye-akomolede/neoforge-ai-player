# Code re-review: world-query-coarse-to-fine at 8a468b4 — PASS

Row: qitem-20261222210557-3de67c34e1fed6e9
Rev: 8a468b4 (parent 08d9fe4, single commit; 3 files, +204/-16)
Range: 08d9fe4..8a468b4
Scope: the one blocker from the 08d9fe4 review — the 5 s tick-accounting wiring (lead row qitem-20261222175428-2fa5c9dbb09f1b87 item b) was unpinned.

Verdict: **PASS** — the blocker is closed. The production wiring is now driven by three new tests through package-private seams and every wiring mutant is killed.

## Blocker closed

At 08d9fe4 both accounting tests called `recordTickAccounting` / `recordSearchAccounting` directly on the singleton; deleting both production call sites (mutant E) or passing `null` instead of `liveColumnsRead::addAndGet` at the store factory (mutant F) left all 104 tests green.

At 8a468b4 the level-bound bodies are split so the production wiring runs without a `ServerLevel`/`MinecraftServer`:

- `tick(MinecraftServer)` → `tickUnguarded(MinecraftServer)` → `tickUnguarded(Predicate<ResourceKey<Level>> hasLevel)` (`WorldQueryService.java:708-745`). The body still does `requeueUnknownCubes`, `tickBuild(Math.max(1, (int) Math.round(BUILD_MS_PER_TICK)))`, `columnsReadThisTick = liveColumnsRead.getAndSet(0)`, then `recordTickAccounting(elapsed, cubesBuiltThisTick, columnsReadThisTick, pending, System.nanoTime())` at `:744`.
- `query(ServerLevel, ...)` → `queryStore(store, fine, originX, originZ, radius, targets, resolvedBoundMs)` (`:950-962`) whose `finally` calls `recordSearchAccounting(System.nanoTime() - walkStart, store.queueDepth(), System.nanoTime())` at `:959`.
- `store(ServerLevel)` → `newStore(key, view, colStore, clock)` (`:183-199`) which passes `liveColumnsReadSink()` (`liveColumnsRead::addAndGet`, `:207`) to `stepperFor`; `stepperFor`'s anonymous class became a named `Stepper implements SinkAware`; `sinkOf(store)` reads back the sink a store's stepper was built with.

Three new tests in `WorldQueryCostTest` (all through the production factory `newStore`):

- `a_real_tick_through_the_services_tick_hook_logs_the_accounting_line` (`:644`) — `newStore` + `putStoreForTest` + `tickUnguarded(k -> true)`; asserts the line is emitted, `cubesBuilt >= 1`, `activeTicks >= 1`.
- `a_real_search_through_the_services_query_hook_folds_the_walk_into_the_accounting` (`:673`) — `queryStore(...)` then a roll-over `recordSearchAccounting(0L, 0, t0 + INTERVAL)` (`:688`); asserts one line (`:689`), `cubesBuilt == 0` (`:692`), `activeTicks >= 1` (`:693`), `maxNs > 0` (`:694`).
- `the_production_store_factory_passes_the_live_column_sink` (`:700`) — `sinkOf(newStore(...))` is non-null, `sink.accept(3)` then `tickUnguarded(k -> true)`; asserts `a.columnsRead == 3` (`:719`).

## Mutants (all killed; one gradle run at a time, tree restored md5-verified after each; logs in /tmp/revmsg/)

| Mutant | Change at 8a468b4 | Result |
|---|---|---|
| E1 | delete `recordTickAccounting(...)` at `:744` | **2 failed of 23** — tick test `:663` (`accountingLines` empty) + sink test `:718` (AIOOBE, no line) — killed |
| E2 | delete `recordSearchAccounting(...)` at `:959` | **1 failed of 23** — search test `:689` (`accountingLines` size 0, no line) — killed |
| E3 | pass `null` instead of `liveColumnsReadSink()` at `:198` (the factory's sink) | **1 failed of 23** — sink test `:714` (`sinkOf` null) — killed |
| E4 | drop `columnsReadThisTick = liveColumnsRead.getAndSet(0)` reset (sink counts never reach the line) | **1 failed of 23** — sink test `:718` (AIOOBE: no line emitted) — killed |
| E6 | fold the walk with elapsed `0L` (`recordSearchAccounting(0L, queueDepth(), now)`), call kept | **1 failed of 23** — search test `:689` (no line: elapsed 0 never marks an active event) — killed |

At 08d9fe4 the same E1/E2/E3 shapes were green (104/0); at 8a468b4 each reddens a named test. E6 folds the walk with elapsed 0 while keeping the call: `accumulateAccounting` skips an elapsed of 0, no active event is recorded, and the roll-over emits no line — so the test reddens at `:689` (the line-count assertion) one assertion before `maxNs > 0`.

## Checks at the rev

- **Clean baseline** (restored tree, cache disabled, `:compileJava` + `:test` executed, `/tmp/revmsg/base3.log`): **118 tests, 0 failures** — Route 9, WideSearchRadius 11, Caller 11, Core 37, Cost 23, GhostLoad 24, IndexConcurrency 3. Matches the row's claim.
- **Diff scope**: `08d9fe4..8a468b4` is `WorldQueryService.java`, `WorldQueryStore.java` (the `stepperForTest()` accessor), `WorldQueryCostTest.java` only — no openspec change (08d9fe4's tasks.md was the last spec edit).
- **openspec validate world-query-coarse-to-fine --strict**: valid, rc 0. **`--all --strict`**: 38 passed, 7 failed (45 items) — known baseline.

## Non-blocking notes

- The tick test's comment says the line shows "the pending count and columns_read"; its assertions check only `cubesBuilt` and `activeTicks` (columns_read is asserted in the sink test via the manual `accept(3)`). Comment overstates what the assertions pin. The test also runs `tickUnguarded(k -> true)` with a `FakeColumnSource`, so columns read through the stepper are not asserted either.
- The level-bound wrappers themselves (`tick(MinecraftServer)`, `query(ServerLevel, ...)`, `store(ServerLevel)`) remain one-line delegations, unexercised by unit tests — same shape as the previously accepted rounds; the bodies behind them are what the tests drive. If `store(ServerLevel)` ever stopped calling `newStore`, the wiring tests would not notice.
- `stepperForTest()` is a package-private test accessor on `WorldQueryStore`; `sinkOf` relies on the stepper being `SinkAware`.
- The search test's roll-over is a test-side seam call (`recordSearchAccounting(0L, 0, t0 + INTERVAL)` at `:688`); the window only emits when an active event was recorded, so the assertion at `:689` pins the fold: with the production call deleted (E2) or folded with elapsed 0 (E6) the test reddens there.

# Code review: world-query-coarse-to-fine at 888d987 — PASS

Row: qitem-20261223043548-8c5db3e3130e6ea0
Rev: 888d987 (parent 78b4864; 3 files, +132/-28)
Range: 78b4864..888d987
Scope: re-review of the fixes for the blockers and follow-ups raised on 78b4864 (review a759c35): B2 `tickUnguarded` in-progress skip, N3 false production-path comments, N4 dead helper / test-seam overload / untested memoisation. No openspec change in this commit.

Verdict: **PASS.** B2, N3 and N4 are all fixed and pinned by tests; mutants for each die. Clean tree: 92 worldquery tests + 20 caller/route tests, 0 failures (details in §5). Two non-blocking notes in §4.

## 1. B2 (from 78b4864) — fixed

`WorldQueryService.java:1012`: the guard in `tickUnguarded` is now `if (store.queueDepth() == 0 && !store.hasInProgress()) continue;` (was `if (store.queueDepth() == 0) continue;`). A cube cut off mid-2 ms slice lives in `inProgressKey` (`WorldQueryStore.java:449` `hasInProgress()`), and `tickBuildNanos` continues it (`WorldQueryStore.java:399` `if (queued.isEmpty() && inProgressKey == null) return 0;` then `continueInProgress`) — now that the guard no longer skips it, an in-progress cube is continued on the next tick with nothing else queued.

Pins added at 888d987:

- New test `WorldQueryCostTest.java:689` `a_cube_cut_off_mid_slice_is_continued_by_the_next_tickUnguarded_with_nothing_else_queued` — a deterministic `stepperClock` (`WorldQueryCostTest.java:709`) cuts the first 2 ms slice after slot 0, asserts `hasInProgress()` and `queueDepth() == 0` (`:720-721`), then a second `tickUnguarded` must finish it: `assertFalse(store.hasInProgress())` (`:725`), `assertFalse(store.hasPending())` (`:727`), `assertEquals(64, slotCalls[0])` (`:728`).
- `WorldQueryCostTest.java:677` (real-tick test) and `:897` (live feed test): `assertFalse(store.hasPending() || store.hasInProgress(), ...)` after the loop — the loop cannot quietly stop with the cube still in progress.
- `clearForTest()` (`WorldQueryService.java:1040-1058`) now also zeroes the 5 s window's accumulated counters (`accActiveTicks`, `accTotalNs`, `accMaxNs`, `accCubesBuilt`, `accColumnsRead`, `accDrainNs`, `accBuildNs`, `accLiveNs`, `accQueryNs`, `accOtherNs`, `liveColumnsRead`, `liveColumnsReadNs`); `tick_accounting_emits_one_line...` calls it first (`WorldQueryCostTest.java:595`). Pinned by M3 below.

Evidence at 888d987 (detached tree `/tmp/rev-888d987`, clean unless stated; `:compileJava` executed in every mutant run):

- Clean isolated rerun of the three previously red tests (`a_real_tick...`, `a_live_cube_feed...`, `a_cube_cut_off...`; `--no-build-cache`): BUILD SUCCESSFUL, EXIT=0, 3 runs in a row (7 s, 13 s, 10 s; `/tmp/rev-888d987-isolated.log`, `-iso2.log`, `-iso3.log`). At 78b4864 this isolated run failed 4/4 at `:673`.
- M1 — revert the guard to `queueDepth() == 0` (`:compileJava` executed): 27 tests, **2 failed** — `a_real_tick...` at `:677` and `a_cube_cut_off...` at `:725` (`/tmp/rev-888d987-m1.log`). Killed by both new pins.
- M5 — wrong guard `if (!store.hasInProgress()) continue;` (skips queued cubes): isolated `a_real_tick...` FAILED at `:677` (`/tmp/rev-888d987-m5.log`). Killed.

## 2. N3 (from 78b4864) — fixed

The two comments that contradicted the code now say what the code does:

- `columnsOf` javadoc (`WorldQueryService.java:490-496`): "the builder takes and the production stepper runs over: each column is looked up lazily, the first time one of its slots is fed, through the already-loaded getter `chunkNow` only — at most one lookup per column per slice (up to 16 for a full cube), never per section slot."
- `Stepper` javadoc (`:629-638`): production builds it over a `LoadedColumns` view (`columnsOf(ColumnSource)` → `LazyCubeChunks`, one memoised `chunkNow` per column per slice); the direct `ColumnSource` branch is the `stepperFor(ColumnSource)` ghost-load test seam (per section slot, up to 64).
- `Stepper.step` comment (`:680-685`): "Production steppers are built over a LoadedColumns view (`columnsOf(ColumnSource)` returns a LazyCubeChunks, which memoises chunkNow once per column per slice) … The direct ColumnSource branch is the test seam stepperFor(ColumnSource) and looks a column up per section slot (up to 64 per cube)."
- `newStore(ColumnSource, ...)` javadoc (`:264-269`): "the production columnsFor + stepperFor over `columnsOf(view)` (a LazyCubeChunks: one memoised chunkNow per column per slice), with the service's live column sinks."

Verified against the code: `newStore(String, ColumnSource, ...)` (`:271-274`) → `newStore(key, columnsOf(view), colStore, clock)` (`:273`) → `stepperFor(columns, ...)` (`:285`) → `Stepper(null, columns, ...)`; `columnsOf` (`:497-499`) → `(cx, cy, cz) -> new LazyCubeChunks(view, cx, cz)`; `LazyCubeChunks.chunk` (`:519-525`) memoises via `looked[col][row]`. Production has no other caller of `stepperFor`/`newStore` (`grep` in `src/main` outside `WorldQueryService.java`: none).

## 3. N4 (from 78b4864) — fixed

- `liveReadNsOf` and `SinkAware.liveReadNs()` are deleted (`git diff 78b4864..888d987` shows both removed; no `liveReadNs(` matches left in `src/`). `SinkAware` now only has `sink()`.
- `stepperFor(ColumnSource, ...)` is documented as the test seam (`Stepper` javadoc `:636-638`); the only callers are tests (`WorldQueryGhostLoadTest.java:179, 862, 948, 991, 1045, 1081, 1167`).
- Memoisation is now tested: `WorldQueryGhostLoadTest.java:220` `the_production_builder_factory_reads_each_column_once_per_cube_not_once_per_slot` — (a) `columnsFor(ColumnSource)` over a `FakeColumnSource` takes exactly 16 `chunkNow` calls for a cube and each of the 4×4 columns once (`:231-238`); (b) repeated accessors on a `columnsOf(level2).forCube(0,1,0)` view (`columnLoaded` + two `section` calls on column (2,3), `:244-250`) still leave `chunkNowCalls.size() == 1` (`:249-250`).

Evidence:

- M2 — drop the `looked` memo in `LazyCubeChunks.chunk` (re-query `chunkNow` every call): `WorldQueryGhostLoadTest` 25 tests, **1 failed** at `:249` (the memo assertion) (`/tmp/rev-888d987-m2.log`, re-run `/tmp/rev-888d987-m2b.log`, both `:compileJava` executed). Killed.
- M3 — drop the counter-zeroing in `clearForTest()`: `WorldQueryCostTest` 27 tests, **1 failed** at `:607` (`tick_accounting_emits_one_line_per_5s_window...`) (`/tmp/rev-888d987-m3.log`). Killed.
- M4 (M7b) — `liveColumnsReadNsSink()` → `null`: `WorldQueryCostTest` 27 tests, **1 failed** at `:912` (`liveNs > 0`) (`/tmp/rev-888d987-m4.log`). Killed (B1 pin still live).

## 4. Non-blocking

- `pending` in the accounting line is `pending += store.queueDepth()` (`WorldQueryService.java:1022`), and `queueDepth()` is `queued.size()` only (`WorldQueryStore.java:316`) — a cube cut off mid-slice (in progress, not queued) is not counted as pending while it is in progress. Pre-existing semantics; not part of this rev's asks. Worth a look if `pending` is meant to mean "cubes not yet whole".
- Dead pre-existing fields `accPendingUnknown` and `accGhostInFlight` (`WorldQueryService.java:105-106`) are declared and never read or written (also at 78b4864). `stepperFor(ServerLevel)` / `stepperFor(ServerLevel, ColumnStore)` (`:544`, `:562`) now have no callers anywhere (tests use the `ColumnSource`/`LoadedColumns` overloads). No action required for this change.

## 5. Clean tallies and validation at 888d987

- Full baseline (`/tmp/rev-888d987-base.log`, 3m22s, `:compileJava` + `:compileTestJava` executed): BUILD SUCCESSFUL, EXIT=0. `worldquery.*`: 37 Core + 27 Cost + 25 GhostLoad + 3 IndexConcurrency = 92 tests, 0 failures.
- Callers/route (`/tmp/rev-888d987-callers.log`, EXIT=0): 9 HttpApiServerWorldQueryRouteTest + 11 WorldQueryCallerTest = 20 tests, 0 failures.
- Isolated rerun of the three previously red tests: 3/3 BUILD SUCCESSFUL (§1).
- `openspec validate world-query-coarse-to-fine --strict`: valid, rc 0 (in `/tmp/rev-888d987`).
- `openspec validate --all --strict`: 38 passed / 7 failed (45) — the known baseline.
- Diff scope `78b4864..888d987`: `WorldQueryService.java` (+45/-28), `WorldQueryCostTest.java` (+53), `WorldQueryGhostLoadTest.java` (+34). No openspec path. Tree restored after every mutant; `md5sum` of `WorldQueryService.java` matches `git show 888d987:…` (`cdbac3cb…`).

## Verdict

**PASS.** B2 is fixed at `WorldQueryService.java:1012` and pinned by `a_cube_cut_off_mid_slice_is_continued_by_the_next_tickUnguarded_with_nothing_else_queued` (`WorldQueryCostTest.java:689`) plus the `hasInProgress()` asserts in the two accounting tests; M1/M5 die. N3 and N4 are fixed and their mutants (M2, M3, M4) die. Clean tree green: 92 worldquery + 20 caller/route tests, 0 failures.

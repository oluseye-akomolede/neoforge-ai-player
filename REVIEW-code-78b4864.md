# Code review: world-query-coarse-to-fine at 78b4864 — CHANGES NEEDED

Row: qitem-20261223005341-760c72e7947da77b
Rev: 78b4864 (parent 0d8328c; 4 files, +280/-26)
Range: 0d8328c..78b4864
Scope: re-review of the fixes for the blockers raised on 0d8328c (review 90e4ced): B1 live-read (`live_ms`) wiring seam and N1 ABSENT wording. No openspec change in this commit.

Verdict: **CHANGES NEEDED** — B1 and N1 are fixed and verified. One new blocker: the rev's own production-path tests are **flaky-red on a clean tree** at this rev. `WorldQueryCostTest.a_real_tick_through_the_services_tick_hook_logs_the_accounting_line` fails at `:673` in isolated runs (4/4), and in the class-only run `a_live_cube_feed_through_the_production_store_reaches_the_accounting_lines_live_ns` also fails at `:861` (2/2 class runs: 1 failed then 2 failed), while the one full `worldquery.*` run at the rev passed 99/99. The cause is `tickUnguarded`'s `if (store.queueDepth() == 0) continue;` (`WorldQueryService.java:1013`), which skips a store whose cube was cut off mid-slice and is now in progress: `queueDepth()` is `queued.size()` only (`WorldQueryStore.java:316`) and does not count `inProgressKey`. A one-line guard fix (`&& !store.hasInProgress()`) makes the isolated test pass. Also the rev's claim "the production ColumnSource stepper path is UNCHANGED" is false as written: `newStore(ColumnSource)` now routes through `columnsOf` → `LazyCubeChunks`, so each 2 ms step does one memoised `chunkNow` lookup per column it reaches (up to 16), not per section slot (up to 64), and two comments at this rev state the opposite.

## 1. Blocker B2 — flaky-red clean tree on the rev's own production-path tests (pre-existing guard, surfaced by this rev)

`WorldQueryService.java:1013`: `if (store.queueDepth() == 0) continue;` runs after `requeueUnknownCubes`, before `tickBuild`. `WorldQueryStore.queueDepth()` returns `queued.size()` (`WorldQueryStore.java:316`); an in-progress cube is held in `inProgressKey`, not in `queued`, so after the first 2 ms slice is cut off mid-cube, `queueDepth() == 0` and every later tick skips the store. `tickBuildNanos` would continue it (`WorldQueryStore.java:399`: `if (queued.isEmpty() && inProgressKey == null) return 0;` then `continueInProgress`), but it is never called. The cube is stuck in progress for good: the real tick hook never continues an in-progress cube whenever nothing else is queued.

Evidence at 78b4864 (detached tree `/tmp/rev-78b4864`, clean):

- Full baseline run at the rev (`worldquery.*` + `HttpApiServerWorldQueryRouteTest`; compileJava+compileTestJava executed): BUILD SUCCESSFUL, 0 failures (`/tmp/rev-78b4864-base.log`, 4m26s). So the red is timing-dependent (presumably the full run's earlier tests warm the JIT so the first 2 ms slice finishes the cube), and it reproduces reliably in isolation. (The 99-test figure is the sum of `@Test` methods in the five classes matched there: 37 Core + 26 Cost + 24 GhostLoad + 3 IndexConcurrency + 9 Route = 99; the third pattern in the command, `WorldQueryCallerTest`, is in `brain.behavior` and matched nothing, so those ran separately — see the callers log, 22 tests, BUILD SUCCESSFUL.)
- Clean `WorldQueryCostTest` class run, `--no-build-cache`, `:compileJava` executed (`/tmp/rev-78b4864-cost-clean.log`): 26 tests, **1 failed** — `a_real_tick_through_the_services_tick_hook_logs_the_accounting_line` at `:673` "a real tick through tickUnguarded emits the accounting line (mutant E: none) ==> expected: <false> but was: <true>".
- Clean class run again (`/tmp/rev-78b4864-cost-clean2.log`, `:compileJava` executed): 26 tests, **2 failed** — `:673` and `a_live_cube_feed_through_the_production_store_reaches_the_accounting_lines_live_ns` at `:861` (`assertEquals(16, columnsRead, ...)`; the cut-off tick had counted 1 column, and the guard skipped the rest).
- Isolated single-test rerun at the rev (`/tmp/rev-78b4864-flaky1.log`, then rate runs 1-3, `--no-build-cache`): FAILED 4/4 at `:673`.
- Parent rev 0d8328c, same isolated test, fresh tree (`/tmp/rev-0d8328c-isolated.log`, `:compileJava`+`:compileTestJava`+`:test` executed): BUILD SUCCESSFUL, EXIT=0. The old loop (`store.hasPending()` only) passed there, so the red appears at 78b4864.
- Probe: in `/tmp/rev-78b4864`, change `:1013` to `if (store.queueDepth() == 0 && !store.hasInProgress()) continue;` → isolated test BUILD SUCCESSFUL in 21s with `:compileJava` executed (`/tmp/rev-78b4864-probe.log`). Tree restored (md5 57bcc61c… matches `HEAD:WorldQueryService.java`).

Why it appears now: 78b4864 makes both accounting tests re-arm the 5 s window before every tick and loop while `hasPending() || hasInProgress()`, which relies on the tick path continuing an in-progress cube. The comment at `WorldQueryCostTest.java:662-664` even says "a cold JIT can make the first 2 ms slice stop before slot 64, and the cube then waits in progress for the next tick" — that wait is exactly what the production guard prevents. The guard exists in 0d8328c:852 and 8a468b4:732 (pre-existing), but at this rev the production path it guards is the path the rev's own test drives, and the test is red on a clean tree.

**Ask:** `if (store.queueDepth() == 0 && !store.hasInProgress()) continue;` at `WorldQueryService.java:1013` (and a test that pins an in-progress cube continuing through `tickUnguarded` with nothing else queued), then re-run the `worldquery.*` suite clean and confirm 0 failures.

## 2. B1 (from 0d8328c) — fixed

- New factory `newStore(String, LoadedColumns, ColumnStore, Clock)` (`WorldQueryService.java:280-286`) routes a `LoadedColumns` view to `stepperFor(LoadedColumns)` (`:628-635`) → `Stepper(null, columns, ...)` (`:634`); the new test `WorldQueryCostTest.java:815` drives `newStore` + `tickUnguarded` on a loaded 16-column cube and asserts `liveNs > 0` (`:859`), `columnsRead == 16` (`:861`), `cubesBuilt == 1` (`:862`), and `maxNs == drain + build + live + query + other` (`:865`).
- Mutant M7b (`liveColumnsReadNsSink()` → `return null;`), `:compileJava` executed (`/tmp/rev-78b4864-m7b.log`): 26 tests, 2 failed — the new test fails at `:859` (`liveNs > 0`) and the real-tick test at `:673`. Killed (the `:673` also fails clean, see B2, but the new test's `liveNs` assertion independently reddens on M7b).
- Note the new test also fails on a clean class run at `:861` (B2, `assertEquals(16, columnsRead)` — the cut-off tick had counted 1), so the clean-tree state is red independently of M7b.

N1 (from 0d8328c) — fixed. Read at the rev:
- `GhostSource.java`: `SavedSections.ABSENT` → `markNeverGenerated` is now described as "never generated: finished-and-empty; the cube settles on the rebuild"; an errored read is "PENDING, stays unknown for good"; `inFlight` javadoc drops "only an unknown mask" (cites the spec's settled/neverGenerated rule).
- `docs/world-query/tick-accounting-and-off-thread.md` (+20): the "map never completes" section now names the errored-read cause (PENDING forever) and says never-generated settles after requeue+rebuild.
- `WorldQueryCostTest.java:767` (`an_unknown_column_cube_stays_pending_and_a_completed_read_leaves_nothing_in_flight`) comment (`:768-775`) and messages at `:801`, `:806`, `:807` now say the pre-rebuild cube reads pending and that ABSENT settles after `requeueUnknownCubes` + rebuild; consistent with `WorldQueryGhostLoadTest.java:377-431` and `specs/bot-behaviors/spec.md:217`, `:230-247`. The stale `GhostSource.java:172` comment ("never generated, unknown") is also fixed (now "never generated, settles the cube").

## 3. Non-blocking

**N3 — the rev's "production ColumnSource stepper path is UNCHANGED" claim is false, and two comments state it.** At this rev `newStore(String, ColumnSource, ...)` (`:270-273`) delegates to `newStore(key, columnsOf(view), ...)` (`:272`), and `store(ServerLevel)` (`:261`) and the production factory go the same way; `columnsOf(ColumnSource)` (`:505-507`) returns `(cx, cy, cz) -> new LazyCubeChunks(view, cx, cz)` (`:515`), which looks up `chunkNow` once per column per step (memoised in `LevelChunk[4][4]` `looked`, `:515-534`; the view is built per `step()` at `:691-692`, so the memo spans one slice's slots, up to 16 lookups per full cube) — not per section slot, up to 64. The 64-lookup assertion in `WorldQueryGhostLoadTest.java:182` now exercises only `stepperFor(ColumnSource)` (`:612-617`), whose only callers are tests; the production factory calls `stepperFor(LoadedColumns, ...)` (`:280-284`, `:634`). Two comments contradict the code:

- `WorldQueryService.java` `columnsOf` javadoc (`:497-504`): "The production stepper does not go through this — it looks a column up per section slot (`view.chunkNow(chunkX, chunkZ)`), as it always has, so a column is re-evaluated at every one of its four slots…" Not true after this rev.
- `Stepper.step` comment (`:688-690`): "A per-cube LoadedColumns view (the unit-test seam) is asked once per slice; a ColumnSource stays the production path and is looked up per section slot (`feedOneSectionSlot(ColumnSource, ...)`)." Not true: production passes `columns != null` (via `stepperFor(LoadedColumns)`) and goes through `LazyCubeChunks`.

Fix the comments (and say in the handoff what the production lookup count now is), or revert the `newStore(ColumnSource)` delegation if the per-slot path is meant to stay. **N4:** `liveReadNsOf` (`:315-320`) still has no caller (dead helper); `stepperFor(ColumnSource)` is now test-seam only — drop or mark it; `LazyCubeChunks.looked` memoisation is untested (mutant: recompute every slot → still 64 `chunkNow` calls; `WorldQueryGhostLoadTest:182` tests the other overload).

## 4. What is pinned (mutants killed, one gradle run at a time, tree restored md5-verified)

| Mutant | Change | Result |
|---|---|---|
| M7b | `liveColumnsReadNsSink()` → `null` | 26 tests, 2 failed — killed (new test `:859`, real-tick `:673`) |
| probe | `:1013` guard `&& !store.hasInProgress()` | isolated test passes (BUILD SUCCESSFUL, 21s) |

## 5. Clean tallies and validation at 78b4864

- Full baseline (`/tmp/rev-78b4864-base.log`, 4m26s, compileJava+compileTestJava executed): BUILD SUCCESSFUL — worldquery.* + HttpApiServerWorldQueryRouteTest = 37 Core + 26 Cost + 24 GhostLoad + 3 IndexConcurrency + 9 Route = 99 tests (by `@Test` count). Callers (`/tmp/rev-78b4864-callers.log`): `WorldQueryCallerTest` 11 + `WideSearchRadiusTest` 11 = 22 tests, BUILD SUCCESSFUL.
- Clean CostTest rerun: 26 tests, 1 failed (`/tmp/rev-78b4864-cost-clean.log`); second run 2 failed (`/tmp/rev-78b4864-cost-clean2.log`).
- `openspec validate world-query-coarse-to-fine --strict`: valid, rc 0.
- `openspec validate --all --strict`: 38 passed / 7 failed (45) — the known baseline.
- Diff scope `0d8328c..78b4864`: `docs/world-query/tick-accounting-and-off-thread.md` (+20), `GhostSource.java` (+17), `WorldQueryService.java` (+177), `WorldQueryCostTest.java` (+92). No openspec path.

## Verdict

**CHANGES NEEDED.** Fix B2 (`tickUnguarded` `:1013` guard must not skip an in-progress cube; add the pin test) and re-run the `worldquery.*` suite clean to 0 failures. Fix the two false production-path comments (N3) and the dead `liveReadNsOf` / test-seam-only `stepperFor(ColumnSource)` (N4). B1 and N1 are closed.

# Code re-review: world-query-coarse-to-fine at 08d9fe4 — CHANGES NEEDED

Row: qitem-20261222190805-a47411789985f638
Rev: 08d9fe4 (parent f2c3002, single commit; 7 files, +430/-31)
Range: f2c3002..08d9fe4
Scope: lead row qitem-20261222175428-2fa5c9dbb09f1b87 items (b) tick accounting, (c) per-slot tick budget + 512-ladder timing seam, (e) `nearest: null` wire; (d) was f2c3002 (passed at 02d902b review); (a) is a written answer.

Verdict: **CHANGES NEEDED** — one blocker: the tick-accounting wiring (item b) is unpinned. Mutants that delete the production accounting call sites leave the whole suite green.

## Blocker

**B1 — the 5 s tick accounting is only tested at its seam methods, not through the production wiring.** Both accounting tests (`WorldQueryCostTest.java:590` `tick_accounting_emits_one_line_per_5s_window_with_an_active_tick_and_none_when_idle`, and `:619` `a_search_walk_is_an_active_event_in_the_same_5s_accounting_window`) call `svc.recordTickAccounting(...)` / `svc.recordSearchAccounting(...)` directly on the singleton. Neither drives `tickUnguarded` (`WorldQueryService.java:640`, the call at `:664`) or the `query` finally block (`:858-860`, the call at `:859`) — the only two production call sites; the sink is `liveColumnsRead::addAndGet` at `:188`. No test constructs a `ServerLevel`/`MinecraftServer` or calls `WorldQueryService.tick(...)`; the only `WorldQueryService.get()` uses in tests are the two accounting tests setting up the seam.

Mutants applied in the detached worktree at 08d9fe4 (tree restored md5-checked after each; logs in `/tmp/revmsg/`):

- **Mutant E** — delete both production call sites (`recordTickAccounting(...)` at `WorldQueryService.java:664` and `recordSearchAccounting(...)` at `:859`, comments left in their place). Result: `:compileJava` and `:test` both executed, `BUILD SUCCESSFUL in 4m 26s, EXIT=0` — 104 tests, 0 failures (`/tmp/revmsg/mE.log`). The whole 5 s accounting feature can be removed from production and no test notices.
- **Mutant F** — pass `null` instead of `liveColumnsRead::addAndGet` at `WorldQueryService.java:188` (the store factory's sink), so `columns_read` is always 0 in production. Result: `:compileJava` + `:test` executed, `BUILD SUCCESSFUL in 4m, EXIT=0` (`.gradle` cache stored; `/tmp/revmsg/mF3.log`), 104 tests green. Killed by nothing. (An earlier F run came back `:test FROM-CACHE` — not a run — so it was redone with the build cache disabled; the tally cited is the real run.)
- The first C run (`/tmp/revmsg/mC.log`, 4m12s, green) and the accounting-side C runs (`mC2.log` FROM-CACHE 11 s; `mC3.log` green 4m47s) were attempts at the same sink/seam wiring; the clean pair above is what stands.

So the wiring — `tickUnguarded`'s `cubesBuiltThisTick` / `columnsReadThisTick` accumulators, the `liveColumnsRead` sink, and the `recordSearchAccounting` fold-in at the `query` finally — is untested. The seam arithmetic is right (both seam tests pass: avg over active ticks `(1+3)/2 = 2 ms`, idle window emits nothing, a 90 ms search walk becomes the window's max). What is missing is a test that reddens when the wiring is removed.

**Ask:** one test that drives the production path rather than the seam directly — a `WorldQueryStore` with the real stepper + `liveColumnsRead` sink driven through `tickUnguarded` (a fake `ServerLevel`/`MinecraftServer`, or a package-private hook) asserting the `Accounting` line the service logs (active_ticks, cubes_built, columns_read non-zero, pending) — and one that reddens when the `query` finally's `recordSearchAccounting` is removed. Same standard as the prior fixes: mutate the wiring, the suite must go red.

## Non-blocking notes

- **Per-slot budget (item c) is pinned.** Mutant A (remove the per-slot budget check `if (next > 0 && clock.nanoTime() - start >= budgetNs)` in `WorldQueryService.stepperFor`): `84 tests completed, 2 failed` — `the_512_ladder_never_spends_more_than_one_tick_budget_plus_one_section_slot_per_tick` (`WorldQueryGhostLoadTest.java:1119`, assertion at `:1151`) and `an_in_progress_cube_restarted_by_a_landed_read_starts_from_column_zero` (`:815`) — BUILD FAILED, EXIT=1 (`/tmp/revmsg/mA.log`). Per-column check (revert to check once per column): same two red, 24 tests, 2 failed (`/tmp/revmsg/mPerCol.log`). Dropping the `Math.max(0, remaining)` clamp: 1 failed of 24 (`/tmp/revmsg/mNoRemain.log`). The overshoot bound (budget + one slot) holds by construction: slot 0 of a cube is always fed unchecked, the check runs before every subsequent slot.
- **Store timing seam (item c) is pinned.** Mutant D (store's `ticker` reverted to `System::nanoTime`): `24 tests completed, 1 failed` — the 512-ladder test at `:1151` (`/tmp/revmsg/mD2.log`). The VirtualClock charges 300 µs per `chunkNow`, queues all 1,734 cubes of the 512 ladder (`ShellGeometry.ringCubeCoords`), asserts each tick `spent <= BUDGET_NS + SLOT_NS`, `done`, and `chunkNowCalls <= 1734 * 64`.
- **`nearest: null` wire (item e) is pinned.** Mutant B (drop `serializeNulls`): `93 tests completed, 1 failed` — `an_absent_target_over_never_generated_cubes_answers_200_with_nearest_null_never_503` (`HttpApiServerWorldQueryRouteTest.java:262`) (`/tmp/revmsg/mB2.log`). `serializeNulls` affects only the two `JsonNull` members (target `nearest` and shell `nearest`); the rest of the answer has no null members by construction. Python caller's `tr.get("nearest")` is `None` either way.
- **Accounting semantics.** `accumulateAccounting` counts a tick only when `cubesBuiltDelta > 0 || columnsReadDelta > 0`, so an idle store emits nothing; `pending` is reported in the line but does not make a tick active. `recordSearchAccounting` runs in the `query` `finally`. `columnsReadThisTick` increments only when `feedOneSectionSlot` returns true and `(next & 3) == 0` (`:412`) — one per loaded column, ghost/absent columns not counted. `accWindowStart` is initialised at class load; `flushAccounting` rolls the window on any tick at/after `start + interval`.
- **Clean tally at 08d9fe4** (restored tree, cache disabled, `:compileJava` + `:test` executed, `/tmp/revmsg/baseline.log`): **104 tests, 0 failures** — Route 9, Caller 11, Core 37, Cost 20, GhostLoad 24, IndexConcurrency 3. Matches the row's claim.
- **openspec validate world-query-coarse-to-fine --strict**: valid, rc 0. **`--all --strict`**: 38 passed, 7 failed (45 items) — the known baseline.
- **Diff scope**: `08d9fe4` touches only `openspec/changes/world-query-coarse-to-fine/tasks.md` under openspec (4.1, 4.2, 4.5 ticked); no live-spec edit without a delta.

## Mutant log (all at 08d9fe4, one gradle run at a time, tree restored md5-verified after each)

| Mutant | Change | Result |
|---|---|---|
| A | remove per-slot budget check in `stepperFor` | 2 failed of 84 — killed (ladder :1151, restart :815) |
| perCol | check once per column | 2 failed of 24 — killed |
| noRemain | drop `Math.max(0, remaining)` | 1 failed of 24 — killed (ladder :1151) |
| B | drop `serializeNulls` in `WorldQueryJson` | 1 failed of 93 — killed (route :262) |
| D | store `ticker` → `System::nanoTime` | 1 failed of 24 — killed (ladder :1151) |
| E | delete `recordTickAccounting` (:664) + `recordSearchAccounting` (:859) | **104/104 green — SURVIVED** |
| F | sink `null` at `:188` (drop `liveColumnsRead::addAndGet`) | **104/104 green (real run) — SURVIVED** |

A note on gradle: one mutant run came back `:compileJava UP-TO-DATE` / `:test FROM-CACHE` after a same-size edit with a newer mtime — a cache false-hit. E and F were re-run with the build cache disabled and the worldquery classes cleared; the tallies above are from the real runs (E 4m26s, F 4m, baseline 4m8s — all `:compileJava` executed). Treat a `FROM-CACHE` line as "did not run".

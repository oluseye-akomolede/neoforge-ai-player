# Code review: world-query-coarse-to-fine at 0d8328c — CHANGES NEEDED

Row: qitem-20261222224622-7e3a7502451ff372
Rev: 0d8328c (parent 8a468b4; 5 files, +430/-11)
Range: 8a468b4..0d8328c
Scope: lead row qitem-20261222221622-25b034ee76becb5b items (a) phase-split 5 s tick accounting line (logging only, same field names), (b) server-thread entry-point list, (c) why no shell past the first builds in 60 s, (d) off-thread cost estimate; plus the report `docs/world-query/tick-accounting-and-off-thread.md`. No openspec change in this commit.

Verdict: **CHANGES NEEDED** — one blocker: the new `live_ms` phase is not wired to any test. A mutant that nulls the production nano-time sink leaves the whole suite green. A second defect sits in the report and in the new test at `:757`: both say a never-generated (ABSENT) column stays unknown and never clears, which is contradicted by the code, the spec, and the existing ghost test at this same rev.

## Blocker

**B1 — `live_ms` wiring is unpinned.** The phase is fed only by a new production sink: `liveColumnsReadNs` (`WorldQueryService.java:56`), passed by the store factory as `liveColumnsReadNsSink()` (`:274`), reported by `Stepper.step` through `onLiveNs.accept(liveNs)` (`:591`, `:604`), drained by `tickUnguarded` via `liveColumnsReadNs.getAndSet(0)` (`:866`), and folded into the line through the 8-arg `recordTickAccounting` (`:867`). Nothing in `src/test` references `liveColumnsReadNs`, `liveReadNs`, `onLiveNs` or `liveReadNsOf` (grep: 0 hits). The new phase-split test (`WorldQueryCostTest.java:727`) calls `svc.recordTickAccounting(3_000_000L, 1, 0, 0, 500_000L, 2_200_000L, 1_200_000L, …)` (`:738`) directly, passing `1_200_000L` as a literal — the whole `live_ms` path from the stepper to the line is exercised by nothing.

Mutant **M7b** (real, `:compileJava` executed): replace `liveColumnsReadNsSink()`'s body with `return null;` at `WorldQueryService.java:290`. Result: `WorldQueryCostTest` 25 tests, 0 failed, `BUILD SUCCESSFUL`, EXIT=0 (`/tmp/rev-0d8328c-m7b.log`). In production, `live_ms` would then always be 0 and `build_ms` would absorb the live-read time; no test notices. (An earlier M7 run is void: `:compileJava UP-TO-DATE` + `:test FROM-CACHE` from a same-size edit — re-run as M7b with compile executed.)

Same species as the 08d9fe4 blocker: the accounting seam arithmetic is right (all five phases and the `phases add up` relation are asserted in that seam test); what is missing is a test that reddens when the production wiring is removed.

**Ask:** one test that drives the production path — a store built through `newStore` (or the factory) whose stepper feeds a loaded chunk column (so `feedOneSectionSlot` returns true and `liveNs > 0`), the clock injecting a non-zero feed duration, then `tickUnguarded` and assert the emitted `Accounting.liveNs > 0` and `buildNs = tickBuild − liveNs`. Mutant M7b must turn it red.

## Non-blocking — report / test contradiction (flag requested in the row)

**N1 — the never-generated (ABSENT) rule is stated backwards in the report and in the new test.** `docs/world-query/tick-accounting-and-off-thread.md`:

- `:92-97`: "a never-generated column (ABSENT) also stays unknown; a sphere/box around the test spawn therefore never completes. That is the 'map never completes' mechanism: … unknown never clears for columns that can never be created."
- `:163-167`: "A cube with an unknown column still stays pending; a never-generated/errored column stays unknown forever."

At this rev the code does the opposite for ABSENT: `GhostSource.Status.ABSENT` → `cube.markNeverGenerated(ci, …)` (`WorldQueryService.java:656`, `:732`), which sets `neverGenerated[ci] = true; unknownColumn[ci] = false` (`CoarseCube.java:167-177`). The cube then settles on the next drain+rebuild — exactly what `WorldQueryGhostLoadTest.java:377-431` (`a_cube_whose_unknown_column_is_never_generated_is_not_requeued_forever`) pins at this rev: `src.land(0, null)` → status ABSENT → `requeueUnknownCubes` → rebuild → `assertFalse(store.pending(0,1,0,64), "settled: never generated is finished-and-empty")` (`:423`), `neverGeneratedCount() == 1`, 50 requeues leave `queueDepth() == 0`. The live spec says the same: `specs/bot-behaviors/spec.md:217` "no saved data (never generated) is finished-and-empty (settled, not pending)" and `:230-247`, `:177-178`.

The new test `WorldQueryCostTest.java:757` repeats the wrong claim in its comment (`:761-764`: "when they complete ABSENT (never generated) the column stays unknown … the cube is still pending") and in its message (`:789`: "the cube still reads pending: never-generated columns stay unknown"). Its assertion is true only for the transient pre-rebuild state: it completes the futures and never calls `requeueUnknownCubes` / `tickBuild` before `store.pending(...)`. The errored-read half of the report is correct: a failed read leaves the column unknown (`requested` stays set, no re-request → PENDING forever; `GhostSource.java:162-166`, `:180-186`).

So the "map never completes" explanation as written rests on a rule the code does not have. The report should say what the code does: never-generated columns settle after their landing's rebuild; errored reads stay unknown forever, and a cube holding one stays pending; and any *other* pending cause should be named as the actual mechanism (not the absent-column rule).

**N2 — stale comment pre-existing at this rev:** `GhostSource.java:167` "no saved data: never generated, unknown" (the code path sets ABSENT, not unknown). The new `GhostSource.inFlight` javadoc (`:122-128`) says "Unlike `pendingCount()`, a never-generated column (ABSENT) drops out when its read completes: it is no longer a read, only an unknown mask" — the "only an unknown mask" tail repeats the same backward claim.

## What is pinned (mutants killed, one gradle run at a time, tree restored md5-verified)

| Mutant | Change | Result |
|---|---|---|
| m1 | `other` phase zeroed | 1 failed of 25 — killed (`:747`) |
| m2 | query phase not accumulated | 1 failed of 25 — killed (`:746`) |
| m3 | `ghostInFlight` never decrements | 1 failed of 25 — killed (`:788`) |
| m4 | `inFlight.incrementAndGet()` dropped | 1 failed of 25 — killed (`:781`) |
| m5 | `pendingUnknownCount` → 0 | 1 failed of 25 — killed (`:785`) |
| M7b | `liveColumnsReadNsSink()` → `null` | **25 passed, 0 failed — SURVIVED** (blocker B1) |

All five kills have `> Task :compileJava` executed (`m1`–`m5` logs). Also sound by reading: `recordTickAccounting` 8-arg clamps `live` to `buildNs` (`:157`) so `build = build + live` never inflates the sum; `other = elapsed − drain − build` is accrued only when positive (`:162-163`); the window reset clears all five phase accumulators (`:223-227`); the log label string (`:210-214`) lists all 13 fields.

## Clean tally at 0d8328c

Cache-disabled recompile, `:compileJava` and `:test` executed (`/tmp/rev-0d8328c-base2.log`): **109 tests, 0 failures** — Route 9, Caller 11, Core 37, Cost 25, GhostLoad 24, IndexConcurrency 3.

- `openspec validate world-query-coarse-to-fine --strict`: valid, rc 0.
- `openspec validate --all --strict`: 38 passed / 7 failed (45) — the known baseline.
- Diff scope `8a468b4..0d8328c`: `docs/world-query/tick-accounting-and-off-thread.md` (+192), `GhostSource.java` (+14), `WorldQueryService.java` (+149/-?), `WorldQueryStore.java` (+16), `WorldQueryCostTest.java` (+70). No openspec path.
- Other non-blocking: `liveReadNsOf` (`WorldQueryService.java:306-310`) has no caller (dead helper); `pendingUnknownCount` is O(built) at flush only (comment `:322` says so — fine); `inFlight` and `pendingCount` can both go negative if `clear()` runs while a read is in flight (same shape as the pre-existing `pendingCount`; not new).
- The `(b)` table (`:46-62`) matches the code paths read at this rev (tick hook → `tickUnguarded`; `query` route with `ROUTE_BOUND_MS=400`; direct 50 ms; index handler on the HTTP thread; events O(1)/O(6); off-thread read). `(d)` is labelled an estimate and not verified here.

## Verdict

**CHANGES NEEDED.** Fix B1 with a production-path test that M7b reddens. Correct the ABSENT-rule statements in `docs/world-query/tick-accounting-and-off-thread.md` (`:92-97`, `:163-167`), the new test comment/message (`WorldQueryCostTest.java:761-764`, `:789`), and the `inFlight` javadoc tail, so the report's "map never completes" mechanism names a cause the code actually has.

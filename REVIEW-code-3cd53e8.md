# Review: world_query run 11 code (tasks 10.1–10.7) — `3cd53e8`

**Verdict: CHANGES NEEDED** (1 blocker)

- Rev: `3cd53e8` (`3cd53e875f6ee5f8f459361ddebde9cb72fe996b`), local branch `minecraft-wt-deepseek` tip (not on `origin/minecraft-wt-deepseek`, which is still `f1ff96e`); base `82254c0` (run 9 PASS). Range `82254c0..3cd53e8` is 21 commits (several WIP); the final commit is "Run 11: tick tasks 10.2-10.7 (…)".
- Reviewed in a fresh detached worktree `/tmp/rev-3cd53e8-r2` at `3cd53e8` (the first detached worktree `/tmp/rev-3cd53e8-mine` was shared with another process that overwrote my test-results XML; I moved to a private one). I did not look at or run the builder's own worktree.
- `git diff 82254c0..3cd53e8 --stat`: 15 files — `HttpApiServer.java` (+115/−), `CoarseQuery.java` (+406), `QueryEngine.java` (+317), `WorldQueryService.java` (+166), `CoarseCube.java` (+28), `GhostSource.java` (+4), `WorldQueryStore.java` (+17), `WorldQueryRouteDriver.java` (+87), `WorldQueryRun11Test.java` (+772), `WorldQueryRun8Test.java` (+12), `design.md` (+120), `specs/api-http/spec.md` (+75), `specs/bot-behaviors/spec.md` (+61/−), `tasks.md` (+10).
- Validation at the rev: `openspec validate world-query-coarse-to-fine --strict` — valid, rc 0; `openspec validate --all --strict` — 38 passed / 7 failed of 45 (baseline).

## Blocker

### B1 — `SavedReader.matches` indexes past the caller's `n`-length `out` array whenever a cell is clipped by the ring box (partial cell): AIOOBE → worker crash → route 503 `cut_off`

`CoarseQuery.nearestInCellSaved` builds the in-ring positions into **512-slot** buffers (`xs = new int[512], ys = new int[512], zs = new int[512]`, `CoarseQuery.java:870-871`) and fills only the first `n` (`:873-881`), then calls

```java
boolean[] hits = saved.matches(xs, ys, zs, t, new boolean[n]);   // :887  out is length n
```

`SavedReader.matches` loops the whole **buffer** and writes `out[i]` for it:

```java
for (int i = 0; i < xs.length; i++) { … byCol … add(i); }          // :265  loops 512
…
for (int i : bucket) {
    if (st.status() == READY && WorldQueryService.savedTarget(st, ys[i], xs[i], zs[i], targets, t)) {
        out[i] = true;                                              // :278  out length = n
    }
}
```

The tail slots (`i >= n`) are all zero, i.e. world position **(0, 0, 0)** in saved column **(0, 0)**. So two consequences for any partial cell (n < 512):

1. **AIOOBE whenever saved chunk (0, 0) has a target at block (0, 0, 0)** (y = 0, the bedrock layer — e.g. a `minecraft:bedrock` target) and is READY: the loop reaches `i = n`, `savedTarget(0,0,0)` is true, `out[n] = true` throws `ArrayIndexOutOfBoundsException: Index n out of bounds for length n`.
2. **Every partial cell reads/requests saved column (0, 0)** (`savedState(0,0)`, `:271`) for its zero tail: `colStore.request(0,0,targets)` is issued and the worker waits for it inside the walk bound (`savedState` loops until settled/cancel/deadline, `:284-300`) even when the walk is nowhere near chunk (0, 0) — a spurious saved read of an unrelated chunk on every partial cell.

A partial cell is the normal case for any origin not on an 8-block cube boundary: `ShellGeometry.inBlockRing` is block-based, so for origin (205, 205) a ring-64 cell at the box edge (e.g. 136..143) has only some of its 512 positions inside the box (n < 512).

**Reproduced through the real route handler** (my probe in `/tmp/rev-3cd53e8-r2`, not committed): `WorldQueryRouteDriver.post` body `{"targets":["minecraft:oak_log"],"origin":{"x":205,"z":205},"radius":64}` against a `GhostSource.ColumnStore` with saved chunk (8,8) oak at (141,64,141) (a real clipped-cell hit) and saved chunk (0,0) oak at (0,0,0) → route answers **503** `{"error":"server thread did not respond within 450 ms","timeout_ms":450,"reason":"cut_off"}`, worker future completed exceptionally:

```
java.lang.ArrayIndexOutOfBoundsException: Index 72 out of bounds for length 72
  at com.sigmastrain.aiplayermod.worldquery.CoarseQuery$SavedReader.matches(CoarseQuery.java:278)
  at com.sigmastrain.aiplayermod.worldquery.CoarseQuery.nearestInCellSaved(CoarseQuery.java:887)
  at com.sigmastrain.aiplayermod.worldquery.CoarseQuery.nearestInCellsMatched(CoarseQuery.java:857)
  at com.sigmastrain.aiplayermod.worldquery.CoarseQuery.run(CoarseQuery.java:746)
  at com.sigmastrain.aiplayermod.worldquery.QueryEngine.walkSync(QueryEngine.java:557)
```

Side effects of that handler path: `awaitAndAnswerWorldQuery` catches the `ExecutionException`, sets `expired = true; noOutcome = true` and calls `recordWalkExpired` (`HttpApiServer.java:2446-2448`, `:2460-2461`) — so a walk that crashed within its bound is counted in `walks_expired` as a timeout; and the worker's `catch (Throwable t)` (`QueryEngine.java:456-458`) skips `recordWalkAccounting(walkTime)` (`:445`), so the crashed walk is never counted in `walk_ms` — the opposite of api-http "Every walk is accounted once".

**Why the run-11 tests do not see it.** Every route test in `WorldQueryRun11Test` posts body `"origin":{"x":0,"z":0}` (`body()`, `:47-49`), where the ring box `[-R, R]` is cube-aligned and every cell has `n = 512`, so the `new boolean[n]` length equals the buffer and the tail is empty. `WorldQueryRun11Test` never exercises a partial cell through the saved path.

**Fix direction.** Bound the loop and the `out` write by `Math.min(out.length, Math.min(xs.length, Math.min(ys.length, zs.length)))` — the same contract `FineMatch.isSavedBatch` already documents and implements (`CoarseQuery.java:130-143`); state the output-length contract in the `SavedCells` javadoc (`:221-229`) and never index the zero tail. Add a route test at an off-cube origin (e.g. (205, 205)) with a target at (0,0,0) in saved chunk (0,0).

## Round-2 / round-1 follow-through on this rev (not blockers, recorded)

- Round-2 B1/B2 stayed fixed: `FineMatch.isSavedBatch` default is bounded by `m = min(savedOut.length, xs.length, ys.length, zs.length)` (`CoarseQuery.java:140-143`); `deferredFine.isSavedBatch` copies the shared prefix (`QueryEngine.java:882-891`). `isTargetBatch` still fills `out = new boolean[xs.length]` (safe, its own array).
- Spec delta edited **inside the code range**: commit `bb35f43` ("Spec delta (run 11, api-http)") changes `specs/api-http/spec.md` (+19/−3) and `design.md` (+6) after my spec PASS at `f1ff96e`, and the code commits tick 10.2–10.7. The change adds "a route walk cut off by its own bound is a bounded 200", aligned with design §12f.1 ("a 503 is returned only if the walk produced no Outcome by that deadline") and with the handler (Outcome with `answer` always completes). Wording reviewed here and consistent; `specs/bot-behaviors/spec.md` is untouched in the range. Process note only: a spec change after the spec-first PASS was not sent through a spec-first round; the delta is small and matches the design, so not a blocker.
- `tasks.md` 10.1–10.7 are ticked; 10.6 text matches the passed spec partition.

## Evidence at `3cd53e8`

- Clean private detached worktree `/tmp/rev-3cd53e8-r2` at `3cd53e8`, `GRADLE_OPTS="-Xmx2g" nice -n 19 ./gradlew --max-workers=2 --offline :test --tests 'com.sigmastrain.aiplayermod.worldquery.*' --tests 'com.sigmastrain.aiplayermod.api.HttpApiServerWorldQueryRouteTest' --tests 'com.sigmastrain.aiplayermod.brain.behavior.WorldQueryCallerTest' --rerun-tasks` → `BUILD SUCCESSFUL in …`, rc 0; XML tally: `build/test-results/test` — **163 tests, 0 failures, 0 errors, 0 skipped** across 12 XML files (worldquery package 141 + HttpApiServerWorldQueryRouteTest 11 + WorldQueryCallerTest 11) — matches the builder's claimed 163 / 0 fail.
- First run in `/tmp/rev-3cd53e8-mine` was also `BUILD SUCCESSFUL rc=0` (10m 5s) but its XML was overwritten by another process sharing that worktree; the tally above is from the private worktree.
- `WorldQueryRun11Test` has 11 `@Test` methods; `WorldQueryRun8Test` 12.
- My probe (route origin 205,205; see B1) is the only failing evidence; it is not part of the rev and was removed from the private worktree before the clean run.
- I did not re-run the builder's six mutants (blocked already on B1).

## Non-blocking notes

- N1 — `QueryEngine.start`'s `catch (Throwable t)` (`QueryEngine.java:456-458`) completes the future exceptionally without calling `recordWalkAccounting`; any worker throw leaves the walk out of `walk_ms` while the handler counts it in `walks_expired` (`HttpApiServer.java:2446-2448`). Tied to B1 but a general accounting hole on the crash path.
- N2 — `awaitAndAnswerWorldQuery` treats `ExecutionException` (worker threw) as expiry (`expired = true; noOutcome = true`), and `recordWalkExpired` then counts it; `walks_expired`'s spec text is "no Outcome at the handler deadline", so a crashed walk being counted as expired is an unstated reading.
- N3 — `timeout_ms` in the 503 body is now 450 (`WORLD_QUERY_CAP_MS + WALK_OUTCOME_GRACE_MS`) on handler expiry; nothing in this change's api-http spec pins `timeout_ms` (checked: `grep timeout_ms` on the spec has no hit), so no violation, just a value change readers may notice.
- N4 — `maybeFlush` (`WorldQueryService.java`) flushes on `nowNs - accWindowStart >= ACCOUNTING_INTERVAL_NS` even when `accActiveTicks == 0`; `flushAccounting` emits a line only when `accActiveTicks > 0`, so a walk-only window (walk_ms/walks_expired with no ticks) resets counters without emitting. Worth a look but not pinned by the spec.
- N5 — `CoarseQuery` widened-group `shellHits` can count hits in cells beyond the shrunk `limit` (the `widened` branch `i = widened ? Math.min(groupEnd, limit) : groupEnd` only stops further groups; hits already returned for the whole group are all counted). Pre-existing shape; not from run 11.
- N6 — `SavedCells` javadoc (`CoarseQuery.java:221-229`) does not state the length contract between `xs/ys/zs` and `out`, which is what let the 512-vs-n mismatch ship. Document it alongside the B1 fix.
- N7 — `design.md:1261-1264` still has the duplicated sentence tail from the round-3 N5 edit (documented in `REVIEW-spec-f1ff96e.md`); untouched by this range.
- Scope note: the builder's message named `CoarseQuery`, `QueryEngine`, `WorldQueryService`, `HttpApiServer`; the range also changes `CoarseCube.java`, `GhostSource.java`, `WorldQueryStore.java` (+28/+4/+17: `loadedLive`/`cellLoaded`/`cellGhost`; `columnStoreForWalk`; `readStateColumnStore`). I read those three too — wiring is sound.

## Checked and sound at `3cd53e8`

- One clock: `startedNs` stamped on the issuing thread (`HttpApiServer.issueWorldQuery`), `CoarseQuery.Options.at(t0, cancel)`, handler deadline `startedNs + (WORLD_QUERY_CAP_MS + WALK_OUTCOME_GRACE_MS) * 1_000_000L`, grace = 50 ms both in spec and in `WorldQueryService.WALK_OUTCOME_GRACE_MS`; the walk bound and the saved reader share `t0 + boundMs` (`QueryEngine.walkSync:553-557`).
- Cancellation check in `CoarseQuery.run` (bound checks and candidate-build loop) with `cancel != null && cancel.getAsBoolean()` → `cutOff = true`; a cancelled walk posts no fine read (`cutOff` path breaks before the fine group loop).
- Cut-off Outcome → 200: `Outcome` is completed with `answer` whenever `!walk.cancelled`; handler reads `noOutcome = expired || outcome == null` and answers `writeWorldQueryAnswer(exchange, answer)` (consistent with api-http delta and bot-behaviors).
- B2 batch: `MAX_BATCH_CELLS = 1024`; `nearestLiveGroup` one `isTargetBatch` over the whole shell group, arrays copied to `n` before `isTargetBatch`/`isSavedBatch`; `FineTask` carry counter `fineQueue.carryCount()/drainCarry()`, `fine_batch_carry` printed per window; mid-batch cut resumes from position reached (FineTask `pos` carry).
- B1 saved path: `SavedReader` reads the column on the worker through `GhostSource.ColumnStore` (`readStateColumnStore().columnStoreForWalk()`), `savedCubeOnWorker` builds ghost cubes only when `knowsLoadedChunks() && !anyColumnLoaded(...)`, cold pending columns fall back to the store pending path (no server-thread post), `nearestInCellsMatched` uses `nearestInCellSaved` for ghost/non-live cells and `nearestLiveGroup` for loaded-live cells; hit source `"source":"saved"` carried (`Hit.fromSaved`, `FineTask` saved marks, `WorldQueryJson.addSource`).
- Accounting: `recordWalkAccounting` once at worker completion before complete; `recordWalkExpired` once at handler deadline on expiry; `accLock` holds; `flushAccounting` emits `walks_expired=` and `fine_batch_carry=` fields; flushes on the tick clock (`maybeFlush`).
- `feedGhostOrUnknownSlot`: the run-11 `sy > 0 && cube.columnUnknown(...)` guard keeps an unknown column from being half-fed after slot 0 (commit `da0c9ca`), consistent with `a012b87` / `6ea2133` tests.

## Recommendation

CHANGES NEEDED on B1 only: bound `SavedReader.matches` by the caller's `out` length (not `xs.length`), document the `SavedCells` length contract, and add a route-level partial-cell test at an off-cube origin with a saved target at (0,0,0) (plus a check that a partial cell does not request saved column (0,0) when nothing at (0,0,0) is a target). N1/N2 (accounting on the worker-crash path vs `walks_expired`) are worth folding into the same fix.

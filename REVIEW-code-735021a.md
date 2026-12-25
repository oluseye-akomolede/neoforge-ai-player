# Review: world_query run 9 code + §12e.1 saved-hit delta — `735021a`

**Verdict: CHANGES NEEDED** (2 blockers)

- Rev: `735021a` (branch `minecraft-wt-deepseek`), range `dedd4ef..735021a` — commits `d892933` (WIP), `cd3a364` (run 9 §12e), `07a996a` (§12e.4 sweep), `735021a` (§12e.1 saved-hit policy + test).
- Scope: range `dedd4ef..735021a` — 13 files, +1661/−100: `openspec/.../design.md` (+11/−?), `specs/bot-behaviors/spec.md` (+25), `tasks.md` (+12), `HttpApiServer.java` (28), `CoarseQuery.java` (140), `GhostSource.java` (73), `QueryEngine.java` (272), `WorldQueryJson.java` (11), `WorldQueryService.java` (184), `WorldQueryStore.java` (305), `HttpApiServerWorldQueryRouteTest.java` (+51), `AccountingProbe.java` (new, 56), `WorldQueryRun9Test.java` (new, 593). Of that, `dedd4ef..07a996a` is 10 files +1400/−91 and `735021a` alone is 7 files +269/−17.
- Reviewed at detached worktrees at the revs: `/tmp/rev-07a996a-mine` (code run 9) and `/tmp/rev-735021a-mine` (tip).
- Validation at the rev: `openspec validate world-query-coarse-to-fine --strict` — "Change 'world-query-coarse-to-fine' is valid", rc 0; `openspec validate --all --strict` — 38 passed / 7 failed of 45 (baseline), rc 1.

## Blockers

### B1 — the new run 9 test `a_pending_ring_is_waited_for_inside_the_bound_and_answers_when_it_settles` is red on this VM at `07a996a` (and the 735021a "warm the build path" fix does not remove the timing dependency)

Measured at `07a996a` in `/tmp/rev-07a996a-mine`, fresh `--rerun-tasks --offline` (one gradle run at a time, no overlap):

```
WorldQueryRun9Test > a_pending_ring_is_waited_for_inside_the_bound_and_answers_when_it_settles() FAILED
    org.opentest4j.AssertionFailedError: the walk answered once the ring settled (not pending) ==> expected: not <null>
    at WorldQueryRun9Test.java:88
WorldQueryRun9Test tests="7" skipped="0" failures="1" errors="0"
WorldQueryRun8Test 12/12, WorldQueryCostTest 27/27, WorldQueryOffThreadTest 6/6, Route 11/11  (63 tests, 1 failed)
```

Root cause (probe run in a scratch test at 07a996a, since deleted): `tickBuild(60_000)` on the all-pending r=64 ring (54 cubes of `FakeWorld.fillCube`, 262,144 `blocks.get` lookups + 16×int[4096] per cube) took **370 ms** on this VM. The test sleeps 60 ms before the builder starts, so the publish lands at ~430 ms while the walk's bound is 400 ms (`queryStoreOffThread(..., 400, null)`; `boundMsFor(false, resolvedBoundMs)` at `WorldQueryService.java:1486`): the walk expires with `Outcome(null)` and `assertNotNull(out.answer())` at `WorldQueryRun9Test.java:88` fails (`totalMs` 433 ms / 1.085 s observed across runs).

The `735021a` commit adds a warm-up store that runs `tickBuild(60_000)` on the same 54-cube ring before starting the timed builder ("pending-ring test 3/3 cold-JVM reruns"). I reran only the pending-ring test 3× at `735021a` — 3/3 pass, `BUILD SUCCESSFUL`, XML `tests="1" failures="0"`. That shows the warm-up helps the cold-JVM first-tick cost; it does **not** remove the timing dependency: the warm path still builds 54 FakeWorld cubes plus the 60 ms sleep inside a 400 ms bound, and any load on the shared VM (the earlier failing run took 433 ms with the same code) tips it over again. The test as written asserts a wall-clock budget on a synthetic builder whose cost depends on machine load — it is a flaky gate, not a defect in the product code.

Fix (either is acceptable):
- make the test independent of builder speed: pass a ticker/long bound huge enough that the warm+60 ms build cannot exceed it (e.g. bind the walk with a 5 s bound in the test, assert `totalMs >= 60` and the ring settles inside the bound), or
- drive the builder deterministically: build the ring synchronously after the walk has posted its requests (assert `store.queued`/posted non-empty, then `store.tickBuild`), so no wall-clock race exists — the wait itself is already covered by the `changeGen`/`maskGen` assertions.

### B2 — §12e.1's "an unloaded chunk is never loaded and a hit in one is reported from saved data" is wired only on the HTTP route; the behaviour paths still use the live-only `matchedFine` and silently drop unloaded-chunk hits

`735021a` adds `fineFor(level::hasChunk, matchedFine(level, targets), dimKey(level), targets)` (`WorldQueryService.java:1659-1660`) and wires it *only* at the HTTP route call site (`HttpApiServer.java:2479`). The other two production paths that a bot actually uses still call `matchedFine(level, targets)` directly:

- `WorldQueryService.queryDirect(ServerLevel, …)` (`WorldQueryService.java:1715-1718`) → `matchedFine` → `matchedFine.isTarget` returns `false` for every position in a chunk where `!level.hasChunk(x >> 4, z >> 4)` (`WorldQueryService.java:1796`). `MineBehavior.java:359` and `WideSearchBehavior.java:642` call `queryDirect(...)`.
- `WorldQueryService.query(ServerLevel, …)` (`WorldQueryService.java:1523-1526`) → `queryStore(store, matchedFine(level, targets), …)`.

So for the behaviour paths an unloaded-chunk target is never a hit at all — no `nearest`, no `"source": "saved"` — which contradicts the spec delta the same commit lands ("A hit in a chunk that is not loaded is reported from the chunk's saved data without loading it … the hit's `nearest` object carries `"source": "saved"`") and the 12e.1 saved-hit intent. The only test for the new policy (`a_hit_in_an_unloaded_chunk_is_answered_from_saved_data_and_marked_saved`) drives the `fineFor(chunkLoaded, live, key, targets)` seam directly, so the live wiring gap is invisible to the suite.

Fix: route every production fine match through the `fineFor(...)` seam (replace `matchedFine(level, targets)` at `:1517`/`:1717` with `fineFor(level, targets)`), and add a test that drives `queryDirect` (or `query`) on an unloaded column and asserts `nearest.fromSaved()` + JSON `"source": "saved"` — not only the seam.

## Non-blocking

- **N1 (docs).** `tasks.md` 9.1 still reads "Spec delta first" for the run 9 tasks and has no task entry for the `735021a` spec delta (the saved-hit policy is in the spec/design but not in `tasks.md`). The change's `design.md` §9 staleness bullet is updated; `tasks.md` should get the matching line (and this is the spec-first trail for a behaviour change). Also the delta adds a requirement but `tasks.md` 9.1's parenthetical only names the five original run 9 requirements.
- **N2 (traceability of the `saved` marks across the deferred fine layer).** `QueryEngine.deferredFine().isTargetBatch` overwrites `lastSaved`/`lastXs`… and `isSavedBatch` copies `lastSaved` for the same-length `savedOut` without checking `lastXs` matches the `xs` passed (`QueryEngine.java:600-604`, `:622-628`). The walk calls `isSavedBatch` immediately after `isTargetBatch` on the same arrays (`CoarseQuery.java:597-600`), so this is correct today; the comment already says "same arrays right after". No change required, but a defensive `Arrays.equals` check would make the invariant explicit if a caller ever batches differently.
- **N3 (test strength).** `a_hit_in_an_unloaded_chunk_is_answered_from_saved_data_and_marked_saved` asserts the unloaded column stays unloaded (`world.unloadedColumns.contains(...)`) but does not count loads; `fineFor`'s `isTarget` never calls into the loaded path for an unloaded chunk, so a mutant that loaded the chunk in `savedTarget` would not be caught by that assertion. It is covered by the `chunkLoaded` predicate being a test-local predicate — acceptable, recorded only.

## Verified sound at the rev

- `waitForChange`/`publish`/`maskGen`: `changeLock`/`changeCondition`/`changeGen` (`WorldQueryStore.java:593-597`); `changed()` compares `changeGen != sinceGen` and each posted key's `maskGenOf(key) != was` (`:626-640`); `publish()` computes per-key gens then increments `changeGen` and `signalAll()` under `changeLock` (`:710-775`); `maskGenOf` returns `maskSnapshot.generationOf(k)` or 0L (`:645-649`); `postAndRecord` records `maskGenOf(key)` before `reqs.post(key, g)`; `retainPosted` drops moved keys; the walk re-reads `store.maskSnapshot()` after each wait (`QueryEngine.java` walk loop, 07a996a diff). No ordering reversal found (snapshot published before gen bump, both under the same lock).
- §12e.2 one shared per-tick budget: `TICK_BUDGET_MS = 2.0`, `tickUnguarded` runs fine drain → per-store landed/settled slices → build with the remainder read between phases; hand-back loop after, unbudgeted; `drainStoreEvents()` before, unbudgeted. `one_tick_with_fine_reads_drains_and_builds_spends_one_shared_budget` passes (6×320 µs fine task accounting sum ≤ 3.0 ms) at both revs.
- §12e.3 `applyQueueRequests` skips a key already in `queued` covering the targets and a built cube whose unknown column read is in flight / retry due, returns them so the walk drops them; test `a_walk_hand_back_does_not_re_request_a_queued_key_or_a_built_unknown_cube` passes at both revs.
- §12e.4 `retryErrored` settles a column at the read cap with no read in flight UNREADABLE (mark, decrement pending, enqueue settled); `putCapReachedPendingForTest` seam + `a_column_left_pending_at_the_read_cap_settles_on_the_next_sweep` passes (07a996a XML `tests="7" failures="1"` — the one failure is B1).
- §12e.5 route accounting: `recordSearchAccounting(0L, walkNs, …)` with `elapsedNs = 0` (not added to `query_ms`); `HttpApiServerWorldQueryRouteTest` 11/11 at 07a996a.
- Saved-hit JSON: `WorldQueryJson.addSource` writes `"source": "saved"` only when `hit.fromSaved()`, on both `targets.<t>.nearest` and `shells[].nearest` (`WorldQueryJson.java:56, 92, 148-149`); live hits carry no field. `CoarseQuery.Hit` 6-arg canonical + 5-arg compat ctor; `FineMatch.isSaved`/`isSavedBatch` default false (live); `FineTask` collects `saved[i]` on the server thread beside the hit (`QueryEngine.java:228`); `matchedFine`'s `isTarget` returns false for unloaded chunks and `isSaved` returns `!chunkLoaded` — internally consistent for the seam.
- `openspec validate world-query-coarse-to-fine --strict` at `735021a`: rc 0, valid.

## Tests run (fresh, one gradle at a time)

At `07a996a` (`/tmp/rev-07a996a-mine`, `--rerun-tasks --offline`):

```
GRADLE_OPTS="-Xmx2g" nice -n 19 ./gradlew --max-workers=2 --offline --rerun-tasks :test \
  --tests 'com.sigmastrain.aiplayermod.worldquery.WorldQueryRun9Test' \
  --tests 'com.sigmastrain.aiplayermod.worldquery.WorldQueryRun8Test' \
  --tests 'com.sigmastrain.aiplayermod.api.HttpApiServerWorldQueryRouteTest' \
  --tests 'com.sigmastrain.aiplayermod.worldquery.WorldQueryOffThreadTest' \
  --tests 'com.sigmastrain.aiplayermod.worldquery.WorldQueryCostTest'
63 tests completed, 1 failed  (rc=1)
WorldQueryRun9Test 7/1 fail (WorldQueryRun9Test.java:88), Run8 12/12, Cost 27/27, OffThread 6/6, Route 11/11
```

At `735021a` (`/tmp/rev-735021a-mine`):

```
./gradlew --max-workers=2 --offline :test --rerun-tasks \
  --tests '...WorldQueryRun9Test.a_pending_ring_is_waited_for_inside_the_bound_and_answers_when_it_settles'   ×3
run1 rc=0, run2 rc=0, run3 rc=0; XML tests="1" failures="0"
```

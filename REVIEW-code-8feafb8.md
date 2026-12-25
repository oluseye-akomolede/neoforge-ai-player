# Review: world_query run 9 code + §12e.1 saved-hit delta, round 2 — `8feafb8`

**Verdict: CHANGES NEEDED** (2 blockers)

- Rev: `8feafb8` (branch `minecraft-wt-deepseek`), range `dedd4ef..8feafb8` — `d892933` (WIP), `cd3a364` (run 9 §12e), `07a996a` (§12e.4 sweep), `735021a` (§12e.1 saved-hit policy + test), `8feafb8` (review B1/B2/N1 fixes).
- Round 1 (`REVIEW-code-735021a.md`, commit `0d18587`) raised B1 (pending-ring test wall-clock race), B2 (`fineFor` wired only on the route), N1 (`tasks.md` lacks the delta entry). All three are fixed in `8feafb8` (verified below).
- Reviewed at detached worktree `/tmp/rev-8feafb8-mine` (at `8feafb83023ac9f9a54f321bd02ef8da9b8a6bb3`).
- Validation at the rev: `openspec validate world-query-coarse-to-fine --strict` — valid, rc 0; `openspec validate --all --strict` — 38 passed / 7 failed of 45 (baseline).

## Round-1 findings: closed by `8feafb8`

- **B1 closed.** The pending-ring test now waits for the walk's posted requests (`postedSizeForTest()` seam, `QueryEngine.java:328-329` → `Requests.postedSize()`), starts a daemon ticker to drain the shared fine-read queue, then calls `store.tickBuild(60_000)` synchronously on the test thread; the walk bound is 1 s (no longer 400 ms) and the wait is asserted by `out.waitNs() > 0L` + built shell + nearest hit, not by a wall-clock `totalMs >= 60`. No sleep against the builder remains. Verified: `WorldQueryRun9Test` 9/9 on a clean single run at `8feafb8`, and the `--rerun-tasks` five-class run's Run9 tests were all green when the other failures re-ran isolated.
- **B2 closed.** `query(ServerLevel, …)` (`WorldQueryService.java:1529`) and `queryDirect(ServerLevel, …)` (`:1723`) now call `fineFor(level, targets)` like the HTTP route; the `matchedFine(level, targets)` live-only path is no longer reachable from a `ServerLevel` entry point. New test `a_hit_in_an_unloaded_chunk_is_answered_from_saved_data_and_marked_saved` drives the `fineFor(chunkLoaded, live, key, targets)` seam and asserts `fromSaved()` and JSON `"source": "saved"` on the target's `nearest`.
- **N1 closed.** `tasks.md` 9.8 records the saved-hit delta and the B1/B2 fixes.

## Blocker

### B1 — `CoarseQuery.FineMatch.isSavedBatch`'s default overflows `savedOut` and crashes the public `CoarseQuery.run`/`runMatched` API when a 8³ cell has 0 < n < 512 in-ring blocks

Deterministic, reproduced 2/2 at `8feafb8` (also present at `735021a`): the `--offline :test --tests 'com.sigmastrain.aiplayermod.worldquery.*'` package run — 129 tests, 5 failed — includes

```
WorldQueryCoreTest > budgeted_query_equals_unbudgeted_exhaustive_scan_on_fixtures() FAILED
    java.lang.ArrayIndexOutOfBoundsException: Index 448 out of bounds for length 448
        at com.sigmastrain.aiplayermod.worldquery.CoarseQuery$FineMatch.isSavedBatch(CoarseQuery.java:138)
        at com.sigmastrain.aiplayermod.worldquery.CoarseQuery.nearestInCellMatched(CoarseQuery.java:600)
        at com.sigmastrain.aiplayermod.worldquery.CoarseQuery.run(CoarseQuery.java:514)
        at com.sigmastrain.aiplayermod.worldquery.CoarseQuery.run(CoarseQuery.java:254)
        at com.sigmastrain.aiplayermod.worldquery.WorldQueryCoreTest.run(WorldQueryCoreTest.java:94)
        at com.sigmastrain.aiplayermod.worldquery.WorldQueryCoreTest.budgeted_query_equals_unbudgeted_exhaustive_scan_on_fixtures(WorldQueryCoreTest.java:487)
```

and the isolated rerun of the 5 failing tests (`WorldQueryCoreTest.pending_is_false…`, `Run6.during_concurrent_searches…`, `Run7.the_fine_read_drain…`, `Run9.a_saved_only_column…`, `WorldQueryCoreTest.budgeted_query…` — the first four pass alone, they are load-sensitive timing assertions) still fails it the same way: 5 tests completed, 1 failed, `ArrayIndexOutOfBoundsException at WorldQueryCoreTest.java:94`. The XML tally is `tests="2" failures="1"` for `WorldQueryCoreTest` after that rerun.

Root cause (introduced by `735021a`: `git show 07a996a:…/CoarseQuery.java | grep isSaved` has no match; `735021a` adds the default at `CoarseQuery.java:137` and the call at `:600`; round 1 ran Run9/Run8/Cost/OffThread/Route, not `WorldQueryCoreTest`):

- `nearestInCellMatched` builds `xs, ys, zs` with capacity **512** and fills only the first `n` entries (`CoarseQuery.java:580-594`); it then calls `fine.isSavedBatch(xs, ys, zs, new boolean[n])` — 512-length arrays paired with an `n`-length output (line 600).
- The default `FineMatch.isSavedBatch` loops `for (int i = 0; i < xs.length; i++) savedOut[i] = isSaved(xs[i], ys[i], zs[i]);` (`CoarseQuery.java:137-140`) — 512 writes into the length-`n` `savedOut`.
- Any cell whose ring-clipped block count `n` is `< 512` and has at least one confirmed hit crashes. The shells contain many such cells: for the R=64 ring from (0,0) alone, 33 of the 289 ring cubes are partial (`n` = 8 or 64); the ladder shells with `prev > 0` (e.g. 32→64) also have partial cells with `n` = 448 or 504, and the `budgeted_query…` fixture hits one with `n = 448` (index 448 / length 448).
- Reachable through the **public** API: `CoarseQuery.run` and `CoarseQuery.runMatched` are public and take a caller `FineMatch`; the `WorldQueryCoreTest.run` helper passes `world::fineAt`. Production Walks go through `QueryEngine.deferredFine` (which overrides `isSavedBatch`), so the route/behaviour walks don't hit the default — but `WorldQueryService.runBounded` is `static` package-private and `WorldQueryCostTest` drives `CoarseQuery.run` directly, and any other caller of the public `CoarseQuery.run(origin, …, FineMatch)` with a lambda hits the same crash.

Fix: pass the first `n` entries to `isSavedBatch` (`Arrays.copyOf(xs, n)` etc., or a helper taking `n`) and/or make the default loop `i < savedOut.length`; the batch contract should state the output length is authoritative. Add a regression test: a `FineMatch` lambda (default `isSavedBatch`) with a hit in a partial cell at a ladder shell (the `budgeted_query…` fixture already is one — it must go green).

### B2 — `deferredFine.isSavedBatch` (the production walk wrapper) drops every saved mark for partial cells

Related to B1 but a separate code path in the production walk (`QueryEngine.java:624-632`):

```java
@Override
public boolean[] isSavedBatch(int[] xs, int[] ys, int[] zs, boolean[] savedOut) {
    boolean[] src = lastSaved;
    if (src == null || src.length != savedOut.length) return savedOut;
    System.arraycopy(src, 0, savedOut, 0, savedOut.length);
    return savedOut;
}
```

`lastSaved` comes from `FineTask.awaitSaved()` on the 512-length arrays (`QueryEngine.java:601-602`, `FineTask` allocates `saved = new boolean[xs.length]` at `:157`), so `src.length == 512`. `nearestInCellMatched` asks `isSavedBatch(…, new boolean[n])`; whenever `n < 512` the length check fails and the method returns the zeroed `savedOut` — the hit's `fromSaved` becomes `false` and `WorldQueryJson.addSource` emits no `"source": "saved"`.

Consequence in a production walk: a saved-data hit in any ring-edge cell with `n < 512` is reported as a live hit (no source field), contradicting the delta's "a hit there is reported from saved data and marked `"source": "saved"`". The new saved-hit test uses cell (48, 0) whose `n = 512` (`(51,70,0)` in the unloaded column `(3,0)`), so the suite never exercises the mismatch. For a partial cell at R=64 from (0,0), e.g. `(64, 40)`, `n = 64`.

Fix: copy `Math.min(src.length, savedOut.length)` entries (the `FineTask` `saved` entries for `i >= n` are `false` anyway — `hits[i]` is false there — so a prefix copy is exact), and add a saved-hit test whose hit lies in a partial cell (`n < 512`), asserting `fromSaved()` is true when read from saved data.

## Non-blocking

- **N1 (test strength).** `a_hit_in_an_unloaded_chunk_is_answered_from_saved_data_and_marked_saved` asserts the unloaded column stays unloaded by membership (`world.unloadedColumns.contains(...)`), not by counting loads; a mutant that loaded the chunk would not redden that assertion on its own. Acceptable for now — the `chunkLoaded` predicate is the test double — but a load counter would be stronger.
- **N2 (line numbers drift).** `REVIEW-code-735021a.md` cited `WorldQueryService.java:1659-1660`/`:1715-1718`; at `8feafb8` the same constructs are at `:1662-1663` and `:1723` (the `8feafb8` diff adds lines above). No action; noted so a later citing review uses the `8feafb8` numbers.
- **N3 (docs).** `tasks.md` 9.8 now records the delta. Nothing else found.

## Verified sound at the rev

- Round-1 closures: B1 test rewrite deterministic (no sleep, synchronous `tickBuild`, 1 s bound, `waitNs() > 0`), B2 `fineFor(level, targets)` at `WorldQueryService.java:1529` and `:1723`, `tasks.md` 9.8 present.
- `waitForChange`/`publish`/`maskGen` ordering, §12e.2 shared per-tick budget, §12e.3 `applyQueueRequests` skips, §12e.4 cap settle + `putCapReachedPendingForTest` sweep test, §12e.5 route accounting (`recordSearchAccounting(0L, walkNs, …)`, `elapsedNs = 0`): unchanged from the round-1 verification and still passing in the 129-test package run (123 green).
- Saved-hit JSON: `WorldQueryJson.addSource` on `targets.<t>.nearest` and `shells[].nearest`, live hits carry no field; `FineTask` collects `saved[i]` beside the hit on the worker thread (`QueryEngine.java:228-231`); `fineFor`'s `isSaved` = `!chunkLoaded` (correct).
- `openspec validate world-query-coarse-to-fine --strict` at `8feafb8`: rc 0, valid; `--all --strict`: 38/7 of 45 baseline.

## Tests run (single gradle at a time, in `/tmp/rev-8feafb8-mine`)

```
# package run (authoritative tally)
GRADLE_OPTS="-Xmx2g" nice -n 19 ./gradlew --max-workers=2 --offline --rerun-tasks :test \
  --tests 'com.sigmastrain.aiplayermod.worldquery.*'
129 tests completed, 5 failed   (rc=1; BUILD FAILED in 8m 42s)

WorldQueryCoreTest > budgeted_query_equals_unbudgeted_exhaustive_scan_on_fixtures()  AIOOBE at :94   (B1, deterministic)
WorldQueryCoreTest > pending_is_false_for_a_built_shell_and_true_only_while_a_cube_waits()  AssertionFailed :106  (load)
WorldQueryRun6Test > during_concurrent_searches_server_thread_query_time_stays_within_the_budget()  :125  (load)
WorldQueryRun7Test > the_fine_read_drain_is_counted_in_query_ms_on_a_normal_tick_with_no_cubes_built()  :272  (load)
WorldQueryRun9Test > a_saved_only_column_answers_r64_common_block_without_loading_its_chunk()  :234  (load)

# isolated rerun of the 5 failing tests (one process)
5 tests completed, 1 failed   (rc=1; 3m 50s)
  WorldQueryCoreTest.budgeted_query… → ArrayIndexOutOfBoundsException at WorldQueryCoreTest.java:94 (B1 again)
  the other 4 passed (load-sensitive, not regressions)
```

The 4 load-sensitive failures ran on a VM at ~12 load on 12 CPUs; they pass in the isolated rerun and were green in the Run9-only run.

`openspec validate world-query-coarse-to-fine --strict` at `8feafb8`: valid, rc 0.

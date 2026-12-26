# Review: world_query run 9 code + §12e.1 saved-hit delta, round 3 — `82254c0`

**Verdict: PASS** (no blockers)

- Rev: `82254c0` (`82254c0f8f661d6d7092c457a84c0b378d9bd5e7`, branch `minecraft-wt-deepseek`), range `dedd4ef..82254c0` — `d892933` (WIP), `cd3a364` (run 9 §12e), `07a996a` (§12e.4 sweep), `735021a` (§12e.1 saved-hit policy + delta), `8feafb8` (round-2 fixes), `82254c0` (round-2 B1/B2 fixes + `tasks.md` 9.9).
- Round 2 (`REVIEW-code-8feafb8.md`, commit `207ec45`) raised B1 (`FineMatch.isSavedBatch` default overflowed `savedOut` with the 512-slot cell buffers → deterministic AIOOBE) and B2 (`deferredFine.isSavedBatch` dropped every saved mark in a partial cell). Both are fixed in `82254c0` (verified below).
- Reviewed at detached worktree `/tmp/rev-82254c0-mine` (at `82254c0f8f661d6d7092c457a84c0b378d9bd5e7`).
- Validation at the rev: `openspec validate world-query-coarse-to-fine --strict` — valid, rc 0; `openspec validate --all --strict` — 38 passed / 7 failed of 45 (baseline).

## Round-2 findings: closed by `82254c0`

- **B1 closed.** `CoarseQuery.FineMatch.isSavedBatch` default (`CoarseQuery.java:140-143`) now bounds its loop by `m = min(savedOut.length, min(xs.length, min(ys.length, zs.length)))` instead of `xs.length`. `nearestInCellMatched` (`:604`) passes the 512-slot cell buffers with `new boolean[n]`, so `m = n` and only the in-use positions are answered. The javadoc states the output length is authoritative. Verified: `WorldQueryCoreTest.budgeted_query_equals_unbudgeted_exhaustive_scan_on_fixtures` passes in the package run at `82254c0` and is green in isolation; mutating the two main-file hunks back to `8feafb8` (the original `for (i < xs.length)` and the length-equality return) reproduces the failure (`ArrayIndexOutOfBoundsException at WorldQueryCoreTest.java:94`).
- **B2 closed.** `QueryEngine.deferredFine.isSavedBatch` (`QueryEngine.java:625-635`) now returns when `src == null` and otherwise copies the shared prefix `m = min(src.length, savedOut.length)` (`src` = the task's 512-length `lastSaved`, `savedOut` = the length-`n` view). Prefix is the right alignment: `isSavedBatch` is called right after `isTargetBatch` with the same `xs, ys, zs` arrays, and `FineTask` answered both `hits[i]`/`saved[i]` for the same index `i`. Verified: new test `WorldQueryRun9Test.a_saved_hit_in_a_partial_cell_is_still_marked_saved` (`:323`) drives the real `fineFor` seam + real walk at R=64 from (0,0); the hit at (64, 64, 0) is in the partial cell `(64, y0, 0)` with `n = 8`, and the test asserts `fromSaved()` (`:361`) and JSON `targets.stone.nearest.source == "saved"`. With the two main-file hunks reverted to `8feafb8` this test is red (`AssertionFailedError at WorldQueryRun9Test.java:361`), matching the builder's failing-first report.
- **N1 (round 2) closed.** `tasks.md` 9.9 records the round-2 fixes and the failing-first evidence.

## Evidence at `82254c0`

- Single process, clean detached worktree, `GRADLE_OPTS="-Xmx2g" nice -n 19 ./gradlew --max-workers=2 --offline :test --tests 'com.sigmastrain.aiplayermod.worldquery.*' --rerun-tasks` → `BUILD SUCCESSFUL in 5m 25s`, rc 0. XML tally from `build/test-results/test`: **130 tests, 0 failures, 0 errors, 0 skipped** — Core 37, Cost 27, GhostLoad 25, IndexConcurrency 3, OffThread 6, Run6 5, Run7 5, Run8 12, Run9 10.
- Failing-first (my own mutation): checking out `8feafb8`'s `CoarseQuery.java` and `QueryEngine.java` over `82254c0` and running only the two covering tests → `2 tests completed, 2 failed`: `worldquery.WorldQueryCoreTest.budgeted_query_equals_unbudgeted_exhaustive_scan_on_fixtures` (`ArrayIndexOutOfBoundsException at WorldQueryCoreTest.java:94`), `worldquery.WorldQueryRun9Test.a_saved_hit_in_a_partial_cell_is_still_marked_saved` (`AssertionFailedError at WorldQueryRun9Test.java:361`). Files then restored to `82254c0` (`git status` clean).
- `git diff 8feafb8..82254c0 --stat`: 4 files — `CoarseQuery.java` (+10/−4), `QueryEngine.java` (+6/−3), `WorldQueryRun9Test.java` (+47), `tasks.md` (+1). `WorldQueryService`, `WorldQueryJson`, `spec.md`, `design.md` identical to `8feafb8` (reviewed round 2, PASS on spec).

## Non-blocking notes

- The new partial-cell test checks the unloaded column by membership in `unloadedColumns` (like the round-2 saved-hit test), not by a load counter — acceptable; the walk path never calls `level.getChunk` (the `loadedFor` predicate is consulted, and `liveFine` is only reached through `world.fineAt` when the predicate says loaded).
- The timing-sensitive saved-only/pending tests in `WorldQueryRun9Test` passed at `82254c0` in the 130-test package run on a quiet VM; they remain load-sensitive by construction (a walk bound is wall-clock), as noted in round 2.
- Round-3 commit message says the new test is "RED at 8feafb8 code … at WorldQueryRun9Test.java:361"; my mutation reproduced it at the same line (`:361` is `assertTrue(tr.nearest().fromSaved(), …)` — the assertion that fails first; the JSON `source` assertion is at `:362-364`).

## Checked and sound at `82254c0`

- §12e.1 waiting (`waitForChange`/`changed`/`publish`/`maskGen` ordering), §12e.2 shared 2 ms tick budget, §12e.3 `applyQueueRequests` skips, §12e.4 read-cap settle + sweep test, §12e.5 route accounting, `WorldQueryJson.addSource` on targets and shells, `Hit.fromSaved` + `FineTask.saved` marks — unchanged since `8feafb8`, re-verified at this rev.
- `fineFor` is wired on `query(ServerLevel, …)`, `queryDirect(ServerLevel, …)` and the HTTP route; `isSaved` returns `!chunkLoaded` (the saved path is taken exactly for unloaded chunks).
- `openspec validate world-query-coarse-to-fine --strict` valid at the rev; `tasks.md` 9.8/9.9 present.

## Recommendation

PASS. No follow-on required from the reviewer side.

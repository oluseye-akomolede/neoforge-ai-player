# Code review: world-query-coarse-to-fine at ae1d2e7 — CHANGES NEEDED

Row: qitem-20261223100341-83a62df4a2c6e55a
Rev: ae1d2e7 (parent eed82e1; range da4f891..ae1d2e7: 8 files, +654/-18)
Scope: code implementing the spec delta `da4f891` (review 02d5144, PASS): tasks 5.2–5.6 — published coarse-mask snapshot, walk off the server thread, deferred fine reads, 503 reason, `query_ms`/`walk_ms` split, tests + mutants.

Verdict: **CHANGES NEEDED.** One blocker: the off-thread walk lost the stale-while-revalidate re-verify. The snapshot the walk reads carries no freshness, and the live `WorldQueryStore.cube()` re-queue no longer runs on any production query path, so a cube past `REVERIFY_TICKS` (100 ticks) is never rebuilt unless a block-change `markDirty` fires. That drops the "`lastVerified` older than 100 ticks" half of the spec scenario (`bot-behaviors/spec.md:89`). The snapshot design itself is sound: the walk never touches the live store, fine reads run on the caller's server thread, and B1/B2 of the earlier review are pinned by tests. One non-blocking concurrency note in §4.

## 1. B1 — the off-thread walk never re-verifies a stale cube (blocker)

Before this rev the only re-verify trigger was inside live `WorldQueryStore.cube()` (`WorldQueryStore.java:257`):

```java
if (!fresh(e, clock.tick())) {
    queue(k, e.targets);   // stale-while-revalidate: the mask below still answers
}
```

`fresh()` (`:191`) is called only there. At ae1d2e7 every production query goes through `WorldQueryService.query(...)` → `queryStoreOffThread(...)` (`WorldQueryService.java:1273, 1295`) → `QueryEngine.run(...)`, whose provider reads only the published snapshot: `snap.cube(cx, cy, cz, ts)` (`QueryEngine.java:96`), `snap.pending(...)` (`:100`). The snapshot's `Mask` record is `Mask(String[] targets, CoarseCube cube, boolean pending)` (`WorldQueryStore.java:369`): it has no build tick and no freshness state. `MaskSnapshot.cube()` (`:397-405`) returns `m.cube()` whenever the mask is answerable, and never queues. Nothing else re-verifies: I found no other call to `fresh()` and no sweep in `tickBuildNanos`. `requeueUnknownCubes` only handles new information (a landing saved-data read), and `WorldQueryEvents` only handles block changes it hears about. The class comment (`WorldQueryStore.java:12-15, 25`) states this contract directly: "a cube older than `REVERIFY_TICKS` is re-built in the background; its current mask keeps answering while the rebuild waits, stale-while-revalidate", and "a re-verify (past the stamp) queues the rebuild but does not make the cube pending".

Why it matters: the spec scenario at `openspec/changes/world-query-coarse-to-fine/specs/bot-behaviors/spec.md:89` says the coarse mask is re-verified on "dirty chunk or `lastVerified` older than 100 ticks". The first half still works (`markDirty` → `dirty` → snapshot pending → the walk requests the rebuild). The second half no longer exists on any production query path. Only `runBounded` (`WorldQueryService.java:1329-1332`, a test seam) still calls live `store.cube(...)`. Design §11 itself says the walk should queue a cube that is "not built yet or is dirty/stale" (`design.md:432`), and that the server thread applies the requests "through the existing `store.cube(...)`/`pending(...)`". The implementation's `applyQueueRequests` (`WorldQueryStore.java:487-503`) only writes to `queued` and never hits `fresh()`.

Evidence (detached tree `/tmp/rev-ae1d2e7`, clean; probe log `/tmp/rev-ae1d2e7-probe.log`, JUnit XML output):

- Probe on the clean rev: drive `store.tickBuildNanos` to whole, `clock` to 101 (> `REVERIFY_TICKS`), then query through production `queryStoreOffThread` (the same call the route and direct behaviour paths make): `queueDepth()` stays **0** after the stale query — the stale cube is answered from the snapshot and never re-queued.
- Same probe calling live `store.cube(...)` on the same stale store: `queueDepth()` becomes **1734**. So the live path re-queues, the snapshot path does not.
- The probe was a scratch test in the detached tree, removed afterwards; the tree was `git status` clean before and after.

Fix direction (builder's choice): carry the build tick (or a `stale` flag) in the snapshot `Mask`, and have the walk return a re-verify request for a stale mask, applied on the server thread through the same `applyQueueRequests` path. Or have the caller's server-thread apply step call live `store.cube(...)` for the requested keys so `fresh()` runs there. Add a failing-first test: build a cube, advance the clock past `REVERIFY_TICKS`, run `queryStoreOffThread`, assert the cube is queued again (the probe above is that test).

## 2. Verified on the clean rev (no blocker)

What I re-checked against the bytes at ae1d2e7:

- **The walk never touches the live store**: `QueryEngine.run` reads `store.maskSnapshot()` (`:197`), and the provider and pending probe call only the snapshot (`:95-100`). No live `store.cube` / `store.pending` on the worker. Mutant M-C (worker calls live `store.cube` / `store.pending`) reddens `the_walk_never_mutates_the_store_off_the_server_thread` (`WorldQueryOffThreadTest.java:82`, pin at `:113`): 5 tests completed, 1 failed (`/tmp/rev-ae1d2e7-mC.log`).
- **The snapshot is immutable**: `publish()` builds a fresh `MaskSnapshot` from `built` / `queued` and swaps the volatile (`WorldQueryStore.java:450`, build at `:467`, volatile at `:431`). The walk reads only that instance.
- **Fine reads run on the caller's server thread**: the worker posts a request to the `FineChannel` (`QueryEngine.java:223` `waitingOnFine`). The caller's own task runs `channel.pumpOne(fine)` (`:231`) inside its wait, so a hit still answers synchronously inside the bound.
- **Cut-off is still a cut-off, never "none"**: `QueryEngine.run` returns `Outcome(null, …, inProgress)` when `aborted || answer == null || answer.cutOff()` (`:255-259`). `inProgress` is set at expiry only when a fine read was posted (`:223`), which matches the spec's "a walk waiting on a deferred fine read is in-progress" (`spec.md:300-302`).
- **The 503 reason**: `api/HttpApiServer.java:2386, 2393-2394` reads `WorldQueryService.get().lastQueryInProgress()` (`:2393`) and throws `BoundedWait.Timeout(400, inProgress ? "in_progress" : "cut_off")` (`:2394`). `BoundedWait.Timeout` defaults to `"cut_off"` for other bounded routes (`BoundedWait.java:47-58`).
- **M-A** (walk runs on the server thread: the worker's fine/coarse stays inline): reddens `the_walk_never_mutates_the_store_off_the_server_thread` (`WorldQueryOffThreadTest.java:82`) (`/tmp/rev-ae1d2e7-mutA.log`, 5 tests, 1 failed). **M-B** (`inProgress = false` at expiry): reddens `the_route_503_names_in_progress_when_a_fine_read_was_pending_at_expiry` (`WorldQueryOffThreadTest.java:156`) (`/tmp/rev-ae1d2e7-mutB.log`, `/tmp/rev-ae1d2e7-mutB2.log`, 5 tests, 1 failed).
- **M-D survives** (snapshot `pending` always false): `/tmp/rev-ae1d2e7-mutD.log` (OffThreadTest, 5 tests, BUILD SUCCESSFUL) and `/tmp/rev-ae1d2e7-mD.log` (`worldquery.*`, 97 tests, BUILD SUCCESSFUL). Reason, not a hole: `MaskSnapshot.cube()` returns null on `m.pending()` (`:401`), so the walk reads a pending shell via `cube == null`. The `pending()` probe matters only when `cube != null`, and then `m.pending()` is false by construction. The mutant removes a redundant branch; it is a dead path, not an untested defect.

## 3. Mutants and tests run at ae1d2e7

- `WorldQueryOffThreadTest` (5 tests) clean: BUILD SUCCESSFUL (`/tmp/rev-ae1d2e7-offthread.log`, 2m06s, including `:compileJava` / `:compileTestJava`).
- Suite filter `worldquery.*` + `HttpApiServerWorldQueryRouteTest` + `BoundedHandlerTest` + `BoundedWaitTest` + `MineBehavior*` + `WideSearchBehavior*`: BUILD SUCCESSFUL, 4m10s (`/tmp/rev-ae1d2e7-suite.log`).
- One earlier `worldquery.*` run (`/tmp/rev-ae1d2e7-wq.log`, 106 tests) failed 1: `WorldQueryCoreTest.json_is_compact_and_under_the_16384_byte_cap_for_8_targets` at `WorldQueryCoreTest.java:106` (`build queue did not drain in 8 s`, a wall-clock-bound `buildAll(5000)`). Re-run alone on the clean rev: BUILD SUCCESSFUL 19s (`/tmp/rev-ae1d2e7-recheck.log`). Load-induced flake, not a defect of this rev.
- Mutants: M-A, M-B, M-C die (§2); M-D survives as a dead branch (§2).
- `openspec validate world-query-coarse-to-fine --strict`: valid, rc 0 (in `/tmp/rev-ae1d2e7`).
- `openspec validate --all --strict`: 38 passed / 7 failed (45), the known baseline.
- Diff scope `da4f891..ae1d2e7`: `tasks.md`, `BoundedHandler.java`, `BoundedWait.java`, `HttpApiServer.java`, `QueryEngine.java` (+261), `WorldQueryService.java`, `WorldQueryStore.java` (+129), `WorldQueryOffThreadTest.java` (+180). No live-spec edit.

## 4. Non-blocking

- **`lastQueryInProgress` is a shared volatile**, read by the HTTP handler thread (`api/HttpApiServer.java:2393`) after `worldQueryJoin` (`:2472`) returns null, and written by every `queryStoreOffThread` (`WorldQueryService.java:1306`), including the direct behaviour path on the tick thread. Two concurrent HTTP requests, or a concurrent behaviour query, can overwrite the value between the server-thread task finishing and the handler reading it. The 503 then names the wrong reason (`cut_off` vs `in_progress`). The label is the only thing affected and the race window is short. A cleaner shape is to carry the reason in the future's result (an `Outcome`-carrying `CompletableFuture`) instead of a service field.
- **Unsynchronised `Requests.queue` at cut-off**: after `channel.cancel()` the worker keeps walking until its own bound (`CoarseQuery.run` starts its clock inside the worker, slightly after the caller's `waitStart`), and can still call `reqs.queue(...)` on the plain `LinkedHashMap` while the caller iterates `requests.entrySet()` in `applyQueueRequests` (`QueryEngine.java:250`). A `ConcurrentModificationException` would be swallowed by the `catch (RuntimeException ignored)` (`:251-254`), losing some queue requests for the next query (best-effort, retried on the next query). Not observed in a run; noted from the code. Guarding the map with the channel lock, or snapshotting the map before iterating, would close it.

## Verdict

**CHANGES NEEDED.** The off-thread walk reads only the snapshot, fine reads run on the caller's thread, and the 503 reason and accounting split land as specified. The re-verify from `lastVerified` older than 100 ticks is gone from the production query path: the snapshot `Mask` has no freshness, and live `cube()`'s `!fresh(...)` re-queue no longer runs there. A stale cube is answered from the snapshot and never re-queued (probe: `queueDepth()` 0 off-thread vs 1734 live). Restore the re-verify in the snapshot/apply path and add the probe as a test.

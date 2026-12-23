# Review — world-query-coarse-to-fine run 8 spec delta round 3 (`3957e2e`)

**Verdict: CHANGES NEEDED** — one blocker (the errored-column retry has no driver once queries stop, so the delta's own "pending falls to 0 after queries stop" and the cap-settle are unreachable without a live walk); three non-blocking notes.

- Rev: `3957e2e` (branch `minecraft-wt-deepseek`, pushed); diff since round 2 `76daa43` is openspec only (+141/−68 in the three change files; no code, no live spec).
- Queue row: `qitem-20261223190141-2c48e601d7764399` (run-8 lead row `qitem-20261223165932-1d4997c30db1b542`).
- Validated in a detached worktree at the rev: `openspec validate world-query-coarse-to-fine --strict` valid (rc 0); `--all --strict` 38 passed / 7 failed of 45 (the baseline).

## What round 3 changes (verified at `3957e2e`)

- **12d.1 churn** — the root-cause account matches the code: `tickUnguarded` iterates `activeWalks` and calls `QueryEngine.applyRequests(store, walk)` for every non-done walk every tick (`WorldQueryService.java:1088-1096`, active set `:74`, `startStoreOffThread` `:1448-1458` with `boundMs` dropped and `0L` passed at `:1457`); the walk's `Requests.queue` is append-only (`QueryEngine.java:50-77`); `applyQueueRequests` (`WorldQueryStore.java:539-556`) re-queues with no check against `built`; `tickBuild` removes the built key from `queued` (`:595-606`: `it.remove()` before build). Reasons' call sites resolve: `dirty` `WorldQueryStore.java:250`, `walk-requested` `:242`/`:269`/`:539`/`:749`, `unknown-landed` `:713` (`requeueUnknownSliced`), `re-verify` `:273`.
- **12d.2 drain pace** — `FineReadQueue.drain` already runs to `FINE_READ_MS_PER_TICK` (`WorldQueryService.java:54` `= 2.0`, drain at `:1076`); `deferred` posts one `FineTask` and awaits (`QueryEngine.java:288-302`); `CoarseQuery.nearestInCellMatched` (`:427-442`) and `boundNs` (`:225`) are as the delta cites.
- **12d.2 walk bound** — the block is in code: `startStoreOffThread` receives `boundMs` and passes `0L` to `QueryEngine.start`. `DIRECT_BOUND_MS = 50` (`WorldQueryService.java:1344`), `ROUTE_BOUND_MS = 400` (`:1352`), `WORLD_QUERY_CAP_MS = 400` (`HttpApiServer.java:130`). The route's await is `walk.future().get(WORLD_QUERY_CAP_MS, …)` and the timeout reason comes from `walk.expire()` (`:2397-2414`); `Walk.expire()` returns in-progress only for a posted, undrained, unanswered fine task (`QueryEngine.java:209-220`).
- **12d.3 errored read** — `COLUMN_RETRY_TICKS = 100` and `MAX_COLUMN_READ_ATTEMPTS = 3` now carry values; logging once per cause and the cap are stated.
- Scenario titles are all unique; the lead's run-9 checks each map to a scenario (common block near spawn `:553`, walk ends after queries stop `:561`, pending reaches 0 in `:534`, built cube not re-queued in `:534`, 512-read cell in `:543`).

## B1 (blocker) — the errored-column retry has no driver once queries stop; "pending falls to 0" and the cap-settle cannot happen without a live walk

The two round-3 mechanisms interact and leave the errored column with no way forward:

1. **The skip removes the re-add churn that otherwise drove rebuilds.** `applyQueueRequests` "skips a key whose `built` entry is fresh and covers the requested targets" (`spec.md:519-520`, `design.md:812-817`). A cube holding an errored column is in `built`, fresh (for `REVERIFY_TICKS = 100` ticks) and covers its targets — so a live walk's request is a no-op. After 100 ticks the cube is stale, so a live walk's request would be queued again and the rebuild would retry — but only while a walk exists.
2. **Nothing outside a walk re-queues it.** At `3957e2e`: `cube()` returns null for a cube with unknown columns and does not queue (`WorldQueryStore.java:258-266`); `staleTargets` returns null for a pending mask (`WorldQueryStore.java:448`), and a mask is pending for unknown columns (`isPendingState` `:523`: `e.staleUnknown || e.cube.hasUnknownColumns()`); `requeueUnknownSliced` re-queues only on a *landed* read (`:713`), and an errored read lands nothing; there is no tick sweep over stale cubes. So with queries stopped, the cube holding an errored column is never rebuilt — the retry ("a later build of a cube holding that column", `spec.md:474-475`, `design.md:838-840`) never runs, the column stays PENDING (never reaches the cap of 3, never settles UNREADABLE), and the cube stays pending (`isPendingState` `:523`).

That contradicts the same requirement's own sentence "After queries stop, no walk stays alive and `pending` SHALL fall to 0 with no block changes" (`spec.md:531-532`) and its scenario "`pending` falls monotonically to 0 after queries stop" (`:540-541`). The run-8 measurement the lead cited has `pending_unknown` 1-2 at idle — that floor is exactly the errored column, and none of 12d.1/12d.3 removes it.

**Fix direction (pick one and say it in the design, the requirement, the scenario and the task):**
- (a) Make the retry tick-driven: after `COLUMN_RETRY_TICKS` ticks on the tick clock, the tick re-queues any cube holding a column that errored (`attempts < MAX_COLUMN_READ_ATTEMPTS`), independent of any query — then the cap settles UNREADABLE and `pending` falls to 0 at idle; or
- (b) Keep the retry build-driven and restate the idle claim: an errored column holds its cube pending until the next build of that cube (which needs a query or a dirty event), and drop "`pending` SHALL fall to 0 after queries stop" (it cannot for an errored column).

Either way, check the wording of the errored-read scenario (`spec.md:487-496`), which currently presupposes "a later build … runs after `COLUMN_RETRY_TICKS = 100` ticks" without saying what produces that build.

## Non-blocking

- **N1 — name the route's bound constant.** The requirement says the route's bound is "the configured api-http handler await" and the direct path's is `DIRECT_BOUND_MS` (`spec.md:527-528`). The route passes `ROUTE_BOUND_MS = 400` (`WorldQueryService.java:1352`) to `startStoreOffThread` and awaits `WORLD_QUERY_CAP_MS = 400` (`HttpApiServer.java:130`). Name `ROUTE_BOUND_MS` (or say it equals `WORLD_QUERY_CAP_MS`), as the direct path's `DIRECT_BOUND_MS` is named.
- **N2 — the "pruned `Requests` map" has no stated mechanism.** `design.md:816-818` says "`Requests` … prunes a key once it is applied and the cube is fresh; the walk's per-tick hand-back is bounded to the keys whose state changed". The walk reads an immutable snapshot and cannot observe that the cube is fresh now; say who tells it (e.g. `applyQueueRequests` returns the skipped keys and the walk drops them, or the hand-back sends only the keys whose requested target set changed since the last hand-back). Task 8.5 repeats the wording without a mechanism.
- **N3 — the "(400 ms)" literal in the scenario.** `spec.md:557-558` writes "inside the configured api-http handler await (400 ms)". The api-http delta elsewhere says the await is the single configured timeout value, not a per-route literal; either drop the literal or say it is the one configured value.

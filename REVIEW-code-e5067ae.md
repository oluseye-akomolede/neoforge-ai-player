# Code review — world-query send-back fixes 1–4 at e5067ae

Row: qitem-20261222110044-da3c3c6df6fe875c
Rev: e5067ae (delta since last code PASS 94396a8; spec delta f7fff05)
Verdict: **CHANGES NEEDED** — one correctness blocker on the new route cap, one unpinned
spec obligation on the direct behaviour path.

## Scope reviewed

`git diff 94396a8..e5067ae` — 11 files, +1274/−59:

- `openspec/changes/world-query-coarse-to-fine/specs/bot-behaviors/spec.md` (+99)
- `BoundedHandler.java` (+7/-), `HttpApiServer.java` (+87), `CoarseCube.java` (+47),
  `CoarseQuery.java` (+260), `WorldQueryService.java` (+61), `WorldQueryStore.java` (+75/-)
- new tests: `HttpApiServerWorldQueryRouteTest` (6), `WorldQueryCostTest` (8),
  `WorldQueryIndexConcurrencyTest` (3); `WorldQueryCoreTest` +11 (Settled bullet follow-through)

`openspec validate world-query-coarse-to-fine --strict` rc 0.

Affected suite at the rev, clean: `WorldQueryCallerTest` 11, `WorldQueryCoreTest` 35,
`WorldQueryCostTest` 8, `WorldQueryIndexConcurrencyTest` 3,
`HttpApiServerWorldQueryRouteTest` 6 — 63 tests, 0 failures, rc 0.

## What the send-back asked for, and what the code does

1. **Per-shell re-issue / single query** — closed since 94396a8: `shellQueryFor`/
   `issueQuery` issue one query per search; later shells read the stored answer
   (`ShellGeometry` + `WideSearchBehavior`/`MineBehavior` unchanged here).
2. **Caller tests** — `WorldQueryCallerTest` (11) present and green since 94396a8.
3. **Read-cost bound** — `CoarseCube.zlibBytes` cache + `DEFLATES` counter; `WorldQueryCostTest`
   and `WorldQueryIndexConcurrencyTest` added at this rev.
4. **Input robustness / index snapshot** — `WorldQueryStore.Snapshot` volatile publish;
   route reads `dimension`, 400/413/500 paths; `HttpApiServerWorldQueryRouteTest` added.

## Blockers

### B1 — The 400 ms route cap answers HTTP 500, not the documented 503

`handleWorldQueryInner` throws `new BoundedWait.Timeout(WORLD_QUERY_CAP_MS)`
(`HttpApiServer.java:2380`) on the `answer == null` road, and `boundedJoin(future,
WORLD_QUERY_CAP_MS)` (`:2376`) throws `BoundedWait.Timeout` directly when the future does
not complete in 400 ms. `Timeout extends RuntimeException`, and the outer
`handleWorldQuery` wraps the inner call in

```java
try {
    handleWorldQueryInner(exchange);
} catch (IOException e) {
    throw e;
} catch (RuntimeException e) {      // :2273 — swallows BoundedWait.Timeout
    worldQueryFailure(exchange, e); // 500 {"error":"internal_error"}
}
```

so the `Timeout` is turned into a 500 `internal_error` before `BoundedHandler`'s own
`Timeout` catch (the 503 writer) ever sees it. Production `joinTimeoutMs` is 10,000 ms
(`HttpApiServer(port, apiKey, heartbeat)` default), so the 400 ms cap is the one that
fires first, inside the wrapper.

The delta requires the opposite — "The 400 ms cap is enforced" (`spec.md:144-147`):
"the route answers the documented HTTP 503 error body (never a 200 with a partial body)",
and `spec.md:45`/`:95` price the caller fallback on that 503. I proved it with a probe
in the rev worktree: a handler that throws `BoundedWait.Timeout` through
`handleWorldQuery` returned status **500** (`PROBE_STATUS=500`). The route test
(`HttpApiServerWorldQueryRouteTest`) never drives `handleWorldQuery`'s catch on a
`Timeout` — it only unit-tests `BoundedWait.await` directly, which is why this is green.

Fix: rethrow `BoundedWait.Timeout` out of `handleWorldQuery` (or answer the 503 there
with the same body), and add a route test that exercises the cap path through
`handleWorldQuery`.

### B2 — The direct behaviour path's 50 ms bound is unpinned by any test

`WorldQueryService.DIRECT_BOUND_MS = 50` (`WorldQueryService.java`), applied by the 4-arg
`query(level, x, z, radius, targets)` overload the two behaviour callers
(`WideSearchBehavior`, `MineBehavior`) use. The delta's "World Query Read Cost Is
Bounded" requirement says the direct behaviour path is time-bounded ("One call reads built
masks in ≤ 50 ms on the server thread at 4 targets"). **Mutant A**: set `DIRECT_BOUND_MS`
to `0` (the `boundMs == 0` "no bound" sentinel in `CoarseQuery`). The five affected
classes ran **green, rc 0** — no test references `DIRECT_BOUND_MS` at all
(`grep -rn DIRECT_BOUND_MS src/test` → no matches). The bound is dead code from the
tests' point of view; a regression removing it would ship silently.

Fix: a cost test that calls the 4-arg overload (or asserts the behaviour caller issues a
bounded query), red-on-mutant for `DIRECT_BOUND_MS`.

## Mutation checks that did bite (so the fixes otherwise hold)

- **M1, deflate cache**: `zlibBytesAll()` made to deflate per call → `WorldQueryCostTest`
  3 failures. Killed.
- **M2, store snapshot publish**: `publish()` made a no-op → `WorldQueryIndexConcurrencyTest`
  2 failures. Killed.
- **M3, nearest-first settle/stop**: mutated the settle/`lastReaching` stop → 1 failure.
  Killed.

## Verified sound at the rev

- `CoarseCube`: `hasBit(t, cell)`, `zlibBytes` cache, `DEFLATES` counter, `cachedBytesAll`.
- `CoarseQuery`: `Cand` with `minCellD2`/`maxCellD2`, nearest-first loop with the
  `lastReaching` stop, `nearestInCell` ring scan, `better` (dist, x, z, y).
- `WorldQueryStore`: volatile `Snapshot(cubes, pending, bytes)`, `publish()` on each
  mutation, `pending()` rewrite (dirty/rebuildPending/queued-target checks), `cube()` reads
  `e.dirty` before the covers check.
- `WorldQueryService`: registry-id `Block[]` fast path, `cutOff() ? null : answer`,
  `maskSummary` from `s.snapshot()`.
- Route: 400 on bad dim/targets, 413 over cap, 503 from `BoundedHandler` on
  `Timeout` escaping, 500 on unexpected error — the 500 wrapper is the B1 problem only.

## Non-blocking notes

- `decideShell` reads `unloaded`/`mixed` from `targets[0]` only (was noted at 94396a8).
- The route test unit-tests `BoundedWait` and the handler's 400/413 branches but not the
  `Timeout` road end-to-end (B1).
- Cost test's 50 ms is measured as the `DIRECT_BOUND_MS` value, not on a timed call.

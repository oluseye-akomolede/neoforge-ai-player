# Code review — world-query blocker fixes B1/B2 at 1fe0285

Row: qitem-20261222114604-c224692979d1c392 (and duplicate qitem-20261222114606-e3a8dd777ae4309a)
Rev: 1fe0285 (delta e5067ae..1fe0285, 5 files, +264/−24)
Verdict: **PASS** — both blockers closed and mutation-pinned.

## Delta

`git diff e5067ae..1fe0285 --stat`:
```
.../aiplayermod/api/HttpApiServer.java            | 95 ++++++++++++++++++---
.../aiplayermod/worldquery/CoarseQuery.java       | 16 +++-
.../aiplayermod/worldquery/WorldQueryService.java | 52 +++++++++---
.../api/HttpApiServerWorldQueryRouteTest.java     | 63 ++++++++++++++
.../aiplayermod/worldquery/WorldQueryCostTest.java| 62 ++++++++++++++
5 files changed, 264 insertions(+), 24 deletions(-)
```
openspec delta unchanged since f7fff05; `openspec validate world-query-coarse-to-fine --strict` rc 0.

Affected suite at the rev (clean, Gradle, rc 0): HttpApiServerWorldQueryRouteTest 8,
WorldQueryCoreTest 35, WorldQueryCostTest 10, WorldQueryIndexConcurrencyTest 3,
WorldQueryCallerTest (`brain.behavior`) 11 — 67 tests, 0 failures, 0 errors.

## B1 — closed: the 400 ms cap now reaches BoundedHandler's 503

`handleWorldQuery` catch order is `IOException` → `BoundedWait.Timeout` (rethrow) →
`RuntimeException` (worldQueryFailure 500) (`HttpApiServer.java:2279-2290`). Both cap
roads throw `Timeout` inside `handleWorldQueryInner`: `worldQueryJoin(future)` (the 400 ms
bounded join, `:2386`) and the `answer == null` road (`:2390`). The new
`catch (BoundedWait.Timeout e) { throw e; }` hands them to `BoundedHandler`, which writes
the 503 naming `e.timeoutMs()` (400). `boundedRoute` is the production wrapper
(`registerBounded` now calls it), and `handleWorldQueryInner` calls the new
`dispatchWorldQuery` seam, so the test drives the production path.

Tests: `the_route_cap_timeout_reaches_BoundedHandler_as_503_naming_400ms` (a handler
throwing `Timeout(400)` through `boundedRoute` → 503 with `"timeout_ms": 400`) and
`handleWorldQuery_lets_the_cap_timeout_reach_BoundedHandler_as_503_never_500` (subclass
whose `dispatchWorldQuery` throws `Timeout(WORLD_QUERY_CAP_MS)`, driven through the real
`handleWorldQuery` + `boundedRoute` → 503, body lacks `internal_error`; plus an
unexpected `IllegalStateException` → 500 `internal_error`).

My mutant M1: remove the `catch (BoundedWait.Timeout e) { throw e; }` block (Timeout
falls into the `RuntimeException` catch → 500). Route test failed:
`handleWorldQuery_lets_the_cap_timeout_reach_BoundedHandler_as_503_never_500 ==>
expected <503> but was <500>`. Killed. Restored md5-verified.

## B2 — closed: DIRECT_BOUND_MS is pinned

`WorldQueryService`: the 4-arg `query(level, x, z, radius, targets)` passes
`DIRECT_BOUND_MS`; the 6-arg overload normalises through `directBoundMs(boundMs) =
boundMs > 0 ? boundMs : DIRECT_BOUND_MS` (a zero/negative bound is never "no bound" on
the behaviour path); `runBounded(...)` is the package-private seam both call.
`CoarseQuery.run` checks the spent bound and returns a cut-off answer before any shell
read (`stats.shell()` 0, `blockReads` 0). Tests: `an_already_spent_bound_is_checked_
before_the_shell_ladder_is_selected` and `the_direct_behaviour_path_is_always_time_bounded`
(asserts `DIRECT_BOUND_MS > 0`, `directBoundMs(0)`/`(-1)` → `DIRECT_BOUND_MS`, explicit 25
kept, and a ticker past `DIRECT_BOUND_MS` makes `runBounded` return null).

My mutants: M2 `DIRECT_BOUND_MS = 0` → cost test failed on
`the direct behaviour path has a positive default bound: 0 ==> expected <true> but was
<false>`. M2b `directBoundMs` returns `boundMs` unchanged → same test failed. Both
killed. Restored md5-verified.

## What did bite (the rest of the fixes still hold)

- M1 (B1, Timeout rethrow removed) → 1 route failure. Killed.
- M2 (B2, DIRECT_BOUND_MS = 0) → 1 cost failure. Killed.
- M2b (B2, directBoundMs passthrough) → 1 cost failure. Killed.

## Verified sound at the rev

- `handleWorldQueryInner` calls `dispatchWorldQuery` (production path), whose two cap
  roads throw `BoundedWait.Timeout`; `BoundedHandler` reports `timeout_ms` from
  `e.timeoutMs()` (falls back to joinTimeoutMs).
- `registerBounded` → `boundedRoute` → `BoundedHandler` (joinTimeoutMs default 10,000 ms
  in the production 3-arg constructor, so the 400 ms cap is the one that fires).
- `WorldQueryService.query` overloads: 4-arg → `DIRECT_BOUND_MS`; 6-arg → `directBoundMs`;
  both → `runBounded` → `CoarseQuery.run`.
- `CoarseQuery.run` spent-bound check returns a cut-off `Answer` with empty results and
  `cutOff = true`.

## Non-blocking notes

- `CoarseQuery.run` computes `int[] shells = ShellGeometry.shellSequence(startRadius)`
  before the spent-bound check (the comment says "built inside the bound so a spent bound
  is checked before the ladder is selected" — the check runs after the sequence is
  allocated). The allocation is tiny; the test asserts 0 shells scanned / 0 block reads,
  which holds. Comment slightly inaccurate.
- `WorldQueryCallerTest` lives in `com.sigmastrain.aiplayermod.brain.behavior`, not
  `worldquery` — a `--tests ...worldquery.WorldQueryCallerTest` filter matches nothing and
  Gradle silently skips it (cost me one filtered run; nothing to fix in the code).
- The `dispatchWorldQuery` subclass test bypasses `worldQueryJoin`/`queryFuture`; the
  separate `TimeoutHandler` test covers the wrapper, and `handleWorldQuery`'s catch is the
  same code for both roads. Acceptable; an end-to-end fake-server test would be stronger
  still.

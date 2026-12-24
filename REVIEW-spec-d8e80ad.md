# Review — run 9 spec delta at `d8e80ad`

- **Rev:** `d8e80ad` (`openspec: run 9 spec delta ...`), parent `6558e09`.
- **Row:** `qitem-20261224051241-4082398fcb3d9180`
- **Verdict: CHANGES NEEDED** — one blocker (B1) and two clarifications.

## Range and validation (detached worktree at `d8e80ad`)

- `git show --stat d8e80ad`: 3 files, +246/−0 — `design.md` (+109, §12e.1–12e.5), `specs/bot-behaviors/spec.md` (+127, five ADDED requirements), `tasks.md` (+10, section 9 with tasks 9.1–9.7 unticked). No code, no live spec.
- `openspec validate world-query-coarse-to-fine --strict` → valid, rc 0.
- `openspec validate --all --strict` → 38 passed, 7 failed (45) — the baseline, unchanged.
- Requirement titles added at `spec.md:621, 660, 684, 713, 732`; none duplicates an existing title (the 8 requirement headers listed above them are distinct).

## B1 (blocker) — 12e.1's settle signal has no name and no home in the code

Design §12e.1 (`design.md:1012-1014`) and requirement `spec.md:623-629` say the
walk worker "parks on the store's settle signal (posted by the tick that changed
the store)" and re-reads a fresh `MaskSnapshot`. Task 9.2 (`tasks.md:76`) says
the same ("posted on every published change").

At `d8e80ad` there is no such signal anywhere in the store or engine:
`grep -n "settle signal\|settleSignal\|lastChange\|changeSignal\|volatile"` over
`WorldQueryStore.java`, `CoarseQuery.java`, `QueryEngine.java` finds only the
existing `maskSnapshot` / `snapshot` volatiles and the `Walk`/`FineTask` fields.
`WorldQueryStore.publish()` (`:521-540`) swaps `maskSnapshot` but notifies
nobody, and the tick's hand-back loop (`WorldQueryService.java:1176-1184`) has no
wait/notify seam either.

That is not fatal as a plan — the delta adds a mechanism — but the delta never
names what to add: a condition variable, a generation counter, `CompletableFuture`
per change — and the failing-first test in task 9.7 cannot assert "parks on the
store's settle signal" against an unnamed object. Every other mechanism in the
run-9 delta is named concretely (`TICK_BUDGET_MS = 2.0`, `applyQueueRequests`,
`retryErrored`, `recordSearchAccounting`). Name the signal the same way.

**Fix direction:** add one sentence to design §12e.1 naming the field/method the
store exposes and the tick posts to (e.g. a `long` generation incremented in
`publish()` and a `waitForChange(sinceGen, sliceNs)` the walk calls), and have
task 9.2 use that name.

## B2 (clarification, non-blocking) — the shared budget names phases the tick does not have in that order

`spec.md:661-666` and design `design.md:1032-1036` ("both drain slices",
expanded in the requirement to the landed-column drain and the settled-column
drain) order the shared budget as "the fine drain, the walk hand-back, the
landed-column drain, the settled-column drain and the cube build". At `d8e80ad` `tickUnguarded` runs: fine drain
(`WorldQueryService.java:1161`), `drainStoreEvents()` (`:1169`), the walk
hand-back loop (`:1176-1184`), then per store `tickRetry`
(`:1211`) / `requeueUnknownSliced` (`:1212`) / `requeueSettledSliced` (`:1213`),
then `tickBuild` (`:1228`). "in that order" therefore holds only if the delta
also moves the walk hand-back ahead of `drainStoreEvents`, or if
`drainStoreEvents` is inside the budget. Say which. (The scenario at
`spec.md:674-681` does not depend on the order, so this is wording.)

## B3 (clarification, non-blocking) — 12e.5 conflicts with the existing `query_ms` definition

The new requirement `spec.md:732-747` says the route's walk records "the
server-thread time the route's walk costs (`query_ms`) and the worker's walk
wall time (`walk_ms`) ... so a run's searches are visible and not reported as
`query_ms=0, walk_ms=0`". At `d8e80ad` `query_ms` is the drained fine-read
work only (`WorldQueryService.java:1162-1164`, `:1670`), inside the per-tick
identity `drain + build + live + query + other = elapsed`
(`WorldQueryService.java:238-239`).
Task 9.6's "through `recordSearchAccounting` like the direct path" is the
route path's own `recordSearchAccounting(0L, walkNs, ...)` at
`WorldQueryService.java:1601`. Adding route walks to `query_ms` is fine, but
the delta must say whether that cost is inside the per-tick identity (and if
so, which residual it comes out of) or outside it like `walk_ms`. As written
the scenario's "the tick identity ... still holds" cannot be checked for the
route case.

## Verified sound

- Root cause A matches the code: `WorldQueryStore.publish()` (`:521-540`)
  sets `isPending` and swaps `maskSnapshot`; `QueryEngine.start` captures the
  snapshot once and the walk reads live masks via `Mask.pending` only; the
  hand-back loop (`WorldQueryService.java:1176-1184`) applies requests and drops
  done walks — it never waits on a pending ring.
- Root cause B matches the constants at `d8e80ad`: `BUILD_MS_PER_TICK = 2.0`
  (`WorldQueryService.java:46`), `FINE_READ_MS_PER_TICK = 2.0` (`:54`),
  `DRAIN_MS_PER_TICK = 2.0` (`:62`); `tickUnguarded` grants each separately
  (`:1161`, `:1212-1214`, `:1228`). `TICK_BUDGET_MS` does not exist yet (grep:
  no hits).
- Root cause C: `applyQueueRequests` (`WorldQueryStore.java:562-602`) skips
  only healthy covering cubes (`:582`), so a queued key and a built-unknown
  cube are re-added and counted `walk-requested` (`:590`).
- Root cause D: `retryErrored` (`GhostSource.java:264-286`) skips
  `attempts >= MAX_COLUMN_READ_ATTEMPTS` without settling; `drainSettled()`
  (`:292-302`) polls the settled queue.
- Route accounting gap: the route awaits the walk's future
  (`HttpApiServer.java:2390-2400`) and calls `applyWalkRequests` but never
  calls `recordSearchAccounting`; only `DirectQuery.answer()`
  (`WorldQueryService.java:1601`) does.
- The five requirement titles are distinct; the delta is spec-only.

## Non-blocking notes

- **N1:** design §12e.2 names `drain_ms`/`build_ms` accounting as unchanged
  and `other_ms` as the residual (`design.md:1040-1043`); that matches the
  round-7 spec (`spec.md:420-425`), but the delta should say that the identity
  applies per whole tick across the shared budget, since today `drainNs` is
  measured per store and `buildNs` per store.
- **N2:** task 9.7's "red at 6558e09" for the shared-budget test needs a
  numeric tick body bound; the scenario gives none ("bounded by that budget").

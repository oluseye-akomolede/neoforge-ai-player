# Code review — world_query run 8, commit 195b0ff

Rev: `195b0ff` (branch `minecraft-wt-deepseek`). Base: `c0aeae9` (run-8 delta round 5).
Reviewed against the delta at `195b0ff`: `openspec/changes/world-query-coarse-to-fine/specs/bot-behaviors/spec.md`
(the errored-column-retry requirement, the unreadable-cap scenario, the fresh-cube hand-back
requirement of round 5, the off-thread bound, the batch fine-read budget).

Verdict: **CHANGES NEEDED** — one blocker in the errored-column retry sweep (settles UNREADABLE
while the cap-th read is still in flight, then double-settles it; a late success is lost).

Range `c0aeae9..195b0ff`: 10 files, +1349/-126 — code plus three test files; no spec files.

## What I ran at the rev (detached worktree at 195b0ff)

- `openspec validate world-query-coarse-to-fine --strict` — valid, rc 0.
- `openspec validate --all --strict` — 38 passed / 7 failed of 45 (baseline).
- `WorldQueryRun8Test` — 9 tests, 0 failures, 0 skipped (fresh run, not FROM-CACHE).
- `WorldQueryOffThreadTest` — 6 tests, 0 failures, 0 skipped.
- A probe test (temporary, removed after use) driving `GhostSource.ColumnStore` directly with a
  read future that completes only when the test completes it: see B1.

## B1 (blocker) — the retry sweep settles a column UNREADABLE while the 3rd read is in flight, then `land()` settles it again

The sweep's cap branch (`GhostSource.java:270-278`):

```java
if (col.attempts.get() >= MAX_COLUMN_READ_ATTEMPTS) {
    // Cap reached on the last failed read: settle UNREADABLE.
    if (col.requested.compareAndSet(true, false)) {
        col.state = State.UNREADABLE;
        unreadableCount.incrementAndGet();
        settled.add(en.getKey());
    }
    continue;
}
```

When the 3rd read is issued by the sweep (`attempts` 2→3, `requested=true`, `lastErrorTick`
still set from the 2nd failure — `GhostSource.java:234-251`), the column is PENDING with
`requested=true` and `attempts == 3`. The very next tick (50 ms later) the sweep sees
`state == PENDING`, `lastErrorTick >= 0`, `attempts >= 3` and CASes `requested` true→false →
settles the column UNREADABLE **before the 3rd read has landed**. When that read lands with an
error, `land()`'s failure path (`GhostSource.java:326-338`) does the cap branch again:

```java
col.requested.set(false);
pendingCount.decrementAndGet();
if (col.attempts.get() >= MAX_COLUMN_READ_ATTEMPTS) {
    col.state = State.UNREADABLE;
    col.requested.set(true);
    unreadableCount.incrementAndGet();
    settled.add(k);
}
```

so `unreadableCount` is incremented twice and the column is added to `settled` twice.

**Probe** (ColumnStore with a CompletableFuture the test completes manually):

- attempt 1 fails (tick 0 request), tick+100 → attempt 2 issued, fails; tick+200 → attempt 3
  issued and left pending;
- one tick while the 3rd future is still pending → `unreadableTotal() == 1`, `state ==
  UNREADABLE`, `drainSettled().length == 2` (one column, one settled entry — rows, cols);
- complete the 3rd future exceptionally → `unreadableTotal() == 2`, a second settled entry
  (`drainSettled().length == 2` again).

Output:
```
PROBE attempt3 reads=3 inFlight=1 unreadable=0
PROBE afterInFlightTick unreadable=1 state=UNREADABLE drain=2 reads=3
PROBE afterLand unreadable=2 state=UNREADABLE drain=2 reads=3
```
(`drain` 2 = the two ints of one `(cx, cz)` column entry.)

This is the normal production timing, not an edge: the sweep runs every tick (50 ms) and a
saved-data read is asynchronous and lands later than the next tick. The existing test
`an_errored_column_settles_unreadable_at_the_cap_and_is_never_re_requested`
(`WorldQueryRun8Test.java:81-117`) waits `while (cs.inFlightTotal() > 0)` before each
`tickRetry`, so it only ever exercises the "read already landed" path and never the in-flight
one.

Second consequence of the same branch: if the 3rd read **succeeds**, `land()` flips the column
from UNREADABLE to ABSENT/READY and adds it to `landed`, but the holding cube was already
rebuilt treating the column as unreadable (and `requeueUnknownSliced` / `holdsLanded` only
re-queues cubes with unknown columns), so the cube keeps the unreadable marking and the data is
not picked up until a re-verify.

What the delta requires (`specs/bot-behaviors/spec.md:478-480`): "After the last attempt fails
the column SHALL be marked UNREADABLE". The sweep marks it before the last attempt fails.

Fix direction: drop the cap branch from `retryErrored()` (the `land()` failure path already
settles at the cap, once) — and gate it in the same place or make the settle idempotent
(`col.state` transition CAS). Add a Run8 test where the 3rd read is still in flight across a
tick (no `inFlightTotal() == 0` wait), asserting `unreadableTotal() == 1` and one settled
entry.

## B2 (blocker) — the settled-column requeue is a non-resumable slice: a budget break drops the remaining settled columns permanently

`requeueSettledSliced(int[] settled, long budgetNs)` (`WorldQueryStore.java:751-777`) is fed
`colStore.drainSettled()` — which **polls** the queue (`GhostSource.java:292-302`, removing
the entries) — and `break`s once the 2 ms budget (`DRAIN_MS_PER_TICK = 2.0`,
`WorldQueryService.java:62`) is exceeded (`WorldQueryStore.java:773`). The remaining entries
are gone: nothing re-adds them to `settled`.

Contrast `requeueUnknownSliced` (`WorldQueryStore.java:823-857`), which holds the drained
`landed` array in a resumable `drainCursor` (`:804`, `:828-835`) and continues next tick. The method's own javadoc
says "Bounded slice mirroring `requeueUnknownSliced`" — it has no cursor.

Consequence: when more columns settle in a tick than fit in 2 ms (one corrupted region with
many errored columns), the excess settled columns' holding cubes are never re-queued at idle —
they stay pending; the delta requires "the holding cube is re-queued once, rebuilds, is no
longer pending, and `pending` reaches 0"
(`specs/bot-behaviors/spec.md:480-482`, scenario `:505-511`). No test calls
`requeueSettledSliced` (grep over `src/test`: no hits), so the slice and its break are
untested.

Fix direction: give `requeueSettledSliced` a resumable cursor (hold the drained array + an
index in the store, mirroring `requeueUnknownSliced`), or drain inside the method with a
budget-aware `poll` that stops without consuming beyond the budget.

## Non-blocking

- **N1 — shell `unreadable` unit.** `CoarseQuery.java:318-319` counts cubes with at least one
  unreadable column, and the 5 s line (`WorldQueryJson.java:114` `ring.unreadable`, from
  `ColumnStore.unreadableTotal`, `WorldQueryService.java:394`) counts columns. The delta says
  "the shell answer carries the unreadable column count" (`spec.md:482`, scenario `:510-511`).
  The existing `never_generated` shell count is also per cube, so the convention matches — but
  the wording says columns. Say which unit (or make it consistent).
- **N2 — `requeueSettledSliced` may re-queue a cube already queued.** In the double-settle case
  the second settled entry arrives a tick later; `e.staleUnknown || hasUnknownColumns` is still
  true until the rebuild, so `queue()` is called again (dedup by targets makes the second call a
  no-op publish, but `cubes_requeued` counts it). Fixed by B1/B2.
- **N3 — no test for `applyQueueRequests` returning skipped keys to the walk end of the
  hand-back** beyond the Run8 test (the `applyRequests` drop side in `QueryEngine` is covered in
  the Run6 tests). Worth a line in the test at `WorldQueryRun8Test.java:151`.
- **N4 — round-5 delta (`c0aeae9`) is not in my queue.** The code at `195b0ff` implements it
  (any healthy built cube covering the targets is skipped by `applyQueueRequests`, fresh or
  stale — `WorldQueryStore.java:562-602` (skip at `:580-585`), tested at `WorldQueryRun8Test.java:151-186`) and I
  checked the code against the delta text at this rev including that round.

## Verified sound at 195b0ff

- **Batch fine reads** (§12d.2): `FineReadQueue.drain` one `FineTask` per cell under
  `FINE_READ_MS_PER_TICK = 2.0`; `WorldQueryRun8Test:122` drives a 512-position cell in one
  tick.
- **Fresh-cube skip** (round 5): `applyQueueRequests` skips a built healthy cube covering the
  targets, returns it as skipped, the walk drops the key from its request map
  (`QueryEngine.applyRequests`); the store's own stale re-verify (`cube()` → `staleTargets`)
  still re-queues a stale cube.
- **Walk bound**: `startStoreOffThread` passes `boundMs` = `ROUTE_BOUND_MS = 400`
  (`WorldQueryService.java:1451`, `:1547-1560`, `walkBoundMs` at `:1556`), the walk ends
  cut-off at its bound, leaves `activeWalks`; the route's await is `WORLD_QUERY_CAP_MS = 400`
  (`api/HttpApiServer.java:130`); direct path `DIRECT_BOUND_MS = 50` (`:1442`).
- **`in_progress` vs `cut_off`**: `Walk.expire()` returns in-progress only for a queued,
  undrained fine task (`QueryEngine.java:280-290`, `inProgress` at `:285`), unchanged from
  `dc2e790`.
- **Priority queue for a pending shell** (§12d.3): test at `WorldQueryRun8Test:322`.
- **Accounting line**: `cubes_requeued` reasons, `cubes_first_built`, `priority_builds`,
  `column_read_errors` by cause, `unreadable` (`WorldQueryJson.java`); test at
  `WorldQueryRun8Test:456`.
- **Error log once per distinct cause**: `recordError` dedup by class+message;
  `WorldQueryRun8Test:110` asserts `loggedErrorCauses() == 1`.

## Mutants

Not run this round beyond the probe above (B1 is established by the probe). If B1 and B2 are
fixed, a test without the `inFlightTotal() == 0` wait and a multi-column settled-slice test
should redden when the cap branch is re-added / the break is left in.

# Review: world_query run 8 spec delta at 7c0293f

- **Rev:** 7c0293f (`spec(world-query): run 8 delta — errored column reads retried bounded; churn accounting fields`), branch `minecraft-wt-deepseek`, origin in sync.
- **Range:** `2440bfc..7c0293f`, 3 files, +110/−0: `design.md` §12d, `specs/bot-behaviors/spec.md` (new requirement), `tasks.md` section 8. No live spec, no code.
- **Verdict:** CHANGES NEEDED (B1, B2). Findings are delta text against the code at 7c0293f.

Validation, in a detached worktree at 7c0293f:

- `openspec validate world-query-coarse-to-fine --strict`: `Change 'world-query-coarse-to-fine' is valid`, rc 0.
- `openspec validate --all --strict`: 38 passed, 7 failed, 45 items (the baseline).

## What held up

- **Root cause matches the code at the rev.** `GhostSource.ColumnStore.request` (`GhostSource.java:144-162`) sets `requested` with `compareAndSet(false, true)` at `:147` and returns early at `:147`; `land` (`:165-194`) on `err != null` sets `State.PENDING` (`:169`), decrements `inFlight` (`:184`) and `pendingCount` (`:189`), and never clears `requested`. The design's cites `:145-155`, `:148`, `:165-190` all land on the construct they name.
- **The churn follows from that.** `cube()` returns null for a cube with `hasUnknownColumns()` (`WorldQueryStore.java:258-266`) and a stale cube is re-queued by `WorldQueryStore.java:272-275`; `pending()` returns true for `hasUnknownColumns()` (`:291`). The errored column stays PENDING, so the cube reads pending and is rebuilt forever — the run-8 idle tail.
- **The line pins still resolve** at this rev: `tickUnguarded(Predicate)` `WorldQueryService.java:1068`, `fineStart` `:1075`, `fineQueue.drain` `:1076`, `drainStoreEvents()` `:1081`. Tasks 7.3's text quoted in the diff at `tasks.md:59` is unchanged.
- **The retry rule can be met at the two request sites.** Both `feedGhostOrUnknownSlot` (`WorldQueryService.java:841-843`) and `feedUnloadedColumn` (`:956-959`) request only when `state()` is PENDING, and the errored column lands as PENDING (`:169`, `:179`), so a later build does reach `request` again once the flag is cleared.

## B1 (blocker): the retry constants name no value anywhere

`COLUMN_RETRY_TICKS` and `MAX_COLUMN_READ_ATTEMPTS` are cited 10 times across the three files (`design.md:703-704`, `:725-726`, `:742`; `specs/bot-behaviors/spec.md:484`, `:488`, `:495-496`; `tasks.md:64-65`) and neither has a numeric value, nor is a file/constant defined in the tree at this rev (`grep -rn` over the tree: no definition outside the delta's own prose).

The required behaviour ("at most `MAX_COLUMN_READ_ATTEMPTS` reads, spacing of at least `COLUMN_RETRY_TICKS`") is therefore not testable as written: `WorldQueryRun8Test` cannot set a clock and assert a spacing or a count against a number the spec never states. The other constants in this change carry their values (`REVERIFY_TICKS = 100`, `MAX_CUBES = 8192`, `DRAIN_MS_PER_TICK`, `BUILD_MS_PER_TICK`).

Fix: state both values in §12d (and mirror them in the spec's scenario), e.g. `COLUMN_RETRY_TICKS = 100` (the re-verify spacing that already drives the rebuild), `MAX_COLUMN_READ_ATTEMPTS = 3` — or whatever the builder picks, as long as the number is in the text the test is written against.

## B2 (blocker): `cubes_requeued` "by reason" names a reason the code has no re-queue path for, and omits the one it does

The spec requires `cubes_requeued` by reason (dirty, unknown-landed, re-verify) (`specs/bot-behaviors/spec.md:477`, `design.md:712-713`, `:731-732`, `tasks.md:66`). Two problems:

1. **`re-verify` is not a re-queue in the code.** At `WorldQueryStore.java:272-275` a stale cube is queued by `cube()` on a query, and `pending()` (`:293`) returns false for it — the counter would have to be incremented on that path, which has no event to distinguish it from the other requests. More importantly, the run-8 churn the field exists to explain is the *unknown-column* rebuild: `requeueUnknownSliced` (`:686-716`) re-queues a cube only when a saved-data read **landed** (a successful read), never for a cube whose column errored. Counting only dirty / unknown-landed / re-verify leaves the run-8 cycle itself invisible: an errored column's cube is re-queued by the re-verify path (as a stale cube) or by a query, not by `unknown-landed`. The field as specified cannot show the thing §12d asks it to show.
2. **The three reasons do not cover `queue()`.** `queue()` (`WorldQueryStore.java:296`) is called from `cube()` (new key `:242`, stale `:250`/`:273`), `pending`-driven unions `:269`, `requeueUnknownSliced` `:713`, and `applyQueueRequests` (`:539`, the walk-requested union at `:749`). A count "by reason" with only three names does not say how the walk-requested union and the first-build queue are classified.

Fix: name the re-queue reasons the code actually has — at least `dirty`, `unknown-landed`, `re-verify`, `walk-requested` (and say what a first build counts as, or that it is not a re-queue) — and state that a cube whose column exhausted the retry cap is counted under whatever path re-queues it (so the churn is visible). If the intent is "requeued after re-verify", say the count is taken where `queue(k, e.targets)` runs for a stale cube (`:273`), not at `pending()`.

## Non-blocking (N1–N3)

- **N1 — `priority_builds` has no mechanism and no scenario for the behaviour.** `design.md:713-714`, `:732-733` and `tasks.md:67-68` introduce "cubes built ahead of background cubes for a pending query's shell" and `priority_builds`, but no requirement or scenario says which cubes are "a pending query's shell" or how the queue orders them; the store's queue is a single `LinkedHashMap` (`WorldQueryStore.java:105`) drained FIFO by `tickBuildNanos` (`:579-615`). As written, a builder cannot implement 8.4 against the delta, and a reviewer cannot check it. Either add the requirement + scenario (what marks a cube priority, where it jumps the queue, what `priority_builds` counts) or drop `priority_builds` to a later run's delta.
- **N2 — the root-cause cite for `compareAndSet` says `:148` twice.** `design.md:691-692`: "`compareAndSet(false, true)`, `:148`) and returns early if it is already set (`:148`)". At the rev, `:147` is the `compareAndSet`/return line and `:148` is `pendingCount.incrementAndGet()`. The second `:148` is right (the `return` is the same statement at `:147`, so the early return is the `:147` guard); the first should be `:147`.
- **N3 — `other_ms` is described twice with different content.** `design.md:715-718` defines `other_ms` as "per-tick per-active-walk `applyRequests` + store events + fine-read queue bookkeeping outside the measured build/live/drain categories ... bounded by the same per-tick budget accounting". The spec's `The tick accounting shows the split` (`specs/bot-behaviors/spec.md:420-425`) already defines `other` as the residual of the window identity (`drain + build + live + query + other == elapsed`). The run-8 wording can read as a different quantity; say "the `other` residual of the window identity already defined above" and name the components it includes.

## Verified sound

- The requirement is ADDED under `## ADDED Requirements` and there is no duplicate title elsewhere in the delta (`grep -n "^### Requirement"` lists seven, the new one at `:469`).
- Both scenarios' THEN clauses keep the capped column PENDING and never re-requested, consistent with the existing "unknown, never created" rule (`specs/bot-behaviors/spec.md:193-195`).
- The delta touches only the three change files and does not edit a live spec.

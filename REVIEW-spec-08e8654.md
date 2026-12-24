# Review — run 9 spec delta round 2 at `08e8654`

- **Rev:** `08e8654` (`openspec: run 9 spec delta round 2 — ...`), parent `d8e80ad`.
- **Row:** `qitem-20261224051832-657d6f88015941a6` (round 2, on `qitem-20261224002744-8eaea4982069b332`).
- **Verdict: CHANGES NEEDED** — two blockers, each a claim the round 2 text makes about the code at this rev that the code contradicts.

## Range and validation (detached worktree at `08e8654`)

- `d8e80ad..08e8654`: 3 files, +93/−40 — `design.md`, `specs/bot-behaviors/spec.md`, `tasks.md`; spec-only, no code, no live spec.
- `openspec validate world-query-coarse-to-fine --strict` → valid, rc 0.
- `openspec validate --all --strict` → 38 passed, 7 failed (45) — the baseline, unchanged.

## What closed from REVIEW-spec-d8e80ad.md

- **B1 (the settle signal had no name)** is fixed: design §12e.1 (`design.md:1013-1028`), the requirement (`spec.md:627-636`) and task 9.2 (`tasks.md:76`) now name `WorldQueryStore.waitForChange(long sinceGen, long sliceNanos)`, `changeGen` and `changeCondition`, and say what `publish()` does to them.
- **B2** (shared-budget phase order) is fixed: the requirement (`spec.md:666-680`) and design §12e.2 (`design.md:1045-1066`) now list the phases in the order `tickUnguarded` runs them, with `drainStoreEvents()` before them and unbudgeted. Checked against the code at the rev: `tickUnguarded` reads `fineStart` then `fineQueue.drain` (`WorldQueryService.java:1160-1163`), `drainStoreEvents()` (`:1169`), the walk hand-back loop (`:1176-1184`), the column slices (`:1202-1209`), then `tickBuildNanos` (`:1223`). The list matches.
- **B3** (route walk `query_ms`) is fixed: §12e.5 (`design.md:1122-1133`), the requirement (`spec.md:744-756`) and task 9.6 (`tasks.md:80`) now say `query_ms` is the tick's drained fine-read work inside the identity, `walk_ms` is outside it, and the route's own call passes `elapsedNs = 0`. Checked: the route's `answer()` calls `recordSearchAccounting(0L, …walkNs(), …)` (`WorldQueryService.java:1601-1602`), as the text says.

## B1 (blocker) — `publish()` does not hold a store lock and the store has no monitor

`design.md:1014-1016` says `changeGen` and a `Condition changeCondition` live "on the store's monitor", and that `publish()` increments and signals "under the store lock it already holds for the swap".

At `08e8654`, `WorldQueryStore` has no `synchronized` method and no lock object (`grep -n "synchronized\|ReentrantLock\|lock\." WorldQueryStore.java` finds only `clock.tick()` hits, rc 0). `publish()` (`WorldQueryStore.java:522-541`) is a plain `public void` that assigns two `volatile` fields and rebuilds `masks`; it holds no lock and takes none. `publish()` is called from seven sites (`:197, :212, :321, :324, :600, :635, :701`), none of them under a lock.

So there is no "store lock it already holds" and no monitor to hang a `Condition` on. The design must either introduce one (say so: a lock object or the store's own monitor, taken by `publish()`, with the `Condition` on it) or drop the "already holds for the swap" claim and state where `changeGen`/`changeCondition` live and who synchronises the increment with the swap. As written, task 9.2's test cannot pin "incremented under the store lock" against a lock that does not exist, and an implementer would add the lock to `volatile` `maskSnapshot`/`snapshot` swaps without knowing that was new work.

**Fix direction:** make the lock a named, new object in §12e.1 (e.g. `private final Object changeLock`, the `Condition` derived from it, `publish()` incrementing `changeGen` and signalling under it), or say `changeGen` is incremented before the `maskSnapshot` assignment without a lock and drop "(under the store lock it already holds for the swap)".

## B2 (blocker) — `QueryEngine.snapshot()` does not exist at this rev

`design.md:1024` tells the worker to take its fresh `MaskSnapshot` from "`WorldQueryStore.snapshot()` / `QueryEngine.snapshot()`". `WorldQueryStore.snapshot()` exists (`WorldQueryStore.java:605`, `public Snapshot snapshot()`), but `QueryEngine` has no `snapshot()` (grep over `QueryEngine.java` finds only comment hits, rc 1).

Two faults in one cite:
- The engine has no such method; the fresh mask snapshot is the store's `maskSnapshot()` (`WorldQueryStore.java:499`, `public MaskSnapshot maskSnapshot()`), which is the reference the walk already reads. `WorldQueryStore.snapshot()` returns the `Snapshot` counters record (`:605`), not the `MaskSnapshot` — the wrong type for a mask re-check.
- Naming a method that does not exist makes the failing-first test in task 9.7 uncompilable against this rev.

**Fix direction:** name only what exists and the right accessor: `WorldQueryStore.maskSnapshot()` (the walk's fresh `MaskSnapshot`), and drop `WorldQueryStore.snapshot()` / `QueryEngine.snapshot()`, or say "a new `QueryEngine.snapshot(store)` accessor is added" if one is intended.

## Non-blocking

- **N0:** `design.md:1026-1028` says the walk posts the pending ring's cubes "through the same hand-back path the walk already uses, `applyWalkRequests`". At this rev the hand-back loop does not call `applyWalkRequests`: it calls `QueryEngine.applyRequests(e.getValue(), walk)` (`WorldQueryService.java:1181`), and `applyWalkRequests` (`:1632-1634`) is a public wrapper that itself calls `QueryEngine.applyRequests`. Cite the call the loop makes, or say the walk now routes through `applyWalkRequests`.
- **N1:** `design.md:1024-1025` says the walk "never reuses the walk-start snapshot" — good — but the fresh mask read the worker can make off-thread is `maskSnapshot()`, a `volatile` field read; the delta should say that is the read (it is safe to read off-thread), not imply a per-walk snapshot copy.
- **N2:** the `pending()` re-check after wake is named (`design.md:1025-1026`), but what the re-check reads — the fresh snapshot's pending flag, set by `publish()` on the server thread — is implied, not said in the requirement text (`spec.md:629-636`).
- **N3:** task 9.7's mutant list still says "wait removed" (good) but does not name a mutant for the `changeGen != sinceGen` fast-return vs. the timed await; consider one.

## Verified sound

- Range is spec-only: `d8e80ad..08e8654` touches `design.md`, `specs/bot-behaviors/spec.md`, `tasks.md`; 3 files, +93/−40. No live spec, no code.
- Validation green: `world-query-coarse-to-fine --strict` valid rc 0; `--all --strict` 38 passed / 7 failed of 45 (baseline).
- The phase order the new §12e.2 text names matches `tickUnguarded` at `08e8654`: fine drain `:1160-1163`, `drainStoreEvents()` `:1169`, walk hand-back `:1176-1184`, column slices `:1202-1209`, `tickBuildNanos` `:1223`; `drainStoreEvents()` is before the work phases and unbudgeted, in `other_ms` (the elapsed window starts at `fineStart` `:1159`).
- Route accounting text matches code: `recordSearchAccounting(0L, walkNs, …)` at `WorldQueryService.java:1601-1602`; `recordSearchAccounting` signature `(long elapsedNs, long walkNs, int pending, long nowNs)` `:277`.
- `WorldQueryStore.maskSnapshot()` exists (`:499`, `volatile`), `WorldQueryStore.snapshot()` exists (`:605`); `WorldQueryStore.publish()` exists (`:522`) and is called from seven places.

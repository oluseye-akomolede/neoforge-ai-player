# Review — run 9 spec delta round 4 at `d23219a`

**Verdict: CHANGES NEEDED** — 3 blockers (all internal to the new per-key handshake text).

- Rev: `d23219a` (`openspec: run 9 spec delta round 4 (per-key maskGen handshake, hand-back closes the tick)`)
- Range vs round 3: `badd047..d23219a`, 3 files, +66/−28 — all under `openspec/changes/world-query-coarse-to-fine/` (`design.md`, `specs/bot-behaviors/spec.md`, `tasks.md`). No live spec, no code.
- Validation at `d23219a`: `openspec validate world-query-coarse-to-fine --strict` → valid rc 0; `--all --strict` → 38 passed / 7 failed of 45 (rc 1, the known baseline).

## What round 4 does

- Adds a per-key `maskGen` handshake so a wait on a pending ring wakes when that ring's key changes, not when any key changes (`design.md:1039-1064`, `spec.md:637-642`).
- Moves the walk hand-back loop to the close of the tick, after the budgeted phases and unbudgeted (`design.md:1088-1091`, `spec.md:684-687`, `tasks.md` 9.3).

## Blockers

### B1 — `waitForChange(sinceGen, sliceNanos)` cannot make the per-key early return it is required to make

`design.md:1053-1054`: "`waitForChange` returns early, as soon as `anyRequestedKeyMoved(sinceGen, gen0)`, not only on a signal". `spec.md:641-642`: "a wait SHALL return as soon as a posted key's generation moves".

But the named signature is `WorldQueryStore.waitForChange(long sinceGen, long sliceNanos)` (`design.md:1026`, `spec.md:633`, `tasks.md` 9.2 `:76`): it carries the global `sinceGen` and the slice, and no per-key data — no key set and no `gen0` map — so the per-key early return cannot be implemented as specified. `anyRequestedKeyMoved(sinceGen, gen0)` also mixes the global `sinceGen` with `gen0`, which is per key; and its two parameters name no key set.

- Fix: either add the per-key argument (e.g. `waitForChange(sinceGen, Map<Key, Long> gen0, sliceNanos)`) and say what `anyRequestedKeyMoved` reads, or state that the per-key check is done by the walk after a slice-bounded return (and reword "a wait SHALL return as soon as ...").

### B2 — `maskGen` is declared `long[]` and published as `int[]`

`design.md:1040-1043`: "keeps a `private long[] maskGen` ... published as an immutable `int[] maskGenBySlot`". A `long[]` counter array cannot be published as an `int[]` without casting/truncating, and `maskGenOf(k)`'s return type is never stated. (`tasks.md` 9.2 `:76` says `int[] maskGenBySlot` too and does not name the field type.)

- Fix: pick one type for the counter, the published array and `maskGenOf(k)`.

### B3 — who drops the moved keys is stated three different ways, and two named helpers do not exist

- `spec.md:639-641`: the **walk** "treats a key as still outstanding only while that generation is unchanged".
- `spec.md:685-687`: the **walk hand-back** "updates each walk's outstanding request set (12e.1: keys whose `maskGen` moved since the walk posted them are dropped)".
- `design.md:1047-1050`: the **tick** "after building, checks each walk's outstanding requests: the keys whose generation moved since `gen0` are dropped, the keys still at `gen0` stay in the walk's map as outstanding requests (`Requests.outstanding()`) and do not rewrite the map".
- `tasks.md` 9.2 `:76`: "the **off-thread walk** ... drops the keys whose `maskGenOf` moved since `gen0` (the tick closes the tick by re-deriving the outstanding set from the moved keys)".

So the walk, the hand-back and the tick are each named as the actor. Also, neither `Requests.outstanding()` nor `postRequests` exists at this rev: `QueryEngine.Requests` has `queue`, `queueMap`, `drop`, `size` (`QueryEngine.java:50-85`), and "do not rewrite the map" does not say which map.

- Fix: state one actor and one placement for the drop, and name the methods that exist or are added.

## Non-blocking

- N1: the design sentence "The tick then runs the phases in order (12e.2) and, after building, checks each walk's outstanding requests" (`design.md:1047-1049`) puts the check in the tick; the hand-back loop it describes is the close of the tick after the build (`design.md:1088-1091`) — say the check is the hand-back, so a reader does not look for a separate tick step.
- N2: "the keys still at `gen0` stay in the walk's map ... and do not rewrite the map" — say whether the hand-back still applies (`applyQueueRequests`) those keys or only leaves them in the walk's map for the next tick.

## Verified sound at `d23219a`

- Line cites resolve: `WorldQueryStore.java:496` (`maskSnapshot` volatile), `:499` (`maskSnapshot()`), `:515` (`snapshot`), `:522-541` (`publish()`), `:562-602` (`applyQueueRequests`); `WorldQueryService.java:1181` (`QueryEngine.applyRequests(e.getValue(), walk)`), `:1235` (`long elapsed = ...` the tick end), `:1632` (`applyWalkRequests` wrapper); `QueryEngine.java:313` (`store.maskSnapshot()` at walk start).
- `WorldQueryStore.publish()` at this rev is a plain method, not synchronized, and assigns exactly the two volatile fields `maskSnapshot` and `snapshot` — the round 3 lock description still holds.
- The per-key `maskGen`, `waitForChange`, `changeLock`, `changeCondition` are all named as NEW (`design.md:1017-1028`), so their absence from code at this rev is expected.
- The 12e.2 order now matches `tickUnguarded`'s planned order (fine drain, store column slices, build slice, then the hand-back loop at the close); `drainStoreEvents()` stays before the work phases.
- The requirement titles are unique; no ADDED requirement duplicates another.
- The hand-back loop move does not touch the accounting: `query_ms` stays the fine drain's `fineNs`, `other_ms` carries the hand-back.

## Notes

- The round-7 spec review for `13b3e4b` was never written (reported PASS earlier without a commit). Still outstanding as a separate item.

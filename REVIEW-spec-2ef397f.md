# Spec review: world-query-coarse-to-fine run 7 delta round 2 at 2ef397f — CHANGES NEEDED

**Verdict: CHANGES NEEDED.** One blocker (B1: a requirement names a
store member that does not exist, and the delta's own edit makes that
claim both false against the code and impossible for a test to drive),
plus two non-blocking notes.

- Row: `qitem-20261223150644-0ace269cd5c3b1db`
  ("Review world_query run 7 spec delta 2ef397f (B1 fix + N1-N3)").
- Range `7617a2d..2ef397f` (round 1 → round 2): 3 files, +71/-47, all
  under `openspec/changes/world-query-coarse-to-fine/` (`design.md`,
  `specs/bot-behaviors/spec.md`, `tasks.md`). No live spec edited, no
  code.
- `openspec validate world-query-coarse-to-fine --strict`: **valid**
  (rc 0), run in a detached worktree at `2ef397f`. `--all --strict`:
  38 passed, 7 failed of 45 — the baseline, unchanged.

## 1. What round 2 changed

- **B1 (accounting).** The tick's measured elapsed now starts at
  `fineStart` (`design.md:646-654`, `spec.md:302-308`, task 7.3
  `tasks.md:59`): `elapsed = the whole tick body`, `query_ms = fineNs`,
  `other = elapsed - fine - drain - build ≥ 0`, and the window identity
  `drain + build + live + query + other == elapsed`.
- **N1.** The named live state is now `built`, `queued` (both
  `LinkedHashMap` fields) and the `Entry` fields (`dirty`,
  `rebuildPending`, `staleUnknown`, `targets`, `builtTick`).
- **N2.** The snapshot and clock reads are taken on the calling (server)
  thread before the worker starts; the worker reads only the values
  captured from them, `dimension()` and "its `initTicker`".
- **N3.** The scenario's WHEN now says "while any other thread is
  iterating `built` in `publish()`".

## 2. Blocker B1 — `initTicker` does not exist, and the claim it is in is false against the code

The new sentence reads (`spec.md:297-300`, design `design.md:634-636`,
`design.md:666-668`):

> The snapshot and clock reads are taken on the calling (server) thread
> before the walk worker starts; the worker reads only the values
> captured from them, the final `dimension()` string and its
> `initTicker`.

Three problems, the first of which is the blocker:

1. **The member does not exist.** `grep -rn initTicker` over the whole
   tree at `2ef397f` (all of `src/`, `openspec/`, everything) finds only
   the three prose mentions in the delta itself (`spec.md:300`,
   `design.md:636`, `design.md:668`). No class, field, method or local
   in the repo has that name. The store's timing seam is the
   `CoarseQuery.Ticker ticker` field (`WorldQueryStore.java:96`), set in
   the constructor (`:171`), not a `initTicker`. A requirement naming a
   referent that is not in the tree is not implementable or testable as
   written.
2. **The claim is also false as written.** At `2ef397f` the worker's
   lambda calls `walkSync(snap, store.dimension(), nowTick, …)`
   (`QueryEngine.java:249`) — `store.dimension()` is evaluated **inside
   the worker**, not on the calling thread. The calling thread reads
   only `store.maskSnapshot()` (`:242`) and `store.nowTick()` (`:243`).
   The sentence says both reads plus `dimension()` are "taken on the
   calling (server) thread before the worker starts", which the code
   does not do for `dimension()`. (Writing `dimension()` into the
   captured values list is harmless — `WorldQueryStore.dimension` is
   `private final` set in the constructor — but the sentence as written
   describes a code shape that is not there.)
3. **And the worker reads no ticker at all.** The `ticker` that
   `QueryEngine.start` takes is the *walk's* bound ticker passed down to
   `CoarseQuery.run` (`QueryEngine.java:249-250` →
   `CoarseQuery.java:220-223`, `Ticker clock = ticker != null ? ticker :
   System::nanoTime`). It is a parameter of the walk call, never a field
   of the store read by the worker. The store's own `ticker`
   (`WorldQueryStore.java:96, 171`) is used only by the tick-side build
   budget (`:576-597`), i.e. on the server thread. So "the worker reads
   … its `initTicker`" is not a description of anything in the code, nor
   of anything run 7 asks the builder to add: task 7.x has no ticker
   item.

This matters beyond wording: task 7.4 is the builder's failing-first
test, and a test asserting "the worker reads only … `initTicker`" cannot
compile against a class that has no such member. Round 1's own N2 was
also inaccurate in the other direction (it said the worker calls
`store.dimension()`), but round 2 was asked to make the text match the
code and instead introduced a new nonexistent name. Drop `initTicker`
from all three places (or replace with the actual `CoarseQuery.Ticker`
parameter, if that is what was meant), and move `dimension()` into the
"values captured" list or state that it is read from the final field on
the worker.

`grep -rn initTicker` at `2ef397f`:

```
openspec/changes/world-query-coarse-to-fine/specs/bot-behaviors/spec.md:300:`initTicker`.
openspec/changes/world-query-coarse-to-fine/design.md:636:`initTicker`. The HTTP/tick threads never touch the live state off the
openspec/changes/world-query-coarse-to-fine/design.md:668:  final `dimension()` string and its `initTicker`.
```

## 3. Blocker B1, part 2 — the accounting fix is arithmetically right but leaves one measured gap

The round-2 accounting wording is consistent with itself — `elapsed`
from `fineStart` makes `query = fineNs ≤ elapsed` and
`other = elapsed - fine - drain - build ≥ 0` hold for a tick whose body
is `[fineStart, end]`. Checked the arithmetic on a worked tick (2 ms
fine drain, 0.3 ms request hand-back, 0.5 ms drain, 2.2 ms build of
which 1.2 live): `elapsed = 5.1`, `other = 0.4`, sum `0.5 + 1.0 + 1.2 +
2.0 + 0.4 = 5.1` — identity holds.

Two things the text still leaves open, one of them a place a builder
can get it wrong:

- **The pre-`fineStart` prologue is not measured.** `tickUnguarded`
  does `long fineStart = System.nanoTime()` at `WorldQueryService.java:1043`
  as its first statement, so the whole tick body from the predicate
  call on is measured — fine. But `tick(MinecraftServer)` wraps
  `tickUnguarded(server)` in a try/catch and the lambda `tickUnguarded(key
  -> server.getLevel(key) != null)` is created before the measurement
  starts; that is negligible and correctly excluded. No change needed,
  but task 7.3's "whole tick body" should point at `tickUnguarded`
  starting at `:1043` so the failing-first test measures the same
  interval.
- **`other` and `avg_ms`/`max_ms` at `fineStart`.** `recordTickAccounting`
  (`WorldQueryService.java:186-198`) computes
  `other = elapsedNs - drain - build` today, and `accumulateAccounting`
  (`:225-235`) adds `elapsedNs` to `accTotalNs` and tracks `accMaxNs`.
  With the round-2 definition (`elapsed` from `fineStart`), both include
  the fine drain — which the delta explicitly claims (`design.md:653-654`:
  "`avg_ms`/`max_ms` now include the fine drain"). That is coherent.
  The note is that the pinned cost-test identity
  `WorldQueryCostTest.java:918-919`
  (`assertEquals(maxNs, drain + build + live + other + aQueryNs(...))`)
  now holds per window because `query` is `fineNs` and `other` excludes
  it — the round-1 blocker — but the test at `:799-808` still asserts
  `other = 3.0 - 0.5 - 2.2 = 0.3` with a 4 ms search walk folded in as
  `query = 4.0` and `avg = 7.0/2`. Under the new definition the walk
  call is `recordSearchAccounting` (unchanged), and a tick with
  `fineNs > 0` adds `fineNs` to `accQueryNs`; that test does not set
  `fineNs`, so its numbers stand. Task 7.4 should add a tick with
  `fineNs > 0` and no cubes built (the "counts as active when `fineNs >
  0`" rule) or the active-flag branch is untested.

## 4. Non-blocking

- **N4 — the scenario's THEN is a claim about the test harness, not a
  behaviour.** `spec.md:320-328` "The fine-read drain is counted in
  query_ms on a normal tick": WHEN "a tick with a registered store
  drains one or more queued fine-read tasks". The fine queue is a shared
  service field (`fineQueue.drain` at `WorldQueryService.java:1044`), and
  `tickUnguarded` reaches `recordTickAccounting` only after the
  `stores.isEmpty()` early return (`:1058-1064`). The scenario is
  satisfiable in a unit test that registers a store and posts a fine
  read, so it is drivable; but the WHEN should say "a tick with a
  registered store whose shared fine-read queue drains one or more
  posted tasks", or a reader will look for a per-store queue that does
  not exist.
- **N5 — the sentence "the HTTP/tick threads never touch the live state
  off the server thread" (`design.md:636-637`) is inverted.** The HTTP
  thread never touches live state at all (it holds the walk's future);
  the phrase "the HTTP/tick threads … off the server thread" reads as if
  the HTTP thread were expected to. Suggest: "the HTTP thread never
  touches the live state; the tick thread touches it only on the server
  thread." Same wording pattern is in `spec.md:297-300` first sentence.
  Cosmetic, not a blocker.

## 5. Checked and sound

- **N1 fixed.** `built` and `queued` are `LinkedHashMap` fields
  (`WorldQueryStore.java:99-100`); `Entry` holds `dirty` (`:111`),
  `rebuildPending` (`:113`), `staleUnknown` (`:120`), `targets` (`:107`),
  `builtTick` (`:108`). `masks` is a local in `publish()` (`:502`) and
  `queuedTick` is gone from the names — both correct now. (Note
  `Entry` also has `everBuilt` at `:129` and `bytes`/`cube`; the list is
  "the fields they hold" examples, not exhaustive — fine.)
- **N3 fixed.** The WHEN now says "any other thread is iterating `built`
  in `publish()` (e.g. the server thread's tick mid-publish)"
  (`spec.md:312-314`), which matches the log evidence from round 1: the
  CME is thrown on the `region-engine-worker`'s own `publish()` while
  the server thread iterates `built`.
- **The root cause still stands** on `2ef397f` (unchanged code):
  `built` is access-ordered (`WorldQueryStore.java:99`), `markDirty` /
  `markColumnDirty` call `built.get` (`:178-199`), and `onBlockChange` /
  `onChunkChange` are event listeners (`WorldQueryService.java`). The
  delta's fix (enqueue on a thread-safe queue, drain at the top of
  `tickUnguarded`) is the right shape.
- **`query_ms` = drained fine-read work only** now agrees everywhere it
  is stated (`design.md:647-649`, `spec.md:307-308`, task 6.5
  `tasks.md:52`, task 7.3 `tasks.md:59`). Round 1's N1 (the old
  `masks`/`queuedTick` names) and N3 (the WHEN wording) are closed.

## 6. What the builder should do

1. Delete `initTicker` from `spec.md:300`, `design.md:636`,
   `design.md:668`; state the worker-read set as the captured snapshot
   and clock values plus the `dimension()` string (say where
   `dimension()` is read: at `QueryEngine.java:249` inside the worker,
   or move it out of the lambda).
2. Either drop "the whole tick body" precision or pin it to
   `tickUnguarded` from `WorldQueryService.java:1043`.
3. N4/N5 wording in the scenario WHEN and the "HTTP/tick threads"
   sentence.

Then `openspec validate world-query-coarse-to-fine --strict` and re-hand
the delta for round 3.

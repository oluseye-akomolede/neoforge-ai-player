# Spec review: world-query-coarse-to-fine run 7 delta at 7617a2d — CHANGES NEEDED

**Verdict: CHANGES NEEDED.** One blocker (B1: the accounting identity the
delta adds cannot hold as written against the tick body it describes), plus
three non-blocking accuracy notes (N1–N3).

- Row: `qitem-20261223145909-b32ab4ad335dfece` ("Review world_query run 7 spec delta 7617a2d").
- Parent `dc2e790` (run-6 code PASS, `5b863b9`). Range `dc2e790..7617a2d`:
  3 files, +99/-1, all under `openspec/changes/world-query-coarse-to-fine/`
  (`design.md` +56, `specs/bot-behaviors/spec.md` +36, `tasks.md` +7). No live
  spec edited.
- `openspec validate world-query-coarse-to-fine --strict`: **valid** (rc 0),
  run in a detached worktree at `7617a2d`. `--all --strict`: 38 passed, 7
  failed of 45 — the baseline, unchanged.

## 1. What the delta says

New §12c in `design.md:604-658`, a new requirement
`### Requirement: The World Query Store Has One Owner Thread` at
`specs/bot-behaviors/spec.md:286-301` with two scenarios (`:303-320`),
and tasks 7.1–7.4 (`tasks.md:57-62`). Two claims:

1. **One owner thread.** The live store maps (`built`, `queued`, `masks`,
   `dirty`, `queuedTick`) are touched only on the server (tick) thread; event
   listeners on any thread (`BlockEvent.BreakEvent` from a region-engine
   worker, chunk events from c2me, level unload) only enqueue a request into
   a thread-safe queue drained at the top of `tickUnguarded`.
2. **Fine-read accounting.** The per-tick fine-read drain time (`fineNs`) is
   added to `query_ms` on the normal tick path (not only when `stores.isEmpty()`),
   counts the tick as active when `fineNs > 0`, and is included in the
   identity `drain + build + live + query + other`
   (`design.md:635-643`: `other = elapsed - fine - drain - build`).

## 2. Blocker B1 — the identity cannot hold as written (`epoch` of `elapsed`)

At `dc2e790` the tick body measures `elapsed` from `workStart`, which is taken
**after** the fine drain (`WorldQueryService.java:1043-1045` is the fine
drain; `:1067` is `workStart`; `:1102` is `elapsed = nanoTime - workStart`).
So `elapsed` already **excludes** `fineNs`.

Today's identity holds because `query` is 0 on the normal path and
`other = elapsed - drain - build` (`:194-195`), clamped by
`if (other > 0) accOtherNs += other;`. The pinned cost-test identity is
`WorldQueryCostTest.java:918-919`:
`assertEquals(maxNs, drain + build + live + other + query)`, where `maxNs` is
the max of `elapsedNs` (`accumulateAccounting`, `:225-235`), i.e. the
`workStart`-based elapsed, not the whole tick body.

The delta says to add `fineNs` to `accQueryNs` and compute
`other = elapsed - fine - drain - build`. With `elapsed` unchanged:

- any tick whose fine drain exceeds its post-drain work time (e.g. 1.9 ms of
  fine reads and nothing built, so `elapsed ≈ 0`) has `other` go negative and
  is clamped to 0;
- the accumulated identity then sums to `fine` + others ≠ `maxNs`, so the
  test at `WorldQueryCostTest.java:918` breaks on any such tick;
- the "active when `fineNs > 0`" rule also makes `accTotalNs += elapsedNs`
  and `accMaxNs` (both the `workStart` time, which excludes the fine drain)
  under-report the very work that made the tick active, so `avg_ms`/`max_ms`
  would exclude the fine drain while `query_ms` includes it.

The delta never says the tick's `elapsed` now starts before the fine drain,
so an implementation that follows it literally — `recordTickAccounting` gets
`fineNs`, `accQueryNs += fineNs`, `other = elapsed - fine - drain - build` —
fails the identity the scenario (`spec.md:319-320`) says "still equals the
tick's elapsed time", and contradicts the doc's own "the identity ...
equals ... elapsed".

**Fix direction (one of):**

- state in §12c and the requirement that the tick's measured elapsed starts
  at `fineStart` (the whole tick body: fine drain + applyRequests + work), so
  `query = fineNs ≤ elapsed`, `other = elapsed - fine - drain - build ≥ 0`,
  and `avg_ms`/`max_ms` include the fine drain; or
- drop the per-tick identity claim and say how `avg_ms`/`max_ms` treat the
  fine drain (and whether `elapsed` is re-based), keeping the identity stated
  as the existing sums-across-window rule (`spec.md:412-418`).

Also say which of the two `query_ms` definitions is meant: the delta says
"added to `query_ms` in `recordTickAccounting`", while task 6.5
(`tasks.md:52`) still calls `query_ms` "drained fine-read work only". Pick
one wording.

## 3. Non-blocking notes

### N1 — the named live maps do not match the code

`spec.md:288` and `design.md:624-625, 648` name five live maps:
`built`, `queued`, `masks`, `dirty`, `queuedTick`. At `dc2e790`:

- `built` and `queued` are `LinkedHashMap` fields
  (`WorldQueryStore.java:99-100`).
- `masks` is a **local** inside `publish()` (`:502`); the published map is the
  immutable `MaskSnapshot.masks`, not a live map.
- `dirty` is a per-`Entry` `boolean` field (`:111`), not a map.
- `queuedTick` does not exist anywhere in the Java sources at `dc2e790`
  (`git grep queuedTick dc2e790 -- '*.java'` is empty).

The "one owner thread" intent is right, but the list should be the actual live
state: `built`, `queued`, and the `Entry` fields mutated with them
(`dirty`, `rebuildPending`, `staleUnknown`, `targets`, `builtTick`), or simply
"the live store maps `built` and `queued` and the entries they hold".

### N2 — the walk worker never reads `maskSnapshot()` / `nowTick()`

`spec.md:295-296` (requirement) and the scenario's THEN say the worker
"reads `maskSnapshot()`, `nowTick()`, `dimension()`". At `dc2e790` the
`maskSnapshot()` and `nowTick()` reads are taken on the **calling** (server)
thread in `QueryEngine.start`/`startStoreOffThread`, before the worker
starts; the worker itself calls only `store.dimension()` (a `final String`
field) and `initTicker` while the task runs. The claim is harmless in
intent, but it should read "the worker reads only values captured from
`maskSnapshot()`/`nowTick()` and the final `dimension()` string".

### N3 — the culprit-thread attribution is verified, but the scenario's WHEN is a bit loose

The root cause is confirmed from the 14:37:33 log: the `EventBus.post` fires
`BlockEvent.BreakEvent` on `region-engine-worker`, `WorldQueryEvents.onBlockBreak`
→ `onBlockChange` → `markDirty` → `built.get` (access-ordered
`LinkedHashMap`, `:99`) → `publish()` → `for (... : built.entrySet())` at
`WorldQueryStore.java:503`, CME. So `built.get` being structural and the
event-listener path racing `publish()` is accurate.

But the scenario's WHEN (`spec.md:305-307`) says "while the server thread's
tick is iterating ... in `publish()`". Both threads run `publish()`, and the
CME in the log is thrown on the worker's own `publish()` while the server
thread iterates. The scenario should say "while any other thread is iterating
`built` in `publish()`" (or "concurrently with the tick's `publish()`"), so
the test 7.4 writes the right harness (a foreign `markDirty` while the
server thread's `publish` is mid-iteration).

## 4. Checked and sound

- Delta-only scope: no live spec (`openspec/specs/`) edited; only the three
  change files touched.
- The fix direction (enqueue + tick drain; unload defers `s.clear()`) is a
  valid way to make the live maps single-owned. The foreign-thread entry
  points are indeed `onBlockChange`/`onChunkChange` (`WorldQueryService.java:1144-1156`
  → `s.markDirty` / `s.markColumnDirty`, `WorldQueryStore.java:178-199`), and
  `onLevelUnload` (`:1158-1167`) does `s.clear()`. The other `publish()`
  callers (`tickBuild`, `queue`, `requeue…`) run on the server thread.
- `stores` is a `ConcurrentHashMap` (`WorldQueryService.java:81`), so
  removing the entry immediately in `onLevelUnload` is safe for the tick's
  iteration (`:1072`) and for `index()` (`:1551`).
- The failed run's second symptom (`query_ms` = 0 on the normal path) is
  confirmed at `dc2e790`: `recordTickAccounting` has no `fineNs` parameter
  (`:186-200`), and the only `fineNs` consumer is `recordSearchAccounting` in
  the `stores.isEmpty()` branch (`:1061-1065`); the normal path passes
  `(elapsed, cubesBuilt, columnsRead, pending, drainNs, buildNs, liveNs, now)`
  at `:1105-1106`.

## 5. Tasks and validation

- `openspec validate world-query-coarse-to-fine --strict` → valid, rc 0.
- `openspec validate --all --strict` → 38 passed, 7 failed of 45 (baseline).
- Tasks 7.1–7.4 match the text above; 7.3 should carry the `elapsed` wording
  once B1 is resolved.

## Verdict

**CHANGES NEEDED** — resolve B1 (re-base the tick's `elapsed` to start at the
fine drain, or restate the identity), and fix N1–N3. Then the delta can PASS
and code follows.

# Code review — `3da6884` (world_query run 7: CME in `publish()` fix + fine-read accounting)

**Verdict: CHANGES NEEDED** (two text/spec-delta corrections; the code itself is sound).

Reviewed at `git rev-parse 3da6884` in a detached worktree; the range `984eaf8..3da6884` is the run 7 implementation
(one code commit, `a4046ab` is the tasks tick and is not in this range).

## 1. What the commit does

- **Root-cause fix (one owner thread).** `WorldQueryService.onBlockChange` / `onChunkChange` / `onLevelUnload`
  (public `ServerLevel` overloads at `:1213-1241`, plus the `String dimKey` test seams at `:1225-1244`) now only
  `storeEvents.add(...)` into a `ConcurrentLinkedQueue` (`:91-92`). `drainStoreEvents()` (`:1151-1168`) is called from
  `tickUnguarded` (`:1081`) after the fine-read drain and before the drain/rebuild/build slices, and does
  `markDirty` / `markColumnDirty` / `stores.remove + s.clear() + columnStores.remove` on the server thread.
- **Defense in depth.** `WorldQueryStore.built` is now **insertion-ordered** (`new LinkedHashMap<>(256, 0.75f, false)`,
  `WorldQueryStore.java:104`) instead of access-ordered, so a stray `built.get` off the server thread is no longer
  structural. `put()` (`:781-791`) still evicts the first entry in iteration order.
- **Fine-read accounting.** `fineStart` is taken at `:1075` before `fineQueue.drain` (`:1076`); `fineNs = now - fineStart`
  (`:1077`); `elapsed = now - fineStart` (`:1140`) now includes the fine drain; `recordTickAccounting(elapsed,
  cubesBuilt, columnsRead, pending, fineNs, drainNs, buildNs, liveNs, now)` (`:1143-1145`) counts a tick active when
  `cubesBuiltDelta > 0 || columnsReadDelta > 0 || fine > 0` (`:214-234`) and adds `fine` to `accQueryNs`.
- **Tests.** New `WorldQueryRun7Test` (5 tests): foreign-thread dirty events build and answer; `markDirty` on another
  thread during `publish` does not throw a CME; a dirty block event is not applied until the tick drains it; a level
  unload drops the store; the fine-read drain is counted in `query_ms` on a normal tick with no cubes built.

## 2. Verification I ran (at `3da6884`, detached worktree, `-Xmx2g`, `--max-workers=2`, `nice -n 19`)

| Check | Result |
|---|---|
| `WorldQueryRun7Test` | 5/5 pass (`BUILD SUCCESSFUL`, rc 0) |
| `worldquery.*` (7 classes incl. `WorldQueryRun7Test`) | 108 tests, 0 failures, 0 errors, 0 skipped |
| `HttpApiServerWorldQueryRouteTest` | 10/10 pass |
| `WorldQueryCallerTest` | 11/11 pass |
| **Mutant 1**: revert `built` to access-ordered (`true`) | **red**: `a_mark_dirty_on_another_thread_during_publish_does_not_throw_a_cme` FAILS at `WorldQueryRun7Test.java:194` (`assertNull(foreignError...)`), 5 tests / 1 failed |
| **Mutant 2**: make `onBlockChange` call `s.markDirty` synchronously | **red**: `a_dirty_block_event_is_not_applied_until_the_tick_drains_it` FAILS at `WorldQueryRun7Test.java:217` |

Both mutants the commit message claims bite. (My worldquery tally is 108 + route 10 + caller 11 = 129 against the
builder's "130/130"; not disputed, my counts come from the XML reports of the runs above.)

Cites checked at the rev: `WorldQueryStore.java:99-105` (field comment + both maps), `:781-791` (`put`/evict),
`WorldQueryService.java:91-92`, `:1075-1081`, `:1140-1145`, `:1151-1168`, `:1213-1244`,
`specs/bot-behaviors/spec.md:286-301` (requirement), `:305-320` (scenarios), `design.md:604-658` (§12c).

## 3. Blocking: spec delta text contradicts the code as shipped

**B1 — the requirement says the `built` map is access-ordered and that `get` is structural; the code makes it
insertion-ordered.**
- Requirement at `openspec/changes/world-query-coarse-to-fine/specs/bot-behaviors/spec.md:295-296` (read at `3da6884`):
  "A store `get` (the `built` map is access-ordered, so every `get` is structural) MUST NOT race any other thread's
  `publish()` iteration over `built`."
- Code at `WorldQueryStore.java:104`: `new LinkedHashMap<>(256, 0.75f, false)` — insertion-ordered. The commit's
  own field comment says "Insertion-ordered, not access-ordered (run 7, task 7.2)".
- Consequence: the requirement's parenthetical is now false, and the **eviction policy changed from LRU to FIFO**
  (`design.md:66` "kept while loaded (bounded LRU, §2)"; `put()` `:781-791` evicts the head of iteration order).
  No test pins recency (`WorldQueryCoreTest.lru_evicts_the_oldest_cube_beyond_the_ceiling` only fills and evicts the
  first inserted), and the spec delta passed in round 3 never mentioned the map-order change.
- The round-3 requirement's normative clause is satisfied by the one-owner-thread queue alone; the insertion-order
  change is defense in depth. Either:
  (a) keep the code and update the delta: amend the requirement parenthetical and `design.md:66` to say the `built`
  map is insertion-ordered (FIFO eviction) and why; or
  (b) revert `accessOrder` to `true` (the requirement text then stays true).
  Whichever, the code comment at `WorldQueryService.java:91` ("The live store maps are access-ordered and touched
  only on the tick thread") is itself false after this commit and should be corrected.

**B2 — design §12c says `onLevelUnload` removes the store from `stores` immediately; the code defers removal to the
tick.**
- `design.md:632-633`: "`onLevelUnload` also defers `s.clear()` to the tick thread (the store is removed from
  `stores` immediately)."
- Code at `3da6884`: `onLevelUnload` (`WorldQueryService.java:1235-1242`) only enqueues a `UNLOAD` event; the
  `stores.remove(ev.dimKey())` happens in `drainStoreEvents()` on the next tick (`:1161-1165`). The requirement at
  `spec.md:291-293` correctly says unload events "MUST only enqueue ... drained by the tick on the server thread",
  so the design line is the stale half.
- Fix: delete the parenthetical ("the store is removed from `stores` immediately") from `design.md:632-633`.

**B3 — the delta's line pins went stale with this commit.**
- The round-3 delta pins the tick body to `WorldQueryService.java:1043` (`spec.md:302`, `design.md:647`, `tasks.md:59`)
  and the fine-read drain to `:1044` (`spec.md:324`). Those were right at `984eaf8`; this commit inserted the
  store-events code above `tickUnguarded`, so at `3da6884` `:1043` is inside `tick(MinecraftServer)` and the fine
  drain is at `:1076` (`fineQueue.drain`), `tickUnguarded(Predicate)` at `:1068`, `fineStart` at `:1075`.
- Fix: update the four citations to the `3da6884` lines, or drop the bare line numbers and name the method/field
  (`WorldQueryService.tickUnguarded`, `fineQueue.drain`).

## 4. Non-blocking notes

- `WorldQueryRun7Test`'s accounting test asserts `a.cubesBuilt == 0` and `a.queryNs > 0` on a tick with `fineNs > 0`;
  the `|| fine > 0` active branch with no stores (`stores.isEmpty()` path, `:1086-1090`) calls
  `recordSearchAccounting(fineNs, ...)` which is pre-existing, so the empty-stores path's `query_ms` is unchanged.
- The drain is after `fineQueue.drain` (`:1076`) and before `workStart`, so `drainStoreEvents()` time lands in
  `other` (within `elapsed`). Consistent with the `recordTickAccounting` comment.
- `WorldQueryCallerTest` (11) and the route test (10) pass; the `WideSearchBehavior`/`MineBehavior` callers go
  through `queryDirect` on the tick, unchanged.
- The `WorldQueryStore.built` insertion-order change also changes one nuance: a rebuilt cube `put(k, e)` for an
  existing key keeps its original insertion position (LinkedHashMap does not move an existing key), so a frequently
  rebuilt cube ages from first insertion. Mentioned under B1 since it is the same behaviour change.

## 5. Files

- `src/main/java/com/sigmastrain/aiplayermod/worldquery/WorldQueryService.java`
- `src/main/java/com/sigmastrain/aiplayermod/worldquery/WorldQueryStore.java`
- `src/test/java/com/sigmastrain/aiplayermod/worldquery/WorldQueryRun7Test.java`
- `openspec/changes/world-query-coarse-to-fine/{design.md, specs/bot-behaviors/spec.md, tasks.md}` (from `984eaf8`,
  unchanged in this commit; B1/B2 are delta-text corrections needed here)

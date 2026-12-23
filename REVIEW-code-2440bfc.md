# Code review — run 7 delta text `2440bfc` (B1 FIFO built, B2 unload deferral, B3 line pins)

**Verdict: PASS**

Reviewed rev: `2440bfc` ("run 7 delta text: insertion-ordered built (FIFO), deferred unload removal, current line pins")
Row: `qitem-20261223163104-dcdd922b0b6b8670`
This re-review follows `REVIEW-code-3da6884.md` (CHANGES NEEDED, B1–B3 text fixes). The code change itself was already validated there; this round is the delta text of the three fixes plus one comment in `WorldQueryService.java`.

Range `3da6884..2440bfc`: 4 files, +17/−17 — three change files plus a 2-line comment in `WorldQueryService.java`. No production behaviour change. `openspec validate world-query-coarse-to-fine --strict`: valid (rc 0); `--all --strict`: 38 passed / 7 failed of 45 (baseline unchanged).

## Fixes confirmed at `2440bfc`

### B1 — `built` is now described as insertion-ordered (FIFO), matching the code
- `WorldQueryStore.java:104` is `new LinkedHashMap<>(256, 0.75f, false)` (accessOrder false).
- `specs/bot-behaviors/spec.md:295-297`: "the `built` map is insertion-ordered, `accessOrder` false, so a `get` is not a structural change and eviction is FIFO" — matches the code.
- `design.md:66`: "a chunk is built once and kept while loaded (bounded FIFO, §2)" — the LRU wording is gone from the summary line.
- `design.md:614`: root cause rewritten in the past tense ("`built` was an access-ordered `LinkedHashMap` ... at `dc2e790`") — historical, accurate.
- `tasks.md:58` (7.2): "`built` is insertion-ordered (accessOrder false, FIFO eviction)".
- `WorldQueryService.java:85-90`: comment now reads "The live store maps (`built` is insertion-ordered) are touched only on the tick thread ..." — no longer claims access-ordered.

### B2 — `onLevelUnload` deferral described correctly
- `design.md:632-633`: "`onLevelUnload` also defers the store's removal from `stores` and its `s.clear()` to the tick thread (`drainStoreEvents`)."
- Code: `WorldQueryService.java:1237` and `:1242` (the two `onLevelUnload` overloads) only enqueue `StoreEvent.UNLOAD`; the tick's `drainStoreEvents` at `:1163-1166` does `stores.remove`, `s.clear()`, `columnStores.remove`. Matches; the "removed from `stores` immediately" parenthetical is gone.

### B3 — line pins resolve at `2440bfc`
- `tickUnguarded` (Predicate overload) — `WorldQueryService.java:1068`; `fineStart` — `:1075`; `fineQueue.drain` — `:1076`; `drainStoreEvents()` — `:1081`.
- `spec.md:302-303`: "pinned to `tickUnguarded` from `WorldQueryService.java:1068`, `fineStart` at `:1075`" ✓
- `design.md:646-647`: same pins ✓
- `tasks.md:59` (7.3): same pins ✓
- `spec.md:324`: "`WorldQueryService.fineQueue.drain` at `:1076`" ✓

## Non-blocking notes
- `design.md:157` still says "the LRU" in the transient-memory budget sentence ("plus the serialized masks (≤ 0.44 MB) + the LRU"). The cache it names is the same `built` map now FIFO. It is a cost sentence, not a requirement, and the cache is still bounded; wording only.
- The `tasks.md` 7.1–7.4 boxes are ticked (`[x]`) in the same commit as the text, before this PASS; the usual pattern in this change, not a finding.
- No other spec text claims LRU/access-ordered for `built` (grep of the delta and live specs: only the unrelated skill-layer and bot-memory LRU lines, and design `:157`).

## Checks run
- `git diff 3da6884..2440bfc` read in full.
- Detached worktree at `2440bfc`: line pins read with `grep -n`/`sed`, map constructor read, unload branch read, field comment read.
- `openspec validate world-query-coarse-to-fine --strict` — valid, rc 0.
- `openspec validate --all --strict` — 38 passed, 7 failed (45) — baseline.
- No test run this round: the only Java change is a comment (2 lines in `WorldQueryService.java`), no executable code changed since `3da6884`, whose tests and both mutants were run and are recorded in `REVIEW-code-3da6884.md` (WorldQueryRun7Test 5/5; worldquery.* 108; route 10/10; caller 11/11).

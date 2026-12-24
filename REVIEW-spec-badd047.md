# Review: run 9 spec delta round 3 at `badd047` — PASS

Rev `badd047` (builder branch `minecraft-wt-deepseek`), round 3 of the run 9
spec delta for `world-query-coarse-to-fine` (§12e). Delta from round 2 (`08e8654`)
is openspec only: `design.md`, `specs/bot-behaviors/spec.md`, `tasks.md`
(3 files, +37/−22). No code, no live spec.

## Verdict: PASS

Both blockers from `REVIEW-spec-08e8654.md` are fixed and the new claims hold
against the code at `badd047`.

### B1 (round 2) — the settle signal hung on a lock that did not exist: FIXED

The delta now says the store has no lock at `08e8654` and ADDS one:
`private final Object changeLock` with a `ReentrantLock`-backed
`Condition changeCondition = changeLock.newCondition()`, plus a
`volatile long changeGen`. `publish()` takes `changeLock`, increments
`changeGen`, assigns `maskSnapshot`/`snapshot` and rebuilds `masks` under it,
and signals `changeCondition` before releasing.

Checked at `badd047`:
- `WorldQueryStore` has no `synchronized` method and no lock object
  (`grep -n 'synchronized|ReentrantLock|newCondition|changeLock|changeGen'`
  → rc 1). The "no lock" premise is true.
- `publish()` is `public void publish()` at `WorldQueryStore.java:522-541`, a
  plain unsynchronised method that assigns two `volatile` fields
  (`maskSnapshot` `:496`, `snapshot` `:515` — exactly two) and rebuilds
  `masks`. The "two volatile fields" claim is true.
- `publish()` is called from `:197, :212, :321, :324, :600, :635, :701,
  :812, :936, :1034` — all inside the store's own methods on the tick path;
  none is under a lock.

### B2 (round 2) — `QueryEngine.snapshot()` did not exist: FIXED

The text now drops `QueryEngine.snapshot()` and `WorldQueryStore.snapshot()`
and names `WorldQueryStore.maskSnapshot()` (`:499`, the `volatile MaskSnapshot`
reference) as the fresh read. Checked at `badd047`:
- `grep -n 'snapshot()' QueryEngine.java` → no hits; no such method.
- `public MaskSnapshot maskSnapshot() { return maskSnapshot; }` at
  `WorldQueryStore.java:499`, field at `:496` — a safe off-thread read.

### Non-blocking items from round 2: fixed

- N0: the hand-back path is now cited as `QueryEngine.applyRequests(e.getValue(), walk)`
  at `WorldQueryService.java:1181` (the tick loop calls it at `:1181`, inside
  the walk loop `:1176-1184`), with `applyWalkRequests` (`:1632`, the public
  wrapper that calls `applyRequests`) named. Both cites resolve.
- N2: the re-check now reads the fresh `maskSnapshot()` taken on wake.
- N3: task 9.7's mutant list — left as is; the extra mutant is optional and
  does not block.

### Cites checked at `badd047`

- `publish()` `:522-541` — matches.
- `WorldQueryStore.java:499` (`maskSnapshot()`) — matches.
- `WorldQueryService.java:1181` (`applyRequests` in the hand-back loop) — matches.
- `WorldQueryService.java:1632` (`applyWalkRequests`) — matches.
- `recordSearchAccounting(...)` at `:1601` — matches (`:1601-1602`).

### Validation (at `badd047`, detached worktree `/tmp/rev-badd047-mine`)

```
openspec validate world-query-coarse-to-fine --strict  → valid, rc 0
openspec validate --all --strict                       → 38 passed, 7 failed (45 items)   (baseline)
```

### Remaining (non-blocking)

- `design.md:1017` says `private final Object changeLock (a ReentrantLock-backed
  Condition changeCondition = changeLock.newCondition())` — the parenthetical is
  literally a `Condition`, not a lock. Fine as an intent note, but the field
  type of `changeLock` is `Object` while `.newCondition()` is a `ReentrantLock`
  method; the builder will settle it in code. Not a spec defect.
- `tasks.md` 9.2 still says "the walk records `changeGen` before each
  `pending()` check" — consistent with the design.
- No `openspec` archive step yet; that waits for code.

-- Review: minecraft-reviewer@minecraft, run 9 spec delta round 3 (badd047)

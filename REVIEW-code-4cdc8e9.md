# Code review: world-query coarse-to-fine at 4cdc8e9

Scope: `git diff 7b2087e..4cdc8e9` (16 files: openspec change, 7 worldquery classes,
MineBehavior/WideSearchBehavior wiring, HttpApiServer routes, agent client + tests).

## Round 1 (spec PASS at 7b2087e) blockers

Each re-checked against its source after the sweep; the sweep does not implement the
`WideSearchBehavior` caller's installed contract.

1. **BLOCKER — `WideSearchBehavior.beginShell()` re-issues the whole-extent query on every shell.** `tryShellQuery(radius)` calls `WorldQueryService.query(radius)`, and the service answers `ShellGeometry.shellSequence(radius)` — the ladder from `radius` up (`:514`, `CoarseQuery.java:71`, `ShellGeometry.java:46-56`). A `NONE_CLEAN` / `NONE_UNLOADED` answer sets `Phase.EXPANDING` and returns with the shell index unadvanced (`WideSearchBehavior.java:164-181`); `tickExpanding` increments `shellIndex` and calls `beginShell()` again (`:569-589`), which queries the next radius — the same remaining extent. So a no-hit search repeats the identical answer once per shell (start 64 → 4 calls, each returning shells 64..512). The `HIT` path itself is fine (`best.shell()` is logged and `onFound` ends the search); the fault is the no-hit path. Either query the start radius only once (record the answered shells and skip the query in later `beginShell()` calls) or query the single shell per call (`shellSequence` of one radius). Design §7's "calls `api.world_query` per shell instead of the cell round-robin" does not say the per-shell call returns the whole ladder above it. Also: `NONE_CLEAN`'s log says "none (loaded cubes, 0 unloaded)" for the whole remaining extent but is printed under the current shell index.

2. **BLOCKER — no test drives either behaviour caller.** `tasks.md:17-18` (2.6/2.7) are ticked
   (`[x]`), but the only Java test touching the query is `WorldQueryCoreTest` (the diff adds no
   other test; no behaviour test references `world_query`), and `agent/test_world_query.py` tests `api.py` helpers only —
   no test mocks a `MineBehavior` or `WideSearchBehavior` loop through a query answer. Task 2.7's
   "budgeted == unbudgeted answers on the existing wide-search fixtures" and "fallback path" are
   not exercised: the caller wiring is wholly untested, and blocker 1 is exactly what a caller test
   would have caught.

## Second-round notes (non-blocking)

- `MineBehavior` marks the query tried per radius/target once (`queryTriedRadius`); a later hit
  path resets `radiusIndex = 0`. That matches design §7's "on `nearest: null` escalates its radius
  as today", fine.
- `WideSearchBehavior` `NONE_UNLOADED` reports `unloadedCubes` summed over the shells from the
  start radius up, matching the spec's "each shell reports its own unloaded cube count" only in
  aggregate — the per-shell counts are in the answer, not the report. Non-blocking.
- `agent/api.py` `usable_answer` accepts any dict with a `targets` map; an error body with
  `targets` would read as an answer. The Java 503/400/413 bodies carry no `targets`, so this is
  defensive only.

## What is sound

- Coarse mask 64×64×64 bits = 64 B plain, zlib 12–41 B per cube; ring counts 24/30/96/336/1,248,
  box counts 24/54/150/486/1,734; all-absent 81.3 KiB, all-hit ≤ 278 KB; 433.5 KB plain; the
  16,384 B answer cap and its compact test; 413 on mask-map overflow; 400 on >8 targets; clamp
  to 1024 with `radius_clamped`; 503 on join expiry — all match the spec delta at 4cdc8e9.
- `ringCubeCoords`/`columnInRing` tests pin straddlers and wholly-inner columns; the mask-word
  OR test pins two bits in one word; the LRU ceiling and tick-budget tests pin eviction and the
  one-cube floor.
- `openspec validate world-query-coarse-to-fine --strict` rc 0 at the rev; `--all --strict`
  38 passed / 7 failed, the same baseline.

## Verdict

CHANGES NEEDED: blockers 1 and 2 above. Re-submit with one query call per search (or an explicit
per-shell extent), and at least one behaviour test that drives a caller through the query and
the fallback.

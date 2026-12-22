# Spec-delta review: world-query-coarse-to-fine delta at 9e17e84 — CHANGES NEEDED

Rev: `9e17e84` (delta `1fe0285..9e17e84`: `e27b3c1` + `9e17e84`, openspec only —
spec.md +91, design.md +41). Row `qitem-20261222124633-44dca4a6aa5b65b0`.
Scope: spec-delta wording before failing-first tests and code (not the code).

`openspec validate world-query-coarse-to-fine --strict` -> valid (rc 0).
`--all --strict` 38 passed / 7 failed (45), the same baseline.

## Verdict: CHANGES NEEDED — two contradictions inside the delta

### B1 — `design.md` §5 "Bounded" (lines 210–213) still states the superseded ladder rule

`design.md:210-213`:
> The extent: when the start radius is below 512 the ladder yields at most 6
> shells (32, 64, 128, 256, 512 and the supplied radius if it is not on the
> ladder — 512 ceiling); when the start radius is already ≥ 512 the single
> shell is that radius clamped to 1024, so start 1024 yields 1024 alone.

That flatly contradicts the requirement (`spec.md:11-16`: "a starting radius
at or above 512 walks the ladder up from 32 to its own radius ... start 1024 →
32, 64, 128, 256, 512, 1024"), the new scenario (`spec.md:157-165`), and
design §3 (`design.md:58-65`, the same new rule).
The code at this rev (`ShellGeometry.java:46-56`, `ceiling = Math.min(start >=
512 ? start : 512, MAX_RADIUS)`) still implements the old rule, so this
design sentence also contradicts the requirement the code must now meet.
Fix: replace the extent sentence in §5 with the new rule (the ≤ 6-shell bound
still holds: 32, 64, 128, 256, 512, R; for R = 1024 → 6).

### B2 — `spec.md` ghost-load bullet says the worker "builds the coarse/fine entry"

`spec.md:177-184`:
> a background worker reads that chunk's saved NBT from the region storage
> ... parses the section palettes and builds the coarse/fine entry, then
> discards it.

The same requirement says 10 lines later (`spec.md:185-188`):
> an unloaded chunk's disk copy ... is used as a hint (the coarse mask), and
> the fine read repeats the loaded-chunk path before reporting a hit. A hit
> from saved data is confirmed by a loaded read before it is reported.

Design §9b (`design.md:330-332`) agrees: "an unloaded column's disk copy is
a hint (coarse mask only); a fine hit in an unloaded column is not reported
without a loaded read". And the fine layer is live-only (`spec.md:173-176`:
"the call path reads a block through the already-loaded view (`hasChunk` then
`getBlockState`)").
So the unloaded worker cannot build a fine entry; it builds the coarse mask
for that column. Fix: "builds the coarse mask entry for that column" (drop
"fine").

## Non-blocking notes

1. **No budget for a 1024 start.** The requirement says R is 1..1024 and
   "the work a call may do is fixed and advertised ... with the budgets over
   the whole extent at 4 targets", but the budget list stops at the 512 box
   (1,734 cubes, 278.0 KB, `ms: 50`). With the new ladder a start of 1024 (or
   768) walks to that radius: the box is `ceil((2s+1)/64)² × 6` = 6,534 cubes
   at 1024 (3,750 at 768), which no listed byte or ms bound covers; the
   "≤ 50 ms on the server thread" sentence is scoped to "the full 512 extent".
   State the 1024-extent budget or scope the 50 ms claim explicitly.
2. **`tasks.md` is stale and has no tasks for the new work.** Task 2.3 (ticked)
   still says "whole extent 32..512 answered in one call"; task 2.4's budgets
   stop at 512; there is no task for the ladder-from-32 walk, the ghost load
   (off-thread saved-NBT read, never-loaded/never-generated), the empty-shell
   fine-read rule, or the 400 ms-cap wording. Add them and fix 2.3's wording.
3. **API hedge inside the requirement.** `spec.md:179-181`: "(the real 1.21.1
   API — `ChunkStorage` / `IOWorker` / whichever the found API is)" — a
   requirement should name the API; design §9b names it.
4. **§9b line-node cites unverifiable here.** The `ServerChunkCache.java:55`,
   `ChunkMap.java:101`, `ChunkStorage.java:105`, `IOWorker.java:137/140/42`,
   `RegionFileStorage.java:53`, `ChunkSerializer.java:85/70-71`,
   `ChunkMap.java:173` cites were not checked (no 1.21.1 sources on this VM;
   the class/method names are the usual 1.21.1 shape). Scoped absence.
5. 
## Scenarios dropped by name check (asked in the row)

Pre-delta `1fe0285` had no "World Query Build Never Loads Chunks"
requirement (that wording appeared at `e27b3c1`); `e27b3c1` had the requirement
with two scenarios ("An unloaded chunk is never loaded by the query or the
build"; "The build stays within its per-tick budget"). `9e17e84` renames the
requirement to "World Query Never Loads a Chunk (Loaded Live, Unloaded From
Saved Data, Never Generated)" and replaces those two scenarios with four
(512 search never loads / saved data read off-thread / never-generated is
unknown / per-tick budget and index settles). The "unloaded cube count is
reported, not a hit or absence" content is still in the existing scenario
"Unloaded cells are never reported as absent" (`spec.md:79-83`). No
requirement or scenario is dropped without its content being covered.

## Checked and sound

- Ladder examples: 512 → 32, 64, 128, 256, 512; 768 → 32..768; 1024 →
  32..1024. Cube counts 24/54/150/486/1,734 (32..512), 3,750 (768), 6,534
  (1024) recomputed from `ceil((2s+1)/64)² × 6`.
- "At most 6 shells" still holds under the new rule (32, 64, 128, 256, 512,
  R; 1024 replaces the off-ladder slot).
- 503 wording: "the 503 is sent only after the route has actually waited the
  400 ms cap — a call that ends sooner with no answer is not reported as a
  400 ms timeout" is consistent with design §5's latency paragraph and with
  the 400 ms cap in code (`WORLD_QUERY_CAP_MS`).
- Empty-shell bullet: consistent with the "Built masks only" bullet and the
  "A shell not yet built is pending, not a live scan" scenario.
- `e27b3c1`/`9e17e84` are openspec-only; `proposal.md` untouched; no live
  spec change.

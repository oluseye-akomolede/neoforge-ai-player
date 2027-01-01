# Design: bot sight — "what's around me" on the coarse-to-fine map

Status: spec-first proposal for review. **No code in this change.**
Owner choice 2026-12-31 (lead row qitem-20261231163901-2b7acac6): bot sight
(option 1) over glasses. Scope from the sight row
qitem-20261219183222-5a24cd70c2abfd0c and lead row
qitem-20261231163901-2b7acac6. Source of the idea: owner, 2026-12-xx (the
compression can help the bots catalog the world around them).

## 1. The goal, in one line

**`sight(origin, radius, top)` → per block kind around the bot: nearest
position + distance, and a rough block count**, out to 64/128 blocks, read
from the coarse cubes the world-query already builds. The planner sees it
each turn, in place of today's tiny radius-5 nearby-blocks line.

The owner's failure: on an island the bot cannot say "how big is the island".
The world-state each turn shows `near_blocks(r=8): grass_block(2),
dirt(2), …` — eight blocks only.

## 2. What exists today (the gap)

- **Planner view**: `agent/agent.py:_local_terrain_summary` → `api.blocks(name, 8)`
  → `POST /bot/{name}/blocks`. The route ignores the radius and returns
  `BotPlayer.getCachedBlocks()` — a fixed radius-5 scan (11³ blocks),
  refreshed every 40 ticks, at most 2 positions per block id
  (`NEARBY_BLOCKS_PER_ID = 2`). Cost: 11³ block-state reads per refresh on
  the server thread, per bot.
- **The coarse-to-fine index** (`worldquery/`): 64³ cubes of k=8 coarse
  cells (512 cells, one 512-bit bit mask **per target id**). Built lazily
  from chunk section palettes (live) or saved column data (unloaded
  columns), off the server thread. A query names ≤ 8 block ids; the walk
  goes shells 32 → 64 → … up to the radius, nearest-first, fine-reads the
  coarse-hit cells under a shared 2 ms/tick budget, and answers
  `nearest` + `hits` per target; it stops at the innermost hit shell
  (run 13).
- **The gap**: a query only answers the ids the caller already names. Sight
  asks "what kinds are around me", which the caller does not know in
  advance. The coarse mask cannot answer that today — `feedSection` resolves
  a palette entry to a target index and ignores non-target entries, and an
  "any block" layer does not exist.

## 3. The design: a presence layer in the same cube + a sight walk

**No new index, no new store, no new thread.** Three small additions on the
existing 64³ cubes and walk; the existing `world_query` answers and its
per-target masks are unchanged.

### 3.1 Presence mask and per-kind tally, built with the cube

When a cube is already fed a 16³ section's palette + index (`feedSection`),
it has, in the same loop over the index, every palette entry — all kinds,
not just the targets. On that same pass the cube also records:

- **`presence`** — one more 512-bit layer (8 longs = 64 B per cube, like one
  target mask): a coarse cell bit is set when it holds **at least one
  non-air block**. "Non-air" is the palette entry `minecraft:air`; a palette
  entry the mod cannot resolve is treated as present (unknown, not absent).
- **`kindCount`** — a per-cube map `block id → block count` over the sections
  fed: the number of block positions in the cube whose state is that kind.
  This is the "rough count" source. Its size is bounded by the palette kinds
  in the cube (a few dozen in practice); it is a `HashMap<String,int>` per
  cube, not a per-cell array. A kind not in the map has count 0.

Both come from the same palette-index walk, so no second pass, no extra
memory read. The per-target masks are untouched.

Cost on the cube: +64 B plain mask per cube (zlib much less when empty), plus
the tally map (tens of entries). The build stays where it is (query-time,
off the server thread, inside the shared 2 ms/tick budget).

### 3.2 The sight walk

`SightQuery` is a nearest-first walk on the same cubes, shaped like
`CoarseQuery` (same candidate ring, same off-thread slice + handler-await,
same partial-answer rule):

1. **Shells**: the sight radius is a **ceiling**, same rule as world query
   (run 13d): the shells are the ladder from 32 up to the radius (64 → [32,
   64], 128 → [32, 64, 128], 100 → [32, 64, 100]; a sight radius below 32
   for tests only). Every shell up to the radius is walked; there is no
   early stop on the number of kinds found (the answer's `count` is over the
   walked cubes).
2. **Candidates**: for each shell, cubes of that shell are walked
   nearest-first by the **presence** mask (lower-bound cell distance first,
   the same ordering rule as `CoarseQuery`). A cube that is pending (a column
   still being built) is not read as empty; it is counted unknown.
3. **Kind confirmation (fine read)**: for an occupied coarse cell, a bounded
   fine read of its 8³ positions resolves which kinds it holds (the same
   fine layer and the same per-tick shared budget as world query). The first
   confirmed position of a kind, seen in nearest-first order, is that kind's
   **nearest** (exact position + `dist`). Kinds seen only in a coarse mask
   and never confirmed by a fine read are **not reported** (a ghost/loaded
   hint never becomes a hit — run 9/11 rules).
4. **Rough count**: per kind, the sum of `kindCount` over the cubes of the
   shells walked that are **fully read** (loaded, not pending). It is the
   number of blocks of that kind inside the walked extent — a lower bound
   when the walk is partial, and exact over the extent when complete. Cells
   of unloaded columns contribute nothing (their data may be stale) and the
   shell reports `unloaded`; a `partial` answer says so.
5. **Top N**: the answer is capped at `top` kinds (1..12, default 12 — the
   answer never reports more than 12 kinds), ordered by ascending nearest
   distance (ties by block id). Kinds beyond the cap are not listed.
6. **Progress and partial, like world query** (runs 13c/13d, unchanged):
   the walk publishes its partial answer at its bound; the handler reads the
   partial answer before expiring the walk (200 partial, never a 503 when an
   answer exists). 503 stays only for the case where nothing answerable
   exists and the worker has not finished by the deadline.

### 3.3 The wire format (`POST /api/sight`)

Request (JSON):

```json
{"origin": {"x": 0, "y": 70, "z": 0}, "radius": 64, "top": 12,
 "dimension": "minecraft:overworld"}
```

| field | rule |
|---|---|
| `origin` | required: `{x, y, z}` or `[x, y, z]` |
| `radius` | required integer; above 128 it is clamped to 128 with `radius_clamped: true`; below 1 or missing is 400 |
| `dimension` | optional, defaults to the origin's dimension; an unknown dimension is 400 |
| `top` | optional integer 1..12; the answer never reports more than 12 kinds |

Response 200 (compact):

```json
{"kinds": [
   {"kind": "minecraft:grass_block",
    "nearest": {"x": 1, "y": 70, "z": -3, "dist": 3.2},
    "count": 1234},
   {"kind": "minecraft:dirt",
    "nearest": {"x": 1, "y": 69, "z": -3, "dist": 3.6},
    "count": 980}],
 "partial": false,
 "radius_clamped": false,
 "ring.unloaded": 0,
 "ms": 4, "bytes": {"plain": 312}}
```

- `kinds` is at most 12 entries (and at most `top`), nearest first. A listed
  kind was confirmed by a fine read, so `nearest` is an object `{x, y, z,
  dist}`; `count` is the rough block count as in §3.2(4). A kind tallied but
  never confirmed by a fine read is not emitted (no `nearest: null` entry).
- `partial: true` when the walk did not finish its extent (a listed `count`
  is then a lower bound); omitted/false for a complete answer.
- `ring.unloaded`: the count of walked-extent cubes in unloaded chunks.
- `ms` and `bytes`: the walk's own timing/bytes accounting, in the same
  shape as the `world_query` answer — `WORLD_QUERY` writes `bytes` as an
  object, `{"plain": plainBytes}` (no other member today), so the example
  above shows that object shape.
- Body cap **8,192 B** (a `top`-bounded list is far under it).
- 400 for malformed input (malformed JSON, missing or non-numeric origin,
  radius < 1, unknown dimension, `top` < 1).

### 3.4 Planner integration (`bot-behaviors` / `l3`)

The planner's per-turn world state carries a **sight line** built from the
structured answer, in place of today's `near_blocks(r=8)` line:

```
sight r=64 total 12 kinds, shown 8: grass_block x1234 @(1,70,-3) 3.2m;
dirt x980 @(1,69,-3) 3.6m; ... (+4 kinds, partial)
```

- The line lists at most `kindBudget` kinds (prompt budget: 8 kinds, one
  short entry each: kind, count, nearest position + distance); sorted
  nearest first. `total kinds` is the count of kinds seen in the answer.
- The line is built only from the answer's structured fields; it adds nothing
  the answer did not say (unknown is never written as absent).
- If the sight call fails (unavailable, 503, timeout), the line falls back to
  today's `near_blocks(r=8)` text; the planner is never blocked on sight.
- The line is logged in the turn's `near` summary the same way (replacing
  the `near_blocks` text) — no log of individual block positions beyond the
  per-kind nearest, which is now part of the sight.

### 3.5 Costs and budgets (unchanged ones)

- Cube build: one extra 512-bit OR in the existing palette loop; one map
  increment per position for the tally (the same positions the loop already
  visits). No extra scan.
- Walk: same shared 2 ms/tick budget as world query (`TICK_BUDGET_NS`), the
  same handler await + 400 ms route bound + 50 ms deadline, no server-thread
  wait, no new timeout.
- Memory per cube: +64 B presence mask + the tally map. A 512³ extent is
  8³ = 512 cubes: +32 KB masks; tallies are a few KB.
- Answer: ≤ 8,192 B.

## 4. Alternatives considered

| option | why not |
|---|---|
| Keep per-target masks only; sight asks for a fixed list of common kinds (dirt, stone, log …) | not "what's around me": a kind not on the list is never reported; the island test needs any kind present |
| Build a second, per-kind index | the row says: reuse the same cubes, do not build a second index. Adds a second cache to keep fresh, doubles build time |
| Read the whole 64³ cube's fine positions for sight | 262,144 reads per cube on the walk; the walk is tick-budgeted. The presence mask narrows to occupied cells first, and the fine read resolves only those cells |
| Feed the planner today's `getNearbyBlocks` at a larger radius | the 11³ scan is server-thread work; a 64-block radius is ~64× the reads on the tick thread. The whole point of the query map is that the scan is off-thread |

## 5. Risks and open questions for the lead

1. **Kind confirmation cost**: nearest-first, each occupied cell needs a fine
   read until its kinds are named. The walk stops when `top` kinds are
   settled (distance order). If a cube has dense occupied cells, the first
   shell may not settle 8 kinds inside the bound → partial answer. Accepted:
   partial is explicit. The bound is the existing walk bound.
2. **`count` accuracy**: the rough count is a block count over the walked
   cubes. Over a partial walk it is a lower bound. Should the spec say
   "rough count = block count over the walked cubes" (this proposal) or
   "cell count"? Block count reads better to the owner; the same tally loop
   gives it free.
3. **Naming**: route `POST /api/sight` and line `sight r=64 ...`. The owner
   said "sight"; using that name in both. Does the lead prefer a mode on
   `POST /api/world_query` instead of a new route? A new route keeps the
   world-query contract (≤ 8 targets) untouched and reads clearly.
4. **Radius max**: sight is documented to 128; the route clamps to 128
   (a 256 radius still walks 32/64/128). The lead row names 64/128; no 256.
5. **The l3 "summary rather than a dump of positions" clause**: the sight
   line names one nearest position per kind, not a dump per block. The l3
   spec delta carries an ADDED requirement for the bot-sight line and a
   MODIFIED restatement (whole) of `Clarify or Refuse Instead of Inventing`
   (the requirement that owns the terrain-summary clause, its scenario, and
   the "terrain summary is logged once per plan call" clause), so the live
   spec no longer states "not individual block positions" beside the sight
   requirement. The restatement changes only the terrain-summary clause, its
   scenario, and the log clause's position wording; everything else is the
   base text verbatim.

## 6. Out of scope

Pathfinding / navigation to the nearest block (a walk order — sight only
answers), prospecting/unknown-kind reports, chunk loading, automatic
exploration, a second index, glasses, text summaries from an LLM, changes
to `world_query`'s targeted answers or its bounds.

## 7. Estimate (days, +/- 50%)

2–3 days of builder work with tests: cube presence + tally build (0.5),
sight walk with the fine kind-confirm step (1), route + wire format (0.5),
agent line + fallback (0.5), tests (1).

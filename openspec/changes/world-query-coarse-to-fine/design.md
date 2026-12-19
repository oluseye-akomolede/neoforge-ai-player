# Design: coarse-to-fine world query

Status: proposal for review (spec only). No code in this change.
Base: `docs/world-query/research.md` at 61ef02a (reviewer PASS at 4cf991d, errata 61ef02a).

## 1. The query, in one line

**`world_query(targets, origin, radius, limit?)` → nearest block positions per
target.** The caller names block ids; the engine answers `(x, y, z, distance)`
for each id within radius, nearest first, and says which XZ cells of the
answer box were **not loaded** so "no hit" always carries its coverage.

Nothing about the query goes to the planner. The planner gets whatever the
behaviour finally reports as a normal tool result or chat line (for example
`mine_iron`'s `found at 23,-12,53 (17 blocks away)`), exactly as today.

## 2. The data: what is stored, where

Server side, mod side (Minecraft process). No new database, no new service.

**Per chunk, built lazily the first time a radius covers part of it:**

| layer | resolution | contents | bytes / chunk (16×16×384) |
|---|---|---|---|
| `coarse8` | 8×8×8 cells (2×2×2 per chunk) | one 64-bit occupancy mask **per target id** | 8 B per target id |
| `coarse4` (optional) | 4×4×4 cells (4×4×4 per chunk) | one 64-bit occupancy mask per target id | 64 B per target id |
| `rle` | 1×1×1 | palette ids + RLE (existing measured encoding) | ~10 KB median per 64³ cube, worst 37,947 |

- Coarse masks are computed from the chunk's palette + block states at build
  time (a chunk has ~5 sections × 4,096 positions; built once, off the
  scan path).
- The fine `rle` is **not stored per chunk**. It is encoded on demand for the
  coarse cells a query actually touched (the "coarse-hit cells" of
  `search_sizes`): a 64³ cube's hit cells cost 368 B median (fine) for the
  pooled 9-hit cases.
- Targets are the ids the caller asks for; the mask is built for those ids
  from the chunk's palette, so an id absent from a chunk's palette costs a
  palette lookup and no mask.

## 3. How far we build

Only the cubes a bot's radius covers. The query's box is the origin's radius,
clamped to 64 blocks per axis around the origin (rings: the coarse ring is
64 blocks; a larger radius is answered as "extend the radius up to 512" by
escalation on the search side — see §7). No world-wide index is built; a
chunk is built once and kept while loaded (bounded LRU, §6).

## 4. Freshness

| event | effect |
|---|---|
| chunk load | cube slices of the chunk are built on first query (or on load, deferred to first query to keep load cheap) |
| block change inside a loaded chunk | **dirty the chunk's cube slice** — nearest coarse+fine layers rebuilt on next query; observed with a bounded event hook (a single `BlockEvent.BreakEvent`/`BlockEvent.EntityPlaceEvent`-class listener, plus our own mod's path: `setBlock` through the server); a hook that misses a change is covered by the re-verify below |
| chunk unload | slice dropped |
| query, coarse hit cell | the fine RLE is encoded from the **live** block states at query time, so any block change between build and query is seen in the fine layer; the coarse mask is re-verified when the chunk was dirty or its `lastVerified` is older than 100 ticks |

A query never reports a hit that is not in the live block states: the fine
layer is read fresh; the coarse mask only selects which cells to read.

## 5. Levels and the search algorithm

1. **Coarse ring, k=8.** Bit-pack the `(size/8)³` occupancy of the first
   coarse ring around the origin (one bitmap per target, zlib). 64³ cube →
   8³ = 512 bits → **~12–41 B** measured (median 37 B pooled). The ring
   radius is the bot's search radius; for radii > 64 the ring is tiled in
   64-block squares.
2. **Nearest coarse hit per target.** The ring index gives the candidate
   coarse cells in distance order. Ties broken by lower x, then y, then z
   (deterministic, same as `search_sizes`).
3. **Fine read of the hit cell(s) only.** For each target, the coarse cells
   in the current ring that are set; read the 8×8×8 positions of those cells
   from the live block states, encode as RLE only for the wire answer when
   the caller asks for the cell payload (e.g. a renderer); the search answer
   itself is the hit position list.
4. **Answer.** Per target: nearest hit `(x, y, z, dist)` or `none`; the list
   of ring cells not loaded (so `none` means "none in the loaded cells of
   the ring, N cells unloaded"); the bytes of the coarse ring and the cells
   read; the milliseconds taken.
5. **Escalation** (caller side, `WideSearchBehavior`): search the starting
   radius; on `none` in loaded cells, escalate to the next shell of
   `shellSequence` (the existing ladder) without re-reading the cells
   already searched — the coarse ring of the larger radius reuses the inner
   tiles.

## 6. Wire format and the HTTP API

A new **synchronous** route on the mod HTTP API (the `HttpApiServer` that
already serves the agent; `api.world_query`):

```
POST /api/world_query
{"targets": ["minecraft:oak_log"], "origin": {"x": 0, "y": 64, "z": 0},
 "radius": 64, "dimension": "minecraft:overworld"}
→ 200 {"targets": {"minecraft:oak_log": {"nearest": {"x": 3, "y": 64, "z": 11,
             "dist": 11.4}, "hits": 3}},
        "ring": {"cells": 512, "loaded": 500, "unloaded": 12},
        "bytes": {"coarse": 41, "fine": 419},
        "ms": 3}
```

- **Bounded**: at most 16 target ids per call; radius clamped to 64 (the ring
  unit) — larger radii are the caller's escalation loop, 8 rings at most
  (512 ceiling, same as the search ladder); the response body is at most
  **16,384 bytes** (the existing G2 payload bound; the measured coarse+fine
  is 384 B, the worst single hit 1,587 B).
- **Latency**: the query runs on the server thread in a *bounded* slice
  (≤ 5 ms per call, the same bound discipline as the snapshot refresh), and a
  call that would exceed it returns `"partial": {"ring_done_until": n}` so
  the caller resumes; no long task occupies a tick.
- **Payload for a renderer (later)**: `?cells=1` adds the RLE of the
  coarse-hit cells; same 16 KB bound; not consumed by this change.
- **No planner**: the world_query route is a bot-code API. The planner's
  `BotPlayer.getNearbyBlocks` terrain line and the 40-tick refresh are
  unchanged.
- **Unloaded cells**: every answer names `unloaded`; a hit in an unloaded
  cell is unknown, never reported as absent.

## 7. Caller: `WideSearchBehavior`

`WideSearchBehavior` keeps its shells, its `fuzzyMatch` target resolution and
its travel/progress semantics; its `SCAN` phase calls `api.world_query` per
shell instead of the cell round-robin. On a hit it paths to the block
position exactly as today; on `none` with `unloaded = 0` it escalates; on
`none` with unloaded cells it reports "no target found in N loaded cells (M
unloaded)". Entity targets and the player-sentry locate stay on their current
code path. The `2048` reads/tick scan loop is removed from the block path
(the query replaces it). `BlockScanCursor` stays for `MineBehavior`.

## 8. Fallback

If `world_query` is unavailable (older mod, error, timeout), the behaviour
uses the existing cell scan loop unchanged. The query is an optimisation of
the search, not a precondition.

## 9. Estimate (days, +/- 50%)

| part | work | days |
|---|---|---:|
| spec (this change) | done at review | 0.5 |
| mod: chunk cube build + coarse masks + dirty hook | Java, chunk events, tests | 2 |
| mod: query API + ring package/algorithm + budget | Java, HTTP route, tests | 1.5 |
| agent: `api.world_query` client + `WideSearchBehavior` caller + fallback | Python, tests | 1 |
| review rounds (spec + code) | | 1 |
| **total** | | **~6 days** |

Later consumers (dashboard 3-D view, glasses map) are not in this estimate:
they reuse the format and add their own rendering work.

## 10. Risks

- **Chunk build cost** on first query of a new radius: 16×16×384 palette +
  states per chunk; budgeted and resumable, measured before deploy.
- **Dirty-hook coverage**: a block change not seen by the hook makes a coarse
  mask stale until the next re-verify (100 ticks) or an explicit dirty; the
  fine layer is always live, so the worst case is a missed coarse candidate,
  never a false hit. The re-verify stamp bounds the staleness.
- **The data is built in the server process** with the existing memory; the
  per-chunk masks are 8 B per target id, the fine layer is transient.
- **Radius > 64** is tiled, so the query's answer is still the 64-ring unit;
  the behaviour's escalation is the loop.

## 11. Alternatives considered

- **Full-cube RLE per query** (design C): works, 10 KB median per cube, 50×
  the coarse-to-fine bytes, and the worst 64³ cube (37,947 B) does not fit
  the 16 KB bound.
- **Extend the 2.5-D `terrain_blocks`** (design A): surface-only, cannot
  answer below the surface; it stays the surface scan.
- **LLM-side summary** (rejected by the owner): no summary in the prompt;
  the consumer is bot code, not the planner.

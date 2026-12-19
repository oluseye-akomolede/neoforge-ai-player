# Design: coarse-to-fine world query

Status: proposal for review (spec only). No code in this change.
Base: `docs/world-query/research.md` at 61ef02a (reviewer PASS at 49612a2, review 2aeb80b; post-PASS errata 4cf991d and 61ef02a).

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

A chunk is 16×16×384 = 98,304 positions = 12 sections of 16³. The coarse
layers are per **cube**, not per chunk — a chunk is cut into 2×2×24 =
48 cubes of 8³ (by `coarse8`) or 4×4×96 = 384 cubes of 4³; the per-chunk
figure below is the sum over those cubes. One cube of 8³ is one 512-bit
mask (64 B plain, 12–41 B zlib — the measured range), one cube of 4³ is one
64-bit mask (8 B plain).

| layer | resolution | cube | mask per cube per target id | bytes per **cube** | bytes per chunk (all 12 sections), per target id |
|---|---|---|---|---|---|
| `coarse8` | 8×8×8 cells | 8³ | 512 bits | 64 B plain, **12–41 B zlib** | 48 cubes × 12–41 B zlib (plain upper bound 48 × 64 = 3,072 B) |
| `coarse4` (optional) | 4×4×4 cells | 4³ | 64 bits | 8 B plain | 384 cubes × 8 B = 3,072 B plain |
| `rle` | 1×1×1 | on demand | — | ~10 KB median, worst 37,947 B per 64³ cube | not stored per chunk |

The 64³ cube the measurements use is 8×8×8 `coarse8` cubes = one 8³ bitmap
of 512 bits = **64 B plain** (zlib 12–41 B) — the same size as §5 step 1.

- Coarse masks are computed from the chunk's palette + block states at build
  time (a chunk has 12 sections of 16³; built once, off the scan path).
- The fine `rle` is **not stored per chunk**. It is encoded on demand for the
  coarse cells a query actually touched (the "coarse-hit cells" of
  `search_sizes`): a 64³ cube's hit cells cost 368 B median (fine) for the
  pooled 9-hit cases.
- Targets are the ids the caller asks for; the mask is built for those ids
  from the chunk's palette, so an id absent from a chunk's palette costs a
  palette lookup and no mask.

## 3. How far we build

Only the cubes a bot's radius covers. The query's box is the origin's radius
per ring, **clamped to 64 blocks per axis around the origin**; a larger
radius is covered by the caller's escalation over `shellSequence` (the 64
rings of the ladder up to the 512 ceiling — §7) and the route reports
`radius_clamped: true` when it clamped. No world-wide index is built; a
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
   8³ = 512 bits → **12–41 B** measured for a hit cube (median 37 B pooled);
  an absent ring packs to a flat **12 B** in all 8 sampled cubes. The ring
   radius is the bot's search radius, clamped to a 64-block square around
   the origin: a radius above 64 is answered over that 64-block square and
   the response reports `radius_clamped: true`; the larger radius is the
   caller's escalation over `shellSequence` (§5 step 5).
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
   64-block squares (the cubes already built and verified, §6 LRU).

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

- **Bounded**: at most 8 target ids per call (extra ids are **rejected**
  with 400, not clamped); ring radius above 64 is **clamped to 64** and the
  answer reports `"radius_clamped": true` (larger radii are the caller's
  escalation loop over `shellSequence`: when the start radius is below
  512 the ladder yields at most 6 shells (32, 64, 128, 256, 512 and the
  supplied radius if it is not on the ladder — 512 ceiling); when the start
  radius is already ≥ 512 the single shell is that radius clamped to 1024,
  so start 1024 yields 1024 alone, one call). The response body is at most **16,384 bytes**, the same
  number as the dashboard's payload bound but enforced here by the route's
  own serializer with a hard **8-target limit per call**: 8 × 1,587 B worst
  hit + coarse + envelope < 16,384 B (measured coarse+fine is 384 B median,
  1,587 B worst single hit). A body over the bound is cut to the first
  8 targets and the response says `"truncated": true`; the client passes
  ≤ 8 targets, so this never fires in normal use.
- **Latency — the existing api-http contract, not a slice**: the query runs
  inside `server.execute()` on the main thread and the handler blocks with
  `CompletableFuture.join()` under the shared configured timeout, like every
  other world-state observation (`api-http` Thread Safety, Timeouts). When
  that bound expires the client gets the documented **503 error body** —
  never a 200 `partial` — and the caller (the behaviour) treats it as "query
  unavailable" and falls back to the existing scan (§8). No inline 5 ms slice
  and no resume protocol: the ring work is small (the measured coarse pack is
  a few hundred bytes) and is completed within one server-thread task like
  the other observation handlers.
- **Payload for a renderer (later)**: `?cells=1` adds the RLE of the
  coarse-hit cells; same bound; not consumed by this change.
- **Spec naming**: the 16,384-byte bound is stated in the bot-behaviors
  delta and enforced by this route's own serializer (8 targets, 16,384 B,
  503 on expiry); it is independent of the dashboard's payload bound.
- **Contract with api-http**: the route is one more **observation** endpoint
  (reads world state) that obeys the live Thread Safety and Timeouts
  requirements unchanged (server-thread task, bounded join, 503 on expiry).
  No api-http requirement is modified by this change, so the change carries
  no api-http delta. The Mod API Endpoint Categories table in
  `openspec/specs/api-http/spec.md` is updated in the code change that adds
  the route (as an api-http delta at that time), not by this spec-only
  change.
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
  per-chunk masks are 48 cubes × 12–41 B zlib per target id for `coarse8`
  (3,072 B plain upper bound), the optional `coarse4` 3,072 B plain, the
  fine layer transient. Only the cubes inside loaded, queried chunks exist.
- **Radius > 64** is clamped per call and covered by the caller's shell
  escalation, so the query's answer is still the 64-ring unit.

## 11. Alternatives considered

- **Full-cube RLE per query** (design C): works, 10 KB median per cube, 50×
  the coarse-to-fine bytes, and the worst 64³ cube (37,947 B) does not fit
  the 16 KB bound.
- **Extend the 2.5-D `terrain_blocks`** (design A): surface-only, cannot
  answer below the surface; it stays the surface scan.
- **LLM-side summary** (rejected by the owner): no summary in the prompt;
  the consumer is bot code, not the planner.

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

**Per chunk, built lazily the first time the query box covers part of it:**
(a 64³ query cube spans 4×4 chunks horizontally; a chunk contributes the
part of those cubes that falls inside it)

A chunk is 16×16×384 = 98,304 positions = 12 sections of 16³. The coarse
layers are per **8³ cube**, not per chunk — a cube holds 512 fine 8³ cells,
one bit each, and a chunk holds 48 such cubes (2×2×24) for the full column,
of which only the cubes the query box covers are ever built. One 8³ cube is
one 512-bit mask (64 B plain, 12–41 B zlib — the measured range); the
optional `coarse4` cube is one 64-bit mask (8 B plain).

| layer | resolution | cube | mask per cube per target id | bytes per **cube** | bytes per chunk (all 12 sections), per target id |
|---|---|---|---|---|---|
| `coarse8` | k=8: a 64³ query cube is 8×8×8 coarse cells | 64³ query cube (= 512 fine 8³ cells) | 512 bits | 64 B plain, **12–41 B zlib** | per 64³ query cube; a chunk holds 48 of its own 8³ cubes (full column) |
| `coarse4` (optional) | k=4: a 64³ query cube is 16×16×16 coarse cells | 64³ query cube | 4,096 bits | 512 B plain | per 64³ query cube |
| `rle` | 1×1×1 | on demand | — | ~10 KB median, worst 37,947 B per 64³ cube | not stored per chunk |

The **64³ query cube** the measurements use is 8×8×8 = 512 fine 8³ cells,
i.e. one k=8 bitmap of 512 bits = **64 B plain** (zlib 12–41 B for a hit,
12 B absent) — §5 step 1. A 64³ query cube therefore comes from 8×8 = 64
chunk-column pieces (one per chunk row and column of the cube) at the cube's
y-band; the 48-per-chunk figure above is the whole chunk column.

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

The cubes a bot's search extent covers: the square of half-side `R` around
the origin, where `R` is the caller's radius (1..1024, clamped to 1024 with
`radius_clamped: true`), resolved into the shells of `shellSequence` (32, 64,
128, 256, 512, and the supplied radius if it is not on the ladder; a start
radius at or above 512 is that radius alone). **One call answers the whole
extent** — every shell of it, not the first 64 block square. No world-wide
index is built; a chunk is built once and kept while loaded (bounded LRU,
§2).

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

1. **Coarse cubes, k=8.** For each target id the coarse cube of 64³ blocks
   around the origin is the occupancy of its 8³ = 512 coarse cells (one bit
   each, zlib) — **12–41 B** measured for a hit cube (median 37 B pooled), a
   flat **12 B** for a cube without the target (all 8 sampled cubes). The
   index is the set of such 64³ cubes that tile the query box; a larger box
   adds cubes, it is never a different kind of answer.
2. **Per shell nearest hit.** For each shell `s` of `shellSequence` up to
   the radius (32, 64, 128, 256, 512 — the square ring of half-side `s`),
   the coarse cubes in that ring are read and the nearest coarse hit per
   target is taken in distance order; ties by lower x, then y, then z
   (deterministic, same as `search_sizes`). The shell's answer is the
   nearest hit inside it (or `none` in the loaded cells), its distance, its
   `bytes`, `ms` and `unloaded` cube count.
3. **Fine read of the hit cells only.** For each target, the coarse cells
   in each shell that are set are read at 8×8×8 block resolution from the
   live block states; RLE is encoded only for the wire answer when the
   caller asks for the cell payload (e.g. a renderer). The search answer is
   the hit position list.
4. **Answer.** Per target: per shell the nearest hit `(x, y, z, dist)` or
   `none`, with the shell's unloaded cube count (so `none` means "none in
   the loaded cells of the shell, N unloaded"); and the overall nearest (the
   first shell that holds one, since shells are nested rings); the bytes of
   the coarse cubes and of the cells read; the milliseconds taken.
5. **Escalation** (caller side): a caller wanting one shell sends that
   radius (a one-shell extent). A caller walking the ladder
   (`WideSearchBehavior`) sends its current radius and gets every shell
   up to it — the answer is the same whether asked once (one call for the
   whole extent) or shell by shell, because the coarse cubes of inner
   shells are the same cubes.

**Budgets (full extent, 4 targets, all 6 shells — closed form from the
measured per-cube means; confirmed on test in task 2.8 before code sign-off).**

| shell (half-side `s`) | 64³ cubes covering the box (⌈2s/64⌉²) | ring cubes (box minus inner box) | plain zlib masks, 4 targets, 12–41 B per hit cube / 12 B absent (measured) |
|---|---:|---:|---:|
| 32 | 1 | 1 | 4 × 41 = 164 B (≤) |
| 64 | 1 | — | 4 × 41 = 164 B (≤) |
| 128 | 8 | 7 | 32 × 41 = 1.3 KB (≤) |
| 256 | 64 | 56 | 256 × 41 = 10.5 KB (≤) |
| 512 | 512 | 448 | 512 × 4 × 41 = **84 KB worst case** (12 KB if no cube is a hit for any of the 4 ids) |
| **whole box 512** | **512 cubes** (the shells are nested; nothing is counted twice) | | **≤ 84 KB zlib worst case** |

- A cube that holds the target for none of the 4 ids is 4 × 12 = 48 B (12 B per id); a hit cube is up to 4 × 41 = 164 B. The measured region files had at most 1 hit cube per 64³ cube (11 hit cubes over 8 × 24 = 192, median 37 B), so 12–84 KB is the honest range for radius 512 with 4 targets; radius ≤ 256 is ≤ 10.5 KB.
- **Build memory**: ≤ 64 MB transient for the 512 coarse cubes + fine
  hit cells at radius 512 (cubes are built, serialized, and released shell
  by shell; the LRU keeps the serialized masks only).
- **Time**: ≤ 50 ms per call on the server thread (coarse mask read over
  the extent + fine read of the hit cells), **400 ms hard cap** mapped to
  the api-http 503. A build (first query of new chunks) is budgeted inside
  the same slice (per-shell build ≤ 10 ms); a slow build resumes on the
  next call via the persisted mask file, never blocking the server thread
  past the cap.
- The per-shell answer is what makes the budget honest: the 512 shell is
  covered in the same call, its bytes and ms are reported next to the
  cheap shells, and the 16,384-byte bound applies to the compact JSON
  answer (positions, distances, counters) — not to the mask map, which is
  its own opt-in resource (§6).

## 6. Wire format and the HTTP API

A new **synchronous** route on the mod HTTP API (the `HttpApiServer` that
already serves the agent; `api.world_query`):

```
POST /api/world_query
{"targets": ["minecraft:oak_log"], "origin": {"x": 0, "y": 64, "z": 0},
 "radius": 512, "dimension": "minecraft:overworld"}
→ 200 {"targets": {"minecraft:oak_log": {"nearest": {"x": 3, "y": 64, "z": 11,
             "dist": 11.4, "shell": 64}, "hits": 3,
             "shells": [
               {"radius": 32,  "nearest": null, "hits": 0, "unloaded": 0, "bytes": 64,    "ms": 1},
               {"radius": 64,  "nearest": {"x": 3, "y": 64, "z": 11, "dist": 11.4}, "hits": 3, "unloaded": 0, "bytes": 419, "ms": 2},
               {"radius": 128, "nearest": {...}, "hits": 3, "unloaded": 0, "bytes": 12100, "ms": 9},
               {"radius": 256, "nearest": {...}, "hits": 3, "unloaded": 0, "bytes": 94000, "ms": 30},
               {"radius": 512, "nearest": {...}, "hits": 3, "unloaded": 12, "bytes": 84000, "ms": 50}]}},
        "bytes": {"plain": 108000}, "ms": 50, "radius_clamped": false}
```

- **Bounded**: at most 8 target ids per call (extra ids are **rejected**
  with 400, not clamped); radius above 1024 is **clamped to 1024** and the
  answer reports `"radius_clamped": true`. The extent: when the start radius
  is below 512 the ladder yields at most 6 shells (32, 64, 128, 256, 512
  and the supplied radius if it is not on the ladder — 512 ceiling); when
  the start radius is already ≥ 512 the single shell is that radius clamped
  to 1024, so start 1024 yields 1024 alone. The **compact JSON answer** is
  at most **16,384 bytes**, enforced by the route's own serializer with a
  hard **8-target limit per call**: 8 targets × 5 shells × ~120 B per shell
  record < 16,384 B. The **mask map** is not in this body: the per-cube masks
  live in the cache file (`/api/world_query/index`, §2) and the route only
  reports their bytes; a box whose mask map would exceed the route's
  response cap is re-zipped as a single-entry blob and, over the cap,
  reduced to the next coarser level with `"truncated": true`.
- **Latency — the existing api-http contract, not a slice**: the query runs
  inside `server.execute()` on the main thread and the handler blocks with
  `CompletableFuture.join()` under the shared configured timeout, like every
  other world-state observation (`api-http` Thread Safety, Timeouts). When
  that bound expires the client gets the documented **503 error body** —
  never a 200 `partial` — and the caller (the behaviour) treats it as "query
  unavailable" and falls back to the existing scan (§8). No inline 5 ms slice
  and no resume protocol: the whole extent is answered within one
  server-thread task inside the 50 ms budget (400 ms hard cap, §5), like the
  other observation handlers.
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

## 7. Callers: `MineBehavior` first, then `WideSearchBehavior`

**The consumer that actually runs is `MineBehavior`.** The 12-17 trials on
`eval-b24817a` (craft_pickaxe ×5, mine_iron ×3, o1 ×2) contain **0
`WIDE_SEARCH`** plans: the `MINE` directive (for example
`{"kind": "MINE", "target": "minecraft:stone", "count": "3"}`, then
`craft_pickaxe`) did the searching through `MineBehavior`'s budgeted
`BlockScanCursor` shell scan (`SEARCH_RADII`). So the query is wired into
`MineBehavior`'s block search first:

- `MineBehavior` asks `api.world_query` **first** for its current
  `SEARCH_RADII` radius (one call, the whole extent up to that radius) and
  uses the nearest hit position it returns (and on `nearest: null` escalates
  its radius as today); when the query is unavailable (older mod, error,
  timeout — including the 503) or returns nothing where the existing scan
  would find more, it runs its existing budgeted, resumable
  `BlockScanCursor` scan unchanged as the **fallback**. The search stays
  budgeted and resumable either way.
- `WideSearchBehavior` keeps its shells, its `fuzzyMatch` target resolution
  and its travel/progress semantics; its `SCAN` phase calls
  `api.world_query` per shell instead of the cell round-robin. On a hit it
  paths to the block position exactly as today; on `none` with `unloaded =
  0` it escalates; on `none` with unloaded cells it reports "no target found
  in N loaded cells (M unloaded)". Entity targets and the player-sentry
  locate stay on their current code path. The `2048` reads/tick scan loop is
  removed from the block path (the query replaces it).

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
| agent: `api.world_query` client + `MineBehavior` caller (first) + `WideSearchBehavior` + fallback | Python, tests | 1 |
| extent budgets (128/256/512) measured on test + tuned before code sign-off | Java, measurement | 0.5 |
| review rounds (spec + code) | | 1 |
| **total** | | **~6.5 days** |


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
- **The 512 shell is the expensive one** (≤ 84 KB of coarse masks at 4
  targets worst case, ~50 ms at the cube means): the answer reports its bytes and ms
  next to the cheap shells, the budgets in §5 are per extent so the cost
  cannot hide, and the measurement task 2.8 confirms them on test at 128,
  256 and 512 before the code change is called done. A slow first build
  resumes on the next call via the persisted mask file instead of blocking
  the server thread past the 400 ms cap.

## 11. Alternatives considered

- **Full-cube RLE per query** (design C): works, 10 KB median per cube, 50×
  the coarse-to-fine bytes, and the worst 64³ cube (37,947 B) does not fit
  the 16 KB answer bound.
- **Extend the 2.5-D `terrain_blocks`** (design A): surface-only, cannot
  answer below the surface; it stays the surface scan.
- **LLM-side summary** (rejected by the owner): no summary in the prompt;
  the consumer is bot code, not the planner.

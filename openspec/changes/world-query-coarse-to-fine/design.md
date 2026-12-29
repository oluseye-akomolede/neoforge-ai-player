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
layer is per **64³ query cube**, not per chunk — a 64³ cube holds 8×8×8 =
512 coarse cells (an 8³ block cell is one coarse cell), one bit each, so the
`coarse8` mask of one 64³ cube is 512 bits (64 B plain, 12–41 B zlib — the
measured range); the optional `coarse4` mask is 16³ = 4,096 bits (512 B
plain). A 64³ cube spans 4×4 chunk columns (2² per axis) so a chunk
contributes 4×4 = 16 of its 16³ sections to each of the 6 cubes of the y-band
it touches (384/64 = 6); a chunk column (12 sections) holds 16³ blocks and
is built only where the query box covers it.

| layer | resolution | cube | mask per cube per target id | bytes per **cube** | bytes per chunk (all 12 sections), per target id |
|---|---|---|---|---|---|
| `coarse8` | k=8: a 64³ query cube is 8×8×8 coarse cells (8³ blocks each) | 64³ query cube | 512 bits | 64 B plain, **12–41 B zlib** | per 64³ query cube = 64 chunk sections (4×4 columns × 4 sections, see below) |
| `coarse4` (optional) | k=4: a 64³ query cube is 16×16×16 coarse cells | 64³ query cube | 4,096 bits | 512 B plain | per 64³ query cube |
| `rle` | 1×1×1 | on demand | — | ~10 KB median, worst 37,947 B per 64³ cube | not stored per chunk |

The **64³ query cube** the measurements use is 8×8×8 = 512 coarse cells,
i.e. one k=8 bitmap of 512 bits = **64 B plain** (zlib 12–41 B for a hit,
12 B absent) — §5 step 1. It is a 64×64×64 block volume = 262,144 positions =
4×4 chunk columns × 4 16-tall sections (64 sections of 16³ = 65,536 per
section); the chunk column of 12 sections is 16×16×384 blocks.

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
`radius_clamped: true`), resolved into the shells of `shellSequence` (the
ladder 32, 64, 128, 256, 512 and the supplied radius when it is not on the
ladder; a start radius at or above 512 walks the ladder up from 32, e.g. 512
→ 32, 64, 128, 256, 512, 1024 → 32, 64, 128, 256, 512, 1024). **One call answers the whole
extent** — every shell of it, not the first 64 block square. No world-wide
index is built; a chunk is built once and kept while loaded (bounded FIFO,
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
   is the occupancy of its 8³ = 512 coarse cells (one bit each, zlib) —
   **12–41 B** measured for a hit cube (median 37 B pooled), a flat **12 B**
   for a cube without the target (all 8 sampled cubes). The index is the set
   of such 64³ cubes that tile the query box; a larger box adds cubes, it is
   never a different kind of answer.
2. **Per shell nearest hit.** For each shell `s` of `shellSequence` up to
   the radius (32, 64, 128, 256, 512 — the square ring of half-side `s`,
   full height, as the existing scan searches XZ columns), the coarse cubes
   in that ring are read and the nearest coarse hit per target is taken in
   distance order; ties by lower x, then lower z, then lower y (deterministic;
   the harness `nearest_hit` keeps the first in `(dx, dz, dy)` order, which is
   that same key). The shell's answer is the nearest hit inside it (or
   `none` in the loaded cubes), its distance, its `bytes`, `ms` and
   `unloaded` (the count of cubes of the shell that lie in unloaded chunks,
   the same unit everywhere: `shells[].unloaded` and `ring.unloaded`). A
   cube is either loaded (all 16×16 chunk columns of it are loaded), unloaded
   (none), or **mixed**; a mixed cube is read from its loaded chunks and
   counted as `unloaded: 1` (it cannot prove absence), and the answer says
   so with `unloaded_mixed` when it is above 0.
3. **Fine read of the hit cells only.** For each target, the coarse cells
   in each shell that are set are read at 8×8×8 block resolution from the
   live block states; RLE is encoded only for the wire answer when the
   caller asks for the cell payload (e.g. a renderer). The search answer is
   the hit position list.
4. **Answer.** Per target: per shell the nearest hit `(x, y, z, dist)` or
   `none`, with the shell's `unloaded` cube count (so `none` means "none in
   the loaded cubes of the shell, N unloaded"); the overall nearest (the
   first shell that holds one, since shells are nested rings); the bytes of
   the coarse cubes and of the cells read; the milliseconds taken.
5. **Escalation** (caller side): a caller wanting one shell sends that
   radius (a one-shell extent). A caller walking the ladder
   (`WideSearchBehavior`) sends its current radius and gets every shell
   up to it — the answer is the same whether asked once (one call for the
   whole extent) or shell by shell, because the coarse cubes of inner
   shells are the same cubes.

**Budgets (full extent, 4 targets, all shells — closed form, one formula
and one set of counts; confirmed on test in task 2.8 before code sign-off).**

The box of half-side `s` is `2s+1` blocks wide in X and Z (a square, as
`cellsFor` lays it out) and the full world height (384 blocks = 6 cubes of
64). The number of 64³ cubes per side is `n(s) = ceil((2s+1)/64)` and the
box holds `n(s)² × 6` cubes: **32 → 2²×6 = 24, 64 → 3²×6 = 54, 128 → 5²×6 =
150, 256 → 9²×6 = 486, 512 → 17²×6 = 1,734**. The shells are nested: the
120-plane and the 512 box are the same formula, and a cube counted for the
inner box is not counted again.

| shell half-side `s` | box cubes `n(s)²×6` | ring cubes (box minus inner box) | coarse masks, 4 targets, all-hit ring ≤ 4×41 B/cube | all-absent ring ≤ 4×12 B/cube | plain (uncompressed bitset) ≤ 4×64 B/cube |
|---|---:|---:|---:|---:|---:|
| 32 | 2²×6 = 24 | 24 | ≤ 3,936 B (3.8 KB) | ≤ 1,152 B (1.1 KB) | ≤ 6.1 KB |
| 64 | 3²×6 = 54 | 30 | ≤ 4,920 B (4.8 KB) | ≤ 1,440 B (1.4 KB) | ≤ 7.7 KB |
| 128 | 5²×6 = 150 | 96 | ≤ 15,744 B (15.4 KB) | ≤ 4,608 B (4.5 KB) | ≤ 24.6 KB |
| 256 | 9²×6 = 486 | 336 | ≤ 55,104 B (53.8 KB) | ≤ 16,128 B (15.8 KB) | ≤ 86.0 KB |
| 512 | 17²×6 = 1,734 | 1,248 | ≤ 204,672 B (199.9 KB) | ≤ 59,904 B (58.5 KB) | ≤ 319.5 KB |
| **whole box 512** | **1,734 cubes** (nested; counted once) | | **≤ 278.0 KB zlib worst case** (every cube a hit for all 4 ids) | **≤ 83,232 B (81.3 KiB)** (no hit for any id: 4×12×1,734) | **≤ 433.5 KB plain** |

- A cube that holds the target for none of the 4 ids is 4 × 12 = 48 B (12 B
  per id); a hit cube is up to 4 × 41 = 164 B. The measured region files had
  11 of the 192 measured 64³ cubes held a hit cube (≈ 5.7 %, median
  hit 37 B, so the all-hit 278 KB case is the worst case, not the typical one), so **81.3 KiB (all absent) to 278.0 KB (all hit) at radius 512 with 4
  targets** is the honest range (the 512 ring alone: 58.5 KB all absent,
  199.9 KB all hit); radius ≤ 256 is ≤ 86 KB plain / 54 KB zlib
  all-hit; radius 64 is ≤ 5 KB all-hit. The 32 shell and the 512 shell in
  *one* call cost the whole box (1,734 cubes), not 512 cubes: an earlier
  budget row of this design (1/1/8/64/512 cubes, 84 KB, 64 MB) was wrong,
  since it counted a 64³ box as one cube per shell and a 512 box as 8 cubes
  per side.
- **Build memory**: the masks themselves are small — 1,734 cubes × 4
  targets × 64 B plain = **0.44 MB** — the transient cost is the chunk data
  the build reads: one chunk's 24 palette-index sections = 24 × 4,096 B =
  98,304 B (0.1 MB); a 512 box touches 65 × 65 = 4,225 chunk columns but
  the build holds **one chunk at a time** (build, serialize masks, release),
  so the transient ceiling is 8 chunks' sections (≈ 0.8 MB) plus the
  serialized masks (≤ 0.44 MB) + the LRU — **the 64 MB ceiling is not
  needed; state it as ≤ 4 MB transient and drop 64 MB**.
- **Time**: a full 512 build is not a per-call cost. Reading one 64³ cube is
  262,144 block positions = 64 sections of 16³; at a Java array-scan rate of
  ~10⁸ positions/s that is ~2.6 ms per cube, and 1,734 cubes would be ~4.5 s
  if built in one go (the harness's pure-Python RLE of one 64³ cube took
  39.6–672.7 ms, median 58.8 ms — 0.4–6.6 M positions/s — so the mod build
  must not be modelled on the harness). Therefore: **the coarse build is
  never on the call path**. It is done as a bounded background task on the
  first query of a region (≤ 2 ms of build work per server tick, i.e. about
  one section), and a call answers from the cubes already built
  (`built: true/false` per shell; a shell not yet built answers `pending:
  true` instead of a false `none`). The first query of a 512 box is
  therefore answered over the built shells and the remainder as pending;
  the caller (MineBehavior) waits for the next tick's answer, and the
  existing `BlockScanCursor` remains the fallback the whole time. **Per-call
  time budget: the walk runs off the server thread (§12b); the server thread
  pays only the fine-read slice ≤ the shared per-tick query budget (2 ms)**.
  The built coarse masks are read from the published snapshot by the walk
  (a 512 start: 1,734 × ≤ 164 B = ≤ 278 KB of already-serialized bytes; the
  read itself is a copy). The route's handler await is the api-http single
  configured timeout value (no per-route literal). A walk that also needs
  fine reads pays for them out of the shared ≤ 2 ms/tick fine-read budget
  (§12b), so a route walk whose fine reads do not all drain within the
  configured await answers 503 `in_progress` at that await — never a partial
  200 — and the caller falls back to its scan; the budget (not the await) never
  ends the walk. A larger extent (768: 3,750 cubes, 1024: 6,534 cubes) reads
  the same way; the 512 box is 1,734 cubes, so 768 is 2.2× and
  1024 is 3.8× its cube count: 3,750 × 164 B = ≤ 615 KB and 6,534 × 164 B =
  ≤ 1.07 MB of masks at 4 targets. Those are arithmetic, not measurements:
  task 2.8 is extended to measure 768 and 1024 too (read time and bytes,
  worst hit, all hit, all absent). Task 2.8 measures the build rate on test
  and the read time at 64/128/256/512 and 768/1024 and records both; the
  numbers above are the arithmetic the ceilings are derived from, not a
  measurement.
- The per-shell answer is what makes the budget honest: the 512 shell is
  covered in the same call (once built), its bytes and ms are reported next
  to the cheap shells, and the 16,384-byte bound applies to the compact JSON
  answer (positions, distances, counters) — not to the mask map, which is
  its own opt-in resource (§6).

## 6. Wire format and the HTTP API

A new route on the mod HTTP API (the `HttpApiServer` that already serves
the agent; `api.world_query`); the handler answers from the walk's result
future, awaited on the HTTP handler thread (§12b), not a server-thread
join:

```
POST /api/world_query
{"targets": ["minecraft:oak_log"], "origin": {"x": 0, "y": 64, "z": 0},
 "radius": 512, "dimension": "minecraft:overworld"}
→ 200 {"targets": {"minecraft:oak_log": {"nearest": {"x": 3, "y": 64, "z": 11,
             "dist": 11.4, "shell": 64}, "hits": 3,
             "shells": [
               {"radius": 32,  "nearest": null, "hits": 0, "unloaded": 0, "bytes": 64,    "ms": 1},
               {"radius": 64,  "nearest": {"x": 3, "y": 64, "z": 11, "dist": 11.4}, "hits": 3, "unloaded": 0, "bytes": 419, "ms": 2},
               {"radius": 128, "nearest": {...}, "hits": 3, "unloaded": 0, "bytes": 15400, "ms": 9},
               {"radius": 256, "nearest": {...}, "hits": 3, "unloaded": 0, "bytes": 53800, "ms": 30},
               {"radius": 512, "nearest": {...}, "hits": 3, "unloaded": 12, "bytes": 199900, "ms": 50, "built": true}]},
             "built": true}},
        "bytes": {"plain": 278000}, "ms": 50, "radius_clamped": false}
```

- **Bounded**: at most 8 target ids per call (extra ids are **rejected**
  with 400, not clamped); radius above 1024 is **clamped to 1024** and the
  answer reports `"radius_clamped": true`. The extent (R = the supplied
  radius clamped to 1..1024): the shell set is `{32, 64, 128, 256, 512}`
  with `s ≤ R`, plus `R` itself when R is not one of those five and
  `R ≤ 1024` (R < 32 → R alone; e.g. 768 and 896 are not ladder radii, so
  768 yields 32, 64, 128, 256, 512, 768 and 896 yields the same with 896;
  start 512 yields 32, 64, 128, 256, 512; start 1024 yields 32, 64, 128,
  256, 512, 1024). The six-shell maximum is a consequence: five ladder
  radii plus at most one off-ladder R. A large starting radius therefore
  never misses a target a smaller radius would find (a hit in the 32 box is
  found at shell 32). The **compact JSON answer** is
  at most **16,384 bytes**, enforced by the route's own serializer with a
  hard **8-target limit per call**: even 8 targets × 6 shells (the maximum
  ladder length, when the supplied radius is off the ladder) × ~120 B per
  shell record ≈ 5.8 KB < 16,384 B. The **mask map** is not in this body: the per-cube masks
  live in the cache file (`/api/world_query/index`, §2) and the route only
  reports their bytes; a box whose mask map would exceed the route's
  response cap is re-zipped as a single-entry blob, and a blob still over
  the cap is refused with HTTP 413 (there is no coarser layer to drop to:
  k=8 is the coarse level; the caller narrows the box or asks fewer
  targets).
- **Latency — the existing api-http contract, not a slice**: the route's
  `server.execute()` task only issues the walk (one server-thread step, then
  returns); the HTTP handler thread awaits the walk's future bounded by the
  api-http single configured timeout value (`api-http` Thread Safety,
  Timeouts; §12b). When that bound expires the client gets the documented
  **503 error body** (`"reason": "cut_off" | "in_progress"`) — never a 200
  `partial` — and the caller (the behaviour) treats it as "query
  unavailable" and falls back to the existing scan (§8). A walk that needs
  more fine-read budget than fits in the await (shared ≤ 2 ms/tick) answers
  503 `in_progress` at that await and the caller falls back (this is not a
  latency claim for the 512 extent's fine layer). No inline 5 ms slice and
  no resume protocol; no wait on the server thread.
- **Payload for a renderer (later)**: `?cells=1` adds the RLE of the
  coarse-hit cells; same bound; not consumed by this change.
- **Spec naming**: the 16,384-byte bound is stated in the bot-behaviors
  delta and enforced by this route's own serializer (8 targets, 16,384 B,
  503 on expiry); it is independent of the dashboard's payload bound.
- **Contract with api-http**: the route is one more **observation** endpoint
  (reads world state). Its `server.execute()` wrap issues the walk, and the
  handler thread awaits the walk's future (not a join on the server thread)
  under the single configured api-http timeout value; expiry is the
  documented 503. The api-http delta (`specs/api-http/spec.md`) carries a
  MODIFIED **Thread Safety** requirement whose opening paragraph, with its
  new scenario "World query issues its walk and awaits the walk future",
  carves `/api/world_query` out of the `server.execute()` +
  `CompletableFuture.join()` clause: the wrap issues the walk, the handler
  awaits the walk's future. The live `join()` clause and its scenario are
  restated in that MODIFIED block with the exclusion, so after archive the
  two requirements do not disagree about `/api/world_query`. The Mod API
  Endpoint Categories table in `openspec/specs/api-http/spec.md` is updated
  in the code change that adds the route, not by this spec-only change.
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

## 9b. Unloaded columns: ghost load (1.21.1 API)

The query and the build never load, tick or generate a chunk. A loaded chunk is
read live (call: `hasChunk` then `getBlockState`; build: `getChunkNow` at
`ChunkSource.getChunkNow`). An unloaded column is read off the server thread
from its saved data on the real 1.21.1 API:

- Region read: `ServerLevel.getChunkSource().chunkMap` is a public field
  (`ServerChunkCache.java:55`) and `ChunkMap extends ChunkStorage`
  (`ChunkMap.java:101`); `ChunkStorage.read(ChunkPos)` is public
  (`ChunkStorage.java:105`) and returns `CompletableFuture<Optional<CompoundTag>>`
  from `IOWorker.loadAsync` (`IOWorker.java:137`), which runs
  `RegionFileStorage.read` (`RegionFileStorage.java:53`) on the `IOWorker`
  mailbox (`Util.ioPool()`, `IOWorker.java:42`). No chunk is loaded. A present
  `pendingWrites` entry is returned first (`IOWorker.java:140`), so a not-yet-
  flushed chunk still reads. `Optional.empty()` means no saved data (never
  generated): nothing is in it to find, so the column is finished-and-empty
  (settled, not pending), counted per shell in `never_generated`, and nothing
  is created for it (lead design call, 17:54Z row 2fa5c9db).
- Parse: only the section `block_states` NBT is needed. `ChunkSerializer.read`
  is public (`ChunkSerializer.java:85`) but does far more (light engine,
  POI check, events, entities, heightmaps) and must run where the light engine
  and chunk source expect the server thread; the ghost read parses only the
  `sections` list's `Y` byte and `block_states` compound through the same
  `PalettedContainer.codecRW` codec (`ChunkSerializer.java:70-71`), on the
  worker, and builds the mask from the resulting paletted container (a
  `BlockState` per palette entry, one label per slot — never per block). The
  `RegionStorageInfo` for parsing (`new RegionStorageInfo(level.getServer()
  ... )`) is `(levelStorageAccess.getLevelId(), dimension, "chunk")`
  (`ChunkMap.java:173`); the per-level id is the level's storage name
  (`ChunkMap.getStorageName()` / `level.getServer()...`).
- Staleness: an unloaded column's disk copy can be older than its last live
  state. A hit in an unloaded column IS reported from its saved data without
  loading the chunk (loading is what lagged the server), and the answer marks
  it `"source": "saved"` (the hit may be stale); a column that is loaded is
  read live and its hit carries no `source` field. The caller handles
  staleness when it arrives (a block that is gone means a normal re-search),
  not the query. The chunk is discarded after the cube is built.

## 10. Risks

- **Chunk build cost** on first query of a new radius: 16×16×384 palette +
  states per chunk; budgeted and resumable, measured before deploy.
- **Dirty-hook coverage**: a block change not seen by the hook makes a coarse
  mask stale until the next re-verify (100 ticks) or an explicit dirty; the
  fine layer is always live, so the worst case is a missed coarse candidate,
  never a false hit. The re-verify stamp bounds the staleness.
- **The data is built in the server process** with the existing memory; the
  a 64³ query cube's `coarse8` mask is 12–41 B zlib per target id (12 B
  absent; 64 B plain), the optional `coarse4` mask 512 B plain; the fine
  layer is transient. Only the cubes inside loaded, queried chunks exist.
- **The 512 shell is the expensive one** — by the arithmetic of §5 the whole
  512 box is 1,734 cubes, ≤ 278 KB of zlib masks at 4 targets worst case
  (≤ 83,232 B / 81.3 KiB all absent, ≤ 433.5 KB plain), and its first build is done as a
  bounded background task (≤ 2 ms per tick), never on the call path; a call
  answers from the cubes already built (`pending` for shells not yet built).
  The answer reports bytes and ms per shell next to the cheap shells, so
  the cost cannot hide, and task 2.8 confirms build rate, read time and
  bytes on test at 128, 256 and 512 before the code change is called done.

## 11. The query walk off the server thread (lead design call 05:27Z) — SUPERSEDED by §12b

> **Superseded (run 6, 12-23 12:00Z):** the synchronous server-thread wait
> and the caller's-task fine-read pump described in this section — **including
> its Accounting, Cost / budget and Risks subsections below**, which restate
> the removed wait+pump (the 400 ms route wait and 50 ms direct bound on the
> server thread) — were rejected by run 6's measurement. The live contract is
> §12b: the server thread never waits on a query; fine reads are small tasks
> under a shared per-tick budget. The parts of this section still in force
> (the coarse-mask snapshot, the worker-side walk) are restated in §12b.

On test (lead row `qitem-20261223052754-298e3e890a68ea04`, 2026-12-23 05:27Z)
the measured tick accounting at `888d987` showed the build part within budget
but **the query walk was 93 % of the mod's server-thread time** (`query_ms`
dominates `max_ms`). The walk (`WorldQueryService.queryStore` →
`runBounded(store, fine, ...)`) runs on the server thread — the route's
`server.execute` and the behaviour call are both tick thread. The build was
moved off the tick hook years of design earlier (the stepper, ≤ 2 ms/tick);
the **walk** was left synchronous. This section moves it off the server
thread.

### What "the walk" is

`CoarseQuery.run` walks the coarse cubes of the box in the ladder, reads the
coarse masks for each candidate, and for hit cells calls the `FineMatch`
(`matchedFine(level, targets)` — `level.hasChunk` + `level.getBlockState`).
Two kinds of work are in it:

1. **The coarse walk**: for each candidate cube, the `CubeProvider` call
   (`store.cube(cx, cy, cz, targets)` → `CoarseCube`) and the `pending`
   predicate (`store.pending(cx, cy, cz, shellRadius)`), then the mask read
   over the immutable `CoarseCube`.
2. **Fine reads** (`FineMatch`): reads a live `ServerLevel` block state
   (`hasChunk`, `getBlockState`) for each candidate cell's block positions
   (`ShellGeometry.inBlockRing`, `nearestInCellMatched`). **Minecraft 1.21.1's
   `ServerLevel` is not thread-safe** for block-state reads away from the
   tick thread; that is the one thing here that must stay on the server
   thread.

### What the store does today (why the walk cannot simply move)

`store.cube(..)` (`WorldQueryStore.java:222-267`) is **not a snapshot read**:
it mutates the store — `queue(k, targets)` (`:227`, `:235`, `:254`, `:258`;
`queued.put` + `publish()` at `:281-289`), sets `e.dirty = false;
e.rebuildPending = true` (`:233-234`), reads `inProgressKey` (`:224`).
`store.pending(cx, cy, cz, shellRadius)` (`:269-279`) reads the live `built` /
`queued` `LinkedHashMap`s (`:99-100`) and `inProgressKey`, unsynchronised.
The only off-thread-safe view today is the `volatile Snapshot` record
(`:356-365`, three counters), which `GET /api/world_query/index` reads
(`WorldQueryService.java:1330-1334`); it holds no masks. So running the
existing `store.cube`/`store.pending` on a worker would put a concurrent
`queued.put` / map read against the tick thread's `tickBuild` iteration and
reintroduce the `ConcurrentModificationException` the `94396a8` snapshot
fixed.

### The design decision

Three parts, each stated as a requirement on the code:

1. **The worker reads a published, immutable mask snapshot — never the live
   store.** The store gets a **coarse-mask snapshot**: an immutable map (one
   published `volatile` reference, replaced on each build/publish, not the
   live `built`/`queued` maps) of `Key → CoarseCube` (the `CoarseCube` masks
   are immutable once built) plus the per-key pending flag, published with
   the same `publish()` that already maintains `Snapshot`. The walk's
   `CubeProvider` reads **only** that snapshot; a walk never calls the live
   `store.cube(...)`/`store.pending(...)` and **never mutates the store**.
   The **side effects** the walk needs — queueing a cube that is not built
   yet or is dirty/stale, and the `pending` answer — are **handed back to the
   server thread as requests** (the walk returns "queue these keys for
   targets T; these keys are pending"), which the server thread applies
   through the existing `store.cube(...)`/`pending(...)` in the caller's
   own server-thread turn (before or after the worker walk's reply). The
   worker therefore does pure reads of the immutable snapshot plus pure
   compute; every mutation of `WorldQueryStore` stays on the server thread.
2. **(Removed by §12b — fine reads are no longer pumped in the caller's
   server-thread task.)** Fine reads are posted as small server-thread tasks
   drained by the tick hook under one shared per-tick budget; see §12b.
3. **(Removed by §12b — the caller API is no longer a synchronous
   server-thread wait.)** The route's server task only issues the walk and
   returns; the HTTP handler thread awaits the walk's future under the single
   configured api-http timeout; the direct path returns at once and reads the
   answer on a later tick (pending → scan fallback); see §12b.

**Answer / cut-off semantics are unchanged, and the two 503s are
distinguished** (§12b). A walk the route's handler await ended with no fine
read pending (the worker still walking) is `"reason": "cut_off"`; a walk
still waiting on a queued fine-read task at the await's expiry is
`"reason": "in_progress"`; never a `nearest: null`. The direct path
has no timeout of its own: its walk stays in-progress while a fine read is
queued and the caller keeps using its scan fallback.

**No serialization is added.** Today each caller runs its own walk
(`queryStore` has no lock/singleton); the worker pool runs a walk per
caller (a bounded pool sized to the concurrent callers — the route is one
`server.execute` task at a time, the direct path is the tick thread), and a
call still starts its own walk. A walk is never started for a shell whose
cubes are still pending: the walk reads the pending flag from the snapshot
and the answer carries it.

### Accounting

**Superseded by §12b.** `query_ms` in the 5 s line is the server-thread time
spent on query work — the drained fine-read tasks (≤ the shared per-tick
budget; never the walk's wait). The walk's own wall time is `walk_ms`
(worker-side, **not** tick cost, outside the tick identity). The identity the
cost test pins (`WorldQueryCostTest.java:918`) is on the **sums across the
window's active events**: the sums of the phases (`drain + build + live +
query + other`) equal the sum of the active events' elapsed (`maxNs`) — not a
single line's `max_ms`.

### Cost / budget

**Superseded by §12b.**

- The tick no longer pays the walk: the 93 % of mod time measured on test is
  the walk's wall time; off-thread it overlaps ticks.
- Fine reads are a bounded number of block reads (the candidate cells only,
  as today) performed by the tick-hook's drained server-thread tasks under
  the one shared ≤ 2 ms/tick budget; the route's handler await is the
  api-http single configured timeout value; the direct path has no bound and
  falls back to its scan while pending.

### Risks

- **Stale coarse during a walk**: the walk reads the published immutable
  mask snapshot; a build that completes mid-walk is seen on the next
  **publish** (the snapshot is republished by the same `publish()` that
  maintains the `Snapshot` record; a walk reads the snapshot reference it
  took). Fine reads re-verify the loaded state before any hit is reported (as
  today).
- **Fine read lifetime**: a fine read the budget has not reached stays queued
  for the next tick; the walk stays in-progress, never ended by the budget
  (the route's timeout answers 503 `in_progress`; the direct path keeps its
  scan fallback).
- **Worker pool**: a very long walk occupies a worker; a new caller's walk
  runs on a pool worker or waits for one, and the route's handler-thread
  await still ends the wait — the server thread is never blocked.

## 12b. Run 6: the server thread never waits on a query (lead, 12-23 12:00Z)

Run 6 measured `c9b5427`: the server thread still waited up to 400 ms per
route search and up to 50 ms per direct call, because the walk's sync wait
and the fine-read pump ran on the caller's server-thread task.

### What changes

- **Route**: the `server.execute` task only **issues** the walk (one
  server-thread step; the walk runs on the worker pool) and returns; the
  **HTTP handler thread** awaits the walk's result future, bounded by the
  single configured api-http timeout value (no per-handler literal; §6's
  Timeouts contract). That await is handler-thread wall time; the server
  thread is never joined by it. The handler's answer is the completed
  future's value or, at the timeout, the documented 503 (`"reason":
  "cut_off" | "in_progress"`).
- **Fine reads hop to the server thread as small tasks under one shared
  per-tick budget** (the one mechanism): a walk needing
  `hasChunk`/`getBlockState` posts a small server-thread task (the read plus
  the resume of the worker with the answer). The tick hook drains those tasks
  in one shared budget (≤ 2 ms/tick across all queries), resumed on the next
  tick if not reached. A fine read the budget did not reach stays queued and
  the walk stays in-progress — the budget never ends a walk. What an
  in-progress walk answers is the caller's: the route's handler await expiring
  gives 503 `"reason": "in_progress"` (a walk the await ended with no fine
  read pending is `"cut_off"`); the direct path keeps its scan fallback. The
  tick's `query_ms` is that drained fine-read work only — never the walk. **A
  route walk that needs more fine-read budget than fits in the configured
  await (await ÷ 50 ms ticks of the shared ≤ 2 ms/tick) cannot answer 200:
  the await expires first and the route answers 503 `in_progress`, and the
  caller falls back to its scan.** The rule, stated once in outcome terms: a route
  walk answers 200 inside the configured await if and only if its fine-read
  work fits the await's budget slices (await ÷ 50 ms ticks of the shared
  ≤ 2 ms/tick budget). A walk that needs no fine read — its cubes are
  settled, its coarse scan yields no candidate cell to confirm (e.g. a
  never-generated box) — is the fit-with-zero-fine-reads member of that
  rule; the ordinary absent case does produce candidate cells and does its
  fine reads like any walk. A walk still waiting on queued fine-read tasks
  at the await expiry is `in_progress` (including one the per-tick budget
  has not reached yet); a returned 200 may carry `pending: true` for a shell
  whose cubes are not all built (the walk completed inside the await).
  Every walk that hits a coarse bit does its nearest-first fine reads
  (each budget slice is ≤ 2 ms per 50 ms tick), so a hit belongs to the rule
  like any walk; a walk whose fine reads do not fit is 503 `in_progress` at
  the await. The extent size (a 512 start: 1,734 cubes in the box, 3,750 at
  768, 6,534 at 1024) enters through the cube ledger and the fine-read count,
  not as a separate in-await guarantee.
- **Direct path (MineBehavior/WideSearchBehavior)**: the call issues the
  query and returns at once; the answer is read on a later tick (`pending`
  → the existing scan fallback). No in-tick wait and no timeout of its own:
  while its walk waits on a queued fine read the caller keeps falling back.
- **Absent / never-generated**: a shell whose built candidate cubes yield no
  hit answers `nearest: null` (none); a finished empty cube (columns marked
  never-generated by `markNeverGenerated`) does not hold the shell pending
  and is counted `never_generated`. There is no separate index; the answer
  comes from the walk over the published mask snapshot.
- **Drain/rebuild under the budget**: `requeueUnknownCubes` / a large
  rebuild (1,010 cubes, measured 2.2 s) runs in bounded slices per tick and
  resumes on later ticks, never to completion inside one tick.
- **Accounting**: `query_ms` counts only server-thread time spent on query
  work (the fine-read tasks) and the per-tick shared budget bounds it; the
  walk wall time stays `walk_ms`, outside the sums identity.

### Consequences

- A route call for a pending/unbuilt extent can no longer answer inside the
  tick's own turn; it answers when the walk arrives (the walk's result future
  completes), or 503 at the configured api-http timeout (`"reason":
  "cut_off"` when the worker was still walking with no fine read pending,
  `"in_progress"` when the walk was still waiting on a queued fine-read task);
  a route walk whose fine reads exceed what fits in the configured await
  answers 503 `in_progress` and the caller falls back to its scan.
- The direct path never blocks the tick; a caller that wanted a synchronous
  answer now gets `pending` on that tick and its fallback on the next.
- A probe proving the server thread does not block: call the route with a
  walk that sleeps longer than the tick, assert the server-thread task
  returns immediately and the submitted handler future is unresolved until
  the wake/cap.

## 12c. Run 7: the store's live maps have one owner thread (lead, 12-23 14:52Z)

**Symptom (run 7, `wq_measure5.py` on `dc2e790`)**: 349
`ConcurrentModificationException`s in `WorldQueryStore.publish` at the
`for (Entry e : built.entrySet())` loop. Each one aborts the rest of that
tick (before the builds/requeue slice), so no cube is ever built, no walk
ever answers (`nearest: null`, `pending: true`), and `query_ms`/`walk_ms`
stay 0. Server-thread query cost stayed 1-3 ms per request (the run-6
goal holds).

**Root cause**: `built` was an access-ordered `LinkedHashMap`
(`new LinkedHashMap<>(256, 0.75f, true)` at `dc2e790`), so `built.get(k)` is a
structural modification (`afterNodeAccess`). `markDirty` /
`markColumnDirty` do `built.get(k)`, and they are called from `onBlockChange`
/ `onChunkChange`, which are event listeners: `BlockEvent.BreakEvent` is
fired on the `region-engine-worker` thread (sigma-region-engine), and chunk
events can fire off the server thread too (c2me). Those `get`s race with the
server thread's `publish()` iterating `built.entrySet()` → CME. There is no
synchronisation in the store today.

**Fix (one owner thread)**: the store's live state — the `built` and
`queued` maps (both `LinkedHashMap` fields) and the `Entry` fields they
hold (`dirty`, `rebuildPending`, `staleUnknown`, `targets`, `builtTick`) —
is touched only by the server (tick) thread. `onBlockChange`/`onChunkChange`
no longer call the store from whatever thread the event arrives on: they
enqueue a dirty request into a thread-safe queue on the service, drained at
the start of `tickUnguarded` on the server thread before the drain/rebuild
and build slices. `onLevelUnload` also defers the store's removal from
`stores` and its `s.clear()` to the tick thread (`drainStoreEvents`). The published snapshot
(`maskSnapshot()`) and the clock read are taken on the calling (server)
thread before the walk worker starts; the worker itself reads only the
values captured from them, and `dimension()` is read on the worker (its
final field). The HTTP thread never touches the live state; the tick
thread touches it only on the server thread.

**Second, independent defect (why `query_ms` stayed 0)**: on the normal
tick path (stores present), the per-tick fine-read drain time (`fineNs`)
was never added to the accounting: `recordTickAccounting` has no `fineNs`
parameter and only `stores.isEmpty()` passed `fineNs` to
`recordSearchAccounting`. So `query_ms` was 0 in every tick even when no CME
threw.

**The tick's measured elapsed starts at `fineStart`** (the whole tick body,
pinned to `tickUnguarded` from `WorldQueryService.java:1068`, `fineStart` at `:1075`: fine drain +
walk request hand-back + drain/rebuild + build). `query_ms` is
the drained fine-read work only — the same definition as task 6.5 — and on
every tick `query = fineNs ≤ elapsed`. `recordTickAccounting` gets `fineNs`,
adds it to `accQueryNs`, counts the tick as active when `fineNs > 0` even
with no built cubes, and the window identity becomes
`drain + build + live + query + other == elapsed`
with `other = elapsed - fine - drain - build ≥ 0` (`avg_ms`/`max_ms` now
include the fine drain because `elapsed` starts at `fineStart`).

### Requirements

- **One owner thread, never a foreign-thread store call**: every touch of
  the live store state (`built`, `queued`, and the `Entry` fields they
  hold: `dirty`, `rebuildPending`, `staleUnknown`, `targets`, `builtTick`)
  is made on the server (tick) thread. Event listeners on any thread (block
  break, chunk load/unload, level unload) only enqueue requests into a
  thread-safe queue; the tick drains them before its drain/rebuild and build
  slices.
- **The walk reads only captured values**: the snapshot and clock read are
  taken on the calling (server) thread before the worker starts; the worker
  reads only the values captured from `maskSnapshot()`/`nowTick()` and
  `dimension()` (its final field).
- **`query_ms` counts the fine-read drain on every tick**: the tick's
  measured elapsed starts at `fineStart`; `fineNs` is added to `query_ms` in
  `recordTickAccounting`, counts the tick as active when `fineNs > 0` (even
  with no built cubes), and the window identity
  `drain + build + live + query + other == elapsed` holds with
  `other = elapsed - fine - drain - build ≥ 0`.

## 12d. Run 8: no query answers, the index churns, the tick is over budget (lead, 12-23 16:59Z; round 3 from lead 18:32Z)

**Symptom (run 8, `wq_measure5.py` on `2440bfc`)**: the run-7 CME is gone
(0 in the log), `query_ms` is non-zero, server time per query is 1-3 ms —
but no query answers at any radius or spot (`nearest: null`, every shell
`pending: true` after a 60 s settle, 503 `in_progress` at ~400 ms for all
R512/R1024 and many R64/R128/R256), and the index never settles: during
the run `pending` stays ~1400-1800 with spikes to ~6300, and in the idle
tail (16:56:58-16:58:13, no queries running) `pending` sits flat at ~555
while every 5 s ~133-230 cubes are rebuilt and ~449-966 columns are read
live, `pending_unknown` is 1-2 and `ghost_in_flight` is 0. Tick avg is
6-12 ms (build ~3-5 ms, `other_ms` 190-290 per 5 s).

### 12d.1 Root cause A — the churn: one alive unbounded walk re-adds its
append-only request map every tick

- **The re-add path**: `startStoreOffThread` (`WorldQueryService.java:1448-1458`)
  starts every walk with `boundMs` 0L. `tickUnguarded` (`:1088-1096`)
  calls `QueryEngine.applyRequests(store, walk)` for every non-done walk
  **every tick**; `applyRequests` (`QueryEngine.java:264-267`) hands the
  walk's `reqs.queueMap()` to `WorldQueryStore.applyQueueRequests`
  (`:539-556`), which does `existing = queued.get(k); if (existing == null)
  queued.put(k, targets)` — **no check against `built`**. The walk's
  `Requests.queue` (`QueryEngine.java:50-77`) is an append-only
  `LinkedHashMap` for the walk's whole lifetime; `staleTargets` (re-verify,
  `QueryEngine.java:282`) only adds keys to it. `tickBuild` builds a cube
  and `it.remove()`s it from `queued`; the next tick the walk's map re-adds
  the key and the cube is built again: build → remove → re-add forever.
  The 555 is `|reqs.queue|` — every cube the walk ever requested while the
  earlier shells were pending (the ~6389 spikes are one whole R1024 shell,
  6534 cubes).
- **Why the walk never ends**: with `boundMs` 0, `boundNs` is 0
  (`CoarseQuery.java:225`) and the walk ends only by finishing. On a loaded
  area `nearestInCellMatched` (`CoarseQuery.java:427-442`) calls
  `fine.isTarget` up to 512 times per 8³ cell; in off-thread mode `fine` is
  `QueryEngine.deferred` (`QueryEngine.java:288-302`), which posts **one**
  `FineTask` and parks in `awaitAnswer` until the tick drains that task.
  That task is the only work the worker can post next, so the drain
  answers **one fine read per tick**: 50 ms/tick → ~25 s per cell → a
  walk lives hours. `query_ms` 0.05-0.08 ms/tick (1 drained read per tick)
  is this; `walk_ms` reads 0 only because walk time is recorded on
  completion. This is why run 8 got zero answers inside 400 ms.
- **Not the causes**: drain (`drain_ms` ~0.06; `requeueUnknownSliced`
  early-returns with no landed read), ghost (`ghost_in_flight` 0),
  `pending_unknown` 1-2 (the errored-read columns of 12d.3), dirty (a flag
  only; a dirty cube is re-queued only by a walk's `cube()` call) — an
  alive walk is necessarily the re-adder.
- **`other_ms`** ~2.6 ms/tick is the cost of `applyRequests` over the
  ~555-key map plus `publish()` (each changed apply copies `built` entry
  by entry into a new `LinkedHashMap`); cutting the re-adds cuts it.

### 12d.2 Root cause B — the fine-read pace: reads per tick bounded by time, not by count 1

> (superseded by §12f.2 and, for the batch size, by §12g.2: small read-capped fine tasks, nearest-first, at most 4096 positions each — not one task per cell and no longer one 1024-cell task per shell)

`FineReadQueue.drain(budgetNs)` (`QueryEngine.java:159-171`) already
drains until the 2 ms budget or an empty queue; the one-per-tick pace is
not the drain's, it is the walk's: the worker posts one `FineTask`, parks,
and cannot post the next until the answer arrives. Fix, two parts:

- **Batch per cell**: `nearestInCellMatched` asks for the cell's candidate
  positions as one batch where the fine layer supports it (a
  `FineBatch`/`FineMatch.batch` capability: the walk hands the whole
  cell's candidate list — up to 512 positions — to one `FineTask` on the
  server thread; the drain runs all of the cell's reads in that one task,
  in the tick's 2 ms budget, and returns the hit indices to the worker in
  one answer). The cell's reads therefore complete in one (or, if the
  2 ms budget ends inside the batch, the following) tick instead of one
  per tick. Reads per tick are bounded by `FINE_READ_MS_PER_TICK` (2 ms)
  alone, never by a count of 1: a batch whose reads exceed 2 ms stops at
  the budget and resumes next tick from the position reached (the task
  keeps its cursor). The single-read `FineMatch.isTarget` path stays for
  callers that do not batch.
- **Walk bound**: `startStoreOffThread` passes the walk's bound (the
  route's bound = the api-http single configured handler await; the direct
  path's `DIRECT_BOUND_MS`) instead of 0L, so the walk returns a cut-off
  by itself when its bound passes — a walk never lives on after its
  caller's await. The route's handler await still decides 200 vs 503; the
  walk's own bound makes sure no walk (and no walk's reqs map) outlives
  its query. A walk whose caller is gone (`expire()` / cancelled) is
  finished and removed from the active-walk set on the next tick: it stops
  applying requests.

### 12d.3 Root cause C — the errored saved-data read: retried, bounded, then SETTLED

`GhostSource.ColumnStore.request(cx, cz, targets)` (`GhostSource.java:144-155`)
sets the one-shot `AtomicColumn.requested` flag before the read
(`compareAndSet(false, true)`, `:147`) and returns early if it is already
set (`:148`). On a read error `land` (`:165-190`) sets `s = State.PENDING`
(`:169`) and decrements `pendingCount` / `inFlight`, but never clears
`requested`, so the column is never re-requested. A cube holding that
column rebuilds, the build finds the column still PENDING, the cube stays
unknown and pending (`pending()` returns true for unknown columns,
`WorldQueryStore.java:291`, and `cube()` returns null for
`hasUnknownColumns`, `:258-266`), and it is pending forever. In run 8 this
is the `pending_unknown` 1-2 in the idle tail (not the 555 of 12d.1).

**Fix — retry the errored read, bounded, then SETTLE the column**:
- **Retry, driven by the tick (not by a walk)**: an errored read records
  the error class and message (logged once per distinct cause, counted as
  `column_read_errors` in the 5 s line — lead ask (1): if the error is
  systematic, e.g. a parse fault, the count shows it at once instead of
  the retry hiding it). The column is retried by a tick-driven sweep, not
  by "a later build": with the 12d.1 skip, a cube holding an errored
  column is fresh in `built` while a walk is alive, and with queries
  stopped there is no walk at all, so no rebuild would ever re-request it
  (reviewer B1). Each tick, `tickUnguarded` hands `ColumnStore` the tick
  clock; a column whose retry is due (last error at least
  `COLUMN_RETRY_TICKS = 100` ticks ago on the tick clock — the same 5 s
  re-verify cadence — and attempts < `MAX_COLUMN_READ_ATTEMPTS`) has its
  one-shot `requested` flag cleared and its saved-data read re-issued;
  the column is read at most `MAX_COLUMN_READ_ATTEMPTS = 3` times
  (`request` → read → error, then up to two retries). A read that succeeds
  (`Optional.empty()` → ABSENT, or READY) settles the column; the holding
  cube is marked unknown-landed (re-queued via `requeueUnknownSliced`,
  reason `unknown-landed`) and rebuilds on a later tick, with no walk
  needed.
- **Settle after the cap** (lead ask (2)): after the last attempt fails
  the column is marked UNREADABLE — a terminal state like ABSENT. It is
  not PENDING, the cube no longer counts it as an unknown column, it is
  never re-requested, and the cube is re-queued once (reason
  `unknown-landed`) and rebuilds to finish and answer like the
  never-generated case; the shell's answer carries the unreadable column
  count (`unreadable`, alongside `never_generated`). So a corrupt region
  does not wedge the whole shell pending forever, and the settle happens
  with queries stopped too: one errored column takes at most
  `COLUMN_RETRY_TICKS` spacing × two retries before the sweep settles it
  and the holding cube's rebuild clears `pending` to 0.
- **Churn accounting**: the 5 s tick line adds `column_read_errors`
  (errored saved-data reads, by cause), `unreadable` (columns settled
  UNREADABLE), `cubes_requeued` — the count of every `queue()` call that
  actually enqueues a cube, classified at the call site by the path that
  made it: `dirty` (`cube()` on a dirty entry, `WorldQueryStore.java:250`),
  `walk-requested` (`cube()` new key `:242`, target union `:269`, and
  `applyQueueRequests` `:539`, `:749`), `unknown-landed`
  (`requeueUnknownSliced`, `:713`), and `re-verify` (`cube()` stale
  `:273`). A hand-back on a built cube that is dirty or has a rebuild
  pending is counted under `dirty`; a hand-back on an otherwise healthy
  cube that does not cover the requested targets is `walk-requested`; a
  hand-back on a healthy cube that covers the targets (fresh or stale) is
  skipped and counted under nothing. A first build is `walk-requested`
  (the walk asked for a key that is not built yet) — it is not a re-queue
  and is counted separately as `cubes_first_built`; only a `queue()` call
  on a key that was already built increments `cubes_requeued` under one of
  the four reasons.
  `other_ms` is the residual of the window identity already defined above
  (nothing new is measured into it); the line reports it as that residual.
- **Pending-query shell priority** (lead ask b, reviewer B1/N1): a cube
  the walk asks for while a query is pending (the `cube()`/`pending()`
  path for a query in flight, `applyQueueRequests` `:539`/`:749`) is
  built ahead of background cubes. The queue is no longer one FIFO map
  order: `queued` keeps insertion order for background cubes and a
  separate priority queue (the pending query's shell) is drained first;
  `priority_builds` counts cubes built from it. `tickBuildNanos` runs two
  passes each tick: first the priority keys present in `queued`, in queue
  order (a snapshot, so pass 1 never starts an iterator that pass 0
  removes from), then the background pass skipping keys the priority pass
  already visited (`wasPriority`), each bounded by the same 2 ms budget.
  A shell cube is fed in slices like any other (continuing an in-progress
  cube first). A 64 shell is 54 cubes and answers within a few seconds
  behind a large background queue.
- **No re-add of a built cube** (12d.1): `applyQueueRequests` skips a key
  that is already in `built` with a healthy mask covering its targets (not
  dirty, no rebuild pending, no unknown columns — fresh or past
  `REVERIFY_TICKS` alike: a stale mask is still served, stale-while-
  revalidate, `cube()` :281-283, so a walk asking again for it is a no-op,
  not a rebuild) and returns the skipped keys to the caller: `applyRequests`
  drops them from the walk's `Requests.queue`, and the walk no longer
  re-sends them on later ticks (the walk never reads `built`; the store
  tells it, reviewer N2). A key that was absent, dirty, unknown, or not
  covering the targets stays in the map and is re-sent until the cube is
  built or the walk ends. The store's own stale read (`cube()` on a cube
  past `REVERIFY_TICKS`) still re-queues it for `re-verify` in the
  background; a hand-back on a dirty cube is counted under `dirty`, one on
  an otherwise healthy but not-covering cube under `walk-requested`. The per-tick hand-back is therefore only the
  keys still needed; `tickBuild`'s budget goes to cubes that are genuinely
  missing, and `pending` reaches 0 once the last needed cube is built and
  the errored columns have settled (12d.3).
- **Fine reads are batched per cell and bounded by time** (12d.2): a
  candidate cell's fine reads go to the server thread as one batch task
  and the drain runs as many as fit in the 2 ms/tick budget; reads per
  tick are limited by the budget, not by a count of 1; a batch that hits
  the budget resumes next tick from its cursor.
- **Every walk ends** (12d.2): a walk started off-thread carries its
  caller's bound (route: `ROUTE_BOUND_MS = 400`, the value the api-http
  handler awaits as `WORLD_QUERY_CAP_MS`; direct: `DIRECT_BOUND_MS = 50`,
  `WorldQueryService.java:1344/1352` — reviewer N1) and returns a cut-off
  when it passes; an expired or cancelled walk is removed from the
  active-walk set on the next tick and applies no further requests. After
  queries stop no walk is alive and no tick re-applies a request map.

### Requirements

- **An errored column read is retried, bounded, then settles**: a column
  read that errors leaves the column PENDING (`unknown`, never created)
  and logs its exception class and message once per distinct cause,
  counted in the 5 s line. The tick's column-retry sweep re-issues the
  read after `COLUMN_RETRY_TICKS = 100` ticks on the tick clock and at
  most `MAX_COLUMN_READ_ATTEMPTS = 3` reads per column, with or without a
  walk alive. A read that then succeeds (`Optional.empty()` → ABSENT, or
  READY) settles the column; the holding cube rebuilds (unknown-landed).
  After the cap the column is marked UNREADABLE, not PENDING: it is never
  re-requested, the holding cube is re-queued once, rebuilds and is no
  longer pending, and the shell answer carries the `unreadable` count.
- **The accounting line shows churn and priority**: the 5 s tick line
  carries `cubes_requeued` (every `queue()` that enqueues an already-built
  cube, by the path that made it: `dirty`, `walk-requested`,
  `unknown-landed`, `re-verify`), `cubes_first_built`, `priority_builds`
  (cubes built ahead of background cubes for a pending query's shell),
  `column_read_errors` (by cause) and `unreadable`, so a re-queue cycle is
  visible without a profile.
- **A pending query's shell is built first**: while a query is pending,
  the cubes its walk asks for are built before background cubes from the
  priority queue; `priority_builds` counts them, so an R64 shell answers
  within a few seconds behind a large background queue.
- **other_ms is the residual category**: `other_ms` stays the residual of
  the window identity already defined (`elapsed - fine - drain - build -
  live`), reported as that residual, with no new measurement into it.
- **A built cube is not rebuilt by a walk that already asked for it**:
  `applyQueueRequests` does not re-enqueue a key whose `built` entry is
  fresh and covers the requested targets, and returns it as skipped so
  `applyRequests` drops it from the walk's `Requests` map; queued cubes
  are built once, the errored columns settle via the 12d.3 sweep, and once
  queries stop `pending` falls to 0 (no block changes, no dirty events)
  instead of settling at a flat floor.
- **Fine reads drain at the budget, not one per tick**: a candidate cell's
  fine reads are one batch on the server thread and the tick drains as
  many reads as fit in the 2 ms budget (all of a cell's reads in one tick
  when they fit), never one read per tick.
- **A walk ends with its caller**: an off-thread walk carries its caller's
  bound and ends (answers or returns cut-off) when the bound passes; an
  expired walk is dropped from the active set and stops applying requests,
  so no walk outlives its query.

### Scenario: an errored column read is retried and the cube settles

- **WHEN** a cube's build requests the saved-data read of an unloaded
  column, the read errors (the future completes exceptionally or the reader
  throws), and `COLUMN_RETRY_TICKS = 100` ticks pass on the tick clock with
  no query and no walk alive
- **THEN** the first read leaves the column PENDING (unknown) and not in
  flight, the error class and message are logged once and counted; the
  tick's retry sweep issues the read again (the cube does not need a walk
  or a rebuild to trigger it); a read that succeeds settles the column
  (ABSENT for no saved data, READY for parsed data), the holding cube is
  re-queued via unknown-landed and rebuilds to a non-pending state

### Scenario: a column that exhausts the retry cap settles as unreadable

- **WHEN** a column's saved-data read errors on every attempt, with
  queries stopped and no walk alive
- **THEN** the tick's retry sweep reads the column at most
  `MAX_COLUMN_READ_ATTEMPTS = 3` times, at a spacing of at least
  `COLUMN_RETRY_TICKS = 100` ticks; after the cap the column is marked
  UNREADABLE (never PENDING, never re-requested), the holding cube is
  re-queued once (unknown-landed), rebuilds, is no longer pending, and
  `pending` reaches 0; a shell answer carries the `unreadable` column
  count alongside `never_generated`

### Scenario: a pending query's shell builds ahead of the background queue

- **WHEN** a query is pending for an R64 shell while the background queue
  holds a large number of cubes
- **THEN** the cubes that shell asks for are built from the priority queue
  before background cubes, `priority_builds` counts them, and the R64
  shell answers within a few seconds

### Scenario: a built cube is not re-queued by a walk that keeps running

- **WHEN** a walk requested a cube, the cube is built (fresh, covering the
  targets), and the walk's next tick hand-back runs while the walk is
  still alive (waiting on fine reads or on a later shell)
- **THEN** `applyQueueRequests` skips the key (the cube is in `built`,
  fresh, covering), `cubes_requeued` does not count it, the cube is built
  once, and `pending` falls monotonically to 0 after queries stop with no
  block changes

### Scenario: a cell's fine reads drain at the 2 ms budget, not one per tick

- **WHEN** a candidate 8³ cell has 512 candidate positions and the walk
  posts them as the cell's batch
- **THEN** the tick's drain runs the cell's reads until the 2 ms budget
  is spent (all 512 in one tick when they fit) and returns the answers in
  one reply to the worker; reads per tick are bounded by `FINE_READ_MS_PER_TICK`
  alone, never by a count of 1; a batch that hits the budget resumes next
  tick from the position reached

### Scenario: a walk ends after queries stop

- **WHEN** a route query's handler await expires, or a direct query's
  bound passes, and no further queries are issued
- **THEN** the walk carries its caller's bound (`ROUTE_BOUND_MS` /
  `DIRECT_BOUND_MS`, not 0), returns cut-off (or its answer) when the
  bound passes, is removed from the active-walk set on the next tick, and
  applies no further requests; no walk stays alive or re-adds cubes after
  queries stop; the 12d.3 retry sweep still settles any errored column and
  `pending` reaches 0

### Scenario: a common block near spawn answers 200 with a hit inside the handler await

- **WHEN** a query for a common block (stone or dirt) near spawn runs on a
  loaded area (chunks loaded, a large background queue pending)
- **THEN** the route answers 200 with the hit (`nearest` non-null) inside
  the configured api-http handler await (`WORLD_QUERY_CAP_MS`), because
  the shell's cubes build first and the cell's fine reads drain in one
  tick at the 2 ms budget

## 12. Alternatives considered

- **Full-cube RLE per query** (design C): works, 10 KB median per cube, 50×
  the coarse-to-fine bytes, and the worst 64³ cube (37,947 B) does not fit
  the 16 KB answer bound.
- **Extend the 2.5-D `terrain_blocks`** (design A): surface-only, cannot
  answer below the surface; it stays the surface scan.
- **LLM-side summary** (rejected by the owner): no summary in the prompt;
  the consumer is bot code, not the planner.

## 12e. Run 9: no search finds anything, every shell pending, budgets split four ways (lead 12-24 04:52Z; row qitem-20261224002744-8eaea4982069b332)

### 12e.1 Root cause A — a pending ring is never waited for; the walk answers `pending` at once

`CoarseQuery.run` (:283-347) walks the shells and for each ring asks the
store `cube()` and `pending()`. A null cube or a pending cube sets
`shellPending`; the ring is skipped — no fine cell of that ring is
visited — its shell answer is `ShellHit(s, nearest=null, hits=0,
unloaded=N, built=false, pending=true)`, `anyPending` is set, and the walk
moves on. It never waits. The walk's `MaskSnapshot` is frozen when the walk
starts (`QueryEngine.start` :313), so a walk started while the store is
still settling keeps seeing the pending rings it saw at start; a ring is
pending if ONE cube of it is pending (12e.4's two cubes make every ring
that contains them pending), while the 5 s store-wide counters read
`pending=0`, `pending_unknown=1-2`, `ghost_in_flight=0` at the same minute.

The fix: a walk that finds a ring pending asks its store, off the server
thread, for that ring's cubes to be settled (it re-reads the store's
current state — a fresh `MaskSnapshot` — rather than the frozen one) and
waits, inside its own bound, for the ring to become non-pending.

The settle signal is named, and so is the lock it needs. At `08e8654`
`WorldQueryStore.publish()` (`:522-541`) is a plain `public void` that
assigns two `volatile` fields and rebuilds `masks`; the store has no
synchronized method, no lock object and no monitor — the swap is not under
a lock. So the delta ADDS one: `private final Object changeLock` (a
`ReentrantLock`-backed `Condition changeCondition = changeLock.newCondition()`)
on `WorldQueryStore`, and a `volatile long changeGen`. `publish()` takes
`changeLock`, increments `changeGen` and rebuilds `masks` under it (and
bumps the per-key `maskGen` of the keys whose pending bit or answerability
changed, and every key first published while pending — starts at `1L`, never `0L`), assigns `maskSnapshot`/`snapshot`, and signals `changeCondition`
before releasing it — every time the published state actually changes (a cube built, a mask
flipped, a column settled). The volatile swaps stay safe for off-thread
readers; the lock only serialises the increment with the publish. The
worker's wait is `WorldQueryStore.waitForChange(long sinceGen, Map<Key,Long> posted)`
(unit test seam `waitForChange(long sinceGen, Map<Key,Long> posted, long sliceNanos)`):
it takes `changeLock` and returns at once when `changeGen != sinceGen` OR
any key in `posted` has `maskGenOf(k) != posted.get(k)`; otherwise it awaits
`changeCondition` for at most `min(remainingBound, 25 ms)` — the slice bounds
a missed signal, never a settled key — and returns the current `changeGen`.
`changeGen` is the coarse wake (any publish); the `posted` map is the exact
one (a posted key settled). The walk re-reads `maskGenOf(k)` into its
`Requests` entry on every return, so a key whose generation moved is no
longer posted. The walk records the generation before
each `pending()` check, waits on it while its bound remains, and on wake
re-reads the store's current masks with `WorldQueryStore.maskSnapshot()`
(`:499`, the `volatile MaskSnapshot` reference the walk already reads — a
safe off-thread read, no copy) and re-checks the ring against that fresh
snapshot — it never reuses the walk-start snapshot (the off-thread
`maskSnapshot()` is the safe read path; the test seam `snapshot()` is not
called from the walk thread).

The per-key handshake, so a wait never misses and never pays a full tick
slide. The store keeps ONE type for the per-key generation: a
`private long[] maskGen` (one counter per published `Mask`, bumped for
every key whose pending bit or answerability changed between two publishes
and for every key first published while pending — a new pending key starts
at generation `1L`, never `0L`, so a `gen0` read of `0L` before the key's
first publish always differs from the published value and a posted key can
never look unmoved because it was absent; indexed by a `Map<Key,Integer>`
slot table), published as an immutable
`long[] maskGenBySlot` beside `MaskSnapshot` in the same `volatile`
snapshot swap (the array is never mutated after publish; `publish()` copies
it). `public long maskGenOf(Key k)` returns the key's generation (`0L` for a
key not in the table) — `long` throughout; no `int[]` copy exists. The store
also exposes `public Map<Key,Long> generationsOf(Iterable<Key> keys)` for the
walk to read a ring's `gen0` values in one call (each value is the
`maskGenOf` of that key at the instant of the call).

Who checks, who drops, where. The WALK is the only actor: the tick's
hand-back loop (`WorldQueryService.java:1176-1184`) is a walker-run call
that does not inspect generations. The walk, before the hand-back posts them,
records `gen0 = store.maskGenOf(k)` for each key of the pending ring in its
own `Requests` entry (`QueryEngine.Requests.posted` = `Map<Key,Long>`, a NEW
field beside the existing `queue`/`queueMap`/`drop`/`size` methods at
`QueryEngine.java:50-85`; `applyRequests` at `:335` is unchanged and keeps
calling `store.applyQueueRequests(reqs)` + `walk.reqs.drop(k)`). The walk
then waits with `waitForChange(sinceGen, posted)`; after each return it
re-reads `maskGenOf(k)` for every posted key and removes from `posted` the
keys whose generation moved — they have left the pending bit (built or
settled) and need no request — while keys still at `gen0` stay in `posted`
(and in `Requests.queue`, so the next hand-back re-posts their request — the
key is a queued/built-unknown cube the store skips per 12e.3, so the
re-post is a cheap skip, not a re-queue). The walk then re-checks the ring
against a fresh `maskSnapshot()`: non-pending → the ring is read; still
pending → wait again on the remaining posted keys. The hand-back loop moves
AFTER the budgeted phases (the walk's `waitForChange` carries the settle, so
the loop does not occupy the start of the share every tick). A signal
missed because the bump landed between the walk's check and its await is
covered by the slice, and the `posted` check makes the wake exact: the
error path is "wake early, see nothing changed, wait again", never "wake
late, answer pending with the bound left". (There is no
`QueryEngine.snapshot()`; the engine keeps the walk-start snapshot, the
store owns the current one.) The walk posts the pending ring's cubes into
the store's priority queue through the walk hand-back path the tick loop
already calls — `QueryEngine.applyRequests(e.getValue(), walk)`
(`WorldQueryService.java:1181`), the method `applyWalkRequests` (`:1632`)
wraps — so the tick builds them first. The slice bounds the wait even on a
missed signal, and the bound bounds the whole wait. The ring is answered
`pending` only when the walk's bound ends while it is still pending (or the
caller cancelled it). A settled ring then runs its fine cells at the shared
budget (12e.2), which is what makes a common block near spawn answer with a
non-null `nearest` inside the handler await (`WORLD_QUERY_CAP_MS`).

### 12e.2 Root cause B — the per-tick budget is four budgets, not one

`tickUnguarded` (:1157-1235) grants the fine-read drain
`FINE_READ_MS_PER_TICK` (2 ms), then `requeueUnknownSliced`
`DRAIN_MS_PER_TICK` (2 ms), then `requeueSettledSliced` another
`DRAIN_MS_PER_TICK` (2 ms), then `tickBuild` `BUILD_MS_PER_TICK` (2 ms) —
up to 6 ms of budgeted work — and the walk hand-back loop (:1176-1184)
runs before the stores, unpriced in `drain_ms`. Run 9 measured 6-9.6 ms
per active tick (avg 6.3-8.4, max 119) against the spec's one shared
<= 2 ms share.

The fix: ONE shared per-tick budget, `TICK_BUDGET_MS = 2.0` — the single
configured value, replacing `FINE_READ_MS_PER_TICK`, `DRAIN_MS_PER_TICK`
and `BUILD_MS_PER_TICK` — for the work phases of the tick, in the order
`tickUnguarded` runs them: (1) the fine-read drain, (2) the per-store
column slices (`tickRetry`, `requeueUnknownSliced` — the landed-column
drain, `requeueSettledSliced` — the settled-column drain) and (3) the
build slice (`tickBuildNanos`); the walk hand-back loop is the unbudgeted
close of the tick, after the phases: it applies whatever the walk still
asks for (the walk itself drops moved keys from `Requests.posted` on each
`waitForChange` return, 12e.1; the loop never inspects generations), and is
not a budgeted phase (its cost lands in `other_ms`).
`drainStoreEvents()` stays where it is, before the work phases (it only
moves queued events into the stores' dirty sets and must keep running
every tick, ahead of the drain); it is not a budgeted phase and its cost
lands in `other_ms` with the rest of the tick body. Budget left after the
fine drain (which takes at most the whole share of the tick) is handed
down the chain: from the fine drain to the column slices (budgeted through
the store's ticker nanoTime, with the same `TICK_BUDGET_MS` deadline), then
`tickBuildNanos(remaining)` — each store's `tickBuild` gets the remaining
nanoseconds at the point the store is reached, not a fixed millisecond
count. A phase reached with no budget left does not run; the fine drain
takes at most what is left (its task resumes next tick from its cursor).
`query_ms` stays the fine drain's drained work only (`fineNs`), inside the
tick body; `drain_ms` and `build_ms` keep counting their phases' work;
`other_ms` stays the residual, so the identity
`drain + build + live + query + other = elapsed` holds with the whole
work budget inside the one share.

### 12e.3 Root cause C — the walk re-requests a cube that is already queued or built-unknown

`applyQueueRequests` (:562-602) skips a built cube only when it is healthy
and covers the targets; a built cube with unknown columns, and a key that
is already in `queued`, are re-added to `priority` and unioned into
`queued` every walk tick, and counted `walk-requested` by `queue()`
(`if (built.containsKey(k)) countRequeue(reason)`). Run 9 shows
walk-requested 20478 / 52096 / 43334 / 30716 per 5 s window while walks ran.

The fix: `applyQueueRequests` also skips — and returns to the caller, which
drops it from the walk's request map as with healthy keys — a key that is
already in `queued` with targets that cover the request (it is already on
its way to being built; re-adding it is a no-op that still costs a publish
and a requeue count), and a built cube whose unknown columns have a read
in flight or a retry due (pending for a reason no walk request changes).
A built cube with an unknown column and no read in flight and no retry due
is the 12e.4 state and is fixed at its cause.

### 12e.4 Root cause D — an unknown column at the read cap with no read in flight never settles

`GhostSource.ColumnStore.retryErrored` (:264-290) skips a PENDING column
with no read in flight when `attempts >= MAX_COLUMN_READ_ATTEMPTS`
("settled by land() on its failure"). If the last read landed without
clearing the pending state through that path — the instant between the
last failing read and `land()`'s write, a read completed with a value the
parser left PENDING but not counted as an error, or any path leaving
`attempts >= MAX`, `requested == false`, still PENDING — nothing ever
settles it: `request()` returns early on the cap, the sweep returns early
on the cap, and the column stays unknown for good. Its cube stays
`hasUnknownColumns()` and therefore pending forever (`pending()` :303),
which is the two-cube `pending_unknown=2` tail in run 9 (idle for minutes
at pend=0, punk=2, gif=0).

The fix: `retryErrored` settles such a column UNREADABLE on the spot (mark
it UNREADABLE, decrement `pendingCount`, enqueue it in `settled`), and its
holding cube is re-queued once by `requeueSettledSliced` (unknown-landed),
rebuilds with the column settled (unreadable, not unknown) and finishes —
`pending_unknown` reaches 0 at idle.

### 12e.5 Requirements (added to the bot-behaviors spec)

- **R-12e.1**: A walk whose ring is pending waits for that ring to settle
  off the server thread, inside the walk's bound; it answers `pending`
  only when the bound ends while the ring is still pending.
- **R-12e.2**: One shared per-tick budget: the fine drain, the unknown
  and settled drain slices and the build slice share
  `TICK_BUDGET_MS = 2.0` ms per tick; no phase has its own budget. The
  walk hand-back is NOT budgeted: it closes the tick after the budgeted
  phases, and its cost lands in `other_ms`.
- **R-12e.3**: A walk hand-back does not re-request a cube already queued
  for the same targets, nor a built cube whose unknown columns are being
  read or retried.
- **R-12e.4**: A column that reached `MAX_COLUMN_READ_ATTEMPTS`, is not in
  flight and is still PENDING settles UNREADABLE; its cube is re-queued
  once and `pending` reaches 0 at idle.
- **R-12e.5**: `query_ms` and `walk_ms` are recorded for the route path
  too (the route's walk is a search like the direct path's), so the 5 s
  line shows the walk's drain work and the worker's walk time.
  `query_ms` is the tick's drained fine-read work only (`fineNs`, inside
  the per-tick identity `drain + build + live + query + other = elapsed`);
  `walk_ms` is the worker's walk wall time, outside that identity
  (`recordSearchAccounting(elapsedNs, walkNs, ...)` adds it beside the
  identity, as the direct path already does at :1601). A route walk
  therefore never adds server-thread time to `query_ms`: its fine reads
  are drained by the tick's own `fineQueue.drain` and counted in
  `query_ms` there, and the route's own calls pass `elapsedNs = 0`.

## 12f. Run 11: every route call 503 `in_progress`/`cut_off` (run 10 FAIL on 82254c0; lead 12-26 02:54Z; row qitem-20261226025404-94266d065091923d)

Report: `docs/world-query/run10-live-path-stop.md` (PASS `4a02ce8` at
`fd6b1e8`). Lag is fixed at 82254c0; the 503s remain. Lead design call:
A (align the deadlines) + B1 (answer saved columns on the worker, one
batched live fine task per shell), plus the accounting settlement.

### 12f.1 Root cause A — the handler's deadline and the walk's bound are on two clocks

Before the fix, the walk's bound clock is `w0 = System.nanoTime()` on the **worker**
(`QueryEngine.start`), and `CoarseQuery.run` takes `t0 = clock.nanoTime()` on
the worker again. The handler's wait starts after the `server.execute` hop
that issues the walk (`HttpApiServer.issueWorldQuery` awaits `issued` for the
cap, then `awaitAndAnswerWorldQuery` waits `ROUTE_BOUND_MS`). So the handler
deadline is `H + 400 ms` and the walk bound is `W + 400 ms` with `W >= H`:
the handler usually expires first and the walk's own bounded answer (a
pending shell, `cutOff = false`) is discarded by `walk.expire()`. In run 10
every one of 263 route calls returned 503; the only 200 was a walk that
finished just inside the handler's wait.

The fix (A): the walk's bound starts when the walk is issued — `walk.startedNs`
on the issuing thread — and is passed into `CoarseQuery.run` as the origin
of the walking clock (`CoarseQuery.Options.startedNs`), so the walk's
`boundAt` is `startedNs + bound`. The handler waits until
`startedNs + bound + WALK_OUTCOME_GRACE_MS` (50 ms; the single value is
pinned in the api-http spec and in `WorldQueryService.WALK_OUTCOME_GRACE_MS`).
A 503 is returned only if the walk produced no Outcome by that deadline.
The Outcome carries the walk's own answer whether it ended in a pending
shell (`cutOff = false`) or cut off mid-shell by its bound (`cutOff = true`):
both are bounded answers and both reach the route handler as 200; a cut-off
answer is never turned into a `cut_off` 503 once the walk has completed.
The direct (in-Kraken) path keeps its own rule (a cut-off walk falls back to
its scan), which reads the answer's `cutOff` flag, not the Outcome.
Expiry also stops the walk: `CoarseQuery.run` checks `cancel.isCancelled()`
next to its bound checks, so an expired walk ends at its next check rather
than running to its bound.

### 12f.2 Root cause B1 — saved columns are answered by tick-budgeted cube builds and per-cell fine round-trips

The walk reads the cube index only. A cold, unloaded ring of R=64 is 54
cubes (54/2 = 27 per 2 ms build slice ≈ 0.6–1 s), and even a settled ring
answers an unloaded column through a fine-read task per cell: `fineFor` runs
its fine lambda through `FineReadQueue` with one task per `isTargetBatch`
call, each needing a tick to drain (`scanAsync` one cube per step, then one
fine round-trip per step). At 400 ms a call cannot reach a non-pending
answer from either path.

The fix (B1): an unloaded generated column's saved data is read by the walk
itself on the worker thread through the existing off-thread
`ChunkStorage.read` path (`GhostSource.ColumnStore`), the coarse check and
the fine block check run on the worker, no fine-read task is posted for
those cells, and a hit is marked `"source": "saved"` (run 9 section 12e.1
policy: an unloaded chunk is never loaded to confirm a hit). A column with
no saved data counts finished-empty. A cube whose columns are saved answers
from the saved cell without waiting for a tick-budgeted build; the saved
reads the walk issues are recorded in the ghost-load accounting and feed
the column store through the existing ghost-read landing (the saved-read
result is landed as the column's settled state, as the ghost load does
today), so the index build may reuse them, but the walk's answer does not
depend on the index build.
the column store, so the index build may reuse them, but the walk's answer
does not depend on the index build.

Loaded chunks are still read live on the server thread under the shared 2 ms
per-tick budget. (Run 12 supersedes the batch size here: §12g.1–12g.2 —
small batches nearest-first, each fine task capped at
`MAX_BATCH_POSITIONS = 4096` positions, early exit after each answered
batch. The run-11 text that follows is kept for the record.) For each shell
the walk posts at most ONE batched fine task
carrying the shell's live candidate cells (one fine cell has up to 512
candidate positions; a batch is capped at 1024 fine cells, reserving up to
512 Chunk reads per fine cell). If the shell has more live fine cells than
the cap, the rest is posted as the next batch after this one is answered.
The tick drains the batch until the per-tick budget is spent; when the
budget runs out mid-batch the remainder carries to the next tick from the
position reached, and `fine_batch_carry` counts the batches cut by the
budget and carried (one per batch per cut, not cells).

### 12f.3 Accounting — count every walk once (settles the run-10 8-vs-1 discrepancy)

In run 10, 8 walk-accounting records (`walk_ms > 0`) were written while the
http summary counted 1×200: `recordSearchAccounting` ran only on the
handler's success branch, so a walk whose Outcome the handler never read
(walk `expire()`d, or expiring after the handler left) left no record, and
the reviewer's N1 showed the 8 could not be attributed to the direct path.
The fix is a partition of every walk, each counted at most once per field:
the worker records the walk's wall time **once**, at completion, into the
search accounting (`recordWalkAccounting(walkNs)`, independent of whether
the handler read the Outcome — read or not, the walk is in `walk_ms` exactly
once). Expiry is evaluated **once**, at the handler deadline: if the walk
had no Outcome at that instant it is counted once in `walks_expired`, even
if its worker completes a few ms later (then that walk is counted in both
fields, once each). A walk the handler read before the deadline is in
`walk_ms` only; a walk whose worker completed after the deadline and was
expired is in both. The accounting line gains `walks_expired` (0 at idle in
a healthy run), so every walk is counted once in `walk_ms` and once in
`walks_expired` if and only if it had no Outcome at the handler deadline.

### 12f.4 Requirements (added to the api-http and bot-behaviors specs)

- **R-12f.1** (api-http): the handler returns the walk's own bounded answer
  as 200 whenever the walk produces one inside its bound; the wait is
  `startedNs + WORLD_QUERY_CAP_MS + WALK_OUTCOME_GRACE_MS (50 ms)`; a 503
  happens only when the walk produced no Outcome by that deadline; expiry
  cancels the walk and `CoarseQuery.run` stops at its next bound check.
- **R-12f.2** (api-http): every walk is counted once in `walk_ms` at its
  worker's completion, read by the handler or not; a walk that had no
  Outcome when the handler deadline passed is counted once in
  `walks_expired` (expiry evaluated once, at the deadline), even if its
  worker completes afterwards — such a walk is counted once in each field.
- **R-12f.3** (bot-behaviors): an unloaded generated column's saved data is
  answered on the worker (coarse + fine block check on the worker, no
  fine-read task for those cells, hit `"source": "saved"`); never-generated
  is finished-empty; the walk's answer does not depend on cube builds.
- **R-12f.4** (bot-behaviors; run 12 §12g.2 supersedes the 1024-cell batch
  size): loaded chunks are read live on the server thread under the shared
  per-tick budget; a shell posts its candidate cells nearest-first in small
  batches, each fine task capped at `MAX_BATCH_POSITIONS = 4096` positions
  (one fine cell up to 512 positions); the walk stops once its best hit is
  closer than every unread cell; the tick drains a batch until the
  per-tick budget is spent; a budget cut-off mid-batch carries the
  remainder to the next tick; `fine_batch_carry` counts the batches that
  were cut by the budget and carried (one per batch per cut, not cells).

## 12g. Run 12 — nearest-first fine scan with early exit, read-capped tasks, build slice reserved (lead row qitem-20261228060029-7de767f6c73797e5)

Root cause (accepted, `docs/world-query/run11-live-path.md` at 2782328): run 11
bounded fine tasks by CELLS (`FineTask.MAX_BATCH_CELLS = 1024`, one fine cell =
up to 512 positions → up to 524,288 live `getBlockState` reads in ONE task),
the tick drains it FIRST out of the ONE shared 2 ms budget (run 9 §12e.2),
and the walk parks on `task.awaitBatch()` until the whole batch is answered.
The 2 ms/tick budget cannot finish a 524k-read batch inside the 400 ms walk
bound (200 ticks × 2 ms = 400 ms of budget shared by every walk, with ~8
walks queued at once in the live run), so `fine_batch_carry` was 60-93 per 5 s
window, `cubes_built` was 0 in 36 of 119 windows with a fine backlog, the
build starved (the drain spent the whole budget before `tickBuildNanos`), and
every walk hit its 400 ms bound → 200 bounded-partial (nearest null, shells
pending) or 503 `cut_off` at the 450 ms handler deadline.

The lead's design call has five parts; this section is the spec delta (reviewer
PASS on the delta before any code, task 11.1).

### 12g.1 Nearest-first fine scan with early exit (the main fix)

The scan ALREADY sorts the shell's candidate cells by their minimum possible
distance to the origin (`CoarseQuery.run`: `tc.sort` by `minD2`,
`CoarseQuery.java:726-734`) and ALREADY stops once no remaining candidate can
reach the best confirmed hit (`lastReaching`, lines 763-764). The problem is
the GRANULARITY of the early-exit check: it runs only after a whole `cap`-cell
group is answered (1024 cells). The fix is to send a GREEN group small enough
that it is answered in one or two ticks, nearest first, and to re-check the
early-exit condition after each group:

- The candidate cells of a shell, per target, are sorted nearest-first by
  `minD2` (unchanged).
- The walk sends them in SMALL batches (see 12g.2 for the size: both a cell
  cap and a position cap).
- After each batch is answered the walk updates `shellNearest[t]` and the
  limit (`lastReaching`); as soon as the best confirmed hit is closer than
  the minimum distance of EVERY cell not yet read — `tc.get(i).minD2 >
  d2(best)` — the walk answers and posts NO MORE batches for that target in
  that shell. A common block near spawn (an all-hit shell) must be answered
  from the first batch or two.
- The early-exit condition is the existing one (strict reach: the equality
  case keeps reading because the tie-break needs every equal-distance cell —
  tie-break by lower x, then lower z, then lower y, design §5.2). No change
  to the tie-break or to the distance rule.
- A rare target (inner cells empty) keeps reading outward: a batch with no
  hit leaves `shellNearest` null, the limit stays, the next batch is the
  next-nearest cells; the nearest hit found in an outer cell ends the scan
  once no unread cell can reach it.

### 12g.2 Bound each fine task by reads (positions), not cells

A fine task is capped at a fixed number of POSITIONS, not cells:

`FineTask.MAX_BATCH_POSITIONS = 4096` (the value the lead suggested; the
walk's deferred match reports it via `FineMatch.maxBatchPositions()`, the
read cap), and a task never carries more positions than that. Cells per task
follow from the position cap: an 8³ fine cell has up to 512 in-ring
positions, so a task carries at most `4096 / 512 = 8` full cells (more when
the cells are partial — the cap is on the actual positions `xs.length`, not
on `cells × 512`).

Justification from the run-11 budget and measured read cost: a full 1024-cell
batch (up to 524,288 positions) did not finish in 60+ ticks of 2 ms each
(120+ ms of drain work) in the live run, i.e. ≥ ~230 ns per position read
(live `getBlockState` plus loop overhead). 4096 positions × ~250 ns ≈ 1 ms,
so a full task completes within about ONE 2 ms tick's drain slice (two at
the 20%-reserved build slice, see 12g.3) and a budget cut resumes the next
tick at its cursor. The cap is a constant with the justification in its
javadoc; a test pins that a task never exceeds it. One batch = one
round-trip to the server thread and one drain unit; the existing cursor
resume (run 8 §12d.2) stays.

The cell cap (`maxBatchCells`, 1024) is no longer the binding limit for a
batched match; for a match that does not report a position cap (the
live-read default) the old behaviour holds (one cell per round-trip).

### 12g.3 Reserve the build its slice of the ONE shared 2 ms tick budget

Run 9 §12e.2 keeps ONE shared per-tick budget `TICK_BUDGET_MS = 2.0` for the
fine drain, the column drain slices and the cube build, run in that order.
Run 12 changes the split inside that one budget:

- When cubes are queued to build (any store has `queueDepth() > 0` or
  `hasInProgress()`), the fine drain SHALL be given at most
  `TICK_BUDGET_MS − BUILD_RESERVE_MS` of the tick's budget,
  `BUILD_RESERVE_MS = 0.75` ms (the lead's "first ~0.5-0.75 ms to
  tickBuildNanos when cubes are queued"; 0.75 ms keeps the drain to 1.25 ms
  = about one 4096-position task). When no cube is queued the drain keeps
  the whole 2 ms.
- The unused part of the build slice returns to the drain: after
  `tickBuildNanos` (and the column drain slices) the tick gives the fine
  drain the remaining time, so the total is still one 2 ms budget per tick
  (`drain + build + live + query + other == elapsed`, unchanged).
- The order stays: fine drain slice, then the per-store column drain slices,
  then the build (with the reserved slice), then a second fine-drain slice
  with whatever budget is left, then the walk hand-back loop. `pending` is
  read after the build (unchanged).
- A window with queued fine work MUST still build cubes: with cubes queued,
  `build_ms > 0` and `cubes_built > 0` in a window with `fine_batch_carry >
  0` (measured; the run-11 failure was `build_ms = 0.0` with carry 60+).

No phase gets a budget of its own (run 9 §12e.2 stands): one budget, split.

### 12g.4 Starvation warning

The accounting line (one per 5 s window when it flushes) logs, once per
window, a warning line when BOTH `build_ms == 0.0` AND a store still has
queued cubes (the window's `pending > 0` at the last tick) AND
`fine_batch_carry > 0`. The warning names the window's numbers
(`fine_batch_carry`, `pending`, `query_ms`) and is logged ONCE per window
(not per tick). This is a tripwire for the run-11 failure shape; a healthy
run never logs it.

### 12g.5 Cold warm-up at server start

One throwaway build at server start (a store constructed and one cube built
once, right after the server's level is available / on the first tick hook
with a level) so the first real cube build does not pay the ~430 ms cold-JIT
stall measured in run 11 (`tickBuildNanos` 430 ms on the first tick,
swallowing the whole 400 ms walk bound). The warm-up is NOT on any query's
clock: it runs once per server start, before/independently of any walk, under
the same tick budget (it may span ticks as a normal build does), and is
counted in no query's `walk_ms`/`query_ms`. It uses a throwaway store (or a
scratch cube) whose result is discarded and which is never served by the
route. The warm-up is logged once (`warmup_ms`).

### 12g.6 Not in scope (lead's words, unchanged)

No widening of the 50 ms handler grace (`WALK_OUTCOME_GRACE_MS`) or the
400 ms route bound (`ROUTE_BOUND_MS` / `WORLD_QUERY_CAP_MS`) — no raised
timeouts. No change to "never-generated = finished-empty", the
saved-source marker (`"source": "saved"`), or the server-thread-never-waits
rule. The 2 ms budget stays ONE budget.

### 12g.7 Requirements (added to the bot-behaviors spec)

- **R-12g.1** (nearest-first early exit): a shell's candidate cells are sent
  nearest-first in small batches; after each answered batch, once the best
  confirmed hit is closer than the minimum distance of every cell not yet
  read, the walk answers and posts no more batches; a common block near
  spawn (all-hit shell) answers from the first batch or two; a rare target is
  still found in an outer cell after inner cells read empty.
- **R-12g.2** (read cap): one fine task carries at most
  `MAX_BATCH_POSITIONS = 4096` candidate positions (the read cap); cells per
  task follow from it; a task completes inside a few ticks; the existing
  cursor resume stays.
- **R-12g.3** (build slice): inside the ONE 2 ms per-tick budget, when cubes
  are queued the fine drain is limited so the build gets its slice
  (`BUILD_RESERVE_MS = 0.75` ms) and the unused slice returns to the drain;
  one budget; a window with fine carry > 0 and cubes queued has
  `cubes_built > 0`.
- **R-12g.4** (starvation warning): one warning line per 5 s window when
  `build_ms == 0` with cubes queued and `fine_batch_carry > 0`.
- **R-12g.5** (cold warm-up): one throwaway build at server start, off every
  query's clock, logged once.

## 12h. Run 13 fixes — the innermost hit shell answers; the whole tick body under one 2 ms budget; partial answer at expiry (lead 13:10Z design note, row qitem-20261228-run12-fix-a7k3)

Run 12 live evidence on ce1e08a (`~/minecraft/docs/world-query-run12-ce1e08a-*.txt`,
`*.log`): spawn R64 all-hit answers at the 400 ms bound (server med 400, wall
med 404) with shells 64→128→256→512 scanned after the 16-hit shell 64;
avg_ms 3.0–3.5 (max 5–6.8) against one 2 ms budget; spawn R128 all-hit 3/10
503 (wall 434–453 ms = the 400 + 50 ms handler deadline); off-spawn
(-48, -300) R64/R128/R256 all-hit `nearest: null`, shells 64/128/256
`built: false, pending: true` (still_pending after 61 s), while R512 gives
the ground truth: a common block hit 25.5 blocks from the origin (shell 32,
`nearest 25.5`), well inside shell 64.

### 12h.1 The shell walk stops at the innermost hit shell (lead call 1)

Root cause (F1): `CoarseQuery.run` walks the shell ladder 64 → 128 → 256 →
512 and only breaks on `cutOff`; after every target has a hit in shell 64,
the loop still reads the later rings' cubes (`provider.cube` on cold cubes
→ `savedCubeOnWorker`), so the answer lands at the 400 ms bound. Off-spawn,
the R64 shell-64 ring is pending when the walk reaches it (cold columns),
the walk waits on it inside its bound (`pending.ringPending`; it settles
saved-only after one save read), but the later shells are walked/waited
after that, and the answer comes out with later shells pending and a null
nearest for the targets.

Fix: once every target has a confirmed hit (`overall[t] != null` for all t)
at the end of a shell, the walk breaks out of the shell loop after adding
that shell's result — the server shell time is tiny and the walk ends; no
later shell is walked, its cubes are not read or queued, it is not reported
pending. The hit shell's hit is the answer; `pending` reflects only the
shells walked before the hit shell (and a pending ring the walk waited on
that did not settle before the bound, which keeps the ring's pending shell
as it is today). This is a change to the spec's "Settled" bullet and it
supersedes the old "later shells are reported for their counts" contract of
run 8/9 tests (adapted: those tests now expect the walk to end at the hit
shell; the counts of later shells are not reported by a walk that ended).
The off-spawn R64 (-48, -300) case (25.5-block hit) is added as a
failing-first test (`WorldQueryRun13Test`): at run 12 it answers shells
64/128/256 pending with `nearest: null`; after the fix it answers from
shell 64 with the 25.5-block hit, no later shell, `pending: false`.

### 12h.2 The whole tick body under one 2 ms budget (lead call 2)

Root cause (F2): `tickUnguarded` wraps only the fine drain, the per-store
column slices and the build in the 2 ms deadline. Outside it: the top
`drainStoreEvents()`, the per-store `colStore.tickRetry` (retryErrored
iterates the whole `columns` map every tick), the per-store `hasLevel`
(`ResourceKey.create` + `ResourceLocation.tryParse`), the end-of-tick
`handBackWalks()` → `applyRequests` → `applyQueueRequests` → `publish()`
(rebuilds the masks map over all built keys and copies every column
status), and the `publish()` at the end of `tickBuildNanos` (inside the
measured buildNs). Busy windows measured 2.5–3.9 ms/tick and `other_ms`
0.96–1.02 ms/tick at query time — the run-12 average 3.0–3.5 and max 5–6.8.

Fix: every one of those items is inside the ONE 2 ms budget or spread
across ticks:

- `drainStoreEvents()` runs first inside the deadline (it is the first
  slice of the tick body; the deadline is computed before it).
- `columnStores` retry sweep: `retryErrored` keeps a cursor into a
  snapshot list of column keys and examines at most `RETRY_SWEEP_BATCH`
  (a fixed count, 64) columns per tick, wrapping round; columns examined
  are the only ones the slice touches, so an all-errored map is never
  walked in one tick. Every errored column is still revisited within
  ceil(n / 64) ticks (n = columns ever requested), far inside the retry
  interval.
- `hasLevel` is evaluated only for a store with queued work (already the
  case: the `continue` is before it for stores with no work — keep it), and
  the `ResourceKey`/`ResourceLocation` objects are cached per store key
  (built once on first pending work, not re-parsed every tick).
- The end-of-tick hand-back and the after-build/explicit publish: the
  hand-back loop is a time-boxed slice after the budgeted phases (it checks
  the deadline before each walk; a walk not reached is retried next tick —
  its `Requests` are durable and the walk re-posts as it waits); the
  publish is time-boxed the same way (a store whose publish was cut off is
  marked dirty and republished in the next tick's slice before any read of
  the store — a deferred publish is never lost, and the walk's wait on
  `changeGen` is unaffected because the publish happens on the next
  tick). `publish()` at the end of `tickBuildNanos` stays inside the build
  slice's measured buildNs (it is already inside the budget; what is added
  is that a publish that would exceed its slice is deferred as above).
- The accounting identity `drain + build + live + query + other == elapsed`
  stays; `other_ms` is the un-attributed remainder (fixed per-tick
  bookkeeping) and is near zero; `avg_ms <= 2.0` per active tick (the
  spec's `<= ~3 ms` allowance is withdrawn), measured live in run 13.

### 12h.3 The 400 + 50 ms deadline stays; a late walk answers its partial answer (lead call 3, APPROVED 2026-12-29 10:23Z)

Root cause (F3): the walk bound is 400 ms (`ROUTE_BOUND_MS` = the route's
configured `WORLD_QUERY_CAP_MS`) and the handler waits `startedNs + 400 +
WALK_OUTCOME_GRACE_MS (50)` = 450 ms before returning 503
(`BoundedWait.Timeout`). Rare/absent R64/R128 runs land at wall 434–453 ms,
so the deadline fires first and the handler returns 503. (1) and (2) remove
most of these: the walk now ends at the hit shell (well under 400 ms for a
near hit) and the tick no longer overruns its budget so the walk is not
pushed past its bound by unbudgeted tick work. Lead: keep the 400 + 50 ms
deadline; "A rare or absent block may still time out, but it must return its
best partial answer, not a 503, if the spec allows that. If the spec doesn't,
put it in the delta and flag it to me."

The spec (api-http "A 503 happens only when the walk produced no answer by
the handler deadline", bot-behaviors "The configured handler await is
enforced … never a 200 with a partial answer") does NOT allow it today;
this delta changes that rule and is FLAGGED to the lead for a decision:
when the handler deadline passes and the walk has no Outcome but has a
best partial answer (the innermost hit shell's answer, or the shells
walked so far), the handler answers 200 with that partial answer body and
stops the walk; a 503 is returned only when nothing was walked yet (no
partial answer). The walk publishes its partial answer as it runs (the
innermost hit shell's answer, or the shells walked so far) so the handler
can read it at the deadline without waiting. No timeout is widened; the
handler grace (50 ms) and the route bound (400 ms) are unchanged. If the
lead prefers no partial-answer rule, the 503 stays for a walk with no
Outcome at the deadline and this clause is dropped.

Lead decision (2026-12-29 10:23Z): APPROVED, as run-13 design point 3.
Condition: a partial body must say so explicitly (`"partial": true` with the
pending shells listed) so a caller never reads `nearest: null` in a partial
answer as "absent"; and bot callers (`MineBehavior` etc., the direct behaviour
path) must treat `partial` + `null` as "not found yet", not "none in range"
(they keep their scan fallback and never mark the extent complete or proved
empty). The 400 ms bound and 50 ms grace are unchanged. 12.5 implements this
together with the api-http and bot-behaviors deltas.

### 12h.4 Not in scope (unchanged from 12g.6)

No widening of `WALK_OUTCOME_GRACE_MS` (50 ms) or `ROUTE_BOUND_MS` /
`WORLD_QUERY_CAP_MS` (400 ms). No change to "never-generated =
finished-empty", the `"source": "saved"` marker, or the
server-thread-never-waits rule. The 2 ms budget stays ONE budget.

### 12h.5 Requirements (added to the bot-behaviors / api-http specs)

- **R-12h.1** (innermost hit shell): the walk stops at the end of the
  shell in which every target has a confirmed hit; later shells are not
  walked, queued or reported pending; the off-spawn R64 (-48, -300) case
  answers 25.5 blocks from the origin, `pending: false`; a near hit
  answers well under 400 ms.
- **R-12h.2** (whole tick body under one 2 ms budget): `drainStoreEvents`,
  the retry sweep (bounded batch per tick, cursor), the per-store
  `hasLevel` (only for stores with queued work, cached key), the hand-back
  loop and the publish slice run inside the one budget or carry over to the
  next tick; `avg_ms <= 2.0` per active tick; `other_ms` near zero.
- **R-12h.3** (flagged): a walk with no Outcome at the 400 + 50 ms handler
  deadline but with a partial answer returns 200 with it (never 503); 503
  only when nothing was walked yet. Pending the lead's decision.

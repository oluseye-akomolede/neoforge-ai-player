# World query: coarse-to-fine search over a compressed, multi-level world view

## Why

The owner picked **design 1 (coarse-to-fine)** on 17:36Z 12-19 from
`docs/world-query/research.md` (reviewer PASS at 49612a2, review 2aeb80b;
post-PASS errata at 4cf991d and 61ef02a).
The bots' own code should search a compressed, multi-level view of the world:
coarse levels first, fine detail fetched only where a coarse cell can hold
the target. The planner is not the consumer — it never gets a world summary;
it gets **answers** (for example "nearest `oak_log` at x, y, z, 23 blocks
away").

The research measured, on two live region files from the test server, what a
search costs under the candidate encodings (64³ cubes; medians over the
sampled cubes):

| encoding | median bytes | note |
|---|---:|---|
| `u16_raw` | 524,452 | does not fit any payload bound |
| `palette_raw` | 524,448 | |
| `rle` (full cube) | 10,066 | worst 37,947 |
| `lod8_rle` (k=8, 8³→1) | 232 | |
| `lod4_rle` (k=4, 4³→1) | 719 | |
| **coarse-to-fine search** | **coarse 37 B + fine 368 B = 384 B** (pooled 9-hit median) | per-cube ratio vs that cube's own `rle`: median **39.2×**, worst **4.6×**; `coal_ore` 6 hits median 484 B, `oak_log` 3 hits median 384 B |

The win is a capability, not a token saving: a behaviour can ask "where is
the nearest X within 64 blocks" and get the answer for a few hundred bytes
and well under a tick, where the current path (below) reads the world block
by block, one tick at a time, for a long time.

## What the current code does (read at 61ef02a)

- **`WideSearchBehavior`** (`src/main/java/com/sigmastrain/aiplayermod/brain/behavior/WideSearchBehavior.java`)
  — the existing *nearest-block search* path. It divides the area into 16×16
  XZ cells, each assigned round-robin to a bot (`bot (i % bot_count)`), and in
  each cell a **full Y column scan**, one block-state read per position, budget
  **2,048 reads per tick** (`BLOCKS_PER_TICK`, `:85`, loop `:277`). At radius
  512 a cell is 16 × 16 × 384 = 98,304 reads ≈ 48 ticks per cell. `cellsFor`
  (`:174-184`) lays out a **square** of 16×16 cells, not a disc: (2·512 + 1)
  / 16 rounded up = 65 per side → **65 × 65 = 4,225 cells** ≈ 202,800 ticks
  ≈ 0.2 million ticks of scan work (coarse estimate; the behaviour also paths
  the bot between cells). Shells escalate
  `32 → 64 → 128 → 256 → 512` (supplied radius is the starting shell, 512
  ceiling). Blocks are matched by `fuzzyMatch` (substring, ore-variant, edit
  distance); notable blocks are recorded into `ProgressReport` scan data.
- **`MineBehavior`** — the per-target mining search (`tickSearching`):
  alternating shell scan and column scan through `BlockScanCursor`, budget
  4,096 reads per tick (`BUDGET_BLOCK_READS_PER_TICK`, per the existing
  "Search scans MUST be budgeted per server tick" requirement).
- **`LocateBehavior`** — `/locate` structure lookup, not a block search; not
  touched.
- **`BotPlayer.getNearbyBlocks(5)`** — a 11³ scan, 2 per id, cached 40 ticks;
  used for the planner's terrain line, not a search.
- **`terrain_blocks`** (Postgres, `agent/terrain_db.py`) — `surface_scan`
  rows `(x, z, dimension)` → one surface y per column, written by the agent
  every 15 ticks within radius 12 of each bot. It is 2.5-D, surface only, and
  sparse; it is not the multi-level store.

So the first consumer is **`MineBehavior`'s block search** — the one the
trials show actually searches: the 12-17 trial batch on `eval-b24817a`
(craft_pickaxe ×5, mine_iron ×3, o1 ×2) contains **0 `WIDE_SEARCH`** plans;
the `MINE` directives (`{"kind": "MINE", "target": "minecraft:stone",
"count": "3"}`, then crafts) searched through `MineBehavior`'s budgeted
`BlockScanCursor` loop. `MineBehavior` calls the query first for its current
`SEARCH_RADII` radius and keeps the existing budgeted, resumable scan as
its fallback; **`WideSearchBehavior`** is the second caller (shell ladder),
same fallback. The planner and `terrain_blocks` are untouched.

## What the change does (this change: spec only, no code)

Adds the requirement **Coarse-to-Fine World Query** to the bot-behaviours
spec (new capability, ADDED) and states the query is consumed by bot code,
never sent to the planner. It fixes, in `design.md`:

- where the data is built (mod side, server thread, per-chunk) and how it is
  kept fresh when blocks change (chunk load/unload events plus a bounded
  event hook for block changes, plus a freshness stamp);
- the wire format and levels (coarse k=8 per-id occupancy bitmaps, optional
  k=4, fine RLE only of coarse-hit cells, zlib);
- the query API (`world_query` on the mod HTTP API, synchronous, bounded);
- byte and latency budgets for the whole search extent (128/256/512 as well
  as 32/64), with the measured 64³ medians as the reference;
- how a missing or unloaded chunk is answered (honest partial answer, never
  a false "absent"), including the rare-but-present target;
- a rough estimate in days split by part (in `design.md` §9).

## Behaviour changes

| | today | after |
|---|---|---|
| nearest-block search | cell-by-cell full-column sweep, 2,048 reads/tick, tens of thousands of ticks at radius 512 | one `world_query` over the full radius (all shells of `shellSequence` in one call): coarse mask + fine RLE of the hit cells; measured 384 B median / 1,587 B worst hit; radius 512 with 4 targets ≤ 278 KB of coarse masks worst case (81.3 KiB / 83,232 B all absent, 1,734 cubes), built in a ≤ 2 ms/tick background task, ≤ 50 ms per call |
| answer when the chunk is not loaded | scans loaded chunks only, cannot tell "absent" from "unloaded" | the answer names the cells that were **not loaded**; an absence claim covers only loaded cells |
| `WideSearchBehavior` path | the bot paths to each cell before scanning it | unchanged for the *found* block: the bot still paths to the reported position; the movement between cells is gone unless the query finds nothing and the behaviour falls back (design.md §8) |
| planner prompt | no change | no change — the query returns an answer string, not a world summary |

## Non-goals (out of scope for this change)

- **The dashboard 3-D/top-down chunk view and the glasses 576×288 mono
  top-down map.** Later consumers; the format is kept usable for them (the
  same coarse map and RLE cell payload can be rendered), but no rendering,
  no endpoint, no UI in this change.
- **`terrain_blocks`** and the planner's `blocks`/`entities`/`voxel` refresh
  — untouched. (`MineBehavior`'s block search IS a consumer, step 1 above.)
- **Entities.** `WideSearchBehavior` entity scans (`search_type=entity`) stay
  on the existing code path; the query is block-id only.
- **The planner.** No prompt change, no world summary anywhere.
- **Building the index for every chunk of the world** — only per-bot
  radius-limited cubes are built (design.md §3).

## Source facts (read before writing this, at 61ef02a)

- `WideSearchBehavior.java:85` `BLOCKS_PER_TICK = 2048`; `:277` the scan loop
  `while (blocksThisTick < BLOCKS_PER_TICK && !cellScanDone)`;
  `:280-282` `level.getBlockState(pos)` (called twice per position) and
  `BuiltInRegistries.BLOCK.getKey(...)` per non-air position;
  `fuzzyMatch` `:464`.
- `WideSearchBehavior.java:49` `SHELL_RADII = {32, 64, 128, 256, 512, 1024}`;
  `:50` `CELL_SIZE = 16`; `shellSequence` `:450-463` (supplied radius first,
  then ladder values up to the ceiling).
- `BlockScanCursor.java` — resumable `SHELL` / `COLUMN` enumeration, no MC
  types, used by `MineBehavior`.
- `BotPlayer.java:621-623` — the 40-tick refresh reads `blocks` (r=5),
  `entities` (r=16) and `voxel` (13×5×13 motion flags).
- `agent/agent.py:5498-5507` — every 15 ticks `api.surface_scan(name,
  radius=12)` → `terrain_db.store_scan(blocks, dim)`; `agent/terrain_db.py`
  PK `(x, z, dimension)`.
- `scripts/research/voxel_cube_sizes.py:288-352` `search_sizes` — the
  measured design B: coarse bool map `(size/k)^3` bit-packed zlib, then
  `enc_rle` of the full-resolution blocks of the coarse-hit cells in the
  nearest ring.

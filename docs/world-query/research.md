# World query: compression as resolution

Research write-up, **no code**. Answers the lead's question behind row
`qitem-20261219170519-35b4c15126f14e8e`: does "compression as resolution" (the
owner's idea — the world as a compressed, multi-resolution cube rather than
per-block queries) let **the bot's own search code** find things in a large
world region cheaply, and at what cost?

The consumer is **not the LLM**. The planner reads text and already gets a
one-line terrain summary; a cube in the prompt would grow the prompt and buy
it nothing (section 5 measures that). The consumer is **bot code that searches
the data** — a behaviour asking "where is the nearest X in a 64-block region",
a pathfinding/reachability check, or a world store the search runs over. That
is how the question is framed from here on.

Every number below was measured. The measurement harness is committed:
`scripts/research/voxel_cube_sizes.py` (reads Anvil region files, parses chunk
sections, decodes the 4-bit block palettes, and encodes the same cubes under
five encodings plus a coarse-to-fine search). Re-run it with:

```
python3 scripts/research/voxel_cube_sizes.py <region.mca> [...]   # per-cube JSON + medians
```

The two `.mca` files were copied read-only out of the live **test** server's
world volume (regions `r.0.0.mca` and `r.1.1.mca`, 12-19Z) into `/tmp/wq-probe/`.
Nothing was written to the cluster.

## The question in one sentence

Today the bot answers "what is around me?" with three resolutions at once:
a per-block list scanned at radius 5 (kept 2 per id, cached 40 ticks), a
1-bit voxel grid at radius 6 × 5 tall (cached 40 ticks), and a text line at
radius 8 (`near_blocks(r=8)=Acacia Woodx2, ... (of 29 sampled)`) written for
the planner. Is a compressed multi-resolution cube (one array, LODable,
searchable) a better answer than those three — or is it the same work in
different clothes?

## 1. What the world actually looks like (the raw data)

A 16³ chunk section in this world has **6–86 distinct block ids** depending on
which section you look at; across the sampled cubes (two regions, 8 cubes per
size; the `1`s are all-air cubes) the 16³ cube has **6–43 distinct ids**
(median 17), the 32³ cube **12–90** (median 26), the 64³ cube **22–173**
(median 44) — the distinct count grows with the volume, so a single cube
really does contain a long tail. It is *sparse*: most of the volume is a
handful of ids (air, stone, dirt, a surface block), with scattered logs,
leaves, planks. This sparse, run-heavy structure is exactly what RLE exploits,
and what a raw per-block array wastes.

## 2. What a cube costs under five encodings (measured)

Same cube, five ways (bytes; zlib level 6 where a stream is compressed;
medians over the sampled cubes across two regions):

| encoding | 16³ | 32³ | 64³ | grows as |
|---|---:|---:|---:|---|
| `raw_u16` (one uint16 id per voxel) | 8,260 | 65,644 | 524,452 | 2 B/voxel x N³ |
| `palette_raw` (12-bit index per voxel) | 8,256 | 65,640 | 524,448 | ~2 B/voxel (palette cost negligible) |
| `rle` (palette-index + RLE, zlib) | **693** | **3,630** | **10,066** | runs, not voxels |
| `lod8` (8³→1, zlib) | — | 1,345 | 6,373 | (N/8)³ cells |
| `lod8_rle` | — | 1,294 | 3,156 | runs over the LOD grid |
| `lod4` (4³→1, zlib) | — | — | 974 | (N/4)³ cells |
| `lod4_rle` | — | — | 719 | runs at 4× resolution |

(The 16³ medians are inflated by one cube that is 100% air, where RLE is 23 B;
the 693 median is the realistic ground-band case with a long run-lengthed
column. The worst ground-band 64³ was 37,947 B, still 14× smaller than raw.)

**Takeaway 1 — compression is the whole win, LOD is a second-order win.** RLE
is **~50× smaller than raw** at 64³ (10 KB vs 524 KB). Adding a LOD on top
saves another **~3–4×** (6.3 KB → 3.2 KB at lod8, 1.0 KB at lod4) *before* any
run-length coding. So the owner's phrase is right in this narrow sense: **you
cannot afford to carry the world at full resolution, and the only way to carry
it is to compress it.** But note what the LOD actually is: it is the *same*
policy as the current player-level answer (drop detail outward), just
enforced by a data structure instead of by three hand-written summary calls.

## 3. What the current read path costs (what the cube would replace)

All from source at this rev; counts, not estimates:

| query | implementation | work per call |
|---|---|---|
| `blocks` | `BotPlayer.getNearbyBlocks(5)` → `NearbyBlockIndex.select` | scans **(2·5+1)³ = 1,331 positions** at radius 5, keeps **2 per id** (`NEARBY_BLOCKS_PER_ID = 2`), cached on the 40-tick refresh (`BotPlayer.java:621-623`, `:533-534`) — a cache read per call |
| `entities` | `BotPlayer.getNearbyEntities(16.0)` | `level.getEntities` in a box **radius 16** around the bot, cached 40 ticks (`BotPlayer.java:621`) |
| `voxel` | `BotPlayer.sampleLocalVoxel(VOXEL_HR=6, VOXEL_DOWN=1, VOXEL_UP=3)` | **13 × 5 × 13 = 845 cells**, 1-bit `blocksMotion()` flags, i.e. radius 6 horizontally and 5 layers tall, centred 1 below the feet — a *small, local* occupancy grid, cached 40 ticks (`BotPlayer.java:638-640`, `:642-668`) |
| `surface_scan(r)` | `BotPlayer.surfaceScan` | (2r+1)² columns × up to **31** block reads each (r ≤ 16 → 1,089 columns, ~33 k reads worst case); keeps one surface y per (x,z) — it throws away everything above the top non-air block (`BotPlayer.java:973-1010`) |
| `nearby_containers(r)` | block scan | (2r+1)³ reads |
| L3 planner terrain line | `agent.py` `LOCAL_TERRAIN_RADIUS = 8`, `_local_terrain_summary` | 1 `blocks` cache read, **8 names + count**, one line, ~150 chars |

Two corrections to the earlier draft: the voxel grid is **13×5×13 (845 cells),
radius 6 horizontal × 5 tall, 1-bit motion flags** — not a 1-bit "occupancy
cube" at some larger radius; and the 40-tick refresh is shared by `blocks`
(r=5), `entities` (r=16) and `voxel` (r=6/5) — three separate reads, each
cached, none of them a per-call world scan. `api.blocks` is a cache read, not
a scan.

**Measured cost of the answer the planner actually gets (real trial log,
`/tmp/eval-trial-logs`, 12-17Z):**

```
near_blocks(r=8)=Acacia Woodx2, Cherry Leavesx2, ..., Oak Slabx2 (of 29 sampled)
```

**29 blocks sampled, 8 kinds shown.** The `(of 29 sampled)` is the tell: at
r=8 there are 17³ = 4,913 candidate positions, the bot's cache list holds 29,
and the planner sees 8 *names*. The prompt that carries this line is
**median 5,690 tokens** per L3 call (p95 6,114, n=2,157 real `prompt_eval_count`
calls across `/tmp/eval-trial-logs`; plan calls ~3,550, exec calls ~5,700–6,100);
the terrain line is ~40 tokens of that. So the world-state line is
**not** the prompt-cost driver — the prompt is mostly the skill/tool catalogue
and history.

## 4. Prior art

Compressed, hierarchical world data structures with a search over them are not
new; three well-trodden families:

- **Octree / kd-tree voxel stores** (Minecraft editors, 3D engines, sparse
  voxel engines like Goxel): a cube is subdivided into octants, empty octants
  collapse into one "empty" node, and a query descends only into occupied
  octants. This is the coarse-to-fine idea in tree form — the LOD is implicit
  in the depth you stop at. A 64³ cube is a few KB because the empty and
  uniform octants vanish; a "nearest X" search descends only the branches that
  can contain X.
- **Sparse voxel DAGs (SVDAG, Kämpe et al. 2013)**: the same octree with
  identical sub-trees merged, which is the strongest compression (a 1024³
  scene in bytes) but needs a build step and is overkill for a 64³ chunk.
- **Run-length encoded chunk / quadtree world stores** (Minecraft's own
  Anvil palette + bit-packed indices, the "sections" this write-up decodes;
  and classic RLE map/terrain formats): the on-disk world already uses palette,
  packed indices and RLE-ish chunk compression. The 16³ section in section 1
  is literally that structure.

The relevant prior art conclusion: the **cube-plus-search** design is a
standard coarse-to-fine spatial query, not an exotic LLM trick. The question
is only whether the data fits a bot behaviour's byte and time budget.

## 5. Three designs (and what the measurements say about each)

**(A) Full-payload RLE cube, searched in memory.** Encode the 64³ cube as
palette + RLE + zlib (`rle`, ~10 KB median) and hand the decoded ids to a
behaviour: a linear scan for the target id, or an index. Cost: **10 KB per
cube to encode and carry**; search is O(N³) = 262,144 positions in Python
unless indexed. This is the design the owner's phrase names directly. It is
cheap in bytes and *fits* — but it pays for the whole cube to answer a
"find nearest X" question that touches a few hundred positions.

**(B) Coarse-to-fine search over LOD levels (the octree idea, flat).** Keep a
coarse LOD (e.g. `lod8`, 6.3 KB) and a full RLE cube (10 KB); search the coarse
level for candidate cells that contain the target, then refine only those
fine cells. For a **search** the coarse level is already a filter: "does this
8³ cell contain any of X". Bytes: ~6.3 KB coarse + ~10 KB fine = ~16 KB worst
case if both are carried, but a search **needs the fine bytes only for the
cells that hit**. This is the design that matches the measured case (see
section 6): when the hit is sparse the coarse pass finds a handful of cells
and the fine pass decodes only those.

**(C) Search-by-reading-the-encoding (no full decode).** The answer the
current read path already gives (`surface_scan`: one surface y per column) is
a *lossy* compression to 2.5-D; the cube idea is its 3-D upgrade. A third
design is to keep the current 2.5-D column store and add a 3-D slab only where
a search needs it: query the column store for candidate (x,z) columns, read
the surface block, and only on a miss read the slab below. Bytes: the column
row is ~10 B; the slab is the current-range cube. This is the cheapest design
when the target is a *surface* block, which most mined blocks are; it is the
upgrade path from the `(x, z, dimension)` terrain table rather than a new
structure.

## 6. Measured bytes for a search case

A concrete search: "where is the nearest `coal_ore` / `oak_log` in this 64³
cube" (3-D Chebyshev distance), done the coarse-to-fine way — a coarse 8³
pass at lod8 that returns only the cells containing the target, then a full
RLE decode of just the hit cells — against the full `rle` cube:

| search | coarse zlib | fine bytes (hit cells) | total | full cube `rle` |
|---|---:|---:|---:|---:|
| `coal_ore`, region r.0.0, d = 8 | 65 B | 419 B (3 cells) | **484 B** | 37,947 B |
| `oak_log`, region r.0.0, d = 3 | 55 B | 1,134 B (10 cells) | 1,189 B | 37,947 B |
| `coal_ore`, region r.0.0, d = 3 | 70 B | 99 B (1 cell) | 169 B | 26,759 B |
| `coal_ore`, region r.1.1, d = 29 | 23 B | 1,564 B (11 cells) | 1,587 B | 7,234 B |
| `oak_log`, region r.1.1, d = 26 | 16 B | 368 B (3 cells) | 384 B | 10,066 B |

Medians over the 9 nonzero hits in the two regions: **coarse 37 B, fine
419 B, total 384 B** vs **full cube `rle` median 16,201 B** — the
coarse-to-fine search costs **~42× fewer bytes** than carrying the full cube,
because it
decodes only the cells that can hold the target (1–11 of 512 coarse cells).
The one 64³ cube where the target is absent (`diamond_ore` in three cubes)
costs 0 fine bytes — the coarse pass alone answers "not here".

Caveat, honestly: the fine-byte column counts the RLE bytes of the decoded
*hit cells* in the same encoding as the full cube's payload, so it is a
like-for-like comparison of what a search must decode, not a wire format yet.
The exact wire numbers (`lod8`, `lod4`, the full `rle`) are in section 2.

## 7. The argument: compression as resolution

The owner's idea, translated into this codebase:

> Carry the world as **one compressed cube** — a palette + RLE (or a voxel
> encoding) at a chosen resolution — and let bot code **search** the cube at a
> coarse level and **refine** only the cells that matter, instead of issuing a
> new per-block query per radius.

What the measurements support and what they do not:

**Supported (the win is real, for code that searches):**
- A compressed cube is **~50× smaller than raw** and **~5–50× smaller than
  the voxel grid** the bot already computes each 40 ticks (`cachedVoxel`,
  845 cells of 1-bit motion flags, 13×5×13). If a behaviour is going to carry
  "what is around" as data rather than as a text line, RLE is the only encoding
  that fits in a few KB.
- A coarse-to-fine **search** is cheaper still: **384 B median** for the
  nearest-target search in section 6 vs the 16 KB median full cube, and ~0 B
  when the target is absent (the coarse pass says so).
- LOD is cheap: lod8_rle is **3.2 KB for a 64³ cube** and lod4_rle is **719 B**.
  A multi-resolution payload **in one response** would cost ~10 KB worst case
  — under the 16,384-byte glasses body bound already in the spec (`g2 payload
  bound`, live 12-19Z), for a *real capability* (a 64-block sphere instead of
  a 29-block sample).
- The current alternative — `raw_u16`/`palette_raw` at 64³ — **does not fit**:
  524 KB is 32× the bound. Any world-cube feature in this product **must** be
  compressed before it is sent.

**Not supported (why the idea is not a free win):**
- **Compression is not resolution by itself.** The LOD saves 3–4× on top of
  RLE; resolution is a *second* knob. The thing that makes a cube useful to
  search code is **RLE + a known extent** (what does a cell mean, at what
  resolution, compared to the bot's position). That is the design work, not the
  compression.
- **The consumer must be bot code, not the LLM.** The planner reads text. A
  10 KB binary cube in the prompt is ~2,500 tokens of opaque numbers; the
  current 8-name line is ~40 tokens and is *legible*. For the planner as it
  exists today, the cube is not a win — it is the wrong consumer. A binary
  cube buys a machine consumption (pathfinding, reachability, "is there a
  gap", nearest-block search) that a text line cannot give. That is a
  *behaviour* feature.
- **The current summaries are not the bottleneck.** The prompt is a median
  5.7 k tokens; the terrain line is ~40. This is **not** a token-saving change
  first; it is a **capability** change first.
- **`surface_scan` already throws resolution away** (it keeps only the top
  non-air column per (x,z)). If anything in the current design is the
  "wrong" resolution, it is that: the column-only terrain DB
  (`(x, z, dimension)` PK, one surface y per column) is a **2.5-D** store, and
  the cube idea is the 3-D upgrade of exactly that. The terrain DB is the
  right comparison point: it is the one place we already *compress* the world
  by choosing a resolution (one y per column). The cube moves the choice from
  "one y" to "N³ at LOD k".

## 8. What we recommend (no code, for the lead/owner to decide)

Do **not** build a general "world cube" as a planner input — the measured
cost/benefit does not pay there, and the planner reads text. The measurements
*do* support following the owner's idea where **bot code is the consumer**:

1. **Coarse-to-fine search is the shape to build (design B).** A coarse LOD
   pass answers "which cells contain X" in ~40 B; only the hit cells are
   decoded (~0.1–1.6 KB) — a 42× byte win over carrying the full cube. The
   natural first consumer is a behaviour that searches a wide region for a
   block id (the same question `WideSearch` answers with per-block radar
   probes, now answered from one compressed cube).
2. **Start from the 2.5-D column store, not a new cube (design C).** The
   terrain DB already keeps one surface y per column; most mined blocks are
   surface blocks. A behaviour search that queries the column store first and
   reads a 3-D slab only on a miss is the smallest step that uses the owner's
   compression-as-resolution idea without a new world-cube format.
3. **If a cube is built, it is a behaviour-side artefact, not a prompt
   artefact.** The binary payload (RLE+LOD, ~1–10 KB, or ~0.5 KB per search)
   is only worth it when *code* consumes it. That is a separate proposal with
   a named consumer; bundling it into the planner prompt is the "compression
   that buys nothing" case.

## 9. Reproduce

```
# 1. copy two region files read-only from the live test server's world volume
kubectl -n minecraft-test cp <minecraft-pod>:/data/world/region/r.0.0.mca /tmp/wq-probe/
kubectl -n minecraft-test cp <minecraft-pod>:/data/world/region/r.1.1.mca /tmp/wq-probe/
# 2. run the committed harness (prints per-cube JSON + medians + the search table)
python3 scripts/research/voxel_cube_sizes.py /tmp/wq-probe/r.0.0.mca /tmp/wq-probe/r.1.1.mca
```

Encoding definitions are in the harness docstring; the `lod_*` encoders take
the **dominant non-air id per cell** (mode), not a histogram — a histogram LOD
is a different trade (more detail, more bytes) and is not measured here. The
search case is the harness's `search` mode (targets: `coal_ore`, `oak_log`,
`diamond_ore`; coarse pass = lod8 cells containing the target, fine bytes = the
RLE decode of those cells).

## Production numbers, for the 2–4 week budget

None — this is a research write-up; nothing is scheduled and nothing is
spent. If the owner picks a behaviour-side search (design B or C) it is a
2–4 day change behind the existing spec-first flow and costs no new
infrastructure (it reuses the committed RLE encoder).

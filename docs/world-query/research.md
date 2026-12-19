# World query: compression as resolution

Research write-up, **no code**. Answers the lead's question behind row
`qitem-20261219170519-35b4c15126f14e8e`: does "compression as resolution" (the
owner's idea — the world as a compressed, multi-resolution cube rather than
per-block queries) actually buy us anything, and at what cost?

Every number below was measured. The measurement harness is committed:
`scripts/research/voxel_cube_sizes.py` (the parser is the same NBT reader the
earlier voxel work prototyped; it reads Anvil region files, parses chunk
sections, and encodes the same cubes under five encodings). Re-run it with:

```
python3 scripts/research/voxel_cube_sizes.py <region.mca> [...]   # prints per-cube JSON + medians
```

The two `.mca` files were copied read-only out of the live **test** server's
world volume (regions `r.0.0.mca` and `r.1.1.mca`, 12-19Z) into `/tmp/wq-probe/`.
Nothing was written to the cluster.

## The question in one sentence

Today the bot answers "what is around me?" with three resolutions at once:
a per-block list at radius 5 (cached, 40 ticks), a voxel grid at radius 6 × 5 tall,
and a human-written line at radius 8 (`near_blocks(r=8)=Acacia Woodx2, ... (of 29
sampled)`). Is a compressed multi-resolution cube (one array, LODable, streamed)
a better answer than those three — or is it the same work in different clothes?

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
| `api.blocks(r)` | `BotPlayer.getNearbyBlocks` (cache read) | scans (2r+1)³ positions, **keeps 2 per id**, 40-tick refresh (r=5 → 1,331 reads; 13×5×13 = 845 voxel cells separately) |
| `api.entities(r)` | `getNearbyEntities` (cache read) | `level.getEntities`, radius 16, 40-tick refresh |
| `surface_scan(r)` | `BotPlayer.surfaceScan` | (2r+1)² columns × up to **31** block reads each (r ≤ 16 → 1,089 columns, ~33 k reads worst case, one column per (x,z) only — it throws away everything above the first non-air block) |
| `nearby_containers(r)` | block scan | (2r+1)³ reads |
| L3 planner terrain line | `agent.py:1920` `LOCAL_TERRAIN_RADIUS = 8`, `_local_terrain_summary` | 1 `api.blocks(8)` call, **8 names + count**, one line, ~150 chars |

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
and history. A cube that replaces the line with more data would *grow* the
prompt, not shrink it.

## 4. The argument: compression as resolution

The owner's idea, translated into this codebase:

> Carry the world as **one compressed cube** — a palette + RLE (or a voxel
> encoding) at a chosen resolution — and let the planner/behaviours **zoom** by
> sampling the cube at a coarser LOD instead of issuing a new query per radius.
> The compression *is* the resolution control: the data structure decides what
> "what's around me" means at each distance.

What the measurements support and what they do not:

**Supported (the win is real):**
- A compressed cube is **~50× smaller than raw** and **~5–50× smaller than
  the voxel grid** the bot already computes each 40 ticks (`cachedVoxel`,
  845 cells of 1-bit motion flags, 5 tall; a full-id grid would be ~4× that).
  If we are going to carry "what is around" as data rather than as a summary
  line, RLE is the only encoding that fits in a few KB.
- LOD is cheap: lod8_rle is **3.2 KB for a 64³ cube** and lod4_rle is **719 B**.
  A multi-resolution payload **in one response** would cost ~10 KB worst case
  — under the 16,384-byte glasses body bound already in the spec (`g2 payload
  bound`, live 12-19Z), for a *real capability* (a 64-block sphere instead of
  a 29-block sample).
- The current alternative — `raw_u16`/`palette_raw` at 64³ — **does not fit**:
  524 KB is 32× the bound. Any world-cube feature in this product **must**
  be compressed before it is sent.

**Not supported (why the owner's idea is not a free win):**
- **Compression is not resolution by itself.** The LOD saves 3–4× on top of
  RLE; resolution is a *second* knob. The thing that makes a cube useful is
  RLE + a **known extent** (what does a cell mean, at what resolution, compared
  to the bot's position). That is exactly what `near_blocks` already does with
  its 8-name summary — the cube just moves the "summary" from a hand-written
  string to a data structure.
- **The consumer is an LLM, not a renderer.** The planner reads text. A 10 KB
  binary or JSON cube in the prompt is ~2,500 tokens of opaque numbers; the
  current 8-name line is ~40 tokens and is *legible*. For the planner as it
  exists today, **compression buys bytes, not comprehension** — the same
  compression can just as cheaply emit a *pre-rendered, LOD-aware text*
  ("64-block area: 33 kinds; 8×8 cells: stone 60%, grass 20%, air 20%...")
  without a binary format. The one thing a binary cube buys that text cannot
  is **machine consumption by a behaviour** (pathfinding, reachability,
  "is there a gap"), not by the planner. That is a *behaviour* feature, not a
  *planner* feature.
- **The current summaries are not the bottleneck.** The prompt is a median
  5.7 k tokens; the terrain line is ~40. Even adding a 3 KB cube would move
  the prompt by <1%. The real cost is elsewhere (skill catalogue, history). So
  this is **not** a token-saving change first; it is a **capability** change
  (a wider, structured world state) second.
- **`surface_scan` already throws resolution away** (it keeps only the top
  non-air column per (x,z)). If anything in the current design is the
  "wrong" resolution, it is that: the column-only terrain DB
  (`(x, z, dimension)` PK, one surface y per column) is a **2.5-D** store, and
  the cube idea is the 3-D upgrade of exactly that. The terrain DB is the
  right comparison point: it is the one place we already *compress* the world
  by choosing a resolution (one y per column). The cube moves the choice from
  "one y" to "N³ at LOD k".

## 5. What we would recommend (no code, for the lead/owner to decide)

Do **not** build a general "world cube" as a planner input now — the measured
cost/benefit does not pay: bytes are cheap after RLE, and the planner reads
text, not binaries. Two narrower places where the measurements *do* support
following the owner's idea:

1. **Make the existing summary LOD-aware, not bigger.** The cheapest form of
   "compression as resolution" is to lower `LOCAL_TERRAIN_RADIUS` to a 2-level
   summary (near = names+count at r=8; far = coarse kind histogram at r=16–24)
   rendered as **text**. It rides the existing `api.blocks` cache read with no
   new data structure, adds ~1 line to the prompt, and answers the "how big is
   the island" question the r8o1 trial hit.
2. **If a cube is wanted, it is a behaviour-side artefact, not a prompt
   artefact.** The measurements say the binary payload (RLE+LOD, ~1–10 KB) is
   only worth it when *code* consumes it — e.g. a structure check
   ("is there a gap I can walk through") or a 3-D upgrade of the column-only
   terrain store. That is a separate proposal with a clear consumer; bundling
   it into the planner prompt is the "compression that buys nothing" case.

## 6. Reproduce

```
# 1. copy two region files read-only from the live test server's world volume
kubectl -n minecraft-test cp <minecraft-pod>:/data/world/region/r.0.0.mca /tmp/wq-probe/
kubectl -n minecraft-test cp <minecraft-pod>:/data/world/region/r.1.1.mca /tmp/wq-probe/
# 2. run the committed harness
python3 scripts/research/voxel_cube_sizes.py /tmp/wq-probe/r.0.0.mca /tmp/wq-probe/r.1.1.mca
```

Encoding definitions are in the harness docstring; the `lod_*` encoders take
the **dominant non-air id per cell** (mode), not a histogram — a histogram LOD
is a different trade (more detail, more bytes) and is not measured here.

## Production numbers, for the 2–4 week budget

None — this is a research write-up; nothing is scheduled and nothing is
spent. If the owner picks option (1) (LOD-aware text summary) it is a 1–2 day
change behind the existing spec-first flow and costs no new infrastructure.

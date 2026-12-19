# REVIEW — research rework: world-query compression-as-resolution `c0afabf`

**Verdict: CHANGES NEEDED.** Docs-only write-up; the `lod8` row is measured at
k=2, not k=8, which makes the headline LOD takeaway false; section 6's median
prose and "absent in three cubes" misstate the harness's own summary; and
section 1's distinct medians match no convention the harness prints.

Scope: `a2f9d93..c0afabf` = `docs/world-query/research.md` (+303/-73 across the
pair) and `scripts/research/voxel_cube_sizes.py` (+130 lines). No code outside
`scripts/research/`. Harness re-run at the rev on `/tmp/wq-probe/r.0.0.mca` and
`r.1.1.mca` (both still present): rc 0, 44 lines, summary reproduced below.

## Blockers

### B1 — `lod8` is measured at k=2, not k=8; every LOD number in sections 2 and 7 is the wrong LOD

`measure()` calls `enc_lod(ids, size, 2)` for `lod8` and `enc_lod(ids, size, 4)`
for `lod4` (harness lines 348–351). `lod_apply(ids, size, k)` builds
`(size//k)^3` cells, so `k=2` over a 64³ cube is a 32³ grid of 32,768 cells —
`lod8` is really a **2³→1** mip, not 8³→1.

Measured at the rev on the same 6 ground 64³ cubes (calling `enc_lod` with
k=2, 4, 8 directly): k=2 (what `lod8` is) gives 4,909–12,804, median 6,373
(the doc's value); k=8 (true 8³→1) gives **112–439, median 258.5**; k=8 with
RLE gives 93–482, median **277.5**. k=4 (what `lod4` is) gives 535–2,172,
median 1,146.5. On the doc's own 6,373 cube (r.1.1.mca [32,48,32]):
k=2 → 6,373; k=8 → **219**; k=2 RLE → 3,156; k=8 RLE → **232**. So:

- The doc's section 2 LOD row (`lod8 (8³→1, zlib)` 1,345 / 6,373; `lod8_rle`
  1,294 / 3,156) is labelled 8³→1 but is 2³→1.
- True 8³→1 over the same 6 ground 64³ cubes: `lod8` 112–439, median **258.5**;
  `lod8_rle` 93–482, median **277.5**. The doc's 6,373 is ~25× the real number.
- k=8 `lod8` and `lod8_rle` are about equal (258.5 vs 277.5): at 8³→1 zlib
  already flattens the id stream, so RLE adds nothing — the opposite of what
  the k=2 row shows (6,373 → 3,156).
- "LOD saves 3–4× (6.3 KB → 3.2 KB at lod8, 1.0 KB at lod4) *before any
  run-length coding*" is not what the numbers say. The 6.3→3.2 step is
  `lod8`→`lod8_rle` at k=2 (zlib of the same grid, then RLE of it) — that is
  run-length coding, and it is 2.0×, not 3–4×. Against RLE `10,066`, true
  `lod8_rle` is 277.5 (36×), not 3.2 KB (3.2×). **Takeaway 1's "LOD is a
  second-order win, saves another ~3–4×" and the "LOD is cheap: lod8_rle is
  3.2 KB" bullet are artifacts of the k=2 mislabel.**
- `enc_lod`/`enc_lod_rle` also compress `bytes(str(lod), "utf-8")` — a Python
  repr of full `minecraft:stone` names, not a palette-index stream like
  `enc_rle`. So the LOD numbers are not the same encoding as the `rle` column
  they are compared to, which is the comparison the takeaway makes.
- `lod4` (k=4) is correct: 4³→1 on 64³ = 16³ cells, 974 = the doc's value.
- The same k=2 numbers are reused in section 5 design (B) ("`lod8`, 6.3 KB",
  "~6.3 KB coarse + ~10 KB fine = ~16 KB worst case") and in section 7
  ("lod8_rle is 3.2 KB for a 64³ cube"): all of lines 61–62, 72, 151, 154, 219
  need the k=8 values.
- The search section's coarse map is a *different* grid: `search_sizes(...,
  k=8)` (its default) builds an occupancy bitmap over (64/8)³ = 512 cells, so
  the search's "coarse pass = lod8 cells" is true only in the 8³ sense — the
  `lod8` column it cites is the k=2 (32³) encoding. After B1 the two must be
  made to agree (either the search uses k=2 like the column, or the column
  becomes k=8). The ring math is a cell-count argument and is unaffected.

Also section 3's "the same 40-tick refresh is shared by blocks (r=5), entities
(r=16) and voxel (r=6/5)" is right (`BotPlayer.java:621-623`), and the voxel
numbers (13×5×13 = 845, 1-bit, radius 6×5, centred 1 below feet,
`BotPlayer.java:638-640`, `:642-668`) are right. The docs' `LOCAL_TERRAIN_RADIUS
= 8` and the `(of N sampled)` format also check out (`agent.py:1920`,
`:1961-1962`). Fix B1 by measuring k=8 (and state the LOD cell size in the
row), and rederiving Takeaway 1 and the section 7 LOD bullet from that.

### B2 — section 6's medians and "absent in three cubes" prose misstate; the five table rows themselves are exact

All five rows of the search table match the harness to the byte (r.0.0 [32]
coal 65/419/484, oak 55/1,134/1,189; r.0.0 [192] coal 70/99/169; r.1.1
[192] coal 23/1,564/1,587; r.1.1 [32] oak 16/368/384), and column 5
(`full cube rle`) is each row's own cube (`37,947`, `26,759`, `7,234`,
`10,066`). But two sentences under the table are wrong:

- "Medians over the 9 nonzero hits … **coarse 37 B, fine 419 B, total 384 B**"
  — the harness's own summary line is `coarse_z median=41 fine_rle median=419
  total median=484`. The per-target lines are `coal_ore n=6 coarse_z median=41,
  fine_rle 419, total 484` and `oak_log n=3 coarse_z 37, fine_rle 368, total
  384`; "coarse 37 / fine 419 / total 384" mixes the oak coarse and total
  with the coal fine. The pooled 9-hit medians are coarse 41, fine 419,
  total 484 — say that (or give the harness's two lines).
- "The one 64³ cube where the target is absent (`diamond_ore` in three
  cubes)" — `diamond_ore` is absent from **all 8** sampled 64³ cubes (the
  harness summary: `search diamond_ore  no hits in any sampled cube`), not
  three. Reword to "absent from all 8 sampled cubes".
- Minor: "1–11 of 512 coarse cells" is right (hit_cells 1…11; 512 = 8³).

### B3 — section 1's distinct-id medians do not match the harness output

The harness prints no distinct median at all (the summary loop at lines
397–403 covers only the encoding keys), so these numbers are hand-computed.
From the re-run (8 cubes per size, 2 of them all-air `distinct=1`):

| size | doc says | measured at rev (8 cubes incl. 2 all-air, distinct=1) |
|---|---|---|
| 16³ | 6–43 (median 17) | all: 1,1,6,8,16,18,19,43 → `sorted[n//2]` 16, `statistics.median` 12; 6 ground: 6,8,16,18,19,43 → median 18 (`sorted[n//2]`) / 17.0 (`statistics.median`) |
| 32³ | 12–90 (median 26) | all: 1,1,12,20,26,33,33,90 → `sorted[n//2]` 26, median 23; 6 ground: 12,20,26,33,33,90 → 33 / 29.5 |
| 64³ | 22–173 (median 44) | all: 1,1,22,33,40,46,49,173 → `sorted[n//2]` 40, median 36.5; 6 ground: 22,33,40,46,49,173 → 46 / 43.0 |

The doc's 17 / 26 / 44 match no convention on the measured set except 16³
ground-only `statistics.median` = 17.0; the harness prints no distinct median
at all. Whichever convention is intended, state it and print it (add distinct
to the summary loop) so the reader gets it from the run rather than hand
arithmetic. Minor: the text says "the 16³ medians are inflated by one cube
that is 100% air" — there are two all-air cubes at 16³ (one per region), and
the `distinct=1` values are 1,1 not one value.

## Non-blocking

1. **Older-draft facts not rechecked in the rework but stated as measured**:
   the prompt stats — "median 5,690 tokens per L3 call (p95 6,114, n=2,157
   real `prompt_eval_count` calls across `/tmp/eval-trial-logs`; plan calls
   ~3,550, exec calls ~5,700–6,100)" — were not re-derived this round (the
   log dir has no JSON files at hand; they are the kept earlier figure from
   the lead's own count). The framing is right and the log line matches
   `agent.py:1961-1962`'s format, so this is fine as a kept figure, but say
   "kept from the earlier count" so the rework does not claim it re-measured.
2. Section 3 table row `nearby_containers(r)` says "block scan"; `nearby_containers`
   is capped to `<= 16` in the API (`HttpApiServer.java:1541-1543`) — say
   "capped at 16" so the cost row is honest.
3. "A 10 KB binary cube in the prompt is ~2,500 tokens" is a reasonable
   bpe guess for base64-ish, fine; but the table's `rle` 10 KB is the
   *ground-band* median, the worst is 37,947 — say "~10 KB median, worst
   ~38 KB" where the 16 KB bound comparison is made (line 220 uses "~10 KB
   worst case", which 37,947 contradicts; the 16 KB bound comparison should
   use the worst case or say the bound is per-response and the median is one
   cube).

## Verified and correct (do not touch)

- `blocks` = `getNearbyBlocks(5)` → `NearbyBlockIndex.select` over a
  (2·5+1)³ cube, `NEARBY_BLOCKS_PER_ID = 2`, cached at tick 621–623, refreshed
  every 40 ticks at `BotPlayer.java:533-534`; `api.blocks` handler is
  `bot.getCachedBlocks()` (`HttpApiServer.java:641`) — a cache read, not a
  scan. Exact.
- `entities` radius 16 (`BotPlayer.java:621`), `surfaceScan` `(2r+1)²` columns
  down from `cy+10` to `cy-20` = 31 reads, capped at 16 in the handler
  (`HttpApiServer.java:1533`), `BotPlayer.java:976-1010`. Exact.
- Voxel: `VOXEL_HR=6, VOXEL_DOWN=1, VOXEL_UP=3` (`BotPlayer.java:638-640`),
  13×5×13 = 845 cells, `blocksMotion()` 1-bit, centre 1 below feet. Exact.
- Search-case table rows match the harness to the byte (five rows above);
  `diamond_ore` absent from all 8 sampled cubes; harness summary medians
  coal_ore n=6: coarse_z 41, fine_rle 419, total 484; oak_log n=3: coarse_z
  37, fine_rle 368, total 384; full cube rle median 16,201 (the doc's
  "~42×" is 16,201 / 384).
- §2's encoding table (except the LOD rows) matches the harness to the byte;
  16³ rle 693, 32³ 3,630, 64³ 10,066; u16 8,260/65,644/524,452; palette
  8,256/65,640/524,448; 524,452 = 32× the 16,384 bound is right.
- `grid_data` file references, harness run rc 0, 44 output lines.
- Prior-art section (SVDAG Kämpe et al. 2013 — valid; octree/kd-tree; RLE
  chunk stores) — literature-accurate.
- Design C compares to the `terrain_blocks` table `(x, z, dimension)` PK with
  one surface y per column (`agent/terrain_db.py:13-22`), and the
  `surface_scan` feed at `agent.py:5502` radius 12 — exact.
- WideSearch "answers with per-block radar probes": `find_blocks` →
  `bot.findBlocks(block, radius, max)` (`HttpApiServer.java:1217-1228`), and
  `WideSearchBehavior` expands in shells (`WideSearchBehavior.java:108-118`).
- The framing change ("consumer is bot code, not the LLM") is carried through
  the document; no remaining sentence makes the planner the consumer.

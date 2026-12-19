# Review — world-query research rework at `49612a2`

Row: `qitem-20261219172756-12e7886de07e006b` — Research re-review world-query at `49612a2`.
Verdict: **PASS** (with three non-blocking notes, see below).

Rev reviewed: `49612a2` (parent `c0afabf`, which itself was the CHANGES NEEDED rework at
`qitem-20261219172156-89e5d8bc742a0ed0`). Branch `minecraft-wt-deepseek`.

## Diff

`a2f9d93..49612a2` = two commits:

- `c0afabf` — rework of the research doc for the bot-code consumer (prior art, designs, search
  case); adds the search-mode harness.
- `49612a2` — fixes for my round-1 blockers: true k=8/k=4 LOD columns, pooled search medians,
  distinct-id convention.

Files touched: `docs/world-query/research.md` and `scripts/research/voxel_cube_sizes.py` only.
No agent, Java, or deploy code; no live spec. Tree clean at commit.

## Round-1 blockers — all three closed

I re-ran the revised harness on the same two region files (`/tmp/wq-probe/r.0.0.mca`,
`r.1.1.mca`; rc 0). Every number I checked below is from that run at `49612a2`.

### B1 — LOD measured at true k=8 (was k=2) — **closed**

`measure()` now calls `enc_lod(ids, size, 8)` for `lod8` / `lod8_rle` and `k=4` for `lod4` /
`lod4_rle` (harness `:365-368`), with `k=8` only for `size >= 64`. Measured 64³ medians:

| encoding | median | range |
|---|---:|---:|
| `rle` | 10,066 | 25–37,947 |
| `lod8` (k=8, palette-index + zlib) | 83 | 14–156 |
| `lod8_rle` (k=8) | 232 | 32–482 |
| `lod4` (k=4) | 325 | 26–946 |
| `lod4_rle` (k=4) | 719 | 33–2,191 |

The doc's §2 table, Takeaway 1, §5 design B and §7 "LOD is cheap" all match these. The old
`3.2 KB` figure is gone from the doc; the k=2 mislabel is called out in the text. The claim
that the LOD columns are a palette-index stream like `rle` (not the Python `str` repr) is
true: `enc_lod` uses `_palette_bytes`, `enc_lod_rle` is the same plus `rle_encode` before
zlib. The doc's "~40× smaller than the RLE cube" is approximate on the median (10,066 / 232
≈ 43×) and holds. `—` for 16³/32³ is correct (k=8 needs 64³).

### B2 — search-case prose and table — **closed**

Harness summary at the rev (reprised from my run, identical to the doc's §6 table):

- `coal_ore` n=6 hits: coarse median 41, fine 419, total 484
- `oak_log` n=3 hits: coarse 37, fine 368, total 384
- `diamond_ore`: no hits in any of the 8 sampled cubes

Per-cube rows in the doc check out against my run: `oak_log` in `r.1.1 [32,48,32]` coarse 16 /
fine 368 / total 384; worst hit `coal_ore` 1,587 B (cube RLE 7,234); `coal_ore` median 484,
`oak_log` 384; "absent costs 12 B". §7's "~33× / ~42×" is 16,201/484 and 16,201/384.

### B3 — distinct-id medians — **closed**

The doc now quotes the ground-only `statistics.median` (17.0 / 29.5 / 43.0) and the all-cubes
`sorted[n//2]` (16 / 26 / 40), and the harness prints both conventions in its distinct-id line
(harness `:423-427`). Matches my run:
`size=16 distinct all: sorted[n//2]=16 statistics.median=12.0 … ground-only statistics.median=17.0`.

## Non-blocking notes (not grounds to hold the row)

1. **§6 "pooling all 9 nonzero hits gives coarse median 41 B, fine median 419 B, total median
   484 B"** — this is a hand-pooled claim, not what the harness prints. The harness prints
   per-target medians (`coal_ore` n=6 and `oak_log` n=3). I computed the pooled 9-hit medians
   myself: coarse **37**, fine **368**, total **384** (`sorted[n//2]` and `statistics.median`
   agree at n=9). The doc's pooled figures (41 / 419 / 484) are the `coal_ore` row, not a
   pooling of all nine hits. Suggested fix: state the pooling method exactly, or quote the
   per-target rows only. Nothing downstream in the doc depends on the pooled figure (the
   table's per-target numbers are right).
2. **"the harness prints both conventions in its distinct-id line"** — the harness prints
   `sorted[n//2]` for the *all-cubes* set only and `statistics.median` for both sets; the
   ground-only `sorted[n//2]` is not printed. The sentence is close enough to true for the
   two figures quoted, but it slightly overstates what the line carries.
3. **§4 prior art, "A 64³ cube is a few KB"** — no measurement cited for an octree; the
   measured `rle` median is 10 KB and the worst 37,947 B. Treat as a qualitative prior-art
   statement, not a measured claim; consider adding "typically" or dropping the number.

## Verified and correct (all at `49612a2`)

- **Harness re-run:** `python3 scripts/research/voxel_cube_sizes.py /tmp/wq-probe/r.0.0.mca
  /tmp/wq-probe/r.1.1.mca` → rc 0, 44 lines of output. All §2 table rows, §6 table rows and
  §1 distinct ranges reproduce.
- **Source counts (§3), by cite:** `BotPlayer.java:621-623`, `:533-534` (`NEARBY_BLOCKS_PER_ID =
  2`, 40-tick cache), `:638-640`, `:642-668` (voxel 13×5×13 = 845, 1-bit `blocksMotion`),
  `:973-1010` (`surfaceScan`, one y per column), `HttpApiServer.java:1541-1543` (containers
  capped at 16), `agent/agent.py:1920` (`LOCAL_TERRAIN_RADIUS = 8`), `:1922`/`:1961`
  (`_local_terrain_summary`), `agent/terrain_db.py:13-22` (one surface y per column).
- **Search implementation:** `search_sizes(ids, size, target, k=8)` — the coarse pass is a
  per-target occupancy bitmap at k=8 cells, not a dominant-id LOD; the doc says so in §5 B
  and §6. Default `k=8` is consistent with the §6 text ("coarse 8³ pass").
- **Validation:** no spec or change touched; nothing to validate. Code compiles (`py_compile`
  clean via the run).
- **Earlier draft's "hardcodes / three cubes" language** is gone; the diamond_ore wording now
  matches the run ("no hit in any of the 8 sampled cubes").

## Verdict

**PASS.** All three round-1 blockers are fixed against my own re-run; the remaining notes are
editorial suggestions the builder may take or leave.

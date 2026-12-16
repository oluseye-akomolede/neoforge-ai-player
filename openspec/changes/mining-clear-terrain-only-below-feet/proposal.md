# mining-clear-terrain-only-below-feet

## Why

o1 x5 on eval-8883acd (image `511ff5df`, mod_set_hash `0b0a5bdf`, 12-16 11:49Z–12:20Z)
got **0/5 PASS** after `clear-collects-drops-for-mining-order` landed. The collect
marker worked 5/5 and the drops reached the inventory 5/5 (748 / 748 / 86 / 86 / 176
items counted as `items_collected`, equal to the world check's end inventory), but
the grade is still "mined items rose by 0 (need >= 16); gained: none", because
`world_check` counts only the `MINING_DROPS` set (cobblestone, stone, deepslate, ores,
dirt, sand, gravel, andesite, diorite, granite) and the drops were all wood, planks,
stone bricks and other build material.

The clear volume was a 16x16 box anchored at the bot's feet cell (y=118), extending
**upward only** (y 118..125 for height 8; y 118..121 for height 4). The eval world is
`level-type: normal`, `seed 20261130`, `GENERATE_STRUCTURES=true`, `SPAWN_NPCS=true`:
the bot spawns inside a village (spruce_planks, stone_bricks, acacia_wood,
stripped_oak_wood, lanterns, books, chains, slabs/stairs/fences) with a cherry grove
(cherry_log, cherry_leaves, cherry_sapling, sticks) next to it. The upward box is the
village and the treetops, never the ground. So clearing more, or collecting the drops
it already collects, can never reach the graded terrain: the box has to go where the
natural terrain is.

## What changes

A clear done on behalf of a mining-type order (the promoted `clear_area` reading — the
same discriminator the collect mark uses, never order text) is marked as a
**mining clear**:

1. **Anchored at the terrain surface, reaching below it.** A mining clear's volume
   is anchored where the natural terrain is: the mod finds the **per-column terrain
   surface** at execution time (each of the 256 footprint columns digs down from the
   feet, first natural-terrain cell within 8 layers, from the same vanilla tags the
   terrain boundary uses) and sweeps each column from its own surface: `S(x, z) -
   depth_below + 1 .. S(x, z) + height_up`. A single highest-cell surface is not
   used — the probe found 5 stray terrain cells in y 115..121 (3 stone, 2 dirt) over
   the ground at y 113, and any one of them would lift a max-of-footprint surface
   back above the ground. The eval world's spawn is on a cherry canopy at y 118
   with the ground at y 113: the measured 16x16 patch holds only **5** terrain
   blocks in the o1 box y 115..121 and **2015** in y 105..126 (probe row
   `4ea2a2dc`), so a feet-anchored box can never reach the o1 bar. The bot is
   teleported clear of the footprint before its own clear runs (the same
   attended-position rule every BUILD already uses: `BuildBehavior.start` teleports
   the bot to `origin - 2`). One volume model, applied on both sides and in the mod:
   **the directive origin is the box minimum** for a plain clear and for an
   order-named box, `extra.height` is the box's own height (the reading's upward
   height plus `depth_below` at synthesis; the order box's own height as-is after an
   order snap), and the mod sweeps exactly `extra.height` layers upward from the
   origin (a synthesised mining clear: per column from its surface `S(x, z)`:
   `S(x, z) - depth_below + 1 .. S(x, z) + height_up`, with the reported box
   `y0 = min S(x, z) - depth_below + 1 .. y1 = max S(x, z) + height_up`). On
   flat ground every `S(x, z)` equals one surface and the bounding box is the
   single-layer `S - depth_below + 1 .. S + height_up` — when the feet stand on
   the ground (`S` = feet − 1) this is exactly the feet-anchored box (feet 112,
   S 111: sweep 109..115, the same layers as today). The downward extent is the new key
   `extra.depth_below` (never `extra.depth`, which is and stays the z-extent),
   counted down from the column surface the mod found for a synthesised mining clear
   (a hint for an order box). The bot's real feet y is carried explicitly as
   `extra.feet_y`, set at synthesis, and is the only source of the teleport y — never
   `origin.y + depth_below`, which stops being the feet cell once an order box moves
   the origin (an order box 40..55 with the feet at 64 would land the bot at 48,
   underground inside the box it is clearing) and never the surface either. The
   completion criterion is the mod's reported count `terrain_left` (natural-terrain
   blocks left in its per-column sweeps) == 0 — never the bounding box of the
   sweeps and never the pre-surface feet anchor. A plain
   clear (`clear_area` task, building pocket) keeps today's
   feet-cell upward-only anchor and teleports to `dy`.
2. **Natural terrain only.** A mining clear removes only natural terrain blocks —
   the vanilla ground-only tags (`base_stone_overworld`, `base_stone_nether`, `dirt`,
   `sand`, the eight per-ore tags) plus three loose ground blocks that have no
   ground-only tag (`gravel`, `soul_soil`, `clay`, by block-id equality), the same
   family of blocks as the o1 grade's `MINING_DROPS` drops —
   and leaves built or planted blocks (planks, stone bricks, books, lanterns, wood
   stripped by a player, placed slabs/stairs/fences) standing. The volume may straddle
   a build: the terrain cells in it are removed, the rest stay, and the clear
   completes on the terrain cells. `sculk_replaceable_world_gen` must NOT be the
   boundary: it contains built blocks (`deepslate_bricks`, `deepslate_tiles`).
3. **Verification follows the boundary.** A mining clear's completion criterion is
   the mod-reported `terrain_left == 0`: the count of natural-terrain blocks the mod
   finds left in its per-column sweeps `S(x, z) - depth_below + 1 .. S(x, z) +
   height_up` (never the bounding box that spans them — a stray cell puts the
   bounding box at 111..119 while that column swept 114..119, and a bounding-box
   criterion would stay False forever). It is NOT "every cell of the box is air" — the built cells
   in the swept cells are meant to stay. A plain clear keeps the whole-volume air
   criterion.
4. **Still bounded.** The same caps (`size <= 16`, `height <= 8`, `depth_below <= 8`)
   and the per-tick cap (`CLEAR_BLOCKS_PER_TICK = 16`); the downward extent is a new
   field with its own cap, clamped the same way. The order-named-volume snap
   matches `size` and the box's `height` against the order's box, takes the order
   box as-is, and re-derives `depth_below` from the bot's feet as a hint. No world
   scan beyond the volume.

It also amends, for promoted `clear_area` readings only, two statements in the
unarchived `clear-area-exec-time-rewrite` change: its "upward only / the cells below
the feet cell are not in the volume" anchor, and its scenario that "every cell of the
volume is verified clear". Both stay true for a plain clear; a mining clear is the
exception this change defines.

## Non-goals

- Not a new blueprint, a new `clear_area` synthesis, or a change to the `o1` task.
- Not a change to plain clears (`clear_area` task, building pockets): their grading
  (all cells of the box air) and no-drops behaviour stay exactly as they are.
- Not a change to the worlds — the terrain-only boundary is what makes the mining
  clear work on a world with builds in it; it does not move them.

## Evidence

| trial | clear | height | blocks removed | `items_collected` | mined delta | inventory composition |
|---|---|---|---|---|---|---|
| o1o1 | planner's own | 8 | 727 | 748 | 0 | 170 spruce_planks, 158 stone_bricks, 119 stripped_oak_wood, 119 acacia_wood, books, lanterns, chains… |
| o1o2 | planner's own | 8 | 727 | 748 | 0 | same volume as o1o1 |
| o1o3 | synthesised ×7 | 4 | 211 (+6×0) | 86 | 0 | cherry_sapling 5, sticks 5, grass_block 0, planks… |
| o1o4 | synthesised ×1 | 4 | 211 | 86 (+1 CHANNEL) | 0 | same as o1o3 + 1 grass_block (CHANNEL) |
| o1o5 | planner's own | 4 | 168 | 176 | 0 | planks, logs, a little terrain |

No trial's end inventory holds stone, dirt, cobblestone, gravel or sand — the ground
is at y=117 and below; the box stops at y=118. The natural terrain blocks the clear
did remove (cherry log, cherry leaves, grass_block from CHANNEL in o1o4) yielded
cherry_sapling and sticks, which are not in `MINING_DROPS` either.

o1 x5 on eval-b6f8e0e (image `743fa02a`, mod_set_hash `ce4079ab`, 12-16 14:21Z–14:54Z)
was **0/5 again** with terrain-only working: the three synthesised trials cleared
exactly the 5 natural-terrain blocks of the box (cobblestone 3, dirt 2) — the village
and wood in y 115..121 stayed standing — and `world_check` read "mined items rose by 5
(need >= 16)". Root cause probed read-only (`o1dump6` + `o1fill`, row `4ea2a2dc`): the
bot spawns on a cherry canopy at feet 118; the 16x16 box y 115..121 is leaves and
village build with **0 terrain-tagged cells in the 47-cell sample** and exactly **5**
terrain cells in the whole box (fill `air replace #tag` replies: base_stone_overworld
3, dirt 2). The same 16x16 over y 105..126 holds **2015** terrain cells (base_stone
_overworld 943, dirt 1022, coal_ores 42, iron_ores 7, emerald_ores 1): the ground is
y 113 and below. The clear is right; the anchor at `feet_y` is what misses the terrain.

## Follow-ups (not this change)

- **F-1** (`l3_planner.py:740` prompt example literally shows `"size": 16, "height": 4`,
  so the model copies it verbatim and `CLEAR_AREA_DEFAULT_HEIGHT = 3` was never
  exercised in the field — both o1 x5 runs used height 4 or 8). Still open.
- **F-2** (this run): `world_check`'s `MINING_DROPS` set vs "natural terrain" — the
  spec's boundary is the `MINING_DROPS` family; if the eval's grading set changes the
  spec's tag list moves with it.

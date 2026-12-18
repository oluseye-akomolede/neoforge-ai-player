# Delta for bot-behaviors

## ADDED Requirements

### Requirement: A mining clear reaches below the feet and leaves the bot clear

A `BUILD clear` marked `extra.clear_scope = "terrain"` (a **mining clear**) is
for a mining-type order: it MUST clear the volume that reaches the ground under
the bot as well as the air in front of it. The blueprint the mod builds is the
same one clear mode already sweeps, extended downward.

- **One model, stated once.** The directive origin is the **box minimum**
  (`x0, y0, z0`) and the sweep is the directive's own `extra.height` layers
  from the origin upward: the box is `y = origin.y .. origin.y + extra.height
  - 1` for a plain clear and for a mining clear snapped to an order box. A
  **synthesised** mining clear (no order box) is the exception to the origin
  anchor: the mod finds each footprint column's own terrain surface `S(x, z)`
  at `BuildBehavior.start` and sweeps that column `S(x, z) - depth_below + 1 ..
  S(x, z) + height_up` (see the surface-anchor requirement below); the
  directive's `y0` is never the anchor for it. At synthesis a mining clear's
  `extra.height` is the existing upward height plus `extra.depth_below` (the
  layers of ground the sweep reaches below the column surface, counting the
  surface cell itself, clamped to `CLEAR_AREA_MAX_DEPTH = 8`, default
  `CLEAR_AREA_DEFAULT_DEPTH = 3`); after an order-volume snap it is the
  order's box height as-is (`_apply_order_volume`).
  A mining clear sweeps exactly its `extra.height` — the plain-clear floor of 3
  MUST NOT lift a snapped box of 1 or 2 layers (the order box above the feet
  snaps with `depth_below` 0; a height of 2 is swept as 2, never 3). The mod
  reads `extra.clear_scope`, `extra.depth_below` (the downward extent, a hint
  only; never an anchor for a synthesised clear) and `extra.feet_y`; it MUST
  NOT read `extra.depth` for the downward extent (that key is the z-extent).
- `BuildBehavior.start` MUST teleport the bot clear of the footprint before the
  clear runs — the attended-position rule every `BUILD` already uses — so a bot
  is never left standing on a cell the volume is about to remove. For a mining
  clear the teleport's **y MUST be the carried `extra.feet_y`** — the bot's
  real feet y, set at synthesis — and NEVER `origin.y` or `origin.y +
  depth_below`: once an order box has moved the origin that sum is not the
  feet cell (a box 40..55 with feet 64 gives 48, underground inside the box;
  a box 116..121 above the feet gives 116, inside the volume). The teleport is
  to `(dx - 2, extra.feet_y, dz - 2)`, x/z outside the footprint. A mining
  clear that carries NO usable `extra.feet_y` MUST NOT start: it MUST fail the
  directive before any block is touched, with a failure reason naming
  `feet_y missing` — the origin is the box minimum, so falling back to it
  would still bury the bot. For a plain clear (no `clear_scope` marker, no
  `feet_y` field) the anchor and the no-below-feet rule SHALL be unchanged
  (its `dy` is the feet cell, and it keeps the `origin.y` fallback).
- The clear computes and delivers the drops of each removed block exactly as
  the `collect` requirement says (`Block.getDrops(…, player.getMainHandItem())`
  → `BotPlayer.deliverTo`, counted in `items_collected` only for what was
  delivered, overflow to the vault).

#### Scenario: A mining clear removes the ground below the feet
- GIVEN a `BUILD clear` with `extra.clear_scope = "terrain"`, extra.depth_below
  3, `extra.height` 7 (`height + depth_below`) and `extra.feet_y` 112
- WHEN the clear runs with the directive origin at the box minimum (y 109)
- THEN the sweep covers 109 through 115 (the layers above the feet from 112 to
  115, the feet layer 112 itself, and three ground layers 111..109 below it)
- AND the cells at the feet layer (112) and down to 109 are in the sweep

#### Scenario: A short snapped box above the feet is swept as-is
- GIVEN a mining clear snapped to an order box 116..117 (height 2) with the
  feet at 64, so `extra.depth_below` is 0
- WHEN the clear volume is built
- THEN it sweeps 2 layers (116 and 117), not 3 — the plain-clear floor of 3
  MUST NOT lift a mining clear's snapped height

#### Scenario: The mining clear's teleport does not bury the bot
- GIVEN a mining clear whose directive origin is `y` = feet `- depth_below`
- WHEN `BuildBehavior.start` teleports the bot clear of the footprint
- THEN the bot's y is `extra.feet_y` (the feet cell), not the directive's
  origin y and not `origin.y + depth_below` when an order box moved the origin
- AND the bot is not placed inside the stone the volume is about to remove

#### Scenario: A mining clear without feet_y refuses to start
- GIVEN a `BUILD clear` with `extra.clear_scope = "terrain"` and `collect =
  "drops"` but no (or an unusable) `extra.feet_y`
- WHEN `BuildBehavior.start` runs
- THEN the directive fails with reason `feet_y missing` and no block is removed
- AND a plain clear with no `feet_y` still starts, anchored on its `dy`
  (the feet cell)

#### Scenario: The downward extent is clamped to the cap
- GIVEN `extra.depth_below` 40
- WHEN the clear volume is built
- THEN the downward extent is at most `CLEAR_AREA_MAX_DEPTH` (8) layers

#### Scenario: A plain clear does not reach below the feet
- GIVEN a `BUILD clear` with no `clear_scope` marker
- WHEN the clear volume is built
- THEN the volume starts at the origin (the feet layer) and extends upward
  only

### Requirement: The mining clear's box is anchored at the local terrain surface

A mining clear carries no order box; its volume is where the natural terrain
is, and the natural terrain is not where the bot's feet are. The eval world is
`level-type: normal`, seed `20261130`: the bot spawns at feet y 118 on a cherry
canopy and village build, while the ground is at y 113 — five layers below the
feet — so a box anchored at `feet_y - depth_below` (y 115..121) holds 5 terrain
blocks out of 1792 cells while the ground y 105..126 holds 2015 (measured by
the `fill … air replace #tag` probe, row `4ea2a2dc`). The mod MUST therefore
find the **per-column terrain surface** at execution time — each footprint
column's own surface, from the same vanilla tags the terrain boundary uses —
and anchor each column on it; the planner MUST NOT guess a surface height.

- **The surface anchor.** For a mining clear (`collect = "drops"` and
  `clear_scope = "terrain"`) that carries no order box (not snapped by
  `_apply_order_volume` — see the l3 requirement), the box is anchored on the
  **terrain surface** the mod finds at execution time. The surface is a
  fact about the world, not a single layer: the eval world's top layers hold
  stray terrain blocks over built ground (the probe found 5 terrain cells in
  y 115..121 — 3 stone, 2 dirt — over a ground at y 113, row `4ea2a2dc`), and
  any one of them not standing on the ground would take a highest-cell
  surface back up above the ground. The surface is therefore **per column**,
  never a single layer chosen by a maximum over the footprint.
- **The surface is per column.** (`height_up` below is the reading's upward
  height: `height_up = extra.height - depth_below`, `extra.height` the
  reading's upward height plus `depth_below` as today.) Each of the 256
  footprint columns is read
  on its own: from `feet_y` down to `feet_y - CLEAR_MAX_DEPTH_BELOW` (cap
  `CLEAR_MAX_DEPTH_BELOW = 8`), the first natural-terrain cell is that
  column's surface `S(x, z)` — one state read per cell with early exit (the
  same tags as `isNaturalTerrain`: `#base_stone_overworld`,
  `#base_stone_nether`, `#dirt`, `#sand`, the eight per-ore tags, and the
  loose ground block ids `gravel`, `soul_soil`, `clay`), found in
  `BuildBehavior.start` from the loaded level (no new chunk load, no world
  scan beyond the footprint), only `feet_y .. feet_y - 8` — at most 9 cells
  per column. A column with no terrain cell in that range is a **void column**
  (a pillar of water, a deep overhang, a build to the floor): it is skipped,
  contributes no box cell, and does not stop the other columns.
- **The box is the union of the column sweeps.** Each non-void column sweeps
  `S(x, z) - depth_below + 1 .. S(x, z) + height_up` (`depth_below` the
  reading's, default 3, capped at 8; `height_up = extra.height -
  depth_below`, the reading's upward height — the sweep's total vertical span
  is `height_up + depth_below = extra.height`, the same total vertical span
  the feet-anchored box had). `depth_below` is the number of ground layers the
  sweep counts below the surface, the surface cell `S(x, z)` included: at
  `depth_below` 3 the sweep holds `S`, `S-1`, `S-2` — three ground layers —
  matching today's feet anchor (`feet-1 .. feet-3`), so a flat-ground surface
  anchor is the same box the feet anchor gave (`S = feet - 1`: sweep
  `feet - depth_below .. feet + height_up - 1`). The x/z footprint is
  unchanged (`origin.x .. origin.x + size - 1`, `origin.z .. origin.z + size -
  1`). The mod's reported box for the criterion is the bounding box of the
  swept cells: `x, z` the footprint, `y0 = min { S(x, z) } - depth_below + 1`,
  `y1 = max { S(x, z) } + height_up`. Inside that bounding box a column
  carries cells only between its own `S(x, z) - depth_below + 1` and `S(x, z)
  + height_up`; a cell in the bounding box that is outside a column's own
  sweep (a tall bump beside a low ground) is not part of the clear and is
  not removed. On flat ground every `S(x, z)` equals the one surface and the
  bounding box is `S - depth_below + 1 .. S + height_up` — the surface anchor,
  which equals the feet-anchored `feet_y - depth_below .. feet_y + height_up
  - 1` when the feet stand on the ground (feet 112, S 111: sweep 109..115).
- **The downward extent is counted from the column surface, not the feet.**
  `extra.depth_below` MUST count down from `S(x, z)` (the column's terrain
  surface, surface cell included), not from `feet_y`: on a canopy spawn with
  ground at y 113 the column's bottom is `113 - 3 + 1 = 111` (y 111..117 for
  height_up 4), never `feet_y - depth_below` (y 115). The cap
  (`CLEAR_AREA_MAX_DEPTH = 8`) still bounds `depth_below`.
- **A stray terrain cell does not move the box.** A terrain cell standing
  over the ground — one cobblestone at y 116 over ground at y 113 — is that
  column's own surface: the column's `S(x, z)` is 116 and its sweep is 114..120
  (`116 - 3 + 1 .. 116 + 4`); the column's ground at y 113 is NOT in that
  sweep (it lies below the sweep's bottom 114), and the other 255 columns
  anchor on their own y 113 ground (sweep 111..117). The box collects the
  ground of the 255 columns and the stray cell in this one — well over 16
  natural-terrain blocks — never a box lifted above the ground by one stray
  cell. (The stray cell is terrain, so it is removed too.)
- **No terrain within the cap is a refusal.** When NO footprint column has a
  terrain cell in `feet_y .. feet_y - CLEAR_MAX_DEPTH_BELOW` (a void, a deep
  build overhang, a body of water over stone beyond the cap), the mining clear
  MUST NOT start: `BuildBehavior.start` fails the directive naming `no terrain
  within cap` and removes no block — a refusal, never a silent 5-terrain-block
  clear. A single void column beside solid ones is not a refusal; the solid
  columns clear as usual.
- **Teleport y stays `extra.feet_y`.** The bot stands above the box (on the
  canopy, feet 118, box 111..117) and the teleport keeps its y at the feet:
  `(dx - 2, extra.feet_y, dz - 2)`. `extra.feet_y` is still required (a
  mining clear without a usable `extra.feet_y` still fails naming `feet_y
  missing`), and the teleport y is still never derived from the origin or the
  surface. The order-box snap is unchanged: when an order names a box, that
  box wins as-is (origin, `extra.height`, the carried `feet_y`), the
  terrain-surface anchor is NOT applied, and the snap re-derives `depth_below`
  as a hint from `feet_y - order.y0` exactly as today.
- **Completion checks the swept cells only, never the bounding box.** The
  agent cannot see the terrain surface at plan time (no planner guess), and
  the sweep is per column (`S(x, z) - depth_below + 1 .. S(x, z) + height_up`),
  so a cell in the bounding box that lies outside a column's own sweep (the
  stray column's ground at y 113 beside its 114..120 sweep, a bump above the
  feet in a low column) is NOT swept and is NOT removed. There is ONE
  mechanism, the mod-reported count: the mod reports `terrain_left` in the
  clear directive's result — the number of natural-terrain blocks left inside
  its own per-column sweeps (`S(x, z) - depth_below + 1 .. S(x, z) +
  height_up` for each non-void column; cells in the bounding box outside every
  column's sweep are not counted) — and the terrain criterion IS `terrain_left
  == 0`. The agent never evaluates the terrain itself and never re-derives a
  per-column range. A criterion that reads "no natural terrain in the
  reported bounding box" would stay False forever whenever the box spans
  sweeps at different heights (the 111..120 bounding box of a stray-cell
  world, while 113..113 of that column was never swept); it MUST NOT be
  used. A mining clear whose criterion was written for `feet_y - depth_below`
  (y 115..121) MUST NOT pass while the surface sweep (y 111..117) is the one
  it built.
- A plain clear (no `clear_scope`) is unchanged: its box starts at the origin
  (the feet cell) upward, no surface search, no refusal.
- The runner-shaped fixture is the probe's row `4ea2a2dc` world: a 16x16
  footprint at feet y 118 on cherry leaves with village build above and a
  ground at y 113 (stone, dirt, coal, iron, emerald ore), read from the
  column data (`/tmp/o1dump/raw.json`'s per-layer histogram and the 5 ground
  columns).

#### Scenario: A canopy spawn clears the terrain at the column surfaces, not the leaves at the feet
- GIVEN a mining clear with `extra.height` 7 (a 4-layer upward reading plus
  `depth_below` 3) and `extra.feet_y` 118, on the o1 world: cherry leaves and
  village build at y 115..121, the ground at y 113 (a sample: y 113 holds 166
  non-air cells of the 256 footprint columns, probe row `4ea2a2dc`; the
  column surfaces in the ground-column sample are 109..113, not all 113), and
  5 stray terrain cells somewhere in y 115..121 (3 stone, 2 dirt — the probe
  records only the region-A counts in y 115..121, not their y)
- WHEN `BuildBehavior.start` runs
- THEN a column whose surface `S(x, z)` is 113 sweeps `111..117` (`S - 3 + 1
  .. S + 4`), not `115..121`; a column whose own surface is one of the stray
  cell layers (a terrain cell at y >= 115) sweeps from that layer, so the
  bounding box top is at least 119, not 117 (a stray at y 115 gives a top of
  119, a stray at y 116 a top of 120)
- AND the bounding box is the top of the highest column sweep over the whole
  footprint — at least 16 natural-terrain blocks are swept (the ground's
  terrain below the feet plus the stray cells), well above the 5 the
  feet-anchored 115..121 box held; the 2015 figure is the y 105..126 count
  and is an UPPER BOUND only (the sweep is 111..117 on a y 113 column, so
  terrain below 111 is not reached)
- AND the leaves at the feet layer are skipped (not terrain) and stay standing

#### Scenario: A stray terrain cell over the ground does not lift the box off the ground
- GIVEN a mining clear on flat ground at y 113 (each column's surface 113,
  `depth_below` 3, `height_up` 4) EXCEPT one column with a cobblestone at y 116
  standing over the same ground at y 113 (a stray village/boulder block)
- WHEN `BuildBehavior.start` runs
- THEN that column's surface is 116 and its own sweep is `114..120`
  (`116 - 3 + 1 .. 116 + 4`), its ground at y 113 is NOT in that sweep (below
  114), and the other 255 columns sweep `111..117` from their own surface
- AND the box collects well over 16 natural-terrain blocks — the 255-column
  ground plus the stray cell in this one — never a box lifted above the
  ground by the one stray cell
- AND the stray cobblestone (terrain at 116) is itself removed, the leaves
  and build beside it stay standing
- AND once the clear finishes, the mod reports `terrain_left` = 0 — the
  natural-terrain blocks left in its per-column sweeps (the stray column's
  sweep 114..120 is clear; its never-swept ground at 113 is outside the sweep
  and is NOT counted) — so the criterion `terrain_left == 0` is True; it is
  NOT over the 111..120 bounding box, which would stay False forever because
  that column's 113 was never swept

#### Scenario: Flat ground gives exactly today's box
- GIVEN a mining clear on flat ground where the feet stand on the ground:
  feet 112, the block under the feet is terrain, so every column's surface
  `S(x, z)` is 111; `depth_below` 3, `height_up` 4 (`extra.height` 7)
- WHEN `BuildBehavior.start` runs
- THEN each column sweeps `111 - 3 + 1 .. 111 + 4` = `109..115`
- AND that is exactly the feet-anchored box `feet_y - depth_below ..
  feet_y + 4 - 1` = `109..115` the pre-surface model gave for the same GIVEN
  (S = feet - 1): `depth_below` counts the surface cell, so flat ground is
  unchanged from today
- AND the scene still clears the terrain under and around the feet (109..115
  holds the ground)

#### Scenario: No terrain within the cap is a refusal, not a silent clear
- GIVEN a mining clear whose column layers from the feet down to `feet_y -
  CLEAR_MAX_DEPTH_BELOW` (y 110 with feet at 118) hold no natural-terrain
  block at all (only leaves, planks, glass, or air)
- WHEN `BuildBehavior.start` runs
- THEN the directive fails naming `no terrain within cap`
- AND no block is removed and the clear does not start

#### Scenario: An order box keeps its own anchor
- GIVEN a mining clear snapped to an order box 40..55 (16 layers) with the
  feet at 64
- WHEN `BuildBehavior.start` runs
- THEN the box is the order's 40..55 as-is — no terrain-surface search, no
  re-anchoring, `depth_below` 8 is a hint only
- AND the teleport y is still `extra.feet_y` (64), outside the box

### Requirement: A mining clear removes natural terrain only

For a `BUILD clear` with `extra.clear_scope = "terrain"`, the clear loop MUST
remove a cell only when the block at that cell is natural terrain, decided from
the vanilla block tags (`BlockState.is(tag)`) and block-id equality:
`#minecraft:base_stone_overworld`, `#minecraft:dirt`, `#minecraft:sand`, the
eight per-ore tags (`#minecraft:coal_ores`, `#minecraft:iron_ores`,
`#minecraft:copper_ores`, `#minecraft:gold_ores`, `#minecraft:redstone_ores`,
`#minecraft:lapis_ores`, `#minecraft:diamond_ores`, `#minecraft:emerald_ores`),
`#minecraft:base_stone_nether` (`netherrack`, `basalt`, `blackstone`), plus three
loose ground blocks that have no ground-only vanilla block tag and are matched
by block-id equality: `minecraft:gravel`, `minecraft:soul_soil`,
`minecraft:clay`. Every other block in the volume — planks, stone bricks,
deepslate bricks, slabs, stairs, fences, doors, lanterns, books, chains, glass,
wool, chests, logs and leaves — is skipped and left standing. The test is
`BlockState.is(tag)` / block-id equality, never a string match on a block's
name; `sculk_replaceable_world_gen` MUST NOT be the boundary (it contains
`deepslate_bricks`, `deepslate_tiles`, `cobbled_deepslate`).

- A skipped cell MUST NOT be a failure: the clear completes when its reported
  `terrain_left` is 0 — the natural-terrain blocks left in the cells the clear
  actually swept (for a synthesised mining clear the per-column sweeps `S(x, z)
  - depth_below + 1 .. S(x, z) + height_up`, never the bounding box that spans
  them; otherwise the clear's box) — and the built cells that stand are the
  intended outcome.
- A plain clear (no `clear_scope`) MUST NOT be restricted: it removes every
  breakable block in its volume, as today.
- The classification reads only the block state of a cell the blueprint
  already names (`CLEAR_BLOCKS_PER_TICK = 16` per tick, no new world scan).
- A cell that cannot be broken (hardness < 0, or unbreakable) SHALL be skipped,
  as today.

#### Scenario: A structure block in a mining clear's volume is left standing
- GIVEN a mining clear whose volume holds `minecraft:spruce_planks`,
  `minecraft:stone_bricks`, `minecraft:lantern` and `minecraft:stone`
- WHEN the clear loop visits those cells
- THEN the stone is removed and its drops delivered
- AND the planks, bricks and lantern are skipped and left in the world

#### Scenario: Completion is "no terrain left", not "every cell air"
- GIVEN a mining clear whose volume held terrain and village blocks
- WHEN the terrain has been removed and a village block still stands
- THEN the clear reports complete (no terrain remains)
- AND the standing built cell is not a failure

#### Scenario: A plain clear still removes every breakable block
- GIVEN a `BUILD clear` with no `clear_scope` marker
- WHEN its volume holds a structure block and terrain
- THEN both are removed

#### Scenario: Terrain is decided by the vanilla tags
- GIVEN a cell whose block is in `#minecraft:base_stone_overworld`,
  `#minecraft:dirt`, `#minecraft:sand` or one of the eight per-ore tags, or is
  `minecraft:gravel`, `minecraft:soul_soil`, `minecraft:clay`,
  `minecraft:netherrack`, `minecraft:basalt` or `minecraft:blackstone`
- WHEN the mining clear classifies the cell
- THEN it is treated as terrain
- AND a cell whose block is in none of those tags and is not one of the three
  loose ground blocks (`gravel`, `soul_soil`, `clay`) (a plank, a stone brick,
  a deepslate brick) is treated as built and skipped

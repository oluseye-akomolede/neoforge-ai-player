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
  - 1`, for a plain clear and a mining clear alike. At synthesis a mining
  clear's `extra.height` is the existing upward height plus `extra.depth_below`
  (the layers **below the feet**, clamped to `CLEAR_AREA_MAX_DEPTH = 8`,
  default `CLEAR_AREA_DEFAULT_DEPTH = 3`); after an order-volume snap it is the
  order's box height as-is (`_apply_order_volume`). A mining clear sweeps
  exactly `extra.height` layers — the plain-clear floor of 3 MUST NOT lift a
  snapped box of 1 or 2 layers (the order box above the feet snaps with
  `depth_below` 0; a height of 2 is swept as 2, never 3). The mod reads
  `extra.clear_scope`, `extra.depth_below` (a hint only) and `extra.feet_y`;
  it MUST NOT read `extra.depth` for the downward extent (that key is the
  z-extent).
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
- THEN the sweep covers 109 through 115 (four layers above the feet and three
  below it)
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
find the **terrain surface** at execution time — the highest terrain cell in
the footprint, from the same vanilla tags the terrain boundary uses — and
anchor the box there; the planner MUST NOT guess a surface height.

- **The surface anchor.** For a mining clear (`collect = "drops"` and
  `clear_scope = "terrain"`) that carries no order box (not snapped by
  `_apply_order_volume` — see the l3 requirement), the box's top layer is the
  **terrain surface**, `S = max { y <= feet_y : some cell in the footprint
  at y is natural terrain }` — the highest layer in the 16x16 footprint at or
  below the feet cell that holds at least one natural-terrain block (the same
  tags as `isNaturalTerrain`: `#base_stone_overworld`, `#base_stone_nether`,
  `#dirt`, `#sand`, the eight per-ore tags, and the loose ground block ids
  `gravel`, `soul_soil`, `clay`). It is found by the mod in
  `BuildBehavior.start` from the loaded level (no new chunk load, no world
  scan beyond the footprint), one cell state read per column layer down from
  the feet with early exit at the first terrain hit, bounded by
  `CLEAR_MAX_DEPTH_BELOW = 8` layers below the feet.
- **The box.** The box runs from `S` upward for `extra.height` layers — `y = S
  .. S + extra.height - 1` — so everything above the surface that is still
  terrain is inside the box and the built blocks are inside it too (they are
  skipped by the terrain boundary, not by being outside the box). The box's
  x/z footprint is unchanged (`origin.x .. origin.x + size - 1`, `origin.z ..
  origin.z + size - 1`). `extra.height` is the reading's upward height plus
  `extra.depth_below`, exactly as today; the reading's `depth_below` (default
  3, cap 8) is how deep the box goes **below the surface**: the box bottom is
  `S - depth_below`. The mod sets `surface_y` — the surface layer it found —
  and sweeps `y = surface_y .. surface_y + extra.height - 1`, which for the
  default 3 and a 4-layer reading is `S - 3 .. S + 4 - 1`.
- **The downward extent is counted from the surface, not the feet.**
  `extra.depth_below` MUST count down from `S` (the terrain surface), not from
  `feet_y`: on a canopy spawn the box reaches `S - depth_below` (y 110 for
  S = 113, depth_below 3), never `feet_y - depth_below` (y 115). The cap
  (`CLEAR_AREA_MAX_DEPTH = 8`) still bounds `depth_below`, and the total
  vertical span of the sweep SHALL be bounded by `extra.height +
  CLEAR_MAX_DEPTH_BELOW` (as `clearVolumeHeight` already bounds it).
- **The surface is searched at most the cap below the feet.** The search reads
  layers `feet_y` down to `feet_y - CLEAR_MAX_DEPTH_BELOW` (feet 118 → y 110
  and up); a terrain surface deeper than the cap below the feet is out of
  reach. When NO terrain cell is found in that range (a void, a deep build
  overhang, a body of water over stone beyond the cap), the mining clear MUST
  NOT start: `BuildBehavior.start` fails the directive naming `no terrain
  within cap` and removes no block — a refusal, never a silent 5-terrain-block
  clear.
- **Teleport y stays `extra.feet_y`.** The bot stands above the box (on the
  canopy, feet 118, box 110..116) and the teleport keeps its y at the feet:
  `(dx - 2, extra.feet_y, dz - 2)`. `extra.feet_y` is still required (a
  mining clear without a usable `extra.feet_y` still fails naming `feet_y
  missing`), and the teleport y is still never derived from the origin or the
  surface. The order-box snap is unchanged: when an order names a box, that
  box wins as-is (origin, `extra.height`, the carried `feet_y`), the
  terrain-surface anchor is NOT applied, and the snap re-derives `depth_below`
  as a hint from `feet_y - order.y0` exactly as today.
- **Criteria follow the box the mod built.** The agent cannot see the terrain
  surface at plan time (no planner guess), so the terrain criterion's volume
  is the box the mod actually sweeps: the clause names `S` (the surface layer
  the mod found and reported) and the swept extent, or the mod reports the
  final box extent it swept and the completion check runs on that box. A
  mining clear whose criterion was written for `feet_y - depth_below` (y
  115..121) MUST NOT pass while the surface box (y 110..116) is the one it
  built.
- A plain clear (no `clear_scope`) is unchanged: its box starts at the origin
  (the feet cell) upward, no surface search, no refusal.
- The runner-shaped fixture is the probe's row `4ea2a2dc` world: a 16x16
  footprint at feet y 118 on cherry leaves with village build above and a
  ground at y 113 (stone, dirt, coal, iron, emerald ore), read from the
  column data (`/tmp/o1dump/raw.json`'s per-layer histogram and the 5 ground
  columns).

#### Scenario: A canopy spawn clears the terrain at the surface, not the leaves at the feet
- GIVEN a mining clear with `extra.height` 7 (a 4-layer upward reading plus
  `depth_below` 3) and `extra.feet_y` 118, on the o1 world: cherry leaves at
  y 115..121, ground at y 113
- WHEN `BuildBehavior.start` runs
- THEN the terrain surface `S` is found at y 113 and the box is `110..116`
  (S - 3 .. S + 4 - 1), not `115..121`
- AND at least 16 natural-terrain blocks are in the box (the 2015 terrain
  blocks of the 16x16 ground at y 105..114 are reachable)
- AND the leaves at the feet layer are skipped (not terrain) and stay standing

#### Scenario: Flat ground is unchanged from today
- GIVEN a mining clear on flat ground where the feet stand on the ground:
  feet 112, the terrain surface `S` is 111 (the block under the feet)
- WHEN `BuildBehavior.start` runs
- THEN the box is `111 - 3 .. 111 + 4 - 1` = `108..114` — the same `feet_y -
  depth_below .. feet_y + height - 1` box the feet anchor gave (feet 112,
  depth_below 3, height 4 → 109..115 when S is the feet cell 112; on flat
  ground S = feet - 1 gives 108..114)
- AND the volume reaches the blocks under the feet exactly as the feet anchor
  did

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

- A skipped cell MUST NOT be a failure: the clear completes when no terrain cell
  remains in the volume, and the built cells that stand are the intended
  outcome.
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

# Delta for bot-behaviors

## ADDED Requirements

### Requirement: A mining clear reaches below the feet and leaves the bot clear

A `BUILD clear` marked `extra.clear_scope = "terrain"` (a **mining clear**) is
for a mining-type order: it MUST clear the volume that reaches the ground under
the bot as well as the air in front of it. The blueprint the mod builds is the
same one clear mode already sweeps, extended downward.

- **One model, stated once.** The directive origin is the **box minimum**
  (`x0, y0, z0`). The sweep is `height + depth_below` layers from the origin
  upward: the existing `height` layers **above the feet** plus the
  `depth_below` layers **below the feet**, where `depth_below` comes from the
  directive's `extra.depth_below` clamped to `CLEAR_AREA_MAX_DEPTH = 8` with
  default `CLEAR_AREA_DEFAULT_DEPTH = 3`. The **feet cell is
  `origin.y + depth_below`**; the box is
  `y = origin.y .. origin.y + height + depth_below - 1`. `size` (width and
  depth, unchanged) and `CLEAR_BLOCKS_PER_TICK = 16` still bound the work. The
  mod reads `extra.depth_below`; it MUST NOT read `extra.depth` for the
  downward extent (that key is the z-extent).
- `BuildBehavior.start` MUST teleport the bot clear of the footprint before the
  clear runs — the attended-position rule every `BUILD` already uses — so a bot
  is never left standing on a cell the volume is about to remove. For a mining
  clear the teleport's **y MUST be the feet cell** (`origin.y + depth_below`),
  NOT the directive's origin y: the origin is the lowest layer below the feet,
  so landing at `dy` would put the bot `depth_below` layers underground, inside
  the stone it is about to remove. The teleport is to
  `(dx - 2, origin.y + depth_below, dz - 2)`. For a plain clear (no
  `clear_scope` marker) the anchor and the no-below-feet rule SHALL be
  unchanged (its `dy` is the feet cell).
- The clear computes and delivers the drops of each removed block exactly as
  the `collect` requirement says (`Block.getDrops(…, player.getMainHandItem())`
  → `BotPlayer.deliverTo`, counted in `items_collected` only for what was
  delivered, overflow to the vault).

#### Scenario: A mining clear removes the ground below the feet
- GIVEN a `BUILD clear` with `extra.clear_scope = "terrain"`, `extra.depth_below`
  3 and `extra.height` 4
- WHEN the clear runs with the directive origin at the box minimum (feet at
  `origin.y + 3`)
- THEN the sweep covers `origin.y` through `origin.y + 6` (four layers above
  the feet and three below it)
- AND the cells at the feet layer and down to `depth_below` layers below it are
  in the sweep

#### Scenario: The mining clear's teleport does not bury the bot
- GIVEN a mining clear whose directive origin is `y` = feet `- depth_below`
- WHEN `BuildBehavior.start` teleports the bot clear of the footprint
- THEN the bot's y is the feet cell (`origin.y + depth_below`), not the
  directive's origin y
- AND the bot is not placed inside the stone the volume is about to remove

#### Scenario: The downward extent is clamped to the cap
- GIVEN `extra.depth_below` 40
- WHEN the clear volume is built
- THEN the downward extent is at most `CLEAR_AREA_MAX_DEPTH` (8) layers

#### Scenario: A plain clear does not reach below the feet
- GIVEN a `BUILD clear` with no `clear_scope` marker
- WHEN the clear volume is built
- THEN the volume starts at the origin (the feet layer) and extends upward
  only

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
- AND a cell whose block is in none of those tags and is not one of those six
  blocks (a plank, a stone brick, a deepslate brick) is treated as built and
  skipped

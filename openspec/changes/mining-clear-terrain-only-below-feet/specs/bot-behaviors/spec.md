# Delta for bot-behaviors

## ADDED Requirements

### Requirement: A mining clear reaches below the feet and leaves the bot clear

A `BUILD clear` marked `extra.clear_scope = "terrain"` (a **mining clear**) is
for a mining-type order: it MUST clear the volume that reaches the ground under
the bot as well as the air in front of it. The blueprint the mod builds is the
same one clear mode already sweeps, extended downward.

- The clearance volume MUST be `size` wide and deep (unchanged), `height` layers
  from the origin upward (unchanged), and `depth` layers BELOW the origin
  (`y = origin.y - 1` down to `origin.y - depth`), where `depth` comes from
  the directive's `extra.depth` clamped to `CLEAR_AREA_MAX_DEPTH = 8` with
  default `CLEAR_AREA_DEFAULT_DEPTH = 3`. The existing `height` cap and
  `CLEAR_BLOCKS_PER_TICK = 16` still bound the work.
- `BuildBehavior.start` MUST teleport the bot clear of the footprint before the
  clear runs — the attended-position rule every `BUILD` already uses — so a bot
  is never left standing on a cell the volume is about to remove. For a mining
  clear the directive's origin is the box's lowest layer (below the feet), so
  the teleport MUST use the **feet y** (top of the box, i.e.
  `origin.y + depth`), NOT `dy`; landing at `dy` would put the bot `depth`
  layers underground. For a plain clear the anchor and the no-below-feet rule
  SHALL be unchanged (its `dy` is the feet cell).
- The clear computes and delivers the drops of each removed block exactly as
  the `collect` requirement says (`Block.getDrops(…, player.getMainHandItem())`
  → `BotPlayer.deliverTo`, counted in `items_collected` only for what was
  delivered, overflow to the vault).

#### Scenario: A mining clear removes the ground below the feet
- GIVEN a `BUILD clear` with `extra.clear_scope = "terrain"` and `extra.depth` 4
- WHEN the clear runs at an origin with ground below it
- THEN the cells from `origin.y - 4` up to `origin.y` (the feet layer) are in
  the sweep
- AND the bot is teleported clear of the footprint at start
- AND the teleport lands the bot at the original feet y (112), not at the box
  bottom (108)

#### Scenario: The mining clear's teleport does not bury the bot
- GIVEN a mining clear whose directive origin is `y` = feet `- depth`
- WHEN `BuildBehavior.start` teleports the bot clear of the footprint
- THEN the bot's y is the top of the box (the original feet cell), not the
  directive's origin y
- AND the bot stands on air above the volume's top layer, not inside stone

#### Scenario: The downward extent is clamped to the cap
- GIVEN `extra.depth` 40
- WHEN the clear volume is built
- THEN the downward extent is at most `CLEAR_AREA_MAX_DEPTH` (8) layers

#### Scenario: A plain clear does not reach below the feet
- GIVEN a `BUILD clear` with no `clear_scope` marker
- WHEN the clear volume is built
- THEN the volume starts at the origin (the feet layer) and extends upward
  only

### Requirement: A mining clear removes natural terrain only

For a `BUILD clear` with `extra.clear_scope = "terrain"`, the clear loop MUST
remove a cell only when the block at that cell is natural terrain, decided
from the vanilla block tags (`BlockTags` / `BlockState.is(...)`):
`base_stone_overworld`, `dirt`, `sand`, `gravel`, `soul_soil`, `clay`,
`netherrack`, `basalt`, `blackstone` and the ore family (`_ORES`, and the
`raw_*` blocks' source ores). Every other block in the volume — planks, stone
bricks, slabs, stairs, fences, doors, lanterns, books, chains, glass, wool,
chests, logs and leaves — is skipped and left standing.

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
  `#minecraft:dirt`, `#minecraft:sand`, `#minecraft:gravel`, `#minecraft:clay`
  or the ore family
- WHEN the mining clear classifies the cell
- THEN it is treated as terrain
- AND a cell whose block is in none of those tags is treated as built and
  skipped

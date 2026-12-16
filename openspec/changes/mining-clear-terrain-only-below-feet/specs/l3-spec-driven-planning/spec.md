# Delta for l3-spec-driven-planning

## ADDED Requirements

### Requirement: A clear for a promoted clear_area reading is marked as a mining clear

When a plan was promoted from a clarify reading whose `bound_kind` is
`clear_area`, the plan's clear is being done on behalf of a mining-type order:
the player asked for blocks to be taken out. The bot SHALL mark every
`BUILD clear` directive it dispatches for that plan as a **mining clear**, so
the mod knows the volume reaches below the feet, the boundary is natural terrain
only, and the drops are delivered. The markers are `extra.collect = "drops"`
and `extra.clear_scope = "terrain"`, both string values (the mod's directive
`extra` is `Map<String, String>`), plus `extra.depth_below` for the downward
extent.

- `extra.depth_below` MUST be the new, downward-extent key. `extra.depth` is
  already the **z-extent** in shipped code (`_rewrite_clear_area` writes
  `depth = size`; `_order_volume_from_text` writes `depth = z1 - z0 + 1`;
  `_apply_order_volume` overwrites `extra.depth` with the order's z-extent) and
  MUST keep that meaning. A mining clear adds `depth_below` beside it; the two
  keys are never the same key.
- The marking happens at exec time, in `_step`, on the directive list the exec
  call produced: after `_rewrite_clear_area` has run (so a synthesised clear is
  marked too) and before the directive pipeline (`_repair_directive`,
  `_provision_materials`, `_apply_order_volume`). The reading is read from
  `plan.meta["promoted_from_clarify"]` only.
- The discriminator is the promoted reading, never the order text. A clear on a
  plan with no promoted reading, or whose reading's `bound_kind` is not
  `clear_area` (`build_here`, `gather`, `go_to`, `other`), MUST NOT be marked,
  and keeps today's behaviour (no drops, whole-volume air, feet-cell upward
  anchor, every breakable block removed). The agent MUST NOT parse, match, or
  regex `plan.task` (or any prose) to decide whether an order is a mining order.
- Both clear paths MUST be marked: a `BUILD clear` the exec-time rewrite
  synthesised from a `MINE`/`DIG`/`EXCAVATE` directive, and a `BUILD clear` the
  planner emitted itself on the promoted plan.
- The marks MUST survive the directive pipeline: `_repair_directive` and
  `_apply_order_volume` MUST NOT drop `extra.collect`, `extra.clear_scope` or
  `extra.depth_below` from the directive. `_apply_order_volume` MUST keep
  writing only `extra.size`, `extra.depth` (z-extent) and `extra.height`; it
  MUST NOT drop `extra.depth_below` — on a snap it re-derives it (see the
  volume requirement), and otherwise leaves it as marked.
- A plain "clear this box" order that plans directly (no clarify, no promoted
  reading — the `clear_area` task shape) MUST NOT be marked. Its grading (all
  cells of the box air) is unaffected either way: drops do not change what the
  volume contains, and a plain clear keeps the legs it has today.
- Consequence, stated plainly: a mining-type order that plans directly, without
  a clarify, has no promoted reading and its clear is not marked; a later
  direct-plan mining path would have to carry its own mark.

#### Scenario: A synthesised clear on a promoted clear_area plan is marked
- GIVEN a plan promoted from a clarify reading with `bound_kind` `clear_area`
- AND the exec call returns a `MINE` directive that the exec-time rewrite
  synthesises into a `BUILD clear`
- WHEN `_step` dispatches the directive
- THEN the dispatched `BUILD clear` MUST carry `extra.collect = "drops"`,
  `extra.clear_scope = "terrain"` and `extra.depth_below`
- AND the plan's clear delivers drops

#### Scenario: The planner's own clear on a promoted clear_area plan is marked
- GIVEN a plan promoted from a clarify reading with `bound_kind` `clear_area`
- AND the exec call returns a `BUILD clear` directive itself (no `MINE` to
  rewrite)
- WHEN `_step` dispatches the directive
- THEN the dispatched `BUILD clear` MUST carry `extra.collect = "drops"`,
  `extra.clear_scope = "terrain"` and `extra.depth_below`

#### Scenario: The downward key is not the z-extent key
- GIVEN a synthesised 16x16 clear on a promoted `clear_area` reading, whose
  `extra.depth` is `16` (the z-extent)
- WHEN the mining-clear markers are applied
- THEN `extra.depth` stays `16` (the z-extent)
- AND the downward extent is on `extra.depth_below`, never written over
  `extra.depth`

#### Scenario: A clear on a plan not promoted from clear_area is not marked
- GIVEN a plan with no promoted reading, or a promoted reading whose
  `bound_kind` is `build_here`, `gather`, `go_to`, or `other`
- AND the subtask's directives contain a `BUILD clear`
- WHEN `_step` dispatches the directive
- THEN the dispatched `BUILD clear` MUST carry none of `collect`, `clear_scope`,
  `depth_below`
- AND the clear keeps today's behaviour (no drops, whole-volume air, every block
  removed)

#### Scenario: The mark is decided from the reading, never the order text
- GIVEN a plan promoted from a `clear_area` reading whose `plan.task` is any
  wording
- WHEN the markers are applied
- THEN the decision reads only `plan.meta["promoted_from_clarify"]`
- AND no code path in the agent parses or matches `plan.task` to find a mining
  order

#### Scenario: The marker test starts the way real runs do
- GIVEN a plan promoted through the promotion seam: its subtasks carry no
  directives yet, and the reading is stored on `plan.meta["promoted_from_clarify"]`
- AND `l3_planner.call_exec` is stubbed to return the planner's output shape
  (`[MINE …]` for one case, `[BUILD clear …]` for another)
- WHEN `_step` runs that subtask
- THEN the dispatched directive is a `BUILD clear` carrying
  `extra.collect = "drops"`, `extra.clear_scope = "terrain"` and
  `extra.depth_below`
- AND at promotion time the subtasks carried no directive and no marker was
  applied there; the markers were applied in `_step` over the directive the exec
  call returned

### Requirement: A mining clear reaches below the feet as well as above them

A clear on a promoted `clear_area` plan is a **mining clear**: the player asked
for the blocks on the island, so the volume it clears MUST reach the ground
under the bot, not only the air in front of it. The volume is the bot's feet
cell extended downward by `extra.depth_below` cells and upward by `height` as
before.

- **One model, stated once.** The directive origin is the **box minimum**
  (`x0 = feet.x - size/2`, `y0 = feet.y - depth_below`, `z0 = feet.z - size/2`).
  The mod sweeps `height + depth_below` layers from the origin upward — the
  existing `height` layers **above the feet** plus the `depth_below` layers
  **below the feet** — so the box is
  `y = origin.y .. origin.y + height + depth_below - 1` and the **feet cell is
  `origin.y + depth_below`**. The upward extent is unchanged (a plain clear of
  `height` 4 at feet 112 covers 112..115; a mining clear with `depth_below` 3
  and `height` 4 covers 109..115, feet still at 112). The mod reads
  `extra.clear_scope` and `extra.depth_below`; it derives the feet y as
  `origin.y + depth_below` and **needs no extra field** for it.
- The directive carries `extra.depth_below` (a positive integer, as a string)
  measured in layers below the feet cell, clamped to `CLEAR_AREA_MAX_DEPTH = 8`
  — the same "smaller of the model's number and the cap" rule as `height`,
  never larger than the cap. The reading's `height` keeps its upward meaning;
  the downward extent is its own field so a reading cannot grow the volume on
  both sides with one number.
- The default when a `clear_area` reading names no downward depth MUST be
  `CLEAR_AREA_DEFAULT_DEPTH = 3` layers below the feet cell. A reading whose
  `depth_below` is absent, unreadable, non-positive or 1 MUST get the default,
  mirroring `CLEAR_AREA_DEFAULT_HEIGHT` for `height` (a 1-layer downward box
  would remove only the block the bot stands on).
- The block the bot stands on is NOT a reason to keep the bot in place: the
  mining clear does not depend on its own standing cell being outside the
  volume. Before the clear starts, the bot MUST be teleported clear of the
  footprint — the same attended-position rule every `BUILD` already uses — so
  the bot never drops into the hole it is digging. The teleport's **y MUST be
  the original feet cell** (`origin.y + depth_below`, computed by the mod),
  NOT the directive's origin y: for a mining clear the origin is the lowest
  layer below the feet, so reusing `dy` would place the bot `depth_below` layers
  underground, inside the stone it is about to remove. The teleport is to
  `(dx - 2, origin.y + depth_below, dz - 2)`. A plain clear (no `clear_scope`)
  keeps the feet-cell upward-only anchor and its "never include the block the
  bot stands on" rule unchanged (and its `dy` is already the feet cell).
- The order-named-volume snap (`_apply_order_volume`) MUST apply to a mining
  clear's volume the same way: when the order names the box, the order's
  coordinates win and the extent matches the box the order stated. A mining
  clear's vertical extent is `height + depth_below`; the snap matches `size`
  and that vertical extent against the order's box, writes `extra.size` and
  `extra.depth` (z-extent) as today, and re-derives
  `depth_below = clamp(feet_y - order_volume.y, 0, CLEAR_AREA_MAX_DEPTH)` — 0
  when the order box starts at or above the feet, capped at 8 below them.
  `extra.height` is then the part of the order box **above the feet cell**:
  `extra.height = order_volume.height - depth_below`, the order box's own
  height minus the layers now below the feet. With `depth_below =
  clamp(feet_y - order_volume.y, 0, CLEAR_AREA_MAX_DEPTH)` this is:
  `order_volume.height - (feet_y - order_volume.y)` while the clamp is not
  hit (a box 59..64, 6 tall, with the feet at 64 gives `depth_below` 5 and
  `height` 1 — the box ends at the feet cell), `order_volume.height` when
  `depth_below` clamps to 0 (the order box starts at or above the feet, so
  the whole box is above the feet cell and the sweep is exactly the order's
  box), and `order_volume.height - CLEAR_AREA_MAX_DEPTH` when the cap at 8
  bites (the box's bottom stops at `feet_y - 8` and its top stays `y1` — a
  box 40..55, 16 tall, with the feet at 64 gives `depth_below` 8 and
  `height` 8). The mod's sweep of `height + depth_below` layers from the
  origin is therefore always the order's `order_volume.height`, so the box's
  top is always the order's `y1`. It MUST NOT use the raw order height as
  `height` (that would sweep `depth_below` layers past `y1`) and MUST NOT
  drop `depth_below`.
  Because a mining clear's `height` is `vertical_extent - depth_below`, a snap
  that compared the raw `height` to the order's `y1 - y0 + 1` would not fire;
  the comparison MUST use `height + depth_below`.
- When the bot's position cannot be read at exec time, a mining clear's
  synthesis MUST NOT place a box anchored on a guessed origin (the existing
  `clear_area` rule stands); the downward extent is only applied once the
  origin is the bot's real feet cell.

#### Scenario: A mining clear's volume reaches the ground below the feet
- GIVEN a plan promoted from a `clear_area` reading with `size` 16, `height` 4
  and `depth_below` 3
- AND the bot stands at a readable position at feet y 112 with ground at y 111
- WHEN the plan is promoted and the subtask's directives are produced at exec time
- THEN the dispatched `BUILD clear` carries `extra.clear_scope = "terrain"`,
  `extra.depth_below = "3"` and origin `y0 = 109` (feet 112 - 3)
- AND its volume is 109..115 (height 4 above the feet, 3 below it, 7 layers
  from the origin)
- AND the clear removes the terrain cells at the feet layer and down to
  `depth_below` layers below it

#### Scenario: The clear's teleport stays on the standing surface, not the box bottom
- GIVEN a mining clear whose box reaches `depth_below` 3 layers below the bot's
  feet (feet at `y` 112, origin 109, box 109..115)
- WHEN the bot is teleported clear of the footprint at start
- THEN the bot's landing y is the original feet y (112 = `origin.y + 3`), NOT
  the box's lowest layer (109)
- AND the bot is not placed inside the stone the volume is about to remove
- AND the same rule holds for the synthesised path and the planner's own
  `BUILD clear` path

#### Scenario: A reading's downward depth is clamped, never enlarged
- GIVEN a `clear_area` reading with `depth_below` 40
- WHEN the volume is synthesised
- THEN the downward extent MUST be at most `CLEAR_AREA_MAX_DEPTH` (8) layers
- AND no value larger than the cap reaches a directive

#### Scenario: A reading with no downward depth gets the default
- GIVEN a `clear_area` reading with a usable `size`, `height`, and a
  `depth_below` that is absent, unreadable, zero, negative or 1
- WHEN the subtask's directives are produced at exec time
- THEN the synthesised clear's downward extent MUST be
  `CLEAR_AREA_DEFAULT_DEPTH` (3)

#### Scenario: A plain clear keeps the upward-only anchor
- GIVEN a `BUILD clear` with no `clear_scope` marker (the `clear_area` task
  shape, or a building pocket)
- WHEN the clear is dispatched
- THEN its volume starts at the feet cell and extends upward only
- AND the block the bot stands on and the cells below it are NOT in the volume

#### Scenario: The order-named box wins for a mining clear
- GIVEN a mining clear whose `size` is 16 and `height + depth_below` is 8
- AND the order names a box from `y0` 116 to `y1` 123
- WHEN `_apply_order_volume` snaps the directive
- THEN the origin is the order's min corner and the box is 116..123
- AND `extra.depth_below` is `clamp(feet_y - 116, 0, 8)`, and the z-extent key
  `extra.depth` still holds the order's z-extent
- AND `extra.height` is `order_volume.height - depth_below` so the box top
  stays 123 whatever the clamp did to the bottom

#### Scenario: A snapped height stays the box top when a clamp bites
- GIVEN a mining clear snapped to an order box 6 layers tall from `y0` 59 to
  `y1` 64, with the bot's feet at y 64 (so `feet_y - y0` is 5, inside the cap)
- WHEN `_apply_order_volume` snaps the directive
- THEN `extra.depth_below` is 5 and `extra.height` is `order_volume.height
  - depth_below` = 1 (one layer above the feet cell), so the sweep is
  59..64 and ends at `y1` — NOT the raw order height 6, which would sweep
  59..69
- AND for a deeper order box from `y0` 40 to `y1` 55 (16 tall) with the feet
  at y 64 (feet_y - y0 = 24, capped at 8): `extra.depth_below` is 8, the
  origin is 40, and `extra.height` is `order_volume.height - depth_below`
  = 16 - 8 = 8, so the sweep is 40..55 — the top is still `y1`, and the
  cap's effect is the bottom only

#### Scenario: A snap where the order box starts above the feet keeps the whole box above the feet
- GIVEN a mining clear snapped to an order box from `y0` 116 to `y1` 121 (6
  layers tall) with the bot's feet at y 64 (the box is above the bot)
- WHEN `_apply_order_volume` snaps the directive
- THEN `extra.depth_below` is `clamp(64 - 116, 0, 8)` = 0 (nothing below the
  feet belongs to the order's box)
- AND `extra.height` is `order_volume.height` = 6 — when `depth_below` is
  clamped to 0 the whole box is above the feet cell, the height is the
  order box's own height and the sweep is 116..121

#### Scenario: Completion of a mining clear is judged on terrain, not every cell air
- GIVEN a mining clear on a promoted `clear_area` plan
- WHEN the subtask's completion is evaluated
- THEN the criterion MUST be met when no natural-terrain block remains in the
  volume (the terrain-emptied check) — a built block left standing in the volume
  does not block it
- AND for a plain clear the criterion MUST remain the every-cell-air clause
  (`_derive_build_criteria`) unchanged

### Requirement: A mining clear removes natural terrain only

A mining clear MUST remove only natural terrain blocks; the built or planted
blocks a village or a player's build put in the volume MUST stay standing. The
distinction is the vanilla block tags (not a tag guess), the same family the o1
grade counts (`agent/testing/world_checks.py: MINING_DROPS` — a set of *drops*,
not block ids; do not copy it as the block set): stone, dirt, sand and the ores.

- The natural-terrain boundary MUST be the vanilla block tags that hold only
  natural ground: `#minecraft:base_stone_overworld` (`stone`, `granite`,
  `diorite`, `andesite`, `tuff`, `deepslate`), `#minecraft:dirt`,
  `#minecraft:sand`, the eight per-ore tags (`#minecraft:coal_ores`,
  `#minecraft:iron_ores`, `#minecraft:copper_ores`, `#minecraft:gold_ores`,
  `#minecraft:redstone_ores`, `#minecraft:lapis_ores`,
  `#minecraft:diamond_ores`, `#minecraft:emerald_ores`), `#minecraft:base_stone_nether`
  (`netherrack`, `basalt`, `blackstone`), plus three loose ground blocks that have
  no ground-only vanilla block tag and are matched by block-id equality:
  `minecraft:gravel`, `minecraft:soul_soil`, `minecraft:clay`. The test
  is `BlockState.is(tag)` / block-id equality, never a string match on a
  block's name. `sculk_replaceable_world_gen` MUST NOT be the boundary: it
  contains built blocks (`deepslate_bricks`, `deepslate_tiles`,
  `cobbled_deepslate`). `raw_iron`/`raw_copper`/`raw_gold` are items, not
  blocks; their source blocks are the ores.
- A `BUILD clear` with no `clear_scope` marker (a plain clear) is NOT
  terrain-restricted: it MUST remove every breakable block in its volume, as
  today.
- A mining clear MUST NEVER remove a block that is not natural terrain: a
  structure block (planks, stone bricks, slabs, stairs, fences, doors, lanterns,
  books, chains, glass, wool, chests), a player-placed block, or a log/leaf it
  did not find in the terrain family MUST stay standing. It still counts the
  volume as cleared when only terrain remains (planted and built cells are
  skipped, not removed, and MUST NOT fail the clear).
- The per-tick cap and the no-extra-world-scan rule stand: the terrain test
  reads only the block state of a cell already in the volume, and the clear
  MUST NOT search for terrain outside the volume.

#### Scenario: Built blocks in a mining clear's volume are left standing
- GIVEN a mining clear whose volume contains village blocks (planks, stone
  bricks, lanterns) and terrain (stone, dirt) under and around them
- WHEN the clear runs
- THEN the terrain cells are removed and their drops delivered
- AND the village blocks MUST remain in place and MUST NOT fail the clear

#### Scenario: A mining clear is judged on terrain, not on every cell
- GIVEN a mining clear that has removed every terrain block in its volume
- AND a village block in the volume was left standing
- WHEN the subtask's completion is evaluated
- THEN the criterion MUST be met when no natural-terrain block remains in the
  volume
- AND the built cell standing MUST NOT fail it

#### Scenario: A plain clear still removes every breakable block
- GIVEN a `BUILD clear` with no `clear_scope` marker
- WHEN it removes a volume that holds a structure block and terrain
- THEN both MUST be removed

#### Scenario: Terrain is decided by the vanilla block tags, never by name
- GIVEN a mining clear on a block whose id is in
  `#minecraft:base_stone_overworld`, `#minecraft:dirt`, `#minecraft:sand` or
  one of the eight per-ore tags, or is `minecraft:gravel`, `minecraft:clay`,
  `minecraft:soul_soil`, `minecraft:netherrack`, `minecraft:basalt` or
  `minecraft:blackstone`
- WHEN the clear classifies that cell
- THEN the cell MUST be treated as terrain
- AND a block outside those tags and that block-id list (a plank, a stone
  brick, a deepslate brick) MUST be treated as built and left standing

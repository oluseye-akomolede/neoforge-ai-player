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
under the bot, not only the air in front of it. At synthesis the volume is a
per-column sweep from each column's terrain surface `S(x, z)` (found by the
mod at start) downward by `extra.depth_below` cells and upward by the reading's
`height` as before; a snap then moves it to the order's own box as-is.

- **One model, stated once.** Two different facts are never derived from one
  another: **where the box is** and **where the bot's feet are**.
  - The directive origin is the **box minimum**
    (`x0 = feet.x - size/2`, `y0 = feet.y - depth_below`, `z0 = feet.z - size/2`)
    and the mod sweeps the directive's `extra.height` layers upward from it —
    the swept box is `y = origin.y .. origin.y + extra.height - 1` — for a
    plain clear and for a mining clear snapped to an order box. A synthesised
    mining clear (no order box) is the exception: its `y0` is never the anchor
    — the mod finds each column's terrain surface `S(x, z)` at start and
    sweeps `S(x, z) - depth_below + 1 .. S(x, z) + height_up` per column (see
    the terrain-surface anchor requirement below and the bot-behaviors
    delta's single box model).
  - The bot's **feet y is carried explicitly** as `extra.feet_y` (a string
    integer, the feet cell read at synthesis), and is the only source of a
    teleport y. It MUST NEVER be derived from `origin.y` and `depth_below`:
    once the order's box wins (see the snap requirement) the origin can be the
    order's `y0` with a clamp-limited `depth_below`, so `origin.y +
    depth_below` is neither the feet cell nor even inside the bot's standing
    surface (an order box 40..55 with the feet at 64 and `depth_below` 8 gives
    40 + 8 = 48, underground in the stone the clear is about to remove; an
    order box above the feet with `depth_below` 0 gives the origin 116, inside
    the volume, not feet 64).
  - `extra.depth_below` is a **hint** of how many layers the box holds below
    the feet (`clamp(feet_y - origin.y, 0, 8)`), for the terrain/volume
    reasoning and the snap; it is not an anchor and the mod MUST NOT use it in
    a teleport formula. The mod reads `extra.clear_scope`, `extra.depth_below`
    and `extra.feet_y`.
  - The upward extent is unchanged (a plain clear of `height` 4 at feet 112
    covers 112..115; a synthesised mining clear with `depth_below` 3 and
    height_up 4 sweeps `S(x, z) - 3 + 1 .. S(x, z) + 4` per column, feet still
    at 112, `extra.feet_y` = 112; the planner writes no surface y).
- The directive carries `extra.depth_below` (a positive integer, as a string)
  measured in layers of ground **including the surface cell** (the sweep holds
  `S(x, z)` and `depth_below - 1` more layers below it), clamped to
  `CLEAR_AREA_MAX_DEPTH = 8` — the same "smaller of the model's number and the
  cap" rule as `height`, never larger than the cap. The reading's `height`
  keeps its upward meaning; the downward extent is its own field so a reading
  cannot grow the volume on both sides with one number. With `S(x, z)` = the
  column surface, the sweep is `S(x, z) - depth_below + 1 .. S(x, z) +
  height_up`; on flat ground (`S` = feet − 1) this is exactly the feet-anchored
  box `feet_y - depth_below .. feet_y + height_up - 1`.
- The default when a `clear_area` reading names no downward depth MUST be
  `CLEAR_AREA_DEFAULT_DEPTH = 3` layers of ground (surface cell included),
  i.e. 2 layers below the surface cell. A reading whose `depth_below` is
  absent, unreadable, non-positive or 1 MUST get the default, mirroring
  `CLEAR_AREA_DEFAULT_HEIGHT` for `height` (a 1-layer downward box would
  remove only the block the bot stands on).
- The block the bot stands on is NOT a reason to keep the bot in place: the
  mining clear does not depend on its own standing cell being outside the
  volume. Before the clear starts, the bot MUST be teleported clear of the
  footprint — the same attended-position rule every `BUILD` already uses — so
  the bot never drops into the hole it is digging. The teleport's **y MUST be
  `extra.feet_y`** — the bot's real feet y, set at synthesis — and NEVER
  `origin.y` (the box bottom) or `origin.y + depth_below`: the latter is not
  the feet cell once an order box has moved the origin (see the one-model
  bullet). The teleport is to `(dx - 2, extra.feet_y, dz - 2)` — x and z outside
  the footprint (`dx - 2` is two blocks clear of the box's min x). A plain clear
  (no `clear_scope`) keeps the feet-cell upward-only anchor and its "never
  include the block the bot stands on" rule unchanged (and its `dy` is already
  the feet cell, with no `feet_y` field). A mining clear that carries NO
  usable `extra.feet_y` MUST NOT start: the mod fails the directive before any
  block is touched, naming `feet_y missing` (its origin is the box minimum, so
  the `origin.y` fallback would bury the bot) — the synthesis-time `feet_y`
  contract is therefore hard, not best-effort.
- **The order's box wins as-is.** The order-named-volume snap
  (`_apply_order_volume`) applies to a mining clear the same way it applies to
  every other clear: when the order names the box, the order's coordinates and
  extent win. The snap matches `size` and the directive's vertical extent
  (`extra.height`) against the order's box, writes `extra.size`, `extra.depth`
  (z-extent) and `extra.height = order_volume.height` as today, and re-derives
  `depth_below = clamp(feet_y - order_volume.y, 0, CLEAR_AREA_MAX_DEPTH)` (0
  when the order box starts at or above the feet, capped at 8 below them) as a
  hint only. The swept box is then exactly the order's `y0 .. y1` — the
  order's own `height`, never reduced and never extended, whatever the clamp
  did. It MUST NOT drop `depth_below` or `feet_y`.
  The teleport y is the bot's real feet y from `extra.feet_y` and is never
  recomputed from the snapped origin: the bot stands at `(dx - 2, feet_y,
  dz - 2)`, x/z outside the footprint and the feet cell unchanged (a box
  40..55 with feet at 64 lands the bot at 64, not 48; a box 116..121 with
  feet at 64 lands the bot at 64, not 116).
- When the bot's position cannot be read at exec time, a mining clear's
  synthesis MUST NOT place a box anchored on a guessed origin (the existing
  `clear_area` rule stands); the downward extent is only applied once the
  origin is the bot's real feet cell.
- **The terrain-surface anchor (a canopy spawn).** A synthesised mining clear
  is anchored by the mod at the **per-column terrain surface**, not at
  `feet_y` and not at one layer picked by a maximum over the footprint — the
  surface is a world fact the planner cannot know and MUST NOT guess (the eval
  world's spawn is on a cherry canopy at y 118 with the ground at y 113; a box
  anchored at `feet_y - depth_below` held 5 terrain blocks while the ground
  holds 2015, and y 115..121 holds a few stray terrain cells over the ground,
  probe row `4ea2a2dc`). The agent therefore writes NO surface height into
  the directive: it keeps writing `size`, `height` (= the reading's upward
  height + `depth_below`), `depth_below` and `feet_y` exactly as it does
  today, and the mod finds each column's surface at `BuildBehavior.start`
  (column `S(x, z)`, sweep `S(x, z) - depth_below + 1 .. S(x, z) + height_up`
  — the bot-behaviors delta states the single box model). `extra.depth_below`
  MUST be read as counting down from the column surface the mod found, not
  from `feet_y` — the directive's `y0` is never the anchor for a synthesised
  mining clear. The agent MUST NOT write `surface_y` or re-anchor the origin
  on any surface guess.
- **The criterion is the mod-reported count over the swept cells, not the
  bounding box.** A mining clear's terrain criterion is `terrain_left == 0`,
  where `terrain_left` is the count the mod reports in the clear directive's
  result: the natural-terrain blocks left inside its own per-column sweeps
  (`S(x, z) - depth_below + 1 .. S(x, z) + height_up` for each non-void
  column; cells in the bounding box outside every column's sweep are not
  counted). The agent does not evaluate the terrain itself and does not
  re-derive a per-column range — only the mod knows `S(x, z)`. It is never
  the bounding box of the sweeps (`y0 = min S(x, z) - depth_below + 1`, `y1 =
  max S(x, z) + height_up`): a bounding-box "no natural terrain" criterion
  would stay False forever on a stray cell (the 111..120 box when the stray
  column sweeps 114..120 and its 113 is never swept), so the plan would
  never complete. It is also not the `feet_y - depth_below` anchor the
  directive's `y0` carried before the surface was known: a criterion written
  for the feet-anchored box (the o1 box y 115..121, which holds 5 terrain
  blocks) MUST NOT be reported complete while the surface sweep (y 111..117)
  is the one the mod swept and built. If the mod refuses the clear at start
  (`no terrain within cap`, no block removed), the subtask fails on that
  refusal — it is not a completed clear.
- **The surface anchor does not touch the order box or the teleport.** A
  mining clear snapped to an order box (`_apply_order_volume`) keeps that box
  as-is: the surface search does not run, the origin, `extra.height` and the
  carried `extra.feet_y` are the order's. The teleport y is still
  `extra.feet_y` (the real feet, never the surface, never the origin) and a
  mining clear with no usable `extra.feet_y` is still refused naming `feet_y
  missing`. A plain clear is untouched (no surface search, upward-only anchor
  at the feet cell).

#### Scenario: A mining clear's volume reaches the ground below the feet
- GIVEN a plan promoted from a `clear_area` reading with `size` 16, `height` 4
  and `depth_below` 3
- AND the bot stands at a readable position at feet y 112 with the ground
  surface at y 111 in every column
- WHEN the plan is promoted and the subtask's directives are produced at exec time
- THEN the dispatched `BUILD clear` carries `extra.clear_scope = "terrain"`,
  `extra.depth_below = "3"`, `extra.feet_y = "112"` and `extra.height = 7`
  (height_up 4 + depth_below 3); the planner writes no surface y and the
  directive's origin is the box minimum the mod finds from the surface
- AND the mod finds `S(x, z)` = 111 in every column and sweeps
  `S - 3 + 1 .. S + 4` = 109..115 (7 layers) — the same 7 layers the
  feet-anchored box `feet_y - depth_below .. feet_y + 4 - 1` gives on flat
  ground (`S` = feet − 1), so flat ground is unchanged from today
- AND the clear removes the terrain cells at the feet layer and down to
  `depth_below` layers below the surface it stands on

#### Scenario: The clear's teleport stays on the standing surface, not the box bottom
- GIVEN a mining clear whose per-column sweep reaches `depth_below` 3 layers
  of ground below the bot's feet (feet at `y` 112, ground surface 111, sweep
  109..115)
- WHEN the bot is teleported clear of the footprint at start
- THEN the bot's landing y is `extra.feet_y` (112), NOT the sweep's lowest
  layer (109)
- AND the bot is not placed inside the stone the volume is about to remove
- AND the same rule holds for the synthesised path and the planner's own
  `BUILD clear` path ("A teleport for a mining clear lands at the carried feet y", bot-behaviors)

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
- GIVEN a mining clear whose `size` is 16 and whose box is 8 layers tall
  (`extra.height` 8)
- AND the order names a box from `y0` 116 to `y1` 123
- WHEN `_apply_order_volume` snaps the directive
- THEN the origin is the order's min corner and the box is 116..123
- AND `extra.depth_below` is `clamp(feet_y - 116, 0, 8)` and the z-extent key
  `extra.depth` still holds the order's z-extent
- AND `extra.height` is `order_volume.height` = 8, so the sweep is exactly the
  order's box whatever the clamp did to `depth_below`

#### Scenario: A snapped clear teleports to the bot's real feet y when the cap bites
- GIVEN a mining clear snapped to a deep order box from `y0` 40 to `y1` 55 (16
  layers tall) with the bot's feet at y 64 (so `feet_y - y0` is 24, capped)
- WHEN `_apply_order_volume` snaps the directive and `BuildBehavior.start`
  teleports the bot clear of the footprint
- THEN `extra.depth_below` is 8 (the cap; a hint only) and `extra.height` is 16
  — the sweep is 40..55
- AND the teleport y is `extra.feet_y` = 64: the bot lands at 64, **outside**
  the 40..55 volume, NOT at `origin.y + depth_below` = 48 (underground, inside
  the box)

#### Scenario: A snapped clear teleports to the bot's real feet y when the box is above the feet
- GIVEN a mining clear snapped to an order box from `y0` 116 to `y1` 121 (6
  layers tall) with the bot's feet at y 64 (the box is above the bot)
- WHEN `_apply_order_volume` snaps the directive and `BuildBehavior.start`
  teleports the bot clear of the footprint
- THEN `extra.depth_below` is `clamp(64 - 116, 0, 8)` = 0 and `extra.height` is
  `order_volume.height` = 6 — the sweep is 116..121
- AND the teleport y is `extra.feet_y` = 64: the bot lands at 64, **outside**
  the 116..121 volume, NOT at the origin 116 (inside it)

#### Scenario: A canopy spawn's mining clear is anchored at the column surfaces, not the feet
- GIVEN the o1 world: the bot's feet at y 118 on cherry leaves (y 115..121
  leaves and village build), the ground at y 113 (a sample: y 113 holds 166
  non-air cells of the 256 columns, probe row `4ea2a2dc`; the column surfaces
  in the ground-column sample are 109..113, not all 113), and 5 stray terrain
  cells somewhere in y 115..121 (the probe records only the region-A counts in
  y 115..121, not their y)
- AND a promoted `clear_area` reading with `size` 16, `height` 4 and
  `depth_below` 3
- WHEN the plan is dispatched and `BuildBehavior.start` runs
- THEN a column whose surface `S(x, z)` is 113 sweeps y 111..117 (`S - 3 + 1
  .. S + 4`), NOT the feet-anchored 115..121; a column whose own surface is a
  stray cell layer (y >= 115) sweeps from that layer, so the bounding box top
  is at least 119, not 117 (a stray at y 115 gives a top of 119, a stray at
  y 116 a top of 120)
- AND the directive carries `depth_below` 3 (now counted from the column
  surface, not from the feet) and the sweep holds well over 16 natural-terrain
  cells — the ground's terrain below the feet plus the stray cells (the 2015
  figure is the y 105..126 count, an upper bound; terrain below the sweep's
  111 is not reached) so the o1 "mined >= 16" bar is reachable
- AND the leaves and the village build above the surface are not cleared
  (skipped by the terrain boundary, not by the box)

#### Scenario: One stray terrain cell over the ground does not lift the box off the ground
- GIVEN the same canopy world EXCEPT one footprint column has a cobblestone
  at y 116 over the ground at y 113 (the probe found 5 such stray terrain
  cells in y 115..121: 3 stone, 2 dirt)
- WHEN `BuildBehavior.start` runs
- THEN that column's surface is 116 and its sweep is 114..120 (its ground at
  y 113 is below the sweep's bottom 114, not in it), the other 255 columns
  sweep 111..117 from their own y 113 surface
- AND the box collects well over 16 natural-terrain blocks (the 255-column
  ground plus the stray cell in this one) and `world_check`'s "mined items
  rose by >= 16" bar is reachable — never a box lifted above the ground by
  the one stray cell
- AND after the clear the criterion is True: the mod reports `terrain_left`
  = 0 — the terrain blocks left in its per-column sweeps (the stray column
  114..120 clear, its never-swept 113 not counted) — and the criterion
  is `terrain_left == 0`; it MUST NOT be "no natural terrain in the 111..120
  bounding box", which would stay False forever

#### Scenario: Completion is judged on the surface-anchored box the mod swept, not the feet-anchored one
- GIVEN the o1 world and the same reading as above
- WHEN the subtask's completion is evaluated
- THEN the terrain criterion covers the cells the mod actually swept (per
  column `S(x, z) - 3 + 1 .. S(x, z) + 4`; on flat ground at S 113 that is
  111..117), not the pre-surface feet anchor y 115..121, and never the
  bounding box of the sweeps when columns differ
- AND a criterion written for the feet-anchored box MUST NOT report the
  subtask complete while the surface sweep is the one that was built
- AND when the mod refuses at start (`no terrain within cap`, nothing removed)
  the subtask fails on the refusal, not as a completed clear

#### Scenario: The surface anchor is decided by the mod at start, never guessed by the planner
- GIVEN a synthesised mining clear anywhere (flat ground, canopy spawn, a
  pocket underground)
- WHEN the agent writes the directive
- THEN it writes no `surface_y` and no surface-derived origin: it writes
  `size`, `height`, `depth_below` (the reading's, clamped) and `feet_y` only
- AND the mod, not the planner, anchors the box at the terrain surface it
  finds at `BuildBehavior.start`; a plan whose reading gives no usable
  surface is not a reason for the planner to invent one

#### Scenario: An order box keeps its anchor and the teleport keeps its feet
- GIVEN a mining clear snapped to an order box (see "The order-named box wins
  for a mining clear")
- WHEN the snapped directive starts
- THEN no terrain-surface search runs and the box stays the order's y0..y1
- AND the teleport y is still `extra.feet_y` (never the surface, never
  `origin.y + depth_below`), and a snapped mining clear with no usable
  `extra.feet_y` is still refused naming `feet_y missing`

#### Scenario: Completion of a mining clear is judged on terrain, not every cell air
- GIVEN a mining clear on a promoted `clear_area` plan
- WHEN the subtask's completion is evaluated
- THEN the criterion MUST be `terrain_left == 0`, the mod-reported count of
  natural-terrain blocks left in its per-column sweeps (the terrain-emptied
  check) — a built block left standing in the swept cells does not count, and
  a cell in the bounding box outside every column's own sweep is not counted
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
- THEN the criterion MUST be met when `terrain_left == 0` — the mod-reported
  count of natural-terrain blocks left in the cells the clear swept (a
  synthesised mining clear: the per-column sweeps, never the bounding box;
  otherwise the clear's box)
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

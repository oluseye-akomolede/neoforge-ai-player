# REVIEW a7b2fba — mining-clear-terrain-only-below-feet (spec delta)

**Verdict: CHANGES NEEDED**

Row: `qitem-20261216123639-333a7bfb8835e53c`.
Scope: spec deltas only, no code. Branch tip `a7b2fba` (HEAD == origin), worktree `/tmp/rev-a7b2fba`.
Change: `openspec/changes/mining-clear-terrain-only-below-feet/` — `proposal.md`, `tasks.md`,
`specs/bot-behaviors/spec.md` (ADDED x2), `specs/l3-spec-driven-planning/spec.md` (ADDED x3).
Base 71a3274; a7b2fba only edits the teleport wording and tasks.md.

`openspec validate mining-clear-terrain-only-below-feet --strict` → **valid, rc=0** in `/tmp/rev-a7b2fba`.
Validation does not catch any of the four blockers below; they are internal contradictions,
non-existent tags, and a key collision with shipped code.

---

## Blockers

### B1. `extra.depth` already means the z-extent in shipped code — key collision

Shipped code, read at the rev:

- `agent/plan_orchestrator.py:1727` (synthesised clear):
  `ex.update({"size": size, "height": height, "depth": size})` — `depth` = **16** for a 16-wide clear.
- `agent/plan_orchestrator.py:2161` (`_order_volume_from_text`):
  `"size": x1 - x0 + 1, "height": y1 - y0 + 1, "depth": z1 - z0 + 1` — `depth` = **z-extent**.
- `agent/plan_orchestrator.py:2191` (`_apply_order_volume`):
  `ex["size"], ex["depth"], ex["height"] = (order_volume["size"], order_volume["depth"], order_volume["height"])`
  — **overwrites `extra.depth` with the z-extent**.
- `BuildBehavior.java:92-93` reads `size`/`length`/`width`/`height` from `extra`; it reads no `depth`
  today. So the new key is new to the mod but not new to the key space.

The delta redefines `extra.depth` as the **downward layer count** (default 3, clamp 8) and names it
as the marker the mod reads (`l3` :13-16, bot-behaviors :13-20), while also requiring at `l3` :121-123
that "_apply_order_volume MUST apply to a mining clear's volume the same way: when the order names the
box … the extent matches the box the order stated (its `height` and, if present, `depth`)".

Walk it with a mining clear on an order-named box:
1. `_rewrite_clear_area` writes `extra = {size 16, height 4, depth 16}`.
2. the mining-clear mark sets `extra.depth = 3` (downward).
3. `_apply_order_volume` matches `size`/`height` and overwrites `extra.depth` with the order's
   **z-extent** (`z1 - z0 + 1`).

The requirement "the marks MUST survive … `_apply_order_volume`" (`l3` :33-35) is satisfied only on
the letter for `depth` (the key still exists); its **value** becomes the z-extent. The mod reading
`extra.depth` as "layers below the origin" then gets 16, clamped to 8, in the wrong axis — and a
plain clear that ships `extra.depth = 16` today would, once the mod starts reading the key, be read
as a downward depth by any implementation that keys on the key alone.

Fix: name a distinct key for the downward extent (e.g. `extra.depth_below`, `extra.clear_depth`), or
state explicitly that `depth` is re-defined and the z-extent key is renamed in the same change, in
both deltas and in `_rewrite_clear_area`/`_apply_order_volume`/`_order_volume_from_text`. The delta
must also say which of the two keys `_apply_order_volume` writes.

### B2. Two contradictory definitions of `origin.y` in the same change

The **l3** delta (:111-116): "The directive's origin is therefore the box minimum
(`origin.y = feet.y - depth`); the teleport is to `(dx - 2, feet.y, dz - 2)`". Origin = **bottom**;
the scene "feet at `y` 112, box from 109 to 115" (:139-140) fits it only if `height` is changed to 7
(see B3).

The **bot-behaviors** delta (:16-20): "`height` layers from the origin upward (unchanged), and `depth`
layers **BELOW the origin** (`y = origin.y - 1` down to `origin.y - depth`)". Origin = **top**
(the feet cell); the scenario (:37-40): "the cells from `origin.y - 4` up to `origin.y` (the feet
layer) are in the sweep" — the scenario's parenthetical says `origin.y` **is** the feet layer.

A second bot-behaviors scenario (:42-47) then says "origin is `y` = feet `- depth`" — origin =
bottom. So bot-behaviors now states **both models**, two bullets apart, and its own scenario pair
contradicts itself (`origin.y - 4` up to `origin.y` = feet vs `origin.y` = feet − 4).

a7b2fba added the model-B sentence without removing the model-A bullet or scenario.

Fix: pick one model and make both deltas state it. If origin is the box minimum, bullet 1 must order
the sweep as `origin.y .. origin.y + depth + height - 1` with the feet at `origin.y + depth`;
the scenario "from `origin.y - 4` up to `origin.y` (the feet layer)" must be re-expressed. If the
origin stays the feet cell, l3's "origin.y = feet.y - depth" and the new scenario must go.

### B3. Model B shrinks the upward extent below the feet, and the "109 to 115" box contradicts the `height 4` box

Under model B (origin = `feet.y − depth`) the mod's sweep is `height` layers **from the origin
upward** (`BuildBehavior.buildClearVolume` / the clear loop sweeps `y = origin.y .. origin.y + height - 1`;
confirmed in shipped code). Feet 112, depth 3, height 4 → origin 109, sweep 109..112. The 113-115 air
that the plain clear covered (112..115 with origin at the feet, height 4) is **no longer in the
volume**. The delta says "`height` keeps its upward meaning" and "upward as before" (l3 :95-98) — not
true under model B unless the mod sweeps `depth + height` layers or the planner passes `height + depth`.

The scenario at l3 :139-141 says "feet at `y` 112, box from 109 to 115". With depth 3 that box needs
`height 7` from origin 109 (109..115); with the s1 scenario's `height 4` (:131) the box is 109..112
only. The two scenarios disagree on the box.

Fix: state the box extent in one consistent formula (origin, `height`, `depth` → top = origin + height
− 1, or origin + depth + height − 1) and make every scenario's numbers satisfy it. If "upward as
before" is the intent, the sweep must be `depth + height` layers from the origin (or height measured
from the feet, above the origin).

### B4. Non-existent vanilla tags and a non-existent `_ORES` umbrella in bot-behaviors

bot-behaviors :62-65: "decided from the vanilla block tags (`BlockTags` / `BlockState.is(...)`):
`base_stone_overworld`, `dirt`, `sand`, `gravel`, `soul_soil`, `clay`, `netherrack`, `basalt`,
`blackstone` and the ore family (`_ORES`, and the `raw_*` blocks' source ores)". Scenario :96-102:
"a cell whose block is in `#minecraft:base_stone_overworld`, `#minecraft:dirt`, `#minecraft:sand`,
`#minecraft:gravel`, `#minecraft:clay` or the ore family".

Checked against the decompiled vanilla `BlockTags.java` at this build
(`build/neoForm/neoFormJoined1.21.1-20240808.144430/steps/transformSource/transformed/net/minecraft/tags/BlockTags.java`):

- Tag constants that exist: `SAND`, `DIRT`, `BASE_STONE_OVERWORLD`; per-ore tags `COAL_ORES`,
  `IRON_ORES`, `COPPER_ORES`, `GOLD_ORES`, `REDSTONE_ORES`, `LAPIS_ORES`, `DIAMOND_ORES`,
  `EMERALD_ORES`.
- **Do not exist** as BlockTags: `GRAVEL`, `CLAY`, `SOUL_SOIL`, `NETHERRACK`, `BASALT`, `BLACKSTONE`.
  There is no `#minecraft:gravel` or `#minecraft:clay` tag. Those are block ids, not tags.
- There is **no `_ORES` umbrella tag**; only the per-ore tags. `raw_iron`/`raw_copper`/`raw_gold` are
  **items**, not blocks; their source blocks are the ores (`iron_ore`, …).

The **l3** delta (:178-186) already states this correctly: tags for `base_stone_overworld`/`dirt`/`sand`
and the eight ore tags, "plus the loose ground blocks that sit in no ground-only tag — `gravel`,
`soul_soil`, `clay`, `netherrack`, `basalt`, `blackstone`", tested by `BlockState.is(tag)` **/ block-id
equality**. The two deltas of the same change describe different mechanisms; bot-behaviors names tags
that do not exist, so an implementer following it gets a compile/runtime error or falls back to a name
match (which l3 forbids).

Fix: make bot-behaviors match l3 — three tags (`base_stone_overworld`, `dirt`, `sand`) plus the eight
per-ore tags, and six block-id equalities for `gravel`/`soul_soil`/`clay`/`netherrack`/`basalt`/`blackstone`.
Drop the `_ORES` umbrella and the `raw_*` "blocks" wording. Restate the scenario without
`#minecraft:gravel`/`#minecraft:clay`.

---

## Non-blocking notes

- **`_apply_order_volume` is only matched on `size` and `height`** (`:2178-2181`). A mining clear whose
  `size`/`height` match an order box will be snapped; its `depth` key is overwritten as in B1. Once
  B1 is fixed the match should be re-checked: if the mining clear's `size`/`height` no longer match the
  order box (e.g. because `height` changes with depth), the snap will not fire. The delta should say
  which of size/height is compared after a mining clear is marked.
- **"the same family the o1 grade counts (`agent/testing/world_checks.py: MINING_DROPS`)"** (l3 :170-173):
  `MINING_DROPS` (world_checks.py:64-74) is a set of **drops/items** (cobblestone, raw_iron, diamond,
  flint, dirt, gravel, sand, sandstone, granite, andesite, diorite, stone, deepslate …). "Same family"
  is true; it is not the same member list. No cite error — just do not let an implementer copy
  `MINING_DROPS` as the block-id set. (`sandstone` is in MINING_DROPS and not in the l3 block set; the
  delta's set is the narrower tag boundary, which is intended.)
- **`_derive_build_criteria`** — the delta says a below-feet volume must change the criteria
  (proposal/tasks), but the l3 delta does not state what the criteria string for a mining clear is, only
  that completion is "no terrain remains". Worth naming the criterion shape so the code rev cannot
  silently keep the old `every cell air` derivation.
- **Trial evidence not re-verified on this seat**: the o1 x5 counts (727/727/211/211/168, 5/5 collect,
  y=118 feet / ground y=117) and the claim that the 16×16 box "is the spawn village + cherry grove" are
  author-reported; the trial artefacts are not on this seat. Not a blocker for the spec text, but quote
  them as author-reported, not as verified.
- **a7b2fba's new teleport wording** ("the directive (or the mod) MUST carry the feet y / box top for
  it") leaves the field unspecified. Under model B there must be a field the mod reads for the feet y
  (the directive's origin is now buried); name it (`extra.feet_y`? or `origin.y + depth` computed by the
  mod — the delta says both "the directive (or the mod)", pick one).

---

## What validated fine

- `openspec validate --strict` rc=0 on the change at `a7b2fba`.
- `proposal.md` structure, tasks.md, and the counter/cap names (`CLEAR_AREA_MAX_DEPTH = 8`,
  `CLEAR_AREA_DEFAULT_DEPTH = 3`, `CLEAR_BLOCKS_PER_TICK = 16`, `CLEAR_AREA_MAX_HEIGHT = 8`) are to be
  added — not present today (expected; spec-only).
- The l3 terrain boundary (tag set + block-id list + `sculk_replaceable_world_gen` exclusion) matches
  the decompiled vanilla `BlockTags` and the reason given (`sculk_replaceable_world_gen` holds
  `deepslate_bricks`/`deepslate_tiles`/`cobbled_deepslate`).
- The teleport hazard the change fixes is real: `BuildBehavior.start` teleports to
  `(dx - 2, dy, dz - 2)` from the directive origin, so an origin at the box bottom would bury the bot.
  The fix direction in a7b2fba is right; the numbers/model it sits in are not (B2/B3).

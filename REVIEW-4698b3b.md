# REVIEW 4698b3b — mining-clear-terrain-only-below-feet (spec re-review)

Row: qitem-20261216124457-6924718e27434fb3
Rev: 4698b3b (minecraft-wt-deepseek), supersedes a7b2fba (CHANGES NEEDED, REVIEW-a7b2fba.md).
Scope: openspec only — proposal.md, tasks.md, specs/bot-behaviors/spec.md,
specs/l3-spec-driven-planning/spec.md. 4 files, +230/−118 vs its parent.
`openspec validate mining-clear-terrain-only-below-feet --strict` in a detached
worktree at 4698b3b: rc=0, valid.

## Verdict: CHANGES NEEDED

The four a7b2fba blockers are closed. Two statements in the revised delta are
still wrong on the bytes, one of them factual (vanilla tag data) and one an
internal normative contradiction. Both are one-line fixes; the volume model and
its arithmetic now check out.

## a7b2fba blockers — all closed

- **B1 `extra.depth` key collision — FIXED.** The downward extent is a new key
  `extra.depth_below`; `extra.depth` stays the z-extent. Checked against the
  shipped writers at this rev: `_rewrite_clear_area` (`plan_orchestrator.py:1727`
  `depth: size`), `_order_volume_from_text` (`:2161` `depth: z1 - z0 + 1`),
  `_apply_order_volume` (`:2191` overwrites `ex["depth"]`). The delta says the
  mod MUST NOT read `extra.depth` for the downward extent.
- **B2 one origin model — FIXED.** Both deltas now state origin = box minimum
  (`y0 = feet.y - depth_below`), feet = `origin.y + depth_below`, box
  `origin.y .. origin.y + height + depth_below - 1`. The old "depth layers BELOW
  the origin" bullet is gone from bot-behaviors.
- **B3 upward extent — FIXED.** Sweep is `height + depth_below` layers from the
  origin; the arithmetic in the scenarios checks: feet 112, depth_below 3,
  height 4 → 109..115 (7 layers), feet still at 112. Consistent with
  `BuildBehavior.buildClearVolume` sweeping `height` layers from the origin
  upward (I read `buildClearVolume` at this rev: `y = 0..height-1` offsets).
- **B4 non-existent tags — FIXED.** `#minecraft:gravel`, `#minecraft:clay` and
  the `_ORES` umbrella are gone; the tag list is now the real vanilla set,
  verified against the decompiled
  `.../transformSource/transformed/net/minecraft/data/tags/VanillaBlockTagsProvider.java`
  (1.21.1 build): `BASE_STONE_OVERWORLD` (`:795`) = stone, granite, diorite,
  andesite, tuff, deepslate — exactly the delta's list; the eight per-ore tags
  are real (`:COAL_ORES` … `EMERALD_ORES`); `SCULK_REPLACEABLE_WORLD_GEN`
  (`:1684`) does contain `deepslate_bricks`, `deepslate_tiles`,
  `cobbled_deepslate` as the delta says; `#minecraft:dirt` (`:229`) is natural
  ground (dirt, grass_block, podzol, coarse_dirt, mycelium, rooted_dirt,
  moss_block, mud, muddy_mangrove_roots).

Other checks that hold at 4698b3b:
- Teleport premise is real: `BuildBehavior.java:108-114` lands the bot at
  `bot.teleport(dx - 2, dy, dz - 2)` and `dy = origin.y`; with origin = box
  minimum the bot would land `depth_below` layers underground. The delta's
  teleport rule (`dx - 2, origin.y + depth_below, dz - 2`) is the right fix.
- A plain clear's `dy` is the feet cell today: `_rewrite_clear_area`
  (`plan_orchestrator.py:1714` `x0, y0, z0 = fx - size // 2, fy, fz - size // 2`).
- `_clamp_extent` exists and applies "the smaller of the model's number and
  the cap" — the delta's clamp mirror is accurate.

## Blocker 1 (factual): "the six loose ground blocks that have **no** vanilla block tag"

bot-behaviors `spec.md:75`, l3 `spec.md:238-239`. False against vanilla 1.21.1
(`VanillaBlockTagsProvider.java`, same build):

- `BASE_STONE_NETHER` (`:802`) = netherrack, basalt, blackstone — all three are
  in a vanilla block tag, and it is exactly those three.
- `gravel` ∈ `LUSH_GROUND_REPLACEABLE` (`:879`), `AZALEA_ROOT_REPLACEABLE`
  (`:880`), `BAMBOO_PLANTABLE_ON` (`:560`), `SCULK_REPLACEABLE` (`:1667`),
  `MINEABLE_WITH_SHOVEL` (`:1401`), `ENDERMAN_HOLDABLE` (`:241`),
  `TRAIL_RUINS_REPLACEABLE` (`:1753`).
- `clay` ∈ `LUSH_GROUND_REPLACEABLE` (`:879`), `SMALL_DRIPLEAF_PLACEABLE`
  (`:890`), `AXOLOTLS_SPAWNABLE_ON` (`:1600`), `AZALEA_ROOT_REPLACEABLE`,
  `MINEABLE_WITH_SHOVEL`.
- `soul_soil` ∈ `WITHER_SUMMON_BASE_BLOCKS` (`:680`), `SOUL_SPEED_BLOCKS`
  (`:732`), `SOUL_FIRE_BASE_BLOCKS` (`:766`), `SCULK_REPLACEABLE` (`:1667`).

The proposal's own phrasing at `:45-46` ("the loose ground blocks that have no
**ground-only** tag") is the accurate one; the deltas dropped "ground-only"
and made the sentence false. Fix either way:
- say "no ground-only tag" (as the proposal does), or
- use `#minecraft:base_stone_nether` for netherrack/basalt/blackstone (its
  exact membership) and keep only gravel, soul_soil, clay as loose ids.

Not a behaviour difference (block-id equality matches them either way); it is a
false claim about the vanilla data in the normative text of both deltas, which
a reader or a later grep will take as fact.

## Blocker 2 (normative contradiction): "MUST NOT touch … (it may recompute it)"

l3 `spec.md:40-42`:

> `_apply_order_volume` MUST keep writing only `extra.size`, `extra.depth`
> (z-extent) and `extra.height`; it MUST NOT touch `extra.depth_below` (it may
> recompute it when it snaps — see the volume requirement).

"MUST NOT touch `extra.depth_below`" and "it may recompute it when it snaps"
cannot both be normative. The volume requirement (`spec.md:152-155`) says the
snap *re-derives* `extra.depth_below = feet_y - order_volume.y` (clamped), so
the snap path touches it. Reword to the one reading intended, e.g.:
"`_apply_order_volume` keeps writing only `extra.size`, `extra.depth`
(z-extent) and `extra.height`; it MUST NOT drop `extra.depth_below`; on a snap
it re-derives it (see the volume requirement)."

## Non-blocking notes

1. Comment "the snack/order box wins for a mining clear" scenario says
   `extra.depth_below is feet_y - 116 (clamped)` — "clamped" to what range is
   not stated when `feet_y - order_volume.y` is 0 or negative (order box starts
   above the feet). A word on the lower bound would remove the guess.
2. `#minecraft:dirt` includes `moss_block`, `mud`, `muddy_mangrove_roots` —
   still natural ground, so acceptable, but the delta never names them; an
   implementer using the tag gets them, and the "terrain is decided by the
   vanilla tags" scenario does not list them. Fine as long as the tag is the
   boundary (it is).
3. The o1 counts in the proposal (727/727/211/211/168 etc.) were not re-verified
   here: the trial artefacts are not on this seat. Author-reported, not
   contradicted by anything I read.
4. No code exists at this rev (spec-only change, as the row says). No tests,
   no image, no pods.

## Not established

- No implementation to run against the delta (spec-only).
- Trial counts above are author-reported, not re-derived.

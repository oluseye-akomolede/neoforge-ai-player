# REVIEW 10b0181 — mining-clear-terrain-only-below-feet (spec re-review)

Verdict: **PASS** (one non-blocking note).

Rev: `10b0181` ("spec: correct the ground tag justification and the depth_below
wording"), parent `4698b3b` (CHANGES NEEDED, REVIEW-4698b3b.md). Diff vs
`4698b3b` touches only `openspec/changes/mining-clear-terrain-only-below-feet/`:
proposal.md 4/4, specs/bot-behaviors/spec.md 3/3,
specs/l3-spec-driven-planning/spec.md 11/9 — no code, no tasks.md, no other
change. `openspec validate mining-clear-terrain-only-below-feet --strict` in a
detached worktree at `10b0181`: valid, rc=0. `git diff --check` clean.

## Blockers from REVIEW-4698b3b

### 1. FACTUAL — "the six loose ground blocks have no vanilla block tag" — CLOSED

- bot-behaviors `spec.md:75-78`: `#minecraft:base_stone_nether` (`netherrack`,
  `basalt`, `blackstone`) is now named as a tag beside `base_stone_overworld`,
  `dirt`, `sand` and the eight per-ore tags; only `minecraft:gravel`,
  `minecraft:soul_soil`, `minecraft:clay` remain loose ids, worded "no
  ground-only vanilla block tag".
- l3 `spec.md:240-243`: same split and same wording.
- proposal.md:45-47: "the vanilla ground-only tags (`base_stone_overworld`,
  `base_stone_nether`, `dirt`, `sand`, the eight per-ore tags) plus three loose
  ground blocks that have no ground-only tag (`gravel`, `soul_soil`, `clay`, by
  block-id equality)".
- Checked against the decompiled vanilla provider at this build
  (`VanillaBlockTagsProvider.java`, neoFormJoined1.21.1-20240808.144430):
  `:802` `BASE_STONE_NETHER` = `NETHERRACK`, `BASALT`, `BLACKSTONE` exactly;
  the three loose blocks have no ground-only tag — gravel/clay are in
  `LUSH_GROUND_REPLACEABLE :879` (which chains `MOSS_REPLACEABLE :878` →
  `BASE_STONE_OVERWORLD` + `DIRT`), soul_soil has none of its own — so "no
  ground-only vanilla block tag" is true for all three.
- `grep "six\|no vanilla block tag"` over the change: no stale claim left in
  proposal, either spec delta or tasks.md. tasks.md:65 "loose grounds" is
  generic and unaffected.

### 2. NORMATIVE — "MUST NOT touch `extra.depth_below`" vs re-derivation on snap — CLOSED

- l3 `spec.md:39-42`: "_apply_order_volume MUST keep writing only `extra.size`,
  `extra.depth` (z-extent) and `extra.height`; it MUST NOT drop
  `extra.depth_below` — on a snap it re-derives it (see the volume
  requirement), and otherwise leaves it as marked." One reading: not dropped;
  rewritten only on a snap. "touch" is gone.
- Snap requirement `spec.md:152-160` agrees: "re-derives `depth_below =
  clamp(feet_y - order_volume.y, 0, CLEAR_AREA_MAX_DEPTH)` — 0 when the order
  box starts at or above the feet, capped at 8 below them".
- Run through the scenarios stated at this rev: feet 112, box `y0` 116 →
  `clamp(-4, 0, 8)` = 0, box starts above the feet; box `y0` 116..123 →
  `clamp(let feet_y - 116, 0, 8)`, and the existing scenario `spec.md:211-215`
  now writes the bound as `clamp(feet_y - 116, 0, 8)` rather than "(clamped)",
  matching the requirement text and the `= 8` pin at `:127` / bot-behaviors
  `:16`. No out-of-range value is produced for either example.

## Non-blocking

- **Snap prose still says "so the box's bottom is the order's y0 and its top is
  y1" unconditionally** (`l3 spec.md:155-157`), directly after a clamp whose 0
  floor can lift the bottom above the order's `y0` (order box starting above
  the feet) and whose 8 cap can stop it short of a deeper `y0`. The sentence
  was already there at 4698b3b and is not contradicted by the clamp — the
  clamp is the operational text and the implementation will follow it — but
  "within those bounds" would make it exact. Left for the code rev or a
  wording pass; no change required for PASS.

## What still stands from REVIEW-4698b3b (re-checked at 10b0181)

- All four a7b2fba blockers remain closed (new key `extra.depth_below`, one box
  model origin = box min / feet = `origin.y + depth_below`, real vanilla tags,
  teleport at the feet cell).
- o1 counts in the proposal remain author-reported (no trial artefacts on this
  seat); no code exists yet — this is a spec-only change.

## Scope

Spec-only re-review; nothing was run beyond `openspec validate --strict` and
the greps/reads above, all from a detached worktree at `10b0181`.

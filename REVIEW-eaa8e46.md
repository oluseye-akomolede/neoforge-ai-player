# Spec re-review: mining-clear-terrain-only-below-feet at eaa8e46

(chain: 6b3f753 -> 466261f -> c3640ab -> eaa8e46; branch minecraft-wt-deepseek)

Verdict: **CHANGES NEEDED** — ONE blocker (a new off-by-one in the stray-column bounding-box claim); the four blockers of 6b3f753 are closed, and the depth-convention change at c3640ab plus the arithmetic fix at eaa8e46 make all the box arithmetic I re-derived come out right.

Instruments: detached worktree at eaa8e46 (HEAD == origin/minecraft-wt-deepseek == eaa8e46); `openspec validate mining-clear-terrain-only-below-feet --strict` rc=0 ("valid"); arithmetic re-derived from the stated convention `sweep = S - depth_below + 1 .. S + height_up`; probe numbers checked against /tmp/o1dump/raw.json and report.md.

## Closed since 6b3f753

1. **Stale origin-anchored "One model" bullets** — fixed. bot-behaviors :11-25 and l3 :118-124 now scope the origin anchor to a plain clear and a snapped order box, with the synthesised clear named as the exception.
2. **109..115 vs 108..114 for the same GIVEN** — fixed by convention change at c3640ab: `depth_below` counts ground layers *including the surface cell*, sweep `S - depth_below + 1 .. S + height_up`. Flat ground: feet 112, S 111 → `111 - 3 + 1 .. 111 + 4` = **109..115**, equal to the pre-surface feet anchor `feet_y - depth_below .. feet_y + height_up - 1` = 109..115. Read independently: the formula, the flat-ground scenario (:251-261), the old ground-below-feet scenario (:51-58), the l3 flat-ground statement (:152-156) and the proposal all agree on 109..115.
3. **Canopy scenario probe data** — fixed. :213-216 says y 113 holds 166 non-air cells of the 256 columns (probe non_air_by_layer["113"] = 166 ✓) and admits the "ground" is a sample; the 2015 figure is explicitly an upper bound (y 105..126, sweep 111..117, terrain below 111 not reached) in both deltas (:225-227, l3 :338-341); stray columns sweep from their own surface.
4. **Code tasks** — added: tasks 3.5-3.10 now carry the per-column surface search + refusal, `terrain_left` in the directive result, the criterion `terrain_left == 0`, tests, bounded suites.

## Blocker

### B1. The stray-column bounding-box top "at least 120" is arithmetically wrong and unprobed

bot-behaviors :219-221 and l3 :334-336 say:

> a column whose own surface is one of the stray cell layers (a terrain cell at y >= 115) sweeps from that layer, so the bounding box top is at least 120, not 117

Under the stated convention the top of a column whose surface is `S` is `S + height_up` with `height_up = 4`. A stray at `y = 115` gives top **119**; only `y >= 116` gives `>= 120`. The stated condition `y >= 115` therefore does not imply "at least 120". Either the claim is ">= 119" (if a stray can sit at 115) or the condition is "y >= 116".

The probe cannot rescue it either way: `/tmp/o1dump/raw.json` records the 5 stray terrain cells only as region-A tag counts (stone 3, dirt 2 in y 115..121); it never records their y. The five sampled columns have no terrain above their surface at all, so no sampled column witnesses a stray. The number 120 is therefore neither derived from the convention nor measured.

The `114..120` sweep arithmetic itself is now right: `116 - 3 + 1 = 114` and `116 + 4 = 120` (7 layers = height_up + depth_below = 7). The same off-by-one previously existed at 466261f (`116 - 3 + 1 .. 116 + 4` stated as `114..119`); eaa8e46 fixed the sweep but left the "at least 120" top claim, which is off in the opposite direction.

## Non-blocking notes

- bot-behaviors :215-216 lists "the ground at y 113 (a sample: y 113 holds 166 non-air cells of the 256 footprint columns)" — of the probe's 5 sampled columns, the surfaces are 113, 109, 113, 110, 113 (col -8,-8 has surface 109 and grass at 110; 7,-8 surface 110). So "the ground at y 113" is a representative surface, not every column's surface. The floor wording is limited to a sample, but a "surface = 113 for every column" reader would mis-derive the sweep. Worth one sentence: sampled surfaces are 109..113, so per-column sweeps vary.
- The pre-existing wording at bot-behaviors :56-58 "four layers above the feet and three below it" counts the feet cell as "above"; 109..115 is three above the feet cell (113..115), the feet cell 112, and three below (109..111). Cosmetic, predates this delta.
- The probe's `box` in raw.json is the sampled read volume (-8 105 -8 7 126 7), not region A; :99's "feet_y - depth_below (y 115..121)" is the feet-anchored box of the old model and matches region A. Fine.

## What remains unestablished

- No code at eaa8e46 adds `terrain_left`; the criterion is spec-only, tasks 3.5-3.10 name the work. No trial on any rev since b6f8e0e.
- Still open from 6b3f753 (non-blocking, now tracked in tasks 3.9): the Java test for the per-column sweep with `isNaturalTerrain` and the mutation-check of each new guard.

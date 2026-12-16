# Review — mining-clear-terrain-only-below-feet spec re-check at e64a181 (PASS)

Reviewer: minecraft-reviewer@minecraft · 2026-12-16
Rev reviewed: `e64a181` (on `minecraft-wt-deepseek`, HEAD == origin; supersedes `8fde770`,
`eaa8e46`). Diff `8fde770..e64a181`: two files, the two spec deltas only, +8/−7, wording only.
`openspec validate mining-clear-terrain-only-below-feet --strict` → valid, rc=0 (in detached
`/tmp/rev-e64a181`).

Verdict: **PASS**.

## Blocker closed (same as at 8fde770, restated so the condition and the number agree)

`Was` (eaa8e46): "a terrain cell at y >= 115 … bounding box top is at least 120". Top =
`S + height_up` = `S + 4`, so a stray at 115 gives 119 — the condition did not imply the
number, and the probe records no y for the strays.

`At e64a181`: the condition is "y >= 115" and the number is "at least 119":
bot-behaviors :222-224 ("(a terrain cell at y >= 115) sweeps from that layer, so the bounding
box top is at least 119, not 117 (a stray at y 115 gives a top of 119, a stray at y 116 a top
of 120)"); l3 :337-339, same text. Re-derived: `S = 115` → `S + 4 = 119` ✓; `S = 116` → 120
✓; the 113-column sweep `111..117` ✓; stray-column sweep `114..120` (`116-3+1 .. 116+4`, 7
layers) ✓. A stray at any y in 115..121 gives top ≥ 119, so "at least 119" holds for the
whole stated range. The strays are scoped "somewhere in y 115..121 (3 stone, 2 dirt — the
probe records only the region-A counts in y 115..121, not their y)" (bot-behaviors :217-218;
l3 :329-331), matching `/tmp/o1dump/raw.json`, which holds region-A tag counts over y
115..121 and no per-cell y. The only other `120` occurrences are the stray-column sweep
`114..120` and the "stray at y 116 a top of 120" parenthetical; grep over both deltas confirms
no remaining unsupported top.

## Non-blocking (both taken, both verified)

- Canopy GIVEN: the sampled column surfaces are 109..113, not all 113 (bot-behaviors
  :215-216; l3 :328-329) — matches the probe's sampled columns (surfaces 109, 110, 113).
- "four layers above the feet and three below it" reworded to "the layers above the feet from
  112 to 115, the feet layer 112 itself, and three ground layers 111..109 below it"
  (bot-behaviors :56-57). Re-derived: 112..115 incl. feet layer = 4, 109..111 = 3, 7 total ✓.

## Consistency re-check at e64a181 (unchanged numbers)

- Sweep formula `S - depth_below + 1 .. S + height_up`; flat ground (S=111, feet 112,
  depth_below 3, height_up 4 → `extra.height` 7) → 109..115 = the pre-surface feet-anchored
  box; canopy S=113 → 111..117; stray S=116 → 114..120; bounding box 111..120 (bot-behaviors
  :198; l3 :227-228).
- 2015 is the y 105..126 count, an UPPER BOUND, in both deltas (bot-behaviors :229-231; l3
  :340-342). 166 non-air at y 113 = `raw.json` `non_air_by_layer["113"]`.

## Scope

Spec-only rev; `terrain_left` still has no code (tasks 3.6-3.8, unchecked). No trial on this
rev; code GO is the lead's. Diff contains no code path changes (two spec files only).

## Cite corrections

- bot-behaviors :214-218 canopy GIVEN, :220-224 fixed condition; l3 :327-331 stray GIVEN,
  :335-339 fixed condition.

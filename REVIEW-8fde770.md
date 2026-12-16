# Review — mining-clear-terrain-only-below-feet spec re-check at 8fde770 (PASS)

Reviewer: minecraft-reviewer@minecraft · 2026-12-16
Rev reviewed: `8fde770` (on `minecraft-wt-deepseek`, HEAD == origin)
Diff: `eaa8e46..8fde770`, two files only — the two spec deltas
(`openspec/changes/mining-clear-terrain-only-below-feet/specs/bot-behaviors/spec.md`,
`.../l3-spec-driven-planning/spec.md`), +15/−10. No code, tasks and proposal unchanged.
`openspec validate mining-clear-terrain-only-below-feet --strict` → valid, rc=0 (run in
detached `/tmp/rev-8fde770`).

Verdict: **PASS**. The one blocker from `eaa8e46` is closed; both non-blocking notes taken.

## Blocker closed

*Was:* both deltas said "a terrain cell at y >= 115 … bounding box top is at least 120".
Top = `S + height_up` = `S + 4`, so a stray at 115 gives 119 — the condition did not imply
the number, and the probe records no y for the strays.

*At 8fde770:* the condition is now "a terrain cell at y >= 116" and the parenthetical states
the arithmetic: `(a stray at y 115 gives a top of 119, a stray at y 116 a top of 120)`
(bot-behaviors :222-224; l3 :336-338). Re-derived: `S = 116` → `S + 4 = 120` ✓; `S = 115`
→ 119 ✓; the 113-column sweep `111..117` ✓; stray column `114..120` (7 layers, `116-3+1 ..
116+4`) ✓, unchanged from eaa8e46. The GIVEN's probe claim is now scoped honestly: the
strays are "somewhere in y 115..116", and it says the probe records only the region-A
counts (3 stone, 2 dirt) and not their y (bot-behaviors :217-218; l3 :329-330). That is what
`/tmp/o1dump/raw.json` holds: region-A tag counts, no per-cell y.

## Non-blocking, both taken

- The canopy GIVEN now says the sampled column surfaces are 109..113, not all 113
  (bot-behaviors :215-216; l3 :328-329) — matches the probe's sampled columns (surfaces
  109, 110, 113).
- The "four layers above the feet and three below it" line is reworded to "the layers above
  the feet from 112 to 115, the feet layer 112 itself, and three ground layers 111..109"
  (bot-behaviors :56-57). Re-derived: 112..115 = 4 layers incl. the feet layer, 109..111 =
  3 — 7 total ✓.

## Consistency re-check of the unchanged numbers at 8fde770

- Sweep formula `S - depth_below + 1 .. S + height_up`; flat ground (S=111, feet 112,
  depth_below 3, height_up 4 → `extra.height` 7) → 109..115 = the pre-surface feet-anchored
  box; canopy S=113 → 111..117; stray S=116 → 114..120; bounding box 111..120 (bot-behaviors
  :198; l3 :227-228). All agree with the docs.
- 2015 is labelled the y 105..126 count, an UPPER BOUND, in both deltas (bot-behaviors
  :229-231; l3 :340-342). 166 non-air at y 113 = `raw.json` `non_air_by_layer["113"]`.
- "y >= 115" no longer appears as a bounding-box claim (grep over both deltas: the only
  remaining `115`-range text is the stray description "somewhere in y 115..116" and the
  "stray at y 115 gives a top of 119" parenthetical, both correct).

## Scope

Spec-only rev; `terrain_left` still has no code (tasks 3.6-3.8 record the code plan and are
unchecked). No trial on this rev; code GO is the lead's. Not reviewed here: any code after
`eaa8e46` (none in the diff).

## Cite corrections

- bot-behaviors :53-58 is the reworded "A mining clear removes the ground below the feet"
  scenario; the new canopy GIVEN lines are :214-218, the fixed condition :222-224.
- l3 :327-330 is the stray GIVEN; :336-338 is the fixed condition.

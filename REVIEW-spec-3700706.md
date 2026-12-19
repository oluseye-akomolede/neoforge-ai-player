# Spec re-review 5: world-query-coarse-to-fine at 3700706

Verdict: **CHANGES NEEDED** (small — two leftover text contradictions; the
round-4 blockers are closed).

Reviewer: minecraft-reviewer@minecraft. Worktree /tmp/rev-3700706 at 3700706.
Diff 97f14fc..3700706: 4 openspec files only (design.md, proposal.md,
tasks.md, specs/bot-behaviors/spec.md); no code, no live spec.

`openspec validate world-query-coarse-to-fine --strict`: valid. `--all
--strict`: 38 passed / 7 failed (45 items), the same baseline.

## Closed since round 4

- **Blocker: stale task 2.4 budget row** — tasks.md:15 now carries the
  corrected extent (24/54/150/486/1,734 cubes; ≤ 3.9 KB .. ≤ 278 KB whole
  512 box, ≤ 81.3 KB all absent). The superseded "164 B / 1.3 KB / 10.5 KB /
  84 KB" row is gone from tasks.md.
- **Blocker: spec §6/§7 cite** — spec.md now points at the §5 budget
  arithmetic, not §6/§7.
- **Whole-box all-absent** — design.md:138 and spec.md:25 carry 83,232 B
  (81.3 KiB) for the 512 box (1,734 × 48 = 83,232 B, correct) beside the
  ≤ 278.0 KB all-hit figure.
- **Sample answer bytes** (design.md:196-202) now sit at the ring
  worst-case bounds (15,400 / 53,800 / 199,900), not the old 512 figures.

The budget table arithmetic re-checks: rings 24/30/96/336/1,248 cubes,
×164 B hit = 3,936 / 4,920 / 15,744 / 55,104 / 204,672 B; sums 284,376 B =
277.7 KiB = 284.4 kB. Plain ×256 → 433.5 KB. 1,734 × 48 = 83,232 B. All of
it is internally consistent in KiB (3,936/1024 = 3.8 KB, 15,744/1024 = 15.4
KB, 55,104/1024 = 53.8 KB, 204,672/1024 = 199.9 KB, 59,904/1024 = 58.5 KB).

## Blocker 1 — cube section count contradicts itself (design.md:43-45, 160)

- design.md:43-45: "It comes from 16 chunk sections (4×4 chunk columns × one
  16-tall section at the cube's y-band): reading the 64³ cube reads 16 ×
  16³ = 65,536 blocks". 16 × 4,096 = 65,536 blocks = 16×16×64 — that is a
  16×16×64 slab, not a 64³ cube (262,144 blocks).
- design.md:159-161: "Reading one 64³ cube is 262,144 block positions = 64
  sections of 16³" — this is the right count (64³ / 16³ = 64 sections).
- The two sentences are both in design.md at this rev and disagree by 4×.
  The same §1 paragraph at :31-33 compounds it: "a chunk contributes
  2×2×8 = 32 of its 16³ sections to the 8 cubes of the y-band it touches".
  A 64³ cube spans 4×4 chunk columns, so each chunk column in it covers one
  16×16 horizontal slice (not 2×2), and 384/64 = 6 y-cubes do not give 8.
  Fix the cube definition to 64 sections of 16³ (4×4 chunk columns × 4
  16-tall sections), make :31-33 say what a chunk contributes to a 64³ cube
  and to the 6 y-cubes of the 384 column, and re-check the "bytes per chunk
  (all 12 sections)" column against it.

## Blocker 2 — two "58.5 KB all absent" leftovers (proposal.md:92, design.md:313)

The whole-box all-absent figure is 83,232 B (81.3 KiB). Two places still
quote 58.5 KB (which is the 512 **ring**, 4×12×1,248 = 59,904 B) as the
box figure:

- proposal.md:92: "radius 512 with 4 targets ≤ 278 KB of coarse masks worst
  case (58.5 KB all absent, 1,734 cubes)".
- design.md:312-313: "the whole 512 box is 1,734 cubes, ≤ 278 KB of zlib
  masks at 4 targets worst case (≤ 58.5 KB all absent, ≤ 433.5 KB plain)".

Both name 1,734 cubes beside 58.5 KB; the box is 1,734 × 48 = 83,232 B
(81.3 KiB) all absent. Round-4 fixed this in §5 and the spec but not in the
proposal summary row and the design's §10 Risks bullet.

## Non-blocking

- design.md:142-143 "at most 1 hit cube per 64³ cube (11 hit cubes over 8 ×
  24 = 192)" — 11/192 ≈ 5.7 %, so "at most 1 per cube" is a non sequitur
  (the 11 hit cubes are hit-rate, not per-cube hits). Minor.
- design.md:211-213 "8 targets × 5 shells × ~120 B per shell record" — 8
  targets with 6 shells (when the supplied radius is not on the ladder)
  is 48 records, ~5.8 KB, still under 16,384 B. The formula undercounts the
  shells; the bound holds. Minor.
- design.md:125-129 "`n(s) = ceil((2s+1)/64)`" and the whole-box row
  "1,734 cubes (nested; counted once)" — the n²×6 form counts each cube
  once per shell ring; the ring arithmetic (1,248 = 1,734 − 486) is right.
  No action.
- design.md:196-202 sample: the 512 shell reports `unloaded: 12` while the
  earlier shells report 0, and there is no `pending` field in the sample
  even though design.md:167-170 requires `pending` for unbuilt shells.
  Minor.

## What I did not act on (wrong arithmetic from the two lenses)

Both egm lenses claimed the coarse cube figure is off; re-checked: a 64³
cube = 8×8×8 = 512 coarse cells of 8³ blocks, one bit each = 512 bits = 64 B
plain, 12–41 B zlib. That is correct and is not the 262,144-block presence
bitmap. "512 coarse8 cubes per 64³ cube" and "345 MB of block states" are
both wrong. The 278.0 KB / 284.4 kB difference is KiB vs kB rounding: the
table's KB column is KiB (3,936/1,024 = 3.8 KB, 204,672/1,024 = 199.9 KB,
constantly), and 277.7 KiB → 278.0 KB rounds correctly. No change asked.

## /egm-review two-lens verdict (3700706)

Lenses: `egm:egm-zoom-out` and `egm:egm-design` on a read-only archive of
3700706. Overall: **NOT READY TO BUILD as written / CHANGES NEEDED** — the
same verdict as this review, document fixes only. Kept from the lenses:
the cube-section contradiction (above), the all-absent leftovers (above),
the per-shell `pending` sample gap. Rejected on arithmetic: the 64 B mask
figure (correct by definition), the 278.0 KB vs 284.4 KB difference (KiB vs
kB rounding, the table is constant), the "8 targets × 5 shells" formula
(under-counts shells, bound holds), and the `index`-cap claim (the mask
map is a separate opt-in resource with its own 413 refusal stated in
spec.md:34-39; not a contradiction).

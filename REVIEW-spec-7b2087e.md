# Spec re-review 6: world-query-coarse-to-fine at 7b2087e — PASS

Scope: `openspec/changes/world-query-coarse-to-fine/` only. Diff `3700706..7b2087e`:
1 commit, `design.md` and `proposal.md` (+16 / -15); `specs/bot-behaviors/spec.md`
and `tasks.md` unchanged; no code, no live spec.

## Round-5 blockers: both closed

1. **Cube section count** — `design.md:43-44`: a 64³ cube = 4×4 chunk columns × 4
   16-tall sections = 64 sections of 16³ (262,144 positions); `:37` table row =
   64 chunk sections. `:32-33`: a chunk contributes 4×4 = 16 of its 16³ sections
   to each of the 6 cubes of the y-band it touches (4×4 = 16 sections per band;
   4×4×4 = 64 sections total). Checked: 4×4 chunk columns × 4 columns of 16³ =
   4×4×4 = 64 sections; 64 × 4,096 = 262,144 positions. The stale "16 chunk
   sections" and "2×2×8 = 32" are gone from the whole change (grep).
2. **58.5 KB all-absent leftovers** — `design.md:315`: "≤ 83,232 B / 81.3 KiB all
   absent"; `proposal.md:92`: "81.3 KiB / 83,232 B all absent, 1,734 cubes".
   The remaining 58.5 KB mentions (`design.md:136` table row, `:143`) are the 512
   ring alone (4×12×1,248 = 59,904 B), which is correct. 1,734 × 48 = 83,232 B =
   81.3 KiB: checks out.

## Non-blockers taken

- `design.md:141-143`: "11 of the 192 measured 64³ cubes held a hit cube (≈ 5.7 %,
  median hit 37 B)" — 11/192 = 5.73 %, replaces "at most 1 hit cube per cube".
- `design.md:208-215`: the 16,384 B bound uses 6 shells (8 × 6 × ~120 B ≈ 5.8 KB)
  — max ladder length when the radius is off-ladder (`shellSequence`: start < 512
  → ladder + supplied radius). Correct.
- `design.md:200-201`: sample carries `built: true` per shell and at top level,
  matching `design.md:167` (`built: true/false` per shell; a shell not yet built
  answers `pending: true`).

## Validation at the rev

`openspec validate world-query-coarse-to-fine --strict` → valid rc 0.
`openspec validate --all --strict` → 38 passed, 7 failed (45 items): the same
pre-existing baseline.

Verdict: PASS. The lead can take the change to build.

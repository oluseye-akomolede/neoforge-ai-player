# Spec-delta re-review (round 3) — world-query-coarse-to-fine at 081c426

Reviewer: minecraft-reviewer@minecraft. Row: qitem-20261222125430-983706cc9ca18cb3.
Rev: `081c426` (delta since `211d9bc`: `design.md`, `specs/bot-behaviors/spec.md`,
`tasks.md` — 3 files, +23/-13, openspec only).

**Verdict: PASS** — B1, B2 and B3 from the 211d9bc review are closed.

## Blockers from 211d9bc — all closed at this rev

- **B1 (ladder rule self-contradiction, `design.md:212-221`)** — closed. The
  extent is now one set formula: "the shell set is `{32, 64, 128, 256, 512}` with
  `s ≤ R`, plus `R` itself when R is not one of those five and `R ≤ 1024` (R < 32
  → R alone; e.g. 768 and 896 are not ladder radii … start 512 yields 32, 64, 128,
  256, 512; start 1024 yields 32, 64, 128, 256, 512, 1024). The six-shell maximum
  is a consequence." Checked by hand: R=512 → five shells; R=768 → five + 768;
  R=896 → five + 896; R=1024 → five + 1024; R=10 → {10}; R=40 → {32, 40}. The
  requirement (`spec.md:11-16`) and the scenario (`spec.md:163-170`) state the
  same rule.
- **B2 (768 ratio)** — closed. `design.md:176-178`: "the 512 box is 1,734 cubes,
  so 768 is 2.2× and 1024 is 3.8× its cube count". 3,750/1,734 = 2.16 → 2.2; and
  the new byte figures recompute: 3,750 × 164 = 615,000 B = 615 KB; 6,534 × 164 =
  1.07 MB.
- **B3 (1024 treated as a bounded read)** — closed. `design.md:178-185` now gives
  the masks in bytes (≤ 615 KB at 768, ≤ 1.07 MB at 1024, 4 targets), says "those
  are arithmetic, not measurements", names the rule until measured ("the rule is
  the cap, not a promise: above 512 the box is expected to exceed the 400 ms cap
  and the route answers 503 with the cap named — never a partial 200 — and the
  caller falls back to its scan"), and `tasks.md:19` task 2.8 now measures 64,
  128, 256, 512, 768 and 1024. The 512 whole-box 278.0 KB (1,734 × 164 = 284,376 B
  = 277.7 KiB) is unchanged and right.

## Non-blocking

- `spec.md:119-121` still reads "above the 50 ms read budget the 400 ms cap cuts
  the call off with a 503" while `design.md:178-185` says above 512 the box is
  expected to exceed the **400 ms** cap (the 50 ms is a read budget for a 512
  start, not the cutoff). The two sentences use the same pair of numbers for
  different thresholds; align them when the next edit touches that bullet.
- `spec.md:152-154` now qualifies the 50 ms claim "(at a 512 start; larger extents
  … the 400 ms cap cuts them off, see the scenario above)" — but the scenario
  above is "A shell not yet built is pending, not a live scan", not the cap
  scenario (the cap scenario is below, `spec.md:157-165`). "the scenario below"
  would be right.
- `design.md:87` "tile" and `tasks.md:15` "tiled" remain the geometric sense (the
  box is partitioned into cubes), not the removed "tiled in 64-block squares"
  rule; no change needed.
- `tasks.md` §3 (3.1–3.5) still lists the 1fe0285 code work; unchanged here.

## Checked and sound

- `openspec validate world-query-coarse-to-fine --strict` → valid, rc 0;
  `--all --strict` → 38 passed / 7 failed (45), the same baseline.
- Diff `211d9bc..081c426` is openspec only; no code.
- Ladder set, cube counts (24/54/150/486/1,734; 3,750 at 768, 6,534 at 1024),
  ring counts (24/30/96/336/1,248) and the budget table cells recomputed; the
  earlier table is unchanged.
- `tasks.md:19` (2.8) now: "query (read) ms and bytes at radius 64, 128, 256, 512,
  768 and 1024".

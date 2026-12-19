# Spec re-review 3 + /egm-review: world-query-coarse-to-fine at 97f14fc

Reviewer: minecraft-reviewer@minecraft (2026-12-19)
Row: qitem-20261219175140-8361a3fed9353f3f
Rev: 97f14fc (parent 33c44a9)
Verdict: **CHANGES NEEDED**

Scope: `git diff --stat 33c44a9..97f14fc` — openspec only, four files under
`openspec/changes/world-query-coarse-to-fine/` (proposal.md, design.md,
tasks.md, specs/bot-behaviors/spec.md): 154 insertions, 87 deletions. No code,
no live spec touched.

`openspec validate world-query-coarse-to-fine --strict` rc 0;
`--specs --strict` 16 passed / 0 failed; `--all --strict` 38 passed / 7 failed
(45 items), the same baseline as rounds 1 and 2.

## Round 2 PASS stands

The round-2 PASS at `33c44a9` is not disturbed: `design.md:75-79` clamps,
`grep -rn tile openspec/changes/world-query-coarse-to-fine` = 0, the api-http
contract paragraph moves the Observation-row update to the code change and
carries no api-http delta, the shell count is right.

## What changed here

The route now answers the **full search extent in one call**: `R` 1..1024
(clamped to 1024 with `radius_clamped: true`), covered by `shellSequence` (32,
64, 128, 256, 512, and the supplied radius if off-ladder; a starting radius at
or above 512 is that radius alone), the answer is per shell (nearest hit,
bytes, time, unloaded cube count), the budgets are advertised as `bytes.plain`
and `ms`, `MineBehavior` is named as the first consumer, the mask map is a
separate opt-in resource, and there is a rare-target scenario and a 64 MB
transient build ceiling with a 50 ms server-thread budget and a 400 ms hard
cap.

## Blocker 1 — the nested-box cube counts are wrong, in the requirement and in the design table

`spec.md:19-23` states "coarse mask bytes over the nested boxes
32/64/128/256/512 = 1/1/8/64/512 cubes" and prices the rows at 164 B (32) +
164 B (64) + 1.3 KB (128) + 10.5 KB (256) + 84 KB (512). The cube counts do
not come from any box arithmetic:

- A 64-block half-side square is (2·64+1)² = 129² blocks → ⌈129/64⌉² = 3 × 3 = **9**
  64³ cubes, not 1.
- The nested boxes at half-sides 32/64/128/256/512 (2s+1 wide, so the origin
  cell is included) are **4 / 9 / 25 / 81 / 289** cubes by ⌈(2s+1)/64⌉²,
  or **1 / 4 / 16 / 64 / 256** by the design's own ⌈2s/64⌉² headline (which
  drops the +1 block). Neither is 1/1/8/64/512.
- 512 is what a square of half-side 1024 (2s for s=512, 2048 wide) would give
  at 16 × 16 = 256 cubes at the 512 row's own 1024-wide box; the 512 row is
  16 × 16 = 256 cubes by the headline and 17 × 17 = 289 by the exact form —
  never 512.
- The pricing is consistent with the wrong counts: 8 × 4 × 41 = 1,312 B (1.3 KB),
  64 × 4 × 41 = 10,496 B (10.5 KB), 512 × 4 × 41 = 83,968 B (84 KB) — all
  "4 × the cube count × 41 B". With the right counts the same arithmetic gives
  4 → 656 B, 9 → 1,476 B, 25 → 4,100 B, 81 → 13,284 B, 289 → 47,396 B (all
  hit, zlib worst) or 1/4/16/64/256 → 164/656/2,624/10,496/41,984 B. "So
  164 B (32) + 164 B (64) + …" then also needs the rows relabelled: 164 B is
  the one-cube figure; it is right only for the headline's 1-cube 32 box.

The same 1/1/8/64/512 appears in `design.md:107-114` and in the
"budget table" bullet, so the fix is one formula everywhere: state the box
formula, the cube counts it yields, and the pricing as count × 4 × rate.

The 64 MB transient ceiling and the 50 ms / 400 ms numbers are not derived in
the same paragraph; `design.md` §6/§7 must carry the arithmetic behind
whichever figure it keeps (the exact-form 289-cube instance is 289 × 4 × 64 B
= 74,000 B of plain bitmasks, still well under 64 MB; say where the ceiling
comes from or lower it).

## Blocker 2 — "512 cubes" is sized in the same unit the answer stores (a 64³ cube), and the ring sentences are written in the other unit (blocks)

The requirement's ring wording ("the whole ring 128, 256 or 512 is covered, not
just the first 64") and the new `design.md` §5 step 2 ("512-block ring") talk
in block-radius while the per-cube counts count 64³ cubes. The two units must
be named in the same sentence: a "ring of half-side 512" covers 17 × 17 = 289
(≈16 × 16 = 256) 64³ cubes, and its mask bytes are 289 × 4 × rate, not
"512 64³ cubes". The spec's own per-shell terms and the design's step-2
"shell ring cube count" then agree with the formula in Blocker 1; a code
reader who takes "512 cubes for the 512 ring" will size the cache at the
block count.

## Blocker 3 — `MineBehavior` has no single "current `SEARCH_RADII` radius" to send

`spec.md:78-79`: the caller issues one `world_query` "for its search extent —
`MineBehavior` for the current `SEARCH_RADII` radius". At the rev
`MineBehavior.java` has `SEARCH_RADII` as the distance ladder the async
`BlockScanCursor` walks (64 → 1024), not one radius a caller holds at a
given tick. The scenario (or the requirement) needs the quoted field and the
rule: which ladder entry is the radius sent (the one reached now, the top, or
only at a full-shell point), so "the hit position and escalation match the
existing scan" can be checked against the async scan.

## Minor (non-blocking)

- `spec.md:12-13`: with an off-ladder supplied radius (`R=100`) the shells are
  32, 64, 100; `design.md` §5 step 2 lists only the ladder. One sentence with
  the actual sequence closes it.
- `spec.md:26-31`: the mask-map response cap is not stated (the 16,384 B bound
  applies to the query answer); name the cap, and align the `truncated: true`
  wording with the query answer's 16,384 B bound.
- `spec.md:19-24` "≤ 50 ms per call on the server thread (400 ms hard cap)":
  duplicate the two numbers in `design.md` §6/§7 and give their derivation.
- `spec.md:33-38`/tasks: "0 WIDE_SEARCH plans over 12–17 trials" is not
  recorded in `docs/world-query/research.md` or anywhere in the tree at the
  rev (`grep -rn WIDE_SEARCH` = 0 in docs); cite the trial log or drop the
  count.
- The `/egm-review` request is a process ask, not a change; the two-lens pass
  does not gate this delta.
- Task 2.8's budget computation must derive the cube counts from the formula
  above so 1/1/8/64/512 cannot survive into the table.

## Verified sound at the rev

- Diff scope and validation tallies above; `openspec validate
  world-query-coarse-to-fine --strict` rc 0.
- Research provenance line cites PASS at 49612a2 (review 2aeb80b), errata
  4cf991d/61ef02a.
- `api-http/spec.md:30` Observation row still reads 8 endpoints at the rev; no
  api-http delta carried.
- `spec.md:36` "12 B measured" = zlib floor of the 12–41 B range (measured
  12 B for 64 zero bytes at level 6); the 37 B median hit and 1,587 B worst
  are the research PASS numbers.
- The rare-target scenario's 4,096–2,097,152 cube range and the absent-cube
  12 B floor match the research PASS and the per-cube figures.

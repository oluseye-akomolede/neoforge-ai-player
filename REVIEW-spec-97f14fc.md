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
separate opt-in resource, and there is a rare-target scenario with a 64 MB
transient build ceiling, a 50 ms server-thread budget and a 400 ms hard cap.

## Blocker 1 — the budget table's cube counts contradict its own column formula

`design.md:107` heads the cube column `ceil(2s/64)^2` and the rows are
1 / 1 / 8 / 64 / 512 at half-sides 32 / 64 / 128 / 256 / 512, with the
whole-box row `:114` "512 cubes" and `spec.md:19-23` repeating
"1/1/8/64/512 cubes". By that column's own formula the counts are
**1 / 4 / 16 / 64 / 256** (the builder's corrected list), and by the exact
floor((2s+1)/64)^2 form — the box is 2s+1 wide, so the origin's cube is
included — they are **1 / 4 / 16 / 81 / 289** at s = 64/128/256/512
(s=32 is 1 in every form: 65² is one 64-cube). No form gives 512. At s=128
the table's 8 is 2× the formula's 4; s=256 4×; s=512 2× the whole-box 256.
The 12 KB sparse figure also lands at 512 x 12 = 6,144 B and at 256 x 4 x 12
= 12,288 B = 12 KB — the row itself quotes the 256 count. The worst case for
the whole box is then 256 x 4 x 41 = 41,984 B = 41 KB on the headline, or
289 x 4 x 41 = 47,396 B = 46 KB on the exact form, not 84 KB; and the
`design.md:116` "12–84 KB honest range" moves with it.

The requirement (`spec.md:19-23`), the table (`design.md:107-114`) and task
2.8 must all use one formula and one set of counts; the 1/1/8/64/512 in all
three is the stale count the builder's own note says was corrected, but the
corrected list never landed.

## Blocker 2 — the build-memory and time ceilings have no arithmetic behind them

`design.md:117-123`: "≤ 64 MB transient for the 512 coarse cubes + fine hit
cells at radius 512", "≤ 50 ms per call on the server thread ... 400 ms hard
cap", "per-shell build ≤ 10 ms". The paragraph's per-cube figures top out at
84 KB of zlib masks; the uncompressed form of the same count is 256 x 4 x
64 B = 65,536 B (131,072 B on the stale 512 count), and the fine hit cells
are handfuls of blocks — two orders under 64 MB. Nothing in the design derives
64 MB, 50 ms or 10 ms; the research has no measured coarse-mask build time
(only the 64³ search figures). Either derive the three numbers from the
measured per-cube bytes and a stated read rate, or lower the ceilings to a
derived value and mark the unmeasured one as a task-2.8 measurement.

## Blocker 3 — `MineBehavior` has no single "current `SEARCH_RADII` radius" to send

`spec.md:78-79`: the caller issues one `world_query` "for its search extent —
`MineBehavior` for the current `SEARCH_RADII` radius". At the rev
`MineBehavior.java` has `SEARCH_RADII` as the distance ladder the async
`BlockScanCursor` walks (64 → 1024), not one radius a caller holds at a given
tick. The scenario (or the requirement) needs the quoted field and the rule:
which ladder entry is the radius sent (the one reached now, the top, or only
at a full-shell point), so "the hit position and escalation match the existing
scan" can be checked against the async scan.

## Non-blocking

- `spec.md:12-13`: with an off-ladder supplied radius (`R=100`) the shells are
  32, 64, 100; `design.md` §5 step 2 lists only the ladder. One sentence with
  the actual sequence closes it.
- `spec.md:26-31`: the mask-map response cap is not stated (the 16,384 B bound
  applies to the query answer); name the cap, and align the `truncated: true`
  wording with the query answer's 16,384 B bound.
- "0 WIDE_SEARCH plans over 12–17 trials" is not recorded in
  `docs/world-query/research.md` or anywhere in the tree at the rev
  (`grep -rn WIDE_SEARCH docs` = 0); cite the trial log or drop the count.
- The `/egm-review` request is a process ask, not a change; the two-lens pass
  does not gate this delta.
- Task 2.8's budget computation must derive the cube counts from the formula
  above so the table cannot disagree with the requirement again.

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

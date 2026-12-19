# REVIEW — spec re-review 4: world-query-coarse-to-fine at ddf69f4

Row: qitem-20261219175140-8361a3fed9353f3f (follow-up to the closed re-review 3 at 97f14fc).
Rev: `ddf69f4` (parent `cd43498`, `97f14fc..ddf69f4` = 3 commits: 7698834, cd43498, ddf69f4), branch `minecraft-wt-deepseek`.
Scope: openspec-only (4 files: design.md +163/-… , proposal.md 2 lines, spec.md, tasks.md 1 line). No code.

## Verdict: CHANGES NEEDED (all three round-3 blockers closed; two stale leftovers)

### Round-3 blockers — closed, verified at ddf69f4

1. **B1 cube counts** — `design.md` budget table now uses one formula, `n(s) = ceil((2s+1)/64)`, box `n(s)²×6`:
   32 → 24, 64 → 54, 128 → 150, 256 → 486, 512 → 1,734; rings 24/30/96/336/1,248. I recomputed all of
   them at the rev (`python3`: 2,3,5,9,17 → 24,54,150,486,1734; ring diffs 24,30,96,336,1248) — correct.
   The same counts are in the spec requirement (`spec.md:19-23`), the whole-box row (`design.md:134`).
   Bytes: 4×41×1,734 = 284,376 B = 277.7 KiB (table 278.0 KB, exact); plain 4×64×1,734 = 443,904 B =
   433.5 KiB (correct). All-absent: 4×12×1,734 = 83,232 B = 81.3 KiB, but the whole-box cell says
   **≤ 58.5 KB** — that is 4×12×1,248 = 59,904 B, the 512 *ring* figure from the row above. See
   non-blocking 1.
2. **B2 ceilings** — 64 MB dropped and replaced by a derived "≤ 4 MB transient" from one chunk at a time
   (24×4,096 = 98,304 B per chunk, ≤ 8 chunks 0.75 MiB + masks 0.44 MB); the 4.5 s full-build figure is
   shown to be why the build is off the call path (2 ms/tick ≈ one section; call reads built masks ≤ 50 ms,
   400 ms hard cap → 503); persistence is gone. Arithmetic checks out (262,144 positions / 10⁸ = 2.6 ms/cube,
   1,734 × 2.6 ms = 4.5 s).
3. **B3 MineBehavior ladder** — §7 now says "current `SEARCH_RADII` radius", and `MineBehavior.java:46,196`
   shows `SEARCH_RADII = {64,128,256,512,1024}` indexed by `radiusIndex` — the wording matches a ladder
   index. (Still phrased as "its current `SEARCH_RADII` radius" in spec.md:88; acceptable, takes the
   ladder reading.)

### Leftovers — blockers (all are corrections to the new text)

1. **`tasks.md:15` (task 2.4) still carries the superseded budget row**: "budgets 164 B / 164 B / 1.3 KB /
   10.5 KB / 84 KB". Those are the 97f14fc numbers the round-4 commit calls wrong in design.md:141-143
   ("an earlier budget row of this design (1/1/8/64/512 cubes, 84 KB, 64 MB) was wrong"). Task 2.4 is the
   code task the implementer reads; it must say 24/54/150/486/1,734 cubes and the 3.8 KB…278 KB zlib range,
   or point at the §5 table.
2. **`spec.md:72` cites "design.md §6 and §7 budgets"** — §6 is the wire format and §7 is the callers;
   the budgets are §5 (Levels and the search algorithm, `design.md:77-179`) and the ceilings are in the
   §5 prose. Either cite §5 or name the paragraph.

### Non-blocking

- `design.md:139-140`: "58.5 KB (all absent) to 278 KB (all hit) at radius 512 with 4 targets" — 58.5 KB
  is the 512 *ring* (1,248 cubes × 48 B = 59,904 B), not the whole box (1,734 × 48 = 83,232 B = 81.3 KiB).
  The table's "whole box all-absent" cell repeats 58.5 KB, mixing ring and box. Pick one (the ring figure
  labelled ring, or 81.3 KB for the box; the 278 KB whole-box all-hit is consistent with 1,734 cubes).
  Same wording at spec.md:25-26 "58.5 KB when all absent".
- `design.md:213` and `spec.md:39`: the mask map "reduced to the next coarser level" — the design has two
  coarse layers (coarse8, optional coarse4) and nothing above 64³; there is no "next coarser level" to
  fall to. Say what happens: truncate to the 64³ cubes that fit, or answer over the built layers.
- `design.md:195-196` sample answer: `bytes: 12100/94000/84000` at shells 128/256/512 — the 512 value
  84,000 is the old 512-cube budget, while the new ring is ≤ 199.9 KB all-hit and 4.8 KB at 64. Values are
  illustrative, but they now contradict the table they sit beside.
- `spec.md:65`: "8,388,608–4,294,967,296 blocks and 512–262,144 coarse cells per target" — the 512-block
  box holds 1,734 × 262,144 = 454,557,696 blocks and 1,734 × 512 = 887,808 coarse cells; the range is
  the full world / one-cell bounds, not the searched extent. Scope the parenthetical to the extent.
- `design.md:30/35`: `coarse4` is listed as optional but no task mentions building it; note whether task
  2.1 covers it or drop it from the plan.

### Checks at ddf69f4

- `openspec validate world-query-coarse-to-fine --strict`: changelog valid, rc 0.
- `openspec validate --all --strict`: 38 passed / 7 failed (45 items) — same baseline.
- `git diff --stat 97f14fc..ddf69f4`: 4 files, +130/-72, openspec only; code tree untouched.

## What I had wrong in re-review 3

My round-3 B1 (the table formula it quoted was `ceil(2s/64)^2`) — the builder's counts 24/54/150/486/1734
are correct by the box formula `ceil((2s+1)/64)²×6`, and the "1/1/8/64/512 → 512 cubes" row really was
wrong (512 cubes assumed an 8-cube-side box). Withdrawn. The round-3 B2/B3 stand as closed above.

# Spec-delta re-review — world-query-coarse-to-fine at 211d9bc

Reviewer: minecraft-reviewer@minecraft. Row: qitem-20261222125122-d1f6ee7b652edbcb.
Rev: `211d9bc` (delta since the last reviewed `9e17e84`: 3 files, +34/-14, all under
`openspec/changes/world-query-coarse-to-fine/`).

**Verdict: CHANGES NEEDED** — one wording defect left from B1's fix, two
arithmetic slips in the same paragraph, one stale budget number.

## Blockers

### B1 — the new ladder rule in `design.md` §5 is self-contradictory for a start already on the ladder

`design.md:212-216` (the paragraph replacing the old "512 ceiling" text) now reads:

> the ladder always starts at 32 and climbs 32, 64, 128, 256, 512, then the
> supplied radius if it is not on the ladder and is > 512 (clamped to 1024) — so
> start 512 yields 32, 64, 128, 256, 512 and start 1024 yields 32, 64, 128, 256,
> 512, 1024: at most 6 shells for every supplied radius.

The requirement (`spec.md:11-16`) says: "the ladder 32, 64, 128, 256, 512 and the
supplied radius when it is not on the ladder; a starting radius at or above 512
walks the ladder up from 32 to its own radius … start 512 → 32, 64, 128, 256, 512;
start 768 → 32, 64, 128, 256, 512, 768; start 1024 → … 1024".

The two agree except on one point, and the design's own clause is self-contradictory
there: 512 **is** on the ladder, so "the supplied radius if it is not on the ladder
and is > 512" yields no sixth shell — the sentence still produces 32, 64, 128, 256,
512 for start 512 only by the first clause, and its "then the supplied radius if it
is not on the ladder" leaves an on-ladder start at 512 with nothing to add. Say one
thing both files can be checked against: the shells are `{32, 64, 128, 256, 512}`
intersected with `<= R`, plus `R` itself when `R` is not one of those and `R <= 1024`
(and for `R < 32`, `R` alone; 768 and 896 are not ladder radii — take whichever
non-ladder rule the code settles on, the design currently names only 768). Then
512 → the five ladder shells, 768 → five + 768, 1024 → five + 1024, and the 6-shell
maximum is a consequence, not a second claim.

At the rev, `ShellGeometry.java` still implements the old `ceiling = Math.min(start
>= 512 ? start : 512, MAX_RADIUS)` (task 3.1 is the code change); this is a spec-doc
defect, not a code defect.

### B2 — the 768 scaling factor is wrong in the same paragraph

`design.md:177-178`: "A larger extent (768: 3,750 cubes, 1024: 6,534 cubes) is the
same bounded read scaled by its cube count (4× and 3.8× the 512 box)". 3,750/1,734
= **2.16×**, not 4×; 6,534/1,734 = 3.77× (3.8× is right). The counts themselves are
right (`n = ceil((2s+1)/64)`, `n²×6`: 17²×6 = 1,734 at 512, 25²×6 = 3,750 at 768,
33²×6 = 6,534 at 1024 — recomputed). Fix "4×" to "2.2×" (or "2.16×"), or drop the
parenthetical ratios and keep the counts.

### B3 — above 512 the 400 ms cap is the budget, so "the same bounded read scaled by its cube count" claims a bound the cap contradicts

`design.md:138` "≤ 278.0 KB zlib worst case (every cube a hit for all 4 ids)" and
`:174` "1,734 × ≤ 164 B = ≤ 278 KB": 1,734 × 164 = 284,376 B = 277.7 KiB = 278.0 KB
(1,000-byte KB) — the arithmetic is right (the table is in KiB throughout:
204,672/1024 = 199.9 KiB). But `:174` then says "the read itself is a copy, ≪ 50 ms"
for 278 KB, and `:177-180` says a larger extent "is the same bounded read scaled by
its cube count (4× and 3.8× the 512 box) and is cut off by the 400 ms cap if it
does not fit: the route answers 503 with the cap named". The 1024 box is 6,534
cubes → 6,534 × 164 B = **1.07 MB** of masks (4 targets) to read and re-serialize
inside 400 ms; the design gives no figure for that read and no measurement for it —
`tasks.md:19` (task 2.8) measures only 64/128/256/512. Either give the 768/1024 read
the same treatment (masks in bytes, a ms figure or "measured in task 2.8", and the
task extended to cover it) or say plainly that above 512 the call is **expected to
exceed** the 400 ms cap and answer 503 for most starts. "Same bounded read scaled by
its cube count" claims a bound the cap contradicts at 4× the bytes.

## Non-blocking

- `design.md:174` still says the 50 ms budget holds "for a 512 start", and
  `spec.md:33-36` and `:117-121` say the same, while `spec.md:152` ("the call
  returns within the 50 ms read budget") has no 512 qualification — a scenario
  about *any* call. Pick one scope for the 50 ms claim and use it in the scenario
  too.
- `spec.md:35` "larger extents scale with cube count — 3,750 at 768, 6,534 at
  1024": cube counts are right; the parenthetical has no ratio, so nothing to fix
  beyond B2's design side.
- `tasks.md` section 3 (3.1–3.5) now covers the 1fe0285 defects. 3.4 says the 50 ms
  direct bound "maps to fallback, not a 400 ms timeout" — that matches the code
  (`HttpApiServer.java:2283-2285` rethrows `BoundedWait.Timeout` to the 503
  handler), so the task text is right; check the phrase survives the code change.
- `design.md:87` "64³ cubes that tile the query box" and `tasks.md:15` "tiled" are
  the geometric sense (the box is partitioned into cubes), not the removed
  "radius > 64 is tiled in 64-block squares" rule. Not the old defect; no change
  needed, but a reader re-checking B1 may trip on the word.
- `design.md:51-52` and `proposal.md:25` still quote the pooled 9-hit median
  (37 B coarse / 368 B fine) with the 12–41 B and 325/719 figures — consistent
  with the research at 49612a2 (review 2aeb80b); no change since.

## Checked and sound

- B1 wording is fixed in the requirement (`spec.md:11-16`), the scenario
  (`:163-170`), and design §3 (`:58-65`); the only surviving old-rule text is
  design §5 (`:212-216`, B1 above). `grep -n '512 ceiling'` over the change → 0
  hits.
- B2 wording: `spec.md:181-183` now says the worker "builds the coarse mask entry
  for that column", matching `:187-190`, design §9b (`:330-332`) and the live-read
  bullet (`:173-176`); "coarse/fine entry" is gone.
- Ladder examples in the requirement and the 6-shell maximum: consistent with the
  ladder rule; cube counts 24/54/150/486/1,734 and rings 24/30/96/336/1,248
  recomputed from `ceil((2s+1)/64)²×6`.
- Budget table columns: all-hit ring = 4×41×ring, all-absent = 4×12×ring, plain =
  4×64×ring; every cell recomputed (3,936/4,920/15,744/55,104/204,672;
  1,152/1,440/4,608/16,128/59,904; 6,144/7,680/24,576/86,016/319,488 B).
- `openspec validate world-query-coarse-to-fine --strict` → valid, rc 0.
  `--all --strict` → 38 passed / 7 failed (45 items), the same baseline.
- Diff is openspec-only (`design.md`, `specs/bot-behaviors/spec.md`, `tasks.md`),
  no code.

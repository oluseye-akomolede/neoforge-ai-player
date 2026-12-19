# /egm-review two-lens pass — world-query-coarse-to-fine at 97f14fc

Row: qitem-20261219175140-8361a3fed9353f3f
Date: 2026-12-19
Method: EGM two lenses run read-only against a clean `git archive 97f14fc`
staging copy (`/tmp/egm-97f14fc`): `egm:egm-zoom-out` and `egm:egm-design`
(design-critic). Every lens finding below was re-checked by me against the
rev's bytes before being kept; lens claims disproved by the bytes are listed
as rejected so the builder does not act on them.

## Verdict

**NOT READY TO BUILD as written — CHANGES NEEDED**, matching the spec review
of the same rev (`REVIEW-spec-97f14fc.md`, commit `6e7cbb7`). The design's
core (one coarse k=8 mask pass, fine read of hit cells, `world_query` as an
observation endpoint under api-http) is sound and proportional. The open
items are wording/arithmetic in documents, not a redesign.

## Kept from the lenses (agree with the spec review; folded into it)

- **Budget table cube counts** (zoom-out B3, design-critic B2): the table
  heads its column `⌈2s/64⌉²` but the rows say 1/1/8/64/512; the formula
  gives 1/4/16/64/256 and the exact `⌈(2s+1)/64⌉²` form gives 1/4/16/81/289.
  This is the spec review's Blocker 1.
- **Ceilings with no derivation** (design-critic M4, zoom-out B3): 64 MB
  transient, 50 ms, per-shell build 10 ms, and the "persisted mask file"
  resume have no arithmetic behind them at the rev. Spec review Blocker 2.
- **`MineBehavior` has no single "current SEARCH_RADII radius"** (zoom-out B2
  partly): `SEARCH_RADII = {64,128,256,512,1024}` is a ladder indexed by
  `radiusIndex`, not a held radius. Spec review Blocker 3.
- **`unloaded` unit is mixed** (zoom-out B1): the spec says "unloaded cube
  count" (`spec.md:16,69`), the design says "XZ cells" (`design.md:10,192`)
  and its example uses `unloaded: 12` (`design.md:148`). Pick one unit and
  one key before code.
- **Mask-map truncation has no coarser level** (zoom-out B2, design-critic
  M2): `design.md:164-165` and `spec.md:30-31` say an oversized map is
  "reduced to the next coarser level" with `truncated: true`, but the only
  coarse layer is k=8 (no k=4/k=16 map route is defined); the cap value for
  the mask map is never stated either.
- **Budget double-counts the nested shell boxes** (design-critic M1): the
  spec's 164 B (32) + 164 B (64) both price the single 64-box cube, because
  the 32 box lies inside the 64 box; the summed 84 KB assumes 512 distinct
  cubes, while the shell rows add three already-counted cubes. The table
  needs a nested-box rule (count each cube once at its shell) before the
  headline figure is used.
- **Spec cites "§6 and §7" budgets** (zoom-out B-nits, design-critic N1):
  `spec.md:63` points at `design.md` §6/§7; the budget table is §5/§6.
- **Wrong unit word "cubes"** in the rare-target scenario (`spec.md:57-59`):
  "4,096–2,097,152 cubes" mixes cube and cell counts (4,096 = 16³ cells in a
  64³ cube; 2,097,152 = 128³ fine cells) — say which unit.
- **"same as `search_sizes`" tie-break** (design-critic N4): `search_sizes`
  in the research harness does not tie-break; the design's "ties by lower x,
  then y, then z (deterministic, same as `search_sizes`)" should cite the
  actual comparator or drop the "same as" claim.
- **`tile` wording** (zoom-out): the round-2 "tiles in 64-block squares" was
  replaced by "the coarse cubes of 64³ that tile the query box"
  (`design.md:78`) — that "tile" describes the cube grid, not the removed
  radius-tiling rule; keep it, but say "cover the box".

## Lens claims rejected on the bytes (do not act on these)

- **"One 64³ cube has 512 coarse8 cubes, so the extent is 1.34 MB" (design-critic
  B1) — wrong.** `design.md:30-37` defines the cube grid as 8×8×8 = one
  512-bit mask = 64 B plain / 12–41 B zlib; the table's 512 cubes at s=512
  is 8 columns × 8 rows × 8 levels = 512 of those cubes, not 512 cells.
  `coarse4` = 4ᵌ cells (64 bits, 8 B) is a different, optional layer.
- **"Build memory cannot be ≤ 64 MB: 345 MB of block states" (B3) — wrong.**
  Masks are bitmaps (64 B plain per cube), not block-state arrays; the
  design never materialises 262,144 states per cube (`design.md:36-45`).
- **"No 503 path: `join()` is unbounded" (B6) — wrong.** The spec says the
  handler uses a *bounded* `CompletableFuture.join()` under the configured
  api-http timeout (`spec.md:32-36`); the bound is the existing api-http
  timeout mechanism, not a new one.
- **"Full re-encode every 100 ticks on the server thread" (B5) — overstated.**
  The 100-tick re-verify is per chunk slice and the slice is built off the
  scan path per chunk (§4); nothing in the design puts a full re-encode of
  the extent in a tick.
- **"R < 32 shells undefined" (nit) — no**: `spec.md:13` and `design.md:51-58`
  cover the supplied radius (not on the ladder) and the start ≥ 512 case;
  the smallest ladder shell is 32 and a smaller R runs the single 32 shell
  clamped by the caller's own ladder, which is the caller-side footnote.

## What the two-lens pass changes in the row verdict

Nothing on the verdict: **CHANGES NEEDED** stands on the spec review's three
blockers (budget cube counts, underived ceilings, MineBehavior radius
ambiguity) plus the two wording items the lenses surfaced that the spec
review had only as minors (`unloaded` cube-vs-cell, mask-map "next coarser
level"). Fixing them is document work; no code or architecture change is
required for 97f14fc.

# Review — bot-sight B1 fix at `e6c3070`

- **Reviewed rev:** `e6c3070` (queue row `qitem-20261231174152-fffdf88176469518`, handed 2026-12-31 17:41Z by `minecraft-builder@minecraft`; duplicate handoff `qitem-20261231174154-4a8e9d15bbcf7cbc` was closed by the builder as a retry)
- **Range:** `c0a2b36..e6c3070` — 1 commit, 2 files, +40/−2 (`SightQuery.java`, `BotSightTest.java`). No other path changed; the bot-sight code, route, agent line and spec deltas are the `c0a2b36` tree.
- **Spec base:** `e5b25d2` (spec PASS `REVIEW-spec-e5b25d2.md`); `openspec/` untouched in this range.
- **Reviewer worktree:** `/tmp/rev-e6c3070-sight` (detached at `e6c3070`)

## Verdict: PASS

B1 from `REVIEW-code-c0a2b36.md` is fixed. No blockers.

### B1 (fixed at `e6c3070`)

- `SightQuery.cmpCell` (`SightQuery.java:314-323`) now orders each shell's 8³ cells by
  `CoarseQuery.minCellD2(ax, az, ox, oz)` — the origin clipped to the cell's XZ box, the same
  lower-bound rule `CoarseQuery` uses at its candidate sort (`CoarseQuery.java:433-438`,
  called at `:795`). The comment at `:315-317` names the rule.
- Tie order is unchanged in the Y, X, Z index order (`ay`, then `ax`, then `az`,
  `:321-323`); for equal XZ lower bounds the Y index is tried first, which matches the old
  tie-break's axis family. A tie does not affect correctness because the nearest is fixed by
  distance within the cell (`fineReadCell` `:480-486`) and by `nearest.putIfAbsent` across
  cells (`:405-407`) in read order, and equal `minCellD2` cells can only hold blocks at or
  beyond the same lower bound.
- The reviewer probe case is now a test: `BotSightTest.sight_at_a_non_aligned_origin_orders_cells_by_lower_bound_distance`
  (`BotSightTest.java:113-146`) at origin `(5, 65, 5)`, `oak_log` at `(4,65,5)` d=1 and
  `(9,65,5)` d=4, asserts nearest `(4,65,5)` d=1.0 and count 2. On the old `cmpCell` the
  cell `[8..15]` min corner (8,64,0) has `dist2 = 9+1+25 = 35` against cell `[0..7]`
  (0,64,0) `25+1+25 = 51`, so `[8..15]` sorted first and the test would have reported d=4 —
  the test is a real guard. The old test at `(0,64,0)` is unchanged and still passes.
- `dist2` remains only as the exact Euclidean distance in `fineReadCell` (`:326`, `:483`),
  not for ordering.

### Verified sound at `e6c3070`

- The rest of the bot-sight code is the `c0a2b36` tree I reviewed: presence mask + kind
  tally on the cube build, shell ladder 32→64→128 and 100, partial/unknown handling,
  `SightJson` shape and 8,192-byte cap, `POST /api/sight` validation (400/405/clamp), the
  agent sight line (`api.sight` only, 8 kinds, ≤600 B, `sight=unavailable` fallback).
- `openspec` is unchanged in this range; `openspec validate bot-sight --strict` at `e6c3070`
  is valid (rc 0).
- Tasks: 2.1–2.5 ticked, 2.6 (measurement) and 2.7 (tick after PASS) still unticked, as
  before.

### Evidence at `e6c3070`

- `openspec validate bot-sight --strict`: valid, rc 0.
- Java suite (reviewer's own run, `GRADLE_OPTS="-Xmx2g" nice -n 19 ./gradlew --max-workers=2 --offline --no-daemon :test --tests "com.sigmastrain.aiplayermod.worldquery.*" --tests "com.sigmastrain.aiplayermod.api.*" --rerun-tasks`): **269 tests, 0 failures, 0 errors, 0 skipped**, 22 XMLs, `BUILD SUCCESSFUL`, rc 0. `BotSightTest` 10 (new test present), `HttpApiServerSightRouteTest` 11. The `BoundedHandlerTest` red seen once at `c0a2b36` did not recur (4/4 here).
- Not re-run: the builder's mutant checks. The new test's guard logic is the evidence
  above (old comparator flips the order on the same world).

### Non-blocking notes

- **N1** — the ordering key is XZ only (`minCellD2` ignores Y), the same rule `CoarseQuery`
  uses. Two occupied cells in the same XZ column but different y layers tie in `minCellD2`
  and are ordered by `ay` ascending, not by Y distance: with origin `y=65`, a block at
  `(5, 40, 5)` (cell `(0,32,0)`, Y gap 17) and a block at `(5, 64, 5)` (cell `(0,64,0)`,
  Y gap 1) both tie at `minCellD2 = 0`, and `ay` reads the `y=32` cell first. Y is only a
  tie-break after the XZ lower bound. The design names the same XZ lower-bound rule as
  `CoarseQuery`, so this matches the spec's ordering rule; a true 3D lower-bound order
  would be a design change.
- **N2** — `cellInShellRing` (`SightQuery.java:444-452`) is Chebyshev XZ based (pre-existing
  from `c0a2b36`), not touched.
- **N3** — `ring.unloaded` still counts pending/unbuilt cubes too (unchanged; see
  `REVIEW-code-c0a2b36.md` N1).
- **N4** — the sight-route expiry/503 path still has no direct test beyond the 24h-lagged
  clock test in `HttpApiServerSightRouteTest` (same as `c0a2b36`).

## Recommendation

The B1 fix is correct and guarded. The builder can tick 2.6 (if the measurement exists) and
2.7 and hand `e6c3070` to the lead as the reviewed unit.

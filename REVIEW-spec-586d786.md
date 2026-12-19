# Spec review: world-query-coarse-to-fine at 586d786

**Verdict: CHANGES NEEDED**

Reviewed rev: `586d786` (parent `61ef02a`), openspec-only commit — 4 files
added under `openspec/changes/world-query-coarse-to-fine/` (proposal, design,
tasks, delta `specs/bot-behaviors/spec.md`). No code, no live spec touched.
`openspec validate world-query-coarse-to-fine --strict` valid (rc 0);
`--all --strict` 38 passed / 7 failed (45 items) — the same baseline.

## What is sound

- The numbers in §5 of the design / the proposal table match the research doc at
  `61ef02a` after the errata (`49612a2` PASS, `4cf991d` / `61ef02a` errata):
  pooled 9-hit median 37 / 368 / 384 B, worst single hit 1,587 B, rle 10,066
  B median / 37,947 worst, per-cube ratio median 39.2× worst 4.6×, coal 484 B,
  oak 384 B; per-target hits coal_ore 6 / oak_log 3. (Verified: 9 rows, sorted
  ratio median is the 5th = 39.2×.)
- `WideSearchBehavior.java` cites at the rev: `:49` SHELL_RADII, `:50`
  CELL_SIZE, `:85` BLOCKS_PER_TICK = 2048, `:277` loop condition, `:280-282`
  getBlockState ×2 + registry key, `shellSequence` `:450-463`, `:60`
  DEFAULT_RADIUS = 512, `:55` MAX_RADIUS = 1024. `agent.py:5498-5507`
  surface_scan 15-tick + `terrain_db.store_scan`; `terrain_db.py:13-22` PK
  `(x, z, dimension)`; `BotPlayer.java:621-623`.
- Ladder: `32 → 64 → 128 → 256 → 512` (supplied radius is the starting shell,
  512 ceiling) is what `shellSequence` does.
- "Current code cannot tell absent from unloaded" holds: the scan reads only
  `level.getBlockState` on loaded positions; no loaded check exists.
- Additive-only delta (a new ADDED requirement to `bot-behaviors`), and no
  live spec is contradicted on the "no planner" statements.

## Blocker 1 — the new route's failure contract contradicts the live `api-http` spec, and the change adds no `api-http` delta

The spec says the query is "at most 5 ms of server-thread time per call (a
call that would exceed it MUST return resumable `partial` state instead of
running long)" (`specs/bot-behaviors/spec.md:11-14`), and the scenario at
`:49-50`: "an over-slice call returns `partial` state the caller resumes".
The design says the same and shows the response as `→ 200 {... "partial":
{"ring_done_until": n}}` (`design.md:106-109`).

The live `openspec/specs/api-http/spec.md` says the opposite for a route that
reads world state:

- **Thread Safety**: "Every blocking wait for the main server thread MUST be
  bounded. ... The bound MUST end the wait with a specific outcome the client
  can act on: the timeout error response defined in *Timeouts MUST be bounded
  and reported*. It MUST NOT be expressed as the request eventually being
  answered, and **it MUST NOT be implemented by silently returning a partial or
  default body**." Observation endpoints "that read world state MUST be wrapped
  in `server.execute()` + `CompletableFuture.join()`".
- **Timeouts MUST be bounded and reported**: "The bound MUST be a single
  configured value in one place, not a per-handler literal ... When the bound
  expires the client MUST receive a JSON body with an `error` describing the
  timeout, returned with HTTP `503` ... **The response MUST NOT be a 200 with a
  degraded body.**"
- **Mod API Endpoint Categories** lists Observation = 8 named endpoints; a new
  `world_query` route is not in any category.

So `world_query` as designed (server-thread slice with a 200 `partial` body
and its own 5 ms bound) is a new failure contract that contradicts the live
requirements. The change is "spec only" and touches only
`specs/bot-behaviors/spec.md`; it must either (a) add an `api-http` delta that
MODIFIES the Thread Safety / Timeouts requirements for the slice-and-partial
contract and adds `world_query` to the Observation row, or (b) adopt the
existing contract (bounded join → 503 timeout error, no 200 partial).

## Blocker 2 — the per-chunk coarse-mask sizes in the design are arithmetically wrong

`design.md:25-26` table header is **chunk 16×16×384**, yet the rows read:

| layer | design says | actual for a 16×16×384 chunk |
|---|---:|---:|
| `coarse8` 8×8×8 cells "(2×2×2 per chunk)" | one 64-bit mask, **8 B per target id** | 2×2×48 = **192 cells = 24 B** (not a 64-bit mask) |
| `coarse4` 4×4×4 cells "(4×4×4 per chunk)" | **64 B per target id** | 4×4×96 = **1,536 cells = 192 B** |

The "(2×2×2 per chunk)" parenthetical assumes a 16³ chunk (384/8 = 48 Y
layers). §10 Risks (design.md:158) repeats "the per-chunk masks are 8 B per target id". The
numbers also don't reconcile with §5 item 1's own 64³ measure (design.md:62-65) (8³ = 512 bits = 64
B plain, 12–41 B zlib): a 384-tall chunk is 6× the 64-block cube height. Fix
the table (and §10) to the chunk's real cell counts.

## Blocker 3 — the proposal's tick arithmetic is off by ~14×

`proposal.md:38-39`: "At radius 512 a cell is 16 × 16 × 384 = 98,304 reads ≈ 48
ticks per cell; the whole radius-512 disc is 4,096 cells ≈ 2.8 million ticks
of server work".

- The cell figure is not what `cellsFor` enumerates: radius 512 around the
  origin is `minX = -512 … maxX = 512` step `CELL_SIZE = 16` → 65 × 65 =
  **4,225 cells** (`WideSearchBehavior.java:174-184`, and the javadoc "spans
  (2*radius + 1) blocks on a side rounded up to whole cells"), not 4,096.
- 4,096 × 48 = 196,608 ticks, and 4,225 × 48 ≈ 202,800 — **≈ 0.2 million**,
  not 2.8 million. (98,304 reads × 4,096 = 402,653,184 reads; ÷ 2,048 reads /
  tick = 196,608 ticks.) 2.8 million does not follow from any stated operand.
- Also "disc": the grid is a square (`cellsFor` is a rectangle).

## Minor (fix while you are there)

- `proposal.md:110` cites `fuzzyMatch` at `:469`; the method is at
  `WideSearchBehavior.java:464` (469 is the `equals || contains` line).
- `design.md:102` "8 rings at most (512 ceiling, same as the search ladder)" —
  `shellSequence` yields at most 6 shells (e.g. start 16 → 16, 32, 64, 128,
  256, 512); `SHELL_RADII` has 6 values and the ceiling is 512.
- `design.md:42-47` (§3) says the query box is "clamped to 64 blocks per axis
  around the origin" and a larger radius "is answered as 'extend the radius up
  to 512' by escalation"; design.md:65 says "The ring radius is the bot's search
  radius; for radii > 64 the ring is tiled in 64-block squares". Also
  design.md:159: "Radius > 64 is tiled, so the query's answer is still the
  64-ring unit". Pick one
  (clamp + escalate, or tile) — they disagree.
- `specs/bot-behaviors/spec.md:30` "the coarse map alone is sent (12–41 B
  measured)" in the *absent* scenario: the absent coarse map is a flat **12 B**
  in all 8 cubes; 12–41 B is the coarse-hit range. The absent figure is 12.
- `specs/bot-behaviors/spec.md:50` "extra targets are rejected (or clamped and
  reported)" — pick one; a spec should not leave "or".
- Spec's 16,384-byte body bound against "at most 16 target ids": the worst
  measured single hit is 1,587 B, so 16 targets at worst case would be ~25 KB.
  Say what enforces the bound (per-target cap, truncation, or state the bound
  as a target and how an over-size answer is answered). The design notes the
  search answer is the hit position list (the RLE is `?cells=1` only) — say
  that in the spec so the bound is derivable.
- "the existing G2 payload bound" is the dashboard glasses-status bound
  (`openspec/specs/dashboard/spec.md:457,485`); the mod API has no such
  requirement. Fine as a reference, but it should be introduced as a borrowed
  number if quoted in the spec.
- `proposal.md:6` "reviewer PASS at 4cf991d, errata 61ef02a": the research
  PASS was at `49612a2` (review commit `2aeb80b`); `4cf991d` and `61ef02a` are
  the post-PASS errata commits. Say so, or name the reviewed rev.
- The spec scenario "the response is not part of any planner prompt"
  (`specs/bot-behaviors/spec.md:25`) is not a testable assertion on the API;
  consider phrasing it as what the behaviour reports (already done in §1).

## Verdict

CHANGES NEEDED — blockers 1–3 above (the api-http contract delta, the
per-chunk mask sizes, the tick arithmetic). The research numbers, the code
cites, the ladder and the additive nature of the delta are sound.

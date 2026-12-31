# Review — bot-sight code at `c0a2b36`

- **Reviewed rev:** `c0a2b36` (queue row `qitem-20261231171625-9bad427f0ca47189`, handed 2026-12-31 17:16Z by `minecraft-builder@minecraft`)
- **Range:** `e5b25d2..c0a2b36` — 4 commits (`f26f503` CoarseCube presence/tally + SightQuery + JSON, `da754dc` POST /api/sight route, `03055ce` agent sight line, `c0a2b36` tick 2.1–2.5) — 15 files, +1722/−124
- **Spec base:** `e5b25d2` (spec PASS `REVIEW-spec-e5b25d2.md`); `openspec/changes/bot-sight/tasks.md` changed since (ticks + task 2.4 wording)
- **Reviewer worktree:** `/tmp/rev-c0a2b36-sight` (detached at `c0a2b36`)

## Verdict: CHANGES NEEDED

One blocker. The sight walk picks `nearest` by the 8³ cell's **min-corner** distance to the
origin, not by the cell's **lower-bound** distance — the ordering rule the delta and the
design both name ("nearest-first (lower-bound distance) order", bot-behaviors "The sight
walk"; design § sight walk "lower-bound cell distance first, the same ordering rule as
`CoarseQuery`"). For an origin that is not cell-aligned, a farther block in a cell whose min
corner is closer is read first and becomes `nearest`.

### B1 (blocker) — `SightQuery` orders cells by min-corner distance, not lower-bound distance

- `fineReadCell` (`SightQuery.java:480`) computes each hit's distance to the origin correctly
  (`sqrt(dist2(x,y,z,ox,oy,oz))`), and inside one cell keeps the closest hit
  (`:481-484`).
- The cells are ordered by `cmpCell` (`:314-321`) using `dist2(cellOrigin...)`. `cellOrigin`
  (`CoarseCube.java:449-455`) returns the cell's **min corner** `(cx*64+lx*8, ...)`, not
  the nearest point of the cell box.
- `CoarseQuery` does not use that: its candidate sort uses `minCellD2` (`CoarseQuery.java:433-438`,
  called at `:795`), the clamped distance from the origin to the cell's XZ box (0 when the
  cell spans the origin axis).
- **Concrete failure** (reproduced by the reviewer with a probe test against `c0a2b36`, not
  committed): origin `(5, 65, 5)` (non-aligned), `oak_log` at `(4, 65, 5)` (distance 1)
  and at `(9, 65, 5)` (distance 4).
  - Cell `[0..7]×[64..71]×[0..7]` min corner `(0,64,0)` → `dist2 = 25+1+25 = 51`.
  - Cell `[8..15]×[64..71]×[0..7]` min corner `(8,64,0)` → `dist2 = 9+1+25 = 35`.
  - `cmpCell` reads cell `[8..15]` first and `nearest.putIfAbsent` (`:405-407`) fixes
    `oak_log` at `(9,65,5) dist=4.0`, with the block at distance 1 never reported as the
    nearest. The probe printed `nearest=9,65,5 dist=4.0 count=2 partial=false` for that
    world. Under the lower-bound rule `minCellD2` gives cell `[0..7]` distance 0 (box spans
    x=5) and cell `[8..15]` distance 3 — the order flips and the true nearest wins.
- The existing tests all use an aligned origin `(0,64,0)` (`BotSightTest`), where the
  corner distance and the lower-bound distance agree; none covers a non-aligned origin.
- **Fix:** order the shell's cells by lower-bound distance (e.g. `CoarseQuery.minCellD2`-style
  clipped distance in x/y/z, or the cell's minimum over the 512 positions), ties by the
  existing axis order; add a test with a non-aligned origin where the min-corner order and
  the lower-bound order disagree (the probe case above), asserting the nearer block is
  `nearest`.

## Verified sound at `c0a2b36`

- **Cube presence and tally** (`CoarseCube.java`, `f26f503`): `presence` 512-bit mask set in the
  existing `applyBits` palette loop for every non-air block, `kindCount` tallied over the
  same palette walk; `presenceCount()`, `presenceCellIndices()`, `tally()`; per-target masks
  untouched. `WorldQueryCoreTest` fake world now returns the whole section palette.
- **Ladder and walk** (`SightQuery.java`): `shellSequence(64) = [32,64]`, `128 = [32,64,128]`,
  `100 = [32,64,100]`, `32 = [32]` (`BotSightTest.sight_walks_the_ladder_from_32_to_the_radius`);
  `ringCubeCoords` ring walk; `cellInShellRing` filter for straddling cubes; null cube in a
  shell → `unknownInShell`, `partial=true`, walk stops after that shell; `ring.unloaded`
  counts every null `snap.anyCube` cube; `publishIfProgress` refuses when nothing was walked
  (no progress → 503 stays).
- **JSON** (`SightJson.java`): compact body `{kinds:[{kind, nearest:{x,y,z,dist}, count}],
  partial?, radius_clamped?, ring:{unloaded}, ms, bytes:{plain}}`; `MAX_BODY = 8192`; kinds
  ordered by nearest distance then kind id, capped at `top` (≤ 12); a kind without a
  confirmed fine hit is not emitted.
- **Route** (`HttpApiServer.java:2660-2885`): `POST /api/sight`; 405 non-POST; malformed JSON /
  missing or malformed origin / missing, non-integer or <1 radius → 400; radius >128 clamped
  with `radius_clamped`; `top` clamped 1..12; unknown dimension 400; `hasChunk` probe via
  `sightProbeFor`; walk issued off the server thread (`startSightOffThread`, same hop as
  world_query); handler waits `400 ms + 50 ms` grace from `startedNs`, reads `partialAnswer()`
  before `expire()`, 200 partial or 503 (`in_progress` / `cut_off`); 200 writer enforces the
  8,192-byte cap (413 otherwise). No timeout widened.
- **Agent** (`agent/agent.py:1934-1996`, `agent/api.py:159-195`): `_local_terrain_summary` reads
  `api.sight` (radius 64, top 8) and never `api.blocks`; line `sight(r=64[,partial])=kind
  xcount @ (x, y, z) d=Nm`, ≤ 8 kinds, ≤ 600 bytes, rows dropped whole when over budget;
  `sight=none within 64` when the answer has no kinds; failure / timeout / unusable shape →
  one `sight=unavailable (...)` line; no `near_blocks` string remains outside a comment;
  still logged per plan call (`plan terrain summary: ...`).
- **Tasks:** 1.5, 1.6, 2.1–2.5 ticked; 2.6 (measure on test) and 2.7 (tick after reviewer
  PASS + lead measurement run) unticked, as they should be before this verdict.

## Evidence at `c0a2b36`

- `openspec validate bot-sight --strict` in `/tmp/rev-c0a2b36-sight`: "Change 'bot-sight' is
  valid", rc 0.
- Python: `python3 -m pytest -q tests/test_sight_line.py tests/test_sight_line_hermetic.py` →
  12 passed, 0 failed.
- Java (`GRADLE_OPTS=-Xmx2g nice -n 19 ./gradlew --max-workers=2 --offline --no-daemon :test
  --tests "com.sigmastrain.aiplayermod.worldquery.*" --tests "com.sigmastrain.aiplayermod.api.*"
  --rerun-tasks`): 22 XMLs, 268 tests, 267 pass, 1 failure —
  `BoundedHandlerTest.aHandlerThatAlreadyAnsweredDoesNotLeakASecondResponse`
  ("the swallowed second send must be reported, not silent"). The test and `BoundedHandler`
  are unchanged by this range (`HttpApiServer.java` is the only api main file touched); the
  rerun of `BoundedHandlerTest` alone was green (4/4, rc 0). It is a pre-existing timing
  flake under load, not from this change. All sight classes green: `BotSightTest` 9/9,
  `HttpApiServerSightRouteTest` 11/11, `WorldQueryCostTest` 28/28, `WorldQueryRun13Test`
  18/18.
- Reviewer probe (`RvProbeSightOrderTest`, run at `c0a2b36`, not committed): aligned-origin
  visible output `RVPROBE nearest=9,65,5 dist=4.0 count=2 partial=false` for the B1 world.

## Non-blocking notes

- **N1** — `ring.unloaded` (`SightQuery.java:360-365`, `:373`) counts a cube whose
  `snap.anyCube` is null: pending, unbuilt, or unloaded. The api-http field text says "cubes
  in the walked extent that lie in unloaded chunks", and the bot-behaviors text says
  "pending or unbuilt cubes, and cubes in unloaded chunks, are unknown". A pending cube is
  counted as unloaded here (a wording proxy; same as world_query's own `unloaded`).
- **N2** — the sight route's expiry path (`awaitAndAnswerSight`: partial-before-expire 200,
  503 when no partial) has no direct test; `HttpApiServerSightRouteTest` covers only the
  "no server → 503" case (`without_a_server_a_valid_call_is_503_not_an_exception`). The
  logic mirrors `awaitAndAnswerQuery`, and `BotSightTest.an_unbuilt_shell_makes_the_answer_partial_and_never_reports_the_kind_absent`
  covers the walk side.
- **N3** — `FineReadQueue.drain` (`QueryEngine.java`) alternates `tasks` (world_query) and
  `kindTasks` (sight) only by polling one of each per pass, and breaks the pass when a
  `FineTask` is re-queued; under a sustained world_query backlog a sight `KindFineTask`
  could wait longer than the comment implies (fairness; it still gets a turn when the
  re-queued task's own batch loop yields).
- **N4** — `HttpApiServer.handleSight` reads the whole request body with no size limit
  (`readBodyStrict`, `:2753-2761`), like the other POST routes; the 8,192-byte cap applies to
  the answer only and the 413 branch is effectively unreachable (the body is bounded by `top`
  ≤ 12 kinds).
- **N5** — in `_local_terrain_summary`, `count = int(k.get("count", 0))` sits outside the
  `try` that converts `x/y/z/dist`; a sight entry with a non-numeric `count` raises out of
  the loop and out of the method instead of yielding `sight=unavailable`. Only reachable
  with a malformed server body.
- **N6** — `unknownInShell` stops the walk after the first shell with an unknown cube (the
  answer is partial and the shells beyond are never walked), consistent with "did not finish
  its extent"; the delta does not require continuing past it.
- **N7** — the `presence` mask and `kindCount` map add per-block work (a `HashMap.merge` per
  block) to every cube build, for every `world_query` caller, not just sight.

## Recommendation

Fix B1 in `SightQuery` (lower-bound cell ordering, same rule as `CoarseQuery.minCellD2`) and
add the non-aligned-origin nearest test; re-review the fix commit. Everything else in
`c0a2b36` is sound.

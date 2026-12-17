# Code review: wide-search-fixes at bf7e266

**Verdict: CHANGES NEEDED** — one blocker (a regression in an existing guard
test) and one covering gap (a cited coverage claim that a call-site mutant
survives). Everything else in the diff checks out; the geometry correction is
right.

Reviewed rev `bf7e2665707a0adc25999718467f2a54f8c7403c` "feat(wide-search-fixes):
starting-radius shells, budgeted resumable scan, cached routes off the hop
pool", parent `0460079` (spec PASS), base `32cb2ed`, branch
`minecraft-wt-deepseek` tip. Detached worktree `/tmp/rev-bf7e266`.
`openspec validate wide-search-fixes --strict` rc 0 at this rev. One commit
since `0460079` (`git log 0460079..bf7e266` = bf7e266 only). 16 files:
7 main, 3 new/changed test files, 6 openspec.

## 1. Blocker: the full Java suite is RED at bf7e266 — TickHeartbeatTest

`TickHeartbeatTest.theHealthPathCannotReachTheServerThreadEvenIfSomebodyTries`
fails on the clean rev. Message: **"field hopPool can reach the server thread"**
(JUnit XML: `expected: <false> but was: <true>`, TickHeartbeatTest.java:245).

- The test walks `HttpApiServer`'s declared fields and fails on the FIRST field
  whose type is (or is assignable to) `MinecraftServer` or `Executor` (it is a
  permanent guard from the tick-heartbeat work: the `/health` answer must not
  share a path with anything that could block on the server thread).
- At parent `0460079` the pool was a local: `start()` did
  `server.setExecutor(Executors.newFixedThreadPool(4))` (line 78 at 0460079);
  no `Executor`-typed field existed, and the test was green. I ran it at the
  parent in a fresh worktree: green.
- bf7e266 adds two fields of type `ExecutorService`:
  `private final ExecutorService hopPool = ...` and
  `private final ExecutorService cachedDispatchPool = ...`
  (`HttpApiServer.java:64` and `:70`). Both trip the guard.
- The builder's own 7 named classes (WideSearchRadiusTest,
  MineBehaviorBudgetTest, HttpApiServerCachedPollTest, FindBlocksFailureTest,
  MineBehaviorTargetTest, MineBlockIdentityTest, BoundedHandlerTest) do not
  include TickHeartbeatTest, so the regression was not seen. My clean full run
  at bf7e266: **208 tests, 1 failed** (this one).

Fix is the builder's call, but the guard's stated intent is "nothing the
health answer depends on is allowed to hold a server or an executor handed in
from outside". Two honest routes:
- keep the pools out of `Executor`-typed fields of `HttpApiServer` (e.g. hold
  them in a small `ApiPools` holder object created in `start()` — the field
  type is then `ApiPools`, not `Executor`), or
- amend the guard test so it keeps its real property (the health path cannot
  reach the server thread / an executor that can reach it) and explicitly
  allows the two internal pools with a comment saying why. Do not silently
  weaken it.

Either way the review-visible fact is: the suite was green at 0460079 and red
at bf7e266, so bf7e266 cannot be PASS while that stands.

## 2. Blocker: the per-tick budget at the call site is unpinned (mutant survives)

Spec `wide-search-fixes` bot-behaviors "Search scans MUST be budgeted per
server tick"; tasks.md 2.2: `BUDGET_BLOCK_READS_PER_TICK = 4096` bounds
`MineBehavior.tickSearching`. `MineBehaviorBudgetTest` drives
`BlockScanCursor.step(...)` directly — it never calls `MineBehavior.tickSearching`
or `searchBudgeted`. No test in the repo does.

I ran the full Java suite at bf7e266 with the two call sites in
`MineBehavior` mutated to `cursor.step(Integer.MAX_VALUE, ...)` (an unbounded
tick — the exact failure the requirement exists to prevent): **nothing else
reddened** (207 pass, only the TickHeartbeat guard red from §1). The builder's
M5 (budget off-by-one inside `BlockScanCursor`) is killed by the cursor unit
test, but the wiring from `MineBehavior` to the constant is not.

Same for the other two claims in the same test file: "resumed scan reads the
same set as the unbudgeted scan" compares the cursor against itself with
`Integer.MAX_VALUE` (not against a replica of the old `findBlock` loop), so a
cursor order/step bug would not be seen by that parity check.

The honest fix given the class needs Minecraft types: either add a seam test
(a tiny pure helper `MineBehavior` calls, or a package-private static
`budgetedStep(cursor, budget, visitor)` used by both `tickSearching` and
`searchBudgeted` that a test can call with a real cursor), and re-run the M5
mutant against it; or state plainly in tasks.md 2.5 that the budget wiring is
covered only by in-game testing and record that run. I'd prefer the seam: the
whole point of the requirement is the per-tick bound.

## 3. Spec wording: geometry correction is RIGHT — accept it

The builder asks me to confirm the wording change (item 5). I verified it
against `cellsFor` at bf7e266 (`WideSearchBehavior.java:174-186`):
`minX = cx - radius`, loops `cx <= maxX` step 16, the cell at `cx` covers
`[cx, cx+15]` (a 16-block scan from `startNextCell` / `scanX`). So:
- radius 16 → `minX = -16`, … `cx` up to 16, last cell ends at 31;
- radius 32 → last cell ends at 47;
- radius 64 → last cell ends at 79.

A target at 40 is outside radius 16 (max 31) and inside radius 32 (max 47);
it is found in the **32** shell, not the 64 shell the lead's message named.
The builder's spec edit is accurate and the lead's "~40 → 64 shell" ask was
off by one shell. Accept the spec wording as written; note the lead should see
this in the PASS message.

## 4. What I verified and agree with

- **WideSearchBehavior starting-radius** (`resolveStartRadius` 418-429,
  `shellSequence` 450-462, `beginShell` 146-163, `currentShellRadius` usage at
  321/563): `extra.radius` wins over the top-level field; non-positive falls
  back to 32; clamped `[1, 1024]`; `start 16 → 16, 32, 64, 128, 256, 512`;
  `start 64 → 64, 128, 256, 512`; `start >= 512 → single shell`; ceiling
  `min(start >= 512 ? start : 512, 1024)`. Matches the spec delta.
- **BlockScanCursor parity**: shell lattice x-outer / y-mid / z-inner, `r +=
  (r < 64 ? 1 : 2)`, interior and out-of-Y skipped without a read, column
  x-outer / z-mid / y-descending to minY (I compared against the old
  `findBlock`/`columnScan` removed by this diff). The only behaviour
  difference is benign: old `findBlock` broke out of the loop at the end of
  the shell that contained the first match; the new cursor keeps reading to
  the end of the 4096-read budget, which can reach into the next shell if the
  budget crosses a shell boundary. A match from the next shell can be closer in
  Euclidean distance than the first shell's corner match; both are valid
  matches and the spec only requires "a target found within the budgeted
  prefix MUST be returned without waiting for later ticks". Not a defect.
- **`searchBudgeted` + `tickSearching` flow**: cursor null → new cursor with
  alternating shell/column; match sets `scanNearest` → jump to EQUIPPING
  (radiusIndex reset); exhausted shell with no match → `radiusIndex++` and
  escalation on `SEARCH_RADII` (unchanged); column exhausted no match →
  RUNNING. `scanNearest`/`scanNearestDist` reset on new cursor. Fine.
- **Cached routes off the hop pool**: `dispatch` checks
  `isCachedRequest(method, path)` (GET only; `/bots`; `/bot/{name}` = status;
  `status|brain|voxel|entities|blocks`), answers inline on the HttpServer
  dispatch executor `cachedDispatchPool`; everything else is submitted to a
  separate `hopPool` before `bounded.handle`. A stalled server thread (all 4
  hop threads waiting) cannot delay a cached route. `server.setExecutor(
  cachedDispatchPool)`; health is still on its own listener.
- **`/brain` from cache**: `BotPlayer.cachedBrain` is `volatile`, set on the
  server tick in `refreshCache()` (`bot.getBrain().toMap()` inside try/catch);
  `/brain` case `sendJson(exchange, 200, bot.getCachedBrain())` at
  HttpApiServer.java:1492-1497 (the `case "brain"` at :1492), no
  `server.execute`/`boundedJoin`. `toMap()`
  builds fresh nested maps, so the snapshot is safe to serialize off-thread.
- **Surfaces**: `l3_planner.py` WIDE_SEARCH block says starting radius, ladder
  up to 512, omit = 512; `prompts.py:104` wide_search says "starting radius —
  the bot covers it first, then escalates up the ladder to the 512 ceiling;
  512 or more is a single shell, default 512"; `SkillRegistry` goto_and_scan
  rewritten; `agent.py:5694-5696` comment. `test_l3_fallback_prompt`: 4 tests
  OK rc 0. `agent/test_agent_chat.py` does not exist in the tree (the builder
  named "test_agent_chat" — perhaps test_dispatch_must_start; I did not run the
  other two).

## 5. My mutants (run in `/tmp/rev-bf7e266`, restored, md5-identical to bf7e266)

- M1 `dispatch` sends cached routes to the hop pool → **killed** by
  `HttpApiServerCachedPollTest` (2 red: `aCachedRouteAnswersWhileEveryHopThreadIsBlockedOnTheServerThread`,
  `theCachedRouteIsNotHandedToTheHopPool`).
- M2 `isCachedRequest` drops `brain` → **killed** by
  `HttpApiServerCachedPollTest.cachedRoutesAreTheStatusFamilyOnly` (1 red).
- M3 `tickSearching`/`searchBudgeted` call sites pass `Integer.MAX_VALUE`
  instead of `BUDGET_BLOCK_READS_PER_TICK` → **SURVIVED**: full suite 208
  tests, 1 failed, and that one is the §1 TickHeartbeat red (same as clean).
  This is the §2 finding.
- Not run by me: the ladder mutants the builder reports (its M1–M4). I read
  `WideSearchRadiusTest` instead: 11 tests, including
  `a_target_beyond_the_supplied_radius_is_found_once_escalation_covers_it`
  (shells 16/32/64, `coveredByShell` for 30/40/50 against grids spanning to
  31/47/79), `a_supplied_radius_at_a_ladder_value_continues_up_the_ladder`,
  `the_wide_search_tool_default_radius_is_a_single_512_shell`,
  `a_radius_above_the_default_ceiling_is_its_own_single_shell`,
  `the_ceiling_is_the_default_512_not_the_ladder_top_1024` — the content
  pins the spec's ladder scenarios on the pure functions.

## 6. Non-blocking nits

- `SkillRegistry` goto_and_scan: "the next ladder steps (64, 128, 256, and 512
  when radius is below 512)" omits 32 — for a start below 32 the next step is
  32 (e.g. 16 → 32 → 64 …). Add "32" or say "the next ladder values above it".
- Spec delta scenario "A supplied radius below the first shell ..." carries
  the sentence "(a 3×3 grid of 16-block cells = 9 cells, covering 33×33
  blocks)" — 3 cells of 16 blocks cover 48×48 (`cellsFor`: centers at -16, 0,
  16 → -16..31 on each axis), and the rest of the same sentence says the grid
  spans to 31 / 47 / 79. This sentence predates bf7e266 (present at 0460079,
  where it was PASSed), so it is a carried nit: drop "33×33" or say "covering
  to 31 blocks". Not a blocker.
- `MineBehavior` instance per directive means `scanCursor` is not reset in
  `start()`; fine today (a new instance is created per directive), worth a
  one-line comment.
- `tickSearching` computes `center` from the current tick's `player.blockPosition()`
  while the cursor scans around the start-of-scan center; only differs if the
  bot is teleported mid-scan (not in the search path). No action.

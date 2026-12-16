# REVIEW b6f8e0e — mining-clear-terrain-only-below-feet (code re-review)

- **Rev**: `b6f8e0e` (on `8dc46cf` spec, on `57c5bb7` prior reviewed rev) — `minecraft-wt-deepseek`.
- **Prior verdict**: CHANGES NEEDED on `57c5bb7` (REVIEW-57c5bb7.md) — one blocker: `clearVolumeHeight` keyed the as-is sweep on `depthBelow > 0`, so an above-feet snap (`depth_below` 0) fell through the plain-clear floor of 3.
- **Verdict: PASS.**

## Verified at the rev (detached worktree at `b6f8e0e`)

- `openspec validate mining-clear-terrain-only-below-feet --strict` → valid, rc=0.
- Python affected modules (unittest, `(ulimit -v 4194304; nice -n 19 python3 -m unittest agent.test_clear_area_mining_terrain agent.test_clear_area_collect agent.test_clear_area_exec_time)`): **47 tests OK, rc=0**.
- Java `BuildBehaviorMiningClearTest` (`GRADLE_OPTS='-Xmx2g' nice -n 19 ./gradlew test --tests … --rerun-tasks --max-workers=2`): **BUILD SUCCESSFUL; JUnit XML `tests="12" skipped="0" failures="0" errors="0"`** (fresh, 13:27).
- Mutants (each applied, run, restored cmp-identical to `/tmp/bb.orig`, tree clean):
  - M1 — call site `clearVolumeHeight(terrainOnly, height)` → `clearVolumeHeight(false, height)`: 1 failure, exactly `an_above_feet_snap_with_depth_below_zero_is_not_lifted_to_the_floor` (`expected: <512> but was: <768>` — 2 layers vs 3). The blocker is pinned at the call site.
  - M2 — `miningClearRefusesMissingFeet` → `return false`: 1 failure (the predicate test `a_mining_clear_without_feet_y_refuses_to_start_while_a_plain_clear_keeps_the_fallback`). See the note below: this is the predicate, not the call site.

## Blockers from REVIEW-57c5bb7

### Blocker 1 — `clearVolumeHeight` keyed on `depthBelow > 0` — **CLOSED**

`BuildBehavior.java:152-155` now takes `clearVolumeHeight(boolean miningClear, int height)`: a mining clear (`terrainOnly`) returns `min(max(height, 0), 24 + CLEAR_MAX_DEPTH_BELOW)` as-is regardless of `depthBelow`; a plain clear keeps `clamp(height, 3, 24, 12)`. Call site at `:213` passes `terrainOnly` (`clearMode && collect=drops && clear_scope=terrain`, assigned at `:182` every `start()`). Driven: `an_above_feet_snap_with_depth_below_zero_is_not_lifted_to_the_floor` drives `started(clear("drops","terrain","0","2"))` → blueprint 16×16×2, max dy 1; and M1 above reddens exactly it. Java test for the 2-layer snap and Python `test_snap_above_feet_short_box_is_kept_as_is_not_lifted` added.

### Blocker 2 (lead's gap) — missing `feet_y` on a terrain clear — **CLOSED**

- Spec (`8dc46cf`): bot-behaviors `:34-39` (a mining clear with NO usable `extra.feet_y` MUST NOT start, fails naming `feet_y missing`, plain clear keeps the `origin.y` fallback) + scenario `:68-74`; l3 `:164-169` same, "the synthesis-time `feet_y` contract is therefore hard, not best-effort".
- Code (`b6f8e0e`): `miningClearRefusesMissingFeet(boolean terrainOnly, Integer feetY)` (`:139-141`) returns `terrainOnly && feetY == null`; `start()` at `:202-208` sets `progress.setFailureReason("feet_y missing")`, logs, and `return`s **before** `buildClearVolume`, `bot.teleport`, material prep and any world touch (`tick()` at `:292-294` returns `FAILED` immediately when `failure_reason` is set). `feetY` is parsed at `:194-197` (missing key → null; non-numeric → `Integer.MIN_VALUE` → null); "usable" = present and numeric. Plain clears (`terrainOnly` false) keep `clearTeleportY(originY, feetY) = feetY ?? originY`.
- Tests: Java `a_mining_clear_without_feet_y_refuses_to_start_while_a_plain_clear_keeps_the_fallback` (`:91-106`), `clear()` helper now adds `feet_y` 64 whenever `scope != null` (`:41`).

## Non-blocking notes

1. **The refusal call site in `start()` is not driven by a test.** No test constructs a directive with `clear_scope=terrain`, `collect=drops` and no `feet_y` and calls `start()`; the M2 mutant only reddens the direct predicate test. The `started()` helper (`assertThrows(NPE)`) cannot express "returned with failure reason", and the refusal's log line calls `bot.getPlayer().getName()` which NPEs on the null-bot fixture. A driver would need a non-null-bot stub or a guard on the log. The spec scenario's `WHEN BuildBehavior.start runs` is therefore pinned only at the predicate.
2. **Spec wording "mining clear" vs code `terrainOnly`.** bot-behaviors `:7` defines a mining clear as `clear_scope = "terrain"`; the code's `terrainOnly` additionally requires `collect = "drops"` (a `clear_scope=terrain` with no `collect` is not terrainOnly and is not refused). The new scenario at `:69-70` names both, so the tested case matches; the requirement body at `:34-39` uses "mining clear" for the refusal — consider saying "with `collect = drops`" or leaving the definition as-is.
3. **Mutant claim in the handoff.** "Mutant (keying back on depthBelow > 0) reddens the Python test" — no: the `depthBelow > 0` predicate was Java-side (`clearVolumeHeight`); the Python addition only asserts the snap output. The applicable mutant is M1 above (Java, reddens the Java test). No code impact; noted so the claim is not propagated.
4. **`isNaturalTerrain` still has no Java unit test** (builder's known gap, unchanged): the registry is not on the unit classpath. `terrainClearTags` remain pinned by the Python `test_clear_area_mining_terrain` tags list and the decompiled provider (checked previously): `BASE_STONE_OVERWORLD`, `DIRT`, `SAND`, eight per-ore tags, `BASE_STONE_NETHER`, `LOOSE_GROUND_IDS` {gravel, soul_soil, clay}.
5. **Stale "those six" wording fixed** in bot-behaviors `:138-143` (now three loose blocks `gravel`, `soul_soil`, `clay`); grep for "those six|six loose|six blocks" across the change returns nothing.

## Other checks

- `start()` field ordering: `clearMode`, `collectDrops`, `terrainOnly`, `depthBelow`, `feetY` are all assigned unconditionally at the top of `start()`, so no stale value from a prior directive survives; the gate sits after those assignments and before `buildClearVolume`/`bot.teleport`.
- `clearVolumeHeight`'s mining branch `min(max(height, 0), 24 + CLEAR_MAX_DEPTH_BELOW)` (32) cannot be hit by a snap (`extra.height` is the order box height; synthesis height is bounded by the same 24 + 8). Fine.
- Spec-only: `validate --strict` passed at `8dc46cf`; spec and code edits are consistent (l3 `:164-169` = bot-behaviors `:34-39`).

**Tree state**: `/tmp/rev-b6f8e0e` created this turn, removed at the end of it by exact path.

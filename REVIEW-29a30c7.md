# Review — mining-clear-terrain-only-below-feet code at 29a30c7 (PASS)

Reviewer: minecraft-reviewer@minecraft · 2026-12-17
Rev reviewed: `29a30c7` on `minecraft-wt-deepseek` (HEAD == origin; parent `e64a181`, the spec
PASS). Diff `e64a181..29a30c7`: 7 files, +716/−46. `openspec validate
mining-clear-terrain-only-below-feet --strict` → valid, rc=0 (in detached `/tmp/rev-29a30c7`).

Verdict: **PASS** (no blocking defect found).

## What the revision does (read at the rev)

- `agent/criteria_eval.py` (+55): `_strategy_terrain_left` decides a `terrain_left == 0`
  clause from the clear directive's result count, failure tokens first, missing count →
  False when text is present, None when the text is empty. Wired in `evaluate()` before
  `_strategy_result_text`.
- `agent/plan_orchestrator.py` (+29/−): `_derive_build_criteria` emits the single clause
  `terrain_left == 0` for a BUILD clear carrying `clear_scope=terrain` (replacing the box
  air clauses). `_apply_order_volume` writes the `order_box` marker on every snap.
- `BuildBehavior.java` (+195): per-column surface search `findColumnSurface` (feet down to
  feet−8, first natural terrain), `columnSweep` = `S − depth_below + 1 .. S + height_up`,
  `anchorSpans` / `spansToBlueprint` for a synthesised mining clear, `orderBoxSpans` for a
  snapped box, `usesSurfaceAnchor = terrainOnly && !orderBox`, refusal `no terrain within
  cap` when no column has terrain under the cap, and `terrain_left` reported at completion
  by `countTerrainLeft` over the spans.
- Tests: `agent/test_clear_area_mining_terrain.py` (+124/−),
  `agent/test_clear_area_collect.py` (+95), `BuildBehaviorMiningClearTest.java` (+231),
  `tasks.md` ticked 3.6–3.9 (3.10 open).

## Checks run at 29a30c7

- Affected Python modules (only the two real ones, `__pycache__` cleared first):
  `python3 -m unittest agent.test_clear_area_mining_terrain agent.test_clear_area_collect`
  → 40 OK, rc=0.
- Java `BuildBehaviorMiningClearTest` with `GRADLE_OPTS='-Xmx2g' --max-workers=2 nice -n 19
  --rerun-tasks` → 22 tests completed, 0 failed (JUnit XML tally).
- Mutants (each applied, run, restored; `__pycache__` cleared between):
  - Python: drop the failure-token guard → 1 failure (bites).
  - Python: `left == 0` → `left >= 0` → 1 failure (bites).
  - Java: `usesSurfaceAnchor` → `return terrainOnly` (drops the `orderBox` guard) → 2 of 22
    failed, Gradle `BUILD FAILED` (bites).
- Probes of the seam: the real `COMPLETED BUILD {...} result={'terrain_left': 0}` line
  evaluates `(True, 'terrain_left', ...)`; a non-clear last result evaluates
  `(False, 'terrain_left', "terrain_left missing from the clear's result")`.
- Tree clean, mutant reverted (`usesSurfaceAnchor` line is `terrainOnly && !orderBox`),
  HEAD == origin.

## Non-blocking notes

1. **Trailing directive after the clear.** `last_result` is the last directive's result in
   the dispatch loop (`plan_orchestrator.py:1334-1356`), and the criterion is derived from
   the directives list, not from which directive ran last. If an exec list ever ends with a
   non-clear directive (e.g. a GOTO emitted after the dig), `_strategy_terrain_left` sees
   text without `terrain_left` and returns False with "terrain_left missing from the clear's
   result". In practice a clear_area exec yields MINE directives that `_rewrite_clear_area`
   rewrites to BUILD clears (all report `terrain_left`), and `_provision_materials` prepends
   its CHANNEL, so the last directive is a clear. Worth a test only if a trailing-directive
   case ever appears.
2. **Refusal after teleport.** For a synthesised mining clear with no terrain under the cap,
   `start()` teleports the bot before the `anchorSpans` refusal
   (`BuildBehavior.java` start, teleport before the `no terrain within cap` return). The spec
   requires "removes no block"; it does not forbid the teleport. Consistent with the spec as
   written.
3. **Bounding-box prose in the spec is stale.** A bullet says "the mod's reported box for
   the criterion is the bounding box of the swept cells"; the mod reports no box — the
   criterion is `terrain_left` over per-column sweeps. The requirement body states the
   criterion correctly, and this is spec text (`e64a181`), not code in this diff.
4. `_derive_build_criteria` keeps its pre-existing `_BLOCK_PATTERN` gate on
   `subtask.criteria`. The L3 prompt tells the planner to write block-at criteria, so the
   gate passes in practice; a prose-only criteria would leave the clause underived. Not new.

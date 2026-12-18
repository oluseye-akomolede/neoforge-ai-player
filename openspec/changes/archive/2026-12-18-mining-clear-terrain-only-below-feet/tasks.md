## 1. Spec (this change)

- [x] 1.1 State the discriminator: a mining clear is a clear on a plan promoted
  from a clarify reading with `bound_kind` `clear_area` (`plan.meta["promoted_from_clarify"]`
  only, never the order text) — the same reading the collect mark reads.
- [x] 1.2 State the volume change: a `clear_area` clear carries `extra.clear_scope = "terrain"`
  and `extra.depth_below` (clamped to `CLEAR_AREA_MAX_DEPTH = 8`, default
  `CLEAR_AREA_DEFAULT_DEPTH = 3`) — a new key, never `extra.depth`, which stays
  the z-extent — so its volume reaches below the feet cell as well as above.
  One model: origin is the box minimum, `extra.height` is the box's own height
  (`height + depth_below` at synthesis, the order box's height as-is after a
  snap), and the mod sweeps exactly `extra.height` layers upward. The bot's
  real feet y is carried explicitly as `extra.feet_y` (set at synthesis) and is
  the only source of the teleport y, NEVER `origin.y + depth_below` (not the
  feet cell once an order box moves the origin) and never `dy`. The
  order-volume snap matches `size` and `height` and re-derives `depth_below` as
  a hint. A plain clear keeps the feet-cell upward-only anchor and `dy`.
- [x] 1.3 State the boundary in `bot-behaviors`: a `clear_scope = "terrain"`
  clear removes natural terrain only, decided by the vanilla block tags
  (`base_stone_overworld`, `base_stone_nether`, `dirt`, `sand`, the eight
  per-ore tags) plus three loose block-id grounds (`gravel`, `soul_soil`,
  `clay`, which have no ground-only tag), leaving structure/placed blocks standing;
  `sculk_replaceable_world_gen` is NOT the boundary; a plain clear is unchanged.
- [x] 1.4 State the completion change: a mining clear's criterion is "no
  natural-terrain block remains in the volume", not "every cell air"; a plain
  clear keeps the whole-volume air criterion.
- [x] 1.5 Scenarios for below-the-feet (default depth, clamp, plain clear
  unchanged, teleport lands at feet y not box bottom, order-name snap,
  criteria terrain), terrain-only (built blocks left, completion on terrain,
  plain clear removes everything, tags decide), and the marks (both clear
  paths, not promoted unmarked, reading-only decision, runner-shaped,
  `depth_below` is not the z-extent).
- [x] 1.6 Evidence: o1 x5 on eval-8883acd (image `511ff5df`, mod_set_hash
  `0b0a5bdf`) 0/5 — collect worked 5/5 (748/748/86/86/176 items), mined delta 0
  because the feet-cell upward box is the spawn village and cherry grove, not
  the ground; the world is `level-type: normal`, seed `20261130`, structures
  and NPCs on.
- [ ] 1.7 Follow-up (not this change; moved to change `prompt-example-defaults`, backlog 2026-12-18): change the prompt example at
  `agent/l3_planner.py:740` (`"size": 16, "height": 4`) so the model stops copying
  it verbatim and `CLEAR_AREA_DEFAULT_HEIGHT = 3` is exercised.
- [x] 1.8 `openspec validate mining-clear-terrain-only-below-feet --strict`
  passes (rc 0). Archive order: `bounded-interpretation-of-vague-orders` →
  `clear-area-exec-time-rewrite` → `clear-collects-drops-for-mining-order` →
  this change.
  Archived 2026-12-18 after `clear-collects-drops-for-mining-order` (the bounded
  requirement had moved into `clear-area-exec-time-rewrite`'s delta).

## 2. Code (after the spec review PASS)

- [x] 2.1 `agent/plan_orchestrator.py`: extend `_mark_clear_collect` to also set
  `extra.clear_scope = "terrain"` on every `BUILD clear` of a promoted
  `clear_area` plan (both paths); set `extra.depth_below` from the reading
  (clamped, default `CLEAR_AREA_DEFAULT_DEPTH = 3`) on the synthesised clear
  and on a planner's own `BUILD clear` when it names no depth, keeping
  `extra.depth` (z-extent) untouched. The directive origin is the box minimum
  (`y0 = feet.y - depth_below`). Keep both marks through `_repair_directive`
  and `_apply_order_volume`; `_apply_order_volume` matches
  `size` and `height` and re-derives `depth_below` as a hint, taking the order box as-is.
- [x] 2.1b `_rewrite_clear_area`: place the synthesised clear at
  `y0 = feet.y - depth_below`, set `extra.height = height + depth_below` (the
  box's own height), `extra.depth_below` and `extra.feet_y`, so the upward
  extent is unchanged.
- [x] 2.2 `_derive_build_criteria`: for a `clear_scope = "terrain"` clear the
  criterion is "no natural-terrain block remains in the volume" (a terrain
  check), not an air clause for every cell; a plain clear keeps the whole-volume
  air clauses.
- [x] 2.3 `BuildBehavior.java`: clear mode with `clear_scope = "terrain"` —
  volume is `extra.height` layers from the origin upward; the loop removes a cell only when
  `BlockState.is(terrain tags / ore family)` or block-id equality for the three
  loose grounds, skips built cells without failing, and completes when no
  terrain remains; `start` teleports the bot clear of the footprint using the
  carried **`extra.feet_y`** (the bot's real feet y), NOT `dy` and never
  `origin.y + depth_below`, with a scenario test; a mining clear with no
  usable `feet_y` fails the directive naming `feet_y missing` (plain clear
  keeps the `origin.y` fallback); drops as the collect requirement says.
  Plain clear unchanged.
- [x] 2.4 Tests: agent (`test_clear_area_collect.py` + terrain depth/marks
  cases: runner-shaped, synthesised and planner's-own, clamp/default, plain
  clear unchanged, criteria derivation, `depth_below` not the z-extent,
  order-volume snap) and Java (`BuildBehaviorClearCollectTest` or a sibling:
  one-origin volume range, terrain classification, built-block skip, completion
  on terrain, plain clear, teleport lands at feet y not box bottom,
  missing-feet_y refusal). Run bounded: Gradle `-Xmx2g`,
  `--max-workers=2`, `nice -n 19`; Python under `(ulimit -v 4194304; nice -n 19
  python3 -m unittest …)`.
- [x] 2.5 Mutants, each run and restored (md5 == HEAD): drop the `clear_scope`
  mark; drop the terrain tag check; drop the below-feet cells; make completion
  key on every cell air; make a plain clear terrain-only; key the mark on the
  order text.
- [x] 2.6 Affected suite run bounded; no image, no jar, no pin, no pods.

## 3. Spec follow-up: anchor at the terrain surface (row `affd336c`)

- [x] 3.1 Evidence: probe row `4ea2a2dc` — the o1 box y 115..121 (a cherry canopy
  at feet 118) holds exactly 5 terrain cells (base_stone_overworld 3, dirt 2);
  y 105..126 holds 2015; o1 x5 on eval-b6f8e0e cleared only those 5 and read
  "mined items rose by 5 (need >= 16)".
- [x] 3.2 Spec (`bot-behaviors` + `l3`): a synthesised mining clear is anchored
  at the **per-column** terrain surface `S(x, z)` the mod finds at
  `BuildBehavior.start` (each footprint column's own first terrain cell within
  8 layers below the feet; a stray terrain cell moves only its own column, never
  the box); each column sweeps `S(x, z) - depth_below + 1 .. S(x, z) + height_up`,
  the reported box is the bounding box of the sweeps; no terrain in any
  column within the cap is a refusal (`no terrain within cap`), never a silent
  clear; the teleport y stays `extra.feet_y`; an order box keeps its anchor; the
  criterion is the mod-reported `terrain_left == 0` (natural-terrain blocks
  left in its per-column sweeps), never the bounding box. (Lead 21:08Z: the
  highest-cell surface `S = max` is broken by the stray cells in y 115..121.
  Lead 21:10Z: a bounding-box criterion contradicts the per-column sweep — the
  stray column's 113 is never swept. Lead 21:11Z: one mechanism only,
  the mod-reported `terrain_left` in the directive result. Lead 21:22Z:
  `depth_below` counts ground layers including S — sweep
  `S - depth_below + 1 .. S + height_up`, so flat ground (S = feet-1) gives
  exactly today's 109..115 and the canopy box is 111..117.)
- [x] 3.3 Scenarios: canopy spawn clears the terrain at the surface (5 → the
  ground's terrain reachable), plain clear unchanged, no-terrain refusal, order
  box keeps its anchor, completion on the swept cells (stray scenario: after the
  clear the criterion is True), planner writes no surface height.
- [x] 3.4 `openspec validate mining-clear-terrain-only-below-feet --strict` rc 0.
- [x] 3.5 Reviewer blockers on `698635f`/`6b3f753` fixed in the same change:
  (1) flat-ground body vs scenario aligned (surface anchor is one layer below
  the feet anchor when the feet stand on the ground; sweep 109..115, the same
  layers as today); (2) the canopy scenario's data matches the probe (y 113 holds 166
  non-air of 256 columns; the 2015 count is an upper bound); (3) the l3
  ground-reach and teleport scenarios no longer use the feet-anchored 109..115
  numbers; (4) the code tasks below added.
- [x] 3.6 Code — `BuildBehavior.java` (surface anchor): at start, for a
  synthesised mining clear (`collect=drops`, `clear_scope=terrain`, no order
  box) read each of the 256 footprint columns from `feet_y` down to
  `feet_y - CLEAR_MAX_DEPTH_BELOW` for the first `isNaturalTerrain` cell ->
  `S(x, z)`; sweep each column `S(x, z) - depth_below + 1 .. S(x, z) +
  height_up`; no terrain in any column within the cap -> fail the directive naming `no
  terrain within cap`; teleport y stays `extra.feet_y`; order box and plain
  clear took their existing paths.
  Done: `findColumnSurface`, `columnSweep`, `anchorSpans`, `spansToBlueprint`,
  `usesSurfaceAnchor`, `orderBoxSpans`; `orderBox` read from the snap's
  `extra.order_box` marker (`_apply_order_volume` writes it); `start()` builds
  `clearSpans` and the blueprint from the union of the per-column sweeps, or
  refuses with `no terrain within cap`.
- [x] 3.7 Code — `BuildBehavior.java` (terrain_left): after the clear, count the
  natural-terrain blocks left in the mod's own per-column sweeps and put
  `terrain_left` in the directive result.
  Done: `countTerrainLeft` over `clearSpans` (the synthesised per-column sweeps,
  or the order box's own spans) on the clear's completion; a plain clear
  reports none.
- [x] 3.8 Code — `agent/plan_orchestrator.py`: the terrain criterion is
  `terrain_left == 0` from the directive result, never a re-derived box; the
  planner writes no `surface_y`; the per-column criterion clause is replaced by
  the mod-reported count.
  Done: `_derive_build_criteria` emits `terrain_left == 0` for a terrain-scope
  clear; `criteria_eval._strategy_terrain_left` (before `_strategy_result_text`)
  reads the count from the directive result text; a failure token fails first,
  a missing count in a result text is not met; the planner writes no
  `surface_y`.
- [x] 3.9 Tests: per scenario (canopy spawn, stray cell over the ground at
  116 over 113 collecting >= 16 and criterion True after the clear, flat
  ground 109..115, no-terrain refusal, order box kept + feet teleport, planner
  writes no surface height); a Java test for the per-column sweep with
  `isNaturalTerrain` where the test harness allows, otherwise the existing
  gap is stated plainly; mutation-check each new guard.
  Done: Java `BuildBehaviorMiningClearTest` 22/22 (geometry over a predicate
  reader — canopy, flat, stray column, refusal, anchor spans over the
  footprint, order box spans, order_box read) + Python
  `test_clear_area_mining_terrain.py` / `test_clear_area_collect.py` (criterion,
  refusal fails on its refusal, order_box marker, runner-shaped, no surface_y).
  `isNaturalTerrain(BlockState)` itself still has no direct Java test (the
  vanilla tag registry is not on the unit-test classpath — the existing gap;
  the pure geometry is tested over a predicate instead). Mutants: Python 4/4
  bit (old box clause, dropped order_box marker, terrain_left inverted,
  strategy moved after result_text); Java 6/6 bit (findColumnSurface direction,
  columnSweep +1, countTerrainLeft top cell, anchorSpans cap, orderBox=false,
  usesSurfaceAnchor ignores orderBox); every file restored byte-identical.
- [x] 3.10 Affected suites (bounded), then `rig send` the reviewed sha.
  Done: code review PASS on 29a30c7 (row qitem-20261216232748-0dcac68a3ca70821,
  REVIEW-29a30c7.md at 11af21d). At 29a30c7 with PYTHONDONTWRITEBYTECODE=1
  (ulimit -v 4194304; nice -n 19): test_clear_area_mining_terrain,
  test_clear_area_collect, test_clear_area_exec_time, test_clear_volume —
  75 tests OK (0.2s); openspec validate --strict rc=0; HEAD == origin.
  Reviewed sha 29a30c75579dc8ec4c969ad80c17fbfdf2652754 sent to
  minecraft-lead@minecraft with this tick's commit.

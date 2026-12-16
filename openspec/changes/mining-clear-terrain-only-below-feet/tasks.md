## 1. Spec (this change)

- [x] 1.1 State the discriminator: a mining clear is a clear on a plan promoted
  from a clarify reading with `bound_kind` `clear_area` (`plan.meta["promoted_from_clarify"]`
  only, never the order text) — the same reading the collect mark reads.
- [x] 1.2 State the volume change: a `clear_area` clear carries `extra.clear_scope = "terrain"`
  and `extra.depth_below` (clamped to `CLEAR_AREA_MAX_DEPTH = 8`, default
  `CLEAR_AREA_DEFAULT_DEPTH = 3`) — a new key, never `extra.depth`, which stays
  the z-extent — so its volume reaches below the feet cell as well as above.
  One model: origin is the box minimum, the sweep is `height + depth_below`
  layers upward, feet = `origin.y + depth_below`. The teleport y is the feet
  cell (`origin.y + depth_below`), NOT `dy` (which would bury the bot). The
  order-volume snap matches `height + depth_below` and re-derives `depth_below`.
  A plain clear keeps the feet-cell upward-only anchor.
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
- [ ] 1.7 Follow-up (not this change): change the prompt example at
  `agent/l3_planner.py:740` (`"size": 16, "height": 4`) so the model stops copying
  it verbatim and `CLEAR_AREA_DEFAULT_HEIGHT = 3` is exercised.
- [x] 1.8 `openspec validate mining-clear-terrain-only-below-feet --strict`
  passes (rc 0). Archive order: `bounded-interpretation-of-vague-orders` →
  `clear-area-exec-time-rewrite` → `clear-collects-drops-for-mining-order` →
  this change.

## 2. Code (after the spec review PASS)

- [x] 2.1 `agent/plan_orchestrator.py`: extend `_mark_clear_collect` to also set
  `extra.clear_scope = "terrain"` on every `BUILD clear` of a promoted
  `clear_area` plan (both paths); set `extra.depth_below` from the reading
  (clamped, default `CLEAR_AREA_DEFAULT_DEPTH = 3`) on the synthesised clear
  and on a planner's own `BUILD clear` when it names no depth, keeping
  `extra.depth` (z-extent) untouched. The directive origin is the box minimum
  (`y0 = feet.y - depth_below`). Keep both marks through `_repair_directive`
  and `_apply_order_volume`; `_apply_order_volume` matches
  `height + depth_below` and re-derives `depth_below`.
- [x] 2.1b `_rewrite_clear_area`: place the synthesised clear at
  `y0 = feet.y - depth_below` and extend the sweep by `height + depth_below`
  layers so the upward extent is unchanged.
- [x] 2.2 `_derive_build_criteria`: for a `clear_scope = "terrain"` clear the
  criterion is "no natural-terrain block remains in the volume" (a terrain
  check), not an air clause for every cell; a plain clear keeps the whole-volume
  air clauses.
- [x] 2.3 `BuildBehavior.java`: clear mode with `clear_scope = "terrain"` —
  volume is `height + depth_below` layers from the origin upward (feet =
  `origin.y + depth_below`); the loop removes a cell only when
  `BlockState.is(terrain tags / ore family)` or block-id equality for the three
  loose grounds, skips built cells without failing, and completes when no
  terrain remains; `start` teleports the bot clear of the footprint using the
  **feet y** (`origin.y + depth_below`, computed by the mod), NOT `dy` (the
  box bottom, which would bury the bot), with a scenario test; drops as the
  collect requirement says. Plain clear unchanged.
- [x] 2.4 Tests: agent (`test_clear_area_collect.py` + terrain depth/marks
  cases: runner-shaped, synthesised and planner's-own, clamp/default, plain
  clear unchanged, criteria derivation, `depth_below` not the z-extent,
  order-volume snap) and Java (`BuildBehaviorClearCollectTest` or a sibling:
  one-origin volume range, terrain classification, built-block skip, completion
  on terrain, plain clear, teleport lands at feet y not box bottom). Run bounded: Gradle `-Xmx2g`,
  `--max-workers=2`, `nice -n 19`; Python under `(ulimit -v 4194304; nice -n 19
  python3 -m unittest …)`.
- [x] 2.5 Mutants, each run and restored (md5 == HEAD): drop the `clear_scope`
  mark; drop the terrain tag check; drop the below-feet cells; make completion
  key on every cell air; make a plain clear terrain-only; key the mark on the
  order text.
- [x] 2.6 Affected suite run bounded; no image, no jar, no pin, no pods.

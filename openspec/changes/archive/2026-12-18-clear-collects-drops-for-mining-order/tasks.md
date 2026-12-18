## 1. Spec (this change)

- [x] 1.1 State the discriminator: a clear runs on behalf of a mining-type order
  when the plan was promoted from a clarify reading with `bound_kind`
  `clear_area`; the decision reads `plan.meta["promoted_from_clarify"]` only and
  NEVER parses or matches the order text.
- [x] 1.2 State the mark: in `_step`, after the exec-time clear-area rewrite and
  before the directive pipeline, every `BUILD clear` directive on a promoted
  `clear_area` plan carries `extra.collect = "drops"`; a plan not promoted from
  `clear_area` gets no marker. Both clear paths are covered (rewrite-synthesised
  `BUILD clear`, and the planner's own `BUILD clear`).
- [x] 1.3 State the mod behaviour in `bot-behaviors`: a marked clear computes
  drops before `destroyBlock`, delivers each stack with `BotPlayer.deliverTo`,
  counts the delivered amount in `items_collected`; overflow to the vault via
  `BotPlayer.deliver`; `CLEAR_BLOCKS_PER_TICK` unchanged; no world scan beyond
  the blueprint; a no-drop block is cleared without failing; a plain clear
  (no marker) is unchanged.
- [x] 1.4 State that the plain "clear this box" order (task `clear_area`) does
  not collect: it plans directly (no clarify, no promoted reading), so it is
  not marked, and its air-cells grading is unaffected.
- [x] 1.5 Scenarios for the marker (synthesised, planner's own, not promoted,
  decided from reading only, runner-shaped test) and for the mod behaviour
  (delivers and counts, overflow to vault, no-drop block, plain clear, per-tick
  cap).
- [x] 1.6 Note the height-4 cause: `agent/l3_planner.py:740` shows
  `"size": 16, "height": 4` in the `default_reading` example and the model
  copies it verbatim; `CLEAR_AREA_DEFAULT_HEIGHT = 3` was not exercised by o1
  x5.
- [ ] 1.7 Follow-up (not this change; moved to change `prompt-example-defaults`, backlog 2026-12-18): change the prompt example at
  `agent/l3_planner.py:740` to omit an explicit `height` and re-measure o1 x5 on
  the `CLEAR_AREA_DEFAULT_HEIGHT = 3` branch.
- [x] 1.8 `openspec validate clear-collects-drops-for-mining-order --strict`
  passes (rc 0). Archive order: `bounded-interpretation-of-vague-orders`, then
  `clear-area-exec-time-rewrite`, then this change.
  Archived 2026-12-18 after `clear-area-exec-time-rewrite` (the bounded requirement
  had moved into that change's delta).

## 2. Code (after the spec review PASS)

- [x] 2.1 `agent/plan_orchestrator.py`: in `_step`, after
  `_rewrite_clear_area(...)` and before the directive pipeline, when the
  promoted reading's `bound_kind == "clear_area"`, set `extra.collect = "drops"`
  on every directive whose kind is `BUILD` and target is `clear`. Leave every
  other plan unchanged. Keep the mark through `_repair_directive` and
  `_apply_order_volume`.
- [x] 2.2 `BuildBehavior.java`: in the clear branch, when `extra.collect`
  equals `"drops"`, compute `Block.getDrops(state, level, pos, be, player,
  player.getMainHandItem())` (block entity only when the state has one, as
  `MineBehavior.java:500-503` does), deliver each stack with
  `BotPlayer.deliverTo(player, drop)`, increment `items_collected` by the
  delivered count when `delivered > 0`, then `level.destroyBlock(pos, false,
  player)`. Unmarked clears keep today's call exactly.
- [x] 2.3 Tests (`agent/test_clear_area_collect.py`), runner-shaped fixture:
  promote a plan with empty directives and `plan.meta["promoted_from_clarify"]`,
  stub `l3_planner.call_exec`; assert the dispatched `BUILD clear` carries
  `extra.collect = "drops"` for both the synthesised-clear path and the
  planner's-own-clear path; assert no marker on a non-promoted plan or a
  non-`clear_area` reading; assert no code parses `plan.task`.
- [x] 2.4 Mutants, each run and restored (md5 == HEAD): drop the marker in
  `_step`; key the marker on the order text; drop the `collect` check in clear
  mode; count computed drops instead of delivered.
- [x] 2.5 Affected suite run bounded; no image, no jar, no pin, no pods.

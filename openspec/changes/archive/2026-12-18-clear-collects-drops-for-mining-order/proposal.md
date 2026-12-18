# A clear done for a mining order gives the bot the block drops

## Why

The `o1` order ("mine all of the blocks on our current island") runs 0 of 5 on
`eval-c7ae4c7` (image `eb661f04`). The five logs are
`/tmp/eval-trial-logs/o1o{1..5}-o1/agent.log` and `report.json`; the row is
`qitem-20261216111410-0f35da9d`.

The clear-area change (`clear-area-exec-time-rewrite`, image `eb661f04`) did its
job: all five trials clarified, the reading was promoted, and a clear was
dispatched (2/5 synthesised by the exec-time rewrite, 3/5 the planner's own
`BUILD clear`). Every clear worked on the server — 211 / 727 / 117 / 241 / 727
blocks removed, air criteria True. Every trial still failed the same way:
`mined items rose by 0 (need >= 16)`.

The cause is that clear mode deletes the blocks and delivers nothing. In
`BuildBehavior.java:169` the clear loop calls `level.destroyBlock(pos, false)`
and never touches the drops, while `MineBehavior.java:503-511` computes
`Block.getDrops(...)`, delivers each stack with `BotPlayer.deliverTo(player,
drop)` and increments `items_collected`. The `o1` grading (kept as it is) reads
the bot's inventory delta; a clear adds nothing to the inventory, so an order
to **mine** earns nothing (o1o4's end inventory is `{minecraft:grass_block: 64}`
only because `_provision_materials` supplied the planner's own holdings
criterion, not because of the clear). The only passes (`r20`, 2/5) came from
the planner emitting `MINE` directives instead of a clear.

## What Changes

- **A clear for a mining-type order delivers each removed block's drops.**
  A clear runs *on behalf of a mining-type order* when the plan was promoted
  from a `clear_area` clarify reading (`plan.meta["promoted_from_clarify"]`,
  `bound_kind == "clear_area"`), which is the signal the v1 planner produces for
  an ambiguous mining order. The orchestrator marks every `BUILD clear`
  directive on such a plan at exec time, in `_step` (after the exec call and the
  clear-area rewrite, before the directive pipeline): `extra.collect = "drops"`.
  A plan not promoted from a `clear_area` reading gets no marker.
- **The mod clears with drops when marked.** In clear mode, when the directive's
  `extra.collect` is `"drops"`, before `destroyBlock` the behaviour computes the
  drops (`Block.getDrops(state, level, pos, blockEntity, player,
  mainHandItem)`), delivers each stack with `BotPlayer.deliverTo` and adds the
  delivered count to `items_collected`; overflow goes where `BotPlayer.deliver`
  sends it (carried inventory first, then the vault — never dropped on the
  ground). The clear loop keeps its `CLEAR_BLOCKS_PER_TICK = 16` cap and reads
  no world beyond the blueprint's cells — the same cells it already visits for
  the `destroyBlock` call. A clear with no `collect` marker keeps today's
  behaviour exactly: no drops (`Visible, Verifiable Construction`'s "no item
  drops" stays true for the building pocket).
- **A plain "clear this box" order (task `clear_area`) does not collect.** The
  `clear_area` task plans directly — no clarify, no promoted reading — so its
  clear carries no marker. Its grading (all cells of the box air) is unaffected
  either way, because the drops never change what the volume contains.
- **The `height: 4` in both synths is the prompt example, not the default.**
  `agent/l3_planner.py:740` shows `"size": 16, "height": 4` in the
  `default_reading` schema example; the model copied it verbatim. The default
  `CLEAR_AREA_DEFAULT_HEIGHT = 3` (height absent/unreadable/non-positive/1) is
  honoured by the code but was not exercised by o1 x5. This change does not
  change the prompt (a prompt edit needs its own measurement); it is listed as a
  follow-up in `tasks.md`.

## Impact

- Affected capabilities: `l3-spec-driven-planning` (the marker rule in `_step`)
  and `bot-behaviors` (the mod's drop delivery in clear mode). Both are ADDED
  requirements; the clear-area requirement text is not reopened.
- Affected code: `agent/plan_orchestrator.py` (marking `BUILD clear` on a
  promoted `clear_area` plan in `_step`) and
  `src/main/java/com/sigmastrain/aiplayermod/brain/behavior/BuildBehavior.java`
  (the drop delivery in the clear branch).
- Tests: `agent/test_clear_area_collect.py` (runner-shaped fixture: the plan is
  promoted with no directives, `_step` driven with `call_exec` stubbed — the
  marker is asserted on the dispatched directive); the Java side is covered by
  the change's unit scenario (no mod-side unit harness exists for this
  behaviour; the build is unchanged). No image, jar or pin builds, no pods.
- Follow-up (not in this change): change the prompt example at
  `agent/l3_planner.py:740` to omit an explicit `height` so a reading without a
  depth reaches the `CLEAR_AREA_DEFAULT_HEIGHT = 3` branch, and re-measure with
  o1 x5.

# Delta for l3-spec-driven-planning

## ADDED Requirements

### Requirement: A clear for a promoted clear_area reading is marked to collect its drops

When a plan was promoted from a clarify reading whose `bound_kind` is
`clear_area`, the plan's clear is being done on behalf of a mining-type order:
the player asked for blocks to be taken out, so the drops of those blocks are
the point of the order. The bot SHALL therefore mark every `BUILD clear`
directive it dispatches for that plan so the clear delivers the removed blocks'
drops.

The marking happens at exec time, in `_step`, on the directive list the exec
call produced: after `_rewrite_clear_area` has run (so a synthesised clear is
marked too) and before the directive pipeline (`_repair_directive`,
`_provision_materials`, `_apply_order_volume`) — the same place the clear-area
reading is read from (`plan.meta["promoted_from_clarify"]`, `:504`). The
directive carries `extra.collect = "drops"`; the mod's directive `extra` is
`Map<String, String>`, so the value is a string.

- The discriminator is the promoted reading, never the order text. A clear on a
  plan with no promoted reading, or whose reading's `bound_kind` is not
  `clear_area` (`build_here`, `gather`, `go_to`, `other`), MUST NOT be marked,
  and keeps today's behaviour (no drops). The agent MUST NOT parse, match, or
  regex `plan.task` (or any prose) to decide whether an order is a mining order.
- Consequence, stated plainly: a mining-type order that plans directly, without
  a clarify, has no promoted reading and its clear is not marked. Today that is
  consistent — a clear in the run that raised the defect came either from the
  clear-area synthesis or from a plan promoted from a `clear_area` reading — and
  a later direct-plan mining path would have to carry its own mark.
- Both clear paths are marked: a `BUILD clear` the exec-time rewrite synthesised
  from a `MINE`/`DIG`/`EXCAVATE` directive, and a `BUILD clear` the planner
  emitted itself on the promoted plan.
- The mark survives the directive pipeline: `_repair_directive` and
  `_apply_order_volume` MUST NOT drop `extra.collect` from the directive.
- A plain "clear this box" order that plans directly (no clarify, no promoted
  reading — the `clear_area` task shape) MUST NOT be marked. Its grading (all
  cells of the box air) is unaffected either way: drops do not change what the
  volume contains.
- What the mark means in the mod — computing each removed block's drops,
  delivering them with `BotPlayer.deliverTo`, counting them in
  `items_collected`, and where the overflow goes — is stated in the
  `bot-behaviors` delta of this change.

#### Scenario: A synthesised clear on a promoted clear_area plan is marked
- GIVEN a plan promoted from a clarify reading with `bound_kind` `clear_area`
- AND the exec call returns a `MINE` directive that the exec-time rewrite
  synthesises into a `BUILD clear`
- WHEN `_step` dispatches the directive
- THEN the dispatched `BUILD clear` carries `extra.collect = "drops"`
- AND the plan's clear delivers drops (bot-behaviors delta)

#### Scenario: The planner's own clear on a promoted clear_area plan is marked
- GIVEN a plan promoted from a clarify reading with `bound_kind` `clear_area`
- AND the exec call returns a `BUILD clear` directive itself (no `MINE` to
  rewrite)
- WHEN `_step` dispatches the directive
- THEN the dispatched `BUILD clear` carries `extra.collect = "drops"`

#### Scenario: A clear on a plan not promoted from clear_area is not marked
- GIVEN a plan with no promoted reading, or a promoted reading whose
  `bound_kind` is `build_here`, `gather`, `go_to`, or `other`
- AND the subtask's directives contain a `BUILD clear`
- WHEN `_step` dispatches the directive
- THEN the dispatched `BUILD clear` carries no `collect` marker
- AND the clear keeps today's behaviour (no drops)

#### Scenario: The mark is decided from the reading, never the order text
- GIVEN a plan promoted from a `clear_area` reading whose `plan.task` is any
  wording
- WHEN the marker is applied
- THEN the decision reads only `plan.meta["promoted_from_clarify"]`
- AND no code path in the agent parses or matches `plan.task` to find a mining
  order

#### Scenario: The marker test starts the way real runs do
- GIVEN a plan promoted through the promotion seam: its subtasks carry no
  directives yet, and the reading is stored on `plan.meta["promoted_from_clarify"]`
- AND `l3_planner.call_exec` is stubbed to return the planner's output shape
  (`[MINE …]` for one case, `[BUILD clear …]` for another)
- WHEN `_step` runs that subtask
- THEN the dispatched directive is a `BUILD clear` carrying `extra.collect = "drops"`
- AND at promotion time the subtasks carried no directive and no marker was
  applied there; the marker was applied in `_step` over the directive the exec
  call returned

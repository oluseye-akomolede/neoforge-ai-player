## 1. Spec (this change)

- [x] 1.1 Restate the pending "Clarify or Refuse Instead of Inventing"
  requirement as a MODIFIED delta with the exec-time rewrite: "the rewrite is
  applied where the supplied directives exist", the `_promote_default_reading`
  paragraph replaced, and the order-volume precedence sentence corrected to the
  call order it describes.
- [x] 1.2 State the default upward height: `DEFAULT_HEIGHT = 3` when the
  reading names an area and its `height` is absent, unreadable, non-positive or
  1; an explicit height of 2 or more is honoured unchanged; anchor at the feet
  cell and the `size <= 16` / `height <= 8` caps are unchanged. Scenarios:
  missing height → 3, `height: 1` → 3, `height: 4` → 4.
- [x] 1.3 Add the runner-shaped fixture requirement (empty directives at
  promotion, directives produced by exec) with its scenario: a planner that
  emits `MINE` on the plan the runner makes → the dispatched directive is the
  synthesised `BUILD clear` whose box starts at the feet cell.
- [x] 1.4 Update the scenario that pinned the promotion-time ordering: the
  rewrite does not happen at promotion; the dispatched directive is the one the
  planner emitted, materialised to a `RUNNER` execution.
- [x] 1.5 Record the archive order: `bounded-interpretation-of-vague-orders`
  archives before this change. `openspec validate --strict` passes (rc 0).
  (2026-12-18: the requirement moved out of `bounded-interpretation-of-vague-orders`
  into this change's delta and archived with this change.)

## 2. Code (after the spec review PASS)

- [x] 2.1 Move the clear-area rewrite to exec time. In `_step`, call
  `_rewrite_clear_area(directives, plan.bot, reading)` right after
  `l3_planner.call_exec` yields `directives`, before `_repair_directive`, reading
  `plan.meta.get("promoted_from_clarify")`. Remove the call from
  `_promote_default_reading`. The list-level helper is named
  `_rewrite_clear_area` (returns the new list + count); `_apply_clear_area(plan,
  bot_name, reading)` is kept as the plan-level wrapper for callers/tests that
  hold a plan. The order stays the same, the rewritten directive keeps its
  position. The log lines stay as they are: the synthesis line on success, the
  "not a clear_area" and "position unreadable" lines as today, and the "had no
  MINE/DIG/EXCAVATE directive to rewrite" line when no directive was rewritten.
- [x] 2.2 Default height: add `CLEAR_AREA_DEFAULT_HEIGHT = 3` next to
  `CLEAR_AREA_MAX_SIZE` / `CLEAR_AREA_MAX_HEIGHT`. The extent rule for `height`:
  a readable positive height of 2 or more is clamped to `CLEAR_AREA_MAX_HEIGHT`
  and honoured; a missing, unreadable, non-positive, or 1 height is
  `CLEAR_AREA_DEFAULT_HEIGHT`. `size` keeps today's rule (missing, unreadable or
  non-positive → no synthesis).
- [x] 2.3 Tests (the new exec-time/runner-shaped scenarios are in
  `agent/test_clear_area_exec_time.py`; `agent/test_promote_default_reading.py`
  keeps the promotion-level scenarios, now calling the list helper):
  - the existing `ClearSynthesisTest` fixtures keep their directive shapes
    (they now call `_apply_clear_area` with a directive list) and cover the
    scenarios: labelled dig → clear, half coordinate carrying → unchanged,
    `size` above 16 → 16, `height` above 8 → 8, height 1 → 3, height missing →
    3, height 4 → 4, reading with bound_kind other → unchanged, unreadable
    position → unchanged, two dig directives → two rewrites;
  - the runner-shaped fixture: a plan promoted with empty directives, `_step`
    driven with `call_exec` stubbed to return `[MINE …]` on the plan the runner
    makes, the dispatched directive is the synthesised BUILD clear whose box
    starts at the feet cell and whose `extra.height` is the default;
  - the real seam: promotion stores the reading on the plan
    (`plan.meta["promoted_from_clarify"]`) and leaves `directives` empty; `_step`
    uses that reading.
- [x] 2.4 Mutants, each run and restored (md5 == HEAD):
  - M1 restore the promotion-time call (or drop the exec-time call): the
    runner-shaped fixture must go red;
  - M2 use the reading's height even when it is 0; the height-0/missing
    scenario must go red;
  - M3 drop the height-1 → default rule: the `height: 1` scenario must go red;
  - M4 anchor at the block below the feet: the box scenario must go red.
- [x] 2.5 Run the affected tests only, bounded (`nice -n 19`, `ulimit -v
  4194304`), and `openspec validate --strict`.
- [x] 2.6 Reviewer code review against this spec; hand back the reviewed sha. — PASS on b846d2a (review 09b3bd).

## 3. Not in this change

- No trial, no pods, no image build, no pin or bucket change, no mod/jar change.
- The standalone `BUILD clear` the planner itself emits with `height: 1` (r20
  o1/o4) is not rewritten by this change; only a clear-area reading's synthesis
  and the reading's height are.

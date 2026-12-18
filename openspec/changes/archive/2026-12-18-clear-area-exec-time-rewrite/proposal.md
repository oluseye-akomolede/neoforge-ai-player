# Make the clear-area synthesis reach the dig, and give a depthless patch a depth

## Why

The `o1` clear-area order passes 2 of 5 on `eval-51bf46b` (image `86683bdf`),
and neither fix from the standing area reading has acted on a real run. The
defect write-up is row `qitem-20261211194250-05f6f34a6d92ad46`; the evidence is
the five r20 logs `/tmp/eval-trial-logs/r19o{1..5}-o1/agent.log` and
`/tmp/r20-report.txt`.

**Defect 1 — the rewrite is structurally dead.** `_apply_clear_area` is called
from `_promote_default_reading` (`agent/plan_orchestrator.py:1586`), while the
plan is still being made. It rewrites `st.directives` for each subtask
(`:1671-1696`), but on a freshly planned plan `directives` is empty: the exec
call that fills it (`l3_planner.call_exec`, `:1036`) only runs later, inside
`_step`, and `subtask.directives = list(directives)` is assigned at `:1123`.
So the rewrite always sees empty lists. All five r20 logs say so:

    [aibot.orchestrator] [Evaluator] clear_area reading (raw bound_kind='clear_area') had no MINE/DIG/EXCAVATE directive to rewrite; nothing synthesised

(`r19o1:95`, `r19o2:92`, `r19o3:100`, `r19o4:97`, `r19o5:101`). The line comes
after the usable-extent and readable-position checks, so in r20 the reading did
carry a usable `size` and `height`. Unit tests missed this because every
`ClearSynthesisTest` fixture builds a plan whose `directives` are already
populated (`agent/test_promote_default_reading.py:494-510`) — a shape the real
runner never has at that moment.

**Defect 2 — no depth, or a one-layer depth, clears air only.** In r20 the
reading's `bound` is a two-dimensional phrase ("a 16x16 block patch") that names
no depth, and where the planner emitted the clear itself it wrote `height 1`:

    r19o1:113  Directive sent: BUILD {'target': 'clear', 'x': 0, 'y': 118, 'z': 0, 'extra': {'size': 16, 'height': 1}}
    r19o4:109  Directive sent: BUILD {'target': 'clear', 'x': 0, 'y': 118, 'z': 0, 'extra': {'size': 16, 'height': 1}}

One layer anchored at the bot's feet cell clears only the air the bot is
standing in. The spec fixed the anchor (feet cell, upward only) and the caps
(`size <= 16`, `height <= 8`), and left the depth unstated: today a reading with
no usable `height` means no synthesis at all (`:1659-1662`). Both defects are
fixed in one change. The anchor and cap rules are not reopened.

## What Changes

- **The clear-area rewrite moves to exec time.** It runs in `_step`, on the
  directive list `l3_planner.call_exec` has just produced, first in the
  directive pipeline (before `_repair_directive`), from the reading promotion
  stored on the plan (`plan.meta["promoted_from_clarify"]`, `:504`). The
  rewrite's semantics (which directives it replaces, the box it builds, the log
  lines) are unchanged. `_promote_default_reading` no longer calls it.
- **A depthless `clear_area` reading gets a default upward height**,
  `CLEAR_AREA_DEFAULT_HEIGHT = 3`: when the reading names an area (usable
  `size`) and its `height` is absent, unreadable, non-positive, or 1, the
  synthesised clear uses the default instead. An explicit `height` of 2 or more
  is honoured unchanged. The caps and the feet-cell upward anchor are unchanged.
- **The order-volume precedence sentence is corrected** to match the call order
  it now describes: the rewrite runs before `_apply_order_volume` in `_step`,
  so a synthesised box whose size and height match the order-named volume is
  snapped to the order's coordinates, and the order's coordinates win.
- **The runner-shaped fixture is required.** At least one test promotes through
  the real seam, asserts the plan's directives are empty at promotion, then
  drives `_step` with `call_exec` stubbed to the planner's output shape, and
  asserts the dispatched directive is the synthesised clear. A mutant that puts
  the rewrite back at promotion time reddens it.

## Impact

- Affected spec: `l3-spec-driven-planning` — MODIFIED "Clarify or Refuse Instead
  of Inventing" (the delta in this change is a MODIFIED delta against the
  pending requirement text in `bounded-interpretation-of-vague-orders`, whose
  change directory is in the tree; the live requirement in
  `openspec/specs/l3-spec-driven-planning/spec.md` is what that pending change
  modifies and does not yet carry the clear-area sections).
- Archive order: `bounded-interpretation-of-vague-orders` archives before this
  change.
- Affected code: `agent/plan_orchestrator.py` only (`_step`,
  `_promote_default_reading`, `_apply_clear_area`, the new default-height
  constant).
- Tests: `agent/test_promote_default_reading.py` (the rewrite's tests move to
  exec time; the runner-shaped fixture is added there) and the affected suite
  run bounded; no Java, no mod change, no image, no pin or bucket change, no
  pods.

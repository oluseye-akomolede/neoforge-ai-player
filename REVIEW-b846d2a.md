# REVIEW b846d2a — clear-area exec-time rewrite (code)

**Verdict: PASS.**

Rev: `b846d2a` on `minecraft-wt-deepseek`, base `352347c` (spec PASS at `3baec25`).
Scope: `git diff --stat 352347c..b846d2a` = `agent/plan_orchestrator.py` (+144/-56 net),
`agent/test_clear_area_exec_time.py` (new, 264), `agent/test_promote_default_reading.py` (15),
`openspec/changes/clear-area-exec-time-rewrite/tasks.md` (27). No spec change (spec at
`352347c` already PASSed). No trial, jar, image or pod.

## Verified at the rev's bytes

- **Rewrite moved to exec time, in the right place.** `_step` (`agent/plan_orchestrator.py:1061-1064`)
  reads `plan.meta.get("promoted_from_clarify")` and calls `_rewrite_clear_area(directives,
  plan.bot, reading)` on the list `l3_planner.call_exec` just produced, BEFORE
  `_repair_directive` (`:1070-1071`) and `_apply_order_volume` (`:1078`). The promotion-time call is
  gone from `_promote_default_reading` (`:1593-1598`), which now only comments why.
  `plan.meta["promoted_from_clarify"]` is written at `:504` and round-trips through `plan_store`
  (`plan_schema.py`), so a reloaded plan still fires.
- **Height rule.** `CLEAR_AREA_DEFAULT_HEIGHT = 3` (`:1609`), `CLEAR_AREA_MAX_HEIGHT = 8`
  (`:1604`); `_clear_area_extents` (`:1655`, clamp at `:1680-1683`) clamps `height` to the cap;
  absent / 0 / negative / non-int / 1 → default 3; 2+ honoured and clamped. `size` rule
  unchanged (non-positive/unreadable → no synthesis). Matches spec `352347c` lines 296-308.
- **Anchor.** `_rewrite_clear_area` (`:1686`) anchors at `_bot_feet_cell(bot_name)` (`:1614`,
  read at `:1700`) read now (`:1700-1703`), `x0, y0, z0 = fx - size//2, fy, fz - size//2`
  (`:1706`), upward only; the block below is never in the box. Unreadable position logs and
  returns the list unchanged (`:1702-1705`). Matches the clear grader's `range(y, y+height)`
  (`:2186`).
- **Today's path unchanged.** A non-`clear_area` reading, a missing reading, and an unpromoted
  plan all leave the MINE as dispatched (tests `:137-172`).
- **`_apply_clear_area(plan,...)` wrapper** (`:1742-1757`) kept, no production caller left
  (`grep _apply_clear_area agent/*.py` → def only).
- **Mutants, run by me at `b846d2a`** (file backed up, md5 `a62558d54c989be5e08a57c2431da0c7`
  == HEAD after each restore):
  - M1 drop the `_step` call → `test_clear_area_exec_time`: 7 failures + 3 errors (10 red).
  - M2 height 0 used as given → 57 tests: 4 failures (`0 != 3`).
  - M3 drop the height==1 → default rule → 1 failure.
  - M4 anchor at `fy - 1` (block below feet) → 4 failures.
  - M5 move the rewrite after `_apply_order_volume` → exactly 1 failure,
    `test_the_order_named_volume_wins_through_step_not_only_helper`.
- **Suites at the rev** (`python3 -m unittest`): `test_clear_area_exec_time` +
  `test_promote_default_reading` 57 OK; every module importing `plan_orchestrator`:
  `test_agent_script_branch` 170 OK, `test_clear_volume` OK, `test_container_store_coords`
  13 OK, `test_gather_not_channel` OK, `test_l3_script_path` 120 OK,
  `test_script_planner_parity` 5 OK, `test_stall_fixes` OK, `test_store_in_chest_followups` OK,
  `test_worked_area_memory` 39 OK; `test_dispatch_must_start.py` as its own script: ALL PASS.
- **`openspec validate clear-area-exec-time-rewrite --strict`** valid rc=0 (also parent).
- **Pre-existing, not this rev:** `test_script_prompt_kinds` fails 1/20 (`CONTAINER_PLACE`
  unguarded-coords check); it fails identically at the parent `352347c` and the test file is
  untouched by this rev (last change `7e72410`).

## Non-blocking notes

- `_step` comments and the `_apply_clear_area` wrapper docstring are accurate; the wrapper is
  now test-only — fine, as tasks.md 2.1/2.3 record.
- `_clear_area_extents` logs the "not a clear_area" / "no usable extent" lines once per
  `_step` attempt (was once per promotion); the spec requires the line, not a count.
- The runner-shaped fixture stubs `_bot_feet_cell` and `l3_planner.call_exec`; the real
  `_bot_feet_cell` (`api.status` position parse) is exercised in `test_promote_default_reading`
  only via its old fixtures. Not a gap in this change's scenarios.

## Not established

No trial, pod, jar or image on `b846d2a`; the clear-area rewrite is unproven end-to-end
on a real bot. Archive `bounded-interpretation-of-vague-orders` before this change (validate
INFO unchanged).

# REVIEW 8883acd — clear-collects-drops-for-mining-order (code)

**Verdict: PASS**

Row: `qitem-20261216114045-a1f69d3cded58c78`.
Scope: code rev on spec rev `917934f` (spec PASS at `474554d`). Worktree `/tmp/rev-8883acd` at
`8883acd`. Diff vs parent: 5 files, +469 / -6 — `agent/plan_orchestrator.py`, `agent/test_clear_area_collect.py`,
`openspec/changes/clear-collects-drops-for-mining-order/tasks.md`, `BuildBehavior.java`,
`BuildBehaviorClearCollectTest.java`.

## Validation

- `openspec validate clear-collects-drops-for-mining-order --strict` → rc=0 in `/tmp/rev-8883acd`.
- Agent tests (unittest modules, run directly, unpiped): `test_clear_area_collect.py` 9 OK,
  `test_clear_area_exec_time.py` 17 OK, `test_promote_default_reading.py` 40 OK,
  `test_clear_volume.py` 18 OK — 84 tests, all OK, rc=0.
- Java: `./gradlew test --tests ...BuildBehaviorClearCollectTest --rerun-tasks` (GRADLE_OPTS=-Xmx2g,
  --max-workers=2, nice -n 19) → BUILD SUCCESSFUL, 6/6, 0 failures (not from cache: `:test` executed).

## Mutants (all applied, observed red, file restored to the original md5, tree clean)

Python (`agent/plan_orchestrator.py`, `test_clear_area_collect.py`):
- M1 no-op the marker (return directives) → rc=1.
- M2 drop the `bound_kind == "clear_area"` discriminator → rc=1.
- M3 drop the `kind == BUILD` filter → rc=1.
- M4 drop the `target == clear` filter → rc=1.

Java (`BuildBehavior.java`, `BuildBehaviorClearCollectTest`):
- J1 `collectDrops = false` → 1 failure: `a_marked_clear_sets_collect_mode`.
- J2 count the computed drop count instead of the delivered amount → 1 failure:
  `deliverDrops_counts_only_what_was_delivered`.

## What I checked at the rev

### Agent side (`agent/plan_orchestrator.py`)

- `_mark_clear_collect(directives, bot_name, reading)` at `:1750`. Discriminator is
  `reading.get("bound_kind")` only — no read of `plan.task` anywhere in the new code. The
  `bound_kind` comparison is `.strip().lower()`, a slightly looser form than
  `_clear_area_extents`'s exact `!= "clear_area"` (see non-blocking note).
- Called in `_step` at `:1069` right after the `_rewrite_clear_area(...)` call at `:1063-1064`,
  and re-asserted at `:1088` after `_apply_order_volume`. Both call sites sit in the same `_step`
  function as the rewrite. The re-assert is idempotent; `_repair_directive` and
  `_apply_order_volume` copy `extra` via `dict(extra)` so they preserve `collect`; the re-assert
  is a belt-and-braces guarantee, not a defect.
- The synthesised clear from `_rewrite_clear_area` (`:1703-1748`) is `kind: BUILD, target: "clear"`
  with the reading's `size`/`height`, so `_mark_clear_collect` picks it up. The planner's own
  `BUILD clear` is picked up by the same filter.
- `extra.collect = "drops"` is a string, matching the mod's `Map<String,String>`.

### Mod side (`BuildBehavior.java`)

- `collectDrops` field set in `start()`: `clearMode && "drops".equals(directive.getExtra().get("collect"))`.
  `Directive.getExtra()` returns the builder's always-non-null `LinkedHashMap` (`Directive.java:46`),
  so no NPE on a directive with no extra.
- Clear loop at `:199-219`: on `collectDrops`, the order matches the spec and `MineBehavior.java:497-525`:
  `Block.getDrops(st, level, pos, be, player, player.getMainHandItem())` before the break,
  `deliverDrops` (bot-vault overflow via `BotPlayer.deliverTo` → `deliver`), then
  `level.destroyBlock(pos, false, player)`. Unmarked clears keep `level.destroyBlock(pos, false)`.
- `deliverDrops` (`:143-155`) counts only `delivered > 0` in `items_collected`; a non-delivered
  stack is skipped and the clear does not fail (unlike MineBehavior's `EMPTY_BREAKS_BEFORE_FAIL`).
  Matches the bot-behaviours delta's "clear's goal is air, not items".
- `CLEAR_BLOCKS_PER_TICK` is untouched; the drop work rides the existing loop iteration.

### Spec coverage

- `l3-spec-driven-planning` scenarios: synthesised clear marked (test), planner's own clear marked
  (test), non-promoted / non-clear_area not marked (test), discriminator from the reading only
  (test), runner-shaped promotion seam (test). All asserted by `test_clear_area_collect.py`.
- `bot-behaviors` scenarios: marked clear delivers and counts (deliverDrops test), vault overflow
  (covered by the `deliverTo`/`deliver` path being the same one MineBehavior uses; not directly
  unit-tested here — builder notes the same), no-drop block cleared without failing (test),
  plain clear unchanged (test), per-tick cap unchanged (code unchanged).

## Non-blocking notes

1. `_mark_clear_collect` compares `bound_kind` with `.strip().lower()`, while `_clear_area_extents`
   uses exact equality. In practice the planner normalises the reading before it reaches here
   (`raw_bound_kind` carries the raw string), so both see the same canonical value. Not a defect;
   worth aligning the two if they ever diverge.
2. Java test coverage is by reflection on `collectDrops` + a direct `deliverDrops` call; the
   `tick()` clear-loop integration (drops before destroy, `deliverTo`, `destroyBlock(player)`) has
   no unit test — the builder states this explicitly (needs a `ServerLevel`). The Java mutant J1
   confirms the flag parsing is pinned; the loop body itself is code-read, not executed.

## Not established

- No trial on `8883acd`; no image built. The mod-side behaviour has never run on a server.
- Full suite not run (affected agent modules and the one Java test class only).

# REVIEW — mining-clear-terrain-only-below-feet, code at 57c5bb7 (on spec 5b67146)

**Verdict: CHANGES NEEDED** — one blocker.

Row: `qitem-20261216130517-881150cf696dc606`.
Rev chain on `minecraft-wt-deepseek`: `f1edfa9` (row's original code rev) → `2d09817` / `68c0653` / `5b67146` (spec) → **`57c5bb7`** (code, HEAD). Reviewed in a detached worktree at `57c5bb7` (`/tmp/rev-f1edfa9`).

## What I verified

- `openspec validate mining-clear-terrain-only-below-feet --strict` at `57c5bb7` → rc=0, "valid".
- Python affected modules, `python3 -m unittest test_clear_area_mining_terrain test_clear_volume test_clear_area_exec_time test_clear_area_collect test_promote_default_reading` → **104 OK** rc=0.
- Java `BuildBehaviorMiningClearTest` at `57c5bb7` (`--rerun-tasks`, heap/workers capped) → JUnit XML `tests="10" skipped="0" failures="0" errors="0"` (fresh 13:20 write).
- Code implements the amended one-model text:
  - `_rewrite_clear_area` (`agent/plan_orchestrator.py:1742-1759`): `box_height = height + depth_below`, `extra.height = box_height`, `extra.feet_y = fy`; origin `y0 = fy - depth_below`; `extra.depth` untouched (z-extent).
  - `_apply_order_volume` (`:2253-2277`): "order's box wins as-is" — `extra.height = order_volume.height`, re-derives `extra.depth_below = clamp(feet_y - order_y0, 0, 8)` as a hint only, `extra.feet_y` carried; the old `height = order - depth_below` reduction is gone.
  - `_derive_build_criteria` (`:2319-2320`): terrain clause spans `y .. y + height - 1` (no `+ depth_below` double-count).
  - `BuildBehavior.java:129-136`: `clearTeleportY(originY, feetY) = feetY != null ? feetY : originY`; `:205-213`: teleport to `(dx-2, feet_y, dz-2)` — outside the box on both clamp edges, not `origin.y + depthBelow`.
  - `clearVolumeHeight` (`:140-147`): plain clear path = `clamp(height,3,24,12)`; mining clear = `min(max(height,0), 24 + 8)`.

## BLOCKER — a snapped mining clear with `depth_below == 0` is swept with the plain-clear floor, not as-is

The spec now says (`l3-spec-driven-planning/spec.md:165-174`): *"The order's box wins as-is … The swept box is then exactly the order's `y0 .. y1` — the order's own `height`, never reduced and never extended, whatever the clamp did."* And (`bot-behaviors/spec.md:13-15`): the sweep is the directive's own `extra.height` layers *"for a plain clear and a mining clear alike"*.

But `BuildBehavior.clearVolumeHeight(height, depthBelow)` branches on `depthBelow <= 0` to select the **plain-clear** clamp:

```java
if (depthBelow <= 0) return clamp(height, 3, 24, 12);
return Math.min(Math.max(height, 0), 24 + CLEAR_MAX_DEPTH_BELOW);
```

The snap sets `depth_below = clamp(feet_y - order_y0, 0, 8)` = **0** whenever the order box starts at or above the feet (`_apply_order_volume` lines `:2267-2269`; pinned by `agent/test_clear_area_mining_terrain.py:281-295`, "the box is above the feet" → `depth_below == 0`, `height == 6`). So a mining clear whose order box is at/above the feet and only **1 or 2 layers tall** reaches the plain-clear branch and is lifted to the floor of 3:

- I drove the real `_apply_order_volume` on a snapped mining clear (box 116..117, `height` 2, `feet_y` 64, `clear_scope=terrain`, `collect=drops`): output `extra.depth_below == 0`, `extra.height == 2`, origin `y = 116`.
- The mod then calls `clearVolumeHeight(2, 0)` → `clamp(2, 3, 24, 12)` = **3** layers, sweeping 116..118 instead of the order's 116..117.
- The existing spec example (116..121, height 6) passes only by coincidence: `clamp(6,3,24,12) = 6`.

The Java test pins the mining sweep only for non-zero depth_below: `BuildBehaviorMiningClearTest.java:197-199` asserts `clearVolumeHeight(2, 1) == 2` and `clearVolumeHeight(1, 5) == 1`; the `depth_below == 0` row is only asserted for the plain clear (`:202-203`). The "as-is" cases in the Python tests only check `extra.height` before the mod sees it. So the "never extended, whatever the clamp did" promise is unpinned on the zero-depth edge and false in code for heights 1-2.

A mining clear is identifiable by `clear_scope == "terrain"` (already read into `terrainOnly` at `BuildBehavior.java:177-179`) — the sweep branch should key on that, not on `depthBelow` being positive. Minimal fix: pass `terrainOnly` (or `extra.clear_scope`) into `clearVolumeHeight` and keep the as-is formula for any mining clear with `depth_below == 0`; plain clears (no `clear_scope`) keep the floor of 3. Add the 2-layer above-the-feet snap test (Python: `extra.height == 2, depth_below == 0`, and Java: `clearVolumeHeight(2, 0)` or the same via the terrain flag → 2).

## Non-blocking

- Nothing else against the amended clauses: `extra.depth` (z-extent) untouched; `extra.feet_y` carried through both synthesis and snap; the terrain criteria box is `y..y+height-1`; teleport lands at `feet_y` outside the volume on both clamp edges (40..55 cap with feet 64 → 64; 116..121 above the feet → 64).
- `isNaturalTerrain` still has no Java unit test (needs the MC registry not on the JUnit classpath, per the row body's "known gap") — unchanged from the earlier rev.

## Tree

- Reviewed at `57c5bb7` in `/tmp/rev-f1edfa9` (removed after review).
- Review branch: `reviewer-bot-task-evals-11-30`, push follows.

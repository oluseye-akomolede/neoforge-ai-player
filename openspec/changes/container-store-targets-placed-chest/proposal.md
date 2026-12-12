# CONTAINER_STORE stores into the chest the plan targeted, not the nearest one

## Why

`store_in_chest` fails 5/5, and the r5 logs show two distinct ways it loses the
items. This change fixes the first; the second is a mod change proposed after.

**The defect this change fixes.** In r5q4 the plan placed a chest at (0,118,0),
then ran a `CONTAINER_STORE`. The store carried no coordinates — its documented
shape in `l3_planner.py:1109` has only `target` and `count` — so the planner has
no way to name the chest it just placed. In the behaviour, that absence decides
the target:

- `ContainerStoreBehavior` (`ContainerStoreBehavior.java:88`) takes the
  coordinates branch only when `directive.hasLocation()` is true. It reads those
  coordinates, checks `isStorageBlock`, registers or reuses the container there,
  and paths to it.
- Otherwise it falls to `ContainerRegistry.get().getByDimension(dimension)`
  (`:100`) and enters `FIND_CONTAINER`, which deposits into whatever registered
  container it finds first.

So in r5q4 the bot stored 16 cobblestone (`items_stored: 16` in the agent log)
into a container that was not the chest the plan placed at (0,118,0). The eval
then read (0,118,0) — correctly, through the same reader every task uses — and
found it empty. The eval was right and the bot was wrong: the items were in some
other barrel. The bot reported success for a task it did not do.

This is a product defect, not an eval artefact. A player who asks a bot to put
the cobblestone in the chest it just placed gets a bot that reports success and
has put them somewhere else.

**The second defect, now IN this change.** In the other four r5 trials the plan
reported `containers_placed: 1` while the block at the target was still air: the
bot placed a chest without standing where the plan named it. This change first
scoped it out as a mod-side fix. The r3a x5 (2026-12-12, `eval-bf892e8`) showed
it is the reason `store_in_chest` still fails after the store half landed, and it
is in scope now.

`ContainerPlaceBehavior.start()` (`:44-49`) derives its placement position from
the bot's own body — `player.blockPosition().relative(Direction.fromYRot(
player.getYRot()), 1)`, the block it faces — and never reads the directive's
`x`, `y`, `z`. The planner emits the correct position and the behaviour ignores
it. r3a3 shows the defect directly: at the log's `:242` a `CONTAINER_PLACE`
carrying `(1,118,0)` reported `containers_placed: 1`, and `:243` immediately
found `(1,118,0)` still air. The chest went wherever the bot was facing.

**A third defect, coupled to the second.** `SkillBehavior.finish()`
(`SkillBehavior.java:367`) sets `skill failed` when its own progress has no
failure reason, and it never reads the child behaviour's. `ContainerPlaceBehavior`
sets the reason for a fail; `SkillBehavior` discards it. So every skill failure
in the eval reads `skill failed`, the operator cannot see why a step failed, and
in r3a3 the true reason the place aborted was destroyed before it was logged.
This is in scope because the reason the place fails must reach the operator — the
first two fixes are unreadable in the field without it.

## What Changes

- `CONTAINER_PLACE` gains the same optional coordinates, and the behaviour places
  exactly at them or fails naming the position. A partial or absent set keeps
  today's front-of-bot path.
- `SkillBehavior` carries the failing child's failure reason through to its own
  progress, so a skill's failure names why it failed.
- `CONTAINER_STORE` gains optional coordinates, documented in the planner
  vocabulary beside `target` and `count`.
- The planner MUST carry the coordinates of the chest its own plan placed or
  named when it emits a `CONTAINER_STORE` for that chest.
- The behaviour keeps its current fallback for a store with no coordinates (a
  store against a pre-existing chest needs no coordinates and still works), but
  a store that names coordinates MUST NOT fall through to "nearest container"
  when the named position holds no container: it MUST fail with a reason naming
  the position, rather than silently storing somewhere else and reporting
  success.
- An L1-synthesized `CONTAINER_STORE` (the regex path in `agent.py:3091`) keeps
  its current coordinate-free shape; it is how a plain "store X in a chest"
  order is served, and it has no placed chest to name.

## Impact

- Affected spec: `bot-behaviors` (ADDED "CONTAINER_PLACE honours its named
  position", "A skill's failure reason names the failing child's reason", and
  "CONTAINER_STORE honours its named position") and `l3-spec-driven-planning`
  (the directive vocabulary and the place requirement).
- Affected code: `agent/l3_planner.py` (vocabulary + prompt),
  `ContainerPlaceBehavior.java` (place at the named position or fail),
  `SkillBehavior.java` (carry the child's reason), and
  `ContainerStoreBehavior.java` (fail on a named position with no container).
- Tests: a place with coordinates conjures exactly there; a place naming a
  non-placeable position fails instead of falling back; a place never reports
  `containers_placed` while the named block is air; a skill on the real
  `[CONTAINER_PLACE, CONTAINER_STORE]` shape shows its child's reason; a store
  with coordinates targets that position; a store naming a position with no
  container fails with the position in the reason instead of depositing
  elsewhere; a store with no coordinates still uses the registry.

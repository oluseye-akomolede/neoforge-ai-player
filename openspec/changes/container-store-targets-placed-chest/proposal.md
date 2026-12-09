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

**The second defect, NOT fixed here.** In the other four r5 trials the plan
reported `containers_placed: 1` while the block at the target was still air: the
bot placed a chest without standing where the plan named it. That is a mod-side
fix (a jar change and a new gate hash), and it is spec'd separately after this
one passes.

## What Changes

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

- Affected spec: `bot-behaviors` (ADDED "CONTAINER_STORE honours its named
  position") and `l3-spec-driven-planning` (the directive vocabulary).
- Affected code: `agent/l3_planner.py` (vocabulary + prompt), and
  `ContainerStoreBehavior.java` (fail on a named position with no container).
- Tests: a store with coordinates targets that position; a store naming a
  position with no container fails with the position in the reason instead of
  depositing elsewhere; a store with no coordinates still uses the registry.

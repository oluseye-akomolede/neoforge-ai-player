# Delta for bot-behaviors

## ADDED Requirements

### Requirement: A coordinate-free store binds to the container the plan placed

A `CONTAINER_STORE` that carries no coordinates MUST bind to the container this
plan placed — the container at the coordinates a companion `CONTAINER_PLACE` in
the same plan placed — and only when that container is gone or full does it
fall back to the nearest usable container by distance, not to whatever the
registry returns first.

Today a coordinate-free store takes the first entry the registry returns
(`ContainerStoreBehavior.java:95` → `tickFindContainer` `:121`), and the
registry's `getByDimension` (`ContainerRegistry.java:54-60`) iterates
`containers.values()` with no sort — `ConcurrentHashMap` order, which is hash
bucket order, not insertion order and not id order. The first entry is
arbitrary. In r3a5 the log shows the bot's chest at `1,118,0` placed but empty,
a coordinate-free store that completed `items_stored: 16`, and a barrel at
`-7,117,8` registered as the only container before the store — so the store's
success went somewhere other than the plan's chest. (The log does not name the
deposit destination; the empty chest plus a successful store plus registry
order is the inference.)

The bind MUST prefer, in this order:

1. a container at the coordinates a companion `CONTAINER_PLACE` in the same
   plan placed, if the store carries them (the normal path);
2. otherwise the container at the coordinates a companion `CONTAINER_PLACE` in
   this plan placed, looked up by position (NOT by `placedBy` or `createdAt` —
   `ContainerRegistry.register` is called on lookup miss too,
   `ContainerStoreBehavior.planLocated:371` and
   `ContainerWithdrawBehavior.java:73`, with `placedBy=bot` and a fresh
   `createdAt`, and nothing reads `placedBy`);
3. otherwise the nearest container in this dimension that has space.

A store that binds to a container other than the one the plan placed MUST say
so in its progress log, naming both the position it chose and the position the
plan placed, so a reader can tell the two apart. It MUST NOT silently report
success for a container that is not the plan's.

This requirement changes how the fallback chooses; it does not add a new
directive or loosen any check. The coordinates path (requirement
"CONTAINER_STORE honours its named position", 3a) is unchanged and still takes
precedence whenever the directive carries `x`, `y`, `z`.

#### Scenario: A coordinate-free store deposits into the chest the plan just placed
- GIVEN the bot placed a chest at `1,118,0` in this plan
- AND a `CONTAINER_STORE` carrying no `x`, `y`, `z` follows it
- AND another container is registered earlier in the same dimension
- WHEN the store runs
- THEN it deposits into the chest at `1,118,0`
- AND the chest holds the items
- AND the earlier-registered container is untouched

#### Scenario: A coordinate-free store falls back to the nearest usable container
- GIVEN no container was placed by this plan
- AND several containers in this dimension have space
- WHEN the store runs
- THEN it binds to the nearest one by distance from the bot
- AND not to whichever one was registered first

#### Scenario: A coordinate-free store that is not the plan's container says so
- GIVEN the plan placed a chest at P
- AND the coordinate-free store binds to a container at Q, Q != P
- WHEN the store completes
- THEN its progress log records both P and Q
- AND the store does not report a silent success that hides the substitution

#### Scenario: A coordinate-free store still works with no placement in the plan
- GIVEN a plan with no `CONTAINER_PLACE`
- AND a coordinate-free `CONTAINER_STORE`
- WHEN the store runs
- THEN it binds to a usable container in the dimension, as today
- AND this requirement does not turn a working generic store into a failure

### Requirement: A named CONTAINER_PLACE walks into reach before it fails

When a `CONTAINER_PLACE` carries coordinates and the named block is air but the
bot is out of reach, the behaviour MUST first walk the bot to a standable spot
within reach of the named block and re-check air, and only then place — or fail.
It fails naming the position only if no path is found or the walk times out
within the behaviour's existing budget. A named block that is not air stays an
immediate failure: walking cannot make a blocked block placeable.

Today `ContainerPlaceBehavior` computes
`inReach = player.blockPosition().closerThan(named, MAX_PLACE_REACH)` with
`MAX_PLACE_REACH = 5.0` (`:54`) and `decideNamed` fails `out of reach` (`:172`)
without ever moving the bot. In the x5 on 358f0fc all three failures are that
one refusal at `1,118,0` (`r5f1 agent.log:113, :134`; r5f2 and r5f5 the same
shape): the (b1) guard then refuses to re-send the unchanged directive
(`agent.log:146`), so the plan ends at subtask 1 with the chest still in the
bot's inventory (end state `minecraft:chest: 1`, bot at `28.6, 133.0, 18.2`).
The bot was not standing near the spot it was told to place at; it had walked to
a crafting table to craft the chest. In r5f3 the planner happened to issue a
`GOTO 1,118,0` before the retry (`agent.log:134-141`) and the place then
completed — which is the walk this requirement makes the behaviour perform
itself when it is out of reach.

This requirement does NOT relax the reach check and does NOT permit placing at a
different position: the chest still goes at the named block or the behaviour
fails naming it. It reuses the mod's existing navigation — the per-behaviour
`moveToward`/`GoToAction.shouldJump` movement idiom used by `GotoBehavior`,
`CraftBehavior`, `BrewBehavior`, `WideSearchBehavior` — and its existing tick
budget; it adds no raised timeout and no new directive. A walk that finds no
path to within reach, or does not arrive within the existing budget, fails with
a reason naming the position and that it is unreachable; it does not place
elsewhere.

#### Scenario: A named place in reach does not walk
- GIVEN a `CONTAINER_PLACE` at a named block that is air and within reach of the bot
- WHEN the behaviour starts
- THEN it places at the named block without walking
- AND it does not issue a movement step

#### Scenario: A named place out of reach walks into reach and then places
- GIVEN a `CONTAINER_PLACE` at `1,118,0`, which is air, and the bot is out of reach
- AND a path exists to a standable spot within reach of `1,118,0`
- WHEN the behaviour runs
- THEN it walks the bot to that spot
- AND re-checks that the named block is still air
- AND places the chest at `1,118,0`
- AND `containers_placed` reports it

#### Scenario: A named place out of reach with no path fails naming the position
- GIVEN a `CONTAINER_PLACE` at a named block that is air but out of reach
- AND no path exists to a standable spot within reach of it
- WHEN the behaviour runs
- THEN it fails without walking in circles
- AND the reason names the position and says it is unreachable
- AND it does not place a chest anywhere else

#### Scenario: A named place that is not air fails immediately, without walking
- GIVEN a `CONTAINER_PLACE` at a named block that is not air
- WHEN the behaviour runs
- THEN it fails naming the position and "not air"
- AND it does not walk or attempt a placement
- AND it does not report `containers_placed`

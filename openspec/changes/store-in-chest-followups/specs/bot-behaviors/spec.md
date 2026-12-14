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

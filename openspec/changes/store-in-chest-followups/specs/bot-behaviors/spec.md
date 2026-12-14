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

## MODIFIED Requirements

### Requirement: CONTAINER_PLACE honours its named position

A `CONTAINER_PLACE` directive MAY carry coordinates. When all three of `x`, `y`,
`z` are present, those coordinates name the block the chest MUST be conjured
into, and the behaviour MUST place exactly there or fail. It MUST NOT substitute
a different position derived from where the bot happens to stand or which way it
faces.

A place with coordinates whose named block is not air MUST fail immediately,
with a reason naming the position, without walking and without attempting a
placement: walking cannot make a blocked block placeable. (This clause supersedes
the out-of-reach half of the earlier "not air, or out of reach -> fail" rule.)

A place with coordinates whose named block is air but out of the bot's reach
MUST first walk the bot to a standable spot within reach of the named block,
re-check that the block is still air, and then place — or fail naming the
position. It MUST fail naming the position and say it is unreachable only if
no path is found to within reach, or the walk does not arrive within the walk
budget named below. It MUST NOT fail the moment the bot is out of reach while
a walk can still reach the block. It MUST NOT place elsewhere on any of these
paths: the chest still goes at the named block or the behaviour fails naming
it.

The walk uses the mod's existing navigation: the per-behaviour movement
`GotoBehavior` performs (its own `player.move(MoverType.SELF, ...)` step plus
`GoToAction.shouldJump`, inline — `GotoBehavior` has no `moveToward` helper;
`CraftBehavior`, `BrewBehavior` and `WideSearchBehavior` each carry their own
private `moveToward` of the same shape). It adds no new directive and no raised
timeout. The walk budget is a new `MAX_WALK_TICKS` constant on
`ContainerPlaceBehavior`, sized like `GotoBehavior.MAX_TICKS = 600` (`:37`);
that name is the referent for "the walk budget" — `ContainerPlaceBehavior` has
no overall tick budget today (only `CHANNEL_TICKS = 5` at `:26`), and the other
behaviours' budgets differ (Brew `MAX_WAIT_TICKS = 500`, Craft/WideSearch none,
agent `DIRECTIVE_MAX_SECONDS = 900`), so the budget is named and defined here
rather than inherited from an ambiguous "existing" one.

A place with coordinates MUST NOT fall back to the block in front of the bot,
the block above it, or the bot's own cell. Reporting success for a chest
conjured somewhere else is the defect this requirement removes: a plan that
names a position is not served by a chest at a different one, however
successfully the conjuring itself completes.

Coordinates are all-or-none, on the same rule as the store. A directive carrying
some but not all of `x`, `y`, `z` MUST be treated as carrying no coordinates at
all, and is logged as such. A partial set is never half-used.

A place with no coordinates keeps today's behaviour: it conjures a chest at the
block the bot faces, falling back to the block above and then its own cell. That
path is what serves an order that asks for a chest without naming a place.

A place that reports success MUST leave a chest at the position it reports. The
behaviour MUST NOT report `containers_placed` for a successful place unless the
world accepted the chest placement at that position. The evidence is the level's
own result for the placement call (`setBlock` returning true), not a read-back of
the block state: the read-back is what made the earlier check unfirable, and a
block entity conjured in the same tick is not reliably visible to a subsequent
read anyway.

#### Scenario: A place with coordinates conjures at exactly that block
- GIVEN a `CONTAINER_PLACE` carrying `x`, `y`, `z` at a block that is air and within reach
- WHEN the behaviour runs
- THEN it conjures the chest into that block, regardless of where the bot stands or faces
- AND `containers_placed` reports it, on the evidence above (not a read-back of
  the block, which this behaviour does not perform)

#### Scenario: A named position that is not air fails, it does not fall back
- GIVEN a `CONTAINER_PLACE` carrying coordinates whose named block is not air
- AND the block in front of the bot is air
- WHEN the behaviour runs
- THEN it does not walk and does not conjure a chest in front of the bot, above it, or in its own cell
- AND it fails with a reason naming the position it was told to use
- AND it does not report `containers_placed`

#### Scenario: A named place out of reach walks into reach and then places
- GIVEN a `CONTAINER_PLACE` at `1,118,0`, which is air, and the bot is out of reach
- AND a path exists to a standable spot within reach of `1,118,0`
- WHEN the behaviour runs
- THEN it walks the bot to that spot (within `MAX_WALK_TICKS`)
- AND re-checks that the named block is still air
- AND places the chest at `1,118,0`
- AND `containers_placed` reports it

#### Scenario: A named place out of reach with no path fails naming the position
- GIVEN a `CONTAINER_PLACE` at a named block that is air but out of reach
- AND no path exists to a standable spot within reach of it
- WHEN the behaviour runs
- THEN it stops after the path attempt reports no path (no repeated move steps after that)
- AND the reason names the position and says it is unreachable
- AND it does not place a chest anywhere else
- AND it does not report `containers_placed`

#### Scenario: A named place in reach does not walk
- GIVEN a `CONTAINER_PLACE` at a named block that is air and within reach of the bot
- WHEN the behaviour starts
- THEN it places at the named block without walking
- AND it does not issue a movement step

#### Scenario: A place never reports success for a chest that is not there (2026-12-12, r3a3)
- GIVEN a `CONTAINER_PLACE` carrying coordinates at a named position
- WHEN the behaviour reports `containers_placed` as complete
- THEN the block at that named position is a chest
- AND a run that reports the place complete while the named block is air is a
  failure of this requirement, not a success

#### Scenario: A place with no coordinates still conjures in front of the bot
- GIVEN a `CONTAINER_PLACE` with `target` and no coordinates
- WHEN the behaviour runs
- THEN it conjures the chest at the block the bot faces, as today
- AND this path is unchanged by this requirement

#### Scenario: A partial coordinate set is not half-used on a place
- GIVEN L3 emits a `CONTAINER_PLACE` carrying some but not all of `x`, `y`, `z`
- WHEN the directive is prepared for dispatch
- THEN it is treated as carrying no coordinates
- AND it follows the coordinate-less path, with a log line recording the partial
  set and which components were present

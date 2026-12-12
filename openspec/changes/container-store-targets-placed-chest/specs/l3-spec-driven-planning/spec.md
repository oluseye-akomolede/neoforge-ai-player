# Delta for l3-spec-driven-planning

## MODIFIED Requirements

### Requirement: Directive Normalization
Before dispatching a Phase 2 directive, L2 MUST normalize it (translation
only — no judgment):
- Uppercase `kind` and resolve known aliases: `EQUIP` → `EQUIP_ALL`
  (there is no per-item equip directive; the mod exposes bulk equip only)
- Pass a `CONTAINER_STORE`'s `x`, `y`, `z` through unchanged. Normalization
  translates spelling and judges nothing: whether a store should carry
  coordinates is plan content, specified under "A store step targets the chest
  the plan placed".
- Pass a `CONTAINER_PLACE`'s `x`, `y`, `z` through unchanged, on the same rule:
  normalization translates spelling and judges nothing, and whether a place
  should carry coordinates is plan content, specified under "A place step names
  where its chest goes".
- Canonicalize COMBAT targets through the mob-synonym table (e.g.
  `minecraft:pig_zombie` / `zombie_pigman` → `minecraft:zombified_piglin`,
  `wither_boss` → `wither`, `snowman` → `snow_golem`,
  `villager_golem` → `iron_golem`)
- A `kind` outside the known vocabulary MUST be surfaced to the retry
  prompt as `unknown_kind:<KIND>` so L3 can correct it, rather than
  failing silently
- A directive whose `kind` is still outside the known vocabulary after alias
  resolution MUST NOT be dispatched. The attempt fails with error
  `unknown_kind:<KIND>`. This holds whether the unknown kind was detected
  locally or flagged by l2-mcp; l2-mcp's fail-open rule applies only when
  l2-mcp is unreachable, never to a directive it has flagged.

#### Scenario: Invented EQUIP directive
- GIVEN L3 emits `{"kind": "EQUIP", "target": "armor_set"}`
- WHEN L2 normalizes the directive
- THEN it dispatches as `EQUIP_ALL` via the mod's bulk-equip endpoint
- AND the subtask does not burn an attempt on an unknown kind

#### Scenario: Renamed mob id
- GIVEN L3 emits `{"kind": "COMBAT", "target": "minecraft:pig_zombie"}`
- WHEN L2 normalizes the directive
- THEN the target is rewritten to `minecraft:zombified_piglin`

#### Scenario: Execution call labeling
- GIVEN a bot executing subtask N of M
- WHEN the L3 call is made
- THEN the gateway client label is `aibot-agent:{bot_name}:EXEC`
- AND the log line at INFO is `[{bot_name}] L3 EXEC call — subtask N/M`

#### Scenario: Invented kind is not dispatched (TEST 2026-11-13)
- GIVEN L3 emits `{"kind": "SEARCH_AND_STORE"}` and SEARCH_AND_STORE is not a
  known directive kind or alias
- WHEN the attempt is prepared for dispatch
- THEN no directive is sent to the mod
- AND the attempt fails with error `unknown_kind:SEARCH_AND_STORE`
- AND the next exec call for that subtask receives that error as `previous_error`

#### Scenario: l2-mcp flag is honoured
- GIVEN l2-mcp is reachable and returns the flag `unknown_kind:<KIND>` for a directive
- WHEN the attempt is prepared for dispatch
- THEN that directive is not dispatched and the attempt fails with `unknown_kind:<KIND>`

## ADDED Requirements

### Requirement: A place step names where its chest goes

When a plan places a chest at a stated position, the planner MUST emit the
`CONTAINER_PLACE` carrying that position as `x`, `y`, `z`. A `CONTAINER_PLACE`
that names no position is a chest at an unstated place, and a later store into it
has no position to name.

This belongs here, and not under "Directive Normalization", because that
requirement normalizes a directive's spelling and does not judge what a
directive should contain. This requirement constrains plan content.

The coordinates are flat siblings of `target`, the same shape a `BUILD`
directive already carries, not a nested position object.

Coordinates are all-or-none. A directive carrying some but not all of `x`, `y`,
`z` MUST be treated as carrying no coordinates at all — it follows the
coordinate-less path and is logged as such.

#### Scenario: A CONTAINER_PLACE names the position the plan stated (2026-12-12, r3a3)
- GIVEN a plan whose step places a chest at a stated position
- WHEN L3 emits the `CONTAINER_PLACE` for it
- THEN the directive carries that position as `x`, `y`, `z`
- AND the behaviour conjures the chest into that block
- AND a later store naming the same position finds the chest there

#### Scenario: A place and the store that follows it name the same position
- GIVEN a plan that places a chest and then stores into it
- WHEN L3 emits the two directives
- THEN the `CONTAINER_PLACE` and the `CONTAINER_STORE` carry the same `x`, `y`, `z`
- AND that position is where the chest is conjured

### Requirement: A store step targets the chest the plan placed

When a plan places a chest at a stated position and a later step must put items
in it, the planner MUST emit that step's `CONTAINER_STORE` carrying that chest's
coordinates as `x`, `y`, `z`. The coordinates identify the container the store
must target, so the behaviour stores into the planned chest rather than the
nearest registered container.

This belongs here, and not under "Directive Normalization", because that
requirement normalizes a directive's spelling and does not judge what a
directive should contain. This requirement constrains plan content.

The coordinates are flat siblings of `target` and `count` (`x`, `y`, `z`), the
same shape a `BUILD` directive already carries, not a nested position object.

Coordinates are all-or-none. A directive carrying some but not all of `x`, `y`,
`z` MUST be treated as carrying no coordinates at all — it follows the
coordinate-less path below and is logged as such. A partial set is never
half-used: a plan must not store into a container identified by two of three
coordinates.

When the plan has no chest position to carry — because the earlier place step
did not establish one, or the order named no chest — the planner MUST NOT emit a
coordinate-less store while still claiming to use the placed chest. A
coordinate-less `CONTAINER_STORE` is correct only for an order that genuinely
stores into whatever container is available, and the behaviour's registry search
then serves it.

#### Scenario: A CONTAINER_STORE names the chest the plan placed (2026-12-09, store_in_chest r5q4)
- GIVEN a plan whose earlier step placed a chest at a stated position
- AND a later step must store items in that chest
- WHEN L3 emits the `CONTAINER_STORE` for it
- THEN the directive carries that chest's coordinates as `x`, `y`, `z`
- AND the behaviour stores into that chest rather than the nearest registered
  container
- AND the eval's read of the placed chest finds the items

#### Scenario: A store is not coordinate-less when the plan placed a chest
- GIVEN a plan whose earlier step placed a chest at a stated position
- WHEN L3 emits a `CONTAINER_STORE` for a later step with no `x`, `y`, `z`
- THEN the plan is rejected as inconsistent with the chest it established
- AND it does not fall through to the registry search and deposit elsewhere

#### Scenario: A partial coordinate set is not half-used (2026-12-11, r20 ruling)
- GIVEN L3 emits a `CONTAINER_STORE` carrying some but not all of `x`, `y`, `z`
- WHEN the directive is prepared for dispatch
- THEN it is treated as carrying no coordinates
- AND it follows the coordinate-less path, with a log line recording the partial
  set and which components were present
- AND no container is targeted using only the components that were supplied


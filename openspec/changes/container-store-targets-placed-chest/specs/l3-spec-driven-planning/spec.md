# Delta for l3-spec-driven-planning

## MODIFIED Requirements

### Requirement: Directive Normalization
Before dispatching a Phase 2 directive, L2 MUST normalize it (translation
only — no judgment):
- Uppercase `kind` and resolve known aliases: `EQUIP` → `EQUIP_ALL`
  (there is no per-item equip directive; the mod exposes bulk equip only)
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

#### Scenario: A CONTAINER_STORE names the chest the plan placed (2026-12-09, store_in_chest r5q4)
- GIVEN a plan whose earlier step placed a chest at a stated position
- AND a later step must store items in that chest
- WHEN L3 emits the `CONTAINER_STORE` for it
- THEN the directive carries that chest's coordinates as `x`, `y`, `z`
- AND the behaviour stores into that chest rather than the nearest registered
  container
- AND the eval's read of the placed chest finds the items


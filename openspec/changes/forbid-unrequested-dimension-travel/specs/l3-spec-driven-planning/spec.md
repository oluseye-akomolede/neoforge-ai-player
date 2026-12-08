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
- A plan MUST NOT gain cross-dimension travel that the order did not ask for.
  The bot gathers materials in the dimension it is in. If L3 emits a TELEPORT
  to another dimension on an order that names no other dimension, L2 MUST drop
  or reject that step and replan. It MUST NOT rewrite the destination into a
  same-dimension teleport, which would look like compliance while doing
  something the model did not ask for.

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

#### Scenario: Unrequested Nether trip is not taken (TEST 2026-12-08)
- GIVEN a build order that names no dimension, and the bot is in the overworld
- WHEN L3 emits a TELEPORT to `minecraft:the_nether` to gather quartz
- THEN the step is dropped or rejected and the plan replans
- AND no cross-dimension TELEPORT is dispatched
- AND the bot stays in the overworld

## ADDED Requirements

### Requirement: Location-Grounded Steps Stay in Their Dimension
A step whose completion depends on block coordinates (BUILD, `clear`/`dig`/
`excavate`, MINE at coordinates, GOTO at coordinates) MUST record the dimension
its coordinates were grounded in at derivation time. On dispatch and on
criterion evaluation, if the bot's current dimension differs from that
dimension, the step MUST NOT be judged: it fails with a reason naming both
dimensions.

This is a guard, not a heuristic. The same coordinates describe different cells
in different dimensions, so a criterion grounded in one dimension and evaluated
in another is meaningless and can only loop or lie. The guard MUST hold even
when the planner rule above has failed, because that rule is prompt-level and
the model can ignore it.

#### Scenario: Nether-grounded clear is refused in the overworld (TEST 2026-12-08)
- GIVEN a BUILD `clear` at `(0,118,0)` size 7 height 7 grounded while the bot
  was in `minecraft:the_nether`
- AND the bot is now in `minecraft:overworld`
- WHEN the step is dispatched or its criteria evaluated
- THEN the step is not dispatched
- AND it fails with a reason naming `minecraft:the_nether` and `minecraft:overworld`
- AND the plan does not loop on `block at (0,124,0) is ... (wanted minecraft:air)`

#### Scenario: A same-dimension step is unaffected
- GIVEN a BUILD `clear` grounded in `minecraft:overworld`
- AND the bot is in `minecraft:overworld`
- WHEN the step is dispatched
- THEN it is dispatched exactly as before
- AND the existing volume and unbreakable-cell rules still apply

#### Scenario: The dimension is the bot's, read from the world
- GIVEN the agent needs the bot's current dimension
- WHEN it reads the position
- THEN it uses the bot's own dimension from the position record
  (`agent/agent.py` `_bot_position`), not a planner-inferred one

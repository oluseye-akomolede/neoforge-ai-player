# Delta for l3-spec-driven-planning

## ADDED Requirements

### Requirement: A failed named place is not re-issued unchanged

When a `CONTAINER_PLACE` carrying coordinates fails with a reason that names
the position as unplaceable — the block is not air, or the position is out of
reach — the planner MUST NOT re-issue that identical directive. It MUST do one
of: move the bot so the position is within reach and retry, or pick a different
position and say so. Repeats of a directive already known to fail are capped:
after at most `MAX_PLACE_REPLAN_ATTEMPTS` (2) failed attempts at the same
position, the planner MUST stop and fail the subtask, naming the position and
the reason.

Today the L1 loop returns the reason (`agent/agent.py:3541`) and
`_l2_adjust` (`agent/agent.py:3814-3815`) has no adjustment for any container
op — it returns `None`, so the planner logs "No adjustment possible for: cannot
place container at 28, 133, 18: position is not air" and the next L3 call
issues the identical directive again. In r3a3 the same identified place at
`28,133,18` was re-sent five times (sends at `agent.log:124, :139, :202, :215,
:228`, ids 4-8, each failing at `:126/:141/:204/:217/:229`), then three more
at `28,132,18` (`:290, :303, :315`) — eight across two positions, and the two
trials that failed this way took ~570s each against ~210s for the passes.

The cap is what stops the burn; the alternative position is what can make the
trial succeed. Neither is a loosening of grading: a position that was refused
for cause stays refused unless the bot moves within reach.

#### Scenario: The same unplaceable position is not re-sent unchanged (2026-12-12, r3a3)
- GIVEN a `CONTAINER_PLACE` at `28,133,18` failed with "position is not air"
- WHEN the planner plans the next attempt
- THEN it does not emit the identical `CONTAINER_PLACE` at `28,133,18`
- AND it either moves the bot and re-tries, or chooses a different position

#### Scenario: Repeats are bounded and the subtask fails honestly
- GIVEN a `CONTAINER_PLACE` position has failed 2 times in a row
- WHEN the planner would retry it again
- THEN it stops and the subtask fails
- AND the failure names the position and the reason
- AND the trial does not spend a further attempt on it

#### Scenario: An out-of-reach position is fixed by moving, not by repeating
- GIVEN a `CONTAINER_PLACE` at `1,118,0` failed with "out of reach"
- WHEN the planner retries
- THEN it first moves the bot within reach of `1,118,0`
- AND it does not issue the identical place from where the bot is

### Requirement: A container the bot already holds is not crafted

When the bot already carries the container an upcoming `CONTAINER_PLACE`
needs — the directive's `target` item is in its inventory — the planner MUST NOT
synthesise a `CRAFT` for that item before the place. It MUST place what it
holds.

Today the planner proposes a `[CRAFT chest, CONTAINER_PLACE chest]` pair and the
synthesiser wraps it verbatim into a skill — the r3a5 log shows
`skill-synthesize: ('CRAFT', 'CONTAINER_PLACE') -> gen_craft_container_place`
(`agent.log:104`) and the child step `{"kind": "CRAFT", "target":
"minecraft:chest", "count": "1"}` (`:106`). The bot then walked to a crafting
table (`:107 Channeling materials for minecraft:chest`, `:109`), which moved it
out of reach of the named position and caused the placement to fail ("out of
reach", `:124-128`); only a later GOTO back let the place work. (What the bot
held at the moment the craft was proposed is not recorded in the log — the
only chest record is the end-state inventory — so the waste in r3a5 is the
craft detour moving the bot out of reach, not a provably redundant craft.)

The synthesiser itself does not add the CRAFT: it takes the directives it is
handed (`_synthesize_skill`, `l3_planner.py:579`) and mirrors them into a
sequence. The guard therefore belongs before synthesis — in the plan path that
folds the planner's directives (`l3_planner.py:616`) — dropping a `CRAFT` for an
item the bot already holds when it precedes a `CONTAINER_PLACE` of the same
target. The prompt already names the general rule ("skip gathering for items
already owned", `agent/planner.py:517` and `:681`) but nothing applies it to a
container place.

#### Scenario: No CRAFT is prepended when the bot already holds the container
- GIVEN the bot's inventory contains a chest
- AND an upcoming `CONTAINER_PLACE` targets `minecraft:chest`
- WHEN the planner synthesises the skill for the place
- THEN no `CRAFT` step for `minecraft:chest` is emitted
- AND the sequence starts at the place, with what the bot already holds

#### Scenario: A CRAFT is still emitted when the bot lacks the container
- GIVEN the bot's inventory does not contain a chest
- AND an upcoming `CONTAINER_PLACE` targets `minecraft:chest`
- WHEN the planner synthesises the skill for the place
- THEN a `CRAFT` step for `minecraft:chest` is still emitted before the place
- AND the behaviour is otherwise unchanged

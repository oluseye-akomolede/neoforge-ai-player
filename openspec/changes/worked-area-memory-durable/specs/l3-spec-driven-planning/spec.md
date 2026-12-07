## ADDED Requirements

### Requirement: A Recorded Worked Area Survives an Agent Restart

A worked area recorded by `worked-area-memory` MUST persist across an agent
restart (pod delete or crash). After the process starts again, the bot MUST
still list its recent worked-area entries, so an order referring to prior work
still binds to them and plans travel to the recorded coordinates.

This change supersedes the "not durable across a restart" limitation that
`worked-area-memory` described. That limitation is dropped from
`worked-area-memory`'s delta in the same series (its non-durability paragraph
and its "A restart loses the record" scenario are removed there), so the live
spec states survival, not its negation. Sequencing matters: both changes are
unarchived, and archiving them in either order must not leave the live spec
carrying both a "survives a restart" and a "loses the record" scenario.

When no worked area exists for the bot — neither in the current process nor in
its persisted store — the bot MUST still decline honestly ("I have no record of
working there") rather than invent a location.

#### Scenario: A restarted bot still knows where it worked
- GIVEN a bot recorded a worked area at (10, 70, 10)
- WHEN the agent process is restarted (pod delete or crash)
- THEN after start the bot's recent worked areas still include (10, 70, 10)
- AND an order "go back to the area you cleared" plans a GOTO to (10, 70, 10)

#### Scenario: No record yields an honest decline, not an invention
- GIVEN a freshly started bot whose store holds no worked area for it
- WHEN the order "go back to the area you cleared" is planned
- THEN the bot declines with "no record of working there"
- AND it does not invent a location or plan travel to an unknown coordinate

### Requirement: A Persisted Worked Area Keeps the Cap and Dedup Across a Restart

The 8-entry cap and the 16-block same-type dedup (`Repeated Work in One Place
Refreshes Its Entry`, `Worked Areas Have Their Own Cap`) MUST hold for a list
rebuilt from the store, exactly as they hold for a live process. A reload MUST
apply the cap and dedup, so a stored list with more than 8 entries or near
duplicates yields the same bounded, deduplicated list a live process would hold.

#### Scenario: A reload re-applies the cap
- GIVEN the store for a bot holds 11 distinct worked areas
- WHEN the agent starts and reloads them
- THEN the bot lists at most 8 worked areas

#### Scenario: A reload re-applies dedup
- GIVEN the store holds two same-type worked areas within 16 blocks
- WHEN the agent starts and reloads them
- THEN the bot lists one entry for that place, not two

### Requirement: Worked-Area Persistence Is Best-Effort and Never Crashes the Bot

When the persistence store is unavailable (connection refused, query error),
the bot MUST still run: worked-area memory continues in-process only, the
failure is logged once, and no exception from storing or reloading reaches the
poll loop. A store fault MUST NOT turn a finished directive into a harness fault
nor stop the agent.

#### Scenario: An unreachable store does not stop the bot
- GIVEN the persistence store is unreachable at agent start
- WHEN the agent starts and later completes a work directive
- THEN the agent is running and responsive
- AND the worked area is held in-process for the life of that process
- AND the store failure is logged once

### Requirement: One Bot's Worked Areas Are Never Another Bot's

A persisted worked area MUST be scoped to the bot that recorded it. Reloading
one bot's store MUST NOT surface another bot's worked areas in its
`known_locations`, and recording under one bot MUST NOT appear for another.

#### Scenario: Bots do not share worked areas
- GIVEN bot A recorded a worked area at (10, 70, 10) and bot B has its own store
- WHEN bot B starts and loads its worked areas
- THEN bot B does not list (10, 70, 10)
- AND bot A's other worked areas do not appear for bot B

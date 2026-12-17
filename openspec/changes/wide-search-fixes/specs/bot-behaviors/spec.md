## MODIFIED Requirements

### Requirement: Escalating Search
Behaviors that search for blocks MUST use escalating search radii: 32 → 64 → 128 → 256 → 512 → 1024 blocks. Default starting radius is 256. A caller-supplied radius is a **ceiling**, not a floor: the search starts at the first shell clamped to the ceiling (`min(32, maxRadius)`) and MUST continue escalating through the shell list until the ceiling is reached, comparing the **clamped** shell radii so a cap below the next shell terminates cleanly. A search MUST NOT stop after the first shell because the next shell's unclamped value exceeded the cap.

#### Scenario: Search radius escalates on failure
- GIVEN a MineBehavior searching for diamond_ore starting at radius 256
- WHEN no diamond_ore is found within 256 blocks
- THEN the search radius MUST escalate to 512 blocks
- AND if still not found, escalate to 1024 blocks before falling back

#### Scenario: A supplied radius below the first shell still escalates to the ceiling
- GIVEN a WideSearchBehavior given `extra.radius` 16 (below the first shell of 32)
- WHEN the first shell completes without a match
- THEN the first shell searched radius 16 (the 33×33 grid of 16-block cells, 9 cells)
- AND the search does NOT expand past 16 (the ceiling is reached after the first shell)
- AND the failure reason reports the radius actually searched (16 blocks)

#### Scenario: A supplied radius above the first shell expands to the ceiling
- GIVEN a WideSearchBehavior given `extra.radius` 64
- WHEN the first shell (radius 32) completes without a match
- THEN it expands to radius 64
- AND after radius 64 completes without a match the search stops and reports 64 blocks

#### Scenario: No supplied radius keeps the default
- GIVEN a WideSearchBehavior with no `extra.radius` and no top-level radius
- WHEN the search runs
- THEN the first shell radius is 32
- AND escalation proceeds 32 → 64 → 128 → 256 → 512 with the default ceiling

## ADDED Requirements

### Requirement: Search scans MUST be budgeted per server tick
`MineBehavior.tickSearching` (and any block-scanning behaviour that runs on the server thread) MUST bound the amount of world reading it does in one server tick. A scan MUST return after at most a fixed number of block reads per tick (a budget constant) and resume from where it left off on the next tick; it MUST NOT run an unbounded cubic shell nest or a full column sweep inside one tick. The scan MUST keep its position across ticks so the union of the resumed scans equals the unbudgeted scan.

#### Scenario: A radius-128 search does not stall the server tick
- GIVEN a MineBehavior searching for acacia_log at radius 128
- WHEN the search runs over successive ticks
- THEN each tick reads at most the per-tick budget of blocks and returns
- AND the search continues on the next tick from its saved position

#### Scenario: The resumed scan visits the same cells as the unbudgeted one
- GIVEN a search scan split across ticks by the budget
- WHEN all its ticks complete
- THEN the set of blocks read is the same as the unbudgeted scan's set (same shells, same columns, same order)

### Requirement: The cached status poll MUST answer while a scan runs
`GET /bot/<name>/brain` and the other cached status routes MUST answer from cache without waiting for the server thread. A long-running server-thread search scan MUST NOT prevent the agent's poll from getting an answer.

#### Scenario: The poll answers during an in-progress scan
- GIVEN a MINE search scanning at radius 128 on the server thread
- WHEN the agent polls `GET /bot/<name>/brain` every poll interval
- THEN each poll answers 200 within the poll timeout
- AND no poll reports `Read timed out`

## ADDED Requirements

### Requirement: The HTTP server thread pool MUST NOT be starved by server-thread hops
Routes that hop to the server thread MUST NOT be able to take every pool thread: at least one pool thread MUST remain available for the cached routes (status, brain, chat inbox) while a server-thread hop is waiting. A route that needs the server thread MUST answer within its bounded wait.

#### Scenario: Cached routes stay answerable while a hop is blocked
- GIVEN the HTTP server's fixed thread pool and a route blocked in a server-thread wait
- WHEN a cached route (status / brain) is requested
- THEN it gets a pool thread and answers within its timeout
- AND it does not queue behind the blocked hop until the hop's bound expires

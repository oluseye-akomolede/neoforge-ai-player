## ADDED Requirements

### Requirement: A Completed Work Directive Records a Worked Area

When a directive of a work-site type (`MINE`, `BUILD`) reaches the terminal
status `COMPLETED`, the agent MUST record a **worked area**: a set of
coordinates, the directive's type, and the dimension.

The coordinates MUST be the **centre of the work**, taken from the completed
directive's own target (`x`/`y`/`z`, as `Directive.toMap()` reports them)
whenever the directive carries one. Only when the directive carries no location
may the agent fall back to the bot's position at completion. The code MUST use
the directive target where present and the bot position only otherwise; which
one is used is a property of the directive, not a heuristic.

The record MUST be written from the agent process that ran the directive, so a
later order in that same process can refer back to it. It MUST be surfaced to
the planner in the `known_locations` channel as a **distinct labelled entry**,
never merged with a location that was merely *found*. The `_recent_findings`
channel and its entries MUST be unchanged.

#### Scenario: A clear is remembered as a worked area
- GIVEN a `MINE` directive carrying a target of (10, 70, 10)
- WHEN that directive completes
- THEN (10, 70, 10) is recorded as a worked area of type `MINE`
- AND it appears in `known_locations` labelled as a worked area, not as a found
  location

#### Scenario: The directive's target is preferred over the bot's position
- GIVEN a `BUILD` directive carrying a target of (0, 118, 0) and a 5x5 footprint
- AND that target is the volume's MIN CORNER, as the mod reads it
- AND the bot is standing at (2, 118, 2) when it completes
- WHEN the worked area is recorded
- THEN the recorded coordinates are (2, 120, 2), the centre of the work
- AND not (0, 118, 0): the target is a corner, so recording it as the centre
  would put the marker on the corner of the hole
- AND the bot's own position is not used, because the directive carried a
  location

#### Scenario: Work outside the three types is not recorded
- GIVEN a bot whose directive is `GOTO`
- WHEN it completes
- THEN no worked area is recorded for it

### Requirement: Repeated Work in One Place Refreshes Its Entry

Recording a worked area of the same type within 16 blocks of an existing
worked-area entry MUST **refresh** that entry: its coordinates become the newest
ones and it moves to the front of the set. The stale entry MUST NOT be kept
alongside the new coordinates.

#### Scenario: A second mine nearby refreshes rather than duplicates
- GIVEN a worked area of type `MINE` at (10, 70, 10)
- WHEN a second `MINE` completes at (14, 70, 10)
- THEN the set holds one `MINE` entry, at (14, 70, 10)
- AND it is the first entry in the set

### Requirement: Worked Areas Have Their Own Cap

Worked areas MUST be capped separately from found locations, at 8 entries. Adding
a worked area MUST NOT evict, displace, or otherwise change a found location,
even when the found-location channel is full.

#### Scenario: A worked area never evicts a finding
- GIVEN the found-location channel is filled to its own cap
- WHEN a worked area is recorded
- THEN every found location in that channel is unchanged
- AND the worked area is held in its own, separate set

### Requirement: A Known Worked Area Is Reached, Not Clarified

When an order refers to prior work ("the area you cleared", "where you mined")
and a matching worked area has been recorded in the current process, the
planning step MUST be able to bind that order to the recorded coordinates and
plan travel to them. It MUST NOT clarify for coordinates it has been given.

#### Scenario: A follow-up order after a clear plans a GOTO
- GIVEN a clear completed at (10, 70, 10) earlier in the same process
- WHEN the order "go back to the area you cleared" is planned
- THEN the plan contains a GOTO to (10, 70, 10)
- AND the bot does not ask the player for a location

### Requirement: An Absent Worked Area Is Reported Honestly

When an order refers to prior work and no matching worked area has been
recorded, the planning step MUST decline honestly ("I have no record of working
there") rather than invent a location or plan travel to a coordinate it was not
given.

Worked areas are explicitly **not durable across a restart**. A restarted agent
holds no worked area, and that is a known limitation of this change, not a
defect: durability is a separate piece of work and is not built here.

#### Scenario: No record yields an honest decline, not an invention
- GIVEN a freshly started bot with no worked area recorded
- WHEN the order "go back to the area you cleared" is planned
- THEN the bot says it has no record of working there
- AND no GOTO is planned to a location the player did not provide

#### Scenario: A restart loses the record
- GIVEN a bot that recorded a worked area and then restarted
- WHEN the order "go back to the area you cleared" is planned
- THEN the bot says it has no record of working there

## ADDED Requirements

### Requirement: A Completed Work Directive Records a Worked Area

When a directive of a work-site type (`MINE`, `BUILD`) reaches the terminal
status `COMPLETED`, the agent MUST record a **worked area**: the coordinates the
bot occupied when the directive completed, the directive's type, and the
dimension.

The record MUST be written from the agent process that ran the directive, so a
later order in that same process can refer back to it. It MUST be surfaced to
the planner in the `known_locations` channel as a **distinct labelled entry**,
never merged with a location that was merely *found*.

#### Scenario: A clear is remembered as a worked area
- GIVEN a bot standing at (10, 70, 10)
- WHEN a `MINE` directive completes there
- THEN the coordinates are recorded as a worked area of type `MINE`
- AND they appear in `known_locations` labelled as a worked area, not as a found
  location

#### Scenario: Work outside the three types is not recorded
- GIVEN a bot whose directive is `GOTO`
- WHEN it completes
- THEN no worked area is recorded for it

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
recorded — including after a restart, because the record is not durable — the
planning step MUST decline honestly ("I have no record of working there") rather
than invent a location or plan travel to a coordinate it was not given.

#### Scenario: No record yields an honest decline, not an invention
- GIVEN a freshly started bot with no worked area recorded
- WHEN the order "go back to the area you cleared" is planned
- THEN the bot says it has no record of working there
- AND no GOTO is planned to a location the player did not provide

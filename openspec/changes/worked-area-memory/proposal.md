# The bot remembers where it worked, for the life of the process

## Why

The planner is told where the bot *found* things but never where it *worked*.
`snapshot.build_state` (`agent/agent.py:1715-1723`) surfaces LOCATE results as
`known_locations=[...]`; nothing records that a clear, build or mine just
finished, or where it happened. So when a later order in the same session
refers back to that work — "go back to the area you cleared" — the planner has
nothing to bind it to. It either clarifies (asking for coordinates it was never
told) or invents a location.

Neither is acceptable. The information existed: the bot stood in the worked
area when the directive completed, and `_poll_directive` (`agent/agent.py:2936`)
knows both the directive type and the terminal status at that moment. The gap
is that nothing writes it down.

This change records worked areas in the same `known_locations` channel the
planner already reads, as a **distinct labelled entry**, so the channel carries
two kinds of thing and the planner can tell them apart.

## What changes

- A completed work-site directive (`MINE`, `BUILD`) records a `worked_area`
  entry: the block coordinates the bot worked at, the directive type, and the
  dimension.
- The entry is emitted into `known_locations` with an explicit label so it is
  never confused with a `found` location. A later order can say "the area you
  cleared" and the planner sees `worked_area (MINE) at (x,y,z)`.
- When no worked area has been recorded and an order refers to one, the planner
  is told so honestly rather than inventing a location.

## Explicitly not in scope

**The record is not durable across a restart.** `_findings` is an in-process
list; a restart loses it, and after a restart an order referring to prior work
gets the honest "no record of working there" answer, not a guess. Durability
(out-of-process storage, reload on boot) is a separate change, deliberately not
built here.

The x/y/z of a recorded area are the bot's position at completion, not a
bounding box. A worked area is a point with a label, not a region. Region
tracking is out of scope.

## Cap on entries

`MAX_WORKED_AREAS = 8`, matching `MAX_FINDINGS`. The two share one channel and
one eviction policy: newest wins, oldest drops. Dedup is by directive type plus
a 16-block radius, so a long mining run that completes many directives in one
place leaves one entry, not twenty.

## Design

Recording site: `agent.py:3059` (`status == "COMPLETED"`), where
`dtype` and the bot's live position are both in hand. The write goes through a
new `_record_worked_area(dtype)` alongside `_record_finding`, and the read
joins `_recent_findings()` inside `_recent_locations()`.

Field shape, one entry:

```
{"kind": "worked_area", "what": "MINE", "x": <int>, "y": <int>, "z": <int>,
 "dimension": "<dim>"}
```

`kind` is what makes it distinct from a `found` entry, which carries no `kind`
and keeps its existing render. `_recent_findings()` stays byte-identical in
output so nothing downstream of it changes.

## Risks

The prompt de-leak guard: the planner prompt must not gain task-suite text.
This change adds no prompt text at all — it fills an existing channel — so the
guard should stay green untouched. The mutant-checked tests are the check.

Entry growth: a point-tracked list on a long run could crowd out found places.
Bounded at 8 with radius dedup; the channel keeps its existing cap.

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
  entry: the **centre of the work**, the directive type, and the dimension. The
  centre is the directive's own target (`x`/`y`/`z`, which `Directive.toMap()`
  already reports when it carries a location); the bot's position at completion
  is used only for a directive that carries no location.
- Repeated work of the same type within 16 blocks **refreshes** the existing
  entry rather than adding a second one.
- A second eval-relevant change: `o3` must actually clear before it is asked to
  return (see "Eval harness" below).
- The entry is emitted into `known_locations` with an explicit label so it is
  never confused with a `found` location. A later order can say "the area you
  cleared" and the planner sees `worked_area (MINE) at (x,y,z)`.
- When no worked area has been recorded and an order refers to one, the planner
  is told so honestly rather than inventing a location.

## Explicitly not in scope

**The record is not durable across a restart.** `_findings` is an in-process
list; a restart loses it, and after a restart an order referring to prior work
gets the honest "no record of working there" answer, not a guess. Durability
(out-of-process storage, reload on boot) is built by the follow-up change
`worked-area-memory-durable`, not here.

The x/y/z of a recorded area are a point, not a bounding box. A worked area is a
point with a label, not a region. Region tracking is out of scope.

## Cap on entries

`MAX_WORKED_AREAS = 8`. This is a **separate** cap from `MAX_FINDINGS`, with its
own set: recording a worked area can never evict a found location, however full
the findings channel is. Dedup is by directive type plus a 16-block radius, and a
match refreshes the existing entry (newest coordinates, moved to the front) so a
long mining run in one place leaves one entry, not twenty.

## Eval harness

`o3` as it stands cannot move: `run_round_trip.py` builds the box, displaces the
bot, and sends "go to the area that you cleared" — but that pod never cleared
anything, so there is nothing to remember and a pass would mean the bot guessed
"spawn". The eval is amended so `o3` is a two-order trial in **one pod, one agent
process**: send `clear_area` (same text and box as the `clear_area` task) and wait
for it to close, then displace, then send the `o3` order, then score with
`return_to_box` as now. The trial JSON reports the clear phase's outcome, and a
clear phase that does not `COMPLETE` books `cause=setup_clear_failed` as its own
cause rather than an `o3` behaviour failure. Because this is a runner change, the
next measurement runs on a new frozen rev, stated when the work is handed over.

## Design

Recording site: `agent.py:3059` (`status == "COMPLETED"`), where the directive
info and the bot's live position are both in hand. `directive_info` is the mod's
own map (`Directive.toMap()`), which already carries `x`/`y`/`z` whenever the
directive has a location, so the target needs no new plumbing. The write goes
through a new `_record_worked_area(dtype, info)` alongside `_record_finding`, and
the read joins `_recent_findings()` inside `_recent_locations()`.

Field shape, one entry:

```
{"kind": "worked_area", "what": "MINE", "x": <int>, "y": <int>, "z": <int>,
 "dimension": "<dim>", "source": "directive" | "bot_pos"}
```

`source` records which coordinate was used, so a reviewer and a future reader can
tell a directive-target entry from a bot-position fallback.

`kind` is what makes it distinct from a `found` entry, which carries no `kind`
and keeps its existing render. `_recent_findings()` stays byte-identical in
output so nothing downstream of it changes.

## Risks

The prompt de-leak guard: the planner prompt must not gain task-suite text.
This change adds no prompt text at all — it fills an existing channel — so the
guard should stay green untouched. The mutant-checked tests are the check.

Entry growth: a point-tracked list on a long run could crowd out found places.
Bounded at its own 8 with radius dedup, and never evicting a finding.

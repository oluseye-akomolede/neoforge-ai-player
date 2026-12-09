# Act on a bounded reading of a vague order, and say which one

## Why

The order "mine all of the blocks on our current island" is declined or
clarified in 5 of 5 r5 trials (`cause: asked_to_clarify`), and the owner's
11-29 playtest is where it came from: the bot declined there too, and the owner
chose on 12-04 to fix the bot, not the order. So clarifying is the defect.

The planner prompt already forbids clarifying an order that has a determinate
referent but no stated bound, and it names the exact shape in its own examples:

> "chop down all the trees around here" and "guard the farm until morning" are
> answerable: pick a finite, sensible reading, PLAN it, and state out loud which
> reading and bound you chose so the player can correct you.

The model reads "island" as an unbound referent anyway. The rule is written
around a *material* noun ("all the trees around here"); "island" is a *place*
noun that names the world the bot is standing in, and nothing in the prompt says
what to do with a place noun you cannot delineate. So the model treats it as
"names nothing determinate to act on" and asks.

The world state the planner is given carries `pos=(x,y,z)` and `dim=...`. A
bounded neighbourhood of that position is always available, which is what makes
a finite reading possible at all. The prompt never says so.

## What Changes

- Add a general prompt rule for place-bounded orders: when an order names where
  to work in terms the bot cannot delineate (an "island", "this area", "around
  here") but its subject is determinate, the bot MUST act on a bounded reading
  around its own position, with a stated radius, and MUST say in chat what it
  took the order to mean.
- This is a narrowing of the existing clarify rule, not a new permission to
  guess: a task that names nothing determinate to act on ("make it better")
  still clarifies, and an impossible task still refuses. Only a task with a
  determinate subject and an undelineable place becomes actable.
- The wording is general. It MUST NOT name the eval task, its order text, or
  any string from `task_suite.py`: the rule has to hold for a player in
  production saying the same kind of thing.
- The grader is unchanged.

## Impact

- Affected spec: `l3-spec-driven-planning` (MODIFIED "Clarify or Refuse Instead
  of Inventing" — adds the bounded interpretation path and its scenarios; all
  live scenarios carried).
- Affected code: `agent/l3_planner.py` plan prompt only.
- Tests: the prompt carries the rule; an order naming an undelineable place with
  a determinate subject does not take the clarify path; a genuinely
  indeterminate order still does.

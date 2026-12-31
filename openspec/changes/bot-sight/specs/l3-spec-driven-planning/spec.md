## ADDED Requirements

### Requirement: The planner's world state carries bot sight (supersedes the sampled terrain summary)

The `Clarify or Refuse Instead of Inventing` requirement's clause "The world
state carries a local terrain summary, unconditionally" requires a summary of
the blocks around the bot drawn from a bounded read, "a summary (what kinds
of block, in what quantity) rather than a dump of individual positions". That
clause came from a sampled list (the mod's cached 11³ `nearby_blocks` scan,
2 entries per kind) which could name a neighbourhood but not its extent: the
island trial showed the planner could not tell how big the island is. The
owner's sight decision (12-31 16:36Z) gives the planner a broad, structured
view instead.

The world-state summary given to the planner SHALL therefore carry **bot
sight** — the structured sight answer described by the `Bot Sight`
requirement (bot-behaviors): per block kind around the bot out to the sight
radius (64/128 blocks; the accepted range is 1..128, stated in the
`api-http` Bot Sight Route requirement), its **nearest position and
distance** and a **rough count**, up to **8 kinds**, each shown as
`kind xcount @ (x, y, z) d=Nm`, capped at **600 bytes**. This sight line
replaces the sampled `near_blocks(r=8)=...` line in the planner's world
state (built from `api.blocks`); the sight line is built from the structured
`POST /api/sight` answer and MUST NOT be derived from `api.blocks`.

The sight summary is a structured per-kind digest, not a per-block dump: one
nearest position per kind is given, never a list of block positions. For
bot sight the clause "a summary (what kinds of block, in what quantity)
rather than a dump of individual positions" and the terrain-summary log
rule's "MUST NOT include individual block positions" are amended so that the
per-kind nearest position **is** included (one position per kind), as the
owner's sight asks.

The amended clauses are restated in place in this change as `MODIFIED`
requirements of the two base requirements they live in — `Clarify or Refuse
Instead of Inventing` (its "world state carries a local terrain summary"
clause and the "plan call is given a local terrain summary" scenario) and
`Plan-Aware Planning Entry Points` (its "terrain summary is logged once per
plan call" clause) — so the live spec no longer states "not individual block
positions" beside this requirement. The rest of those requirements is
unchanged.

Everything else in the terrain-summary clause is unchanged: the sight line is
present in every planning call, whether or not the order names a place; the
read MUST NOT be keyed on, matched against, or conditioned by the order text;
the read MUST NOT block or fail the plan — on failure, timeout, or an
unusable answer the world state carries one line recording sight as
unavailable and the plan proceeds; and the terrain-summary log line reports
the sight as given to the planner (now including its per-kind nearest
positions) once per planning call.

#### Scenario: The plan call is given bot sight instead of near_blocks
- GIVEN a planning call for any order
- WHEN the world-state summary is assembled
- THEN it carries the sight line for the bot's surroundings (up to 8 kinds,
  each `kind xcount @ (x, y, z) d=Nm`, at most 600 bytes) built from the
  structured sight answer
- AND it does not carry the `near_blocks(r=8)` line

#### Scenario: The sight line gives one nearest position per kind, not a dump
- GIVEN a sight answer with kinds each carrying a nearest position and a
  rough count
- WHEN the world state is assembled
- THEN each reported kind carries at most one nearest position, never a list
  of block positions

#### Scenario: The sight read is unconditional and cannot fail a plan
- GIVEN any order wording
- WHEN the planning call is made
- THEN the sight read is issued without matching the order text
- AND if it fails, times out, or returns an unusable shape the world state
  carries one line recording sight as unavailable and the plan proceeds

#### Scenario: A plan call logs the sight it used
- GIVEN a planning call where the sight was available
- WHEN the call is made
- THEN one information line reports the sight as given to the planner
- AND the sight sent to the planner is unchanged by the logging

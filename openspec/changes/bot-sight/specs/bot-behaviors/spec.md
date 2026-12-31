## ADDED Requirements

### Requirement: Bot Sight

The mod MUST answer a **sight** query — "what block kinds are around the bot,
out to a radius, and how near and how many" — by reading the
world-query coarse-to-fine map the mod already builds. Sight is a **read
path** over the same 64³ coarse cubes, not a second index: it MUST NOT start a
new world scan, rebuild a cube, or add a per-cube kind index of its own.

**Presence and tallies on the same cube.** While a coarse cube is built from
a section's palette (live or saved), the same build loop that sets the
per-target mask bits MUST also:
- set a **presence bit** in a 512-bit `any` layer for every 8³ cell that holds
  at least one non-air block, and
- tally a **block count per block kind** seen in the cube (`kind → count`),
  counted over the cube's blocks from the section palette.

These are filled from the same palette walk for every cube, whether or not
the cube's targets include those kinds; the per-target masks and the existing
`world_query` answer are unchanged.

**The sight walk.** A sight call names an origin, a dimension, and a radius
(the accepted range is **1..128**, stated once in the `api-http` Bot Sight
Route requirement; 64 and 128 are the usual values; a radius above 128 is
clamped to 128 with `radius_clamped: true`; below 1 or a missing radius is
rejected). It
walks **shells outward** from the origin up to the radius over
the presence masks — the same nested-ring ladder that `world_query` uses,
starting at 32 — in **nearest-first** (lower-bound distance) order. For each
occupied 8³ cell in distance order a **bounded fine read** resolves the block
kind(s) actually in that cell; the fine reads run on the world-query fine
queue under the shared per-tick budget, and the walk runs off the server
thread. The walk MUST NOT wait on the server thread.

**The structured answer.** The answer is a compact JSON object — per block
kind present in the walked shells:
- **`kind`**: the block id,
- **`nearest`**: the position `{x, y, z}` and exact distance `dist` of the
  first confirmed fine hit of that kind in distance order,
- **`count`**: a **rough count** — the sum of the per-kind block tallies of
  the cubes covered by the shells walked (a lower bound when the answer is
  partial).

`kinds` is ordered by nearest distance ascending (ties by kind id) and holds
at most **12 kinds** (a `top` the caller may lower; never more than 12). The
whole body is at most **8,192 bytes**. `partial: true` marks an answer whose
walk did not finish its extent; a cube not yet built or outside a loaded chunk
is **unknown**, never counted as an absence or a zero count. A kind with no
confirmed nearest (only tallied, never fine-read) MUST NOT be reported as a
nearest hit.

**Bounds and expiry.** A sight call follows the `api-http` thread-safety
contract: the route's `server.execute()` task only issues the walk; the HTTP
handler thread awaits the walk's result future under the single configured
timeout value; expiry is the documented HTTP 503 error body — never a 200
with a partial body unless the walk has published a partial answer (the
"Partial answer at expiry before 503" clause is the single source). A walk
that has made progress (a built shell record or a confirmed hit) publishes
its best answer by its own bound with `partial: true`; a walk that has made
no progress answers 503. No timeout is widened for sight.

**The planner's view.** The agent's world state given to the planner carries
the sight of the area around the bot, built from the structured sight answer
(the `l3-spec-driven-planning` requirement "The planner's world state carries
bot sight (supersedes the sampled terrain summary)"): up to **8 kinds**, each `kind xcount @ (x, y,
z) d=Nm` — nearest position and distance, and the rough count — capped at
**600 bytes**. The sight read is unconditional (MUST NOT be keyed on or
conditioned by the order text), degrades to an `unavailable` line on failure,
timeout, or an unusable shape, and never blocks or fails a plan. It replaces
the sampled `near_blocks(r=8)` line in the planner's world state.

#### Scenario: Nearest and rough count for a kind around the bot
- GIVEN a bot standing on an island with grass, dirt, sand and oak logs within
  64 blocks in loaded chunks
- WHEN a sight call is made for the bot's position, radius 64
- THEN the answer lists those kinds, each with its nearest position and
  distance and a rough count, ordered by nearest distance, at most 12 kinds
  and at most 8,192 bytes

#### Scenario: Sight reads the same cubes, not a new scan
- GIVEN coarse cubes already built for the extent around the origin
- WHEN a sight call is made
- THEN the walk reads those cubes' presence masks and per-kind tallies and
  issues only bounded fine reads for occupied cells in the shared per-tick
  budget; no cube is rebuilt and no world scan is started for the call

#### Scenario: Unbuilt or unloaded cells are unknown, not absent
- GIVEN part of the sight extent is an unbuilt cube or an unloaded chunk
- WHEN a sight call is made
- THEN the answer carries `partial: true` and does not report that kind as
  absent or give it a count that excludes the unknown part; a kind seen only
  in a tally and never confirmed by a fine read has no nearest hit

#### Scenario: A kind's rough count is a lower bound when the walk is cut off
- GIVEN a sight walk that publishes a partial answer at its own bound
- THEN the answer is a 200 with `partial: true` and each `count` is a lower
  bound; a walk that made no progress answers 503

#### Scenario: A valid radius is walked to its value
- WHEN a sight call names radius 128, or 100
- THEN 128 is walked in full (shells 32, 64, 128), and 100 is walked to 100
  (shells 32, 64, 100) with `radius_clamped` not set

#### Scenario: A radius above 128 is clamped
- WHEN a sight call names radius 512
- THEN it is clamped to 128 (`radius_clamped: true`) and walked to 128

#### Scenario: A bad radius or origin is rejected
- WHEN a sight call names radius 0, or a missing radius, or a malformed
  origin
- THEN the request is rejected with 400 and no walk is issued

#### Scenario: The planner sees the sight each turn
- GIVEN a planning call for any order
- WHEN the world-state summary is assembled
- THEN it carries the sight line for the bot's surroundings (up to 8 kinds,
  each with nearest position, distance and rough count), built from the
  structured sight answer and not from `api.blocks`; the line is at most 600
  bytes and replaces the `near_blocks(r=8)` line

#### Scenario: A failed sight read does not fail the plan
- GIVEN the sight route is unreachable, times out, or returns an unusable
  shape
- WHEN the planning call is made
- THEN the world state carries one line recording the sight as unavailable
  and the plan proceeds without it

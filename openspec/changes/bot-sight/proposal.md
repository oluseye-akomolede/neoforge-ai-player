# Bot sight: a broad, structured "what's around me" on the coarse-to-fine map

## Why

The owner chose **option 1 — bot sight** over "glasses" on 12-31 16:36Z
(`qitem-20261219183222-5a24cd70c2abfd0c`, the owner's sight note, quoted in
`qitem-20261231163901-2b7acac6`): give the bots a broad, structured view of
their surroundings out to 64/128 blocks, read from the already-shipped
world-query map.

The island trial showed what the bot cannot do today: asked to "build the
biggest house on this island", the planner could not tell **how big the
island is**. Its only view of its surroundings is the mod's cached
`nearby_blocks` scan (`BotPlayer.getNearbyBlocks(5)` — an 11³ box, 5-block
radius, 2 entries per block id, refreshed every 40 ticks), which the agent
turns into a `near_blocks(r=8)=... (of N sampled)` line in the world state
(`agent/agent.py` `_local_terrain_summary`). That line sees at most 3–4 blocks
per kind — enough to name a "neighbourhood" but not its extent. The owner's
direction: this data is "under-specified, inaccurately extracted (look for
surface, trees, can be just soil or sea)". Sight should answer, for the block
kinds around the bot out to 64/128 blocks: **nearest position and distance,
and a rough count** — a structured answer, not a text summary.

The world-query work (archived `world-query-coarse-to-fine`) already built
the 64³ coarse cubes (per-target occupancy bitmaps, k=8) and the off-thread
walk. Sight is a new **read path** on those same cubes: no second index, no
new scan of the world.

## What the current code does (read at 731ad18)

- **Mod `BotPlayer.getNearbyBlocks(5)`** — a fresh 11³ block-state scan per
  refresh, 2 hits per block id, cached 40 ticks and served unchanged by
  `POST /bot/{name}/blocks` (the radius parameter is ignored). The scan is a
  direct loop over block states on the server thread.
- **Agent `_local_terrain_summary()`** — `api.blocks(name, 8)` → counts from
  the cached list → top 8 kinds by count as `name`x`count`. Appended to
  `_l3_orchestrator_world_state` for every plan call; on failure it degrades to
  one line. This is the "small nearby-blocks view" sight replaces.
- **World query** (`CoarseQuery`, `QueryEngine`, `WorldQueryStore`) — 64³
  cubes keyed by position, each holding a 512-bit mask *per queried target
  id*; the store unions targets into a cube on demand. `POST /api/world_query`
  takes ≤8 target ids and a radius (shell ladder 32 → 512, radius as a
  ceiling), walks off the server thread, and answers per shell (hits, pending
  shells, bytes, ms). The fine reads run as tasks ticked inside the shared
  per-tick budget. `POST /api/world_query` answers a *named* target; it cannot
  answer "what kinds are around me", because the coarse cube only knows the
  targets it was built for — the section palette is handed to the cube build
  (`feedSection`) but only the target bits are kept.

## What changes

### 1. Coarse cube: presence mask + per-kind tallies (same cube, same build)

While a coarse cube is built from a section (live feed or saved sections), the
build loop that already walks the section's palette/positions also:

- sets a **presence bit** for every 8³ cell holding at least one non-air
  block (a new 512-bit layer `any` next to the target masks), and
- **tallies block counts per kind** seen in the cube (`kind → count`,
  summed over the cube's cells from the section palette).

Both come from the same palette walk that resolves the target bits — no
extra pass, no second index, no change to the per-target masks or to
`world_query` answers. (A cube is always built with the full palette, so
presence and tallies are filled whether or not the cube's targets include
those kinds.) Memory per cube grows by 64 B (the presence layer) plus the
tally entries.

### 2. A sight read path on the same walk machinery

`POST /api/sight` (new Observation route, same contract as `world_query`: the
`server.execute()` task only issues the walk, the handler awaits the result
future under the single configured api-http timeout, 503 on expiry, 400 on
bad input) answers "what is around the origin out to `radius`
(64 or 128)" from the same cubes:

- Walk **shells outward** from the origin (the same nested-ring ladder,
  starting at 32) over the **presence masks**, nearest-first (lower-bound
  distance order).
- For each occupied 8³ cell in distance order, a **bounded fine read**
  resolves the actual block kind(s) in that cell — the same fine-read queue
  and per-tick budget as `world_query`; the walk never waits on the server
  thread.
- Per kind the answer carries: **nearest** position and exact distance
  (from the first confirmed fine hit in distance order) and a **rough
  count** (the sum of the per-kind tallies of the cubes covered by the shells
  walked — a lower bound when the answer is partial).
- The answer is **structured JSON** (per kind: kind id, nearest x/y/z and
  distance, count), bounded: at most **12 kinds** (top N), ordered by
  nearest distance ascending (ties by kind id), and at most **8,192 bytes**.
  `partial: true` marks anything not fully walked; a pending/unbuilt cube is
  "unknown", never "absent".
- A walk that has made progress (a built shell record or a confirmed hit)
  publishes its best answer by its own bound (`partial(true)`) exactly as
  the world_query walk does; 503 only when nothing is answerable.

### 3. The planner sees sight each turn, in place of `near_blocks`

`_l3_orchestrator_world_state` stops emitting the ``near_blocks(r=8)=...``
line from `api.blocks` and instead emits a bounded **sight line** built from
the structured `POST /api/sight` answer: up to **8 kinds**, each
`kind xcount @ (x, y, z) d=Nm` (nearest position and distance, rough
count), capped at **600 bytes**. The read is unconditional (not keyed on the
order text), degrades to an `unavailable` line on failure as today, and
never blocks or fails a plan. The route's radius is 64 or 128 by usual
value; the accepted range is 1..128 (clamped above 128), stated in the
`api-http` Bot Sight Route requirement.

### 4. Spec deltas

- `bot-behaviors`: **ADDED** "Bot Sight" requirement — the read path, the
  presence layer, the structured answer, the bounds, the pending-is-unknown
  rule.
- `api-http`: **MODIFIED** the endpoint categories table and thread-safety
  contract to list `POST /api/sight` as an Observation endpoint under the
  same off-thread / bounded-await contract; **ADDED** the route requirement.
- `l3-spec-driven-planning`: **ADDED** "The planner's world state carries bot
  sight (supersedes the sampled terrain summary)" — the planner's world
  state now carries the sight view (per-kind nearest position and distance,
  rough count) instead of the small sampled `near_blocks` line, and the
  "summary rather than a dump of individual positions" clause is amended to
  "per-kind nearest position, not a per-block dump". **MODIFIED** (restated
  whole) `Clarify or Refuse Instead of Inventing`, whose terrain-summary
  clause and "plan call is given a local terrain summary" scenario are the
  clauses amended, and `Plan-Aware Planning Entry Points`, whose "terrain
  summary is logged once per plan call" clause excluded individual
  positions; both restatements change only the wordings the sight line
  requires, so the live spec does not keep a contradicting "not individual
  block positions" scenario.

## Out of scope

- Glasses (the owner's other option) and the G2 status/feed endpoints.
- Pathfinding, navigation, or any behaviour action.
- A text/prose summary of the surroundings (the answer is structured).
- Chunk loading or generating cubes for unloaded chunks.
- A second index or a re-scan of the world: sight reads the same cubes.
- Any change to `world_query`'s own answer shape or shell ladder.
- RL planner tuning.

## Acceptance

- `openspec validate bot-sight --strict` is valid.
- Every behaviour change above has a scenario in the deltas, and every
  scenario maps to a test in tasks.md (the builder ticks them at the fix).
- Latency: the sight walk stays inside the existing off-thread walk bounds
  (same ~400 ms walk bound, fine reads in the shared per-tick budget, no
  server-thread wait).
- A spec-first round: this change is written and reviewed before code.

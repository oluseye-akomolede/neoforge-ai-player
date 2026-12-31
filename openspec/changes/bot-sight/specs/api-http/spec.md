## MODIFIED Requirements

### Requirement: Mod API Endpoint Categories
The mod MUST expose endpoints across all listed categories to provide full bot control to the Python agent.

| Category | Count | Key Endpoints |
|----------|-------|---------------|
| Bot Lifecycle | 3 | POST /bots, DELETE /bots, GET /bots |
| Observation | 11 | /bot/{name}/status, /inventory, /entities, /blocks, /brain, /xp, /surface_scan, POST /api/world_query, GET /api/world_query/index, POST /api/sight |
| Navigation | 4 | /goto, /fly_to, /teleport, /look |
| Combat | 2 | /attack, /combat_mode |
| Mining/Building | 3 | /mine, /place, /find_blocks |
| Crafting | 7 | /craft, /craft_chain, /smelt, /anvil, /smithing, /brew, /enchant |
| XP Economy | 4 | /xp, /meditate, /conjure, /repair |
| Inventory | 7 | /equip, /use, /drop, /collect, /swap, /container*, /send_item |
| Chat | 3 | /chat, /system_chat, /inject_chat |
| Directives | 3 | GET/POST/DELETE /bot/{name}/directive |
| Registries | 8 | /transmute/*, /enchantments, /containers/*, /bot/{name}/nearby_containers |
| Server | 3 | /health, /server/dimensions, /server/players |

`POST /api/world_query`, `GET /api/world_query/index` and `POST /api/sight`
are Observation endpoints under the Thread Safety / Timeouts contract as
modified below. The route's `server.execute()` task only issues the query
walk and returns; the HTTP handler thread awaits the walk's result future,
which is handler-thread wall time, not a join on the server thread. That
await is bounded by the single configured api-http timeout value (the same
one configured in its one place that every bounded wait uses, not a
per-handler literal); expiry is the documented 503 (`"reason": "cut_off" |
"in_progress"`).

#### Scenario: Agent creates a bot via lifecycle endpoint
- GIVEN the mod API is running
- WHEN the agent sends POST /bots with a bot name
- THEN the mod MUST create the bot and return a success response
- AND GET /bots MUST include the newly created bot

#### Scenario: World query routes are listed as observation endpoints
- GIVEN the mod API is running
- WHEN the agent POSTs a query to `/api/world_query` for loaded chunks
- THEN the answer is the compact JSON of the `world_query` requirement and is
  produced by the walk off the server thread (the `server.execute()` wrap
  only issues the walk); the handler thread awaits the walk's future under
  the single configured timeout value (no per-route literal)
- AND `GET /api/world_query/index` reports the mask-map bytes only

#### Scenario: Sight is listed as an observation endpoint
- GIVEN the mod API is running
- WHEN the agent POSTs a sight query to `/api/sight`
- THEN the answer is the compact JSON of the `Bot Sight` requirement
  (bot-behaviors) and is produced by the walk off the server thread (the
  `server.execute()` wrap only issues the walk); the handler thread awaits
  the walk's future under the single configured timeout value (no per-route
  literal)

### Requirement: Thread Safety
Observation endpoints that read world state MUST be wrapped in `server.execute()` + `CompletableFuture.join()` to run on the main server thread. `POST /api/world_query` is an Observation endpoint that reads the walk's published snapshot off the server thread: its `server.execute()` task MUST only issue the query walk and return, and the HTTP handler thread MUST await the walk's result future bounded by the single configured api-http timeout value instead of joining on the server thread; expiry is the documented 503 (`"reason": "cut_off" | "in_progress"`). `POST /api/sight` is an Observation endpoint under the same contract: its `server.execute()` task MUST only issue the sight walk and return, and the HTTP handler thread MUST await the walk's result future bounded by the single configured api-http timeout value instead of joining on the server thread; expiry is the documented 503 (`"reason": "cut_off" | "in_progress"`). The only server-thread work a world_query or sight walk causes is its fine-read tasks, drained by the tick under the shared per-tick budget.

Every blocking wait for the main server thread MUST be bounded. A handler MUST NOT
wait on that thread indefinitely, and the bound MUST hold even when the server thread
never resumes.

The HTTP API is served from a fixed pool of four threads shared by every registered
route. A wait that never completes holds its pool thread, and four such waits occupy
the whole pool, at which point every other route queues behind them. The requester then
sees no answer at all — not a slow answer, not an error — which is strictly worse than
a failure for a caller that has its own timeout.

The bound MUST end the wait with a specific outcome the client can act on: the
timeout error response defined in *Timeouts MUST be bounded and reported*.
It MUST NOT be expressed as the request eventually being answered, and it MUST NOT be
implemented by silently returning a partial or default body.

The change MUST NOT alter which work runs on the server thread. Work that must happen
on the server thread still happens there; only the caller's willingness to wait for it
without limit is removed.

#### Scenario: Observation endpoint runs on server thread
- GIVEN the agent requests GET /bot/{name}/status
- WHEN the HTTP handler processes the request
- THEN the world state read MUST execute inside server.execute() on the main server thread
- AND the handler MUST block via CompletableFuture.join(), bounded, until the result is available

#### Scenario: World query issues its walk and awaits the walk future
- GIVEN the agent POSTs a query to `/api/world_query`
- WHEN the handler processes the request
- THEN the `server.execute()` task MUST issue the walk and return
- AND the handler MUST await the walk's future, bounded by the single configured timeout value, not join the server thread
- AND expiry MUST return the documented 503 (`"reason": "cut_off" | "in_progress"`)

#### Scenario: Sight issues its walk and awaits the walk future
- GIVEN the agent POSTs a sight query to `/api/sight`
- WHEN the handler processes the request
- THEN the `server.execute()` task MUST issue the sight walk and return
- AND the handler MUST await the walk's future, bounded by the single configured timeout value, not join the server thread
- AND expiry MUST return the documented 503 (`"reason": "cut_off" | "in_progress"`)

#### Scenario: A blocked handler releases its pool thread at the bound
- GIVEN fewer than four requests are in flight and the server thread is stalled
- WHEN a handler that hops to the server thread waits past the configured bound
- THEN the handler MUST stop waiting
- AND the pool thread MUST be reused for other requests without waiting for the server thread to resume

#### Scenario: Four blocked handlers no longer hold the pool open-endedly
- GIVEN four handlers are waiting on a stalled server thread
- WHEN the configured bound expires for those waits
- THEN all four pool threads MUST become available again within the bound
- AND the four requests MUST each receive the timeout outcome rather than an open connection

## ADDED Requirements

### Requirement: Bot Sight Route

`POST /api/sight` SHALL answer a bot sight query — "what block kinds are around
this origin out to a radius, with nearest position/distance and a rough count"
— from the world-query coarse-to-fine map, under the same handler contract as
`POST /api/world_query`.

**Request.** JSON body: `origin` (`{x, y, z}` or `[x, y, z]`, required),
`radius` (integer; the accepted range is **1..128** — 64 and 128 are the usual
values; an integer above 128 is clamped to 128 with `radius_clamped: true`; a
value below 1, a non-integer, or a missing radius is rejected 400), optional
`dimension` (defaults to the origin's dimension; an unknown dimension is 400)
and optional `top` (1..12; the answer never reports more than 12 kinds).
A malformed JSON body or a missing/malformed origin is rejected with HTTP 400.

**Answer.** 200 with a compact JSON object (at most **8,192 bytes**):
- `kinds`: an array (at most 12 entries, ordered by nearest distance ascending,
  ties by kind id) of `{kind, nearest: {x, y, z, dist}, count}` where `nearest`
  is the first confirmed fine hit of that kind in nearest-first order and
  `count` is the rough count (a lower bound when the answer is partial), or
  an entry whose `nearest` is `null` is NOT emitted (a tallied kind with no
  confirmed nearest hit has no entry);
- `partial`: `true` when the walk did not finish its extent, omitted (or
  `false`) for a complete answer;
- `radius_clamped`: `true` only when the request's radius was clamped;
- `ring.unloaded`: the count of cubes in the walked extent that lie in
  unloaded chunks;
- `ms` and `bytes`: the walk's own timing/bytes accounting, in the same
  shape as the `world_query` answer.

Pending or unbuilt cubes, and cubes in unloaded chunks, are **unknown**: they
MUST NOT be reported as an absent kind or undercount the kind's `count`
without `partial: true`.

**Bounds.** The route follows the same walk bounds as `world_query` (the same
~400 ms walk bound, the single configured api-http timeout plus the fixed
50 ms grace on the handler wait, fine reads in the shared per-tick budget,
the walk off the server thread): no timeout is widened for sight. A walk that
has made progress (a built shell record or a confirmed hit) publishes its
best answer by its own bound as a 200 with `partial: true`; a walk that made
no progress answers the documented 503 (`"reason": "cut_off" | "in_progress"`).

#### Scenario: A sight query answers kinds, nearest and rough count
- GIVEN loaded chunks around the origin holding grass_block, dirt and
  oak_log within 64 blocks
- WHEN the agent POSTs `{"origin": {"x": 0, "y": 64, "z": 0}, "radius": 64}`
  to `/api/sight`
- THEN the handler answers 200 with a JSON body of at most 8,192 bytes whose
  `kinds` lists those kinds (at most 12), each with its nearest position and
  distance and a rough count, ordered by nearest distance

#### Scenario: A sight query with a radius above 128 is clamped
- WHEN the agent POSTs a sight query with `radius: 512`
- THEN the walk covers radius 128 and the answer carries `radius_clamped: true`

#### Scenario: A malformed sight request is rejected
- WHEN the agent POSTs to `/api/sight` with malformed JSON, a missing
  origin, an origin that is not three numbers, or `radius: 0`
- THEN the handler answers HTTP 400 and no walk is issued

#### Scenario: A sight walk that made progress publishes a partial answer
- GIVEN a sight walk that reaches its bound with an unbuilt shell still in
  its extent
- WHEN the bound is reached within the handler's wait
- THEN the handler answers 200 with the walk's best answer, `partial: true`,
  and each `count` a lower bound; the unbuilt shell is not reported absent

#### Scenario: A sight walk that made no progress answers 503
- GIVEN a sight walk with no shell built and no confirmed hit by the handler
  deadline
- WHEN the deadline passes
- THEN the handler answers the documented 503 (`"reason": "cut_off" |
  "in_progress"`)

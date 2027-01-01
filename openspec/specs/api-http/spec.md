# HTTP API Specification

## Purpose
Defines the mod-side HTTP API that exposes all bot capabilities to the Python agent, and the dashboard REST/WebSocket API.

## Requirements

### Requirement: Mod API Server
The mod MUST expose a REST API on a configurable port (default: 3100) with optional API key authentication. `GET /health` is served by the dedicated listener described in Health Endpoint Reports Server Tick Liveness, on its own port, not by this listener; that separation is what keeps the probe answerable when this API is saturated. Because that listener needs no API key, the kubelet sends none, and a 401 on `GET /health` would fail every startup and liveness probe.

#### Scenario: Mod API starts on configured port
- GIVEN the mod is loaded with the API port configured to 3100
- WHEN the server starts
- THEN the REST API MUST be listening on port 3100
- AND requests without a valid API key MUST be rejected when authentication is enabled
- AND `GET /health` is served on the dedicated probe port rather than on 3100

#### Scenario: Probe access needs no API key
- GIVEN API key authentication is enabled for the rest of the API
- WHEN `GET /health` is requested on the dedicated probe port without an `X-Api-Key` header
- THEN the request is answered as described in Health Endpoint Reports Server Tick Liveness rather than rejected with 401
- AND the probe port accepts no other route, so the key-free exception cannot widen into key-free access to the rest of the API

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

### Requirement: Bot Status Response
GET /bot/{name}/status MUST return:

| Field | Type | Description |
|-------|------|-------------|
| name | string | Bot name |
| health | float | Current HP |
| food | int | Food level |
| x, y, z | double | World position |
| dimension | string | Current dimension (e.g., "minecraft:overworld") |
| gameMode | string | Game mode |
| biome | string | Current biome |
| held_item | string | Main hand item ID |
| xp_level | int | Current XP level |
| mob_kills | int | Lifetime mob-kill count (vanilla Stats.MOB_KILLS); -1 if the stat is unavailable |
| deaths | int | Lifetime death count (vanilla Stats.DEATHS); -1 if the stat is unavailable |

#### Scenario: Agent retrieves bot status
- GIVEN a bot named Axiom is spawned in the world
- WHEN the agent sends GET /bot/Axiom/status
- THEN the response MUST contain name, health, food, x, y, z, dimension, gameMode, biome, held_item, xp_level, mob_kills, and deaths fields

#### Scenario: Kill-stat baseline for planning
- GIVEN the L2 planning layer creates a plan whose criteria include a kill count
- WHEN it reads mob_kills from /bot/{name}/status
- THEN a non-negative integer MUST reflect the bot's cumulative kills, monotonically non-decreasing across the bot's life

### Requirement: Dashboard API
The dashboard MUST expose a FastAPI server with REST and WebSocket endpoints on a configurable port (default: 5000).

#### Scenario: Dashboard API starts on configured port
- GIVEN the dashboard is configured with port 5000
- WHEN the dashboard process starts
- THEN the FastAPI server MUST be listening on port 5000
- AND both REST and WebSocket endpoints MUST be available

### Requirement: Dashboard WebSocket — State Stream
WebSocket `/ws` MUST push bot state snapshots on every observe tick with version tracking to prevent duplicate sends.

#### Scenario: Dashboard pushes state snapshot to connected client
- GIVEN a client is connected to WebSocket /ws
- WHEN an observe tick fires and the bot state version has changed
- THEN the server MUST push the new state snapshot to the client
- AND if the version has not changed the server MUST skip the send to prevent duplicates

### Requirement: Dashboard WebSocket — Event Stream
WebSocket `/ws/events` MUST stream events from a ring buffer (200 events). Event types:

| Event Type | Description |
|------------|-------------|
| plan_created | LLM plan decomposed |
| step_done | Plan step completed |
| directive_started | L1 directive sent to mod |
| directive_done | L1 directive completed |
| directive_lost | Directive lost to server restart |
| l2_retry | L2 parameter adjustment attempt |
| delegated | Task posted to task board |
| task_claimed | Bot claimed a task |
| container_found | Auto-discovered container |
| command_sent | Dashboard command sent |
| directive_sent | Dashboard directive sent |
| bot_stopped | Bot stopped via dashboard |
| waypoint_set | Waypoint created |
| waypoint_deleted | Waypoint removed |

#### Scenario: Client receives events from ring buffer
- GIVEN a client connects to WebSocket /ws/events
- WHEN a directive_started event is emitted
- THEN the client MUST receive the event with its type and payload
- AND the ring buffer MUST retain up to 200 events

### Requirement: Scan Data Endpoint
GET /bot/{name}/scan_data MUST drain accumulated block scan data from the active behavior's ProgressReport and return it with the current dimension. This enables the agent to feed mapping data into the terrain database.

#### Scenario: Agent drains scan data from wide search
- GIVEN a WideSearchBehavior is running and has recorded 50 notable blocks
- WHEN the agent sends GET /bot/{name}/scan_data
- THEN the response MUST contain the 50 block records with x, y, z, and block_id
- AND the scan data buffer MUST be cleared so subsequent calls return only new data

### Requirement: Enchantment Registry Endpoint
GET /enchantments MUST return the full enchantment registry with count and per-entry details.

#### Scenario: Agent fetches enchantment registry
- GIVEN the mod API is running with EnchantmentRegistry initialized
- WHEN the agent sends GET /enchantments
- THEN the response contains `enchantments` (array of {id, max_level, xp_cost_per_level, source}) and `count` (integer)

### Requirement: Dashboard Enchantments Proxy
The dashboard MUST expose GET /api/enchantments that proxies the mod's /enchantments endpoint, returning the enchantment registry for UI rendering (searchable dropdown in ENCHANT directive form).

#### Scenario: Dashboard fetches enchantment registry
- GIVEN the dashboard is connected to the mod API
- WHEN a client sends GET /api/enchantments
- THEN the response contains the enchantment list from the mod
- AND if the mod API is unreachable, the response returns an empty list with an error message

### Requirement: Dashboard Directive Catalog
The dashboard MUST serve a directive catalog at GET /api/directives listing all 16 available directive types (MINE, CRAFT, SMELT, CHANNEL, ENCHANT, BREW, FOLLOW, GOTO, TELEPORT, COMBAT, FARM, BUILD, SEND_ITEM, WIDE_SEARCH, CONTAINER_PLACE, CONTAINER_STORE, CONTAINER_WITHDRAW) with parameter definitions for UI form generation.

#### Scenario: Dashboard returns directive catalog
- GIVEN the dashboard API is running
- WHEN a client sends GET /api/directives
- THEN the response MUST contain all 16 directive types
- AND each directive entry MUST include parameter definitions for UI form generation

### Requirement: Online Players Endpoint
GET /server/players MUST return a list of online human players (excluding bots). Each entry includes name, position (x, y, z), dimension, gamemode, and health. The handler MUST run on the server thread via CompletableFuture for tick safety.

#### Scenario: Agent fetches online players
- GIVEN two human players are connected and three bots are spawned
- WHEN the agent sends GET /server/players
- THEN the response contains exactly two player entries (bots are filtered out)
- AND each entry includes name, x, y, z, dimension, gamemode, and health

### Requirement: Dashboard Players Proxy
The dashboard MUST expose GET /api/players that proxies the mod's /server/players endpoint, returning player positions for map rendering and coordinate picking.

#### Scenario: Dashboard fetches player positions
- GIVEN the dashboard is connected to the mod API
- WHEN a client sends GET /api/players
- THEN the response contains the same player list as /server/players
- AND if the mod API is unreachable, the response returns an empty list

### Requirement: Dynamic Dimensions
The teleport directive dropdown MUST fetch live dimension names from GET /api/dimensions (proxied from /server/dimensions) with fallback to vanilla three (overworld, nether, end).

#### Scenario: Teleport dropdown fetches live dimensions
- GIVEN the dashboard teleport form is rendered
- WHEN the dropdown requests GET /api/dimensions
- THEN it MUST display the dimension names returned by the mod
- AND if the mod is unreachable it MUST fall back to overworld, nether, and end

### Requirement: Health Endpoint Reports Server Tick Liveness

The mod MUST record the completion time of every server tick on a monotonic clock
(`System.nanoTime()` or equivalent, never wall-clock `System.currentTimeMillis()`),
and `GET /health` MUST fail when that age is older than a configured threshold. The
clock MUST be monotonic: a wall-clock step would fabricate a stall in one direction
and mask a real one in the other.

The endpoint MUST distinguish three `status` values — ticking (`ok`), stalled
(`stalled`) and not yet started (`starting`) — and MUST bound the `starting` state
so that it cannot last forever, because the deployment's startup and liveness
probes (`startupProbe` 60 × 15 s, `livenessProbe` 4 × 30 s) both read this one
endpoint.

`GET /health` MUST be answerable without an API key; the Mod API Server requirement
below records that exception.

The handler MUST answer from its own HTTP thread and MUST NOT execute work on the
server thread. A handler that hops to the server thread would queue behind the
stall it is meant to detect and time out instead of answering, which the probe
would score as a failure of the API rather than of the tick.

Not executing on the server thread is necessary but not sufficient: the handler
also MUST NOT wait for a thread or executor that other API routes can occupy.
This is not hypothetical. On 2026-10-27 a held server thread made `GET /health`
answer nothing at all for 22 consecutive 15 s attempts and the pod was killed by
its liveness probe without a body ever being served; on 2026-10-28 the same
silence began within 20 s of a held tick, with no test load fired, while five
bots polled routes that wait on the server thread. `/health` has the same
port as the rest of the API and therefore serves from an executor that those
routes can fill. A handler that is correct on a quiet server and silent on a
busy one fails the probe exactly when the probe is the only thing that matters,
so the isolation has to hold for the executor as well as for the server thread.

`GET /health` MUST therefore be served from a dedicated HTTP listener, distinct
from the listener that serves every other API route, with its own executor that
no other route can enqueue work onto. The address MUST be this mod's own: when the
probe path and probe port name a dedicated listener and it answers, that listener
is this mod's; it is not required to prove sole ownership of the port against any
other process.

The response body MUST keep the existing `status`, `mod` and `bots` fields and MUST
add `tick_age_seconds` (null before the first tick, otherwise the whole-second age
of the last completed tick). A 503 body MUST carry a `reason`: for a stall it names
the observed age and the configured threshold, and for the never-started case it is
`never ticked`.

The `starting` state MUST be bounded by the startup budget. Measured from the moment
the API server starts listening, once 900 s have passed with no completed tick,
`GET /health` MUST answer 503 with `reason` `never ticked` and `tick_age_seconds`
null. Without that bound a server thread that hangs before its first tick reports
200 `starting` forever: a startup probe passes on the first 200 and no liveness
signal ever fires.

900 s is the deployment's startup allowance (a 60 × 15 s probe budget in the
production pod spec), so the bound is deliberately equal to it: the mod must not
still be claiming `starting` at the moment the platform would give up on it.

The threshold MUST be configurable, resolved in this order: system property
`aiplayermod.health.tickStallSeconds`, environment variable
`AIPLAYER_HEALTH_TICK_STALL_SECONDS`, default **120** seconds. A blank or
whitespace-only value MUST be treated as unset, and that check MUST come before
the malformed-value rule: it is not a misconfiguration, it is how a deployment
says "not configured", so it falls back to the default and logs no WARN. Any
other unparseable or non-positive value MUST fall back to the default and MUST log
exactly one WARN at startup.

The dedicated listener's port MUST be configurable, resolved in this order:
system property `aiplayermod.health.probePort`, environment variable
`AIPLAYER_HEALTH_PROBE_PORT`, default **3101**. The resolver MUST be given the
already-resolved main API port as an input, because that port is itself
configurable (`aiplayermod.api.port` / `AIPLAYER_API_PORT` / 3100) and a
comparison against the constant 3100 would be wrong on any deployment that sets
it. A probe-port value that is blank, unparseable, outside the valid TCP range
(1-65535), or equal to that resolved API port MUST fall back to the default and
MUST log exactly one WARN at startup, naming the rejected value.

The collision MUST be checked at resolution time rather than left to the bind to
discover: a bind failure cannot tell a collision with this mod's own API listener
from another process holding the port, so only an early check can make the
fallback reachable at all. Falling back rather than failing to start is
deliberate: a listener that cannot bind would leave `/health` unanswered, which is
the failure this requirement exists to prevent.

The deployment's probes and this mod move together. The pod spec's probe port is a
literal, not something it reads from the mod, so `startupProbe` and `livenessProbe`
MUST both name the same port the dedicated listener binds
(`AIPLAYER_HEALTH_PROBE_PORT` in the deployment), and they MUST be changed in the
same commit as the code that moves `/health`. A mod that binds 3101 while the
kubelet still probes 3100 turns every probe into a connection refusal: that is a
permanent CrashLoop, a worse outcome than the silence being fixed.

If the dedicated listener cannot be created or started, the mod MUST log an ERROR
naming the port, MUST keep the rest of the API running rather than abort startup,
and MUST NOT serve `/health` from any other listener as a fallback. What the mod
owns is that refusal; whether the pod then fails is the deployment's behaviour,
produced by the kubelet probing a port nothing answers on, not something the mod
can enact. Failing visibly is the point: a silent fallback onto the main listener
would restore, in the one situation where it matters most, exactly the shared
executor this requirement exists to avoid.

#### Scenario: Healthy ticking
- GIVEN the server thread has completed a tick within the threshold
- WHEN `GET /health` is served
- THEN the response status is 200
- AND `status` is `ok`
- AND `tick_age_seconds` is the age of the last completed tick, well under the threshold

#### Scenario: Stalled tick
- GIVEN the server thread has not completed a tick for longer than the threshold
- WHEN `GET /health` is served
- THEN the response status is 503
- AND `status` is `stalled`
- AND `reason` names the observed age and the configured threshold
- AND the response is produced by the HTTP thread without waiting on the server thread, so it arrives within the probe's `timeoutSeconds` (10 s)

#### Scenario: Stalled tick while the main API listener is saturated
- GIVEN the server thread has not completed a tick for longer than the threshold
- AND four requests are in flight to routes that wait on the server thread, so the main API listener's executor has no free thread
- WHEN `GET /health` is served
- THEN it is answered by the dedicated listener
- AND the response status is 503 with `status` `stalled`, within `timeoutSeconds` (10 s)
- AND the answer does not depend on any thread owned by the main API listener
- NOTE: this is the case that failed on 2026-10-27 and 2026-10-28 against the shared-executor implementation, and it is the case the TEST rerun must reproduce

#### Scenario: Main listener saturated, server thread healthy
- GIVEN the server thread is ticking normally
- AND the main API listener's executor has no free thread because of in-flight slow routes
- WHEN `GET /health` is served
- THEN the response status is 200
- AND `status` is `ok`
- AND the reported `tick_age_seconds` is the real age, not a frozen or stale value

#### Scenario: Before the first tick
- GIVEN the mod is loaded and the API server is listening, and less than the startup budget (900 s) has passed since it started listening
- AND no server tick has completed yet
- WHEN `GET /health` is served
- THEN the response status is 200
- AND `status` is `starting`
- AND `tick_age_seconds` is null
- AND the startup probe is not failed by the heartbeat

#### Scenario: No tick before the startup budget expires
- GIVEN the API server has been listening for more than the startup budget (900 s)
- AND no server tick has ever completed
- WHEN `GET /health` is served
- THEN the response status is 503
- AND `status` is `stalled`
- AND `reason` is `never ticked`
- AND `tick_age_seconds` is null

#### Scenario: A long save blocks the server thread
- GIVEN a world save is running on the server thread and blocks it for less than the threshold (prod's world is 2.6 GiB and a full save is expected to block for seconds to tens of seconds; the TEST save check measures the real figure, and the default 120 s is an order of magnitude above the estimate)
- WHEN `GET /health` is served during the save
- THEN the response status is 200
- AND the heartbeat contributes no liveness failures (the endpoint does not answer 503 during the save)
- AND if the save exceeds the threshold the endpoint reports 503 exactly as in the stalled-tick scenario, which is the intended behaviour and is why the default is set above save pauses rather than at the probe period

#### Scenario: Threshold is misconfigured
- GIVEN `aiplayermod.health.tickStallSeconds` (or its environment variable) is set to `0`, a negative number, or a non-numeric string
- WHEN the mod starts
- THEN the threshold is 120 seconds
- AND exactly one WARN line records the ignored value

#### Scenario: Threshold variable is present but empty
- GIVEN `AIPLAYER_HEALTH_TICK_STALL_SECONDS` is set to an empty or whitespace-only value
- WHEN the mod starts
- THEN the threshold is 120 seconds
- AND no WARN line is logged for it

#### Scenario: Probe port falls back when it is unusable
- GIVEN `aiplayermod.health.probePort` (or its environment variable) is blank, unparseable, outside 1-65535, or equal to the resolved main API port
- WHEN the mod starts
- THEN the dedicated listener binds the default port 3101
- AND exactly one WARN line records the rejected value and the port actually used

#### Scenario: Probe port collision is judged against the configured API port
- GIVEN the main API port is configured to 3200 and the probe port is configured to 3200
- WHEN the mod starts
- THEN the probe port falls back to 3101, because the check compares against the resolved API port and not against the default 3100
- AND exactly one WARN line records the collision

#### Scenario: Probe keeps answering after the main listener's executor is saturated
- GIVEN the main API listener's executor has no free thread
- WHEN the probe path and port are requested repeatedly over 30 s or more
- THEN every request is answered, none times out
- AND the answers are served by the dedicated listener, whose executor the main listener cannot reach

#### Scenario: Probe listener cannot bind
- GIVEN the port the dedicated listener must bind is already in use by another process
- WHEN the mod starts
- THEN an ERROR naming the port is logged
- AND the rest of the API still serves its routes
- AND the mod serves `/health` from no other listener, so a probe aimed at that port gets a connection refusal rather than an answer
- AND the resulting probe failure belongs to the deployment, which is what makes the fault visible instead of silently reverting to the shared executor

#### Scenario: Shutdown closes both listeners
- GIVEN the mod is running with both the main API listener and the dedicated probe listener bound
- WHEN the server stops
- THEN both listeners are stopped and their bounds released, so a later start in the same process can bind the same ports

#### Scenario: The agent does not treat a stall as ready
- GIVEN the agent is starting and the mod API answers 503 because the server thread is stalled
- WHEN the agent's readiness loop calls `api.health()`
- THEN it does not conclude the mod API is ready
- AND it retries until the endpoint answers 200 with `status` `ok`

### Requirement: Agent Health Readiness Survives The Port Move
The Python agent's readiness gate MUST keep working when `/health` moves to the
dedicated probe port. The agent reaches the mod over one configurable base URL
(`MOD_API_URL`), not two, so a probe port that defaults to 3101 while the agent's
base URL defaults to `http://localhost:3100` would turn the agent's startup probe
into a permanent 404 `{"error": "not found"}`: `health_is_ready` requires
`status == "ok"`, so the agent would retry 60 times and exit, on every server, with
the mod itself healthy. The agent MUST resolve the `/health` request against the
probe port, and the deployment MUST tell it that port with
`AIPLAYER_HEALTH_PROBE_PORT`, resolved exactly as the mod resolves it (property,
environment, default 3101).

Every other route MUST continue to resolve against the API port: the dedicated
listener serves `/health` and nothing else, so routing all agent traffic at the
probe port would 404 on every bot call. The two ports are resolved from two
settings, not one.

In-repo harnesses that poll `GET /health` to wait for the mod (the agent's
`agent/testing/harness.py` and the pod template's readiness probe) MUST move with
the mod in the same commit, for the same reason the pod spec's probes must: a
health poll against a port that no longer serves `/health` does not fail loudly,
it waits out its whole timeout and reports the server as down.

A readiness probe on the probe port MUST use `httpGet`, not `tcpSocket`. A
`tcpSocket` probe succeeds the moment the port binds, which is true of a listener
whose server thread is held, so it reports Ready on exactly the failure this
change exists to surface. The probe must read a body to tell them apart.

#### Scenario: Agent readiness gate reaches the probe port
- GIVEN the API port is 3100 and the probe port is 3101
- WHEN the agent checks readiness during startup
- THEN `GET /health` is issued to port 3101
- AND an `{"status": "ok"}` body on that port is accepted as ready

#### Scenario: A bound probe port alone is not readiness
- GIVEN the probe port is listening but the server thread is stalled
- WHEN the platform's readiness probe on that port evaluates the pod
- THEN the probe reads `GET /health` and gets a 503 `stalled` body
- AND the pod is not reported Ready, because a bound socket cannot distinguish a
  stalled server from a healthy one

#### Scenario: Bot calls still use the API port
- GIVEN the API port is 3100 and the probe port is 3101
- WHEN the agent lists bots or drives a bot action
- THEN those requests are issued to port 3100, because the probe port serves no other route

#### Scenario: Agent is told a moved probe port
- GIVEN `AIPLAYER_HEALTH_PROBE_PORT` is 3201
- WHEN the agent resolves its health URL
- THEN it uses 3201, so a deployment that moves the probe port does not strand the agent on 3101

#### Scenario: A 404 on the health path is not readiness
- GIVEN a port serves something but not `/health`, answering 404 `{"error": "not found"}`
- WHEN the agent evaluates readiness
- THEN the server is reported not ready rather than ready, because readiness requires `status == "ok"`

### Requirement: Timeouts MUST be bounded and reported

A request whose handler must wait for the main server thread MUST get an answer within
a bounded time even when the server thread is stalled. The bound MUST be a single
configured value in one place, not a per-handler literal, so the behaviour can be
described and tested as one thing.

The bound MUST be chosen so a healthy server is never reported as timed out. Normal
handler work completes in milliseconds; the bound exists to distinguish "the server is
stalled" from "the server is slow", not to police ordinary latency.

When the bound expires the client MUST receive a JSON body with an `error` describing
the timeout, returned with HTTP `503`, the status this API already uses for work it
cannot complete. The response MUST NOT be a 200 with a degraded body.

Because the calling agent already treats a timed-out call as a failure, the timeout
MUST be reported as a failure explicitly, so that the alternative — a request that
hangs until the caller's own timeout — is never the observable outcome.

#### Scenario: Timed-out request returns an error, not a hang
- GIVEN the server thread is stalled longer than the configured bound
- WHEN the agent calls an endpoint whose handler must wait for the server thread
- THEN the response MUST arrive within the bound
- AND the body MUST be JSON containing an `error` field naming the timeout
- AND the status MUST NOT be 200

#### Scenario: Healthy server is never reported as timed out
- GIVEN the server thread is processing normally
- WHEN the agent calls any endpoint that hops to the server thread
- THEN the response MUST be the normal success body
- AND no timeout error MUST be produced

#### Scenario: The bound is one configured value
- GIVEN the configured timeout value is changed in its single configuration location
- WHEN the API server starts
- THEN every bounded wait MUST use that value
- AND no handler MUST define its own independent timeout constant

### Requirement: A Failed Block Search Answers With An Error, Not A Bare Empty List

`POST /bot/{name}/find_blocks` MUST answer a search that failed distinguishably
from a search that succeeded and found nothing. A successful search MUST answer
`{blocks: [...]}`, empty or not, exactly as it does today. A search whose
`BotPlayer.findBlocks` call throws MUST answer with an `error` key naming the
failure beside its list, in the shape `scan_data` already uses on its own
failure path (`{blocks: [], count: 0, error: "..."}`, `HttpApiServer:1420`), so
the two outcomes are different bytes.

This exists because the two are byte-identical today. Measured at `2f019c0`:
`HttpApiServer:1117-1127` runs `bot.findBlocks` on the server thread, its
`catch` completes the future with `List.of()` and logs `findBlocks error`
(`:1124`), and the handler then answers `Map.of("blocks", boundedJoin(...))` —
there is no `error` key on any path. A planner that receives `{blocks: []}` from
a broken search concludes "nothing there" and plans on it. The failure is real:
`findBlocks` reads the level, the block registry and `formatBlockPos`, any of
which can throw.

The success path MUST NOT change — not its fields, not its status, not its
timing — because every caller of `/find_blocks` (the planner's query
functions and the agent's declared-queries runner) already handles
`{blocks: [...]}` and must keep working unmodified.

#### Scenario: A search that throws answers with an error key
- **GIVEN** a bot whose `findBlocks` call throws
- **WHEN** the agent posts to `/bot/{name}/find_blocks`
- **THEN** the response MUST carry an `error` key naming the failure
- **AND** it MUST still carry a `blocks` list, as it does today, so a caller that
  reads only `blocks` is not broken
- **AND** the response MUST NOT be a bare `{blocks: []}` with nothing else

#### Scenario: A genuine empty result carries no error key
- **GIVEN** a bot whose `findBlocks` call returns an empty list because nothing
  matched
- **WHEN** the agent posts to `/bot/{name}/find_blocks`
- **THEN** the response MUST be `{blocks: []}`
- **AND** it MUST NOT carry an `error` key, so a world with nothing in it is not
  reported as a broken search

#### Scenario: The success path is unchanged
- **GIVEN** a bot whose `findBlocks` call returns two blocks
- **WHEN** the agent posts to `/bot/{name}/find_blocks`
- **THEN** the response MUST be `{blocks: [<two blocks>]}` and nothing else MUST
  have changed about it
- **AND** this MUST be pinned by a test that would fail if a field were added to
  or removed from the success answer

#### Scenario: The failure is still logged and still bounded
- **GIVEN** a `findBlocks` call that throws
- **WHEN** the handler answers
- **THEN** the exception MUST still be logged at error level as it is today
  (`:1124`), because the log is where an operator sees why the search broke
- **AND** the handler's wait on the server thread MUST still be bounded by
  `boundedJoin`/`BoundedWait`, so a stalled thread is still a 503 with an `error`
  body and never a hang

#### Scenario: The deterministic half is unit-tested without Minecraft
- **GIVEN** the JUnit suite under `src/test/java/com/sigmastrain/aiplayermod/api/`
- **WHEN** the change is reviewed
- **THEN** the failure and empty answers MUST be distinguishable from a plain
  `CompletableFuture` and a null error, with no Minecraft classpath, in the shape
  `BoundedWaitTest` already establishes
- **AND** the end-to-end answer (a real search throwing in a real world) belongs
  to the deploy run plan, and the proposal MUST say so rather than implying the
  JUnit test proves it

### Requirement: A Failed Entity Search Answers With An Error, Not A Bare Empty List

`POST /bot/{name}/find_entities` MUST answer a search that failed distinguishably
from a search that succeeded and found nothing, on exactly the same terms as the
block search above. A successful search MUST answer `{entities: [...]}`, empty or
not, exactly as it does today. A search whose `BotPlayer.findEntities` call throws
MUST answer with an `error` key naming the failure beside its list:
`{entities: [], error: "..."}`.

This is the same defect at the neighbouring case. `find_entities` runs
`bot.findEntities` on the server thread, its `catch` completes the future with
`List.of()` and logs `findEntities error` (`HttpApiServer:1134`), and the handler
answers `Map.of("entities", boundedJoin(...))` — no `error` key on any path. The
two verbs are two cases in one file with one wire shape and one consumer, so
fixing one and not the other would leave the mod reporting a broken entity search
as "no entities there" for another release cycle. The live `bot-coded-agents`
requirement already forbids this outcome in general terms ("Each result MUST be
`{ ok: false, reason, message }` on failure or timeout, never
`{ ok: true, matches: [] }`"); both sites violate it today.

#### Scenario: An entity search that throws answers with an error key
- **GIVEN** a bot whose `findEntities` call throws
- **WHEN** the agent posts to `/bot/{name}/find_entities`
- **THEN** the response MUST carry an `error` key naming the failure
- **AND** it MUST still carry an `entities` list, so a caller that reads only
  `entities` is not broken
- **AND** the response MUST NOT be a bare `{entities: []}` with nothing else

#### Scenario: A genuine empty entity result carries no error key
- **GIVEN** a bot whose `findEntities` call returns an empty list because nothing
  matched
- **WHEN** the agent posts to `/bot/{name}/find_entities`
- **THEN** the response MUST be `{entities: []}`
- **AND** it MUST NOT carry an `error` key

#### Scenario: The entity success path is unchanged
- **GIVEN** a bot whose `findEntities` call returns two entities
- **WHEN** the agent posts to `/bot/{name}/find_entities`
- **THEN** the response MUST be `{entities: [<two entities>]}` and nothing else
  MUST have changed about it

#### Scenario: Both verbs are proved the same way
- **GIVEN** the JUnit suite under `src/test/java/com/sigmastrain/aiplayermod/api/`
- **WHEN** either verb's failure path is tested
- **THEN** the test MUST exercise that verb's own catch, not a stub that returns
  the already-failed shape
- **AND** a test written for `find_blocks` MUST NOT be counted as covering
  `find_entities`

### Requirement: Cached status routes MUST NOT wait for the server thread
`GET /bot/{name}/brain` and the other status routes that read cached state MUST answer from cache without hopping to the server thread, so that a long-running server-thread scan cannot prevent the agent's poll from getting an answer. Cached routes MUST NOT share the executor with routes that block on the server thread: a handler waiting for `server.execute()` MUST NOT be able to delay a cached route by any amount of waiting.

The observable outcome is the requirement: a cached route requested while server-thread hops are waiting MUST be answered within its timeout. The mechanism — a separate executor for cached routes, or answering on the caller thread — is the implementer's choice; it MUST NOT be "the pool keeps a free thread" (a thread count is not what is being promised).

#### Scenario: The cached status route answers while the server thread is busy
- GIVEN the server thread is inside a long block scan
- WHEN the agent requests GET /bot/{name}/brain
- THEN the handler answers from cached state without calling `server.execute()`
- AND the response is returned within the poll timeout (5 s)

#### Scenario: The poll answers during an in-progress scan
- GIVEN a Mine search scanning at radius 128 on the server thread
- WHEN the agent polls `GET /bot/{name}/brain` every poll interval
- THEN each poll answers 200 within the poll timeout (5 s)
- AND no poll reports `Read timed out`

#### Scenario: A server-thread hop cannot delay a cached route
- GIVEN four routes are blocked waiting on `server.execute()` for a stalled server thread
- WHEN a cached route (status / brain) is requested
- THEN it is answered within its timeout
- AND it does not queue behind the blocked hoppers until their bound (10 s) expires

#### Scenario: Four blocked handlers no longer hold the pool open-endedly (unchanged)
- GIVEN four handlers are waiting on a stalled server thread
- WHEN the configured bound expires for those waits
- THEN all four pool threads MUST become available again within the bound
- AND the four requests MUST each receive the timeout outcome rather than an open connection

Tests: `HttpApiServerCachedPollTest` (the cached route answers within 1 s while four handlers are blocked in `boundedJoin` on a future that never completes; the four blocked handlers still return the 503 timeout outcome at the bound).

### Requirement: Container registry endpoint accepts only positive ids and is idempotent per position

`POST /containers` is the single entry point through which the Python agent
syncs and registers containers. The id it carries is the mod-minted id a DB
row carries (or a DB row's id synced at startup); the endpoint MUST NOT
accept a non-positive id and MUST NOT create a second identity for a position
that already has one.

- `POST /containers` with `id`: a body whose `id` is `<= 0` MUST be rejected
  with HTTP 400 (`{"error": ...}`) and MUST NOT touch the registry.
- `POST /containers` with `id` for a position (x, y, z, dimension) that already
  has an entry: it is idempotent — the existing entry and its id are kept, the
  response is HTTP 200 with the existing id, and no second entry is created.
- `POST /containers` with `id` for a free position whose `id` is **already
  held by a different position**: it MUST be rejected with HTTP 409
  (`{"error": ...}`) and MUST NOT change the registry — the existing entry
  keeps its id and position, no entry is created at the new position. An id
  never moves to a second container.
- `POST /containers` without `id` (`register`): at an occupied position it MUST
  return the existing entry's id instead of minting a new one; at a free
  position it mints `nextId++` as today.
- `registerWithId(id, pos, dimension, placedBy)` is the atomic check-and-put
  for an explicit id: a non-positive `id` is a no-op; at an occupied position
  it keeps the existing entry (the first id wins) and still raises `nextId` to
  at least `id + 1`; for a free position it stores the entry under `id` only
  when `id` is not already held by another position — when it is, it leaves
  the registry unchanged — and on success raises `nextId` to at least
  `id + 1`. The method stays `void` (the base signature); the HTTP handler
  calls `registerExplicit(id, pos, dimension, placedBy)` — the same
  check-and-put under the registry monitor, returning the id that holds the
  posted position in the same dimension (the posted id on success, the existing
  id when the position already had one), or `-1` when the posted id is held by
  another position (the registry unchanged). The handler answers 200 with the
  returned id, or 409 on `-1`; nothing is read back outside the monitor. The
  check and the put are one atomic step inside the registry, never a `get`
  followed by a separate `registerWithId` the caller could interleave with
  another thread.
- `GET /containers` continues to list the registry; `DELETE /containers` by id
  is unchanged.

#### Scenario: A negative or zero id is rejected

- GIVEN the mod API is running with an empty container registry
- WHEN `POST /containers` arrives with `{"id": -1, "x": 0, "y": 117, "z": 12}`
  (or `"id": 0`)
- THEN the response is HTTP 400 and `GET /containers` lists no entry for that
  position and no entry with a non-positive id

#### Scenario: A repeated POST for the same position is idempotent

- GIVEN the registry holds the barrel at (0, 117, 12) under id 3
- WHEN `POST /containers` arrives again with `{"id": 3, "x": 0, "y": 117, "z": 12}`
  and then a `POST /containers` without `id` at the same position
- THEN both responses carry HTTP 200 with id 3
- AND `GET /containers` lists exactly one entry at that position, with id 3,
  and the registry size did not grow

#### Scenario: A POST with an id already held by another position is rejected

- GIVEN the registry holds the barrel at (0, 117, 12) under id 4 and an empty
  position (0, 117, 14)
- WHEN `POST /containers` arrives with `{"id": 4, "x": 0, "y": 117, "z": 14}`
- THEN the response is HTTP 409 and the registry is unchanged: id 4 is still
  at (0, 117, 12), (0, 117, 14) has no entry, and the registry size did not grow

#### Scenario: A POST without id at a free position mints above the synced maximum

- GIVEN the startup sync posted entries with ids 1, 2 and 3, so `nextId` is 4
- WHEN `POST /containers` without `id` arrives for a free position
- THEN the response carries id 4 and the registry holds it
- AND a later `POST /containers` with `id: 4` for a different position is
  rejected with HTTP 409 — id 4 does not move to a second container

### Requirement: The World Query Handler Waits for the Walk's Own Bounded Answer

`POST /api/world_query` SHALL return the walk's own answer whenever the walk
produces one by the handler deadline (below). A 503 is returned only when the
walk produced no answer by that deadline.

- **One clock**: the walk's bound starts when the walk is issued (on the
  issuing server-thread task), not when the worker thread starts. The bound
  and the handler's wait are on the same clock.
- **Handler wait**: the handler SHALL wait until the walk's start plus the
  route bound plus a fixed grace of 50 ms for the walk's Outcome. The grace
  is `WALK_OUTCOME_GRACE_MS = 50`, added on top of the single configured
  api-http timeout `WORLD_QUERY_CAP_MS`; it is a fixed value, not a second
  configurable timeout. (At and after that deadline the handler answers
  with the walk's published best answer when one exists and the documented
  503 only when none does — see the partial-answer clauses below, which
  supersede "expiry is the documented 503" for a walk that has published an
  answer.)
- **Bounded walk answers are 200**: a walk that produces an Outcome
  before the handler deadline is answered 200 with that Outcome's answer
  body, never 503. That includes the walk's own bounded answer, whether its
  bound ended the walk in a pending shell (`cutOff = false`) or cut it off
  mid-shell (`cutOff = true`): a route walk cut off by its own bound is a
  bounded 200 (the shells it scanned and the ones it reports pending), not a
  503. A 503 is returned only when the walk produced no Outcome by the
  handler deadline (or was cancelled by expiry).
- **Expiry stops the walk**: when the handler deadline passes, expiry stops
  the walk: the walk checks cancellation at its bound checks as well as its
  clock bound, so a cancelled walk ends without waiting for the bound.
- **Partial answer at expiry before 503 (run 13, §12h.3; lead approved
  2026-12-29 10:23Z — this changes the 503 rule)**: when the handler
  deadline passes and the walk has produced no Outcome, but the walk has a
  best partial answer so far (its innermost hit shell with a confirmed hit,
  or the shells walked before the deadline), the handler SHALL answer 200
  with that partial answer body and stop the walk; a 503 (`"reason":
  "cut_off" | "in_progress"`) is returned only when the walk has no partial
  answer at the deadline (no shell walked yet — its worker has not started
  or nothing reached the walk). A partial answer body SHALL mark itself as
  partial and list its pending shells: the top-level `"partial": true`
  member, with the shells walked so far as `shells` entries and every shell
  the walk did not finish listed as `"pending": true` (`"built": false`,
  `nearest: null`); a target with no confirmed hit in the partial answer
  carries `nearest: null` with `"partial": true` — so a caller never reads
  `nearest: null` in a partial answer as "absent". Bot callers (the direct
  behaviour path — `MineBehavior`, `WideSearchBehavior` and the other direct
  callers — read a partial answer as an in-progress result: `"partial":
  true` with `nearest: null` means "not found yet", never "none in range",
  so the caller keeps its scan fallback and never records the extent as
  proved empty or settled. This keeps the 400 ms route bound and the fixed
  50 ms grace unchanged (no widened timeout); the walk publishes its
  partial answer while it runs (the innermost hit shell's answer or the
  shells walked so far), never after the deadline.
- **Accounting counts every walk once**: the search accounting SHALL count
  each walk once in `walk_ms`, at the worker's completion, whether the
  handler read the Outcome or not. Expiry is evaluated once, at the handler
  deadline: a walk that had no Outcome at that instant is counted once in
  `walks_expired`, even if its worker completes afterwards (that walk is
  then counted once in each field).
- **A 200 is complete or marked partial (run 13c, lead decision
  2026-12-29 12:33Z — supersedes the "expiry only" reading of the clause
  above)**: an answer is COMPLETE only when every target has a confirmed
  hit, or every shell of the ladder up to the query radius is built and
  not pending. Any 200 answer that is not complete SHALL carry the
  top-level `"partial": true` member and SHALL list every shell it did not
  finish (every shell of the ladder inside the radius without a built
  shell record) as a `"pending": true` (`"built": false`, `nearest: null`)
  entry, with the target's `"built": false` — whether the answer came from
  the walk's own bound (the walk ended at its 400 ms bound or was cut off)
  or from the handler's deadline. A pending or unbuilt shell inside the
  radius with a `nearest: null` target therefore never appears in a 200
  without `"partial": true`. Only a complete answer carries no `"partial"`
  marker (and no pending shell for an all-hit answer: the walk ends at the
  hit shell). The walk's own bound still answers 200 (never 503) and its
  partial body now says so.
- **503 only when nothing at all is answerable (run 13c, lead decision
  2026-12-29 12:33Z)**: the handler deadline answers 200 with the walk's
  best answer so far — every hit and every built shell record it has,
  marked partial when incomplete, or unmarked when complete — and 503
  (`"reason": "cut_off" | "in_progress"`) only when no shell is built and
  no hit is confirmed. The walk publishes its best answer after EVERY
  completed shell, including the all-hit shell that ends it, so a walk
  that found hits and ended at its innermost hit shell is never answered
  503 even when its Outcome has not reached the handler by the deadline.

#### Scenario: A walk's bounded answer is a 200, not a 503

- **GIVEN** a world_query whose walk ends at its bound with a pending shell
  (bound passed, `cutOff = false`)
- **WHEN** the bound is reached within the handler's wait (start + bound +
  50 ms)
- **THEN** the handler answers 200 with the walk's answer body, not 503

#### Scenario: A walk cut off by its own bound is a 200, not a 503

- **GIVEN** a world_query whose walk reaches its bound mid-shell and ends
  cut off (`cutOff = true`)
- **WHEN** the handler reads the walk's Outcome at its wait (start + bound +
  50 ms)
- **THEN** the handler answers 200 with that cut-off answer body (the shells
  scanned before the bound, the rest pending), not 503; a 503 `cut_off` is
  returned only when the walk produced no Outcome by the handler deadline

#### Scenario: A 503 happens only when the walk produced no answer by the handler deadline

- **GIVEN** a walk that produces no Outcome before the handler's deadline
  (start + bound + 50 ms) — its worker has not finished and has not reached
  its own bound — and has no partial answer yet (no shell walked)
- **WHEN** the deadline passes
- **THEN** the handler returns the documented 503 (`"reason": "cut_off" |
  "in_progress"`) and expiry cancels the walk, which stops at its next bound
  check without running further reads

#### Scenario: A walk that ran past its deadline answers its best partial answer, not 503 (run 13)

- **GIVEN** a route walk whose worker is still running at the handler
  deadline (start + bound + 50 ms) and has already walked at least one
  shell, with or without a confirmed hit
- **WHEN** the handler deadline passes
- **THEN** the handler answers 200 with the walk's best partial answer
  (the shells walked before the deadline, the innermost hit shell's hit
  when one was confirmed, the rest pending), the walk is stopped (no
  further shell walked, no further requests posted), and no 503 is sent;
  the walk is counted once in `walk_ms` and once in `walks_expired`
  (it had no Outcome at the deadline)
- **AND** the body carries `"partial": true` and lists every shell the walk
  did not finish with `"pending": true`; a target whose hit is not
  confirmed yet reads `nearest: null` under `"partial": true` — never a
  bare `nearest: null` a caller could read as absent

#### Scenario: A partial answer marks itself partial so null is not read as absent (run 13)

- **GIVEN** a route walk at the handler deadline with shells walked but no
  confirmed hit for a target (or a confirmed hit for an inner shell and the
  rest pending)
- **WHEN** the handler answers 200 with the partial answer
- **THEN** the body has `"partial": true` at the top level, the walked
  shells are listed with their hits, and every shell not finished is listed
  `"built": false, "pending": true`; the target's `nearest` is `null` only
  alongside `"partial": true`, so the caller treats `partial` + `nearest:
  null` as "not found yet" (not "none in range")
- **AND** a complete answer (no partial cutoff) carries no `"partial"` true
  marker and intact `"built"`/`"pending"` flags, as before

#### Scenario: A walk's own bounded answer with pending shells carries the partial marker (run 13c)

- **GIVEN** a route walk that ends at its own 400 ms bound (or is cut off
  mid-shell by it) with a shell inside the radius not built (pending) and a
  target whose `nearest` is `null`
- **WHEN** the handler reads the walk's Outcome before its deadline and
  answers 200
- **THEN** the body carries `"partial": true` at the top level, the target
  has `"built": false`, and every shell of the ladder inside the radius the
  walk did not finish is listed `"built": false, "pending": true,
  "nearest": null`
- **AND** a walk whose answer is complete (every target has a confirmed
  hit, or every shell to the radius is built) carries no `"partial"` marker

#### Scenario: A walk that found hits never ends as 503 (run 13c)

- **GIVEN** a route walk that completed a shell holding a confirmed hit for
  every target (the all-hit shell that ends the walk) and has not delivered
  its Outcome to the handler by the handler deadline
- **WHEN** the handler deadline passes
- **THEN** the handler answers 200 with the walk's published answer — the
  hit and every built shell record the walk had — marked partial only if a
  target is still without a confirmed hit or a shell to the radius is
  unbuilt; a 503 is returned only when no shell is built and no hit is
  confirmed

#### Scenario: A walk that found hits answers 200 partial when the deadline passes with no Outcome (run 13d)

- **GIVEN** a route walk that found a confirmed hit for a target (a completed
  fine-checked hit, a saved-column hit, or a fine-check confirmed at the
  walk's bound) and whose Outcome has not reached the handler by the
  handler deadline (its worker is still inside a pending shell)
- **WHEN** the handler deadline passes with no Outcome
- **THEN** the handler answers 200 with the walk's best answer so far (its
  hits, its built shell records, every shell it did not finish listed
  pending), marked `"partial": true` — never 503
- **AND** the same holds when the walk has built a shell (a built shell
  record the store published) but has not yet confirmed a hit

#### Scenario: A partial answer is published through the bound, not only at shell boundaries (run 13d)

- **GIVEN** a bounded walk whose last progress (a fine-checked hit or a
  built shell record) was made at least 100 ms before its bound, and which
  is then waiting inside a pending ring until the bound
- **WHEN** the walk's bound arrives and the walk ends
- **THEN** the walk has published a partial answer before it ends: one that
  carries its hits and built shell records, lists every shell it did not
  finish pending, and carries `"partial": true`
- **AND** a walk that has made no progress at all (no shell built, no hit
  confirmed) publishes nothing early: its own bound still ends it with its
  bounded Outcome, which is an incomplete answer and therefore a 200 marked
  `"partial": true` with every unbuilt shell pending; the 503 remains only
  for a walk whose worker has produced no Outcome by the handler deadline
  (a worker still running past its own bound)

#### Scenario: A fine read parked on the shared fine queue ends at the walk's bound (run 13d)

- **GIVEN** a bounded route walk whose fine read for a shell was posted to
  the shared fine queue and has not been run by a tick before the walk's
  bound arrives (a busy tick cycle)
- **WHEN** the walk's bound arrives
- **THEN** the worker stops waiting for that fine read at the walk's bound
  (never later, never at a widened bound), the un-run fine batch is
  withdrawn from the queue so the next tick does not run it, and the walk
  ends cut-off by its own bound
- **AND** the shell whose fine read was withdrawn is recorded cut off, not
  built with no hits: a withdrawn read is never read as "no target here",
  so the shell stays unbuilt (`"pending": true`) and the answer is
  `"partial": true` even when that read was the last batch of the shell
- **AND** the walk publishes the same partial answer as for any other
  bound exit (built shells and hits it has, un-walked shells pending,
  `"partial": true`) when it has made progress — the handler answers 200
  before its deadline, not 503

#### Scenario: Every walk is accounted once

- **GIVEN** a walk whose worker completes with an Outcome, whether the
  handler read it or not
- **WHEN** the accounting window flushes
- **THEN** `walk_ms` includes that walk's wall time exactly once
- **AND** a walk that had no Outcome when the handler deadline passed is
  counted once in `walks_expired` (expiry evaluated once, at the deadline),
  including a walk whose worker completes afterwards — that walk is counted
  once in `walk_ms` and once in `walks_expired`
- **AND** a walk the handler read before the deadline is counted in
  `walk_ms` only, never in `walks_expired`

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

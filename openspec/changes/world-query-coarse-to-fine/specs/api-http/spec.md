## MODIFIED Requirements

### Requirement: Mod API Endpoint Categories
The mod MUST expose endpoints across all listed categories to provide full bot control to the Python agent.

| Category | Count | Key Endpoints |
|----------|-------|---------------|
| Bot Lifecycle | 3 | POST /bots, DELETE /bots, GET /bots |
| Observation | 10 | /bot/{name}/status, /inventory, /entities, /blocks, /brain, /xp, /surface_scan, POST /api/world_query, GET /api/world_query/index |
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

`POST /api/world_query` and `GET /api/world_query/index` are Observation
endpoints under the existing Thread Safety / Timeouts contract. The route's
`server.execute()` task only issues the query walk and returns; the HTTP
handler thread awaits the walk's result future, not a join on the server
thread — the existing `server.execute()` + `CompletableFuture.join()` clause
is satisfied by the wrap on the issue task, and the await is on the walk's
future (handler-thread wall time, not server-thread time). The await is
bounded by the single configured api-http timeout value (the same one
configured in its one place that every bounded wait uses, not a per-handler
literal); expiry is the documented 503 (`"reason": "cut_off" | "in_progress"`).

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

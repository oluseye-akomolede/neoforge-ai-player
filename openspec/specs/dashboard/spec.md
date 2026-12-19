# Dashboard Specification

## Purpose
Defines the React dashboard for real-time monitoring and control of all bots.

## Requirements

### Requirement: Live Bot State
The dashboard MUST display real-time bot state via WebSocket connection with auto-reconnect.

#### Scenario: WebSocket reconnection
- GIVEN the dashboard is open and connected via WebSocket
- WHEN the WebSocket connection drops
- THEN the dashboard MUST automatically attempt to reconnect
- AND bot state updates MUST resume once the connection is restored

### Requirement: Layout
The dashboard MUST present:
- Header: title, online bot count, connection status
- Left panel: world map + bot cards
- Center: command bar + bot detail + event log
- Right: directive panel + data browser

#### Scenario: Dashboard layout rendering
- GIVEN the dashboard is loaded in a browser
- WHEN the page finishes rendering
- THEN the header MUST display the title, online bot count, and connection status
- AND the left panel MUST contain the world map and bot cards
- AND the center panel MUST contain the command bar, bot detail, and event log
- AND the right panel MUST contain the directive panel and data browser

### Requirement: World Map
The WorldMap component MUST render terrain from TerrainDB on a canvas with HTML overlays for bot markers, container icons, waypoint pins, online player markers, and ME Interface markers (when AE2 is available).

#### Scenario: Map interaction
- GIVEN the dashboard is connected
- WHEN a user views the world map
- THEN bot positions update in real-time
- AND containers show quick-store/withdraw buttons
- AND waypoints are displayed as pins

#### Scenario: ME Interface markers on map
- GIVEN AE2 is loaded on the server
- WHEN the dashboard polls /api/me-interfaces
- THEN purple "ME" markers appear at each discovered ME Interface position
- AND markers are filtered by the currently viewed dimension

### Requirement: Player Markers on Map
Online human players MUST be displayed on the world map as magenta square markers, polled every 5 seconds via GET /api/players. Clicking a player marker shows a tooltip with name, health, gamemode, position, and actions (send bot, teleport bot).

#### Scenario: Player appears on map
- GIVEN a human player is connected to the server
- WHEN the dashboard polls /api/players
- THEN a magenta square marker appears at the player's position on the map
- AND clicking the marker shows a tooltip with goto/teleport actions for the selected bot

#### Scenario: Player dimension filtering
- GIVEN a player is in the nether and the map shows the overworld
- WHEN the user views the overworld map tab
- THEN the nether player marker is NOT shown
- AND switching to the nether tab shows the player marker

### Requirement: Command Bar
Users MUST be able to send natural-language instructions to bots via a text input that routes through the LLM planning pipeline.

#### Scenario: Sending a natural-language command
- GIVEN a bot is selected in the dashboard
- WHEN the user types a natural-language instruction into the command bar and submits it
- THEN the instruction MUST be routed through the LLM planning pipeline
- AND the resulting plan MUST be sent to the selected bot for execution

### Requirement: Directive Panel
Users MUST be able to fire L1 directives directly from dropdown menus with type-specific parameter forms, searchable transmute item picker, searchable enchantment picker, and visual feedback (gold=in-flight, green=success, red=error). The COMBAT directive target dropdown MUST include both hostile mobs (zombie, skeleton, creeper, spider, enderman, blaze, wither_skeleton, piglin) and passive/animal mobs (cow, pig, chicken, sheep, rabbit, horse, donkey, llama, goat, fox, wolf). The SMELT directive MUST include raw meat types (beef, porkchop, chicken, mutton, rabbit, cod, salmon, potato) in addition to ore/material options.

#### Scenario: Firing a directive with visual feedback
- GIVEN the directive panel is visible and a bot is selected
- WHEN the user selects a directive from the dropdown and submits it with parameters
- THEN the directive row MUST display gold coloring while in-flight
- AND the directive row MUST turn green on success or red on error

### Requirement: Enchantment Directive UI
The ENCHANT directive form MUST provide a searchable dropdown populated from GET /api/enchantments (polled every 30 seconds). The dropdown shows each enchantment's ID, max level, XP cost per level, and source badge (vanilla vs. discovered). A level input constrains to 1..max_level. When no specific enchantment is selected, a random tier selector (Basic/Mid/Max) is shown as fallback. The form calculates and displays estimated XP cost.

#### Scenario: Selecting a specific enchantment
- GIVEN the ENCHANT directive is selected
- WHEN the user searches for "sharpness" in the enchantment dropdown
- THEN matching enchantments are filtered and displayed with max level and cost info
- AND selecting "sharpness" sets the enchantment field and constrains the level input to 1-5
- AND the estimated XP cost updates to show (level x cost_per_level)

#### Scenario: Random enchantment fallback
- GIVEN the ENCHANT directive is selected
- WHEN no specific enchantment is chosen
- THEN the form shows a random tier selector with options: Basic (1-8), Mid (9-20), Max (21-30)
- AND the XP cost displays the tier's level cost

### Requirement: Position Picker Buttons
Directive parameters with `use_bot_pos: true` MUST display quick-fill buttons for each bot's current position and each online player's position. Bot buttons use the bot's theme color; player buttons use magenta.

#### Scenario: Fill coordinates from player position
- GIVEN a WIDE_SEARCH directive form is open with x, y, z fields
- WHEN the user clicks a player position button
- THEN the x, y, z fields are populated with the player's current coordinates

### Requirement: Coordinated Search
The directive panel MUST provide a coordinated search section for WIDE_SEARCH directives. Users select multiple bots via checkboxes (with All/None toggles), then click "Search with N bots" to send parallel WIDE_SEARCH directives with correct bot_index and bot_count values.

#### Scenario: Coordinated search across 3 bots
- GIVEN a WIDE_SEARCH directive form is open with target "diamond_ore"
- WHEN the user selects 3 bots and clicks "Search with 3 bots"
- THEN 3 WIDE_SEARCH directives are sent, each with the same target and center
- AND bot_index is 0, 1, 2 respectively and bot_count is 3 for all three

### Requirement: Directive Descriptions and Hints
Each directive type MUST display a description explaining what it does. Individual parameters MUST show hint text explaining their purpose. Dict-type parameters with options MUST render as labeled dropdowns.

#### Scenario: WIDE_SEARCH form shows helpful labels
- GIVEN the WIDE_SEARCH directive is selected
- WHEN the form renders
- THEN the description explains expanding-cube search with parallel bot support
- AND the "Max search radius" dropdown shows labels like "512 blocks (default)"
- AND the search target field shows a hint about fuzzy matching

### Requirement: Store All Button
The container panel on the world map MUST include a "Store All" button alongside existing container actions. Clicking it sends a STORE_ALL directive for the selected bot.

#### Scenario: Store All from container panel
- GIVEN a bot is selected and the container panel is visible on the map
- WHEN the user clicks the "Store All" button
- THEN a STORE_ALL directive is sent via POST /api/directive for the selected bot
- AND the button provides visual feedback (color change) on success or error

### Requirement: Data Browser
The data browser MUST provide tabbed views for:

| Tab | Data Source | Features |
|-----|-------------|----------|
| Memories | /api/bots/{name}/memories | Category filtering, decay scores, per-memory delete |
| Tasks | /api/tasks | Status coloring, assignee display |
| Transmute | /api/transmute | Item list with XP costs |
| Enchantments | /api/enchantments | Searchable list with max levels, costs, source badges |
| Containers | /api/containers | Expandable with live contents |
| Waypoints | /api/waypoints | Name, coordinates, dimension |

#### Scenario: Browsing data tabs
- GIVEN the data browser is visible
- WHEN the user selects the Memories tab
- THEN the browser MUST display memories from /api/bots/{name}/memories with category filtering and decay scores
- AND each memory MUST have a delete option

### Requirement: Event Log
The event log MUST display a scrolling stream of agent events with timestamps and color-coded event types. The log MUST NOT auto-scroll — the user controls scroll position.

#### Scenario: Event log scroll behavior
- GIVEN the event log is displaying events
- WHEN new events arrive
- THEN the log MUST NOT auto-scroll to the latest event
- AND the user MUST retain control of the scroll position

### Requirement: Bot Detail
When a bot is selected, the detail panel MUST show full inventory grid, nearby entities with distances, action results, and chat history.

#### Scenario: Viewing bot detail
- GIVEN the dashboard is connected and bots are online
- WHEN the user selects a bot
- THEN the detail panel MUST display the bot's full inventory grid
- AND the detail panel MUST display nearby entities with distances
- AND the detail panel MUST display action results and chat history

### Requirement: Glasses Listener Isolation

The glasses endpoint MUST be served from a **second FastAPI app on its own
listener** in the same process, bound to a separate port (5001), and MUST NOT
be added to the dashboard app on port 5000. That listener MUST serve only
`GET /api/glasses/status`: every other path MUST be 404, including every
dashboard route.

The glasses read carries **no token**: the feed is non-secret by spec and
cluster NetworkPolicy is not relied on, so a read token was ruled not worth
it in phase 1. The separation of listeners is what keeps the POST routes away
from the bridge; the bridge reaches the ClusterIP and cluster DNS directly.

Port 5000 and its ClusterIP Service are not changed. A separate ClusterIP
Service (`aibot-glasses:5001`) fronts the glasses listener; adding it is a
manifest edit, applying it is the lead's.

#### Scenario: A dashboard route on the glasses port is not found
- **WHEN** `GET /api/command`, `POST /api/command` or any other dashboard
  path is requested on the glasses listener
- **THEN** the answer is 404

#### Scenario: The read needs no credentials
- **WHEN** `GET /api/glasses/status` is requested with no `Authorization`
  header
- **THEN** the answer is 200 with the specified JSON, not 401

#### Scenario: The dashboard listener is untouched
- **WHEN** the glasses listener is added
- **THEN** port 5000 answers exactly as before, with no glasses route on it

### Requirement: Glasses Status Body

`GET /api/glasses/status` MUST return:

- `status_line` — a one-line human summary (server state, players, bots).
- `server` — `{up: bool, players: [name, ...]}`. `up` is whether the mod
  status call succeeded in this cache window; `players` comes from
  `api.players()` as the sorted list of names, at most 5 — see
  "Response Size Is Bounded".
- `bots` — one entry per running bot: `name`, `task` (plan instruction,
  empty when none, capped at 200 characters), `state` (`busy` when a plan
  is active, else `idle`), `since` (when `task` last changed),
  `pos{x,y,z,dim}`, `time_of_day`,
  `sees{blocks,mobs,players}` (each capped to 5 entries: blocks are
  `[{block, count}]`, mobs grouped by type, players a copy of the capped
  server list), `view_text` (at most 300 characters),
  `inventory[{item,count}]`
  (at most 16 items),
  `inventory_ok` (the pushed per-bot flag: the newest observe tick's
  inventory read succeeded), `inventory_ts` (epoch seconds of that bot's
  last successful tick read, `null` before one) — read from the pushed
  snapshot `shared_state.snapshot()["bots"][name]` (`inventory`,
  `inventory_ok`, `inventory_ts`).
- `alerts` — a list, empty in phase 1.
- `age_s` — seconds since the bot data in this response was last read
  successfully: this call's time minus the older of the glance read time and
  the last successful inventory read time (`0` or a few seconds on a normal
  call; > the TTL when the last read failed). With no bots the inventory read
  time is the server read time, so `age_s` is the glance age. `null` when no
  read has ever succeeded.
- `inventory_ok` — the aggregate of the pushed per-bot `inventory_ok`
  flags: `false` when any bot's newest push has it false, `true` otherwise
  (see below).

`inventory` MUST list the items the bot **carries** (the `api.inventory(bot)`
read, NOT `effective_inventory` — vault stock is not included), sorted by
`count` descending then `item` ascending (so the order is deterministic),
with `item` the namespaced item id the mod reports
(`minecraft:cobblestone`) and `count` the carried stack total across slots for
that item (stacks of the same item merged into one row). The source is the
value `_observe` already pushes into the dashboard snapshot each observe tick
(`inventory` field of `shared_state.snapshot()["bots"][name]`); the endpoint
adds no mod call for it and reuses that pushed value; the endpoint's 30 s TTL
("Live Reads Are Cached And Reuse Observe Data") applies to its own live
reads, not to this pushed value. The keys are `item` and `count` — the
snapshot row's other fields (`slot`, `display_name`, `max_stack_size`,
`durability`) are stripped by the observe tick when it builds the push. `inventory` is required
alongside the glance (`server`) and `view_text` data; `containers[]`,
`map_png_url` and `actions` belong to a later phase and are absent in phase 1.

**Who owns the last good inventory and the time stamp.** The observe tick
(owner), not the endpoint. The pushed snapshot carries `inventory`, the
stripped list, and `inventory_ok`:

- when the tick's `api.inventory` read succeeds, `inventory` is that read's
  carried stock, `inventory_ok` is `true` and `inventory_ts` is the read time;
- when it fails, the tick pushes its last good list (`inventory`, the one from
  its last successful read) or `[]` when no read has succeeded yet (in memory
  only: the tick keeps no last good list across a process restart), with
  `inventory_ok` `false` and `inventory_ts` unchanged (`null` before the first
  success). The three values are carried in one immutable dict — a new
  `{"inventory": ..., "inventory_ok": ..., "inventory_ts": ...}` mapping is
  built per push and swapped into the bot's snapshot entry in one assignment,
  never mutated in place — so one response shows either the whole old triple
  or the whole new one, never the new flag with the old list.

The endpoint takes the pushed triple as it is — it never publishes an empty
placeholder (a `[]` it shows is the tick's `[]` with `inventory_ok` false),
keeps no inventory list of its own, and makes no inventory read (the snapshot
value has no TTL of its own; it is as fresh as the last observe tick). The
time is the push's: the snapshot carries `inventory_ts` per bot (epoch seconds
of that bot's last successful tick read, `null` before one), and the top-level
`age_s` is this call's `time.time()` minus the older of the two read times:
the oldest `inventory_ts` among the bots' entries (bots with a null
`inventory_ts` count as never successful), or the call time minus the server
read time when there are no bots; `null` when no read has ever succeeded. Both
read times are `time.time()` epoch seconds taken in the same process (the
observe tick and the glasses listener run in one Python process), so before
any tick success the older read time is the glance read time. The top-level
`inventory_ok` is the aggregate of the pushed per-bot
`inventory_ok` flags: `false` when any bot's newest tick push has it false,
`true` otherwise. A failed tick read is not cached as a value: the next tick
reads again.

There MUST be no `actions[]` in phase 1 (actions go through the lead), and no
`benchmark` field.

The response MUST NOT contain secrets, tokens, API keys or internal hostnames
(no `*.svc.cluster.local`, no cluster IPs).

#### Scenario: State is derived, not tracked
- **WHEN** a bot has an active plan
- **THEN** `state` is `busy`
- **AND** when it has no plan, `state` is `idle`
- **AND** the runner gains no new bookkeeping for this

#### Scenario: Since survives until restart only
- **WHEN** a bot's task changes
- **THEN** `since` is the in-memory time that change was seen
- **AND** after a process restart, `since` may be null (spec'd, not a bug)

#### Scenario: A bot between two tasks still appears
- **WHEN** a bot has finished one task and has no plan yet
- **THEN** its entry appears with `task` empty and its last known `pos`,
  `sees` and `inventory`
- **AND** it does not vanish from `bots[]`

#### Scenario: No secrets in the payload
- **WHEN** the endpoint is called
- **THEN** the serialised body contains no token, key or `.svc.cluster.local`
  string

#### Scenario: Inventory lists the bot's items, most first
- **WHEN** a bot's pushed snapshot holds 64 cobblestone (one stack of 40 and
  one of 24) and 14 iron ingots
- **THEN** its `inventory` is
  `[{"item": "minecraft:cobblestone", "count": 64}, {"item": "minecraft:iron_ingot", "count": 14}]`
- **AND** the rows carry only `item` and `count`
- **AND** the same held items render in the same order on every call

#### Scenario: Inventory is carried stock, not effective holdings
- **WHEN** a bot carries 10 cobblestone and holds 32 more in its vault
- **THEN** its `inventory` shows `minecraft:cobblestone` with `count` 10
- **AND** no vault stock appears in `inventory`

#### Scenario: Inventory failure is not an empty list
- **WHEN** the observe tick's inventory read for a bot fails
- **THEN** when the tick has a last good list, it pushes that list with
  `inventory_ok` false, and the endpoint serves it, never replacing it with
  `[]`
- **AND** the endpoint's `age_s` keeps counting from the last successful
  read: once that is more than the TTL ago it is greater than the TTL
- **AND** the failure is not cached as a value; the next observe tick reads
  again
- **AND** when the tick has no last good list (before any read has succeeded,
  including a failed first read after a restart), it pushes `[]` with
  `inventory_ok` false, and the endpoint serves `[]` with `inventory_ok`
  false; before any read has succeeded `age_s` is `null`

#### Scenario: The screen order is glance, view, inventory first
- **WHEN** the phase 1 payload is assembled
- **THEN** `status_line` and `server` (glance), each bot's `view_text`, and
  each bot's `inventory` are all present
- **AND** `bots[]` carry no `map_png_url`, there is no top-level
  `containers[]`, and there is no `actions[]` or `benchmark` field

### Requirement: View Text Answers First

`view_text` MUST be at most 300 characters, MUST lead with the answer (what
the bot is doing or what is most salient), and MUST be truncated
deterministically: the same inputs produce the same string, and truncation
never depends on timing, dict iteration order or wall-clock.

#### Scenario: Long observation is capped at 300
- **WHEN** the assembled view is longer than 300 characters
- **THEN** the returned `view_text` is exactly 300 characters or fewer
- **AND** calling twice with the same snapshot returns the identical string

#### Scenario: The answer is not truncated away
- **WHEN** the view is truncated
- **THEN** the first sentence (the answer) is preserved whole, and the cut
  falls in the detail that follows

### Requirement: Mod Unreachable Is A State, Not An Error

If the mod API is unreachable, empty or slow, the endpoint MUST still answer
200 with `server.up` false and whatever bots the agent still holds, rather
than raising (no 500).

#### Scenario: Mod down yields up=false
- **WHEN** the mod status call raises or times out
- **THEN** the response is 200 with `server.up == false`
- **AND** `bots[]` is whatever the snapshot holds, possibly empty

#### Scenario: Empty bot list is valid
- **WHEN** no bots are running
- **THEN** the response is 200 with `bots == []` and a `status_line` that
  says so

### Requirement: Always Under One Second

Every request to the glasses endpoint MUST be answered in under 1 s, always.
The handler MUST serve the last cached per-bot snapshot and MUST NOT block on
a live refresh: any refresh it performs MUST be bounded (0.8 s per mod call)
and MUST run concurrently or off the request path. When a refresh times out or
fails, the response MUST carry the stale value **with its age** in the
top-level `age_s` field (seconds since the last successful read; see "Glasses
Status Body") and `server.up` false, and MUST still answer in under 1 s. The
bridge's own client timeout is 3 s and caches 30 s, so a slow response is a
failure the glasses show.

#### Scenario: A hanging mod still answers fast
- **WHEN** the mod status call hangs past the 0.8 s bound
- **THEN** the response is 200 in under 1 s
- **AND** it carries the stale snapshot with `server.up == false`
- **AND** `age_s` is a number giving the age of the stale data

#### Scenario: A cold cache answers fast too
- **WHEN** the endpoint is called with no cached snapshot at all and the mod
  is slow
- **THEN** the response is still in under 1 s, with an empty or partially
  filled body and `server.up == false`, never a block

#### Scenario: A healthy mod is answered from fresh data
- **WHEN** the mod answers within the 0.8 s bound
- **THEN** the response is in under 1 s and `server.up` is true

### Requirement: Live Reads Are Cached And Reuse Observe Data

Live reads the endpoint needs MUST be cached per bot with a short TTL (30 s),
so a glasses refresh loop cannot multiply mod calls. `sees.blocks` MUST reuse
the blocks the observe loop already fetches (top few by count) and MUST NOT
add a new mod call for blocks. The inventory list, its last-good carry and
its time stamp are owned by the observe tick (see "Glasses Status Body"): the
endpoint reuses the `api.inventory` value `_observe` already pushes into the
dashboard snapshot each tick and MUST NOT add a new mod call for inventory
(and MUST NOT use `effective_inventory`); the endpoint's own 30 s TTL applies
to its live reads only (status and players). `shared_state`'s server snapshot
MUST NOT be wired.

#### Scenario: Repeated refresh inside the TTL makes one read
- **WHEN** the endpoint is called twice within the TTL for the same bot
- **THEN** the mod is read once and the second call is served from cache

#### Scenario: The cache expires
- **WHEN** the TTL has passed
- **THEN** the next call reads the mod again

#### Scenario: A failed cached read does not stick
- **WHEN** a live read fails
- **THEN** the failure is not cached as a value; the next call after the
  TTL retries

#### Scenario: Blocks add no new mod call
- **WHEN** the endpoint assembles `sees.blocks`
- **THEN** the values come from the blocks the observe loop already fetched
  on this bot's last tick (retained, top few by count)
- **AND** no blocks request, `find_blocks` call or new observe tick is issued

#### Scenario: Inventory adds no new mod call
- **WHEN** the endpoint assembles `bots[].inventory`
- **THEN** the values come from the `api.inventory` value `_observe` pushed
  into the dashboard snapshot on this bot's last tick (its carried stock, not
  `effective_inventory`)
- **AND** the `api.inventory` and `api.effective_inventory` call counts do
  not rise (task 4.9)

#### Scenario: The newest observe tick wins
- **WHEN** the observe loop has fetched a fresh block list since the endpoint
  last read it
- **THEN** the endpoint serves the newest retained list, not a stale copy

### Requirement: Response Size Is Bounded

A glasses screen on a phone link polls this endpoint, so the whole response
MUST stay small: the serialised JSON body (compact, UTF-8) MUST be at most
16,384 bytes for 5 bots, and every list or string field MUST have a fixed
cap so no snapshot can grow the body without bound.

`sees.mobs` MUST be grouped by entity type with a count — `[{type, count}]`
sorted count descending then type ascending, at most 5 entries — NOT the
unbounded per-entity list. This is a behaviour change from the per-entity
`{type, name}` rows the feed emitted before this bound: the per-entity `name`
is dropped and only the type and its count remain (noted in the proposal).
`sees.blocks` MUST be `[{block, count}]`, at most 5 entries, sorted count
descending then block id ascending. `sees.players` and
`server.players` MUST be at most 5 names, sorted. `inventory` MUST be at most
16 items (sorted count descending then item ascending, as above). `task` MUST
be capped at 200 characters. `view_text` is capped at 300 (see "View Text
Answers First"). `alerts` is a list that is empty in phase 1. No other
variable-length list may appear in the payload beyond `bots[]` (one entry per
running bot), `server.players`, and the three capped `sees` lists and the
capped `inventory`.

#### Scenario: Mobs are grouped by type with a count
- **WHEN** the observe tick's entity list holds 50 zombies and 3 skeletons
- **THEN** `sees.mobs` is `[{"type": "zombie", "count": 50}, {"type": "skeleton", "count": 3}]`
- **AND** the entries carry only `type` and `count`, sorted count descending
  then type ascending

#### Scenario: A crowded snapshot stays under the size bound
- **WHEN** 5 bots each hold a snapshot with 60+ mobs (50 of one type), 200
  retained blocks, 40 online players, a 40-item inventory and a 1000-char
  task
- **THEN** the compact JSON body is at most 16,384 bytes
- **AND** `len(sees.mobs) <= 5`, `len(sees.blocks) <= 5`,
  `len(sees.players) <= 5`, `len(server.players) <= 5`,
  `len(inventory) <= 16`, `len(task) <= 200` and `len(view_text) <= 300`
  for every bot

#### Scenario: Unbounded lists are capped, not truncated silently
- **WHEN** a bot sees 40 distinct mob types or carries 40 distinct items
- **THEN** only the top 5 (mobs, blocks) or top 16 (inventory) are listed
- **AND** the same inputs produce the same order on every call

### Requirement: Glasses Feed On The Tailnet

The glasses listener MUST be reachable from the tailnet at
`http://aibot-glasses:5001/api/glasses/status` (prod) and
`http://aibot-glasses-test:5001/api/glasses/status` (test), each as its own
tailnet device, through the `aibot-glasses` Service carrying the
`tailscale.com/expose: "true"` and `tailscale.com/hostname` annotations used
by the other exposed Services in these namespaces.

That tailnet device MUST expose **only port 5001** of the glasses listener:
the Service fronts only port 5001 (no port 5000), so the dashboard is not
reachable through this device. The dashboard's own tailnet device (port 5000)
is unchanged.

The tailnet hostnames MUST differ between prod and test
(`aibot-glasses` for prod, `aibot-glasses-test` for test) and MUST NOT be the
dashboard's hostnames (`aibot-dashboard`, `aibot-dashboard-test`). The
hostname annotation MUST be carried per namespace in the manifest so that
applying one namespace's manifest cannot rename the other's device.

The glasses app, its routes, its body and its timing are not changed by this
exposure: the feed keeps serving only `GET /api/glasses/status` and returns
404 for every other path, including every dashboard route. The feed carries
no token (see "Glasses Listener Isolation").

#### Scenario: The feed answers over the tailnet
- **WHEN** `GET http://aibot-glasses:5001/api/glasses/status` (prod) or
  `GET http://aibot-glasses-test:5001/api/glasses/status` (test) is requested
  from the tailnet
- **THEN** the answer is the glasses status body (200), as from the
  ClusterIP Service

#### Scenario: Any other path on the feed's device is not found
- **WHEN** `GET /api/command`, `POST /api/command` or any other non-glasses
  path is requested on port 5001 of the feed's tailnet device
- **THEN** the answer is 404

#### Scenario: The dashboard is not reachable through this device
- **WHEN** the exposed Service is inspected
- **THEN** its only port is 5001 and port 5000 is not exposed on it

#### Scenario: Prod and test use distinct tailnet hostnames
- **WHEN** the prod and test `aibot-glasses` Services are inspected
- **THEN** their `tailscale.com/hostname` annotations are `aibot-glasses` and
  `aibot-glasses-test`, neither of which is a dashboard hostname

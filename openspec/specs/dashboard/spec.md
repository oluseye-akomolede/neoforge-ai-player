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
be added to the dashboard app on port 5000. That listener MUST serve exactly
two named routes: `GET /api/glasses/status` (the feed) and
`POST /api/glasses/command` (the command route, see "Glasses Command Route"
— the only authenticated route on the glasses port). Every other path MUST be
404, including every dashboard route.

The glasses read carry **no token**: the feed is non-secret by spec and
cluster NetworkPolicy is not relied on, so a read token was ruled not worth
it in phase 1. The separation of listeners is what keeps the POST routes away
from the bridge; the bridge reaches the ClusterIP and cluster DNS directly.
The command route is the one exception, and it carries its own bearer key.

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

#### Scenario: Only the two glasses routes exist on port 5001
- **WHEN** the glasses app's registered routes are inspected
- **THEN** the named routes are `GET /api/glasses/status` and
  `POST /api/glasses/command` (plus the 404 catch-all)
- **AND** `POST /api/glasses/status`, `GET /api/glasses/command`,
  `PUT`, `PATCH` or `DELETE` on `/api/glasses/command`, and every dashboard
  path answer 404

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
  `inventory_ok`, `inventory_ts`), and — **only when the bot has a plan**
  (see "Plan Detail On The Glasses Status Body") — `plan`, an object
  `{step, done, total, events[]}`.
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

The `plan` object MUST be present on a bot's entry **only when that bot has a
plan to report** (see "Plan Detail On The Glasses Status Body"): a bot whose
snapshot holds no active plan and that has no plan event younger than
`PLAN_ACTIVE_S` (900 s) MUST NOT carry a `plan` key at all — its entry is
exactly the entry described above. The `plan` object is additive: no field
above changes shape or meaning when it is present.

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

#### Scenario: A busy bot carries a plan block, an idle bot does not
- **WHEN** one bot has an active plan and another has none and no recent plan
  event
- **THEN** the busy bot's entry has `plan: {step, done, total, events}`
- **AND** the idle bot's entry has no `plan` key
- **AND** every other field of both entries is as specified above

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
MUST NOT be wired. The plan block (see "Plan Detail On The Glasses Status
Body") MUST reuse the pushed snapshot's plan fields and the `shared_state`
event ring; it MUST NOT add a mod call and MUST NOT add a new runner field.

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

#### Scenario: The plan block adds no mod call
- **WHEN** the endpoint assembles a busy bot's `plan` block
- **THEN** every value comes from the pushed snapshot's plan fields and the
  `shared_state` event ring
- **AND** the mod call counts (`status`, `players`, `inventory`, `blocks`,
  `entities`) are the same with and without a `plan` block

### Requirement: Response Size Is Bounded

A glasses screen on a phone link polls this endpoint, so the whole response
MUST stay small: the serialised JSON body (compact, UTF-8) MUST be at most
**24,576** bytes for 5 bots (it was 16,384 before the `plan` block was added;
the crowded-snapshot worst case with the plan block is measured against that
bound in the tests, see
the proposal), and every list or string field MUST have a fixed cap so no
snapshot can grow the body without bound.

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
Answers First"). `alerts` is a list that is empty in phase 1. Each bot's
`plan.step` MUST be capped at 300 characters, `plan.events` MUST hold at
most 3 entries, and each `plan.events[].text` MUST be capped at 300
characters. No other variable-length list may appear in the payload beyond
`bots[]` (one entry per running bot), `server.players`, the three capped
`sees` lists, the capped `inventory`, and the capped `plan.events` list.

#### Scenario: Mobs are grouped by type with a count
- **WHEN** the observe tick's entity list holds 50 zombies and 3 skeletons
- **THEN** `sees.mobs` is `[{"type": "zombie", "count": 50}, {"type": "skeleton", "count": 3}]`
- **AND** the entries carry only `type` and `count`, sorted count descending
  then type ascending

#### Scenario: A crowded snapshot stays under the size bound
- **WHEN** 5 bots each hold a snapshot with 60+ mobs (50 of one type), 200
  retained blocks, 40 online players, a 40-item inventory, a 1000-char task
  and three plan events with 300-char texts that need JSON escaping
- **THEN** the compact JSON body is at most 24,576 bytes
- **AND** `len(sees.mobs) <= 5`, `len(sees.blocks) <= 5`,
  `len(sees.players) <= 5`, `len(server.players) <= 5`,
  `len(inventory) <= 16`, `len(task) <= 200` and `len(view_text) <= 300`
  for every bot
- **AND** `len(plan.step) <= 300`, `len(plan.events) <= 3` and
  `len(plan.events[i].text) <= 300` for every bot that has a `plan`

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
is unchanged. The same device therefore carries the command route at
`http://aibot-glasses:5001/api/glasses/command` (prod) and
`http://aibot-glasses-test:5001/api/glasses/command` (test); the command
route is authenticated with the bearer key (see "Glasses Command Route") and
uses the same TLS-less channel as the feed; the bearer key is the guard, and
the tailnet is the trust boundary the owner already uses for the feed.

The tailnet hostnames MUST differ between prod and test
(`aibot-glasses` for prod, `aibot-glasses-test` for test) and MUST NOT be the
dashboard's hostnames (`aibot-dashboard`, `aibot-dashboard-test`). The
hostname annotation MUST be carried per namespace in the manifest so that
applying one namespace's manifest cannot rename the other's device.

The glasses app's routes, body and timing are not changed by this exposure:
the device serves exactly `GET /api/glasses/status` (tokenless feed) and
`POST /api/glasses/command` (bearer-keyed command), and returns 404 for
every other path, including every dashboard route.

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

#### Scenario: The command route is reachable on the same device only with the key
- **WHEN** `POST http://aibot-glasses:5001/api/glasses/command` is requested
  from the tailnet without a valid `Authorization: Bearer` key
- **THEN** the answer is 401 `unauthorized`, or 503 `not_configured` when no
  key is configured on the agent

#### Scenario: The dashboard is not reachable through this device
- **WHEN** the exposed Service is inspected
- **THEN** its only port is 5001 and port 5000 is not exposed on it

#### Scenario: Prod and test use distinct tailnet hostnames
- **WHEN** the prod and test `aibot-glasses` Services are inspected
- **THEN** their `tailscale.com/hostname` annotations are `aibot-glasses` and
  `aibot-glasses-test`, neither of which is a dashboard hostname

### Requirement: Glasses Command Route

The glasses listener MUST accept `POST /api/glasses/command` on port 5001.
The request body MUST be a JSON object `{"bot": "<name>", "text":
"<command>"}`; additional fields MUST be ignored. `text` MUST be trimmed of
leading and trailing whitespace and MUST be 1 to 300 characters after
trimming. `bot` MUST be a non-empty string naming a bot present in the shared
snapshot. The command MUST be routed through the same planner pipeline the
dashboard command uses — `system_chat(bot, "[glasses] <text>", "gold")`
followed by `inject_chat(bot, "glasses", text)` — with sender `glasses`, a
non-bot sender the agent treats as an ordinary instruction for the addressed
bot (L3 orchestrator when enabled for that bot, classic planner otherwise).
The route MUST push the shared-state event `{type: "command_sent", bot,
message: text[:120], source: "glasses"}` on success. It MUST NOT add a new
mod endpoint and MUST NOT change the dashboard's `POST /api/command`.

The route MUST be authenticated with a bearer key read from the environment
variable `GLASSES_COMMAND_KEY`, supplied by the Kubernetes Secret
`aibot-glasses-command`, key `GLASSES_COMMAND_KEY`, in the agent's namespace
(`minecraft-test` for test, `minecraft` for prod), referenced in the agent
Deployment with `valueFrom.secretKeyRef` and `optional: true`. The key value
MUST NOT appear in git, logs, events, the status body, any response, or any
queue message.

**Order of checks and responses.**

- With `GLASSES_COMMAND_KEY` unset or empty the route MUST answer 503
  `{"ok": false, "status": "not_configured"}` — fail closed; it MUST NOT
  answer 401 in that state.
- Otherwise the `Authorization` header is checked **before the body is
  read**: a missing, malformed or wrong `Bearer <key>` MUST answer 401
  `{"ok": false, "status": "unauthorized"}`. The comparison MUST be
  constant-time; the response MUST NOT echo the key.
- A valid key with a body that is not a JSON object, a missing or unknown
  `bot`, or a `text` that is empty after trimming or longer than 300
  characters MUST answer 400 `{"ok": false, "status": "bad_request",
  "error": "<short reason>"}`. The reason MUST NOT echo the key or the whole
  command text.
- When the agent is not connected (`_api_module is None`), or the send raises
  or does not finish within `COMMAND_BOUND_S` (3.0 s, below the client's 5 s
  timeout), the route MUST answer 503 `{"ok": false, "status":
  "agent_unavailable", "detail": "send unconfirmed"}` (the command may still
  land).
- Success is 200 `{"ok": true, "status": "sent_to_planner", "bot": "<name>"}`.
  A successful response means the text was handed to the planner pipeline,
  not that a plan exists yet (planner acceptance is asynchronous, as for the
  dashboard).
- Any unexpected exception in the handler MUST be caught and answered 503
  `agent_unavailable`; the handler MUST NOT raise into the web server.

The response bodies are the samples in
`openspec/changes/glasses-voice-command/samples/` (request
`command-request.json`; responses `command-200.json`, `command-400.json`,
`command-401.json`, `command-503-not-configured.json`,
`command-503-agent-unavailable.json`; the status body with and without a
plan block: `status-busy-plan.json`, `status-idle.json`).

#### Scenario: A valid command reaches the planner as a glasses instruction
- **WHEN** `GLASSES_COMMAND_KEY` is set and `POST /api/glasses/command` is
  sent with `Authorization: Bearer <key>` and
  `{"bot": "alice", "text": "  mine eight oak logs  "}`
- **THEN** the answer is 200 `{"ok": true, "status": "sent_to_planner", "bot": "alice"}`
- **AND** `system_chat` is called with `("alice", "[glasses] mine eight oak logs", "gold")`
- **AND** `inject_chat` is called with `("alice", "glasses", "mine eight oak logs")`, after `system_chat`
- **AND** the event ring gains `{"type": "command_sent", "bot": "alice", "message": "mine eight oak logs", "source": "glasses"}`

#### Scenario: A wrong or missing key is rejected before the body is read
- **WHEN** `GLASSES_COMMAND_KEY` is set and the request has no `Authorization`
  header, a non-Bearer scheme, or a different key
- **THEN** the answer is 401 `{"ok": false, "status": "unauthorized"}`
- **AND** neither `system_chat` nor `inject_chat` is called, and no event is
  pushed
- **AND** the same 401 is answered even when the body is malformed

#### Scenario: An unset key fails closed
- **WHEN** `GLASSES_COMMAND_KEY` is unset or empty and any request is sent to
  `POST /api/glasses/command`
- **THEN** the answer is 503 `{"ok": false, "status": "not_configured"}`
- **AND** it is not 401, and nothing is sent to the bot

#### Scenario: Bad input is a 400 and nothing is sent
- **WHEN** a validly authenticated request carries a non-object body, lacks
  `bot` or `text`, names a bot not in the snapshot, has text that is empty or
  whitespace only after trimming, or text longer than 300 characters after
  trimming
- **THEN** the answer is 400 `{"ok": false, "status": "bad_request", "error": "<short reason>"}`
- **AND** neither `system_chat` nor `inject_chat` is called
- **AND** a 300-character text (after trim) is accepted and sent; 301 is not

#### Scenario: The agent is not connected
- **WHEN** the key is valid but the agent api is not connected, the send
  raises, or the send does not finish within `COMMAND_BOUND_S`
- **THEN** the answer is 503 `{"ok": false, "status": "agent_unavailable", "detail": "send unconfirmed"}`
- **AND** the handler returns without raising into the server within the bound

#### Scenario: The key never appears in any output
- **WHEN** the command route is called with a valid key and the response and
  the event ring are inspected
- **THEN** neither contains the key value
- **AND** no log line written by the route contains the key value

#### Scenario: The command route is not on the dashboard listener
- **WHEN** the dashboard app (port 5000, `agent/dashboard/server.py`) is
  inspected
- **THEN** it registers no `/api/glasses/command` route
- **AND** `POST /api/command` on port 5000 behaves exactly as before

#### Scenario: The Secret is referenced by name only
- **WHEN** `deploy/agent-deployment.yaml` is inspected
- **THEN** the `agent` container has an env entry `GLASSES_COMMAND_KEY` from
  `secretKeyRef` `{name: aibot-glasses-command, key: GLASSES_COMMAND_KEY,
  optional: true}`
- **AND** no secret value is present in any tracked file

### Requirement: Plan Detail On The Glasses Status Body

For a bot that has a plan to report, its entry in `GET /api/glasses/status`
MUST carry a `plan` object:

- `step` — the current step (short), at most 300 characters; for the classic
  planner it is `plan.steps[plan.step_idx]`; for the L3 plan it is the
  `description` of the subtask most recently started by an `l3_subtask_start`
  event since the latest `l3_plan_created`; empty string before the first
  `l3_subtask_start`.
- `done` — the number of completed steps of this plan: `plan.step_idx` for
  the classic planner; for the L3 plan the count of `l3_subtask_done` events
  with `ok: true` since the latest `l3_plan_created`.
- `total` — `len(plan.steps)` for the classic planner; the number of
  `subtasks` in the latest `l3_plan_created` for the L3 plan (0 before that
  event arrives).
- `events` — at most 3 recent plan events for this bot, newest first, each
  `{type, text, ts}` with `type` one of `started | step_done | failed |
  finished`, `text` at most 300 characters, `ts` the event's own timestamp.

The `plan` block MUST be present only when the bot is `busy` (a plan is
active by the existing rule) or the bot's latest plan event is younger than
`PLAN_ACTIVE_S` (900 s), whether that event is terminal (`finished`,
`failed`) or not. A terminal event therefore lingers for the same 900 s
window as a non-terminal one. A bot with no active plan and no plan event
younger than that MUST have no `plan` key.

The events are read from the `shared_state` event ring (last 200 events,
each a dict carrying `type` and `ts`; bot-tagged events carry `bot`, and
readers MUST use `.get("bot")` because some ring entries are not bot-tagged)
through a read-only helper; no new mod call and no new runner bookkeeping is
added. The mapping from agent event to glasses event is:

| agent event | `type` | `text` |
|---|---|---|
| `l3_plan_dispatched` | `started` | `Started: <instruction>` (listed when no `l3_plan_created` for this bot is in the ring) |
| `l3_plan_created` | `started` | `Plan: <task> (<n> steps)` |
| `plan_created` | `started` | `Plan: <instruction> (<n> steps)` |
| `l3_subtask_done` ok true | `step_done` | `Step <id> done` |
| `l3_subtask_done` ok false | `failed` | `Step <id> failed: <error>` |
| `step_done` | `step_done` | `Step <progress> done: <completed>` |
| `l3_plan_declined` | `failed` | `Declined (<kind>): <reason>` |
| `l3_plan_error` | `failed` | `Error: <error>` |
| `l3_plan_finalized` | `finished` (status `complete` or `cancelled`) / `failed` (other) | `Finished: <status> (<done>/<total> steps done)` / `Failed: <status> (<done>/<total> steps done)` — `<done>` and `<total>` are the block's own `done` and `total` as defined above (the event carries only `status` and `subtask_count`) |
| `plan_complete` | `finished` | `Finished: complete (<steps> steps done)` |
| `goal_done_by_script` | `finished` | `Finished by script` |

`l3_subtask_start` is not listed as an event of its own (the current step is
`plan.step`). Texts longer than 300 characters MUST be cut on a word
boundary and end with `…`; the ellipsis counts inside the 300, so the whole
string is at most 300 characters including it. The same inputs MUST produce
the same `plan` object on every call (deterministic order: `events` newest
first).

#### Scenario: A busy L3 bot shows its step, progress and recent events
- **WHEN** a bot has pushed `l3_plan_created` (3 subtasks, ids 1..3),
  `l3_subtask_start` (id 1), `l3_subtask_done` (id 1, ok true) and
  `l3_subtask_start` (id 2), and its snapshot plan instruction is non-empty
- **THEN** its entry has `plan.step` = subtask 2's description, `plan.done` = 1,
  `plan.total` = 3
- **AND** `plan.events` (newest first) is `step_done` "Step 1 done", then
  `started` "Plan: <task> (3 steps)"
- **AND** the classic `task` and `state: "busy"` fields are unchanged

#### Scenario: A classic plan bot shows its current step and progress
- **WHEN** a bot's snapshot plan is `{instruction: "Mine stone", steps:
  ["MINE stone", "RETURN home"], step_idx: 1}` with a `step_done` event
  `{completed: "MINE stone", progress: "1/2"}`
- **THEN** `plan.step` is `"RETURN home"`, `plan.done` is 1, `plan.total` is 2
- **AND** `plan.events[0]` is `{"type": "step_done", "text": "Step 1/2 done: MINE stone", "ts": ...}`

#### Scenario: A finished plan lingers briefly, then the bot is idle
- **WHEN** a bot's latest plan event is `l3_plan_finalized` with status
  `complete` at time T
- **THEN** at T + 60 s the entry still has a `plan` block whose newest event
  is `finished` "Finished: complete (2/2 steps done)"
- **AND** at T + 901 s the entry has no `plan` key

#### Scenario: A failed plan is reported as failed
- **WHEN** a bot's latest plan event is `l3_plan_error` or
  `l3_plan_finalized` with status `failed`
- **THEN** the newest `plan.events[i]` has `type: "failed"` and its text
  names the error or the final status

#### Scenario: Plan texts are capped at 300 characters
- **WHEN** the instruction, subtask description or error is longer than 300
  characters
- **THEN** `plan.step` and every `plan.events[i].text` are at most 300
  characters
- **AND** a cut text ends with `…` and the same inputs give the same string

#### Scenario: No plan events and no active plan means no plan key
- **WHEN** a bot's snapshot has no plan instruction and no steps, and the
  event ring holds no plan events for it (or only ones older than 900 s)
- **THEN** the bot's entry has no `plan` key
- **AND** the entry is byte-identical to the entry the status body produced
  before this change

#### Scenario: One bot's events never leak to another
- **WHEN** two bots are running and only one has plan events in the ring
- **THEN** only that bot's entry carries a `plan` block built from its own
  events

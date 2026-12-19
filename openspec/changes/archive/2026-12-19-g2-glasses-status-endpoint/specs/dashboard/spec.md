## ADDED Requirements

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

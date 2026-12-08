## ADDED Requirements

### Requirement: Glasses Listener Isolation

The glasses endpoint MUST be served from a **second FastAPI app on its own
listener** in the same process, bound to a separate port (5001), and MUST NOT
be added to the dashboard app on port 5000. That listener MUST serve only
`GET /api/glasses/status`: every other path MUST be 404, including every
dashboard route. The listener MUST require `Authorization: Bearer <token>`
compared in constant time against the `GLASSES_TOKEN` environment variable,
and MUST return 401 without a valid token.

The process MUST refuse to start the glasses listener when `GLASSES_TOKEN` is
unset or empty, and MUST log that refusal plainly; it MUST NOT start an
unauthenticated listener and MUST NOT silently skip starting it.

Port 5000 and its ClusterIP Service are not changed. A separate ClusterIP
Service (`aibot-glasses:5001`) fronts the glasses listener; adding it is a
manifest edit, applying it is the lead's.

#### Scenario: A dashboard route on the glasses port is not found
- **WHEN** `GET /api/command`, `POST /api/command` or any other dashboard
  path is requested on the glasses listener
- **THEN** the answer is 404

#### Scenario: No token means 401
- **WHEN** the glasses route is requested with no `Authorization` header, a
  wrong token, or a non-Bearer scheme
- **THEN** the answer is 401 and no data is returned

#### Scenario: The right token returns the body
- **WHEN** the glasses route is requested with `Authorization: Bearer $GLASSES_TOKEN`
- **THEN** the answer is 200 with the specified JSON

#### Scenario: Unset token refuses to start
- **WHEN** `GLASSES_TOKEN` is unset or empty
- **THEN** the glasses listener is not started
- **AND** the log states why, by name

#### Scenario: The dashboard listener is untouched
- **WHEN** the glasses listener is added
- **THEN** port 5000 answers exactly as before, with no glasses route on it

### Requirement: Glasses Status Body

`GET /api/glasses/status` MUST return:

- `status_line` — a one-line human summary (server state, players, bots).
- `server` — `{up: bool, players: [name, ...]}`. `up` is whether the mod
  status call succeeded in this cache window; `players` comes from
  `api.players()`.
- `bots` — one entry per running bot: `name`, `task` (plan instruction,
  empty when none), `state` (`busy` when a plan is active, else `idle`),
  `since` (when `task` last changed), `pos{x,y,z,dim}`, `time_of_day`,
  `sees{blocks,mobs,players}`, `view_text`, `inventory[{item,count}]`.
- `alerts` — a list, empty in phase 1.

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

### Requirement: Live Reads Are Cached And Reuse Observe Data

Live reads the endpoint needs MUST be cached per bot with a short TTL (30 s),
so a glasses refresh loop cannot multiply mod calls. `sees.blocks` MUST reuse
the blocks the observe loop already fetches (top few by count) and MUST NOT
add a new mod call for blocks. `shared_state`'s server snapshot MUST NOT be
wired.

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

#### Scenario: The newest observe tick wins
- **WHEN** the observe loop has fetched a fresh block list since the endpoint
  last read it
- **THEN** the endpoint serves the newest retained list, not a stale copy

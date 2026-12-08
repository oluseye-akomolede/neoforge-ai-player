## ADDED Requirements

### Requirement: Glasses Status Endpoint

The dashboard MUST expose exactly one additional read-only route,
`GET /api/glasses/status`, which returns the JSON documented below. It MUST
never mutate state, MUST never require a request body, and MUST stay
available when the mod is unreachable or a bot is between tasks. Every
existing dashboard route keeps its current behaviour.

The response MUST carry:

- `status_line` — a one-line human summary (server state, players, bots).
- `server` — `{up: bool, players: [name, ...]}`.
- `benchmark` — `{score, total, date}` from configuration (see "Benchmark
  Values Come From Configuration").
- `bots` — one entry per running bot, each with `name`, `task`, `state`,
  `since`, `pos{x,y,z,dim}`, `time_of_day`, `sees{blocks,mobs,players}`,
  `view_text`, `inventory[{item,count}]`.
- `alerts` — a list, empty in phase 1.
- `actions` — `[{id, label}]` for `come:<bot>`, `stop:<bot>`, `resume:<bot>`,
  `refresh`, `store:<bot>`. Phase 1 returns ids and labels only; it does not
  execute them.

The response MUST NOT contain secrets, tokens, API keys or internal hostnames
(no `*.svc.cluster.local`, no cluster IPs).

#### Scenario: A bot between two tasks still appears
- **WHEN** a bot has finished one task and has no plan yet
- **THEN** its entry appears with `task` empty and the last known `pos`,
  `sees` and `inventory`
- **AND** it does not vanish from `bots[]`

#### Scenario: No secrets in the payload
- **WHEN** the endpoint is called
- **THEN** the serialised body contains no token, key or `.svc.cluster.local`
  string

#### Scenario: Existing routes are unchanged
- **WHEN** the glasses route is added
- **THEN** `GET /api/state`, `POST /api/command` and the other existing routes
  answer exactly as before
- **AND** the new route is GET-only (a POST to it is 405)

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
than raising (no 500, no hang beyond the request timeout).

#### Scenario: Mod down yields up=false
- **WHEN** `api.health()` raises or times out
- **THEN** the response is 200 with `server.up == false`
- **AND** `bots[]` is whatever the snapshot holds, possibly empty

#### Scenario: Empty bot list is valid
- **WHEN** no bots are running
- **THEN** the response is 200 with `bots == []` and a `status_line` that
  says so

### Requirement: Inventory And Block Reads Are Cached

Live reads the endpoint needs (inventory, and `sees.blocks` if read live)
MUST be cached per bot with a short TTL (30 s), so a glasses refresh loop
cannot multiply mod calls.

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

### Requirement: Benchmark Values Come From Configuration

`benchmark{score,total,date}` MUST come from a configuration source the
operator sets (config file or environment), and MUST NOT be scraped from an
eval run's scratch files. When unconfigured, the response MUST say so
explicitly (for example `{"configured": false}`) rather than showing a
zero that reads as a scored zero.

#### Scenario: Unconfigured benchmark is not a zero score
- **WHEN** no benchmark config exists
- **THEN** `benchmark.configured` is false and no score is shown

#### Scenario: Configured benchmark is served
- **WHEN** the operator sets score, total and date
- **THEN** the response carries those values unchanged

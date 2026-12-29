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
endpoints under the Thread Safety / Timeouts contract as modified below. The
route's `server.execute()` task only issues the query walk and returns; the
HTTP handler thread awaits the walk's result future, which is handler-thread
wall time, not a join on the server thread. That await is bounded by the
single configured api-http timeout value (the same one configured in its one
place that every bounded wait uses, not a per-handler literal); expiry is the
documented 503 (`"reason": "cut_off" | "in_progress"`).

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

## MODIFIED Requirements

### Requirement: Thread Safety
Observation endpoints that read world state MUST be wrapped in `server.execute()` + `CompletableFuture.join()` to run on the main server thread. `POST /api/world_query` is an Observation endpoint that reads the walk's published snapshot off the server thread: its `server.execute()` task MUST only issue the query walk and return, and the HTTP handler thread MUST await the walk's result future bounded by the single configured api-http timeout value instead of joining on the server thread; expiry is the documented 503 (`"reason": "cut_off" | "in_progress"`). The only server-thread work a world_query walk causes is its fine-read tasks, drained by the tick under the shared per-tick budget.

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
  configurable timeout.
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

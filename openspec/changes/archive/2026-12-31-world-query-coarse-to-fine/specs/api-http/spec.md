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

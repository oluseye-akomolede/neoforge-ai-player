## ADDED Requirements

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

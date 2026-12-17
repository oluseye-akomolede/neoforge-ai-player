## ADDED Requirements

### Requirement: Cached status routes MUST NOT wait for the server thread
`GET /bot/{name}/brain` and the other status routes that read cached state MUST answer from cache without hopping to the server thread, so that a long-running server-thread scan cannot prevent the agent's poll from getting an answer.

#### Scenario: The cached status route answers while the server thread is busy
- GIVEN the server thread is inside a long block scan
- WHEN the agent requests GET /bot/{name}/brain
- THEN the handler answers from cached state without calling `server.execute()`
- AND the response is returned within the poll timeout (5 s)

#### Scenario: The pool keeps a free thread for the cached routes
- GIVEN the four-thread pool and handlers hopping to the server thread
- WHEN a server-thread hop is waiting on the bound
- THEN at least one pool thread remains available for a cached route
- AND a cached route request is answered without queueing behind the hop until its bound expires

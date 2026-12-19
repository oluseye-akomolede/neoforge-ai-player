## ADDED Requirements

### Requirement: Coarse-to-Fine World Query

The mod MUST answer a **world query** — "where is the nearest block of id `T`
within `R` of an origin" — by searching a compressed, multi-level view of the
world: coarse k=8 occupancy bitmaps first, then fine detail only for the
coarse cells that can hold the target. The query is consumed by bot code; the
consumer learns only the answers the behaviour reports (for example a found
position), not a world-state cube. A world query MUST be bounded in size: at
most 8 target ids per call (more are rejected with 400), a ring radius of at
most 64 blocks per call (a larger radius is clamped to 64 and the answer
reports `radius_clamped: true`), and a compact JSON response body of at most
16,384 bytes (enforced by the route's serializer: at most 8 hits × the
measured 1,587 B worst hit plus the coarse map and envelope; a body that
would exceed it is cut and the answer says `truncated: true`). The route is
an **observation** endpoint under the existing `api-http` Thread Safety and
Timeouts requirements: the query runs inside `server.execute()` on the main
server thread, the handler blocks via a bounded `CompletableFuture.join()`,
and an expired bound returns the documented HTTP 503 error body — never a
200 with a partial body. The measured reference is the 64³ cube: coarse
37 B + fine 368 B = 384 B (pooled median of 9 hits), worst single hit
1,587 B; a full 64³ RLE cube is 10,066 B median (worst 37,947 B).

#### Scenario: Nearest target found in the starting ring

- **WHEN** `world_query` is called for `minecraft:oak_log`, origin (0, 64, 0),
  radius 64, and a loaded chunk in that ring holds oak logs
- **THEN** the answer names the nearest oak log position and its distance,
  `hits` is at least 1, `ring.unloaded` is 0, and the compact response body
  is at most 16,384 bytes

#### Scenario: Target absent from the ring

- **WHEN** `world_query` is called over a ring all of whose cells are loaded and no block of the target id is present
- **THEN** the answer is `nearest: null` with `ring.unloaded: 0` — absent over the loaded ring — and the coarse map alone is sent (12 B measured in every sampled 64³ cube)

#### Scenario: Unloaded cells are never reported as absent

- **WHEN** part of the query ring is in unloaded chunks and the target is not found in the loaded part
- **THEN** the answer is `nearest: null` with `ring.unloaded` greater than 0 and the unloaded cell count in the answer; the query MUST NOT claim the target is absent from the ring

#### Scenario: A block change after build is seen

- **WHEN** a block is placed or broken in a loaded chunk after its cube slice was built, and a query follows
- **THEN** the fine read sees the current block state and the coarse mask is re-verified (dirty chunk or `lastVerified` older than 100 ticks); no stale hit is reported

#### Scenario: The search caller uses the query with a fallback

- **WHEN** `WideSearchBehavior` searches for a block target and the world query is available
- **THEN** it calls `world_query` per shell of `shellSequence` and the hit position, shells and escalation match the existing budgeted scan; when the query is unavailable (older mod, error, timeout — including the 503) the behaviour uses the existing cell scan loop unchanged

#### Scenario: Limits are enforced

- **WHEN** a call names more than 8 targets, or a ring radius above 64, or the server thread does not answer within the configured timeout
- **THEN** more than 8 targets are rejected with HTTP 400, a radius above 64 is clamped to 64 and the answer carries `radius_clamped: true`, and an expired wait returns the HTTP 503 error body the caller falls back on

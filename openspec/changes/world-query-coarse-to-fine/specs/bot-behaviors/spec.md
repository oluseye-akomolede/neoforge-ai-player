## ADDED Requirements

### Requirement: Coarse-to-Fine World Query

The mod MUST answer a **world query** — "where is the nearest block of id `T`
within `R` of an origin" — by searching a compressed, multi-level view of the
world: coarse k=8 occupancy bitmaps first, then fine detail only for the
coarse cells that can hold the target. The query is consumed by bot code; the
planner MUST NOT receive a world summary or a world-state cube, only the
answers the behaviour reports (for example a found position). A world query
MUST be bounded in time and size: at most 16 target ids per call, at most 64
blocks of ring radius per call, a response body of at most 16,384 bytes, and
at most 5 ms of server-thread time per call (a call that would exceed it
MUST return resumable `partial` state instead of running long). The measured
reference is the 64³ cube: coarse 37 B + fine 368 B = 384 B (pooled median of
9 hits), worst single hit 1,587 B; a full 64³ RLE cube is 10,066 B median
(worst 37,947 B).

#### Scenario: Nearest target found in the starting ring

- **WHEN** `world_query` is called for `minecraft:oak_log`, origin (0, 64, 0),
  radius 64, and a loaded chunk in that ring holds oak logs
- **THEN** the answer names the nearest oak log position and its distance, `hits` is at least 1,
  `ring.unloaded` is 0, the response body is at most 16,384 bytes, and the
  response is not part of any planner prompt

#### Scenario: Target absent from the ring

- **WHEN** `world_query` is called over a ring all of whose cells are loaded and no block of the target id is present
- **THEN** the answer is `nearest: null` with `ring.unloaded: 0` — absent over the loaded ring — and the coarse map alone is sent (12–41 B measured)

#### Scenario: Unloaded cells are never reported as absent

- **WHEN** part of the query ring is in unloaded chunks and the target is not found in the loaded part
- **THEN** the answer is `nearest: null` with `ring.unloaded` greater than 0 and the unloaded cell count in the answer; the query MUST NOT claim the target is absent from the ring

#### Scenario: A block change after build is seen

- **WHEN** a block is placed or broken in a loaded chunk after its cube slice was built, and a query follows
- **THEN** the fine read sees the current block state and the coarse mask is re-verified (dirty chunk or `lastVerified` older than 100 ticks); no stale hit is reported

#### Scenario: The search caller uses the query with a fallback

- **WHEN** `WideSearchBehavior` searches for a block target and the world query is available
- **THEN** it calls `world_query` per shell of `shellSequence` and the hit position, shells and escalation match the existing budgeted scan; when the query is unavailable (older mod, error, timeout) the behaviour uses the existing cell scan loop unchanged

#### Scenario: Limits are enforced

- **WHEN** a call names more than 16 targets or a ring radius above 64, or a call exceeds the 5 ms slice
- **THEN** extra targets are rejected (or clamped and reported), the radius is clamped to 64 for that ring, and an over-slice call returns `partial` state the caller resumes — never a long-running tick

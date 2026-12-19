## ADDED Requirements

### Requirement: Coarse-to-Fine World Query

The mod MUST answer a **world query** — "where is the nearest block of id `T`
within `R` of an origin" — by searching a compressed, multi-level view of the
world: coarse k=8 occupancy bitmaps first, then fine detail only for the
coarse cells that can hold the target. The query is consumed by bot code; the
consumer learns only the answers the behaviour reports (for example a found
position), not a world-state cube. The route answers over the **full search
extent in one call**: `R` is the radius the caller searches (1..1024, clamped
to 1024 with `radius_clamped: true`), covered by `shellSequence` (32, 64, 128,
256, 512, and the supplied radius if it is not on the ladder; a starting
radius at or above 512 is that radius alone). The answer is per shell: for
each shell in the extent the nearest hit and the shell's own bytes, time and
unloaded cube count — the whole ring 128, 256 or 512 is covered, not just the
first 64. The work a call may do is fixed and advertised in the answer as
`bytes.plain` and `ms` with the budgets over all 6 shells at 4 targets:
coarse mask bytes over the nested boxes 32/64/128/256/512 = 1/1/8/64/512
cubes — at most 4 × 41 B = 164 B per hit cube and 4 × 12 B = 48 B per cube
without the target (12–41 B per 8³ cube measured), so 164 B (32) + 164 B
(64) + 1.3 KB (128) + 10.5 KB (256) + 84 KB (512) worst case zlib, with a
≤ 64 MB transient build memory ceiling and ≤ 50 ms per call on the server
thread (400 ms hard cap). Two bounds apply: the
**machine-readable query answer** (positions, distances, per-shell counters)
is a compact JSON body of at most 16,384 bytes, and the **mask map** (the
per-cube cache as a re-zipped, single-entry cache file, `/api/world_query/index`
for a bounding box) is served as a separate opt-in resource whose size is the
sum of the coarse cubes in the box (the 84 KB figure above); when a mask map
answer for a box exceeds the route's response cap it is reduced to the next
coarser level and the answer says `truncated: true`. At most 8 target ids per
call (more are rejected with 400). The route is an **observation** endpoint
under the existing `api-http` Thread Safety and Timeouts requirements: the
query runs inside `server.execute()` on the main server thread, the handler
blocks via a bounded `CompletableFuture.join()`, and an expired bound returns
the documented HTTP 503 error body — never a 200 with a partial body. The
measured reference is one 64³ cube: coarse 37 B + fine 368 B = 384 B (pooled
median of 9 hits), worst single hit 1,587 B; a full 64³ RLE cube is 10,066 B
median (worst 37,947 B).

#### Scenario: Nearest target found in the starting ring

- **WHEN** `world_query` is called for `minecraft:oak_log`, origin (0, 64, 0),
  radius 64, and a loaded chunk in that ring holds oak logs
- **THEN** the answer names the nearest oak log position and its distance
  inside each shell, the first hit shell is reported, `hits` is at least 1,
  `ring.unloaded` is 0, and the compact response body is at most 16,384 bytes

#### Scenario: Target absent from the ring

- **WHEN** `world_query` is called over a ring all of whose cells are loaded and no block of the target id is present
- **THEN** the answer is `nearest: null` with `ring.unloaded: 0` — absent over the loaded ring — and every shell of the extent is reported in `shells` with its mask bytes (12 B for the empty 64³ cube, measured)

#### Scenario: Target present but rare

- **WHEN** the target exists in the searched extent only as a few scattered
  blocks (for example 3 diamond ores in a 512-block ring, 4,096–2,097,152
  cubes), and every coarse cube not holding it is a flat 12-byte mask
- **THEN** the coarse masks for the extent are dominated by absent cubes (the
  measured per-cube mean zlib of a hit cube is 12–75 B, an absent cube 12 B),
  the hit cubes narrow the fine read to the few 8³ cells that hold the target,
  the answer returns the nearest hit in the first shell that holds one, and
  the reported `bytes.plain` and `ms` stay within the design.md §6 and §7
  budgets for the extent, and no full-cube RLE is sent for an absent cube

#### Scenario: Unloaded cells are never reported as absent

- **WHEN** part of the query ring is in unloaded chunks and the target is not found in the loaded part
- **THEN** the answer is `nearest: null` with `ring.unloaded` greater than 0 and the unloaded cell count in the answer; the query MUST NOT claim the target is absent from the ring. Out past the loaded chunks (radius 512 commonly spans chunk borders), each shell reports its own unloaded cube count, and the search continues into the next shell only when the caller's ladder says so (unloaded is "unknown", not "absent")

#### Scenario: A block change after build is seen

- **WHEN** a block is placed or broken in a loaded chunk after its cube slice was built, and a query follows
- **THEN** the fine read sees the current block state and the coarse mask is re-verified (dirty chunk or `lastVerified` older than 100 ticks); no stale hit is reported

#### Scenario: The search callers use the query with a fallback

- **WHEN** `MineBehavior` (its budgeted `BlockScanCursor` search) or `WideSearchBehavior` (its `shellSequence` ladder) searches for a block target and the world query is available
- **THEN** the caller issues one `world_query` for its search extent — `MineBehavior` for the current `SEARCH_RADII` radius, `WideSearchBehavior` for its current shell — and gets the nearest hit position and shell; on `nearest: null` it advances its ladder as today; the hit position and escalation match the existing scan. When the query is unavailable (older mod, error, timeout — including the 503), the caller uses its existing `BlockScanCursor` scan unchanged as the fallback

#### Scenario: Limits are enforced

- **WHEN** a call names more than 8 targets, or a search radius above 1024, or the server thread does not answer within the configured timeout
- **THEN** more than 8 targets are rejected with HTTP 400, a radius above 1024 is clamped to 1024 and the answer carries `radius_clamped: true`, and an expired wait returns the HTTP 503 error body the caller falls back on

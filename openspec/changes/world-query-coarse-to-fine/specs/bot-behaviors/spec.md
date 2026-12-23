## ADDED Requirements

### Requirement: Coarse-to-Fine World Query

The mod MUST answer a **world query** — "where is the nearest block of id `T`
within `R` of an origin" — by searching a compressed, multi-level view of the
world: coarse k=8 occupancy bitmaps first, then fine detail only for the
coarse cells that can hold the target. The query is consumed by bot code; the
consumer learns only the answers the behaviour reports (for example a found
position), not a world-state cube. The route answers over the **full search
extent in one call**: `R` is the radius the caller searches (1..1024, clamped
to 1024 with `radius_clamped: true`), covered by `shellSequence` (the ladder 32, 64, 128, 256, 512 and the supplied
radius when it is not on the ladder; a starting radius at or above 512 walks
the ladder up from 32 to its own radius, so a large radius never misses a
target a smaller radius finds: start 512 → 32, 64, 128, 256, 512; start 768 →
32, 64, 128, 256, 512, 768; start 1024 → 32, 64, 128, 256, 512, 1024). The answer is per shell: for
each shell in the extent the nearest hit and the shell's own bytes, time and
unloaded cube count — the whole ring 128, 256 or 512 is covered, not just the
first 64. The work a call may do is fixed and advertised in the answer as
`bytes.plain` and `ms` with the budgets over the whole extent at 4 targets:
the box of half-side `s` is `2s+1` wide (a square, `cellsFor`) and full height
(6 cubes of 64), so it holds `ceil((2s+1)/64)² × 6` 64³ cubes — 24 (32),
54 (64), 150 (128), 486 (256), 1,734 (512) — and the shells are nested rings
over that one box (ring = box minus the inner box: 24, 30, 96, 336, 1,248).
At most 4 × 41 B = 164 B per hit cube and 4 × 12 B = 48 B per cube without
the target (12–41 B per 8³ cube measured), so the whole 512 box (1,734 cubes) is at most
278.0 KB of zlib masks (every cube a hit for all 4 ids), 81.3 KiB when all
absent, and 433.5 KB uncompressed; the 512 ring alone is ≤ 199.9 KB (all
hit); 256 is ≤ 53.8 KB; 64 is ≤ 4.8 KB. The mask build is never on the call
path: it is a bounded background task (≤ 2 ms per server tick), a call
answers from the cubes already built (`pending` for shells not yet built),
transient memory ≤ 4 MB (masks 0.44 MB plain + one chunk's sections at a
time), and the call itself reads built masks in ≤ 50 ms on the server thread
for a 512 start (4 targets; larger extents scale with cube count — 3,750 at
768, 6,534 at 1024 — and the 400 ms hard cap cuts an over-budget call off
with 503). Two bounds apply: the
**machine-readable query answer** (positions, distances, per-shell counters)
is a compact JSON body of at most 16,384 bytes, and the **mask map** (the
per-cube cache as a re-zipped, single-entry cache file, `/api/world_query/index`
for a bounding box) is served as a separate opt-in resource whose size is the
sum of the coarse cubes in the box (the 278 KB whole-512-box figure above);
when a mask map answer for a box exceeds the route's response cap (after
re-zipping as one blob) it is refused with HTTP 413 — k=8 is the coarse level
already, so the caller narrows the box or asks fewer targets. At most 8 target ids per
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
  blocks (for example 3 diamond ores in the 1,734-cube 512-block box; 8,388,608–4,294,967,296
  blocks and 512–262,144 coarse cells per target), and every coarse cube not
  holding it is a flat 12-byte mask
- **THEN** the coarse masks for the extent are dominated by absent cubes (the
  measured per-cube zlib of a hit cube is 12–41 B, an absent cube 12 B),
  the hit cubes narrow the fine read to the few 8³ cells that hold the target,
  the answer returns the nearest hit in the first shell that holds one, and
  the reported `bytes.plain` and `ms` stay within the design.md §5
  budgets for the extent (whole 512 box ≤ 278 KB worst case, 81.3 KiB all
  absent), and no full-cube RLE is sent for an absent cube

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

### Requirement: World Query Read Cost Is Bounded

The query call MUST read only already-built coarse masks and the fine detail
of candidate cells; it MUST NOT deflate masks, build cubes, or scan the whole
extent past a hit while serving a call. The bounds are:

- **Cached mask bytes**: each cube's compressed size is computed once when
  the cube is built and cached; a call reports `bytes` from the cache and
  never deflates a mask again.
- **Nearest-first fine reads**: candidate 8³ cells are visited in
  nearest-first order per shell; the fine read stops as soon as no remaining
  candidate cell can hold a nearer hit than the best confirmed one. The
  fine layer compares the block state (block / block id) directly, not a
  formatted registry-key string per block position.
- **Built masks only, bounded time**: a call reads the built masks of the
  shells in its extent; a shell not yet built answers `pending: true` without
  live block reads. One call reads built masks in ≤ 50 ms on the server
  thread at 4 targets over the full 512 extent (a larger extent — 768 or
  1024 start — is the same bounded read over more cubes: ≤ 3,750 and 6,534
  cubes in the box, 1,734 at 512; above the 50 ms read budget the 400 ms
  cap cuts the call off with a 503, never a partial 200); the 400 ms hard cap is
  enforced by the route and an over-cap call is cut off by the bound, never
  answered with a partial 200.
- **Settled**: the shell walk stops at the first shell that holds a hit; a
  shell after a hit is not scanned for hits (the answer reports the first
  hit shell and no later hit), so a near hit does not pay for the far shells.
- **No block reads for an empty shell**: in a built shell that holds no
  target bit, no candidate cell exists and the fine layer is not called; the
  work is iterating the shell's built masks, never a scan of the blocks.

#### Scenario: A call costs the same on the second run and never deflates

- **WHEN** a query is run twice over the same built cubes
- **THEN** the mask bytes reported are the cached values (the deflate count
  per query is zero), and the reported `bytes` are unchanged between the
  runs

#### Scenario: Fine reads stop at the nearest confirmed hit

- **WHEN** a shell holds candidate cells at several distances
- **THEN** the fine layer visits candidate cells nearest-first and stops
  once no further candidate can beat the best confirmed hit; the number of
  live block reads for the shell is bounded by the candidates nearer than
  the hit plus the cells of equal distance

#### Scenario: A shell not yet built is pending, not a live scan

- **WHEN** the query is called and some cubes of a shell have not been built
  yet by the background builder
- **THEN** that shell answers `built: false, pending: true` with no live
  block reads and no cube builds triggered by the call; the shells that are
  built answer normally; the call returns within the 50 ms read budget
  (at a 512 start; larger extents scale with cube count and the 400 ms cap
  cuts them off, see the scenario above)

#### Scenario: The 400 ms cap is enforced

- **WHEN** a call does not complete within the 400 ms cap
- **THEN** the route answers the documented HTTP 503 error body (never a 200
  with a partial answer), and the caller runs its scan fallback; the 503 is
  sent only after the route has actually waited the 400 ms cap — a call that
  ends sooner with no answer is not reported as a 400 ms timeout

#### Scenario: A large starting radius never misses a target a smaller radius finds

- **WHEN** a query is issued with a starting radius at or above 512 (for
  example 512 or 1024) and a target lies within 64 blocks of the origin
- **THEN** the shell walk starts at 32 and ascends the ladder (32, 64, 128,
  256, 512, and the supplied radius when it is above 512), so the nearest hit
  inside the smaller shells is found in its own shell and is never reported as
  `nearest: null` because only the outer ring was scanned

### Requirement: World Query Never Loads a Chunk (Loaded Live, Unloaded From Saved Data, Never Generated)

The world query (both the fine read path and the background index build) MUST
NOT load, tick or generate a chunk. A loaded chunk is read live; an unloaded
chunk's saved data is read off the server thread; a never-generated chunk is
finished-and-empty (settled, reported as a count), never created.

- **Loaded chunks read live**: the call path reads a block through the
  already-loaded view (`hasChunk` then `getBlockState`); the build reads a chunk
  column through the chunk source's already-loaded view (`getChunkNow`). The
  server tick never waits for disk.
- **Unloaded chunks read off the server thread ("ghost load")**: for a chunk
  column the build finds not loaded, a background worker reads that chunk's
  saved NBT from the region storage (the 1.21.1 API: `ChunkStorage.read` →
  `IOWorker.loadAsync` → `RegionFileStorage.read`, design §9b), parses the
  section palettes and builds the coarse mask entry for that column, then
  discards it. Neither the chunk nor the
  region file is loaded on the server thread; the chunk is never loaded, ticked
  or generated. A chunk that has no saved data (never generated) has nothing in
  it to find: it is finished-and-empty for the query (it does not hold the cube
  pending), and the count of never-generated columns in each shell is reported
  so the caller can see how much of the shell was empty world; nothing is
  created for it.
- **Saved data may be stale**: an unloaded chunk's disk copy can be older than
  its last live state; it is used as a hint (the coarse mask), and the fine
  read repeats the loaded-chunk path before reporting a hit. A hit from saved
  data is confirmed by a loaded read before it is reported.
- **Bounded per tick**: the build runs at most ≤ 2 ms of server-thread work per
  tick, measured on every cube it builds; a cube needing more time is finished
  over later ticks (still pending until whole); the disk reads run on a worker
  thread, not on the server tick.
- **Cheap per block**: a section's palette is indexed once per palette entry,
  not once per block position, so no registry-key string is formatted per
  block.
- **Tick under budget**: a 512-block search neither loads a chunk nor pushes a
  server tick past its budget.

#### Scenario: A 512 search never loads a chunk and keeps the server tick under budget

- **WHEN** a 512-block radius search runs on a store whose extent reaches
  chunks that are not loaded, and the server ticks
- **THEN** no chunk is loaded, ticked or generated by the query or the build;
  each tick's world-query work stays within the per-tick budget; unloaded
  columns are read from their saved data off the server thread; a column with
  no saved data (never generated) is finished-and-empty (settled, not pending;
  nothing created) and counted in the shell's `never_generated` count; and a
  target in a chunk that is loaded is found as before

#### Scenario: An unloaded chunk's saved data is read off the server thread

- **WHEN** the build reaches a chunk column that is not loaded and that has
  saved data
- **THEN** a background worker reads the chunk NBT from region storage, parses
  its section palettes and builds the cube entry for that column, then discards
  the parsed data; the server thread never reads the region file; the chunk
  stays unloaded

#### Scenario: A never-generated chunk is finished-and-empty, never created

- **WHEN** the build reaches a chunk column that is not loaded and has no
  saved data
- **THEN** the column counts as finished-and-empty for the cube (the cube
  settles: it is not pending for that column, and no query stays pending on it),
  the shell reports how many of its columns were never generated
  (`never_generated`), and no chunk, region or generation work is started for
  it

#### Scenario: The build stays within its per-tick budget and the index settles

- **WHEN** the build queue holds cubes to build and the server ticks
- **THEN** the work the tick hook does for the query index is bounded by the
  per-tick budget (≤ 2 ms per tick), a cube needing more time is continued on
  the following ticks (still pending until complete), and the query index
  settles (pending returns to 0) once the queued cubes are built — a
  never-generated column does not hold a cube pending, so the index can settle
  over a partly-generated world

#### Scenario: Absent answers 200 with nearest none once the extent is complete

- **WHEN** a target is not present in the searched extent and every cube of
  that extent has settled (built, never-generated columns counted as empty)
- **THEN** the answer is 200 with `nearest: null` (none found), not a 503; a
  503 is returned only while a cube of the extent is still pending when the
  400 ms cap expires

#### Scenario: The direct behaviour path is time-bounded

- **WHEN** `MineBehavior` or `WideSearchBehavior` calls the query directly
  (tick thread, not the HTTP route) and the call does not finish within the
  bound
- **THEN** the call ends at the bound without an answer and the behaviour
  falls back to its existing `BlockScanCursor` scan / cell scan; the tick
  thread is never held past the bound by a query

### Requirement: The Query Walk Runs Off the Server Thread

The query walk (the coarse-to-fine search over the built cubes, from the
ladder to the fine read of hit cells) MUST NOT run its work on the server
tick thread. Callers keep the synchronous, bounded API they have today: a
call enqueues the walk on a worker thread and waits from the server thread
for its answer up to the caller's bound (the 400 ms route cap; the direct
behaviour path's 50 ms bound), and never blocks the tick past that bound.

- **The worker never reads or mutates the live store**: the walk reads the
  coarse masks from a **published, immutable coarse-mask snapshot** (an
  immutable map of built `CoarseCube` masks plus each key's pending flag,
  published by the store's `publish()`; the walk reads only that snapshot).
  The walk MUST NOT call the live `WorldQueryStore.cube(...)` or
  `WorldQueryStore.pending(...)` (those mutate `queued`/`dirty`/`rebuildPending`
  and read the live unsynchronised maps), and must not mutate any store
  state. The side effects a walk needs — queueing an unbuilt or dirty/stale
  cube for its targets, and the `pending` answer — are handed back to the
  server thread as requests and applied there through the existing store
  calls in the caller's own server-thread turn.
- **Fine reads are deferred to the caller's server-thread task**: a live
  block-state read (`hasChunk` / `getBlockState`) is never called from the
  worker. A walk needing a fine read defers it as a request to the server
  thread; **the caller's own server-thread task** (the route's
  `server.execute` task, or the direct behaviour call on the tick thread)
  pumps the deferred fine reads within its wait — it performs the
  `hasChunk`/`getBlockState` reads on that task's server-thread turn and
  resumes the worker walk with the answers — so a query with a hit still
  answers synchronously inside the caller's bound, and the continuation is
  never left to a later tick hook. A deferred fine read the bound cuts off
  is cancelled with the walk.
- **Answer and cut-off semantics are unchanged, and the two 503s are
  distinguishable**: a walk cut off by the bound is still a cut-off (`null`
  direct path / 503-after-the-cap route), never "none"; a walk waiting on a
  deferred fine read is in-progress, never a cut-off. The route's 503 body
  names which: `"reason": "cut_off"` for a walk the bound ended,
  `"reason": "in_progress"` for a walk still waiting on a deferred fine read
  or worker reply, never a `nearest: null`.
- **The tick accounting shows the split**: `query_ms` is the server-thread
  wait time on the walk (not the walk's own wall time); the walk's own wall
  time is reported separately (`walk_ms`, worker-side, not tick cost and
  outside the tick identity). The identity the cost test pins is on the
  **sums across the window's active events**: the sums of
  `drain + build + live + query + other` equal the sum of the active events'
  elapsed, not a single line's `max_ms`.
- **Each call runs its own walk (no serialization is added)**: a worker pool
  runs a walk per caller (today each caller runs its own walk; `queryStore`
  has no lock or singleton, and none is added); no walk is started for a
  shell whose cubes are still pending (the walk reads the pending flag from
  the snapshot and the answer carries it).

#### Scenario: A query's walk does not run on the server tick thread

- **WHEN** a query is issued (route or direct behaviour path) while the
  server ticks
- **THEN** the coarse walk runs on the worker thread over the immutable mask
  snapshot, never calling the live `store.cube(...)`/`store.pending(...)` or
  mutating the store; a cube past its `REVERIFY_TICKS` stamp still answers
  from the snapshot and its re-verify request is queued on the server thread
  (stale-while-revalidate); the server thread only waits for the answer up to
  the caller's bound (pumping deferred fine reads); the tick's `query_ms` is
  the wait (not the walk's wall time); no tick is held past the bound by a
  walk

#### Scenario: A fine read is performed on the server thread, never on the worker

- **WHEN** the walk reaches a coarse hit cell and needs a live block-state
  read (`hasChunk` / `getBlockState`)
- **THEN** the worker defers the fine read instead of calling the level; the
  caller's own server-thread task performs the read within its wait and
  resumes the walk with the answer, so a query with a hit still answers
  synchronously inside the bound and is never deferred to a later tick; the
  walk stays in-progress (not cut off, not "none") until the fine read is
  done

#### Scenario: Cut-off and in-progress answers are unchanged and distinguishable

- **WHEN** the caller's bound expires before the walk answers, or while a
  fine read is deferred
- **THEN** a cut-off answer is `null` on the direct path and a 503 after the
  route's cap with `"reason": "cut_off"` in the error body, never
  `nearest: null`; a deferred fine read leaves the walk in-progress and a 503
  on the route after the cap with `"reason": "in_progress"` — the two 503s
  are distinguished by the body, never a cut-off

### Requirement: World Query Route Inputs Are Robust

The route MUST honour the request's `dimension` field and answer every
request with a status:

- the `dimension` field (default `minecraft:overworld`) selects the
  dimension whose store is queried; a request naming `minecraft:the_nether`
  answers from that dimension's store, not the overworld's;
- an unexpected exception while serving the request returns an error status
  (500) with a JSON error body, never a dropped connection or a hang;
- `GET /api/world_query/index` is safe to call while the server thread is
  building cubes: it reads a published snapshot of the store counters
  (cubes, pending, bytes) and never iterates the live store's maps, so it
  cannot raise `ConcurrentModificationException` and never reports a partial
  or torn state.

#### Scenario: A dimension-named request is answered from that dimension

- **WHEN** `POST /api/world_query` names `"dimension": "minecraft:the_nether"`
- **THEN** the request is parsed (the dimension field is read as a string,
  not the body object), the answer is built from the nether's store, and a
  response status (200 or an error status) is returned; the client never
  hangs

#### Scenario: An unexpected exception returns an error status

- **WHEN** the handler fails unexpectedly while serving a query
- **THEN** the response is an error status with a JSON error body; the
  connection is closed normally and no request is left unanswered

#### Scenario: The index route is safe during a build

- **WHEN** `GET /api/world_query/index` is called while the tick thread is
  mutating the store (building cubes, marking dirty)
- **THEN** the route answers 200 from a consistent snapshot of
  cubes/pending/bytes and never raises a concurrent-modification error

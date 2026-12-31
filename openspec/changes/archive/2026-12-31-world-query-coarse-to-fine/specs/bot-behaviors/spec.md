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
time), and the call's walk answers for a 512 start (4 targets; larger extents
scale with cube count — 3,750 at 768, 6,534 at 1024 — and the route's configured api-http handler await
cuts a call it does not finish off with 503); the server thread does not wait for
the walk (the walk runs on a worker; the server thread spends only fine-read
tasks, inside the shared per-tick budget). Two bounds apply: the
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
route's `server.execute()` task only issues the query and returns at once;
the HTTP handler thread awaits the walk's result future under the api-http
single configured timeout value, and an expired await returns the documented HTTP 503 error body — never a 200 with a
partial body unless the walk has published a partial answer (run 13, §12h.3; the api-http clause "Partial answer at expiry before 503" is the single source for this case: 200 with that partial answer when one exists, 503 only when no shell was walked). The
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

- **WHEN** a call names more than 8 targets, or a search radius above 1024, or the call does not answer within the configured timeout
- **THEN** more than 8 targets are rejected with HTTP 400, a radius above 1024 is clamped to 1024 and the answer carries `radius_clamped: true`, and an expired wait (on the HTTP handler thread) returns the HTTP 503 error body the caller falls back on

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
  live block reads. The walk runs on a worker thread; the server thread
  spends at most the shared per-tick query budget (≤ 2 ms) on the call's
  fine-read tasks, never a waited budget. Outcome rule for a route walk: it answers 200 inside the configured
  api-http handler await if and only if its fine-read work fits the await's
  budget slices (await ÷ 50 ms ticks of the shared ≤ 2 ms/tick budget) — a
  walk that needs no fine read (its cubes are settled and its coarse scan
  yields no candidate cell to confirm, e.g. a never-generated box) is the
  fit-with-zero-fine-reads member of that rule, not a separate case; the
  ordinary absent case does produce candidate cells and does its fine reads
  like any walk. A route walk whose fine reads exceed what fits cannot
  answer a complete Outcome inside the await: the await expires first, and
  the route answers 503 `"reason": "in_progress"` (it is still waiting on
  queued fine-read tasks, including one the per-tick budget has not reached
  yet) — except when the walk has published a partial answer by then
  (run 13, §12h.3: a built inner shell with a hit, or the shells walked so
  far), in which case the route answers 200 with that partial answer body
  and the caller falls back to its scan only when the 503 is returned.
  A walk still waiting on queued fine-read tasks at the await expiry with
  no partial answer is `in_progress`; a returned 200 may carry
  `pending: true` for a shell whose cubes are not all built (the walk
  completed inside the await, or the partial answer carries the remaining
  shells pending).
  The extent size (4 targets over the full 512 extent, 1,734 cubes; 768 or
  1024 start: ≤ 3,750 and 6,534 cubes) enters through the cube ledger read
  and the fine-read count, not as a separate guarantee. The configured api-http handler
  await is enforced on the HTTP handler thread; an over-await call is
  answered with the documented 503 when the walk has no partial answer,
  never with a bare partial 200 — and with the partial-answer 200 of run 13,
  §12h.3, when the walk has published one (api-http "Partial answer at
  expiry before 503" is the single source for the deadline answer).
- **Settled**: the shell walk stops as soon as the innermost shell that holds
  a hit has produced it; a shell after a hit is not scanned for hits (the
  answer reports that hit shell and no later hit), so a near hit does not pay
  for the far shells or for the later shells' cubes (run 13, §12h.1: once
  every target has a hit, the walk answers from it — no further shell is
  walked, queued or marked pending; a shell after a hit never turns the
  answer into `pending` or hides the hit). A shell that was walked before the
  hit and reported pending with nothing to wait on (the walk did not wait on
  it) does not keep the answer pending once every target is settled, and a
  target held in a pending ring that the walk waited on inside its bound is
  answered from the first shell that holds its hit when that ring settles —
  never `nearest: null` while a built inner shell already holds a hit.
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
  built answer normally; the call answers within its own walk and the api-http configured
  handler await applies on the HTTP handler thread (at a 512 start; larger extents
  scale with cube count, see the scenario above)

#### Scenario: The configured handler await is enforced

- **WHEN** a call does not complete within the route's configured api-http handler await
- **THEN** the route answers the documented HTTP 503 error body when the walk
  has published no partial answer (never a bare 200 with a partial answer),
  and the caller runs its scan fallback; when the walk has published a
  partial answer by the deadline (run 13, §12h.3), the route answers 200
  with that partial answer body instead, and stops the walk; the 503 is
  sent only after the route has actually waited the configured await — a call that
  ends sooner with no answer is not reported as a timeout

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
- **Saved columns are answered on the worker**: the walk itself reads the
  saved data of an unloaded generated column (the same off-thread
  `ChunkStorage.read` path the ghost load uses, never on the server thread),
  runs the coarse check and the fine block check on the worker thread, and
  posts no fine-read task for those cells. It does not wait for tick-budgeted
  cube builds to answer from saved data. A saved data hit is marked
  `"source": "saved"`. A column with no saved data (never generated) counts as
  finished-empty.
- **Loaded chunks are read live, small read-capped fine tasks, nearest first** (run 12, §12g; supersedes run 11's one 1024-cell task per shell): a loaded
  chunk is read live on the server thread under the shared 2 ms per-tick
  budget. The shell's live candidate cells are sorted nearest-first (by the
  cell's minimum possible distance to the origin) and posted in small
  batches, not one 1024-cell task per shell. One fine task carries at most
  `FineTask.MAX_BATCH_POSITIONS = 4096` candidate positions (the read cap,
  `FineMatch.maxBatchPositions()`); the cell count per task follows from the
  position cap (at most 8 full 512-position fine cells; more when the cells
  are partial). After each answered batch the walk updates the best
  confirmed hit and the reach limit and posts no further batch once the best
  hit is closer than the minimum distance of every cell not yet read
  (strict reach; tie-break unchanged). The tick drains batches under the per-tick
  budget; when the budget runs out mid-batch, the remainder carries to the
  next tick and the batch is counted once in `fine_batch_carry` (a carry
  unit = one batch cut by the budget, not one cell).
- **Saved data may be stale**: an unloaded chunk's disk copy can be older than
  its last live state. A hit in a chunk that is not loaded is reported from the
  chunk's saved data without loading it, and the answer marks that hit as from
  saved data (it may be stale): the hit's `nearest` object carries
  `"source": "saved"`. A chunk that is loaded is read live and its hit carries
  no `source` field. Loading a chunk to confirm a hit is never done: loading is
  what lagged the server. The caller handles staleness when it arrives (a block
  that is gone means a normal re-search), not the query.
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

#### Scenario: A hit in an unloaded chunk is reported from saved data and marked saved

- **WHEN** the targeted block is in a chunk that is not loaded, whose saved
  data holds that block, and the search answers
- **THEN** the chunk is not loaded to confirm the hit; the answer's `nearest`
  names the block and carries `"source": "saved"` (the hit may be stale); the
  same applies to a shell `nearest`

#### Scenario: Saved columns of a shell are answered on the worker in one pass

- **WHEN** an R=64 search round an origin with unloaded generated columns
  runs from an idle, cold index (no cube built yet)
- **THEN** the walk answers within `ROUTE_BOUND_MS` (400 ms) with a hit from
  saved data, marked `"source": "saved"`; no fine-read task is posted for
  the unloaded cells; no chunk is loaded; a never-generated column counts as
  finished-empty, not pending

#### Scenario: Small read-capped fine batches, nearest first, for loaded chunks (run 12)

- **WHEN** a shell has several live fine cells in loaded chunks
- **THEN** the walk posts the shell's candidate cells nearest-first in small
  batches, each fine task carrying at most `MAX_BATCH_POSITIONS = 4096`
  candidate positions (at most 8 full 512-position fine cells), not one
  1024-cell task per shell; the tick drains a batch until the per-tick budget
  is spent and a budget cut carries the remainder to the next tick from the
  position reached, counted once in `fine_batch_carry` per cut; after each
  answered batch the walk stops and answers once the best hit is closer than
  the minimum distance of every unread cell and posts no further batch

#### Scenario: A hit in a loaded chunk is read live and not marked saved

- **WHEN** the targeted block is in a chunk that is loaded and the search
  answers
- **THEN** the hit is confirmed by the live level read and its `nearest` object
  carries no `source` field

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
  settles (pending returns to 0) once the queued cubes are built; a
  drain/rebuild of many cubes (for example 1,010 cubes, measured 2.2 s) is
  run the same way: a bounded slice per tick, resuming on later ticks, never
  to completion inside one tick — a
  never-generated column does not hold a cube pending, so the index can settle
  over a partly-generated world

#### Scenario: Absent answers 200 with nearest none once the extent is complete

- **WHEN** a target is not present in the searched extent and every cube of
  that extent has settled (built, never-generated columns counted as empty)
- **THEN** the answer is 200 with `nearest: null` (none found), not a 503; a
  503 is returned only while a cube of the extent is still pending when the
  route's configured handler await expires

#### Scenario: The direct behaviour path is time-bounded

- **WHEN** `MineBehavior` or `WideSearchBehavior` calls the query directly
  (tick thread, not the HTTP route)
- **THEN** the call returns at once without waiting for the walk; the answer
  is read on a later tick, and while it is pending the behaviour uses its
  existing `BlockScanCursor` scan / cell scan; the tick thread is never held
  or waited on by a query (no 50 ms in-tick wait)

### Requirement: The World Query Store Has One Owner Thread

The live store state — the `built` and `queued` maps and the `Entry` fields
they hold (`dirty`, `rebuildPending`, `staleUnknown`, `targets`,
`builtTick`) — MUST be touched only on the server (tick) thread. A dirty or
unload event that arrives on any other thread — a block break fired on a
region-engine worker, a chunk load/unload event fired on a chunk-worker
thread, a level unload — MUST only enqueue a request into a thread-safe
queue, drained by the tick on the server thread before its drain/rebuild
and build slices. A store `get` (the `built` map is insertion-ordered, `accessOrder`
false, so a `get` is not a structural change and eviction is FIFO) MUST NOT
race any other thread's `publish()` iteration over `built`. The snapshot and clock reads are taken on the
calling (server) thread before the walk worker starts; the worker reads only
the values captured from them, and `dimension()` (its final field).

The tick's measured elapsed MUST start at `fineStart` (the whole tick body,
pinned to `tickUnguarded` from `WorldQueryService.java:1068`, `fineStart` at `:1075`);
the per-tick fine-read drain time (`fineNs`) MUST be added to `query_ms` on
every tick (not only when no store is registered), including ticks with no
built cubes, and the window identity
`drain + build + live + query + other` MUST equal elapsed with
`other = elapsed - fine - drain - build ≥ 0`. `query_ms` is the drained
fine-read work only.

#### Scenario: A dirty event from a foreign thread never races publish

- **WHEN** a block-break or chunk event arrives on a worker thread while
  any other thread is iterating `built` in `publish()` (e.g. the server
  thread's tick mid-publish)
- **THEN** the worker thread only enqueues a dirty request (no store state
  access), the tick drains it on the server thread before building and
  publishing, and no `ConcurrentModificationException` is thrown; cubes are
  built and walks answer

#### Scenario: The fine-read drain is counted in query_ms on a normal tick

- **WHEN** a tick with a registered store drains one or more queued
  fine-read tasks from the shared fine-read queue (`WorldQueryService.fineQueue.drain`
  at `:1076`, reached only after the `stores.isEmpty()` early return)
- **THEN** the tick's measured elapsed starts at `fineStart`, the fine-read
  drain's elapsed time (`fineNs`) is added to `query_ms` for that tick, the
  tick counts as active even if it built no cubes, and the window identity
  `drain + build + live + query + other` equals elapsed with
  `other = elapsed - fine - drain - build ≥ 0`

### Requirement: The Server Thread Never Waits on a Query

The server tick thread MUST NOT wait, poll or spin for a query's walk or
for a deferred fine read — not for the route's walk, not for a direct
behaviour call, and not to finish a build or a rebuild/drain. Measured on
run 6 (build `c9b5427`): the server thread still waited up to 400 ms per
route search.

- **The route walk is waited on by the HTTP handler thread**: the route's
  `server.execute` task only issues the query (one server-thread step; it
  starts the walk off the server thread and returns) and returns its result
  answerable later; the HTTP handler thread awaits the walk's future up to
  the route's handler await, which is the api-http single configured timeout
  value (the same value every bounded observation wait uses, not a
  per-route literal) — the await is HTTP-thread wall time, not server-thread
  time. The handler's answer comes from the walk's result future; the
  server thread is not joined by the handler's wait.
- **Fine reads hop to the server thread as small tasks and share one
  per-tick budget** (the one mechanism): a walk needing a live block-state
  read (`hasChunk` / `getBlockState`) posts a small server-thread task (the
  read and the resume of the worker with its answer) and yields. The tick
  hook drains those tasks in the tick under **one shared per-tick budget**
  (all queries together, ≤ 2 ms/tick), not per query and not unbounded. A
  fine read the budget did not reach stays queued for the next tick — the
  walk is still **in-progress** (waiting on its fine-read task), never a
  cut-off, never `none`. Server-level reads are only ever done by this
  server-thread task, never on the HTTP handler thread and never on the
  worker. What happens to an in-progress walk depends only on its caller:
  - the **route** awaits its walk future up to the route's handler await,
    which is the api-http single configured timeout value (no per-handler
    literal); if that expires while the walk is still waiting on a queued
    fine-read task (which includes a fine read the shared per-tick budget
    has not yet reached, and is the only in-progress state: there is no
    separate worker-reply state), the route answers the documented 503
    with `"reason": "in_progress"`. The queued task stays queued and is
    drained under the budget on a later tick; the walk is never ended by the
    budget, only by its own caller's timeout (a walk the timeout ended with
    no fine read pending — the worker still walking — is `"reason":
    "cut_off"`). An in-progress walk is never reported as `none`.
  - the **direct behaviour path** has no caller timeout: its walk stays
    in-progress for as long as its fine read is queued, and the behaviour
    keeps using its existing scan fallback the whole time (see the next
    bullet).
- **The direct behaviour path does not wait in the tick**: `MineBehavior` /
  `WideSearchBehavior` (on the server thread) issue the query and return
  without waiting; the answer is read on a later tick (pending → the
  existing scan fallback, never a 50 ms in-tick wait). No bound is waited
  on the server thread and the direct path has no timeout of its own: its
  walk's answer is consumed only after a later tick's fine-read drain has
  resumed the walk (the caller polls the walk's result on later ticks), and
  until then the caller uses its existing scan/cell fallback — a fine read
  the budget has not reached simply means the caller keeps falling back.
- **Absent and never-generated targets settle as `none`**: a shell whose
  candidate cubes are all built (the snapshot's `Mask` is answerable, not
  pending) and yield no hit answers `nearest: null` (none) — a finished
  extent with nothing in it is a final `none`, not a cut-off or pending.
  A cube whose columns are finished-and-empty (`CoarseCube.noneLoaded()`
  with `neverGeneratedCount() > 0`, marked by `markNeverGenerated` when a
  column read finds no saved data) does not hold the shell pending, is
  counted per shell as `never_generated`, and contributes no hit. There is
  no separate index answering "no candidate cube": the answer comes from the
  walk over the published mask snapshot (built cubes' coarse occupancy) and
  the per-cube never-generated flags it carries. A **partial** answer
  (`"partial": true`, run 13 §12h.3; lead condition 2026-12-29 10:23Z) is
  never read as `none`: a bot caller (`MineBehavior`, `WideSearchBehavior`
  and the other direct callers) treats `partial` + `nearest: null` as "not
  found yet" — it keeps its scan fallback, does not record the extent as
  proved empty (`queryCompleteRadius` / `queryTried`), and never settles
  the search on it; only a complete answer (not partial) with every shell
  built, loaded and hitless settles as `none`.
- **Build and drain/rebuild paths are budgeted and resumable**: the
  drain/rebuild path (`WorldQueryStore.requeueUnknownCubes`, called from
  `WorldQueryService.tickUnguarded` before the build slice; measured 1010
  landed cubes → 2.2 s in one tick) runs in bounded slices under the tick's
  per-tick budget instead of to completion inside one tick; the slice cursor
  (the landed-column index and cube index reached) is held by the tick's
  drain state (the store/tick-unguarded side, not per call), the drain
  resumes from it on the next tick, and a slice that stops between cubes
  leaves later cubes' `staleUnknown` unset and unqueued until the resume —
  the write path for a landed column is idempotent (`staleUnknown` is
  already true) so a resumed slice never double-queues; the build path keeps
  its per-store per-tick budget.
- **The worker never reads or mutates the live store**: the walk reads the
  coarse masks from a **published, immutable coarse-mask snapshot**; it
  never calls the live `WorldQueryStore.cube(...)` / `pending(...)` and
  mutates nothing. Queueing an unbuilt, dirty or stale cube and the
  `pending` answer are handed back to the server thread as requests applied
  there; a cube past `REVERIFY_TICKS` still answers from the snapshot and is
  re-queued on the server thread (stale-while-revalidate).
- **Answer and cut-off semantics are unchanged, and the two 503s are
  distinguishable**: the route's 503 body names `"reason": "cut_off"` when
  the route's handler await expired while the worker was still walking with
  no fine read pending, and `"reason": "in_progress"` when it expired while
  the walk was still waiting on a queued fine-read task (one the per-tick
  budget has not drained yet); never a `nearest: null`; a cut-off is never
  "none".
- **The tick accounting shows the split**: `query_ms` is only the
  server-thread time actually spent on query work (the fine-read tasks);
  the walk's own wall time is reported separately (`walk_ms`, worker-side,
  outside the identity); `drain + build + live + query + other` equals the
  sum of the active events' elapsed on the sums across the window, not a
  single line's `max_ms`.
- **Each call runs its own walk (no serialization is added)**: a worker pool
  runs a walk per caller; no walk is started for a shell whose cubes are
  still pending.

#### Scenario: The server thread does not block on a query

- **WHEN** the route handler issues a query through its server-thread
  task, and a walk that is slow (or a long fine-read queue) is running
- **THEN** the server-thread task returns control immediately after issuing
  the query; the handler thread awaits the walk's result up to the route's
  configured handler await (the api-http single timeout value); the server
  thread is never joined, waited or spun on by the walk or the handler; the
  tick's `query_ms` is at most the fine-read work the tick did (≤ the
  per-tick budget), not the walk time

#### Scenario: During N concurrent searches, per-tick server-thread query time stays inside the budget

- **WHEN** N concurrent route searches each have a fine read queued at the same time
- **THEN** in every tick the server thread spends at most the shared
  per-tick query budget (≤ 2 ms) across all of them on fine-read tasks; a
  fine read the tick did not reach stays queued for the next tick and its
  walk stays in-progress (never ended by the budget; a walk's caller decides
  what an in-progress walk answers: the route's documented 503
  `"reason": "in_progress"` when its handler await expires, the direct
  path's scan fallback)

#### Scenario: The direct behaviour path returns without waiting

- **WHEN** `MineBehavior` or `WideSearchBehavior` issues a query on the
  server tick thread
- **THEN** the call returns at once without waiting for the walk or a fine
  read; the answer is read on a later tick, and while it is pending the
  caller uses the existing scan fallback; no 50 ms in-tick wait occurs

#### Scenario: Absent and never-generated targets settle as none

- **WHEN** every cube of a shell's extent has settled (built, with
  never-generated columns counted as empty) and yields no hit, or a cube's
  columns are finished-and-empty and marked never-generated
- **THEN** the answer is `nearest: null` (none), never a cut-off, pending or
  an unloaded column; the shell's `never_generated` count carries the
  never-generated columns and holds nothing pending

#### Scenario: A partial answer with null nearest is "not found yet" for a bot caller (run 13)

- **GIVEN** a direct-path caller (`MineBehavior` or `WideSearchBehavior`)
  reads a partial answer body (`"partial": true`, some shells walked, the
  rest `"pending": true`) whose `nearest` is `null` for the target
- **WHEN** the caller decides what the answer means (its complete/decide
  step)
- **THEN** it treats the result as "not found yet", not "none in range":
  it does not mark the extent complete or proved empty, it keeps its scan
  fallback, and it never records the target as settled absent; a complete
  (non-partial) answer with every shell built, loaded and hitless is still
  the only `none`

### Requirement: Errored Column Reads Are Retried Bounded, Then Settle Unreadable

The world_query index SHALL not stall on a saved-data read that errors. A
column whose read fails SHALL stay PENDING (unknown, never created) and SHALL
record its exception class and message once per distinct cause, counted in
the 5 s tick accounting line. The tick's column-retry sweep SHALL re-issue
the read after `COLUMN_RETRY_TICKS = 100` ticks on the tick clock, at most
`MAX_COLUMN_READ_ATTEMPTS = 3` reads per column, with or without a walk
alive (an errored column is not left PENDING until a query rebuilds its
cube); a read that then succeeds SHALL settle the column and the holding
cube SHALL rebuild (unknown-landed). After the last attempt fails the
column SHALL be marked UNREADABLE — not PENDING — so it is never re-requested,
the holding cube is re-queued once, rebuilds and is no longer pending, and
the shell answer carries the unreadable column count. The 5 s line SHALL carry
`cubes_requeued` (every `queue()` that enqueues an already-built cube, by
the path that made it: `dirty`, `walk-requested`, `unknown-landed`,
`re-verify`), `cubes_first_built`, `priority_builds`, `column_read_errors`
(by cause) and `unreadable`. While a query is pending, the cubes its walk
asks for SHALL be built from a priority queue before background cubes.

#### Scenario: An errored column read is retried and the cube settles

- **WHEN** a cube's build requests the saved-data read of an unloaded column,
  the read errors, and `COLUMN_RETRY_TICKS = 100` ticks pass on the tick
  clock with no query and no walk alive
- **THEN** the first read leaves the column PENDING and not in flight, the
  error class and message are logged once per distinct cause and counted; the
  tick's retry sweep re-issues the read with no walk or rebuild needed; a
  succeeding read settles the column (ABSENT for no saved data, READY for
  parsed data), the holding cube is re-queued (unknown-landed) and rebuilds
  to a non-pending state

#### Scenario: A column that exhausts the retry cap settles as unreadable

- **WHEN** a column's saved-data read errors on every attempt, with queries
  stopped and no walk alive
- **THEN** the tick's retry sweep reads the column at most
  `MAX_COLUMN_READ_ATTEMPTS = 3` times, at a spacing of at least
  `COLUMN_RETRY_TICKS = 100` ticks; after the cap the column is marked
  UNREADABLE (never PENDING, never re-requested), the holding cube is
  re-queued once, rebuilds, is no longer pending, and `pending` reaches 0; a
  shell answer carries the `unreadable` column count alongside
  `never_generated`

#### Scenario: A pending query's shell builds ahead of the background queue

- **WHEN** a query is pending for an R64 shell while the background queue
  holds a large number of cubes
- **THEN** the cubes that shell asks for are built from the priority queue
  before background cubes, `priority_builds` counts them, and the R64 shell
  answers within a few seconds

### Requirement: A Walk Does Not Re-Queue Built Cubes, Drains at the Budget, and Ends With Its Caller

The world_query store SHALL NOT rebuild a cube that a live walk already
caused to be built: `applyQueueRequests` SHALL skip a key whose `built`
entry is healthy (not dirty, no rebuild pending, no unknown columns) and
covers the requested targets — fresh or past `REVERIFY_TICKS` alike, since
a stale mask is still served (stale-while-revalidate) — and SHALL return
the skipped keys so `applyRequests` drops them from the walk's request map
— the walk's request map SHALL hold only keys the walk still needs work
for (absent, dirty, unknown, not covering the targets) and the per-tick
hand-back only those. The store's own stale read (`cube()` past
`REVERIFY_TICKS`) still re-queues the cube for `re-verify` in the
background; a walk hand-back never counts it. A shell's live candidate cells' fine reads SHALL be posted
nearest-first in small batches to the server thread, each fine task capped
at `MAX_BATCH_POSITIONS = 4096` candidate positions (run 12, §12g; the cell
count per task follows from the position cap) and the tick SHALL drain as many
reads as fit in the per-tick budget (`FINE_READ_MS_PER_TICK = 2` ms) — reads per
tick are bounded by the budget, never by a count of 1 — resuming a batch
that hits the budget from the position reached, counted once in
`fine_batch_carry` per cut. The walk SHALL stop posting batches for a
target once its best confirmed hit is closer than the minimum distance of
every unread cell. A walk started off the server thread
SHALL carry its caller's bound (the route's `ROUTE_BOUND_MS = 400`, the
value the api-http handler awaits as `WORLD_QUERY_CAP_MS`; the direct
path's `DIRECT_BOUND_MS = 50`) and SHALL end (answer or cut-off) when the
bound passes; an expired walk SHALL be removed from the active-walk set on
the next tick and apply no further requests. After queries stop, no walk
stays alive, the errored-column retry sweep settles any errored column,
and `pending` SHALL fall to 0 with no block changes.

#### Scenario: A built cube is not re-queued by a walk that keeps running

- **WHEN** a walk requested a cube, the cube is built (healthy and
  covering the targets — fresh, or already past `REVERIFY_TICKS` when the
  walk waited long enough on fine reads or a later shell), and the walk's
  next tick hand-back runs while the walk is still alive
- **THEN** `applyQueueRequests` skips the key, `cubes_requeued` does not
  count it, the cube is built once, and `pending` falls monotonically to 0
  after queries stop with no block changes

#### Scenario: A cell's fine reads drain at the 2 ms budget, not one per tick

- **WHEN** a candidate 8³ cell has 512 candidate positions and the shell's
  batch (a small read-capped task, at most `MAX_BATCH_POSITIONS = 4096`
  positions) carries it
- **THEN** the tick's drain runs the batch's reads until the 2 ms budget is
  spent (all 512 in one tick when they fit) and returns the answers in one
  reply to the worker; reads per tick are bounded by
  `FINE_READ_MS_PER_TICK` alone, never by a count of 1; a batch that hits
  the budget resumes next tick from the position reached and counts once in
  `fine_batch_carry`

#### Scenario: A common block near spawn answers 200 with a hit inside the handler await

- **WHEN** a query for a common block (stone or dirt) near spawn runs on a
  loaded area with a large background queue pending
- **THEN** the route answers 200 with `nearest` non-null inside the
  configured api-http handler await (`WORLD_QUERY_CAP_MS`): the shell's
  cubes build first and the cell's fine reads drain at the budget

#### Scenario: A walk ends after queries stop

- **WHEN** a route query's handler await expires, or a direct query's
  bound passes, and no further queries are issued
- **THEN** the walk carries its caller's bound (`ROUTE_BOUND_MS` /
  `DIRECT_BOUND_MS`, not 0), ends (cut-off or answer) when the bound
  passes, is removed from the active-walk set on the next tick, and applies
  no further requests; no walk stays alive or re-adds cubes after queries
  stop, the retry sweep settles any errored column, and `pending` reaches 0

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

### Requirement: A Pending Ring Is Waited For Inside the Walk Bound (run 9)

A walk that finds a ring pending SHALL NOT answer that ring `pending` and
move on while its bound still has time. The walk worker SHALL wait for the
store to settle the ring — off the server thread, re-reading the store's
current state (not the snapshot frozen at walk start) — and SHALL ask the
store's priority queue for the pending ring's cubes so the tick builds
them first. The wait SHALL be a bounded wait on the store's named change
signal: `WorldQueryStore` carries a NEW `changeLock` and
`Condition changeCondition`; `WorldQueryStore.publish()` takes
`changeLock`, increments `changeGen`, swaps `maskSnapshot`/`snapshot`, and
signals `changeCondition` whenever the published state changes, and the
worker calls `WorldQueryStore.waitForChange(sinceGen, posted)` where
`posted` maps each key the walk posted for the pending ring to the
`maskGenOf(k)` it read just before posting it — returns at once if
`changeGen != sinceGen` or any posted key's `maskGen` differs from its
`posted` value, otherwise awaits the signal for at most the slice
(min(remaining bound, 25 ms)) — then takes a fresh `MaskSnapshot` from
`WorldQueryStore.maskSnapshot()` and re-checks the ring against it. The
store SHALL also keep a per-key `maskGen` counter, bumped in `publish()`
for the keys whose pending bit or answerability changed since the last
publish and every key first published while pending (starts at `1L`), published as an immutable `long[] maskGenBySlot` read through
`long maskGenOf(Key)` (and `Map<Key,Long> generationsOf(Iterable<Key>)`);
the walk records each posted key's generation in its own `Requests`
entry before posting its request and treats a key as still outstanding
only while that generation is unchanged — a wait SHALL return as soon as a
posted key's generation moves, so a ring that settles wakes the walk
without waiting out the slice; after each `waitForChange` return the WALK
(not the tick) removes from its `posted` set every key whose `maskGenOf`
moved since `gen0` and keeps the rest in `Requests.queue`. The ring SHALL be answered
`pending` (with `built: false`) only
when the walk's bound ends while the ring is still pending, or the caller
cancelled the walk. A ring that settles inside the bound SHALL run its
fine cells at the shared per-tick budget, so a common block (stone or
dirt) that is in the world only as saved data — in a chunk that is
generated on disk and NOT loaded — answers with a non-null `nearest` at
R=64 within the configured api-http handler await (`WORLD_QUERY_CAP_MS`)
once the ring is built; the answer's `built` is true, `pending` is false,
and no chunk is loaded by the query.

#### Scenario: A saved-only column answers a common-block query at R=64

- **WHEN** a query for a common block (stone or dirt) asks R=64 around an
  origin whose chunk columns are unloaded (not loaded, never read live)
  and the area's saved data exists on disk with the block in it, and no
  chunk registration happens (the query never loads a chunk)
- **THEN** the walk waits (off the server thread, inside `ROUTE_BOUND_MS`)
  for the ring to build from saved data, the ring's fine cells are read at
  the shared budget, and the answer is 200 with `nearest` non-null within
  `WORLD_QUERY_CAP_MS` (or, for a cold store, within a few seconds of the
  first ask and within `WORLD_QUERY_CAP_MS` on the next); `built` is true
  and `pending` is false for the shell that holds the block

#### Scenario: A pending ring answers pending only after the bound

- **WHEN** the store cannot settle a ring inside the walk's bound (cubes
  queued behind a large backlog, or an unreadable column still settling)
- **THEN** the walk keeps waiting until the bound passes, and only then
  answers that ring `pending` with `built: false`; the walk ends at the
  bound and applies no further requests, and the active-walk set is empty
  on the next tick

### Requirement: One Shared Per-Tick Budget (run 9)

The world_query tick SHALL spend ONE shared budget per tick across its
work phases: `TICK_BUDGET_MS = 2.0` ms (the single configured value) for
the fine-read drain, the per-store column slices (landed-column drain then
settled-column drain) and the cube build slice together, in that order —
the order `tickUnguarded` runs them. `drainStoreEvents()` runs first in
the tick body — inside the same 2 ms budget (run 13, §12h.2: every
server-thread item of the tick body runs under the one budget or is
bounded/spread across ticks; `other_ms` is near zero). The walk hand-back
loop (and the per-tick bookkeeping beside it: the errored-column retry
sweep, the per-store dimension lookup, the after-build snapshot publish)
runs after the budgeted phases and is bounded to two ticks: the walk
hand-back and the snapshot publish are time-boxed slices inside the same
2 ms budget and a slice that runs out carries its remaining items to the
next tick (a walk's `Requests` and a store's dirty publish flag are
durable, so a carried item is applied on the next tick and nothing is
lost); the retry-sweep scan advances a bounded number of columns per
tick; the hand-back does not wait on the server thread (the walk, not
the hand-back, waits for the settle and drops its own `posted` keys
whose `maskGen` moved, 12e.1). No phase SHALL carry its own separate budget. Each
phase SHALL receive what the previous phases left of the shared budget —
except the build slice, which when cubes are queued receives its reserved
0.75 ms slice as stated below — and a phase that starts with no budget
left SHALL NOT run. When cubes are queued
to build (a store with a non-empty queue or a build in progress), the fine
drain SHALL be limited to `TICK_BUDGET_MS − BUILD_RESERVE_MS` (run 12, §12g.3:
`BUILD_RESERVE_MS = 0.75` ms) so the build slice is always given its
reserved slice of the shared budget — the build slice stops at the end of
its slice and the unused part of the slice returns to the fine drain for the
rest of the tick; when no cube is queued the drain keeps the whole budget.
`query_ms` remains the drained fine-read work only, inside the per-tick
identity; `walk_ms` remains the worker's walk wall time, outside it. The
5 s accounting line's `avg_ms` per
active tick (the whole tick body, including `other_ms`) SHALL NOT exceed
the one configured budget — `avg_ms <= 2.0` ms per active tick when the
phases are doing work (run 13, §12h.2; the earlier `<= ~3 ms` allowance is
withdrawn) — and `other_ms` (the part of the tick body not in the work
phases and the live reads) SHALL be near zero (see "The Tick Body Spends
Its Whole Budget Under One 2 ms Cap (run 13)").

#### Scenario: Phases share one 2 ms budget in a tick

- **WHEN** a tick has fine reads to drain, landed columns to re-queue from
  and cubes to build all at once
- **THEN** the fine drain, the landed and settled drain slices and the
  build slice each get only what is left of the 2 ms shared budget (the
  walk hand-back runs after them as a time-boxed slice inside the same
  budget; its remainder carries to the next tick — run 13, §12h.2); the measured tick body is
  bounded by that budget, not by the sum of per-phase budgets; with the
  phases cheap the build runs in the same tick after them, and with the fine
  drain consuming the budget it is limited to `TICK_BUDGET_MS −
  BUILD_RESERVE_MS` so the build still gets its reserved 0.75 ms slice in
  the same tick, the unused slice returning to the drain (run 12, §12g.3)

### Requirement: A Walk Does Not Re-Request a Queued or Built-Unknown Cube (run 9)

A walk hand-back SHALL NOT re-request a key that is already in the store's
`queued` map with targets covering the request (it is already being built),
nor a built cube whose unknown columns have a saved-data read in flight or
a retry due. `applyQueueRequests` SHALL skip those keys and return them,
and the caller SHALL drop them from the walk's request map; `cubes_requeued`
SHALL NOT count them as `walk-requested`. Under load, while walks run on
a large pending area, `cubes_requeued.walk-requested` SHALL count only keys
that genuinely need the walk's re-request (not built and not queued,
dirty, not covering the targets).

#### Scenario: A walk's repeated hand-backs do not re-queue a queued cube

- **WHEN** a walk requests a cube that is not built yet, the cube is queued
  and the walk's next tick hand-back runs before the cube is built
- **THEN** `applyQueueRequests` skips the key, the walk's request map drops
  it, `cubes_requeued` does not count it, the cube is built once, and
  `pending` falls to 0 after queries stop

#### Scenario: A walk does not re-request a cube whose unknown column is being read

- **WHEN** a built cube has an unknown column whose saved-data read is in
  flight (or whose retry is due in the retry sweep) and a walk re-requests
  it on its next tick hand-back
- **THEN** the key is skipped and dropped from the walk's map, the cube is
  rebuilt only when the column lands (unknown-landed), and the walk does
  not drive its rebuild

### Requirement: A Column at the Read Cap With No Read In Flight Settles Unreadable (run 9)

A column that reached `MAX_COLUMN_READ_ATTEMPTS`, has no read in flight
and is still PENDING SHALL settle UNREADABLE on the tick's retry sweep
(not skipped as "settled by land()"): it is marked UNREADABLE, counted in
`unreadable`, never re-requested, and its holding cube is re-queued once
(unknown-landed) and rebuilds to a finished state. `pending_unknown` SHALL
reach 0 at idle once every column has landed or settled, and no cube SHALL
stay pending with no read in flight and no retry due.

#### Scenario: A column left PENDING at the read cap settles on the next sweep

- **WHEN** a column has `attempts >= MAX_COLUMN_READ_ATTEMPTS`, no read in
  flight, and its state is still PENDING
- **THEN** the next tick's retry sweep marks it UNREADABLE, its key is
  queued in `settled`, its holding cube is re-queued once and rebuilds
  with the column settled (unreadable, not unknown), and `pending_unknown`
  falls to 0 at idle

### Requirement: Route Walks Are Accounted Like Direct Walks (run 9)

The route's off-thread walk SHALL record its accounting like the direct
path's, through the same `recordSearchAccounting(elapsedNs, walkNs, …)`:
the worker's walk wall time (`walk_ms`) appears in the 5 s line when the
route serves a query, and the fine reads that walk's cells drain are the
tick's own drained fine-read work (`query_ms`, `fineNs`), counted inside
the per-tick identity. A route walk SHALL NOT add server-thread time of
its own to `query_ms` (its call passes `elapsedNs = 0`, as the direct
path does at :1601); `walk_ms` stays outside the per-tick identity, as
its definition already says. So a run's searches are visible in the
accounting and not reported as `query_ms=0, walk_ms=0`.

#### Scenario: A route query shows its walk in the accounting line

- **WHEN** the route issues a walk through the off-thread path, the tick
  drains at least one of its fine reads, and the 5 s accounting window
  flushes
- **THEN** `query_ms` (the drained fine reads) and `walk_ms` (the worker's
  walk wall time) are non-zero for that window, `query_ms` is inside the
  tick identity `drain + build + live + query + other = elapsed`, and
  `walk_ms` is reported beside it, not inside it

### Requirement: The Fine Scan Is Nearest-First With Early Exit (run 12)

For each open target in a shell, the walk SHALL visit the shell's candidate
cells nearest-first (by the cell's minimum possible squared distance to the
origin) in SMALL batches, and SHALL stop and answer as soon as a confirmed
hit is closer than the minimum distance of every candidate cell not yet read:
the walk SHALL NOT post a further batch for that target once no remaining
cell can reach the best confirmed hit (the existing strict-reach rule — equal
distance still reads, so the tie-break by lower x, then lower z, then lower y
is exact). A common block near spawn (an all-hit shell) MUST be answered from
the first batch or two; a rare target whose inner cells read empty SHALL
still be found in an outer cell and end the scan once no unread cell can
reach it.

#### Scenario: A common block near spawn answers from the first batch or two

- **GIVEN** an all-hit shell around the origin for a common target (stone or
  dirt) and a route walk over a loaded area
- **WHEN** the walk sends the shell's candidate cells nearest-first in small
  batches
- **THEN** after the first (or second) answered batch the best confirmed hit
  is closer than the minimum distance of every unread cell, the walk answers
  with a non-null `nearest`, and it posts no further batch for that target
  (the count of fine tasks posted before the answer is small)

#### Scenario: A rare target found in an outer cell ends the scan

- **GIVEN** a target whose inner cells read empty and whose only hit is in an
  outer cell of the shell
- **WHEN** the walk has read the inner cells (no hit), then reads the outer
  cell
- **THEN** the nearest hit in the outer cell is recorded, no unread cell can
  reach it, the walk stops reading and answers with that hit, and the per-task
  read cap was never exceeded

### Requirement: A Fine Task Is Capped by Reads, Not Cells (run 12)

One fine task SHALL carry at most `MAX_BATCH_POSITIONS = 4096` candidate
positions (the read cap; cells per task follow from it — an 8³ fine cell has
up to 512 in-ring positions, so at most 8 full cells), so any one task
completes in about one 2 ms tick's drain slice (or two with the build slice
reserved) and a budget cut resumes it at its cursor on the next tick. The
read cap is a single constant; the position count of a posted task
(`xs.length`, the actual positions carried — not `cells × 512`) SHALL NOT
exceed it, so a task may carry more cells when the cells are partial (fewer
than 512 positions each) and at most 8 full ones.

#### Scenario: A task never carries more than the read cap

- **WHEN** a route walk scans a shell with many live candidate cells
- **THEN** every fine task it posts carries at most `MAX_BATCH_POSITIONS =
  4096` positions, the cell count per task follows from the position cap (at
  most 8 full 512-position cells), and a task that hits the tick budget is
  carried and resumed from its cursor

### Requirement: The Build Slice Is Reserved Inside the One 2 ms Tick Budget (run 12)

The tick SHALL keep ONE shared per-tick budget `TICK_BUDGET_MS = 2.0` (run 9
§12e.2) and, when cubes are queued to build (a store with a non-empty queue
or a build in progress), SHALL limit the fine drain so the build gets a
reserved slice of that budget (`BUILD_RESERVE_MS = 0.75` ms): the drain is
given at most `2.0 − 0.75 = 1.25` ms, the build runs next in the same
budget, and the unused part of the slice returns to the fine drain for the
rest of the tick. When no cube is queued the drain keeps the whole 2 ms. No
phase has a budget of its own: the total stays one 2 ms per tick
(`drain + build + live + query + other == elapsed`). A window with queued fine
work (fine carry > 0) MUST still build cubes: `cubes_built > 0` and
`build_ms > 0` whenever cubes are queued.

#### Scenario: A window with fine carry still builds cubes

- **WHEN** concurrent route walks keep the fine queue carrying (fine carry >
  0) while cubes are queued to build
- **THEN** the tick still spends its reserved slice in `tickBuildNanos`,
  `cubes_built > 0` and `build_ms > 0` in that window, the total per-tick
  budget is one 2 ms, and the unused slice returns to the fine drain

### Requirement: A Starvation Warning Is Logged Once Per Window (run 12)

When a 5 s accounting window flushes with `build_ms == 0.0`, cubes still
queued (`pending > 0`) and `fine_batch_carry > 0`, the service SHALL log one
warning line for that window naming the window's numbers; a healthy window
logs no warning, and the warning is never logged more than once per window.

#### Scenario: The run-11 failure shape logs one warning per window

- **WHEN** a tick window has queued cubes, fine carry > 0, and no build ran
- **THEN** one warning line is logged for that window with the numbers, and
  no second warning is logged for the same window

### Requirement: The First Cube Build Is Warmed Up Off Every Query's Clock (run 12)

At server start the service SHALL run one throwaway cube build (a scratch
store/cube whose result is discarded and never served by the route) so the
first real build does not pay the cold-JIT stall (~430 ms measured in run 11).
The warm-up runs once per server start, is not on any query's clock (it
contributes to no query's `walk_ms` or `query_ms`), and is logged once as
`warmup_ms`.

#### Scenario: The first real query does not pay the cold-JIT build stall

- **WHEN** the server has just started and the first route query arrives
- **THEN** the throwaway warm-up build has already run, the first query's
  shell build runs in the normal tick budget (not 430 ms), and the warm-up
  appears in no walk's or query's timing

### Requirement: The Shell Walk Stops at the Innermost Hit Shell (run 13)

The walk SHALL stop walking shells as soon as the innermost shell that holds
a hit has produced it: when every target has a confirmed hit in the shells
walked so far, the walk SHALL end at the end of that shell and SHALL NOT
walk, read, queue or report any later shell. A shell after a hit SHALL NOT be
reported as pending (so the answer is never `pending: true` because of a
later shell, and the shells list ends at the hit shell), a target's `nearest`
SHALL NOT be `null` for a target whose hit is in the hit shell, and the walk
SHALL NOT answer `pending` or `null` when a built inner shell already holds
a hit. A target still open after the innermost shells are walked (a hit in a
later shell) is found in that shell as before, and a ring the walk waited on
inside its bound is answered from the first shell that holds the hit once it
settles.

#### Scenario: An off-spawn query answers from the innermost shell that holds the hit

- **GIVEN** the off-spawn location (-48, -300) (a cold column whose saved
  data the run-12 live server read, the ground truth: a common block hit
  25.5 blocks from the origin, within shell 64) and an R64 query whose
  shells are not all built when the walk starts
- **WHEN** the shell-64 ring settles (the walk waits on it inside its bound)
- **THEN** the walk answers from the innermost built shell with that
  25.5-block hit (`nearest` non-null, distance 25.5), no later shell (128,
  256) is walked or reported pending, `pending: true` is false and the
  `cutOff` is false; the run-12 answer (shells 64/128/256 pending,
  `nearest: null`, `still_pending: true`) is red

#### Scenario: A near hit answers before the walk's bound

- **WHEN** a route query runs over built cubes with an all-hit shell whose
  hit is a few blocks from the origin
- **THEN** the walk ends at the end of that shell, the answer is 200 with a
  non-null `nearest`, the server time is clearly under the 400 ms bound (the
  walk does not pay for the later shells' cubes), and no shell after the hit
  shell appears in the answer

### Requirement: The Tick Body Spends Its Whole Budget Under One 2 ms Cap (run 13)

Every server-thread item of the world_query tick body SHALL run under the ONE
shared 2 ms budget (`TICK_BUDGET_MS = 2.0`) or be bounded/spread across
ticks, so `other_ms` (the tick body not attributable to the work phases and
the live reads) is near zero: the per-tick `drainStoreEvents()`, the
errored-column retry sweep (`GhostSource.ColumnStore.tickRetry` — a bounded
number of columns examined per tick, the rest on the next tick, so an
all-errored column map is never walked in one tick), the per-store dimension
lookup (`hasLevel`) only for stores with queued work, the walk hand-back loop
(`applyQueueRequests`) and the snapshot `publish()` (including the publish
the build does, and an explicit/pending publish after the budgeted phases,
one time-boxed publish slice with a dirty flag so a deferred publish is never
lost) SHALL be time-boxed slices inside the same budget or carry over to the
next tick. The 5 s accounting line's `avg_ms` per active tick SHALL be `<=
2.0` ms (the configured budget itself, not a multiple of it), and `other_ms`
SHALL be small (near zero; the only remaining other-cost is the fixed
per-tick bookkeeping that cannot be bounded away). No timeout is widened
(`ROUTE_BOUND_MS` / `WORLD_QUERY_CAP_MS` 400 ms and the 50 ms grace stay).

#### Scenario: Every work item of the tick is inside the budget

- **WHEN** a tick has fine work, landed columns, queued cubes and a live
  walk with queued requests, and the retry sweep has columns to examine
- **THEN** the tick body's elapsed time is the 2 ms budget plus the fixed
  per-tick bookkeeping only; `other_ms` is near zero; `avg_ms` over the
  window is `<= 2.0`; the walk hand-back and the publish are applied within
  their slice or carried to the next tick; the retry sweep examines at most
  its bounded batch of columns per tick and the remaining columns are
  examined on later ticks (nothing errored is skipped forever)

#### Scenario: A deferred publish is not lost

- **WHEN** the after-build publish runs out of its slice with cubes built
  since the last publish
- **THEN** the store's snapshot is republished on the next tick within the
  same budget before any query reads the store, and no query observes a
  built cube as `pending`

### Requirement: A Saved Column Answers Every Target, and an Incomplete Answer Says So (run 13c)

Lead decisions 2026-12-29 12:33Z (run-13c trace, `docs/world-query-run13c-trace-3a80dc9.md`).

- **Saved columns are target-agnostic**: the column store SHALL keep every
  non-air palette block of a saved section when it parses the column, never
  only the target ids of the query that first requested the column. A
  column that settled READY for one query's targets SHALL still answer a
  later query for other targets (the stored label is compared to the later
  query's target names), so an off-spawn column first read for one target
  set never hides the blocks of another target set. The parse never
  re-reads the region file for a new target set.
- **One completeness rule for every 200**: an answer is complete only when
  every target has a confirmed hit, or every shell of the ladder to the
  radius is built and not pending. Any other answer — the walk's own
  bounded Outcome (bound reached, pending shell, or cut off) as well as the
  handler-deadline snapshot — SHALL carry `"partial": true` and list every
  shell it did not finish as pending (`built: false`, `nearest: null`),
  with the target's `"built": false`. A cut-off shell recorded with
  `built: false` SHALL serialize `"built": false`, never `true`.
- **503 only when nothing is answerable**: the walk SHALL publish its best
  answer after every completed shell, including the all-hit shell that
  ends it, and the handler-deadline snapshot SHALL return whatever hits and
  built shell records exist (marked partial only when incomplete). A walk
  that found hits therefore never ends as 503.

#### Scenario: A saved column parsed for one target set still answers other targets

- **GIVEN** an unloaded chunk column whose saved section palette holds dirt,
  grass and deepslate, first read for a query whose only target is stone
  (the column settles READY with no stone)
- **WHEN** a later query asks for stone, dirt, deepslate and grass at the
  same column
- **THEN** the later query finds the dirt, deepslate and grass in the READY
  column (the saved data answers every target), and the region file is not
  read again

#### Scenario: A walk's own bounded answer with an unbuilt shell is marked partial

- **GIVEN** a walk that ends at its own 400 ms bound (or is cut off) with a
  shell to the radius not built (`pending`) and no hit for the target
- **WHEN** the answer is serialized
- **THEN** the body has `"partial": true`, the target has `"built": false`
  and `nearest: null`, and every unfinished shell of the ladder is listed
  `"built": false, "pending": true`; a complete answer (every target hit,
  or every shell to the radius built) has no `"partial"` marker

#### Scenario: An all-hit walk never ends as 503

- **GIVEN** a route walk whose shells up to the hit shell are built and the
  hit shell holds a confirmed hit for every target, and whose handler
  deadline passes before the walk's Outcome is read
- **WHEN** the handler deadline passes
- **THEN** the handler answers 200 with the walk's published answer (the
  hit, the built shells before it), never 503; 503 is returned only when no
  shell is built and no hit is confirmed

### Requirement: A Small Radius Walks the Ladder From the Innermost Shell (run 13d)

Lead send-back 2026-12-31 04:26Z (run-13c measurement, finding A).

- **Every radius below the top of the ladder starts at the innermost shell**:
  the shell sequence of a supplied radius below 512 SHALL be the ladder from
  32 up to and including the supplied radius — 64 → 32, 64; 128 → 32, 64,
  128; 256 → 32, 64, 128, 256 — exactly as a radius of 512 or more already
  walks 32, 64, … up to its radius. Only a radius below the ladder's first
  value keeps its own value as the first shell (16 → 16, 32, 64, …; 1 → 1,
  32, …), and a radius off the ladder (100) walks the ladder up to it and
  then its own value. The walk never starts on its biggest shell.
- **The walk's best answer is published through its bound**: the walk
  SHALL publish its best answer when it makes progress (a confirmed fine
  hit, a saved-column hit, a built shell record) and again when its bound
  arrives, before the walk ends. A walk through the ladder (an
  innermost shell without a hit) that has confirmed a hit or read a built
  shell record SHALL therefore have published a partial answer by its bound
  even when it has spent the bound inside a pending ring, so the route
  handler answers 200 partial at its deadline instead of 503. Only a walk
  that has made no progress at all (no shell built, no hit confirmed)
  leaves the handler deadline to answer 503.

#### Scenario: A small radius walks the innermost shell first and finds a near hit there

- **GIVEN** a world where a radius of 512 finds dirt at the query origin,
  and the 32 shell (6 columns of cubes) is built while a larger shell (64,
  128 or 256) cannot be built inside the walk's bound
- **WHEN** a world_query asks for that target at radius 64, 128 or 256 from
  the same origin
- **THEN** the walk's first shell is 32, the dirt is found at distance 0.0
  inside the walk's 400 ms bound (not at the bound), and the walk ends at
  its innermost hit shell with `"partial"` absent
- **AND** when dirt is only outside 32 (at 40 blocks) and the 64 shell is
  built inside the bound, the 32 shell reports no hit and the 64 shell
  finds it — the ladder escalated as before

#### Scenario: A partial answer is published at the bound when the walk stalls inside a pending ring

- **GIVEN** a bounded walk that confirmed a hit (or has a built shell
  record) and is waiting inside a pending shell when its bound is reached
- **WHEN** the walk ends at its bound with its Outcome not yet read by the
  handler
- **THEN** the walk has published a partial answer before ending (its hits,
  its built shell records, every shell it did not finish pending, `"partial":
  true`), and the handler deadline answers 200 from it, not 503

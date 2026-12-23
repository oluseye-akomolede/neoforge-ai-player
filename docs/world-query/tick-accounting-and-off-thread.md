# World query: tick accounting, server-thread entry points, off-thread build estimate

Report for the lead's row `qitem-20261222221622-25b034ee76becb5b` (22:16Z): world_query
5th 2.8 run FAIL on `8a468b4` — lag 10–18 s, map never completes. This is an
analysis report, not a new code round; the only code change here is the (a) log line
the lead allowed ("apart from the (a) logging if you need it"). Everything below is
read from the code at this branch's HEAD plus the numbers from the lead's runs;
per-operation timings are labelled **estimate** unless measured.

## (a) The 5 s tick accounting line

One INFO line every 5 s while world query is active (a tick that built a cube, read
a live column, or ran a search walk; an idle window logs nothing). Logger
`aiplayermod.worldquery` (`WorldQueryService.LOGGER`):

```
world_query tick accounting: active_ticks={} avg_ms={} max_ms={} drain_ms={} build_ms={}
live_ms={} query_ms={} other_ms={} cubes_built={} columns_read={} pending={}
pending_unknown={} ghost_in_flight={}
```

Phases, all on the server thread unless noted:

| field | what it times |
|---|---|
| `drain_ms` | `requeueUnknownCubes(colStore)` — the ghost landing drain at the top of each tick (polls `ColumnStore.landed`, re-queues cubes holding a landed column) |
| `build_ms` | `tickBuild(2 ms)` wall time **minus** the live-read part |
| `live_ms` | time inside loaded-chunk section feeds (`feedOneSectionSlot` returning true), measured in `Stepper.step` around each slot |
| `query_ms` | the `/api/world_query` walk (`queryStore` → `CoarseQuery.run`), folded in by `recordSearchAccounting` in its finally, even when the 400 ms bound cut it |
| `other_ms` | the rest of the tick body: tick elapsed − drain − build (the store loop, counter drain, publish) |

`avg_ms = window elapsed / active_events`, `max_ms` the largest single event. The
events are ticks plus search walks; a 90 ms walk shows in `max_ms` with
`cubes_built=0` and `query_ms=90`. `cubes_built` counts cubes finished this window,
`columns_read` live columns fed, `pending` the build queue depth at the flush,
`pending_unknown` built cubes (or the in-progress cube) still carrying an unknown
column, `ghost_in_flight` saved-column reads requested and not yet completed on the
IO worker (`ColumnStore.inFlightTotal()`; an ABSENT never-generated column drops
out of it once its read completes).

Note the phases are per-window sums, not per-tick means; `active_ticks` mixes tick
and walk events, so the phase sum divided by `active_ticks` is the average event.
The previous line (`active_ticks avg_ms max_ms cubes_built columns_read pending`) is
kept and only extended, same field names.

## (b) Server-thread entry points of world query and their budget

| # | entry point | thread | bounded? |
|---|---|---|---|
| 1 | `AIPlayerMod` tick hook → `WorldQueryService.get().tick(server)` → `tickUnguarded`: `requeueUnknownCubes` then `tickBuild(2 ms)` | server (tick) | `tickBuild` checks the 2 ms budget **before every 16³ section slot** (`Stepper.step`), so a build overshoots by at most one slot. `requeueUnknownCubes` is **not budgeted** — see (c) |
| 2 | `/api/world_query` → `server.execute(...)` → `query(level, ox, oz, radius, targets, ROUTE_BOUND_MS=400, route=true)` → `queryStore` → `CoarseQuery.run` | server thread via `server.execute` | **400 ms** bound (route default). A walk that hits it returns no partial answer → HTTP 503. The rare-target fine scan is the cost: candidate 8³ cells × 512 positions × `fine.isTarget` → `level.getBlockState`, and the lead measured 63–202 ms |
| 3 | direct behaviour path `WorldQueryService.get().query(level, origin, radius, targets, …)` from `MineBehavior` / `WideSearchBehavior` | calling thread (the behaviour tick = server thread) | **50 ms** (`DIRECT_BOUND_MS`) |
| 4 | `GET /api/world_query/index` → `WorldQueryService.index(server)` | HTTP handler thread (not `server.execute`) | unbounded, but it only reads in-memory counters (`snapshot()`, `columnStores.pendingCount()`), no chunks |
| 5 | `WorldQueryEvents` (`onBlockChange`, `onChunkChange`, `onLevelUnload`) | server (event bus) | O(1) / O(6) per chunk column — a dirty mark, no reads |
| 6 | `ColumnStore.request` → `chunkMap.read` / IO worker parse | **off the server thread** (IO worker) | n/a — this is the off-thread read |

So the only unbudgeted server-thread work is `requeueUnknownCubes` (drain) and the
part of `tickBuild` before the first slot check; the route walk has a 400 ms cap,
which is two orders of magnitude above the 2 ms tick cap — a single `/api/world_query`
call can hold the server thread for up to 400 ms (that is the "server lag" the
lead saw on the map request).

## (c) The off-thread read: why no shell past the first ever builds in 60 s

Arithmetic from the code at this HEAD (numbers are exact from constants; the
per-operation costs are estimates because no loaded chunk exists in the unit tests
to time against and the 2.8 run's accounting lines are on the test server, not
readable from this worktree):

- **Ladder boxes** (`ShellGeometry`): 512 box = `n(512)=ceil(1025/64)=17` cube
  columns per side × 6 vertical → **1,734 cubes** (cumulative 24, 54, 150, 486,
  1,734 at s = 32, 64, 128, 256, 512). The lead's probe at (0,0) R=64 reported
  shells 128/256/512 = 113/366/1332 cubes — the shell ring count differs from my
  "cumulative box" count; either way the 512 shell is > 1,300 cubes.
- **Columns**: the 17×17 cubes span 17×4 = 68 chunk columns per side → 4,624 unique
  columns, each 24 sections (4 per column × 6 Y cubes) → **110,976 section
  feeds** for the full 512 box. Each cube is 16 columns × 4 sections = 64 slots.
- **2 ms/tick vs the work**: `tickBuild` spends ≤ 2 ms per server tick on building
  (50 ticks/s → ≤ 100 ms of build per wall second). One live section slot is
  ~20–60 µs (**estimate**: 4096 `states.get` + 4096 `feedSection` writes) and one
  ghost-apply slot ~10–40 µs, so the 2 ms budget fits roughly 33–100 slots per
  tick — a full 64-slot cube takes 1–2 ticks. 1,734 cubes → **1,734–3,500 ticks =
  87–175 s** of pure build time even when every chunk is loaded and no rebuild is
  needed. In the 60 s the map never gets past the first shell because a shell
  counts as pending if **any** cube in it has an unknown column, and the cube is
  rebuilt whole (all 64 slots: 16 columns × 4 sections × 4096 = 262,144 cell
  iterations) on every landing (`requeueUnknownCubes` marks `staleUnknown`,
  re-queues each cube that holds the landed column).
- **Why `columns_read=0`**: on the test world the probe area is unloaded — no
  chunk column at the probe positions is loaded (the 334 loaded chunks cluster
  around the player), so every slot takes the unloaded path:
  `colStore.request` + `cube.markUnknownColumn`. A column whose read **errors**
  stays PENDING forever (never created, `requested` stays set → no re-request) and
  so stays unknown: the cube, and with it the whole shell, stays pending for that
  column. A **never-generated** column (ABSENT) is the opposite: `markNeverGenerated`
  sets `neverGenerated = true, unknownColumn = false`, so once the read lands and
  the cube is rebuilt it **settles** (counted in `never_generated`, nothing created).
  That is the "map never completes" mechanism: pending is any-cube-unknown, and a
  column that errors can never be created, so unknown never clears for it.
- **The real read**: saved chunk NBT decode/palette parse runs on the IO worker
  (`loadAsync` → `columnStore.land` → `parse`), serialized on one IO worker thread;
  one column's saved parse is **≈ 0.5–1.5 ms** per 24 sections (**estimate**). 4,624
  columns × ~1 ms ≈ 4.6 s of IO-worker parse in the best case — off-thread, so it
  is not the lag; it is the source of wrong/absent ordering.
- **A column pack + off-thread build**: the server thread would only enqueue
  cubes (a `ConcurrentLinkedQueue` + an `AtomicInteger` slice bound), the IO
  worker packs the 4×4 column data for a cube (64 slots) and builds the cube
  off-thread. Cost estimate per cube: 64 slot reads ≈ 64 × 30 µs = 1.9 ms live, so
  per 64³ cube the build ≈ 2 ms off-thread + copy; a cube can be built fully
  off-thread and published via one `built` map put on the server thread (the
  published cube takes over the `WorldQueryStore` slot as today). Enqueuing a cube
  costs < 1 µs; with the last 2 ms of the tick budget given to enqueue only, the
  server still stays under 2 ms because it does no slot work. A 1 ms/tick slice
  bound for the server-thread side and a concurrent queue of cubes (server thread
  enqueues, IO thread builds, server thread only does `put` + `publish`) would move
  the 1.9 ms slot work per cube off the tick.

Concretely the answer to "can the last 2 ms of the tick budget be given to the
off-thread build": yes in the sense that the server thread then spends its 2 ms
only on `queue.add(cube)` + reading a result queue (microseconds), and the IO
worker does the 64-slot work; the budget then no longer bounds build latency
(1,734 cubes × 1.9 ms ≈ 3.3 s off-thread). The open design question is who owns
the `WorldQueryStore` entry while a cube is built off-thread: publish-on-complete
(from a concurrent build result, swapped in on the next tick) is required so the
server thread never touches the slot arrays of a cube being built.

## (d) Cost estimate: move ALL map building off the server thread

The lead's design option: on the server thread only copy the loaded chunk
sections a cube needs (PalettedContainer copy / snapshot, budgeted); do the
compression and index work on a worker, like the ghost path. Cost, from the code
at this HEAD (per-slot timings are estimates — see the note above):

**What is on the server thread today** (per cube, 64 slots = 16 columns × 4
sections of 16³ = 4,096 cells each = 262,144 cells):

- a **loaded** slot: `sectionData` (no cache) reads 4,096 block states, one
  `states.get(x,y,z)` per cell, then `feedSection` writes 4,096 cells into the
  cube's 512-bit masks / palette. ≈ 20–60 µs per slot → **≈ 1.3–3.8 ms per
  cube** of pure server-thread time, and that is the part the 2 ms/tick budget
  spreads over 1–2 ticks.
- an **unloaded** slot: `colStore.request(column)` (a `chunkMap.read` / IO
  worker lock + a future) + `markUnknownColumn`. Cheap on the server thread
  (microseconds), the read itself is already off-thread; the cost is that the
  cube is rebuilt whole (262,144 cell iterations again) on every landing.

**Cost of the option** (server thread does a snapshot copy only, worker builds):

| step | where | estimated cost per 64³ cube (64 slots / 262k cells) |
|---|---|---|
| snapshot/copy per slot: one `PalettedContainer` copy per section (4,096 cells); 64 slots per cube | server thread, budgeted | `PalettedContainer.copy()` for 4,096 cells ≈ 2–8 µs per slot → **≈ 0.13–0.5 ms per cube** (a byte copy or reference snapshot, no `get` per cell) |
| build the cube (masks, palette, counters) | worker | ≈ **1.3–3.8 ms per cube** — off the server thread |
| compression / index / search-side work | worker | the same as today's build minus the snapshot |

So the server-thread cost per cube drops from ≈ 1.3–3.8 ms to ≈ 0.13–0.5 ms
(roughly **4–10×** less), but the total wall time does not drop: 1,734 cubes ×
≈ 1.9 ms ≈ **3.3 s of worker time** for the full 512 box — the work simply moves
off the tick. With a 2 ms/tick snapshot budget the snapshot side still fits
~4–15 cubes/tick (if the snapshot is ~0.15–0.5 ms/cube), so the server thread is
still bounded by the same 2 ms budget and the worker becomes the bottleneck at
~3.3 s per full box.

**Does it remove (1)–(3)?**

1. **map never completes** — the option does not touch it. A cube with an
   unknown column still stays pending; a column whose saved read **errors** stays
   PENDING forever (never created) and so stays unknown for good (a
   never-generated, ABSENT column is not this: it settles the cube on the
   rebuild, see (c)). Moving the build off-thread shortens how long a *complete*
   cube waits, not whether a shell can ever complete. This is the unknown-column
   rule (the engine, not the thread placement).
2. **503 on absent targets** — same: it is caused by the never-complete rule (the
   walk hits the 400 ms bound because the store is never complete). Off-thread
   build does not make the store complete.
3. **rare target 63–202 ms** — the fine scan (`nearestInCellMatched`: candidate
   8³ cells × 512 positions × `getBlockState`) runs inside the `CoarseQuery.run`
   walk on the server thread (via `server.execute`), bounded by `ROUTE_BOUND_MS
   = 400`. It is a read of the world at block resolution, not a cube build; moving
   the build off-thread does not change it. Only changing the bound or moving the
   walk off the server thread would.

And the lag: the 10–22 s "Can't keep up" lines during searching are the two
unbudgeted server-thread costs in (b)/(c) — `requeueUnknownCubes`' full-cube
rebuilds on every landing, and the 400 ms route walks. The option reduces the
build side's snapshot cost but leaves `requeueUnknownCubes` and the walk as they
are; if the option is taken, those two still need budgets (or the rebuild needs
to be lazy/off-thread too).

## Notes

- The accounting line (a) is the only code change in this row; everything else
  is read from the code at this branch and from the lead's 22:16Z numbers.
- Estimates are marked; the exact constants are from `ShellGeometry` (17×17×6 =
  1,734 cubes at 512; 68×68 = 4,624 columns; 110,976 sections), `CoarseCube`
  (4 columns, 4,096 cells per section, 64 slots per cube) and `WorldQueryService`
  (`BUILD_MS_PER_TICK = 2.0`).

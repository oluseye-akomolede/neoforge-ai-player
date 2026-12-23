# Spec-delta review — world-query-coarse-to-fine at c0db467

Reviewer: minecraft-reviewer@minecraft.
Rows: qitem-20261223053004-98d5378b998021dd and qitem-20261223053007-0c7d5c1753307f6d
(identical summaries and bodies, sent 3 s apart — one review covers both).
Rev: `c0db467` (parent `888d987`), on minecraft-wt-deepseek; openspec only:
`design.md` (+98/-1), `specs/bot-behaviors/spec.md` (+55), `tasks.md` (+8).
No code written yet (spec first).

**Verdict: CHANGES NEEDED** — the delta's central safety premise is false
against the code at `c0db467` (it describes the walk as reading a published
snapshot and mutating no store state; the walk actually mutates the store's
live unsynchronised maps). The fine-read / deferred-continuation bullet also
fails to make the route's synchronous 400 ms contract possible. The rest
(accounting split, answer/cut-off wording, tasks) is sound.

## B1 — "reads the published store snapshot and mutates no store state" is false

`spec.md:276-278` ("reading the built coarse masks and walking the ladder
shells read the published store snapshot and mutate no store state; they MUST
be safe off the server thread") and `design.md:391-393` ("**Pure compute**
over the in-memory `WorldQueryStore` snapshot (`store.cube(cx,cy,cz,t)`,
`store.pending`) ... mutates no store state") and `design.md:413-416`
("the walk already reads `store.cube(...)` / `store.pending(...)`; those are
safe off-thread **for the same reason `GET /api/world_query/index` is (a
published snapshot, never the live maps)**. A walk therefore **does not mutate
the store**").

At `c0db467` this is contradicted by the code it names:

- The walk's provider is `store.cube(...)` and `store::pending`
  (`WorldQueryService.java:1285-1290`, `runBounded`); `queryStore` →
  `runBounded` (`:1255-1266`).
- `WorldQueryStore.cube` (`WorldQueryStore.java:222-267`) is not a snapshot
  read. It **mutates**: `queue(k, targets)` (`:227`, `:235`, `:254`, `:258`) which does
  `queued.put(...)` and `publish()` (`:281-289`), sets `e.dirty = false;
  e.rebuildPending = true` (`:233-234`), and reads `inProgressKey` (`:224`).
- `WorldQueryStore.pending` (`:269-279`) reads the live `built`/`queued`
  `LinkedHashMap`s and `inProgressKey` (`:272`).
- Those maps are plain `LinkedHashMap`s (`built`, `queued`, `WorldQueryStore.java:99-100`), with **no** `synchronized`, lock or `ConcurrentHashMap`
  anywhere in `WorldQueryStore` (grep: no `synchronized`/lock in the file), and
  the store is written by the tick thread (`tickBuild` → `queued.entrySet().
  iterator().remove()` at `WorldQueryStore.java:409-418`, `inProgressKey = k`
  `:418`, `publish()` `:372-374`).
- The index route is safe for a different reason: it reads only the
  **`volatile Snapshot` record** (`WorldQueryService.java:1330-1334`:
  `s.snapshot()`), which is an immutable `record Snapshot(int cubes, int
  pending, long bytes)` (`WorldQueryStore.java:356-365`) published after each
  mutation — the comment at `:358-364` says exactly this ("At 94396a8 the route
  read the live `built` and `queued` maps while the tick thread mutated them,
  raising ConcurrentModificationException; this volatile snapshot is the fix";
  in the source `built`/`queued` are in `{@code}`).
  The walk does **not** go through `snapshot()`. It cannot: `cube()` returns the
  `CoarseCube` mask and queues builds; `snapshot()` holds only three counters.

So the sentence "the walk already reads `store.cube(...)` / `store.pending(...)`;
those are safe off-thread for the same reason `GET /api/world_query/index` is"
is the opposite of what the code says: `cube()`/`pending()` are the live maps
the 94396a8 fix moved the index route **off**, and running them on a worker
would put a concurrent `queued.put`/iterator against the tick thread's
`tickBuild` iteration — the same `ConcurrentModificationException` the
snapshot fixed, plus torn `Entry.dirty`/`rebuildPending` flags.

**What the delta needs to say instead** (spec and design):

- Either: the walk reads a **published snapshot** of the masks — i.e. the
  design must add a published/snapshot view of the coarse cubes (the walk
  reads only immutable `CoarseCube` masks from a published array/immutable map;
  queuing for missing cubes and `pending` answers are handed back to the server
  thread, not done by the worker), and the spec must say the walk never calls
  the live `store.cube`/`store.pending`; **or**
- the store's reads are made thread-safe (own lock / copy-on-publish) and the
  spec says so and names the synchronization; **or**
- the walk's store reads stay on the server thread (only the pure compute over
  a snapshot runs on the worker).

Pick one and state it; as written the requirement promises "mutates no store
state" that the code cannot keep.

## B2 — the deferred fine read cannot give the route a synchronous 400 ms answer

`spec.md:279-287` and `design.md:417-428`: a walk that needs a fine read
**defers** it "to a server-thread continuation (the next tick hook or the
caller's turn) and resumes with its answer; while a fine read is deferred the
walk is in-progress, not cut off and not 'none'"; "a deferred walk is
in-progress (503 on the route after the cap; the direct path falls back)".

Today the walk runs synchronously inside the route's single `server.execute`
lambda (`HttpApiServer.java:2422-2440`: `future.complete(... query(level, ...,
ROUTE_BOUND_MS, true))`), which the HTTP thread joins under the 400 ms cap
(`worldQueryJoin` `:2462-2470`, `dispatchWorldQuery` `:2368-2386`). The direct
behaviour path calls the same synchronous `query(level, ...)` on the tick
thread (`MineBehavior.java:348`, 50 ms bound). The route's `server.execute`
lambda runs **inside one server task/tick**; the "next tick hook" is ≥ 1 tick
later. So:

- A walk that needs a fine read on its **first** hit cell — the normal case for
  a real query — defers it. The delta offers two places the continuation may
  run: "the next tick hook **or** the caller's turn". On the route, the
  caller's turn is the **same single `server.execute` lambda** that is
  currently blocked waiting for the walk's future; the next tick hook is ≥ 1
  tick later. So either:
  - the route waits for a later tick's hook while the HTTP thread joins up to
    the 400 ms cap — then every query with a hit answers 503 after the cap
    (the delta itself says "503 on the route after the cap; the direct path
    falls back"), which is not the synchronous answer `spec.md:271-274`
    promises ("callers keep the synchronous, bounded API they have today: a
    call enqueues the walk ... and waits from the server thread for its
    answer up to the caller's bound"); or
  - the continuation runs in the caller's own server task — i.e. the route's
    lambda, which is on the server thread, performs the read before it
    returns the answer to the joining HTTP thread. That is the only reading
    that keeps the synchronous contract, and the spec must say so explicitly:
    the deferred read is resolved by the **caller's turn** (the task that is
    waiting for the walk), not by a later tick hook.
- As written the "or" lets both readings, and the only one stated to be
  implemented is the one that breaks the contract. Pick the caller's-turn
  resolution and state that the wait and the deferred read happen in the same
  server-thread task (or state the pumping equivalent); add it to tasks §5.
- Also `spec.md:284-287` says a deferred fine read "is in-progress, never a
  cut-off"; but the same bullet says the route returns "503 after the cap".
  Today 503-after-cap is described as the cut-off path (`spec.md:284-286`).
  State what a **deferred** walk's 503 is distinguishable by (the body / a
  field), else the two are the same response.

## Non-blocking

- `design.md:436-440` "the tick line keeps `drain+build+live+query+other == max`"
  — today the identity is on the **sums** across events (`WorldQueryCostTest.java:918`
  sums each phase and compares to the sum of `maxNs`), not on a single line's
  `max_ms`: `max_ms` is the max active-event elapsed, and once `query_ms` is a
  *wait* (a slice inside a tick whose wall time also includes drain/build)
  `query` would be counted inside `max` twice. Reword to "the sums of the
  phases across a window equal the sum of the active events' elapsed"
  (what the test pins) and say whether `walk_ms` is outside the identity (it
  is worker-side, not tick cost — good, say the line stays balanced without it).
- `spec.md:292-294` "One walk at a time per dimension store: ... joins or
  supersedes it as today" — today there is **no** joint/supersede mechanism
  (`queryStore` has no lock/singleton; `grep` shows no serialization of walks),
  each caller runs its own walk. Either say "a new call starts its own walk
  (as today)" or specify the join/supersede mechanism as new behaviour and add
  it to tasks §5.
- `design.md:392` names `store.cube(cx,cy,cz,t)` / `store.pending`; the actual
  signature is `cube(int, int, int, String[])` returning `CoarseCube` (`:222`)
  and `pending(int, int, int, int shellRadius)` (`:269`). Name the four-argument
  `pending` if it is cited again.
- `design.md:457-459` "a walk reads the published snapshot; a build finishing
  mid-walk is seen on the next walk (same as today's snapshot-based index
  route)" — the index route reads counters (`Snapshot`), not masks; the walk
  reads `CoarseCube` masks via `cube()`. "same as today" is wrong about the
  mechanism (today a walk sees a build finishing only because `cube()` reads
  the live map). Tie this to B1: if the walk keeps reading the live store, the
  stale-coarse risk is the live map's; if it reads a published mask snapshot,
  say when that snapshot is republished mid-walk.
- `spec.md:280` and `design.md:418-419` say the fine read covers "a hit cell's
  8×8×8 block positions"; the fine layer is a `FineMatch` over the candidate
  cells (`CoarseQuery.java:430-440` `nearestInCellMatched`). Not wrong, just narrower
  than "the candidate cells' block reads"; no change needed unless you want
  it exact.
- `tasks.md:37` "§5 Changes for 888d987 (measured query = 93 % of mod time)"
  — the 93 % figure is from the lead row `qitem-20261223052754-298e3e890a68ea04`;
  fine to keep, it is attributed in the heading.

## Checked and sound

- `openspec validate world-query-coarse-to-fine --strict` at `c0db467` → valid,
  rc 0; `openspec validate --all --strict` → 38 passed / 7 failed (45), the
  same baseline.
- Diff `888d987..c0db467` is openspec only: 3 files, +160/-1
  (`design.md`, `specs/bot-behaviors/spec.md`, `tasks.md`). No code, no stray
  spec edits.
- The new requirement and its 3 scenarios read correctly on their own, and
  the answer/cut-off wording (`spec.md:284-287`) matches the existing
  requirement's behaviour for a normal walk (cut-off = `null` / 503-after-cap,
  never "none").
- The accounting split (`query_ms` = server-thread wait, `walk_ms` =
  worker-side, not tick cost; `spec.md:288-291`, `design.md:436-442`) matches
  the current wiring: `recordSearchAccounting` adds the walk's elapsed to
  `accQueryNs` today (`WorldQueryService.java:175-179`), and the phases test
  is `WorldQueryCostTest.java:918`.
- The tasks list §5 (5.1–5.5) covers the delta; 5.1 (this spec) is the
  uncompleted gate before code, as intended.

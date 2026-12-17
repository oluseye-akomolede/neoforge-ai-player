# Delta for bot-behaviors

## ADDED Requirements

### Requirement: One physical container holds one immutable positive id

The container registry (`ContainerRegistry`, the mod's in-memory map, and
`ContainerDB`, the Python-side Postgres store) MUST hold at most one entry per
**position and dimension**, and every id handed out MUST be a positive integer.
A container's id is decided once — when the DB row is created — and never
replaced by a second discovery, a restart or a re-sync.

- **A failed insert is a failure, not an id.** `ContainerDB.register` MUST
  return a positive id only when Postgres accepted the row. On any failure
  (constraint violation, connection error, anything else) it MUST return
  `None` (or raise) and MUST NOT return a negative sentinel such as `-1`.
  The caller (the discovery loop) MUST NOT post the container to the mod, MUST
  NOT record it in `_cache` and MUST NOT log `Discovered ... -> #<id>` when the
  insert returned no id; the barrel stays unregistered this tick and the next
  discovery tick retries. A negative id MUST NEVER be a key in the mod's
  registry, in `_cache`, or appear as a `Discovered` id in the log.
- **A second discovery of the same position resolves to the existing id.** If
  the position+dimension already has an id (in `_cache` or in the mod's
  registry), the discovery MUST use that id — it MUST NOT create a second entry
  under another id and MUST NOT post a new id for it. The log line then names
  the existing id. A `POST /containers` for a position+dimension that already
  has an id is idempotent: it keeps the existing id and returns it.
- **The mod accepts an id only as written and only positive.**
  `POST /containers` carrying `id` MUST reject a non-positive id (`0` or
  negative) with HTTP 400 and MUST NOT insert it into the registry. `id` is
  the DB's decided id; `registerWithId` stores the entry under that id and
  raises `nextId` to at least `id + 1`; `register` mints `nextId++` as today.
  Two containers at the same position+dimension MUST NOT both exist in the
  registry: `registerWithId` at an occupied position keeps the existing id
  (does not create a second entry), and `register` at an occupied position
  returns the existing id instead of minting a new one (`POST /containers`
  without `id` at an occupied position likewise returns the existing id — see
  the `api-http` delta).
- **Who mints ids — the mod mints provisional ids in-process, the DB mints
  durable ones, and the DB sequence is raised past every explicit insert.**
  Two ways a container gets an id in the code as it stands:
  - *(a) A bot places one* (`ContainerPlaceBehavior:249`,
    `ContainerStoreBehavior:391,477`, `ContainerWithdrawBehavior:73`,
    `StoreAllBehavior:332` all call `ContainerRegistry.register`). That mints
    from the mod's in-process `nextId` (starts at 1, raised by
    `registerWithId`). The mod auto-registers discovered chests the same way.
    Nothing posts a placed container to the DB at placement time: the only
    DB-facing path for it is `sync_from_mod`, called after a
    CONTAINER_* directive completes (`agent.py:3841-3843`) and at startup.
  - *(b) The discovery loop* (`agent.py:5472-5474`) inserts through
    `ContainerDB.register` (the `SERIAL` sequence) and posts that id to the
    mod with `POST /containers`.
  - **The DB sequence is raised past max(id) after every explicit-id insert.**
    `sync_from_mod` inserts the mod's rows with explicit ids; PostgreSQL's
    `SERIAL` sequence does not advance on an explicit-id INSERT, so the next
    `nextval` re-issues an id that is already a row and the discovery insert
    collides on every tick until `nextval` happens to pass the max. The agent
    MUST therefore, after any explicit-id insert (in `sync_from_mod`, on
    startup and after any sync), run
    `SELECT setval(pg_get_serial_sequence('container_registry','id'),
    COALESCE(max(id), 1), max(id) IS NOT NULL) FROM container_registry`
    (sequence set to max(id), `is_called` true only when a row exists), or an
    equivalent that leaves a sequence already ahead of max(id) untouched. The
    first `INSERT` after a stale restart MUST then get a free positive id on
    the **first** attempt — a free id, never a colliding one. A table with no
    rows leaves the sequence at its default (first id 1).
  - **Both sides can mint, and they must never disagree.** The mod's
    `nextId` is in-process only: `sync_to_mod` restores ids known to the DB,
    and `registerWithId` raises `nextId` to `id + 1`, so a mod-side mint can
    only produce an id higher than any id the DB knows. A mod-minted id is
    therefore **provisional** and MUST be reconciled with the DB, which
    stays the durable authority: on `sync_from_mod` (after the setval) a
    mod entry whose position the DB does not already hold is inserted under
    the mod's id and the row is corrected to that id (see below); a `register`
    call MUST NOT mint at a position the DB already holds an id for (it
    returns the existing id — which the DB row's id must also be, because the
    startup `sync_to_mod` posted DB ids into the mod with `registerWithId`
    and the mod keeps the first id at an occupied position). A mod-minted id
    that collides with a *different* DB row is a conflict to report, not to
    swallow.

#### Scenario: A DB insert failure is not turned into a negative id

- GIVEN the DB has rows at ids 1 and 2 while the mod's `nextId` is 1 (a stale
  counter), and the discovery loop finds a barrel at (0, 117, 12)
- WHEN the discovery inserts the barrel and the insert collides on the primary
  key
- THEN `ContainerDB.register` returns no id (`None`) and `-1` is nowhere in
  `_cache`, the mod's registry or the log
- AND the discovery does NOT call `POST /containers` for it and does NOT log
  `Discovered ... -> #<id>`
- AND on the next discovery tick the position is retried against the raised
  DB sequence and inserted and posted with a free positive id on that first
  retry (not after a run of collisions)
- AND no entry exists under a negative id after the whole sequence

#### Scenario: A second discovery of the same barrel keeps the first id

- GIVEN the barrel at (0, 117, 12) was registered as id 3
- WHEN the discovery loop sees the same position again, or a `POST /containers`
  for that position+dimension arrives with that id
- THEN the registry still holds exactly one entry for that position+dimension
  and its id is 3
- AND the response carries id 3 and the log's `Discovered ... -> #3` is the
  only id named for it; no second entry `#4` exists

#### Scenario: The DB sequence is raised past the explicit-id inserts so the first insert after a stale restart succeeds

- GIVEN the DB holds a container row with id 2 that arrived through
  `sync_from_mod`'s explicit-id insert (so the `SERIAL` sequence still points
  at 1), and the mod's registry holds that row at id 2
- WHEN a fresh agent process starts (`connect` → `sync_to_mod` →
  `sync_from_mod`), the discovery loop then finds a new barrel at (0, 117, 12)
- THEN `sync_from_mod` has raised the DB sequence to `max(id) = 2` (nextval
  returns 3), and the discovery's FIRST `ContainerDB.register` returns a free
  positive id (3), not a collision
- AND the barrel is inserted and posted with that id on the first attempt; no
  `duplicate key` error and no retry tick occurs
- AND a table with no rows leaves the sequence such that the first minted id
  is 1

#### Scenario: A mod-side mint after the startup sync cannot reuse a DB id

- GIVEN the DB holds container rows at ids 1 and 3 (id 2 is a gap) and the
  startup `sync_to_mod` has posted them into the mod
- WHEN a bot places a container (`ContainerPlaceBehavior` → `register`) and
  the next `sync_from_mod` runs
- THEN the mod's `register` mints an id at least 4 (never 1, 2 or 3 — `nextId`
  is raised to `id + 1` by `registerWithId` for the synced rows)
- AND `sync_from_mod` inserts the placed container under that mod id (or
  conflicts on a *different* position only if that id was already a DB row)
  and raises the DB sequence to the new max
- AND a later discovery insert gets an id above the new max, never a
  colliding one

#### Scenario: A soft-deleted row does not shadow a new container

- GIVEN the DB holds a row at (0, 117, 12) with `removed = TRUE`, id 3
- WHEN a container is discovered at (0, 117, 12)
- THEN the discovery registers a new row with a new positive id and the mod's
  registry holds that new id, not the removed one

### Requirement: Placed and discovered containers share one id rule

A container placed by a bot (`ContainerPlaceBehavior`, `ContainerStoreBehavior`,
`ContainerWithdrawBehavior` call `ContainerRegistry.register`) and a container
discovered by the agent (`nearby_containers` → `ContainerDB.register`) land in
the same registry and the same DB table. Both MUST satisfy the one-id rule in
"One physical container holds one immutable positive id" and the HTTP rule in
the `api-http` delta: the mod's own `register` at an occupied position returns
the existing id, a `registerWithId` at an occupied position keeps the existing
id, and the discovered path takes its id from the DB rather than minting a
local one.

#### Scenario: A placed chest and a re-discovered chest are one entry

- GIVEN the mod's registry holds a chest at (5, 118, 0) registered locally as
  id 1, and the DB row for it is id 1
- WHEN the agent's discovery loop sees the same chest
- THEN no second entry and no second row is created; the chest is still id 1
  in both places
- AND when a second world process would have minted id 1 again, the startup
  `sync_to_mod` has raised `nextId` to at least 2, so its next `register`
  mints 2 (or higher) and never collides with the existing row

#### Scenario: A discovered barrel keeps the DB id in the mod after a restart

- GIVEN the DB holds a barrel at (0, 117, 12) with id 3
- WHEN a fresh agent process starts
- THEN `sync_to_mod` posts `{"id": 3, ...}` and the mod's registry holds the
  barrel under id 3 (not under a locally minted id) and `nextId` is at least 4

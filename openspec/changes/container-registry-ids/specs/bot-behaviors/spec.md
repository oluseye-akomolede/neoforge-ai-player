# Delta for bot-behaviors

## ADDED Requirements

### Requirement: One physical container holds one immutable positive id

The container registry (`ContainerRegistry`, the mod's in-memory map, and
`ContainerDB`, the Python-side Postgres store) MUST hold at most one entry per
**position and dimension**, and every id handed out MUST be a positive integer.
A container's id is decided once — by the mod's `register` — and never
replaced by a second discovery, a restart or a re-sync; the DB row records
that id.

- **A failed insert is a failure, not an id.** `ContainerDB.register` MUST
  return a positive id only when Postgres accepted the row. On any failure
  (constraint violation, connection error, anything else) it MUST return
  `None` (or raise) and MUST NOT return a negative sentinel such as `-1`.
  The caller (the discovery loop) MUST NOT record it in `_cache` and MUST NOT
  log `Discovered ... -> #<id>` when the insert returned no id (the id was
  already minted by the mod in the POST before the insert); the barrel stays
  unregistered in the DB this tick and the next discovery tick retries under
  the same id. A negative id MUST NEVER be a key in the mod's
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
  the mod-minted id a DB row carries; `registerWithId` stores the entry under
  that id and
  raises `nextId` to at least `id + 1`; `register` mints `nextId++` as today.
  Two containers at the same position+dimension MUST NOT both exist in the
  registry: `registerWithId` at an occupied position keeps the existing id
  (does not create a second entry), and `register` at an occupied position
  returns the existing id instead of minting a new one (`POST /containers`
  without `id` at an occupied position likewise returns the existing id — see
  the `api-http` delta).
- **Who mints ids — exactly one runtime minter, the mod's `register`.**
  Two minters with overlapping ranges cannot be reconciled from either side's
  view: with DB max 3 the mod can mint 4 for a barrel it just placed
  (`ContainerPlaceBehavior:249`, `ContainerStoreBehavior:391,477`,
  `ContainerWithdrawBehavior:73`, `StoreAllBehavior:332` — all call
  `ContainerRegistry.register`) and the discovery loop's `SERIAL` nextval can
  also be 4 for a different barrel, and the client cannot see the mod's
  `nextId` (no endpoint exposes it). The spec therefore has **one** runtime
  minter:
  - **The mod's `register` mints every runtime id** (`nextId++`, starting at
    1, raised by `registerWithId` to `id + 1`). It is the only place a new
    container id is created while the process runs.
  - **The discovery loop posts WITHOUT an id.** `POST /containers` without
    `id` calls `register`: it mints `nextId++` at a free position and
    returns the **existing id** at an occupied one. The agent takes the id
    from the response and inserts the row into the DB **explicitly** under
    that id (`INSERT ... VALUES (id, ...)`, not the `SERIAL` default). The
    `SERIAL` default is never used at runtime and the DB never mints (below).
  - **The DB stays the durable store.** The mod's `nextId` is in-process and
    its ids are known to the DB by `sync_from_mod`; a fresh process restores
    `nextId` from the DB through the startup `sync_to_mod`
    (`registerWithId` raises `nextId` to `id + 1`), so after a restart the
    first mod-side mint is `max(DB) + 1`. Because the mod is the only minter,
    the discovery's id and a placed container's id come from the same counter
    and cannot coincide.
  - **The DB table is the durable store; the `SERIAL` default is never a
    source of ids.** Every runtime id is explicit (from the mod's `register`,
    passed to `ContainerDB.register` or written by `sync_from_mod`), so the
    `SERIAL` sequence is not used at runtime and no `setval` is required: the
    DB does not mint, and its sequence is irrelevant to id assignment. The
    table keeps `SERIAL PRIMARY KEY` only as schema (out of scope to change).
    A primary-key collision therefore cannot arise (only one minter exists);
    if one is seen anyway, it is a bug to report, not a case to swallow.
  - **A `register` call MUST NOT mint at a position the DB already holds an
    id for** — it returns the existing id (and that id is the DB row's id,
    because the startup `sync_to_mod` posted DB ids into the mod with
    `registerWithId`, and the mod keeps the first id at an occupied
    position). A mod entry whose position the DB does not hold is inserted
    by `sync_from_mod` under the mod's id. A primary-key
    conflict can therefore no longer arise from two minters; if one is seen,
    it is a bug to report, not a case to swallow.

#### Scenario: A DB insert failure is not turned into a negative id

- GIVEN the DB holds rows at ids 1 and 2 (loaded into `_cache` by `connect`,
  which selects `WHERE NOT removed`), the mod's `nextId` is 3, and the
  discovery loop finds a barrel at a NEW position (0, 117, 12) the DB does
  not hold
- WHEN the discovery posts `POST /containers` without an id (the mod mints 3
  and returns it) and the explicit-id DB insert then fails for any reason
  (connection error, constraint violation, anything else)
- THEN `ContainerDB.register` returns no id (`None`) and `-1` is nowhere in
  `_cache`, the mod's registry or the log
- AND the discovery does NOT log `Discovered ... -> #<id>` for it and does
  NOT add an entry to `_cache`; the barrel stays unregistered this tick
- AND on the next discovery tick the same barrel posts without an id again,
  the mod's `register` returns the existing id 3 (no new entry), the explicit
  insert now succeeds, and the barrel is registered on that first retry
- AND no entry exists under a negative id after the whole sequence

#### Scenario: A second discovery of the same barrel keeps the first id

- GIVEN the barrel at (0, 117, 12) was registered as id 3 (so `_cache` and
  the mod's registry both hold it; `exists_at` reads `_cache` and returns
  true)
- WHEN the discovery loop sees the same position again (a `POST /containers`
  without an id) — and separately a `POST /containers` for that
  position+dimension arrives with that id
- THEN the registry still holds exactly one entry for that position+dimension
  and its id is 3
- AND the no-id response carries id 3; the discovery loop skips the POST, the
  DB insert and the log entirely (`_cache` already holds the position), so no
  `Discovered ... -> #4` is ever logged and no second entry `#4` exists; the
  id-carrying POST answers 200 with id 3

#### Scenario: The mod mints, the discovery follows — a placed barrel and a discovered barrel never share an id

- GIVEN the DB holds container rows at ids 1 and 2 (loaded into `_cache` by
  `connect`; startup `sync_to_mod` posted them into the mod, so the mod's
  `nextId` is 3) and the mod's registry holds both at their DB ids
- WHEN a bot places a barrel A (not in the DB yet) and `register` mints 3 for
  it, and then the discovery loop finds a different barrel B at (0, 117, 12)
- THEN the discovery posts `POST /containers` **without** an `id`; the mod's
  `register` mints 4 for B (never 3) and returns it; the agent inserts B's row
  explicitly under 4 (no `SERIAL` default, no setval)
- AND no two containers hold the same id: A is 3, B is 4; no `duplicate key`
  and no conflict report occurs
- AND a later discovery of a third barrel posts without an id and gets 5, and
  `sync_from_mod` inserts A under its mod id 3
- AND a second discovery of B at (0, 117, 12) posts without an id, the mod's
  `register` returns the existing id 4 (no new entry, no new id), and no row
  is inserted for it

#### Scenario: After a stale restart the first discovery gets an id above the DB max on the first try

- GIVEN the DB holds a container row with id 2 (loaded into `_cache` by
  `connect`, so `sync_from_mod` inserts nothing for it on a warm cache), and
  the mod's registry holds that row at id 2
- WHEN a fresh agent process starts (`connect` → `sync_to_mod`) and the
  discovery loop then finds a new barrel at (0, 117, 12)
- THEN the startup `sync_to_mod` posted the DB id 2 with `registerWithId`,
  which raised the mod's `nextId` to 3, and the discovery's `POST /containers`
  without an id gets the mod-minted id 3
- AND the agent inserts the row explicitly under 3 and posts it; no
  `duplicate key` error, no `SERIAL` default and no setval is involved, and
  no retry tick occurs
- AND with an empty DB (`connect` → `sync_to_mod` with nothing to post) the
  mod's `nextId` starts at 1 and the first discovery gets id 1

#### Scenario: A soft-deleted row does not shadow a new container

- GIVEN the DB holds a row at (0, 117, 12) with `removed = TRUE`, id 3 (a
  fresh `connect`'s `_load_cache` selects `WHERE NOT removed`, so `_cache`
  does not hold it and `exists_at` returns false for that position), and the
  mod's registry does not hold it either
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
id, and the discovered path takes its id from the mod's `register` (POST
without an id) rather than minting a local one.

#### Scenario: A placed chest and a re-discovered chest are one entry

- GIVEN the mod's registry holds a chest at (5, 118, 0) registered locally as
  id 1, the DB row for it is id 1 (a `sync_from_mod` ran after the placement
  directive, so `_cache` holds the chest at id 1)
- WHEN the agent's discovery loop sees the same chest
- THEN `exists_at` is true, so the loop posts nothing, inserts nothing and
  logs nothing; no second entry and no second row is created; the chest is
  still id 1 in both places
- AND when a second world process starts with the DB row id 1, the startup
  `sync_to_mod` has raised `nextId` to at least 2, so its next `register`
  mints 2 (or higher) and never collides with the existing row

#### Scenario: A discovered barrel keeps the DB id in the mod after a restart

- GIVEN the DB holds a barrel at (0, 117, 12) with id 3
- WHEN a fresh agent process starts
- THEN `sync_to_mod` posts `{"id": 3, ...}` and the mod's registry holds the
  barrel under id 3 (not under a locally minted id) and `nextId` is at least 4

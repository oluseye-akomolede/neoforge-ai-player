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
  returns the existing id instead of minting a new one.
- **`nextId` starts above the DB's highest id.** After the startup sync
  (`ContainerDB.sync_to_mod`, which posts every `_cache` entry through
  `POST /containers` with its id), the mod's `nextId` MUST be at least
  `max(DB ids) + 1` — `registerWithId` already does `Math.max(current, id + 1)`
  — so a fresh process whose DB holds id `2` MUST NOT hand out `2` (nor `1`,
  below the max). The `SERIAL` sequence is NOT the authority for new ids while
  the mod still mints any: the authority is `nextId` raised from the DB rows.
- **A row the DB holds is seeded once, on startup, under its own id.**
  `sync_from_mod` MUST merge the mod's containers into the DB under the mod's
  ids (`ON CONFLICT (id) DO NOTHING`), and only a container the mod holds
  under an id the DB already has for a *different* position is a conflict to
  report, not to swallow. A soft-deleted row (`removed = TRUE`) at the same
  position is NOT the same container: a new container there takes a new id,
  and `exists_at` counts only live (`NOT removed`) rows.

#### Scenario: A DB insert failure is not turned into a negative id

- GIVEN the DB has rows at ids 1 and 2 while the mod's `nextId` is 1 (a stale
  counter), and the discovery loop finds a barrel at (0, 117, 12)
- WHEN the discovery inserts the barrel and the insert collides on the primary
  key
- THEN `ContainerDB.register` returns no id (`None`) and `-1` is nowhere in
  `_cache`, the mod's registry or the log
- AND the discovery does NOT call `POST /containers` for it and does NOT log
  `Discovered ... -> #<id>`
- AND on the next discovery tick the position is retried and, once the id is a
  free one, inserted and posted with that positive id
- AND no entry exists under a negative id after the whole sequence

#### Scenario: A second discovery of the same barrel keeps the first id

- GIVEN the barrel at (0, 117, 12) was registered as id 3
- WHEN the discovery loop sees the same position again, or a `POST /containers`
  for that position+dimension arrives with that id
- THEN the registry still holds exactly one entry for that position+dimension
  and its id is 3
- AND the response carries id 3 and the log's `Discovered ... -> #3` is the
  only id named for it; no second entry `#4` exists

#### Scenario: nextId starts above the DB's highest id

- GIVEN the DB already holds a container row with id 2
- WHEN a fresh agent process connects (`connect` → `sync_to_mod`) and then a
  mod-side `register` mints an id
- THEN the minted id is at least 3, never 2 and never 1
- AND the DB row for the new container is inserted with that same id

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

# One physical container, one id — and a failed DB insert is not an id

## Why

At the 3a x5 (image `fec1ad5b`, mods 311, `mod_set_hash e72acb34`) the agent
log shows the container registry and the database disagreeing about the next
container id (row `qitem-20261216224824-4d8b46fb64f8cbb6`):

    r3a5 agent.log:169  ERROR: duplicate key value violates unique constraint
                        "container_registry_pkey"  DETAIL: Key (id)=(2) already exists.
    r3a5 agent.log:172  Discovered minecraft:barrel at 0,117,12 -> #-1
    r3a5 agent.log:188  Discovered minecraft:barrel at 0,117,12 -> #3

The same physical barrel holds two registry identities, one of them `-1`. The
row left two questions open: whether `#-1` is a real registry entry or only a
log rendering, and whether the swallowed insert error leaves the DB and memory
out of step for the rest of the run. Both are answered by the code read at
`372eacd`; the answers decide the fix.

**`#-1` is a real registry entry — and it is posted into the mod.** In
`agent/container_db.py`, `ContainerDB.register` catches the exception from
`INSERT ... RETURNING id` and returns `-1` (`:81-83`). The discovery loop in
`agent/agent.py:5471-5477` does not check it:

- `cid = _container_db.register(x, y, z, dim, ...)` → `-1` on the failed
  insert, so `self._cache[-1] = {...}` and the barrel is recorded in memory
  under a negative id;
- `api.raw_post("/containers", {"id": cid, ...})` → `HttpApiServer.java:2064-2067`
  sees `id` and calls `registry.registerWithId(-1, ...)`, which
  `containers.put(-1, ...)` — the mod's registry now holds the barrel as `#-1`;
- `print("Discovered ... -> #-1")` logs the same id.

So the log rendering is the registry state: `#-1` is an entry in the mod's
`ConcurrentHashMap` and in Python's `_cache`, and every `ContainerEntry` id is
served to the store/withdraw search order (`ContainerStoreBehavior.java:121-137`
walks entries in id order, the negative id first).

**Why the insert collided.** The DB row for id 2 already existed. A row exists
before a container is discovered: `StoreAllBehavior`/`ContainerPlaceBehavior`/
`ContainerStoreBehavior` register the chest in the mod's in-memory registry with
an in-process `AtomicInteger nextId` that starts at 1 (`ContainerRegistry.java:22-27`),
and the agent's `sync_from_mod` merges the mod's ids into the DB with
`ON CONFLICT (id) DO NOTHING` (`container_db.py:145-152`). On the next process a
fresh `ContainerRegistry` starts again at 1, `ContainerDB._load_cache` holds
id 2 from the previous session, and the discovery loop's `register()` asks the
DB (`SERIAL`, whose sequence was not advanced by the explicit-id inserts) for a
new id — Postgres hands out `1`, then `2`, and `2` is taken. The DB's
`SERIAL` sequence and the in-memory counter are restored independently, so the
first id the DB hands to a discovery is already used.

**What the error does after that: the two stores stay out of step.** The
`INSERT` fails inside `except Exception: return -1` — no exception escapes, no
caller sees a failure. The barrel is in `_cache` under `-1` and in the mod
under `-1`, and in the DB it is absent. On the next tick of the discovery loop
`exists_at(x,y,z,dim)` is true (the `-1` entry is in `_cache`) so it is not
re-registered, but the agent has one entry that the DB does not have and a
registry that contains an id that is not a row. The `-1` entry is permanent for
the rest of the run: `_load_cache` will never return it after a restart, and
the store search sees it first.

**The same id path in the mod side.** `POST /containers` without `id` calls
`registry.register(...)` — the mod's own counter — and returns the id with
HTTP 200; it does not check the DB at all. With `id` it calls `registerWithId`
whatever the id is: `-1` is accepted and stored. Neither branch can see the
DB, so the mod cannot be the place that enforces "one id per container".

## What Changes

- **A failed DB insert is a failure, not an id.** `ContainerDB.register`
  MUST NOT return a negative id. On a failed insert it MUST raise (or return
  `None`), and the discovery loop MUST NOT post the container to the mod and
  MUST NOT log `Discovered ... -> #<id>` when the DB did not accept the row.
  `-1` MUST NEVER be a container id in the mod's registry or in `_cache`.
- **The DB sequence is raised past max(id) after every explicit-id insert.**
  `sync_from_mod` inserts the mod's rows with explicit ids; PostgreSQL's
  `SERIAL` sequence does not advance on an explicit-id insert, so the next
  `nextval` re-issues an id that is already a row and the discovery insert
  collides on every tick until `nextval` happens to pass the max. After any
  explicit-id insert (in `sync_from_mod`, on startup and after any sync) the
  agent MUST run `SELECT setval(pg_get_serial_sequence('container_registry','id'),
  COALESCE(max(id), 1), max(id) IS NOT NULL) FROM container_registry` (or an
  equivalent that leaves a sequence already ahead of max(id) untouched), so
  the first `INSERT` after a stale restart takes a free positive id on the
  **first** attempt. A table with no rows leaves the sequence at its default.
- **Who mints an id: the mod mints provisional ids in-process for a placed
  container; the DB mints durable ids for a discovered one; the DB is the
  durable authority and the mod follows it.** A placed container gets a mod
  `nextId` id; `sync_to_mod` on startup posts the DB ids into the mod with
  `registerWithId` (which raises `nextId` to at least `id + 1`), so a mod-side
  mint is always above any id the DB knows and is inserted by the next
  `sync_from_mod` under that id (after the setval). The mod's `register` at a
  position the DB already holds an id for MUST return the existing id (the
  DB id — the startup sync put it there). Both sides can still mint in
  process, but only the DB sequence's `nextval` and a sync_from_mod insert
  survive, and the mod's `nextId` never hands out an id the DB already has.
- **`nextId` starts above the DB's max.** After the startup `sync_to_mod`
  posts every `_cache` row through `POST /containers` with its id, the mod's
  `nextId` MUST be at least `max(DB ids) + 1` (`registerWithId` already does
  `Math.max(current, id + 1)`), so a fresh process whose DB holds id `2` MUST
  NOT hand out `2` (nor `1`). The test for this needs a DB already holding
  container rows.
- **One physical container = one id.** `registerWithId` for a position
  (x, y, z, dimension) that already has an id MUST keep the existing id and
  MUST NOT create a second entry: the map has at most one entry per
  position+dimension. A second discovery of the same barrel (the log's `#3`)
  resolves to the id the container already has. A repeated `/containers` POST
  for the same position is idempotent — it returns the existing id, not a new
  one.
- **The mod's `POST /containers` no longer mints an id nobody can know.** A
  POST without `id` has no DB knowledge; a POST that does carry `id` must not
  accept a negative id (400). The DB-insert failure path in the agent is the
  place the id is decided; the mod path stays a registration of an id that the
  DB has accepted.
- **Placed and discovered containers share one rule.** A container placed by a
  bot (mod-side `register()`) is synced into the DB by `sync_from_mod` under
  the mod's id; a container discovered by the agent (`nearby_containers`) is
  inserted by `ContainerDB.register`. Both must result in **one** row for that
  position and **one** id in both stores. A position already in the DB (any
  `_cache` entry) is not inserted again; a position already in the mod is not
  registered again.

## What the read established (for the record)

- `ContainerRegistry.register()` (`:24-28`): `nextId.getAndIncrement()` —
  in-process, starts 1, no DB lookup.
- `ContainerRegistry.registerWithId()` (`:30-33`): unconditional `put`,
  then `nextId.updateAndGet(current -> Math.max(current, id + 1))`.
- `HttpApiServer.handleContainers()` (`:2044-2081`): `id` present →
  `registerWithId(id, ...)`; absent → `register(...)`; neither checks the id
  sign nor the DB.
- `ContainerDB.register()` (`:64-83`): catches every exception and returns `-1`.
- `ContainerDB.sync_from_mod()` (`:129-159`): `ON CONFLICT (id) DO NOTHING`,
  then `self._cache[cid] = ...` regardless of whether the row was inserted.
- `agent.py:5471-5477`: no check of the `cid` return; posts `cid` to the mod;
  logs `-> #{cid}`.
- `agent.py:6881-6884`: startup `connect()` → `sync_to_mod()` → `get_all()`.

## Impact

- Affected specs: `bot-behaviors` (ADDED: Container Registry Identity) and
  `api-http` (ADDED: Container Registry Endpoint Rejects Invalid Ids).
  `container_registry` table schema (`SERIAL PRIMARY KEY`) stays; no migration
  is required by the requirement itself.
- Affected code: `agent/container_db.py`, `agent/agent.py` (discovery loop),
  `src/main/java/.../brain/ContainerRegistry.java`, `api/HttpApiServer.java`
  (`handleContainers`).
- Not in scope: WIDE_SEARCH (separate row), store/place logic
  (`ContainerStoreBehavior`, `ContainerPlaceBehavior`, `StoreAllBehavior`), the
  binding logic in backlog (a).
- No cluster changes. No jar, image, pin or pod on the builder's side.

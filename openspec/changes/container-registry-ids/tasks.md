## 1. Spec (this change)

- [x] 1.1 State the one-id rule in `bot-behaviors`: one entry per position +
  dimension, ids are positive, a failed DB insert is a failure (`None`/raise,
  never `-1`), a second discovery resolves to the existing id, `nextId` starts
  at least `max(DB ids) + 1` after the startup sync, and a soft-deleted row
  does not shadow a new container.
- [x] 1.2 State the HTTP rule in `api-http`: `POST /containers` rejects a
  non-positive `id` (400), is idempotent per position, and a POST without `id`
  at an occupied position returns the existing id; at a free position it mints
  `nextId++`.
- [x] 1.3 Scenarios: failed insert leaves no `#-1` anywhere and retries next
  tick; second discovery keeps the first id; `nextId` above the DB max with a
  DB that already holds id 2; a soft-deleted row; a placed and re-discovered
  chest are one entry; a restart sync keeps the DB id in the mod; a
  negative/zero id is rejected; a repeated POST is idempotent; a POST without
  id at a free position mints above the synced maximum.
- [x] 1.4 Evidence in `proposal.md`: r3a5 agent.log:169 (duplicate key), :172
  `-> #-1`, :188 `-> #3` — read at `372eacd`: `ContainerDB.register` returns
  `-1` on any exception (`container_db.py:81-83`), the discovery loop posts it
  unchecked (`agent.py:5471-5477`), `HttpApiServer.handleContainers` accepts
  any id (`:2064-2067`), `registerWithId` is an unconditional `put`
  (`ContainerRegistry.java:30-33`); the DB `SERIAL` sequence was not advanced
  by the explicit-id inserts from `sync_from_mod`, so it handed out `2` again.
- [x] 1.5 `openspec validate container-registry-ids --strict` passes (rc 0).

## 2. Code (after the spec review PASS and the lead's code GO)

- [ ] 2.1 `agent/container_db.py`: `register` returns `None` on any failure
  (never `-1`); add a `next_id()` / `max_id()` so the agent can log the DB
  max; keep `sync_from_mod` `ON CONFLICT (id) DO NOTHING` but only add to
  `_cache` when the row is the one at that id; a `removed` row at the same
  position does not block a new register.
- [ ] 2.2 `agent/agent.py` discovery loop (`:5471-5477`): check the returned id
  (`None` → skip, no POST, no log); before registering, reuse an existing
  entry's id for the position (`exists_at` already returns early; the log line
  names the existing id on a re-sight).
- [ ] 2.3 `ContainerRegistry.java`: `register` at an occupied position returns
  the existing id (no new entry); `registerWithId` rejects `id <= 0`
  (returns false / no-op) and at an occupied position keeps the first id; add
  a `nextId` accessor or keep the `Math.max(current, id + 1)` behaviour
  (already present) so the startup `sync_to_mod` raises the counter past the
  DB max.
- [ ] 2.4 `HttpApiServer.handleContainers`: `id <= 0` → 400; iterate the
  idempotent branches (existing position → return existing id, 200).
- [ ] 2.5 Tests: a DB already holding container rows (id 2) — fresh
  `ContainerDB.register` after a seed returns an id `>= 3`, never 2; a failed
  insert returns `None` and the discovery loop posts nothing; a second
  discovery keeps the first id; `ContainerRegistry` unit tests for
  `registerWithId` at an occupied position and for a negative/zero id; HTTP
  handler tests for 400 and idempotent POST. Java + Python suites bounded
  (`-Xmx2g`, `--max-workers=2`, `nice -n 19`; Python `ulimit -v 4194304`),
  one mutant per new guard red then restored byte-identical.
- [ ] 2.6 Code review row; block the main row on it; on PASS `rig send the lead
  the reviewed sha.

## 3. Out of scope

- WIDE_SEARCH (separate row), store/place/withdraw logic
  (`ContainerStoreBehavior`, `ContainerPlaceBehavior`, `StoreAllBehavior`),
  the binding logic in backlog (a), any schema migration (the table stays
  `SERIAL PRIMARY KEY`).

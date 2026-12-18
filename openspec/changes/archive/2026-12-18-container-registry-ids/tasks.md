## 1. Spec (this change)

- [x] 1.1 State the one-id rule in `bot-behaviors`: one entry per position +
  dimension, ids are positive, a failed DB insert is a failure (`None`/raise,
  never `-1`), a second discovery resolves to the existing id, one runtime
  minter (the mod's `register`; the DB never mints at runtime), and a
  soft-deleted row does not shadow a new container.
- [x] 1.2 State the HTTP rule in `api-http`: `POST /containers` rejects a
  non-positive `id` (400), is idempotent per position, and a POST without `id`
  at an occupied position returns the existing id; at a free position it mints
  `nextId++` (the only runtime mint).
- [x] 1.3 Scenarios: failed insert leaves no `#-1` anywhere and retries on the
  first tick; the mod mints 3 for a placed barrel A then 4 for a discovered
  barrel B with no conflict, and a second discovery of B returns 4; after a
  stale restart with id 2 in the DB the startup sync_to_mod raises the mod's
  nextId to 3 and the first discovery gets 3 (no collision, no setval); a
  soft-deleted row; a placed and re-discovered chest are one entry; a restart
  sync keeps the DB id in the mod; a negative/zero id is rejected; a repeated
  POST is idempotent; a POST without id at a free position mints above the
  synced maximum.
- [x] 1.4 Record who mints ids: **one** runtime minter — the mod's `register`
  mints `nextId++` (placement and discovery both go through it; discovery
  posts `POST /containers` without an id and inserts the returned id into the
  DB explicitly); the DB stores durably and never mints (the `SERIAL` default
  is unused at runtime, no setval); the startup `sync_to_mod` raises `nextId`
  to `max(DB)+1`; `register` at an occupied position returns the existing id.
- [x] 1.5 Evidence in `proposal.md`: r3a5 agent.log:169 (duplicate key), :172
  `-> #-1`, :188 `-> #3` — read at `372eacd`: `ContainerDB.register` returns
  `-1` on any exception (`container_db.py:81-83`), the discovery loop posts it
  unchecked (`agent.py:5471-5477`), `HttpApiServer.handleContainers` accepts
  any id (`:2064-2067`), `registerWithId` is an unconditional `put`
  (`ContainerRegistry.java:30-33`); the DB `SERIAL` sequence was not advanced
  by the explicit-id inserts from `sync_from_mod`, so it handed out `2` again.
- [x] 1.6 `openspec validate container-registry-ids --strict` passes (rc 0).

## 2. Code (after the spec review PASS and the lead's code GO)

- [x] 2.1 `agent/container_db.py`: `register` takes an explicit `id` (the one
  the mod returned) and inserts with it — never a `SERIAL` default — and
  returns `None` on any failure (never `-1`); keep `sync_from_mod`
  `ON CONFLICT (id) DO NOTHING` but only add to `_cache` when the row is the
  one at that id; no `setval` and no `SERIAL` default is used (every id is
  explicit); a `removed` row at the same position does not block a new
  register.
- [x] 2.2 `agent/agent.py` discovery loop (`:5471-5474`): post
  `POST /containers` **without an id**; take the id from the response (the
  mod's `register` mints it or returns the existing id at an occupied
  position); if the response has no id, skip (no `_cache` entry, no log); then
  `ContainerDB.register(..., id=returned_id)` — on `None` skip the log and
  `_cache` (the id stays minted in the mod, so the next tick's POST without an
  id returns the same id); the `Discovered ... -> #<id>` log names the
  returned id.
- [x] 2.3 `ContainerRegistry.java`: `register` at an occupied position returns
  the existing id (no new entry); `registerWithId` stays `void` (base
  signature) and rejects `id <= 0` (no-op), keeps the first id at an occupied
  position, and at a free position rejects an id already held by another
  position (no-op, registry unchanged). The check and the put are ONE atomic
  step inside the registry via `registerExplicit(id, pos, dimension, placedBy)`
  (synchronized, returns the id now at the position or `-1` for a conflicting
  id; the lead's code GO: no `get(id)` followed by a separate
  `registerWithId` across the pool and server threads) — the handler answers
  200 with the returned id, 409 on `-1`; keep `Math.max(current, id + 1)` so
  the startup `sync_to_mod` raises the counter past the DB max — verify
  `register` after `sync_to_mod` always mints above `max(DB ids)`.
- [x] 2.4 `HttpApiServer.handleContainers`: `id <= 0` → 400; iterate the
  idempotent branches (existing position → return existing id, 200); the
  no-`id` branch returns the id from `register` (minted or existing); with an
  `id` the read-back after the atomic `registerExplicit`: the id at the posted
  position → 200, an id held by another position → 409 `{"error": ...}`.
  Tests for both 409 paths (free position with a held id; concurrent posts of
  the same id at two positions — exactly one 200, one 409) and the one-minter
  restart flow.
- [x] 2.5 Tests: the mod mints 3 for a placed barrel A, then a discovery of
  barrel B posts without an id, the mod returns 4, the row is inserted
  explicitly under 4 — no conflict; a second discovery of B returns 4 (no new
  id); a DB holding id 2 (startup sync_to_mod raises the mod's nextId to 3)
  → the first discovery's POST without an id gets 3, no collision and no
  setval; a failed insert returns `None`, no `_cache` entry, no log, and
  the next tick's POST without an id returns the existing id and the insert
  retries under it; `ContainerRegistry` unit tests for `register`/`registerWithId`
  at an occupied position, for a negative/zero id, and for `nextId` above the
  DB max after the sync; HTTP handler tests for 400, idempotent POST and the
  no-id mint. Java + Python suites bounded (`-Xmx2g`, `--max-workers=2`,
  `nice -n 19`; Python `ulimit -v 4194304`), one mutant per new guard red then
  restored byte-identical.
- [x] 2.6 Code review row; block the main row on it; on PASS `rig send the lead
  the reviewed sha. Done: reviewer PASS `REVIEW-9442401.md` (reviewer branch
  `06ba968`); trial eval-9442401 5/5; live on prod b24817a 12-18 16:23:54Z.

## 3. Out of scope

- WIDE_SEARCH (separate row), store/place/withdraw logic
  (`ContainerStoreBehavior`, `ContainerPlaceBehavior`, `StoreAllBehavior`),
  the binding logic in backlog (a), any schema migration (the table stays
  `SERIAL PRIMARY KEY`).

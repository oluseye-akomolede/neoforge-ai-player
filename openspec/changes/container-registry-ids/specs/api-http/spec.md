# Delta for api-http

## ADDED Requirements

### Requirement: Container registry endpoint accepts only positive ids and is idempotent per position

`POST /containers` is the single entry point through which the Python agent
syncs and registers containers. The id it carries is the mod-minted id a DB
row carries (or a DB row's id synced at startup); the endpoint MUST NOT
accept a non-positive id and MUST NOT create a second identity for a position
that already has one.

- `POST /containers` with `id`: a body whose `id` is `<= 0` MUST be rejected
  with HTTP 400 (`{"error": ...}`) and MUST NOT touch the registry.
- `POST /containers` with `id` for a position (x, y, z, dimension) that already
  has an entry: it is idempotent — the existing entry and its id are kept, the
  response is HTTP 200 with the existing id, and no second entry is created.
- `POST /containers` with `id` for a free position whose `id` is **already
  held by a different position**: it MUST be rejected with HTTP 409
  (`{"error": ...}`) and MUST NOT change the registry — the existing entry
  keeps its id and position, no entry is created at the new position. An id
  never moves to a second container.
- `POST /containers` without `id` (`register`): at an occupied position it MUST
  return the existing entry's id instead of minting a new one; at a free
  position it mints `nextId++` as today.
- `registerWithId(id, pos, dimension, placedBy)` is the atomic check-and-put
  for an explicit id: a non-positive `id` is a no-op; at an occupied position
  it keeps the existing entry (the first id wins) and still raises `nextId` to
  at least `id + 1`; for a free position it stores the entry under `id` only
  when `id` is not already held by another position — when it is, it leaves
  the registry unchanged — and on success raises `nextId` to at least
  `id + 1`. The method stays `void` (the base signature); the HTTP handler
  calls `registerExplicit(id, pos, dimension, placedBy)` — the same
  check-and-put under the registry monitor, returning the id that holds the
  posted position in the same dimension (the posted id on success, the existing
  id when the position already had one), or `-1` when the posted id is held by
  another position (the registry unchanged). The handler answers 200 with the
  returned id, or 409 on `-1`; nothing is read back outside the monitor. The
  check and the put are one atomic step inside the registry, never a `get`
  followed by a separate `registerWithId` the caller could interleave with
  another thread.
- `GET /containers` continues to list the registry; `DELETE /containers` by id
  is unchanged.

#### Scenario: A negative or zero id is rejected

- GIVEN the mod API is running with an empty container registry
- WHEN `POST /containers` arrives with `{"id": -1, "x": 0, "y": 117, "z": 12}`
  (or `"id": 0`)
- THEN the response is HTTP 400 and `GET /containers` lists no entry for that
  position and no entry with a non-positive id

#### Scenario: A repeated POST for the same position is idempotent

- GIVEN the registry holds the barrel at (0, 117, 12) under id 3
- WHEN `POST /containers` arrives again with `{"id": 3, "x": 0, "y": 117, "z": 12}`
  and then a `POST /containers` without `id` at the same position
- THEN both responses carry HTTP 200 with id 3
- AND `GET /containers` lists exactly one entry at that position, with id 3,
  and the registry size did not grow

#### Scenario: A POST with an id already held by another position is rejected

- GIVEN the registry holds the barrel at (0, 117, 12) under id 4 and an empty
  position (0, 117, 14)
- WHEN `POST /containers` arrives with `{"id": 4, "x": 0, "y": 117, "z": 14}`
- THEN the response is HTTP 409 and the registry is unchanged: id 4 is still
  at (0, 117, 12), (0, 117, 14) has no entry, and the registry size did not grow

#### Scenario: A POST without id at a free position mints above the synced maximum

- GIVEN the startup sync posted entries with ids 1, 2 and 3, so `nextId` is 4
- WHEN `POST /containers` without `id` arrives for a free position
- THEN the response carries id 4 and the registry holds it
- AND a later `POST /containers` with `id: 4` for a different position is
  rejected with HTTP 409 — id 4 does not move to a second container

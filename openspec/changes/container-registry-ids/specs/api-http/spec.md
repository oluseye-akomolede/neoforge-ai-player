# Delta for api-http

## ADDED Requirements

### Requirement: Container registry endpoint accepts only positive ids and is idempotent per position

`POST /containers` is the single entry point through which the Python agent
syncs and registers containers. The id it carries is the DB's decided id
(`ContainerDB.register` or a DB row synced at startup); the endpoint MUST NOT
accept a non-positive id and MUST NOT create a second identity for a position
that already has one.

- `POST /containers` with `id`: a body whose `id` is `<= 0` MUST be rejected
  with HTTP 400 (`{"error": ...}`) and MUST NOT touch the registry.
- `POST /containers` with `id` for a position (x, y, z, dimension) that already
  has an entry: it is idempotent — the existing entry and its id are kept, the
  response is HTTP 200 with the existing id, and no second entry is created.
- `POST /containers` without `id` (`register`): at an occupied position it MUST
  return the existing entry's id instead of minting a new one; at a free
  position it mints `nextId++` as today.
- `registerWithId(id, pos, dimension, placedBy)` for an occupied position keeps
  the existing entry (the first id wins) and still raises `nextId` to at least
  `id + 1`; for a free position it stores the entry under `id` and raises
  `nextId` to at least `id + 1`.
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

#### Scenario: A POST without id at a free position mints above the synced maximum

- GIVEN the startup sync posted entries with ids 1, 2 and 3, so `nextId` is 4
- WHEN `POST /containers` without `id` arrives for a free position
- THEN the response carries id 4 and the registry holds it
- AND a later `POST /containers` with `id: 4` for a different position is
  rejected or keeps the id-4 entry at its original position — id 4 does not
  move to a second container

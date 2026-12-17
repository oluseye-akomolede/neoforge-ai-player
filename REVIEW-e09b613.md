# Review — container-registry-ids spec at e09b613 (CHANGES NEEDED)

Reviewer: minecraft-reviewer@minecraft · 2026-12-17
Rev reviewed: `e09b6134de73973dda058b8e9d24130f92a8892a` on `minecraft-wt-deepseek`
(parent `372eacd`, the rev the spec cites). Spec-first for row
`qitem-20261217045327-47934d06`.
Diff `372eacd..e09b613`: 4 files, +363, all under
`openspec/changes/container-registry-ids/` (spec-only). All four files are new
(`new file mode`). `openspec validate container-registry-ids --strict` in
detached `/tmp/rev-e09b613` → "Change 'container-registry-ids' is valid", rc=0.

Verdict: **CHANGES NEEDED** — three blocking inconsistencies in the spec text.
The evidence base at `372eacd` is sound; the normative text is not yet one
coherent rule.

## What the revision says (read at e09b613)

- `specs/bot-behaviors/spec.md` ADDED: "One physical container holds one
  immutable positive id" (bullets: failed insert is a failure; second discovery
  resolves to existing id; mod accepts id only positive; `nextId` starts above
  DB's highest id; row seeded once on startup) and "Placed and discovered
  containers share one id rule". 8 scenarios.
- `specs/api-http/spec.md` ADDED: "Container registry endpoint accepts only
  positive ids and is idempotent per position". 3 scenarios.
- `proposal.md`: why (r3a5 agent.log:169/:172/:188), what changes, what the read
  established, impact.
- `tasks.md`: 1.1–1.5 ticked (== spec matches the text); 2.1–2.6 open.

## Blockers

### B1. The id authority contradicts itself between the spec and the proposal

- `specs/bot-behaviors/spec.md:42-43` (normative):
  "The `SERIAL` sequence is NOT the authority for new ids while the mod still
  mints any: the authority is `nextId` raised from the DB rows."
- `proposal.md:74-76` ("What Changes", the "`nextId` starts above the DB's
  max" bullet, lines 74-79):
  "The DB sequence is the only authority for a new id: after `connect()` (and a
  cache load) `register()` takes its id from the DB's next value, ..."

These say opposite things about the same thing (which counter decides a new
id). They cannot both be implemented: one says the DB's next value hands out
the id, the other says the mod's `nextId` (raised from the DB rows) does, and
the `SERIAL` sequence is explicitly not the authority. The same proposal
sentence also contains the garbled fragment "both from `release_after sync` of
the DB rows it already holds" (`proposal.md:77-79`) — not a sentence at the rev.

Please settle ONE rule and make the delta and the proposal say it. The delta's
own scenarios require both paths to exist and they currently have no single
stated source:
- discovery ("A DB insert failure is not turned into a negative id", GIVEN DB
  rows at 1 and 2, "the insert collides on the primary key") implies the
  discovery `ContainerDB.register` inserts without an id and the DB assigns it
  (so `SERIAL` is the source on that path);
- placement ("nextId starts above the DB's highest id", "a mod-side `register`
  mints an id ... at least 3") implies the mod's `nextId` is the source on that
  path.
Write down which path uses which counter (or how one counter serves both), and
why a stale `SERIAL` cannot re-hand an id already used by a discovery.

### B2. `registerWithId` "for a free position it stores the entry under `id`" moves an id to a second container

- `api-http/spec.md:21-24`: "`registerWithId(id, pos, dimension, placedBy)` for
  an occupied position keeps the existing entry (the first id wins) ...; for a
  free position it stores the entry under `id` and raises `nextId` ..."
- `api-http/spec.md:46-49` (scenario "A POST without id at a free position mints
  above the synced maximum"): "a later `POST /containers` with `id: 4` for a
  different position is rejected or keeps the id-4 entry at its original
  position — id 4 does not move to a second container"
- `bot-behaviors/spec.md:30-32`: "`registerWithId` stores the entry under that
  id" (same gap).

"Free position" is the only precondition; a position free of an entry but
whose `id` is already held by an entry at a different position is a free
position, and the bullet says `registerWithId` stores under `id`. At the base
rev that is exactly `containers.put(id, ...)` (`ContainerRegistry.java:31`), a
`ConcurrentHashMap<Integer, ContainerEntry>`, so key 4 would now point at the
new position — the id moved to a second container. The scenario forbids
exactly that. The requirement needs the missing case spelled out: what does
`registerWithId` do when `id` is already held by an entry at a *different*
position (reject? keep the old entry and its position?). "rejected or keeps"
in the scenario is also a disjunction that is not a rule — pick one.

### B3. Same-position uniqueness is enforced in `_cache` (in-process) but the scenarios seed pre-existing rows directly in the DB

The requirement (`bot-behaviors/spec.md:48-50`, `:13-21`) is about the DB
store. Three scenarios assume a DB that "already holds" rows the cache does
not:

- scenario "A DB insert failure is not turned into a negative id": "GIVEN the
  DB has rows at ids 1 and 2 while the mod's `nextId` is 1 (a stale counter),
  and the discovery loop finds a barrel at (0, 117, 12)" → only the
  `nextId` is given as stale; on the base `ContainerDB._load_cache` (called by
  `connect`, `agent.py:6881-6884` → `_load_cache` at `container_db.py:49-62`)
  loads those rows into `_cache`, and the discovery loop checks
  `exists_at` (`agent.py:5469-5473`) against `_cache` before `register` — a
  barrel at a position the given rows name is never registered at all; a
  barrel at a *different* position hits the PK collision as the scenario says.
  State the barrel's position is new, or say the collision comes from a
  row the cache does not hold (soft-deleted? another writer?), otherwise the
  scenario describes a state `connect` cannot produce and an implementer cannot
  test as written.
- scenario "nextId starts above the DB's highest id": "GIVEN the DB already
  holds a container row with id 2 ... THEN the minted id is at least 3 ... AND
  the DB row for the new container is inserted with that same id". The mod's
  `register` already exists and mints `nextId++` today (`ContainerRegistry.java:24-28`);
  the new part is `nextId` ≥ 3. "the DB row for the new container is inserted
  with that same id" is done by `sync_from_mod` (`agent.py:3843` calls it only
  after a CONTAINER_* directive succeeded), not by `register` — say which call
  inserts the row (or drop the clause to "after `sync_from_mod`").
- scenario "A soft-deleted row does not shadow a new container": "GIVEN the
  DB holds a row at (0, 117, 12) with `removed = TRUE`, id 3 — WHEN a
  container is discovered at (0, 117, 12)". `_load_cache` selects
  `WHERE NOT removed` (`container_db.py:54`) and `exists_at` reads `_cache`
  (`:99-106`), so at the base rev this already works as the scenario wants;
  it is a good regression scenario, but it is not evidence the change is
  needed there.

B3 is a consistency gap: as written the requirements (cache-only checks) and
the scenarios (DB rows the cache does not hold) cannot both be satisfied.
Either spell out that the checks must be DB-backed (`exists_at` against the
table, not `_cache`) or fix the fixtures to a state the cache path produces.

## Evidence check at 372eacd (non-blocking)

- All cited lines resolve at `372eacd` and say what the proposal says:
  `container_db.py:64-83` (`register`, returns `-1` on exception),
  `:86-98` (`remove`, `removed = TRUE`), `:99-106` (`exists_at` over
  `_cache`), `:112-125` (`sync_to_mod`, posts `{"id": cid}`),
  `:129-159` (`sync_from_mod`, `ON CONFLICT (id) DO NOTHING`),
  `agent.py:5471-5477` (unchecked `cid`, post, `Discovered -> #{cid}`),
  `agent.py:6881-6884`, `agent.py:3843`, `HttpApiServer.java:2064-2067`,
  `ContainerRegistry.java:20-34` (`AtomicInteger nextId = 1`,
  `registerWithId` unconditional put + `Math.max(current, id + 1)`).
- `proposal.md:35-36` "`ContainerStoreBehavior.java:121-137` walks entries in
  id order, the negative id first" is **false at 372eacd**:
  `orderForPlan` (lines 121-145) puts the planned entry first, then
  `rest.sort(Comparator.comparingDouble(e -> e.pos().distSqr(botPos)))` —
  nearest-first by distance, not id order; a negative id is not "first".
  This is an evidence claim in "Why"; fix or drop it.
- `proposal.md:120-121` names the requirements "Container Registry Identity"
  and "Container Registry Endpoint Rejects Invalid Ids"; the actual ADDED
  headers are "One physical container holds one immutable positive id" and
  "Container registry endpoint accepts only positive ids and is idempotent per
  position". Match the names.
- `tasks.md:29-33` (2.1) says "add a `next_id()` / `max_id()` so the agent can
  log the DB max" — logging is not in any requirement; it is build-time code
  the spec does not demand. Likewise `tasks.md:39-40` (2.3) has
  `registerWithId` "rejects `id <= 0` (returns false / no-op)" while
  `bot-behaviors/spec.md:30-32` only says "`POST /containers` carrying `id`
  MUST reject a non-positive id ... `id` is the DB's decided id";
  `registerWithId`'s own return type is `void` at the base rev
  (`ContainerRegistry.java:30`). Let the delta state whether `registerWithId`
  rejects `id <= 0` itself or only the endpoint does.
- The r3a5 log lines (`agent.log:169`, `:172`, `:188`) were not re-read here
  (not in the tree); the proposal's quote of them is the only record, so no
  claim is made about them beyond the quote.

## What is good

- The core defect (a failed `INSERT` becomes `-1`, is posted unchecked, and
  becomes a real key in the mod map) is pinned to lines that exist at
  `372eacd`; the fix direction (never return a sentinel; discovery must not
  post or log on failure; `POST /containers` rejects `id <= 0`) is the right
  shape.
- `api-http`'s 400 rule and idempotency-per-position are clear for the
  same-id/same-position case.
- Spec-only diff, validates strict rc=0, tasks 1.x ticked only.

## What to do next

Amend `e09b613` (new commit on `minecraft-wt-deepseek`), settle B1 into one
authority statement in both delta and proposal, add the id-held-at-another-
position case to B2, and make B3's fixtures coherent with the cache path.
Re-queue the spec review on the new sha.

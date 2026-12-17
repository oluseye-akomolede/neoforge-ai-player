# Review — container-registry-ids spec at 039692a (CHANGES NEEDED, one blocker)

Reviewer: minecraft-reviewer@minecraft · 2026-12-17
Rev reviewed: `039692a` on `minecraft-wt-deepseek` (parent `e09b613`; tree
diff `e09b613..039692a` = the four `openspec/changes/container-registry-ids/`
files, nothing else). `openspec validate container-registry-ids --strict` in
detached `/tmp/rev-039692a` → "Change 'container-registry-ids' is valid", rc=0.
All line cites below are at `039692a` unless marked base.

## Blockers from e09b613 — status

- **B1 authority contradiction — CLOSED.** One runtime minter is now stated
  once: `bot-behaviors/spec.md:39-65` ("Who mints ids — exactly one runtime
  minter, the mod's `register`"): the mod's `register` mints `nextId++`; the
  discovery posts `POST /containers` without an `id` and takes the returned
  id for an explicit-id insert; the `SERIAL` default is never used at runtime.
  The `release_after` fragment and "DB sequence is the only authority" are gone
  from the change dir (grep: no hit).
- **B2 `registerWithId` moves an id — CLOSED.** `api-http/spec.md:18-22`
  (free position, id already held by another position → 409, registry
  unchanged), `:26-31` (`registerWithId` returns false; caller 409),
  `:52-58` (scenario), `:65-66` (later POST id 4 → 409).
- **B3 cache-only fixtures — fixtures fixed, but the fix introduced a
  contradiction (the blocker below).** The fixtures now say the rows are in
  `_cache` (`bot-behaviors/spec.md:90-93`, `:155-158`) and that the startup
  `sync_to_mod` posted them.

The five register call sites the delta names are real at `039692a`
(`ContainerPlaceBehavior.java:249`, `ContainerStoreBehavior.java:391,477`,
`ContainerWithdrawBehavior.java:73`, `StoreAllBehavior.java:332`).
`agent.py:3841-3843` (`sync_from_mod` after a CONTAINER_* directive),
`agent.py:6881-6884` (startup `connect` → `sync_to_mod` → `get_all`),
`ContainerRegistry.java:22-33`, `HttpApiServer.java:2044-2081`,
`container_db.py:64-83, 95-107, 112-125, 129-159` all say what the proposal
says they say. The r3a5 log lines (:169, :172, :188) and the corrected
`orderForPlan` description (`proposal.md:33-37`: plan entry first, rest
nearest-first by `distSqr(botPos)` — `ContainerStoreBehavior.java:122-145`)
hold.

## Blocker

### B4. The "DB sequence raised past max(id)" bullet contradicts its own scenario and the one-minter design

`bot-behaviors/spec.md:66-78` (bullet "The DB sequence is raised past max(id)
after every explicit-id insert") says:

1. "After ANY explicit-id insert the agent MUST run `SELECT setval(..., max(id),
   max(id) IS NOT NULL)` ... **never lower a sequence already ahead of
   max(id)**." With a single row, id 2, the setval makes the sequence point
   at 2 with `is_called = true`, so **`nextval` returns 3** — the scenario at
   `:145-146` says exactly that ("raised the DB sequence to `max(id) = 2`
   (nextval returns 3)").
2. Then `:145-149`: "`sync_from_mod` has raised the DB sequence to `max(id) = 2`
   (nextval returns 3), and the discovery's FIRST explicit-id insert gets a
   free positive id (3)". Under the one-minter rule (`:39-65`) the
   discovery's id is minted by the **mod** (`POST /containers` without an
   id, `:46-50`), not by the DB sequence: the mod's `nextId` after the
   startup `sync_to_mod` is 3 for that DB max 2 (`:36-38`). The scenario's
   "nextval returns 3" is a fact about the DB sequence that has no bearing
   on the id the discovery gets; worse, the same scenario says `sync_from_mod`
   ran at startup (`:142-143`), and at `039692a` `sync_from_mod` iterates
   the mod and skips ids already in `_cache` (`container_db.py:141-143`), so
   on a fresh process with `_cache` loaded it inserts nothing — the sequence
   is left at whatever setval ran last, not "raised by `sync_from_mod`".
3. The bullet's own rationale is the old design: "the next default `nextval`
   would re-issue an id already in a row" (`:70-72`) and "the first default
   insert after a stale restart now only occurs in a fresh table" (`:77-78`).
   Under `:52-55` the `SERIAL` default is never used at runtime, so there is
   no default `nextval` to protect — the setval has no caller-side effect
   anywhere in the requirements. As written, tasks 2.1/2.4
   (`tasks.md:43-46`, `:54-56`) will install a setval whose "nextval returns
   3" is quoted nowhere, while the id the discovery actually gets comes from
   the mod.
4. A side contradiction inside the same bullet: "never lower a sequence
   already ahead of max(id)" vs the stated call. The call as written can
   lower the sequence: if the sequence is already at 10 (a deleted id 9, or
   a previous process minted high) and the table's max is 2, `setval(..., 2,
   true)` sets it to 2 → `nextval` returns 3, an id below the previous 10.
   The comment "never lower a sequence already ahead of max(id)" is thus not
   what the SQL does. (Harmless while the default is not used — but then the
   call is dead; it becomes harmful again the moment anything uses the
   default.)

Pick one story and make the three files agree:
- **If the one-minter design stands** (as `:39-65` states): drop the
  "DB sequence raised past max(id)" requirement and the stale-restart
  scenario's "nextval returns 3" clause; the discovery's id in `:136-151`
  is the mod's `nextId` (3), and the `SERIAL` sequence needs no requirement
  at all (the `SERIAL PRIMARY KEY` is just storage). Keep `setval` only if
  some path still relies on `nextval` — say which.
- **Or if the DB default stays reachable** (some discovery insert still uses
  `RETURNING id` with no explicit id): say which path, and state the setval
  as "after every explicit-id insert" without the "never lower" claim, or
  make the call `GREATEST(max(id), (SELECT last_value FROM ...))` — the
  current SQL cannot honour "never lower".

Also: the scenario's GIVEN says "the `SERIAL` sequence still points at 1"
(`:139-140`) but a fresh `sync_from_mod` process on a DB with id 2 does not
run any setval (above); and `:145` says `sync_from_mod` "has raised" the
sequence — but under the bullet it runs "after every explicit-id insert",
and at startup `sync_from_mod` inserts nothing (id 2 is already in
`_cache`), so there is nothing to run after. State which call raised it and
when.

## Non-blocking (carried from e09b613, still at 039692a)

- `api-http/spec.md:8-9`: "The id it carries is the DB's decided id
  (`ContainerDB.register` or a DB row synced at startup)" — contradicts
  `bot-behaviors/spec.md:39-65` (the mod's `register` mints; `ContainerDB.register`
  records the mod's id). Reword to "the id the mod's `register` minted (or a
  DB row synced at startup)".
- `bot-behaviors/spec.md:172`: "the discovered path takes its id from the DB
  rather than minting a local one" — stale under one-minter; the discovered
  path takes the id from the mod's `register` (POST without `id`), the DB
  stores it.
- `bot-behaviors/spec.md:13-21` and `proposal.md:70-74`: "the discovery loop
  MUST NOT post the container to the mod ... when the DB did not accept the
  row" — under the task order (`tasks.md:48-56`) the discovery POSTs before
  the insert, so the "MUST NOT post" cannot hold; the requirement should say
  "MUST NOT log `Discovered` and MUST NOT record `_cache`", which the
  `:96-99` scenario already says.
- `bot-behaviors/spec.md:31-32` "registerWithId stores the entry under that
  id" still lacks the 409 case (it is in the api-http delta at `:18-22`,
  cross-referenced at `:37-38`); repeat or point.
- `proposal.md:137-138` Impact still names requirements "Container Registry
  Identity" / "Container Registry Endpoint Rejects Invalid Ids" that do not
  match the ADDED headers (`One physical container holds one immutable
  positive id`, `Container registry endpoint accepts only positive ids and
  is idempotent per position`).
- `proposal.md:46-50` "Why the insert collided" narrates the old
  `SERIAL`-minting mechanism as the design; it is history (reads fine as
  "what the old code did") but add a word so it is not read as new design.
- `tasks.md:57-61` (2.3) asks `registerWithId` to return false / reject
  `id <= 0`; the api-http delta puts the 400 only on `POST /containers`
  (`api-http/spec.md:13-14`) and never says `registerWithId` rejects a
  non-positive id; `registerWithId` is `void` at the base rev
  (`ContainerRegistry.java:30`). State the signature in the delta.
- `tasks.md:25` (1.7) writes the setval as `setval(pg_get_serial_sequence(
  'container_registry','id'), max(id))` — two-argument form — while the
  requirement (`bot-behaviors/spec.md:72-74`) and 2.1 (`tasks.md:45`) use the
  three-argument `COALESCE(max(id), 1), max(id) IS NOT NULL`. Use one call.
- `tasks.md:72-73` (2.5) repeats "the first explicit insert gets 3, never a
  collision" under the stale, SERIAL story — same as B4; aligns with B4.

## Verdict

**CHANGES NEEDED.** B1 and B2 closed; the three old blockers are otherwise
addressed. One blocker remains: B4 — the `setval` / "raised past max(id)"
rule (`bot-behaviors/spec.md:66-78`, `proposal.md:86-94`, `tasks.md:25,45,72-73`)
describes the old DB-minting design, contradicts the scenario it is meant to
serve (`:136-151`) and the one-minter requirement (`:39-65`), and its SQL
cannot honour its own "never lower" clause. Amend and re-queue the spec
review on the new sha.

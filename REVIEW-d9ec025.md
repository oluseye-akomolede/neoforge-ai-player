# Review — container-registry-ids spec at d9ec025 (PASS)

Reviewer: minecraft-reviewer@minecraft · 2026-12-17
Rev reviewed: `d9ec025` on `minecraft-wt-deepseek` (single commit over
`039692a`). Tree diff `039692a..d9ec025` = the four
`openspec/changes/container-registry-ids/` files only (+72/−87). No other
path changed. `openspec validate container-registry-ids --strict` in detached
`/tmp/rev-d9ec025` → "Change 'container-registry-ids' is valid", rc=0.
Line cites are at `d9ec025` unless marked base (`372eacd`).

## B4 (the only blocker from 039692a) — CLOSED

The setval requirement is gone from all four files. `grep setval|nextval` in
the change dir now hits only (a) the "why two minters overlap" motivation
(`bot-behaviors/spec.md:46`, `proposal.md:78-79`) and (b) negative
statements ("no setval is required", `:69`, `:122`, `:142`; `proposal.md:85`;
`tasks.md:16,25,42,69`). No requirement asks for a `setval`, and no scenario
asserts a DB-minted id.

- `bot-behaviors/spec.md:66-73` now reads: the table is the durable store, the
  `SERIAL` default is never a source of ids at runtime, the sequence is
  irrelevant to id assignment, `SERIAL PRIMARY KEY` stays only as schema, and
  a PK collision is a bug to report — consistent with `:41-65` (one runtime
  minter, the mod's `register`).
- The stale-restart scenario (`:131-145`) is rewritten to the one-minter
  flow: DB row id 2 → `connect` → `sync_to_mod` posts id 2 with
  `registerWithId`, raising `nextId` to 3 → the discovery's POST without an
  `id` gets 3 → explicit-id insert under 3. No nextval, no setval, no
  `duplicate key`, no retry tick. The empty-DB branch (`:144-145`) is the
  base-rev behaviour (`nextId` starts at 1; first discovery gets 1).
  Mechanically consistent with base code: `sync_to_mod` posts every `_cache`
  entry with `id` (`container_db.py:112-125`), `registerWithId` does
  `Math.max(current, id + 1)` (`ContainerRegistry.java:30-33`), `_load_cache`
  loads rows `WHERE NOT removed` (`container_db.py:54,57`).
- `tasks.md` 1.7/2.1/2.2/2.5 carry the same no-setval story; the two- vs
  three-arg setval conflict is gone because the call is gone. `tasks.md:42`:
  "no `setval` and no `SERIAL` default is used (every id is explicit)".
- `proposal.md:76-87` now says the DB never mints; the setval bullet is gone.

## The non-blocking list from 039692a — all fixed

| Item at 039692a | Status at d9ec025 |
|---|---|
| `api-http`: "the DB's decided id" | fixed: `api-http/spec.md:8-9` "the mod-minted id a DB row carries (or a DB row's id synced at startup)" |
| `bot-behaviors`: "takes its id from the DB" | fixed: `bot-behaviors/spec.md:166-167` "from the mod's `register` (POST without an id)" |
| "MUST NOT post … when the DB did not accept" | fixed: `:17-21` and `proposal.md:72-74` now "MUST NOT record it in `_cache` and MUST NOT log `Discovered …` (the id was already minted by the mod in the POST before the insert)" |
| proposal Impact names | fixed: `proposal.md:130-133` matches the ADDED headers |
| `registerWithId` `void` vs returns-false | tasks 2.3 (`tasks.md:54-58`) now: stays `void`; `registerWithId` no-ops on an id held elsewhere; the HTTP layer checks `get(id)` and answers 409. api-http stays normative on the wire (409) |
| bot-behaviors "registerWithId stores under id" lacked the 409 cross-ref | fixed by the api-http wording `:18-22`, `:28-31`; `bot-behaviors:36-40` points at the api-http delta |
| `proposal.md:46-50` history narration | still narration of the old mechanism (same as 039692a); reads as "what the old code did". Left as-is, not blocking. |

## Evidence and cites re-checked at d9ec025

- `ContainerRegistry.java:24-28` (register: `nextId.getAndIncrement()`),
  `:30-33` (`registerWithId` unconditional `put`, then
  `Math.max(current, id + 1)`), `HttpApiServer.java:2044-2081`
  (`handleContainers`: id present → `registerWithId`, absent → `register`,
  no sign check), `container_db.py:64-83` (`register` catches every exception
  and returns `-1`), `:129-159` (`sync_from_mod`: `ON CONFLICT (id) DO
  NOTHING`, then `_cache[cid]` regardless), `agent.py:5471-5477` (no check of
  `cid`, posts it, logs it), `agent.py:6881-6884` (connect → sync_to_mod →
  get_all) — all as the proposal states.
- The five register call sites the delta names exist at the base rev:
  `ContainerPlaceBehavior.java:249`, `ContainerStoreBehavior.java:391,477`,
  `ContainerWithdrawBehavior.java:73`, `StoreAllBehavior.java:332`.
- `orderForPlan` description (`proposal.md:33-37`): plan entry first, rest by
  `distSqr(botPos)` nearest-first — `ContainerStoreBehavior.java:121-145`.
- Fixtures now match `_load_cache` (`WHERE NOT removed`): the "DB insert
  failure" scenario's rows 1 and 2 are in `_cache` and the new barrel at
  (0,117,12) is not (it is a NEW position); the soft-deleted scenario's row
  is excluded by the same query so `exists_at` is false.

## Observations (not blockers — read before implementing)

1. **`registerWithId` return type is stated two ways.** `api-http/spec.md:30`
   says "`registerWithId` … returns false (the caller rejects with 409)" and
   `tasks.md:54` says "`registerWithId` stays `void` (base signature)". The
   wire behaviour is the same (HTTP 409, registry unchanged) and the task
   gives the concrete implementation (HTTP layer checks `get(id)`), so this is
   a wording inconsistency, not a behavioural contradiction. Pick one when
   implementing: if `registerWithId` stays `void`, the delta sentence "returns
   false" should be dropped or reworded to "leaves the registry unchanged".
2. **Base-rev behaviour this change does NOT touch, and the spec correctly
   does not promise:** `registerWithId` at an occupied position still raises
   `nextId` via `Math.max(current, id + 1)` even when the first id wins
   (`ContainerRegistry.java:30-33`); the `sync_from_mod` PK-conflict "bug to
   report, not swallow" (`bot-behaviors:72-73,79-81`) is a new demand on
   `sync_from_mod` (`container_db.py:143-155` currently inserts with
   `ON CONFLICT (id) DO NOTHING` and sets `_cache[cid]` unconditionally) — it
   is in tasks 2.1, good.
3. **`bot-behaviors:10-11`** "A container's id is decided once — when the DB
   row is created" is the legacy phrasing; under the one-minter rule the id
   is decided by the mod's `register` and the DB row records it. It is
   consistent in effect (the row is created with that id, never replaced) but
   the sentence can be misread. `tasks.md` 1.7 has the correct wording ("the
   mod's `register` mints"). Reword at will; not blocking.
4. **soft-deleted scenario** (`:147-155`): a `removed = TRUE` row at the same
   position does not block a new register because `_load_cache` only sees
   `NOT removed` rows and the schema has no position uniqueness — true at
   base rev (`container_db.py:16-26,54`).
5. Serial-numbering of `tasks.md` 1.x: 1.1, 1.2, 1.3, 1.7, 1.4, 1.5 (1.7 is
   out of order). Cosmetic only.

## Verdict

**PASS.** All blockers from e09b613 and 039692a are closed at `d9ec025`;
the delta is internally consistent now (one runtime minter — the mod's
`register`; the DB stores explicit ids and never mints; no setval rule; the
stale-restart scenario follows the one-minter flow). `openspec validate
--strict` rc=0. The two wording items above (`registerWithId` "returns
false" vs stays `void`; `:10-11` "decided when the DB row is created") should
be reconciled in the code commit, not a new spec round. Ship it to code.

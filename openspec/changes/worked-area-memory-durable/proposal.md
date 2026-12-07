# The bot remembers where it worked across an agent restart

## Why

`worked-area-memory` records worked areas in process memory
(`self._worked_areas`, `agent/agent.py`), and states plainly that the record is
**not durable**: an agent restart (pod delete or crash) loses it, and after a
restart a "go back to the area you cleared" order gets the honest
"no record of working there" decline.

The owner decided (2026-12-07 16:55Z) that this limitation is now the work to
fix, before the two near-miss fixes. A bot commonly loses its process to a pod
delete (deploy, crash, reschedule); losing the work-site memory with it means
the very next order that references prior work fails to bind. The memory should
survive, so the bot can still answer "the area you cleared" after it comes back.

## What changes

- The worked-area record is persisted **per bot** to the agent's existing
  Postgres store, and reloaded into `self._worked_areas` on agent start, so an
  order referring to prior work binds to it after a restart.
- The in-process behaviour from `worked-area-memory` is unchanged: same field
  shape, same `kind: worked_area` label, same render, same 8-entry cap, same
  16-block dedup. Durability is a storage layer under the same list, not a
  second record.
- On restart the list is **rebuilt from the store** and the cap and dedup are
  re-applied, so a store that somehow carries more than 8 entries or near
  duplicates still yields the same bounded list a live process would hold.
- If the store is unavailable (connection refused, SQL error), the bot **still
  runs**: memory falls back to in-process only, the failure is logged once, and
  no exception reaches the poll loop.

## Which store, and why (chosen from source)

The agent already persists per-bot state in Postgres (`PG_DSN`). The only
**per-bot durable** store already present is the pgvector `memories` table used
by `SemanticMemory` (`agent/semantic_memory.py`, keyed by `bot_name`, DDL in
`agent/testing/sql/memories.sql`), which is provisioned and connected on every
agent start (`agent.py:614`). It survives a pod delete.

Rejected alternatives, from source:
- `waypoints.py` writes `agent/waypoints.json` — inside the package dir, keyed
  by **server** not bot, and lost on pod delete just like the process memory.
  Not durable, not per-bot: wrong store.
- A new table/service would mean a manifest and migration change; the row says
  no new service, no new secret, no manifest change without asking first.

So the durable record reuses the existing `memories` table under its own
`category` (`worked_area_state`), storing the worked-area list as JSON in the
existing `content`/`metadata` columns for that bot, and reading it back on boot.
This needs **no schema change and no manifest change**.

## Explicitly not in scope

- Cross-*server* isolation beyond the existing per-`bot_name` key: entries are
  per bot, exactly as the table already scopes them.
- Migration of any already-running process' in-memory list on deploy; a restart
  after deploy simply starts empty (as today) and persists from then on.
- Changing what counts as a worked area, the cap, or the render.

## Spec structure note (for the reviewer)

This is a self-contained ADDED delta on `l3-spec-driven-planning`, not a
MODIFIED of `worked-area-memory`'s requirement, because that base change is not
yet archived and its requirement is not in the live spec yet. A MODIFIED against
a not-yet-live header would be refused at archive time (confirmed with
`openspec validate --strict`). The durability requirement therefore restates the
record-and-bind behaviour it builds on and supersedes the base change's
non-durability statement, so it archives cleanly on its own.

## Risks

Store write on the COMPLETED path must not raise into the poll loop (same rule
as `_bot_position`): every store call is best-effort and wrapped.
A shared `memories` table reuses one channel for two kinds of row; the
`category` value keeps worked-area state separable from semantic memories so a
semantic recall never returns it.

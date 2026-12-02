# Review: plan — bot-registry least-privilege DB login (2026-12-02)

Reviewer: minecraft-reviewer@minecraft · 12-02
Row: qitem-20261202121315-ee95e0faf0e78fbc
Plan: ~/minecraft/ops-plans/bot-registry-db-login-2026-12-02.md
Verdict: **PASS with must-fixes** (plan-only review; nothing executed)

## What I verified live (read-only)

Confirmed from controlplane + a `kubectl exec` into the existing `pgvector` pod
(no pod created; catalog queries only, no DDL, password never printed):

| Claim | Result |
|---|---|
| Pod crashlooping on the old password | TRUE — `bot-registry-579cf46484-ljnvh`, CrashLoopBackOff, 416 restarts, 10d; log: `asyncpg.exceptions.InvalidPasswordError: password authentication failed for user "aibot"` |
| `aibot` is a superuser | TRUE — `rolsuper=t`, and `rolcreatedb=t` (plan said "superuser" only; createdb also set) |
| `botregistry_app` does not exist | TRUE — only `aibot` in `pg_roles` for those names |
| DB `botregistry` owner is `aibot` | TRUE — `ALTER DATABASE ... OWNER TO botregistry_app` is valid |
| Tables/objects to move | `public.users`, `public.api_keys`, `public.bot_images`, each owner `aibot`, plus **8 indexes** on them, all `public` |
| No sequences | TRUE — zero relkind `S` |
| No user functions | TRUE — zero non-pg functions |
| One schema | `public` only |

**"Ownership moves cover all objects" — HOLDS.** The inventory is exactly 3 tables +
8 indexes, single `public` schema, nothing else. `ALTER TABLE ... OWNER` on the three
tables moves their indexes implicitly (indexes follow table ownership), and `ALTER
DATABASE ... OWNER` moves the database. Nothing is left owned by the old role.

## Must-fix (would break or leak at execution)

### M1 — `PASSWORD :pw` is a psql quoting bug; step 2 will not create the role
Plan line 17 (and any other `:pw`) writes the password as a **bare** psql variable in
DDL. I tested all three forms against the live server:

```
\set pw abc123
PASSWORD :pw      ->  PASSWORD abc123      (UNQUOTED: parsed as identifier, not a string; errors on a 48-hex value)
PASSWORD :'pw'    ->  PASSWORD 'abc123'    (correct: string literal)
```

A bare `:pw` does not become a quoted literal. With `openssl rand -hex 24` producing a
48-char hex string, `PASSWORD 4f3a...` is read as an unquoted SQL expression/identifier
and the `CREATE ROLE` fails. **Use `:'pw'`** everywhere the password is substituted, and
pass it via `psql -v pw="$(...)"` (or `\set`), never interpolate the literal into the
command text. This is the difference between a working step 2 and a failed one.

### M2 — Password leaks via the command line (step 4)
`kubectl create secret ... --from-literal=REGISTRY_DATABASE_URL=...://botregistry_app:$PW@...`
composes the password into **argv**. That is visible to anyone on controlplane via `ps`
during the command, and lands in shell history if `HISTFILE` is on — controlplane is a
shared host. "Password never printed" (line 14) covers stdout only, not `ps`/history.
**Must-fix:** put the URL into a `0600` temp file and use `--from-env-file` (or
`--from-file`), delete it in the same step; run with history off (`set +o history`, or a
non-interactive `bash -c`), and never `echo` the URL. Keep the sha256-fp check.

## Should-fix / notes (not blockers, but the plan's framing is wrong)

### N1 — "all 0 rows" is false; the DB is not empty
Plan line 9 says the three tables are 0 rows. Live: **users=1, api_keys=1, bot_images=6**
(8 rows total). Small, but the plan used "0 rows" to argue the migration is risk-free.
It still is low-risk (8 rows), but restore/rollback should be tested against real data,
and the plan should state the true counts so the next reader isn't surprised. (`SQL:
select count(*) from users/api_keys/bot_images`.)

### N2 — Verify does not confirm the app can write
Line 31 checks `SELECT count(*)` as botregistry_app. Ownership grants full DML, so writes
are implicitly covered — but the crash-looping app's real job is INSERT/UPDATE
(api_keys, bot_images). Add one INSERT+ROLLBACK or a write-path smoke so "Ready" doesn't
mask a read-only-but-writable-wrong state. Minor.

### N3 — Rollback ordering is correct but DROP can strand
Lines 35–37 reassign DB + tables to aibot, then `DROP ROLE botregistry_app` — the order is
right (reassign before drop). If any object were missed, `DROP ROLE` errors rather than
destroying — safe. Confirmed the inventory leaves nothing to miss (see table). No change
needed; recording that I checked it.

## Duplicate row
The plan file names row `qitem-20261130200530-a5481e5edd52a691` (line 3) for the same
work; the queue handed me `qitem-20261202121315-ee95e0faf0e78fbc`. Flagging so the two
don't diverge — the fix should be tracked on one, with the other pointed at it.

## Bottom line
The diagnosis is right and the ownership/privilege design is sound against the real
catalog. **M1 and M2 must be fixed before anyone runs this** — M1 makes step 2 fail,
M2 leaks the new password on a shared host. N1/N2/N3 improve honesty and safety but don't
block. This is a plan review only; I executed nothing and wrote nothing to the DB or
cluster.

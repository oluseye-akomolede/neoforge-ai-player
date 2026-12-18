# Code review — g2-glasses-status-endpoint phase 1 at 355d117

Row: qitem-20261218182711-c57caffd2774639e
Rev reviewed: 355d117 (parent 95e516f, the PASSed spec)
Verdict: PASS

## Scope of the rev (git diff 95e516f..355d117 --stat)

- `agent/dashboard/glasses.py` (new, 412 lines): second FastAPI app, GET
  `/api/glasses/status` only, no token; `build_payload` assembles the body from
  the pushed snapshot plus two bounded live reads (status per bot, players);
  `inventory_push` and `since_update` are the producer-side helpers the observe
  tick calls.
- `agent/agent.py` (+54): `BotRunner.__init__` seeds `_glasses_*` fields; `_observe`
  wraps `api.inventory` in try/except, calls `glasses.inventory_push` and
  `since_update`, and pushes `glasses_inventory` (inventory/ok/ts), `sees_blocks`
  and `since` into `push_bot_snapshot`. `run()` starts the glasses listener when
  `GLASSES_ENABLED`.
- `agent/config.py` (+4): `GLASSES_ENABLED` (default true), `GLASSES_PORT` (5001).
- `agent/test_glasses_status.py` (new, 546 lines, 23 tests).
- deploy: `agent-glasses-service.yaml` (new), container port on both deployments,
  kustomization entry.

No change to `openspec/specs/`, the dashboard app on 5000, or the DB schema.

## Test run at the rev (detached worktree /tmp/rev-355d117)

The machine has no pytest; the repo's own idiom for this module is unittest:

    (ulimit -v 4194304; nice -n 19 python3 -m unittest test_glasses_status)
    Ran 23 tests in 1.63s — OK

`unittest discover -p test_glasses_status.py` shows 24 names because it also tries
to import the `dashboard` package (no uvicorn installed here); that import error
is the environment, not the rev. The module run above is the 23-test pass.

## The tick seam driven for real

The 23 tests call `build_payload` with a seeded snapshot and a fake api; none
drives `_observe`. I drove the real `BotRunner._observe` (from this rev) with an
api fake whose `inventory` raises on the first tick and succeeds on the second,
then served the pushed snapshot through `glasses.build_payload`:

```
[B/glasses] inventory read failed: inventory unavailable
tick1 (fail, no last good): {'inventory': [], 'inventory_ok': False, 'inventory_ts': None}
tick2 (success): {'inventory': [{'item': 'minecraft:cobblestone', 'count': 5}], 'inventory_ok': True, 'inventory_ts': 1797618909.96}
endpoint inventory: [{'item': 'minecraft:cobblestone', 'count': 5}] ok True ts 1797618909.96 age_s 0.0
```

That is the round-4 spec shape: `[]` + ok false + ts null before any success; the
last good list kept on a later failed read; the endpoint serves the pushed triple
with no inventory call of its own (fake api call counts: 0 inventory calls from
the endpoint).

## Mutants (own, on the rev worktree; each restored by git checkout and md5-verified)

| # | Mutant | Result |
|---|--------|--------|
| M1 | `inventory_push` failure branch returns `[]` instead of `last_good` | 1 failed (killed) |
| M2 | `build_payload` sets per-bot `inventory_ok = True` unconditionally (`gi.get("inventory_ok") is not False` → `True`) | 3 failed (killed) |
| M3 | `age_s` = now − first read time only (drops the older-of rule) | 1 failed (killed) |
| M4 | `_observe`: on inventory read exception `inv_ok` stays `True` | 0 failed (SURVIVES the glasses suite) |

After each mutant the file was restored with `git checkout --` and md5 compared
with `git show 355d117:<path> | md5sum` (glasses.py a6cd4e14…, agent.py 2fd6cbe0…).
The rev tree is clean; a clean rerun was 23 OK.

## Findings against the spec (95e516f)

- Route surface: only `GET /api/glasses/status` on 5001, other paths 404, no
  token (200 without Authorization); the dashboard app on 5000 has no glasses
  route. Covered by `RouteSurfaceTest` / `NoTokenTest`.
- Body fields present and matching the spec's list: `status_line`, `server{up,
  players}`, `bots[]` with `name, task, state, since, pos, time_of_day,
  sees{blocks,mobs,players}, view_text, inventory, inventory_ok, inventory_ts`,
  `alerts: []`, `age_s`, `inventory_ok` aggregate.
- `inventory` is the carried list (`glasses_inventory.inventory`), stripped to
  `{item, count}`, merged, namespaced, sorted count desc then item asc; vault not
  counted; no inventory/blocks mod call from the endpoint (`test_endpoint_makes_
  no_inventory_or_blocks_reads`, `test_blocks_come_from_observe_without_a_
  blocks_call`).
- Live reads bounded to 0.8 s, cached 30 s, concurrent (`BoundedWallClockTest`,
  `CacheAndInventoryTest`); a failed read is not cached as a value and the next
  call reads again (`test_failure_not_cached_as_value`).
- `view_text` capped at 300 and identical twice; no `benchmark`, `actions`,
  `map_png_url`, `containers` on the payload (`ViewTextCappedTest`,
  `NoForbiddenFieldsTest`).
- `since` is null after restart and stamps only on instruction change
  (`SinceTest`).

## Non-blocking notes

1. **M4 survivor**: the observe-tick half of the triple (`_observe` sets
   `inv_ok = False` on a failed inventory read and feeds `inventory_push`) is not
   pinned by any test in this rev. The glasses suite only exercises
   `inventory_push` directly and seeds the snapshot by hand. The probe above
   confirms the code behaves; a unit test that runs `_observe` once with a raising
   `api.inventory` and asserts the pushed `glasses_inventory.inventory_ok is
   False` would stop a future regression. Not a gate for this rev: the spec
   scenarios are about the endpoint's reading of the pushed triple, and those
   are covered.
2. `agent-glasses-service.yaml` and the deploy edits are config only; no cluster
   was touched in this review.

## Verdict

PASS at 355d117. Phase 1 as specified by the 95e516f spec: the second listener on
5001, the pushed inventory/block/since triple from the observe tick, bounded
cached live reads for status/players, view_text cap, no forbidden fields.

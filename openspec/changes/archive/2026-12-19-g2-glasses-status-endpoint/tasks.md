# Tasks — G2 glasses status endpoint (phase 1)

Lead rulings 17:57Z (67bbc002): second listener 5001, bearer from env
no token, separate ClusterIP `aibot-glasses:5001`; state derived from
plan; since in-memory; blocks retained from observe; server.up from the status
call; push_server_snapshot NOT wired; benchmark dropped; no actions[].

## 1. Source facts (report to the lead before code)

- [x] 1.1 Dashboard auth today: none. Routes: 2 WS + ~48 REST + SPA catch-all
      (`agent/dashboard/server.py:695`); mutating ones listed (command,
      directive, vault store/withdraw, memories import, reset).
- [x] 1.2 Exposure: `deploy/agent-service.yaml` = ClusterIP 5000, no Ingress;
      live `kubectl get svc` confirms ClusterIP 10.107.19.170.
- [x] 1.3 Field provenance table (proposal.md), incl. fields with no source.
- [x] 1.4 Reported the ClusterIP consequence; lead ruled a second listener.

## 2. Missing sources

- [x] 2.1 `state` = busy if a plan is active else idle, derived from existing
      `_plan_steps` / `_plan_instruction` at the snapshot push
      (`agent/agent.py:5128`). No new runner bookkeeping.
- [x] 2.2 `since` = in-memory timestamp set when `plan.instruction` changes;
      null after restart, as spec'd.
- [x] 2.3 `sees.blocks`: retain the block list `_observe` already fetches
      (top few by count); no new mod call.
- [x] 2.4 `server.up` = did the status call in this cache window succeed;
      `server.players` from `api.players()`. Do NOT wire
      `push_server_snapshot`.
- [x] 2.5 `benchmark` dropped; no `actions[]`.
- [x] 2.6 `inventory`: carried stock only, read from the value `_observe`
      already pushes into the dashboard snapshot each tick (the snapshot's
      `inventory` field = `api.inventory(bot)`, NOT `effective_inventory`
      which merges vault). The endpoint adds NO mod call for inventory; it
      strips the snapshot rows to `{item, count}` (namespaced id), merges
      stacks of the same item, sorts by count descending then item ascending.
      Owner of the last-good list and the clock is the **observe tick**: the
      tick keeps its last good stripped list and pushes, in one snapshot,
      `inventory` (that list; `[]` before the first success),
      `inventory_ok` (whether this tick's read succeeded) and `inventory_ts`
      (epoch seconds of the last successful read, null before one). On a
      failed tick read the last good list is pushed with `inventory_ok` false,
      never `[]`. The endpoint serves the pushed values as they are and adds
      top-level `age_s` = this call's `time.time()` minus the last successful
      read time (oldest `inventory_ts` across bots for inventory, server read
      time for glance; null before any success) and top-level `inventory_ok`.
      No inventory TTL in the endpoint: its 30 s TTL is for its own live
      reads (status, players) only. Required in phase 1 next to glance and
      `view_text`; `containers[]`, `map_png_url`, `actions[]` stay out of
      phase 1.

## 3. The glasses listener

- [x] 3.1 Second FastAPI app on port 5001, same process, serving only
      `GET /api/glasses/status`; every other path 404. No route added to the
      5000 app.
- [x] 3.2 Serve the last cached per-bot snapshot and never block on a
      refresh: bounded 0.8 s per mod call, run concurrently or off-request;
      on timeout answer < 1 s with the stale snapshot, `server.up=false`, and
      `age_s` (the data's age) in the payload.
- [x] 3.3 `view_text` builder: answer first, deterministic 300-char cap.
- [x] 3.4 30 s per-bot TTL cache for live reads; failures not cached as values.
- [x] 3.5 No secrets/hostnames in the payload.
- [x] 3.6 Manifest edits (write only, apply is the lead's): ClusterIP Service
      `aibot-glasses:5001`. No token, no secret in phase 1.

## 4. Tests

- [x] 4.1 Dashboard path on 5001 -> 404; glasses path absent from 5000.
- [x] 4.2 No `Authorization` header -> 200 with the body (no token in
      phase 1).
- [x] 4.3 Hanging mod -> 200 in < 1 s with stale data, `up=false`, and
      `age_s` a number; cold cache with a slow mod also < 1 s. Wall-clock
      assertion.
- [x] 4.4 300-char cap: exactly <= 300, identical across two calls; answer
      preserved whole.
- [x] 4.5 `state` busy/idle derived from plan; no new runner field.
- [x] 4.6 `since` null after restart.
- [x] 4.7 Empty bot list -> 200, `bots: []`.
- [x] 4.8 Mod unreachable -> 200, `server.up == false` (no 500).
- [x] 4.9 Cache: the only reads the endpoint itself makes are the mod
      status/players calls; inventory is the pushed snapshot value (assert
      `api.inventory` / `api.effective_inventory` call count does not rise —
      the call-count guard lives in the spec scenario "Inventory adds no new
      mod call" and is asserted here). Two calls inside TTL -> one status
      read; after TTL -> re-read; failure not cached as a value. Observe-tick
      push (owner A): a successful tick pushes the stripped list,
      `inventory_ok` true and `inventory_ts`; a failed tick pushes the last
      good list with `inventory_ok` false (never `[]`), the endpoint serves
      it with `inventory_ok` false and `age_s` > TTL once the last success is
      older than the TTL; before any success `[]`, `inventory_ok` false,
      `age_s` null.
- [x] 4.10 `sees.blocks` serve retained observe data; no blocks request issued
      (assert the api module's block call count does not rise).
- [x] 4.11 No `benchmark`, no `actions` in the body.
- [x] 4.12 Mutant checks for 4.1/4.2/4.3/4.4/4.8/4.9/4.10, each shown to redden.

## 5. Hand-off

- [x] 5.1 Reviewer PASS on the diff against this delta (review row to the lead).
- [x] 5.2 Tell the lead the build is ready; they build and deploy. No pods,
      no deploys, no image builds by me. (Lead deployed 355d117 on TEST at
      18:42Z; prod held until the payload bound, section 6.)

## 6. Bound the payload (lead row qitem-g2-payload-bound-1812a)

Test measured 265,853 bytes for 5 bots (355d117 on test) because `sees.mobs`
was the unbounded per-entity list. Spec first, then code.

- [x] 6.1 Spec: `sees.mobs` grouped by type with a count (`[{type,count}]`,
      sorted count desc then type asc, top 5); `sees.blocks` top 5;
      `sees.players` / `server.players` top 5 names sorted; `inventory` top
      16 items; `task` capped 200 chars; new requirement "Response Size Is
      Bounded" with scenario: 5-bot crowded snapshot <= 16,384 bytes.
- [x] 6.2 Code: implement the caps in `agent/dashboard/glasses.py`
      (`_mobs` grouping, players cap, inventory cap, task cap) — no new mod
      call, no change to the 0.8 s bound or cache.
- [x] 6.3 Test: crowded snapshot (50+ mobs of one type, 200 blocks, 40
      players, 40 items, 1000-char task) for 5 bots -> compact JSON body <=
      16,384 bytes and every cap asserted.
- [x] 6.4 Mutants: mobs ungrouped / cap raised / task uncapped each redden
      the bound test, then restored.
- [x] 6.5 Reviewer PASS on spec, then code; send lead the reviewed sha on
      row qitem-g2-payload-bound-1812a. Spec PASS at cee42a2
      (REVIEW-spec-cee42a2.md); code PASS at 976060a
      (REVIEW-code-976060a.md: M6 players-sort mutant killed by the unsorted
      PlayersSortThenCapTest added at 976060a; suite 28 OK).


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

- [ ] 2.1 `state` = busy if a plan is active else idle, derived from existing
      `_plan_steps` / `_plan_instruction` at the snapshot push
      (`agent/agent.py:5128`). No new runner bookkeeping.
- [ ] 2.2 `since` = in-memory timestamp set when `plan.instruction` changes;
      null after restart, as spec'd.
- [ ] 2.3 `sees.blocks`: retain the block list `_observe` already fetches
      (top few by count); no new mod call.
- [ ] 2.4 `server.up` = did the status call in this cache window succeed;
      `server.players` from `api.players()`. Do NOT wire
      `push_server_snapshot`.
- [ ] 2.5 `benchmark` dropped; no `actions[]`.
- [ ] 2.6 `inventory`: per bot, the live inventory read the agent already uses
      (`effective_inventory`), sorted by count descending then item ascending,
      cached under the 30 s TTL; a failed read keeps the last good list, never
      an empty placeholder. Required in phase 1 next to glance and `view_text`;
      `containers[]`, `map_png_url`, `actions[]` stay out of phase 1.

## 3. The glasses listener

- [ ] 3.1 Second FastAPI app on port 5001, same process, serving only
      `GET /api/glasses/status`; every other path 404. No route added to the
      5000 app.
- [ ] 3.2 Serve the last cached per-bot snapshot and never block on a
      refresh: bounded 0.8 s per mod call, run concurrently or off-request;
      on timeout answer < 1 s with the stale snapshot, `server.up=false`, and
      the data's age in the payload.
- [ ] 3.3 `view_text` builder: answer first, deterministic 300-char cap.
- [ ] 3.4 30 s per-bot TTL cache for live reads; failures not cached as values.
- [ ] 3.5 No secrets/hostnames in the payload.
- [ ] 3.6 Manifest edits (write only, apply is the lead's): ClusterIP Service
      `aibot-glasses:5001`. No token, no secret in phase 1.

## 4. Tests

- [ ] 4.1 Dashboard path on 5001 -> 404; glasses path absent from 5000.
- [ ] 4.2 No `Authorization` header -> 200 with the body (no token in
      phase 1).
- [ ] 4.3 Hanging mod -> 200 in < 1 s with stale data, `up=false`, and an
      age; cold cache with a slow mod also < 1 s. Wall-clock assertion.
- [ ] 4.4 300-char cap: exactly <= 300, identical across two calls; answer
      preserved whole.
- [ ] 4.5 `state` busy/idle derived from plan; no new runner field.
- [ ] 4.6 `since` null after restart.
- [ ] 4.7 Empty bot list -> 200, `bots: []`.
- [ ] 4.8 Mod unreachable -> 200, `server.up == false` (no 500).
- [ ] 4.9 Cache: two calls inside TTL -> one read; after TTL -> re-read;
      failure not cached as a value.
- [ ] 4.10 `sees.blocks` serve retained observe data; no blocks request issued
      (assert the api module's block call count does not rise).
- [ ] 4.11 No `benchmark`, no `actions` in the body.
- [ ] 4.12 Mutant checks for 4.1/4.2/4.3/4.4/4.8/4.9/4.10, each shown to redden.

## 5. Hand-off

- [ ] 5.1 Reviewer PASS on the diff against this delta (review row to the lead).
- [ ] 5.2 Tell the lead the build is ready; they build and deploy. No pods,
      no deploys, no image builds by me.

# Tasks — G2 glasses status endpoint (phase 1)

## 1. Source facts (report to the lead before code)

- [x] 1.1 Dashboard auth today: none. Routes: 2 WS + ~48 REST + SPA catch-all
      (`agent/dashboard/server.py:695`); list the mutating ones.
- [x] 1.2 Exposure: `deploy/agent-service.yaml` = ClusterIP 5000, no Ingress;
      live `kubectl get svc` confirms ClusterIP 10.107.19.170.
- [x] 1.3 Field provenance table (proposal.md), incl. the fields that cannot
      be filled: `state`, `since`, `sees.blocks`, `benchmark`.
- [x] 1.4 Report the ClusterIP consequence: the glasses path reaches every
      route on port 5000. Lead decision needed before the bridge is wired.

## 2. Snapshot gaps the endpoint needs

- [ ] 2.1 Push `state` and `since` (task/state start time) with each bot
      snapshot (`agent/agent.py:5128`), driven by the runner's own view, not
      re-derived in the dashboard.
- [ ] 2.2 Decide block reads: live + 30 s cache (recommended) or pushed. Write
      the choice in the proposal.
- [ ] 2.3 `server.up` / `server.players` from `api.health()` / `api.players()`
      (never-populated `shared_state.server` stays untouched or is removed;
      say which).

## 3. The route

- [ ] 3.1 `GET /api/glasses/status` in `agent/dashboard/server.py`, fields as
      specified; GET only.
- [ ] 3.2 `view_text` builder: answer first, deterministic 300-char cap.
- [ ] 3.3 30 s per-bot TTL cache for live reads; failures not cached as values.
- [ ] 3.4 `benchmark` from config/env; `configured: false` when unset.
- [ ] 3.5 No secrets/hostnames in the payload.

## 4. Tests

- [ ] 4.1 300-char cap: exactly <= 300, identical across two calls.
- [ ] 4.2 Answer preserved when truncating.
- [ ] 4.3 Empty bot list -> 200, `bots: []`.
- [ ] 4.4 Mod unreachable -> 200, `server.up == false` (no 500).
- [ ] 4.5 Cache: two calls inside TTL -> one read; after TTL -> re-read;
      a failed read is not cached as a value.
- [ ] 4.6 Benchmark unconfigured -> `configured: false`.
- [ ] 4.7 Existing routes unchanged; POST to the new route is 405.
- [ ] 4.8 Mutant checks for 4.1/4.4/4.5 (each reddens when its guard is
      removed).

## 5. Hand-off

- [ ] 5.1 Reviewer PASS on the diff against this delta.
- [ ] 5.2 Tell the lead the build is ready; they build and deploy. No pods,
      no deploys, no image builds by me.

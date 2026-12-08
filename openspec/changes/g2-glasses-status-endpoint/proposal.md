# G2 glasses status endpoint — phase 1

## Why

The owner wears G2 smart glasses and wants the fleet at a glance: a glance
screen (server up, players online, each bot's current task) and a per-bot
screen (what the bot sees nearby, and its inventory). The glasses' bridge can
read exactly one thing from us: a read-only JSON endpoint.

Today there is a dashboard, but it is a browser UI: a React single-page app
served by FastAPI, with WebSocket push, and dozens of REST routes — many of
them mutating (vault store/withdraw, command, directive, memories import,
reset). None of that shape is usable from a small display bridge, and handing
the bridge the dashboard's route surface would hand it write access.

Phase 1 is the smallest thing that answers the owner's question: one
read-only route carrying glance, view and inventory data, added to the
dashboard server that already exists. They approved design v2 (via
glasses-lead, `qitem-20261208175424-deafa9b9107f0d96`).

Phase 2 (chest read-back, known-chests memory, map PNG) is a separate row.

## What changed

| | today | after |
|---|---|---|
| glasses have any endpoint | none | `GET /api/glasses/status` |
| glasses can write | n/a | nothing — one route, read-only |
| per-bot view text | none assembled | `view_text`, <= 300 chars, answer first |
| inventory cost | `/api/bots/{name}/holdings` reads the vault and the mod per request | live read cached 30 s |

## Source facts (read before writing this, at 7a85070 + 3b32605)

**a. Auth and exposure.**

- The dashboard has **no auth of any kind**: no middleware, no `Depends`, no
  `HTTPBearer`, no `Authorization` header check anywhere in
  `agent/dashboard/server.py` (grep for all of them returns nothing).
- Routes: 2 WebSocket (`/ws`, `/ws/events`), ~48 REST routes plus a catch-all
  SPA route `/ {full_path:path}` (`agent/dashboard/server.py:695`). The
  mutating ones include `POST /api/command` (:314), `POST /api/directive`
  (:349), `POST /api/bots/{name}/vault/store` (:152), `POST
  /api/bots/{name}/memories/import` (:285), `POST /api/reset` (:419).
- Binds `0.0.0.0` (`agent/dashboard/server.py:711`).
- Exposed by `deploy/agent-service.yaml`: a **ClusterIP** Service,
  `aibot-agent:5000 -> 5000`. No Ingress, no LoadBalancer, no NodePort in the
  repo. Live check: `kubectl -n minecraft-test get svc aibot-agent` reports
  `ClusterIP 10.107.19.170`.
- **Consequence for the glasses.** ClusterIP means the bridge has to reach it
  from inside the cluster (a pod, or a port-forward). Whatever path the bridge
  uses to reach port 5000 reaches *every* route on it, not only the new one.
  "The glasses get only the new route" can be made true when the bridge is
  given only that path; it cannot be made true by this route, which is a
  sibling of the POST routes on the same listener. Narrowing what is reachable
  per client needs a separate listener or an ingress rule — out of phase 1
  scope, and a decision for the lead before the bridge is wired.

**b. Field provenance.** Fields come from two places: `shared_state.snapshot()`
(`agent/dashboard/state.py:56`), which holds `{version, bots, server}`, and the
`api` module (`agent/api.py`), which the dashboard imports. The bot snapshot is
pushed from `agent/agent.py:5128`.

| field | source | status |
|---|---|---|
| `bots[].name` | snapshot key / `name` | have |
| `bots[].state` | `agent.py` runner idle/busy, not in the snapshot | **fill**: add `state`+`since` to the snapshot push, or read `api.actions(name)` |
| `bots[].task` | `snapshot.plan.instruction` | have (may be empty when no plan) |
| `bots[].since` | not tracked | **fill** on the producer side (when the task/state began) |
| `bots[].pos` | `snapshot.status.position` (`{x,y,z}`) + `status.dimension` | have |
| `bots[].time_of_day` | `snapshot.status.day_time`, `is_night` | have (`is_night` boolean; the note's `time_of_day` can be that) |
| `bots[].sees.blocks` | `snapshot.entities`? no — `blocks` is fetched in `_observe` but **not** pushed | **fill**: add the block list to the push, or read live |
| `bots[].sees.mobs` | `snapshot.entities` | have (filter to mobs) |
| `bots[].sees.players` | `/api/players` -> `api.players()` | have (live) |
| `bots[].view_text` | nothing exists (`view_text` grep: no hits) | **new**: assemble from the same snapshot, deterministic truncation at 300 |
| `bots[].inventory` | `snapshot.inventory` | have (pushed every observe tick, so no extra mod call) |
| `server{up,players[]}` | `snapshot.server` is **never populated** — `push_server_snapshot` has no callers outside its definition | **fill**: `up` from `api.health()`, `players` from `api.players()` (both live, cheap, cached) |
| `benchmark{score,total,date}` | **nothing in the tree**: no `benchmark` in `agent/`, none in `agent/dashboard/` | **cannot fill from agent data**. Options: a config file read at startup, an env var set by whoever runs evals, or drop the field. Recommend config with an explicit "not configured" value.\* |
| `alerts[]` | no alert source in phase 1 | empty, and the response says `"alerts": []` |
| `status_line` | new | build from `server.up`, player count, bot count |

\* Note: the eval suite writes `TABLE.txt`/`table.json` per pass, but those sit
in a scratch directory on the eval host, not on the agent's volume. The score
the glasses show should not be scraped from a `/tmp` path.

The design note's field `bots[].sees.blocks` is the one place the snapshot is
thin: `_observe` fetches blocks for the observation prompt and then drops them.
Either push them (payload grows by the block list each tick) or read them on
request with the same 30 s cache as inventory. The second keeps the push lean.

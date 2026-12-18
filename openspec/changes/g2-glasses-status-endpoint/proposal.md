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
| glasses have any endpoint | none | `GET /api/glasses/status` on its own listener |
| glasses can write | n/a | nothing — GET only, one path, no token |
| glasses reach dashboard routes | every route, via port 5000 | none — 5001 answers 404 for them |
| per-bot view text | none assembled | `view_text`, <= 300 chars, answer first |
| inventory cost | `/api/bots/{name}/holdings` reads the vault and the mod per request | carried stock taken from the snapshot the observe tick already pushes; no endpoint read |
| response time under a slow mod | unbounded | always < 1 s, serving stale data with its age |

Lead rulings at 17:57Z (row 67bbc002), amended 18:07Z (row ee9f8004, tested on
the platform): the route goes on a **second listener, port 5001**, in the same
process, fronted by its own ClusterIP Service `aibot-glasses:5001`. Port 5000
is not opened to the bridge and gains no route. The listener separation is what
keeps the POST routes away from the bridge. **No token**: the bridge reads the
ClusterIP directly, the feed is non-secret by spec and NetworkPolicy is not
relied on, so a bearer token was ruled not worth it in phase 1. Every response
is **under 1 s**: the handler serves the last cached snapshot and never blocks
on a refresh (0.8 s bound per mod call, concurrent or off-path), returning
stale data with its age when the mod hangs. The bridge itself times out at 3 s
and caches 30 s. `benchmark` is dropped — there is no source, and an eval's
`/tmp` table must never be scraped. `actions[]` is out of phase 1; actions go
through the lead.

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
  uses to reach port 5000 reaches *every* route on it, not only the new one;
  the earlier draft's note that "giving the bridge only the new path" is a
  wiring choice was rejected for that reason. Ruling: separate listener.
  Glasses reach port 5001, whose only route is `GET /api/glasses/status`;
  port 5000 keeps every route it has and the glasses have no path to it.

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
| `bots[].inventory` | `snapshot.inventory` + `snapshot.inventory_ok` + `snapshot.inventory_ts` (pushed every observe tick; the tick carries the last good list on a failed read, so no extra mod call) | have (fill the tick's push with the ok flag and time) |
| `server{up,players[]}` | `snapshot.server` is **never populated** — `push_server_snapshot` has no callers outside its definition | **fill**: `up` from `api.health()`, `players` from `api.players()` (both live, cheap, cached) |
| `benchmark{score,total,date}` | **nothing in the tree**: no `benchmark` in `agent/`, none in `agent/dashboard/` | **cannot fill from agent data**. Options: a config file read at startup, an env var set by whoever runs evals, or drop the field. Recommend config with an explicit "not configured" value.\* |
| `alerts[]` | no alert source in phase 1 | empty, and the response says `"alerts": []` |
| `age_s` | new: seconds since the last successful live read (top level) | **new**, filled by the endpoint's cache (null before any success) |
| `status_line` | new | build from `server.up`, player count, bot count |

\* Ruling: `benchmark` is **dropped from phase 1**. The eval suite's
`TABLE.txt`/`table.json` sit in a scratch directory on the eval host, not on
the agent's volume, and must never be scraped.

`bots[].sees.blocks`: `_observe` fetches blocks for the observation prompt
(capped at 20 for the prompt) and then drops them. Ruling: retain what is
already fetched, top few by count, and serve that — no new mod call, and no
new observe tick from the endpoint.

`bots[].state` / `bots[].since`: `state` is derived at the push point from the
existing plan (`_plan_steps` / `_plan_instruction`, `agent/agent.py:531`), with
no new runner bookkeeping: busy when a plan is active, else idle. `since` is an
in-memory timestamp set when `plan.instruction` changes; null after a restart
is spec'd and acceptable.

`server.up` / `server.players`: `shared_state.server` stays unwired
(`push_server_snapshot` still has no callers). `up` is whether the status call
in the current cache window succeeded; `players` comes from `api.players()`.

## Behaviour changes

- `sees.mobs` is grouped by entity type with a count (`[{type, count}]`, at
  most 5 entries); the previous per-entity `{type, name}` rows are replaced
  and the per-entity mob name is dropped for the screen, so the payload stays
  bounded before it reaches prod.

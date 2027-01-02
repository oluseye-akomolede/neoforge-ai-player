# Glasses voice command

## Why

The owner's glasses already show what the bots are doing. The next thing they
should do is **let the owner tell a bot what to do by voice**, from the phone
on the tailnet, without opening the dashboard. Today the glasses device on
port 5001 serves only a read (`GET /api/glasses/status`) and returns 404 for
everything else; the only way to send a bot an instruction is the dashboard's
`POST /api/command` on port 5000, which is not exposed through the glasses
device.

At the same time the status screen is too thin to tell the owner whether
their command landed: a busy bot shows `task` and `state: busy`, but not
which step it is on, how far through the plan it is, or the last few plan
events. The owner asked for that detail on the glasses screen.

## What changes

One authenticated route on the **existing glasses listener** (port 5001):

```
POST /api/glasses/command
Authorization: Bearer <GLASSES_COMMAND_KEY>
{"bot": "alice", "text": "Mine eight oak logs"}
```

- The handler is on the glasses app (`agent/dashboard/glasses.py`), not on
  the dashboard app. It is the only route on that listener that requires a
  key; `GET /api/glasses/status` stays tokenless.
- Auth: a bearer key from environment variable `GLASSES_COMMAND_KEY`, sourced
  from Kubernetes Secret **`aibot-glasses-command`**, key
  `GLASSES_COMMAND_KEY`, in the agent's namespace (`minecraft-test` for test,
  `minecraft` for prod). The agent Deployment (`deploy/agent-deployment.yaml`,
  container `agent`) gets one env entry:

  ```yaml
  - name: GLASSES_COMMAND_KEY
    valueFrom:
      secretKeyRef:
        name: aibot-glasses-command
        key: GLASSES_COMMAND_KEY
        optional: true
  ```

  `optional: true` keeps pods starting when the Secret is not created yet
  (prod), but the route then fails closed: an unset/empty key answers **503
  `not_configured`**, never 401, so a misconfigured prod does not look like a
  wrong password. The Secret itself is created out of band by the lead; its
  value never appears in git, logs, events, responses or queue messages.
- The text is trimmed, 1..300 characters after trim. `bot` must name a bot in
  the shared snapshot. Bad input is 400 with a short reason that does not echo
  the key or the whole command text.
- The command is routed through the **same planner pipeline the dashboard
  command uses**: `system_chat(bot, "[glasses] <text>", "gold")` then
  `inject_chat(bot, "glasses", text)`; sender `glasses` is a non-bot sender
  and is handled exactly like `dashboard`. A `command_sent` event with
  `source: "glasses"` goes on the shared-state event ring.
- The handler is bounded (`COMMAND_BOUND_S = 3.0` s, below the glasses
  client's 5 s timeout): agent not connected, send raising, or bound exceeded
  answers 503 `agent_unavailable`; the command may still land after a
  timeout (the response says "send unconfirmed"). It never raises into the
  web server.
- The tailnet Service `aibot-glasses` / `aibot-glasses-test` fronts port 5001
  only and therefore already carries the command route (the tailnet is the
  trust boundary the owner uses for the feed; the key is the command's own
  auth). The "Glasses Feed On The Tailnet" requirement is updated from "only
  GET /api/glasses/status" to the two named routes.

Plan detail on the status feed:

- `GET /api/glasses/status` gains an optional per-bot `plan` object, present
  **only when there is a plan to report** (bot is `busy`, or its latest plan
  event — terminal or not — is younger than `PLAN_ACTIVE_S = 900` s):
  `{step, done, total, events}` with `events` = at most 3 recent plan events
  (newest first), each `{type, text, ts}`, `type` in
  `started | step_done | failed | finished`. Idle bots without a plan have no
  `plan` key and their entry is byte-identical to today's.
- Every text in the block is capped at 300 characters (glasses screen width).
- Events come from the existing `shared_state` event ring (bot-tagged) — no
  new mod call, no new runner bookkeeping.

### Why enrich `GET /api/glasses/status` rather than add a sibling GET

The glasses app polls the status feed already; a second GET would double the
poll surface, add a second TTL cache and a second payload bound to the same
facts, and split one screen's data across two requests. The plan block is
additive and absent for idle bots, so the existing contract is unchanged.
A sibling route would only make sense if the plan were large; it is three
short events and a 300-char step.

## Decisions worth naming

- **Size bound raised from 16,384 to 24,576 bytes for 5 bots.** The crowded
  5-bot worst case measured 9,151 B before the plan block (7,233 B headroom).
  With three 300-char, JSON-escaped event texts plus a 300-char step per bot
  the worst case is about `9,151 + 5 × (300 + 3 × ~360)` ≈ 14,800 B; 24,576
  gives margin for the newest-first event texts and keeps the bound a real
  cap. A test asserts the crowded snapshot with max-length plan texts stays
  under the new bound (task: new crowded-with-plan test in
  `test_glasses_plan_detail.py`).
- **`sees.mobs` was already grouped `{type, count}`** in code (the live
  spec text still described per-entity rows). This delta's "Response Size Is
  Bounded" describes the grouped shape the code emits; no behaviour change.
- 401 vs 503 ordering: missing key config → 503 before auth; wrong key → 401
  before body.
- The key is read from the environment at request time (no restart test
  seam), and compared in constant time.

## Files

- `agent/dashboard/glasses.py` — `POST /api/glasses/command` handler, auth,
  bounded send, `plan` block in `build_payload`.
- `agent/dashboard/state.py` — read-only event-ring helper for a bot (if
  absent).
- `deploy/agent-deployment.yaml` — `GLASSES_COMMAND_KEY` env from
  `aibot-glasses-command`.
- `agent/test_glasses_command.py` — new suite (route surface, auth order,
  status codes, samples, bound, never-raises).
- `agent/test_glasses_plan_detail.py` — plan block tests, crowded-with-plan
  size test (the existing `test_glasses_status.py` stays unchanged).
- `openspec/changes/glasses-voice-command/` — this proposal, `tasks.md`,
  `design.md`, the dashboard spec delta, and `samples/`.

## Out of scope

- Any voice-to-text on the glasses themselves (the glasses app sends the
  text; the agent only receives it).
- A command history screen, ack/result readback beyond the plan block, auth
  on the status feed, TLS on the tailnet channel (the tailnet is the boundary
  the owner accepted for the dashboard), editing the dashboard's
  `POST /api/command`.
- A new mod endpoint: the route goes through the existing chat injection.

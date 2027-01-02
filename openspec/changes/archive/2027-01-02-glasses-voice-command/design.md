# Design notes — glasses voice command

This file records the choices behind the spec delta. Where it and
`specs/dashboard/spec.md` differ, the spec wins.

## Command route shape

FastAPI app in `agent/dashboard/glasses.py` grows one more named route next to
`GET /api/glasses/status`; the catch-all stays 404.

- Handler is `async def glasses_command(request: Request)`: it reads the raw
  body with `await request.body()`, and the only FastAPI objects it touches are
  the request headers and body, so a unit test can call it with a minimal fake
  request. The `Request` annotation is load-bearing: FastAPI resolves it in the
  handler's module globals, and a missing or unresolved `Request` becomes a
  required query parameter, so every POST answers 422. `create_app()` therefore
  re-resolves the module-level `Request` from the fastapi that is loaded, and
  `agent/test_glasses_command_asgi.py` drives the routes through a real ASGI
  client (TestClient) so a missing annotation cannot pass again.
  Run it with the agent's real-stack venv:
  `python -m unittest test_glasses_command_asgi`.
- `COMMAND_BOUND_S = 3.0` (below the client's 5 s timeout).
- Send path runs in a worker thread with a bounded join, the same pattern as
  the live reads: `threading.Thread(...).start()` then `join(remaining)`.
  A timed-out thread is daemon and is left to finish; the response says
  "send unconfirmed".
- `system_chat` → `inject_chat` in that order, both inside the bounded
  wrapper. If `system_chat` raises, no `inject_chat` is attempted.
- Key: `os.environ.get("GLASSES_COMMAND_KEY") or ""`. Unset or empty →
  503 `not_configured` (checked first). Otherwise `hmac.compare_digest` on
  the `Authorization: Bearer <token>` bytes; malformed header → 401.
- Constant-time compare: `hmac.compare_digest(presented.encode(), key.encode())`.
- The response never includes the key; the 400 error string is one of a
  fixed set ("body must be a JSON object", "bot required", "unknown bot",
  "text required", "text too long (max 300)") and never contains the text.

### 400 reasons (fixed set)

| condition | error |
|---|---|
| body not JSON / not an object | `body must be a JSON object` |
| `bot` missing / not a string / empty | `bot required` |
| `bot` not in snapshot bots | `unknown bot '<name>'` (sample: `unknown bot 'nobody'`) |
| `text` missing / not a string / empty after trim | `text required` |
| trimmed `text` longer than 300 chars | `text too long (max 300)` |

## Secret / deployment

- Secret name `aibot-glasses-command`, namespace per agent Deployment
  (`minecraft-test`, `minecraft`), key `GLASSES_COMMAND_KEY`.
- Env on container `agent`: `valueFrom.secretKeyRef` with `optional: true`;
  unset → 503 `not_configured` (fail closed, not a 401 loop).
- The lead creates the Secret (value never in git/scripts/this repo).

## Plan block

- `PLAN_ACTIVE_S = 900` (15 min): any recent plan event keeps the block
  visible for 900 s after it, terminal (`finished`/`failed`) or not — a
  finished plan lingers briefly and is gone at age 901 s.
- Presence rule: `state == "busy"` OR the bot's latest plan event (terminal
  or not) is younger than `PLAN_ACTIVE_S`. Otherwise no `plan` key.
- Event ring: `shared_state.events_since(0)` returns the ring (last 200
  events, each with `type`, `ts`; bot-tagged events also carry `bot`, so
  read it with `.get("bot")`). Reading it does not need a new state API, but
  a small helper `recent_events(bot, after_ts)` in `state.py` keeps the
  filter in one place.
- Event mapping (agent event → glasses `type`/`text`) is the table in the
  spec ("Plan Detail On The Glasses Status Body").
- `plan.step`/`done`/`total`:
  - classic plan (`plan.step_idx` and `plan.steps`): step = `steps[step_idx]`
    when in range else `""`; done = `step_idx`; total = `len(steps)`.
  - L3 plan (snapshot instruction set and `l3_plan_created` in events): total
    = number of subtasks in the latest `l3_plan_created`; step = description
    of the subtask most recently started by `l3_subtask_start` (id → text);
    done = count of `l3_subtask_done` with `ok` true since the latest
    `l3_plan_created`.
- Truncation: cut on a word boundary at ≤300 chars, append `…` (the ellipsis
  included in the 300). Deterministic.
- Order: newest first by event `ts`, ties broken by ring insertion order
  (later insertion first); at most 3 entries.

## Size bound

- Crowded 5-bot worst case measured 9,151 B before the plan block.
- Added worst case: per bot `step` (≤300 chars) + up to 3 event `text`s
  (≤300 each); JSON-escaped worst case ×~1.2 → ≤ 5 × 300 + 5 × 3 × 360 ≈
  6,900 B; total ≈ 16,100 B. Raised cap 24,576 leaves ~8.5 KB margin.
- New crowded snapshot test seeds max-length plan texts (all `"` or `\`
  characters so escaping is worst-case) and asserts ≤ 24,576 bytes.

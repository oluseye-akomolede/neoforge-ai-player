# Review: glasses-voice-command code at da9f689

- **Reviewed rev:** `da9f689` (range `2da3c7f..da9f689`, 1 commit, 5 files, +338/−22)
- **Spec:** PASS at `2da3c7f` (`REVIEW-spec-2da3c7f.md`, commit `edc4fdb`)
- **Verdict:** **CHANGES NEEDED** (1 blocker, test harness only)

## Blockers

**B1 — the builder's documented combined test run fails (28 red) because the two
glasses test modules install conflicting `fastapi` stubs.**

The handoff and the queue row both say to run:

```
cd agent && (ulimit -v 4194304; nice -n 19 python3 -m unittest test_glasses_command test_glasses_plan_detail test_glasses_status)
```

At `da9f689` that command returns rc 1: `Ran 78 tests ... FAILED (failures=1, errors=27)`.
All 28 reds are in `test_glasses_command.py`, starting with
`AttributeError: 'function' object has no attribute 'get'` at `test_glasses_command.py:181`
(`fn = app.post_routes.get("/api/glasses/command")`).

Cause (pinned by running the pair in both orders):

1. `test_glasses_command.py` is imported first; its `_install_stubs()` (`:99-117`) sets
   `sys.modules["fastapi"]` to its own `_FakeApp` (`:43`, which has `post_routes` at
   `:48` and `:59`).
2. `test_glasses_plan_detail.py:26` does `import test_glasses_status as _st`, which runs
   `test_glasses_status.py:_install_stubs()` (`:95-123`) and **replaces**
   `sys.modules["fastapi"]` with the status suite's `_FakeApp` (`:34`), which has no
   `post_routes` dict. Its `__getattr__` (`:59`) returns a decorator function for any
   unknown attribute.
3. Each command test's `setUp` calls `glasses.create_app()`, which does
   `from fastapi import FastAPI` lazily at `glasses.py:552`. That now binds the **status**
   stub. `@app.post("/api/glasses/command")` lands in `routes` only, and
   `app.post_routes` resolves through `__getattr__` to a function; `.get(...)` then raises.

Order dependence reproduced at `da9f689`:

- `python3 -m unittest test_glasses_command test_glasses_status` → 60 tests, `FAILED (failures=1, errors=27)`
- `python3 -m unittest test_glasses_status test_glasses_command` → 60 tests, `OK`
- `python3 -m unittest test_glasses_command test_glasses_plan_detail test_glasses_status` → 78 tests, `FAILED (failures=1, errors=27)`
- `python3 -m unittest discover -s . -p "test_glasses_*.py"` → `FAILED (failures=1, errors=28)` (the extra is the `dashboard` package picked up by discover as a loader-failure; the 28 command reds are the same)

The individual runs the handoff quotes are real — green when run one module at a time:

- `test_glasses_command` alone: Ran 32, OK (rc 0)
- `test_glasses_plan_detail` alone: Ran 18, OK (rc 0)
- `test_glasses_status` alone: Ran 28, OK (rc 0)

So the code is fine and the tests pass in isolation, but the command the row itself
documents (and any `unittest discover`) goes red. The fix is test-only: make the two
`_FakeApp` stubs compatible — e.g. share one stub module instead of installing two, or
have each `_install_stubs()` keep the existing `sys.modules["fastapi"]` if it is already a
glasses stub and make `test_glasses_status._FakeApp.post()` also record into
`self.post_routes`, or have `test_glasses_command` build its own app against its own stub
regardless of what the status test left in `sys.modules`. Then re-run the combined
command from the row and report its result.

The stub collision itself was introduced by `test_glasses_command.py` (new in the spec
commit `671914f`; the status stub predates it, `git log` shows it from `355d117`). This
commit ticked `tasks.md` 2.7 ("`agent/test_glasses_command.py` green; `test_glasses_status.py`
unchanged") and reported each suite separately, so the combined failure was not seen.

## Verified sound at da9f689

Production code matches the spec at `2da3c7f` on every point the row asks about:

- **Auth order (`glasses.py:598-615`).** Unset or empty `GLASSES_COMMAND_KEY` → 503
  `not_configured` before any header/body read (never 401). `Authorization: Bearer` read
  before `await request.body()`; token compared with `hmac.compare_digest(token.encode("utf-8"),
  key.encode("utf-8"))` (`:613-615`), wrong/missing → 401 `unauthorized`. Probed directly
  with a malformed body and no key: 401 (not 400/503), case-insensitive `bearer`, trimmed
  token. No key or token is logged (`grep log|print glasses.py` → only the startup line).
- **Body (`:616-650`).** `json.loads` failure → 400 `body is not json`; non-object → 400
  `body must be a json object`; `bot` non-str/empty → 400 `missing bot`; `text` non-str →
  400 `missing text`; `text.strip()` empty → 400 `empty text`; `len(text) > COMMAND_TEXT_CAP`
  (300) → 400 `text exceeds 300 characters`; `bot not in snapshot["bots"]` → 400
  `unknown bot '<bot>'`. Errors are short fixed strings; the command text is not echoed.
- **Send (`:577-595`, `:651-665`).** `api.system_chat(bot, f"[glasses] {text}", "gold")`
  then `api.inject_chat(bot, "glasses", text)` in a daemon `threading.Thread`, joined for
  at most `COMMAND_BOUND_S = 3.0` (`:37`); returns `box["ok"] and not t.is_alive()`.
  503 `agent_unavailable` (`detail: "send unconfirmed"`) when `_api_module is None`, the
  send raised, or the bound passed. `shared_state.push_event({"type": "command_sent", "bot":
  bot, "message": text[:120], "source": "glasses"})` on success. The whole handler is in
  `try/except Exception` returning 503 — never raises into the server (`:666-670`).
- **Plan block (`_bot_plan_block`, `:343-374`).** Present only when the bot is busy
  (`bool(instr or steps)` from the snapshot's `plan`) or has a plan event younger than
  `PLAN_ACTIVE_S = 900.0` (`:42`), terminal or not; `None` otherwise, so idle bots keep
  the exact existing entry. Classic planner: `total = len(steps)`, `done = step_idx`,
  `step = _cut(str(steps[done]), 300)`. L3: `_l3_state` slices the ring from the latest
  `l3_plan_created` for the bot — `done` counts `l3_subtask_done` with `ok` true, `total =
  len(subtasks)`, `step` = description of the last `l3_subtask_start`. Events: newest
  first, `PLAN_EVENTS_N = 3`, texts `_cut` to 300 with the ellipsis after a whole word,
  mapping table as the spec (classic `plan_created` → `started`, `step_done` → `step_done`,
  `plan_complete` → `finished`; L3 `l3_plan_dispatched` → `started` unless an
  `l3_plan_created` for the bot is in the ring, `l3_plan_created` → `started`,
  `l3_subtask_done` ok → `step_done` / not ok → `failed`, `l3_plan_finalized` → `finished`
  with the block's own `done`/`total`, `l3_plan_declined` → `failed`). `_cut` on text with
  no space returns at most 300 ending in `…`.
- **Size bound.** `PAYLOAD_MAX_BYTES = 24576` (`:45`). The crowded fixture built the same
  way as `test_glasses_plan_detail.py:262-292` (5 bots, 40 players, 120+80 blocks, 50+6
  entities, 40 inventory items, 300-char JSON-escaping plan texts) measures **12,801 B**,
  well under the bound.
- **state.py.** `SharedState.recent_events(bot, after_ts)` is read-only, filters with
  `e.get("bot") == bot` and `e.get("ts") > after_ts` (untagged ring entries such as
  `task_deleted` are skipped, no KeyError).
- **Deploy.** `deploy/agent-deployment.yaml` adds `GLASSES_COMMAND_KEY` via
  `secretKeyRef` (`aibot-glasses-command` / `GLASSES_COMMAND_KEY`), `optional: true`, as
  the spec requires.
- **No unexpected production change.** `git diff --numstat 2da3c7f da9f689` → 5 files:
  `agent/dashboard/glasses.py` (+288/−4), `agent/dashboard/state.py` (+10/−0),
  `agent/test_glasses_plan_detail.py` (+15/−4), `deploy/agent-deployment.yaml` (+11/−0),
  `openspec/changes/glasses-voice-command/tasks.md` (+14/−14). No change to the dashboard's
  `POST /api/command`.

## Evidence at da9f689

- `git diff --stat 2da3c7f da9f689` → `5 files changed, 338 insertions(+), 22 deletions(-)`; `git log --oneline 2da3c7f..da9f689` → one commit `da9f689`.
- `openspec validate glasses-voice-command --strict` → "Change 'glasses-voice-command' is valid", rc 0 (in a detached worktree at `da9f689`).
- Per-module runs (each with `(ulimit -v 4194304; nice -n 19 ...)`):
  - `test_glasses_command` → Ran 32, OK, rc 0
  - `test_glasses_plan_detail` → Ran 18, OK, rc 0
  - `test_glasses_status` → Ran 28, OK, rc 0
- Combined run from the row → `Ran 78 tests`, `FAILED (failures=1, errors=27)`, rc 1.
- `test_glasses_command test_glasses_status` → FAILED (1 failure, 27 errors); `test_glasses_status test_glasses_command` → OK.
- Other dashboard-touching suites (`test_agent_script_branch test_directive_param_filter test_poll_directive_retention test_profiles_dir test_worked_area_memory`) → `Ran 221 tests`, OK, rc 0.
- Crowded-with-plan body length → 12,801 B (bound 24,576).
- `tasks.md` at `da9f689`: 1.1–1.4, 2.1–2.7, 3.1–3.6, 4.1 ticked; 4.2 (code review PASS → Secret) and 4.3 (archive) unticked.

## Non-blocking notes

- **N1 — stub collision origin.** `test_glasses_command.py`'s `_install_stubs` always
  overwrites `sys.modules["fastapi"]`; the status stub already did. Sharing one stub
  module (or not re-installing when a glasses stub is already present) would prevent a
  recurrence for any future glasses test module.
- **N2 — the send join blocks the event loop.** `glasses_command` is `async def` and calls
  `t.join(COMMAND_BOUND_S)` on the event-loop thread (`:593`), so a slow planner send delays other
  glasses requests for up to 3 s. The design says the same pattern as the live reads, so
  this is consistent; noted for the record.
- **N3 — `_bot_plan_block` reads the ring per bot inside the payload loop**
  (`glasses.py:500-501`, `shared_state.recent_events(name, 0.0)`), i.e. one pass over the
  ring per bot per status request. Bounded (ring 200, bots small); noted.
- **N4 — `has_created` is ring-wide, not per-dispatch.** An `l3_plan_dispatched` for a
  new plan is suppressed whenever an older `l3_plan_created` is still in the 200-event
  ring. That matches the spec's wording ("any `l3_plan_created` for this bot is in the
  ring") and the `l3_plan_created` normally supplies the started line anyway.
- **N5 — boundary of the 900 s window.** `_plan_events_for` keeps events with
  `now - ts <= 900` (spec says "younger than 900 s", i.e. `< 900`). A one-second edge, not
  worth blocking.
- **N6 — `tasks.md` 2.7 and 3.6 wording.** Ticked as green; true per module, false for the
  combined command until B1 is fixed.

## Recommendation

Fix the stub collision (test-only; either shared stub or compatible `_FakeApp`s), then
re-run the exact combined command from the row and report its `Ran/OK` line. No production
change is needed. The rest of the implementation is sound at `da9f689`.

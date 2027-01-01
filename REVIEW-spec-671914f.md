# Review: glasses-voice-command spec delta at 671914f

- **Reviewed rev:** `671914f` (range `c05b327..671914f`, 1 commit, spec/docs + failing-first tests only — 14 files, +1857/−0)
- **Prior review:** none for this change (first spec round)
- **Verdict:** **CHANGES NEEDED**

## Summary

The change is well-structured: the delta keeps all 31 live scenarios in the 8 MODIFIED
requirements and adds 5 new scenarios there plus 2 ADDED requirements (15 scenarios), so no
live behaviour is silently dropped. `openspec validate glasses-voice-command --strict` is
valid (rc 0). The failing-first tests match the builder's numbers: `test_glasses_command.py`
32 tests (26 failures + 2 errors = 28 red), `test_glasses_plan_detail.py` 15 tests (4
failures + 10 errors = 14 red), baseline `test_glasses_status.py` 28 OK.

Two blockers remain before code starts.

## Blockers

### B1 — The `plan`-block presence rule contradicts itself on terminal events

The same delta states the presence rule three incompatible ways:

- `specs/dashboard/spec.md:564-566` (ADDED "Plan Detail On The Glasses Status Body"): the
  block is present only when the bot is `busy` **or** "the bot's latest plan event is **not
  terminal** and is younger than `PLAN_ACTIVE_S` (900 s)".
- `specs/dashboard/spec.md:131-134` (MODIFIED "Glasses Status Body"): "a bot whose snapshot
  holds no active plan and that has **no plan event younger than** `PLAN_ACTIVE_S` (900 s)
  MUST NOT carry a `plan` key" — no terminal qualification.
- `specs/dashboard/spec.md:610-616` (Scenario "A finished plan lingers briefly"): a terminal
  `l3_plan_finalized` `complete` at time T keeps the block at T + 60 s, and it is gone only
  at T + 901 s.
- `design.md:58-59` (and the builder's own handoff) say: `state == "busy"` OR a plan event
  younger than `PLAN_ACTIVE_S` — again no terminal clause.

A terminal event (`plan_complete`, `l3_plan_finalized`, `goal_done_by_script`) is exactly
the case the linger scenario describes, so the "not terminal" clause makes the block vanish
immediately instead of lingering — it contradicts the scenario and design. The
failing-first tests follow the scenario (`test_finished_plan_lingers_briefly_then_disappears`
seeds a terminal `plan_complete` at NOW − 60 and expects a `plan` block; grep "terminal" in
all three test files → 0 hits), so the implementer would read one rule and test another.

**Fix:** drop "not terminal" from `specs/dashboard/spec.md:565` and restate the rule exactly
as the design/spec's other sentence does: `busy`, or the bot's latest plan event is younger
than `PLAN_ACTIVE_S` (900 s) — and, if intended, say explicitly that a terminal event
lingers for the same 900 s window. Also fix `design.md:53-54`, whose "terminal
`finished`/`failed` only lingers while the snapshot still reports `busy` or the event is
younger than 900 s" is muddled.

### B2 — `samples/status-idle.json` contradicts the spec and the code it says it echoes

`specs/dashboard/spec.md:132-134` says a bot without a plan has "no `plan` key at all — its
entry is **exactly the entry described above**", and the bot-field list at `:50-67` has no
per-bot `alerts`; `:70` lists `alerts` only as a top-level key. `glasses.build_payload`
(`agent/dashboard/glasses.py:296-355`) emits no per-bot `alerts`, and the live spec at
`c05b327` has no per-bot `alerts` either.

`samples/status-idle.json:34` carries `"alerts": []` inside the `alerts` array's bot
entry. The same sample's `view_text` is `"idle"` (`status-idle.json:33`), while today's
`_view_text` on those inputs yields
`"server up, 0 player(s), 1 bot(s) carrying oak_log x3"` (pure helpers evaluated at
`671914f`). `samples/status-busy-plan.json` has the same illustrative `view_text`
(`"mine eight oak logs: 1/3 steps done, on chop the second tree."`) that nothing in the
spec or code produces.

The spec declares the samples are the response bodies
(`specs/dashboard/spec.md:479-486`), and no test asserts the status samples. An implementer
following the samples would either add a per-bot `alerts` key the spec forbids or match
sample output that fails byte-identity. **Fix:** drop the per-bot `alerts` from
`status-idle.json:34`, and make the samples' `view_text` values what the specified
`view_text` derivation yields (or mark the samples' free-text fields as illustrative).

## Verified sound at 671914f

- **Scenario coverage:** 48 live scenarios in `openspec/specs/dashboard/spec.md`; the delta
  covers all 31 live scenarios belonging to the 8 MODIFIED requirements, adds 5 there, and
  adds 15 in the 2 ADDED requirements (50 total). Scripted set-diff: 0 live scenarios missing
  from the MODIFIED blocks; the 17 live scenarios absent from the delta belong to
  requirements the delta does not touch (WebSocket, layout, map, etc.).
- **Auth order / fail-closed:** `specs/dashboard/spec.md:463-478` states 503
  `not_configured` first (unset/empty key, never 401), then `Authorization: Bearer` checked
  before the body is read → 401 `unauthorized`; constant-time compare; response never
  echoes the key. Matches the tests at `agent/test_glasses_command.py:271-327`.
- **Pipeline:** `system_chat(bot, "[glasses] <text>", "gold")` then
  `inject_chat(bot, "glasses", text)` matches the dashboard route
  (`agent/dashboard/server.py:314-331`) and the signatures at `agent/api.py:365,493`. The
  `command_sent` event pushes `{type, bot, message: text[:120], source: "glasses"}`, as the
  dashboard pushes `source: "dashboard"`.
- **Event vocabulary:** every event name in the mapping table (`specs/dashboard/spec.md:574-588`)
  exists in `agent/agent.py` at this rev (`l3_plan_dispatched:1105,1309`,
  `l3_plan_created:2661`, `l3_subtask_start:2673`, `l3_subtask_done:2693`,
  `l3_plan_declined:2710`, `l3_plan_finalized:2737`, `l3_plan_error:2825`,
  `plan_created:1346`, `step_done:1624`, `plan_complete:1609`, `goal_done_by_script:1462`),
  and their payload fields (`task`, `subtasks[].description/id`, `subtask_id`, `ok`,
  `error`, `status`, `subtask_count`, `kind`, `reason`, `instruction`, `steps`, `completed`,
  `progress`) exist where the mapping reads them.
- **Ring facts:** `SharedState._max_events = 200` and `events_since(after_ts)` exist at
  `agent/dashboard/state.py:20,64`; `push_event` sets `ts` via `setdefault` (`:41-42`).
  `l3_plan_created` carries `subtasks`, `l3_subtask_done` carries `subtask_id/ok/error`,
  `l3_plan_finalized` carries `status/subtask_count` — so `step`, `done`, `total` are
  derivable for the L3 plan as the ADDED requirement states.
- **Size bound:** the live spec at `c05b327` says 16,384 (`openspec/specs/dashboard/spec.md:457,485`);
  the delta raises it to 24,576 and the proposal's arithmetic (9,151 B measured + ~5×
  (300 + 3×~360) ≈ 14,800 B, 16,384 − 9,151 = 7,233 B headroom) adds up.
- **Tailnet wording:** the delta's "Glasses Feed On The Tailnet" (`:371-428`) replaces
  "only GET /api/glasses/status" with the two named routes and keeps the 404 catch-all,
  the port-5001-only Service and distinct hostnames; the "Only the two glasses routes exist
  on port 5001" scenario agrees with the catch-all at `glasses.py:387-389`.
- **Failing-first run at 671914f** (worktree `/tmp/rev-671914f-glasses`, python3 unittest,
  `ulimit -v 4194304`): `test_glasses_command` → Ran 32 tests, FAILED (failures=26,
  errors=2); `test_glasses_plan_detail` → Ran 15 tests, FAILED (failures=4, errors=10);
  `test_glasses_status` → OK (28 ok). Matches the builder's 28 / 14 / 28.
- **Pre-change passing tests are expected:** command: `test_command_route_not_get`,
  `test_dashboard_app_has_no_glasses_command_route`,
  `test_dashboard_routes_still_404_on_the_glasses_app`, `test_no_send_on_bad_request`;
  plan detail: `test_idle_bot_without_plan_events_has_no_plan_key` (absence checks).
- `openspec validate glasses-voice-command --strict` in the worktree at `671914f`: valid,
  rc 0.
- No production file changed in `c05b327..671914f` (stat: 2 test files, 10 openspec files).

## Evidence at 671914f

- `git show --stat 671914f` → 14 files, +1857, no `agent/dashboard/*.py` or `deploy/*`.
- Scenario set-diff script (live spec vs delta) → 31 live scenarios in MODIFIED reqs, 35 in
  delta MODIFIED, 15 in ADDED; 0 missing.
- `openspec validate glasses-voice-command --strict` → "Change 'glasses-voice-command' is
  valid", rc 0.
- `python3 -m unittest test_glasses_command` → 32 tests, 26F + 2E; `test_glasses_plan_detail`
  → 15 tests, 4F + 10E; `test_glasses_status` → OK, 28 ok.
- `grep -n "not terminal" spec` → `specs/dashboard/spec.md:565`; the linger scenario
  `:610-616`; the status-body sentence `:131-134`; design `:53-54,58-59`.
- `grep -n '"alerts"' samples/*.json` → idle bot entry at `status-idle.json:34`.
- Pure-helper evaluation of `_view_text` (copied from `glasses.py:157-183` + `_answer`) on
  the idle and busy sample inputs → the strings quoted under B2, not the samples' values.

## Non-blocking notes

- N1: the mapping-table row for `l3_plan_finalized` (`specs/dashboard/spec.md:584`) uses
  `<done>/<total>` without saying where `<done>` comes from; the event carries only `status`
  and `subtask_count`. It is resolvable from the plan block's own `done` definition (`:556-560`),
  but the row should say so; the test only asserts `"complete" in text`.
- N2: the `l3_plan_dispatched` row (`:576`) says "listed unless the same plan's
  `l3_plan_created` is already present", but neither event carries a plan id, so "the same
  plan" is not identifiable; either compare by recency/instruction or drop the clause.
- N3: `:568-570` says the ring events each carry `bot`, `type`, `ts`; at this rev
  `task_deleted` (`server.py:412`) and `waypoint_deleted` (`server.py:543`) carry no `bot`.
  An implementer trusting the spec would KeyError on `e["bot"]`; word it "bot-tagged events
  carry `bot`" or require `.get("bot")`.
- N4: `design.md`'s fixed-set 400 table says `unknown bot` while
  `samples/command-400.json` says `"unknown bot 'nobody'"`. The spec only says
  `"<short reason>"` and the test does not assert the exact string; pick one.
- N5: `tasks.md:15-16` and `proposal.md` say the plan-block tests are appended to
  `agent/test_glasses_status.py`; they live in the new `agent/test_glasses_plan_detail.py`.
  Update the task text so the tick matches reality.
- N6: "cut on a word boundary and end with `…`" (`:589-591`) is not tested (the cap test
  checks `endswith("…")` only), and the spec does not say whether `…` counts inside the
  300 (design says it does). Worth one sentence and one assertion.
- N7: two garbled sentences: `:387` "the key is the same TLS-less channel as the feed"
  (reads as "the command route is the same TLS-less channel as the feed"), and `:327-328`
  "the crowded-snapshot worst case with the plan block measured over that".
- N8: `(task 4.9)` in the Glasses Status Body block is a dangling task reference, but it is
  pre-existing at `c05b327` (live spec `:446`) and carried through the MODIFIED restatement
  — not introduced by this change.

## Recommendation

**CHANGES NEEDED** on `671914f`. Fix B1 (remove "not terminal" from the presence rule and
align `design.md`) and B2 (drop the per-bot `alerts` from `status-idle.json` and align the
samples' `view_text` with the specified derivation). Notes N1–N7 are optional wording
tightening; N8 is pre-existing. Re-submit the spec delta for re-review before code GO.

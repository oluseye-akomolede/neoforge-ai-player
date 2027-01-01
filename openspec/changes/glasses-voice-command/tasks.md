# Tasks — glasses voice command

Spec-first change. Code sections are NOT started until the lead's code GO.

## 1. Spec (this change)

- [x] 1.1 Proposal, design notes, sample bodies (`samples/command-*.json`,
      `samples/status-busy-plan.json`, `samples/status-idle.json`)
- [x] 1.2 Dashboard spec delta: MODIFIED Glasses Listener Isolation, Glasses
      Status Body, View Text Answers First, Mod Unreachable Is A State,
      Always Under One Second, Live Reads Are Cached And Reuse Observe Data,
      Response Size Is Bounded, Glasses Feed On The Tailnet; ADDED Glasses
      Command Route, Plan Detail On The Glasses Status Body
- [x] 1.3 `openspec validate glasses-voice-command --strict` clean
- [x] 1.4 Failing-first tests written and shown failing against today's code:
      `agent/test_glasses_command.py` (command route) and the plan-block
      tests appended to `agent/test_glasses_status.py`

## 2. Command route (after code GO)

- [ ] 2.1 `glasses.py`: `COMMAND_BOUND_S = 3.0`, `POST /api/glasses/command`
      registered on the glasses app; catch-all stays 404 for everything else
- [ ] 2.2 Auth order: unset/empty `GLASSES_COMMAND_KEY` → 503
      `not_configured`; else `Authorization: Bearer <key>` checked with
      `hmac.compare_digest` before body read → 401 `unauthorized`
- [ ] 2.3 Body validation: JSON object, bot in snapshot, text trimmed 1..300
      → 400 `bad_request` with a fixed-set `error`; extra fields ignored
- [ ] 2.4 Send: `system_chat(bot, "[glasses] <text>", "gold")` then
      `inject_chat(bot, "glasses", text)` in a bounded worker; push
      `command_sent` `{bot, message: text[:120], source: "glasses"}` on
      success
- [ ] 2.5 503 `agent_unavailable` when `_api_module is None`, send raises, or
      the bound is exceeded; handler never raises into the server
- [ ] 2.6 `deploy/agent-deployment.yaml`: env `GLASSES_COMMAND_KEY` from
      `secretKeyRef {name: aibot-glasses-command, key: GLASSES_COMMAND_KEY,
      optional: true}`
- [ ] 2.7 `agent/test_glasses_command.py` green; `test_glasses_status.py`
      still green

## 3. Plan detail (after code GO)

- [ ] 3.1 `state.recent_events(bot, after_ts)` read-only helper (or reuse
      `events_since(0)` filtered by bot)
- [ ] 3.2 `build_payload`: optional per-bot `plan` `{step, done, total,
      events}` only when `busy` or a plan event for the bot is younger than
      `PLAN_ACTIVE_S = 900` s; no `plan` key otherwise
- [ ] 3.3 Event mapping table (agent event → `started|step_done|failed|
      finished` + text), newest first, at most 3; texts cut word-boundary at
      ≤300 with `…`
- [ ] 3.4 `step`/`done`/`total` from the classic `plan.step_idx`/`steps` or
      from the L3 event set; deterministic
- [ ] 3.5 Size bound: `Response Size Is Bounded` raised to 24,576 B; crowded
      snapshot with max-length plan texts stays under it
- [ ] 3.6 Plan-block tests in `test_glasses_status.py` green; crowded
      snapshot ≤ 24,576 B

## 4. Ship (lead)

- [ ] 4.1 Reviewer PASS on the spec (this step) → lead code GO
- [ ] 4.2 Code review PASS → lead creates Secret `aibot-glasses-command`
      (out of band), applies env, builds/deploys, measures a live glasses
      command and a busy-bot plan block
- [ ] 4.3 Archive change (`openspec archive glasses-voice-command`)

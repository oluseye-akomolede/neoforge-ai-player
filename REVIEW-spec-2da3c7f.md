# Review: glasses-voice-command spec delta at 2da3c7f (round 2)

- **Reviewed rev:** `2da3c7f` (range `671914f..2da3c7f`, 1 commit, spec/docs + failing-first tests only — 7 files, +80/−32)
- **Prior review:** `REVIEW-spec-671914f.md` (commit `f2a95af`) — CHANGES NEEDED (B1, B2)
- **Verdict:** **PASS**

## Summary

Both blockers from round 1 are fixed at their source, with a new test pinning the sample
contract.

**B1 — the presence rule is now one rule everywhere.** `specs/dashboard/spec.md:565-570`
drops the "not terminal" clause: the `plan` block MUST be present when the bot is `busy`
or "the bot's latest plan event is younger than `PLAN_ACTIVE_S` (900 s), whether that
event is terminal (`finished`, `failed`) or not", and "A terminal event therefore lingers
for the same 900 s window as a non-terminal one." `design.md` ("Plan block") says the same
("any recent plan event keeps the block visible for 900 s after it, terminal
(`finished`/`failed`) or not — a finished plan lingers briefly and is gone at age 901 s";
"`state == "busy"` OR the bot's latest plan event (terminal or not) is younger than
`PLAN_ACTIVE_S`"). `proposal.md:73-74` says "terminal or not". The MODIFIED "Glasses
Status Body" sentence (`specs/dashboard/spec.md:131-134`, "no plan event younger than
`PLAN_ACTIVE_S` (900 s)") already stated the same rule. `grep -rn "not termin"
openspec/changes/glasses-voice-command/` → no hits (rc 1). The scenario at
`specs/dashboard/spec.md:616-621` ("A finished plan lingers briefly, then the bot is idle")
is unchanged: `l3_plan_finalized` complete at T → block at T+60 s, no `plan` key at T+901 s.

**B2 — the samples match the spec and the code.** `samples/status-idle.json` no longer has
a per-bot `alerts` and has no `plan` key; its bot keys are exactly the 11 that
`glasses.build_payload` emits (`name, state, task, since, pos, time_of_day, sees,
inventory, inventory_ok, inventory_ts, view_text`); top-level `alerts` stays. Both status
samples' `view_text` equal `dashboard.glasses._view_text(bot, status_line, players_line)`
on those inputs, evaluated at `2da3c7f`:
- idle → `"server up, 0 player(s), 1 bot(s) carrying oak_log x3"` (byte-equal)
- busy → `"mine eight oak logs server up, 1 player(s), 1 bot(s) players: Alice carrying oak_log x3 sees oak_log x6"` (byte-equal)

The busy sample's bot keys are the 11 above plus `plan` (no `alerts`). New
`SamplesMatchContractTest` (`agent/test_glasses_plan_detail.py:291-327`) pins it: no
per-bot `alerts`/`plan` on the idle bot and top-level `alerts` still present
(`test_idle_sample_has_no_per_bot_alerts_and_no_plan`); both samples' `view_text` equal
`glasses._view_text(...)` (`test_samples_view_text_equals_the_specified_derivation`);
busy `plan` keys exactly `{step, done, total, events}`, event keys `{type, text, ts}`,
`type` in `{started, step_done, failed, finished}`, `text` ≤ 300
(`test_busy_plan_block_has_exactly_the_spec_keys`). A fourth new test,
`PlanNoModCallTest.test_plan_block_adds_no_mod_call` (`:329`), pins that reading the ring
for a `plan` block adds no mod call (red today — the block does not exist yet).

## Verified sound at 2da3c7f

- **B1 text:** `specs/dashboard/spec.md:565-570`; `design.md` "Plan block" (lines 51-62);
  `proposal.md:73-74`; no "not terminal" anywhere in the change dir; the linger scenario
  `specs/dashboard/spec.md:616-621` matches the failing-first test
  `test_finished_plan_lingers_briefly_then_disappears` (`:107`, terminal `plan_complete`
  at NOW−60 → `plan` present; gone at NOW+841 = 901 s after the event).
- **B2 text:** `samples/status-idle.json` (bot keys 11, no `alerts`, no `plan`, top-level
  `alerts: []`); `samples/status-busy-plan.json:47` `view_text`; both byte-equal to
  `_view_text` run at this rev; the new `SamplesMatchContractTest` pins the contract.
- **N1 fixed:** the `l3_plan_finalized` row (`specs/dashboard/spec.md:588`) now says
  `<done>` and `<total>` are "the block's own `done` and `total` as defined above (the
  event carries only `status` and `subtask_count`)".
- **N2 fixed:** the `l3_plan_dispatched` row (`:580`) now reads "listed when no
  `l3_plan_created` for this bot is in the ring".
- **N3 fixed:** the ring wording (`specs/dashboard/spec.md:572-576`; `design.md` "Event
  ring") now says each entry is a dict with `type` and `ts`, bot-tagged events carry
  `bot`, and "readers MUST use `.get("bot")` because some ring entries are not bot-tagged".
- **N4 fixed:** `design.md:39` now says `unknown bot '<name>'` with the sample
  `unknown bot 'nobody'` (see note N1 below on `design.md:30`).
- **N5 fixed:** the plan-block test file is now named `test_glasses_plan_detail.py` in
  `tasks.md` and `proposal.md`.
- **N6 fixed:** `specs/dashboard/spec.md:593-595` now says the ellipsis counts inside the
  300 ("the whole string is at most 300 characters including it"); the cap test now asserts
  `len(p["step"]) == 300`, `endswith("…")`, and `p["step"][-2] == "d"` (last letter of a
  whole word). See note N2 on the fixture.
- **N7 fixed:** `specs/dashboard/spec.md:384-389` (the command route "uses the same
  TLS-less channel as the feed; the bearer key is the guard") and `:326-328` ("the
  crowded-snapshot worst case with the plan block is measured against that bound in the
  tests").
- **Scenario coverage:** delta has 50 scenarios (`grep -c "^#### Scenario:"` → 50); live
  `openspec/specs/dashboard/spec.md` has 48 and is unchanged in this range
  (`git diff 671914f 2da3c7f -- openspec/specs/` → 0 lines).
- **`openspec validate glasses-voice-command --strict`** at `2da3c7f`: "Change
  'glasses-voice-command' is valid", rc 0.
- **Failing-first counts at 2da3c7f** (unittest in the worktree holding the rev):
  - `test_glasses_plan_detail`: Ran 18 — FAILED (failures=4, errors=10) → 4 OK
    (`test_idle_bot_without_plan_events_has_no_plan_key` + the 3 `SamplesMatchContractTest`
    tests), 14 red (the old 11 + the new `PlanNoModCallTest`).
  - `test_glasses_command`: Ran 32 — FAILED (failures=26, errors=2) → 28 red.
  - `test_glasses_status`: Ran 28 — OK.
  Matches the handoff.
- **No production code or live spec changed** in `671914f..2da3c7f`: the 7 files are 6
  under `openspec/changes/glasses-voice-command/` plus `agent/test_glasses_plan_detail.py`.

## Evidence at 2da3c7f

- `git diff 671914f 2da3c7f --stat` → 7 files changed, 80 insertions(+), 32 deletions(−):
  `agent/test_glasses_plan_detail.py | 43 +`, `design.md | 20`, `proposal.md | 8`,
  `samples/status-busy-plan.json | 2`, `samples/status-idle.json | 3`,
  `specs/dashboard/spec.md | 30`, `tasks.md | 6`.
- `grep -rn "not termin"` in the change dir → rc 1 (no hits).
- `grep -n "task 4.9"` → `openspec/specs/dashboard/spec.md:446` and
  `openspec/changes/.../specs/dashboard/spec.md:308` (pre-existing, unchanged).
- `glasses._view_text` evaluated at `2da3c7f` on both sample bots → byte-equal to the
  samples' `view_text`; idle bot keys listed (11, no `plan`, no `alerts`).
- Word-boundary fixture: `" ".join(["word"]*100)` has length 499, `s[299] == ' '`,
  `s[298] == 'd'`; a naive `s[:299] + "…"` also ends `'d…'`.
- `openspec validate glasses-voice-command --strict` → valid, rc 0.
- `(ulimit -v 4194304; python3 -m unittest test_glasses_plan_detail)` → Ran 18, FAILED
  (failures=4, errors=10), rc 1; `test_glasses_command` → Ran 32, FAILED (failures=26,
  errors=2), rc 1; `test_glasses_status` → Ran 28, OK, rc 0. Run in a detached worktree at
  `2da3c7f`.

## Non-blocking notes

- N1: `design.md:30` still lists "unknown bot" as the fixed-set stem while `:39` and the
  sample say `unknown bot '<name>'`. Consistent as a stem; the "fixed set" sentence would
  read cleaner as "the unknown-bot reason appends the name".
- N2: the word-boundary assertion is the right shape, but its fixture
  `"word " * 100` puts a space at index 299, so a naive `s[:299] + "…"` also yields
  `[-2] == "d"`. A fixture with no space at 299 (e.g. `"a" * 500` as a second case) would
  separate a word-boundary cut from a naive one; today the test pins length 300, `…`, and
  that the char before `…` is the last letter of a whole word only for this input.
- N3: `samples/status-busy-plan.json:55` has a `step_done` event text `"Step 1 done"`, which
  is the L3 `l3_subtask_done` row (`specs/dashboard/spec.md:583`), while the classic
  `step_done` row (`:585`) says `Step <progress> done: <completed>`. The sample is
  consistent if it depicts an L3 plan (the spec's L3 scenario `:600-606` also says "Step 1
  done"), but the sample never says which kind; a sentence would remove the ambiguity.
- N4: the `(task 4.9)` dangling cite at `specs/dashboard/spec.md:308` is carried from the
  live spec (`openspec/specs/dashboard/spec.md:446`, pre-existing); left as-is.

## Recommendation

**PASS** at `2da3c7f`. The delta, design, proposal, tasks and samples now agree with each
other and with the failing-first tests; the live spec is untouched; the change validates
clean. Proceed to code GO.

# Review — script-bots-obey-chat-orders, round 2 (spec + code) at `bcb87d5`

Reviewed rev: `bcb87d5` (range `56fb4b6..bcb87d5`, 1 commit, 5 files, +170/−15)
Prior: CHANGES NEEDED at `56fb4b6` (`REVIEW-spec-56fb4b6.md`, `7159f7c`)
Verdict: **PASS** — B1, B2 and B3 are fixed at the source, each pinned by a test
that reddens when its fix is undone. No blocker remains.

## B1 — fixed and verified at bcb87d5

- **Spec:** `specs/bot-coded-agents/spec.md:80-85` now says the bound is
  strictly "longer than": at exactly `SCRIPT_HOLD_MAX_S` the hold still holds;
  a missing, zero or negative `_script_hold_ts` counts as not aged; a future
  timestamp clamps to age zero. Scenarios `:86-99` (boundary + no-timestamp).
- **Code:** `agent/agent.py:4526-4532` — `ts <= 0.0 -> age = 0.0`, else
  `age = max(0.0, time.time() - ts)`; release only on
  `if age > SCRIPT_HOLD_MAX_S` (was `>=`).
- **Tests:** `test_a_missing_or_negative_timestamp_never_releases_the_hold`
  (`agent/test_agent_script_orders.py:211-220`, ts in `0.0, -5.0, None`) and
  `test_the_bound_is_strictly_longer_than_the_limit` (`:222-235`, controlled
  clock: exact bound holds, +1 s releases).
- **Mutant:** `>` → `>=` reddens test 11 (`Ran 12 tests`, `FAILED (failures=1)`).

## B2 — fixed and verified at bcb87d5

- **Code:** `_is_script_bot(bot_name)` at `agent/agent.py:426-440` (name check
  against `SCRIPT_BOTS`, trim/lower); `_ack_player_order` returns before any
  chat call unless `_is_script_bot(self.name)` (`:2567-2572`). Both acceptance
  sites (`:1135`, `:1340`) call the one helper, so the gate is in one place.
- **Spec:** `specs/bot-coded-agents/spec.md:26-34` now scopes the ack to a bot
  named in `SCRIPT_BOTS` and adds the `USE_L3_PLAN_LAYER` rationale; the
  non-script scenario `:101-108` gains the "no acknowledgement in chat, even
  under `USE_L3_PLAN_LAYER`" clause.
- **Tests:** `test_non_script_bot_orders_get_no_ack` (`:194-201`, `SCRIPT_BOTS`
  without the bot → zero chat calls) and `test_script_bot_ack_still_sent_when_flag_on`
  (`:203-209`, named bot → one call).
- **End-to-end probe (real `_maybe_plan`, real `_l3_path_enabled`, module
  `USE_L3_PLAN_LAYER=True`, `SCRIPT_BOTS=Forge`):** non-script bot `Other` →
  `chat=[]`, `threads=1`, hold set; script bot `Forge` → one
  `api.chat('Forge', 'Got it, alice, on it.')`, `threads=1`, hold set.
- **Mutant:** gate off (`if False and ...`) reddens test 8 (`FAILED (failures=1)`).

## B3 — fixed and verified at bcb87d5

- **Test:** `test_a_failing_ack_chat_does_not_stop_the_order` (`:237-251`)
  drives `_maybe_plan` with `api.chat` raising `RuntimeError`; asserts the
  orchestrator thread still starts and the hold is still set.
- **Mutant:** try/except removed → `ERROR: test_a_failing_ack_chat_does_not_stop_the_order`,
  `Ran 12 tests`, `FAILED (errors=1)`.

## Verified sound at bcb87d5

- `openspec validate script-bots-obey-chat-orders --strict` → valid, rc 0.
- `test_agent_script_orders` → `Ran 12 tests`, `OK`, rc 0.
- `test_agent_script_orders test_agent_script_branch test_l3_script_path test_script_planner_parity test_script_report test_script_mode_gate`
  → `Ran 362 tests`, `OK`, rc 0 (matches the handoff).
- `test_glasses_command test_glasses_plan_detail test_glasses_status test_agent_script_orders`
  → `Ran 92 tests`, `OK`, rc 0 (matches the handoff).
- Range `56fb4b6..bcb87d5`: 1 commit, numstat `agent/agent.py` 38/5,
  `test_agent_script_orders.py` 63/2, `design.md` 30/5, `spec.md` 32/3,
  `tasks.md` 7/0 — no unexpected file.
- Spec delta has 9 scenarios; every scenario named in the round-2 handoff exists.

## Non-blocking notes

- **N1 (`tasks.md:57`):** "B1 `tail` boundary" — stray word; should read "B1
  bound boundary" (or just "the bound").
- **N2 (`design.md:151`):** "The tests were run before the code change: 4 of
  the 7 were already green" — this still describes the round-1 7-test set;
  after round 2 the suite is 12, and tests 8–12 were written with the fix
  (the failing-first run was not repeated for them). Reword or note the round-2
  tests were mutation-checked instead.
- **N3 (`design.md:136-148`):** test list items 8–12 are appended under the
  round-1 numbering, which now reads "4 of the 7" directly above a 12-item
  list.
- **N4:** `_is_script_bot` is a name check only (docstring says so): a bot in
  `SCRIPT_BOTS` with no script bound still acks, and a bot with a bound script
  but not named does not. That matches the spec's parenthetical definition
  ("one named in `SCRIPT_BOTS`"), so it is coherent — just not the same as
  "a bot that is actually running a script".
- **N5:** `_ack_player_order` does `who = sender if sender and sender not in
  _all_runners else ""`; the unit tests cover `sender="alice"` only. Glasses
  (`sender="glasses"`) is covered through the glasses-path test at the
  acceptance site, so the line is exercised indirectly.

## Evidence at bcb87d5

- Detached worktree `/tmp/rev-bcb87d5-orders` at `bcb87d534715f93a17bbb0f0aceb119d71a11b1f`,
  clean tree; removed at the end of this review.
- Mutants generated from the working copy, run in separate `agent/` copies
  (`/tmp/rev-bcb87d5-mut1..3`), then deleted.
- All runs under `(ulimit -v 4194304; nice -n 19 python3 -m unittest ...)`.

## Recommendation

PASS at `bcb87d5`. Owed: lead's task 4.1 (build agent image, deploy to test)
and 4.2 (the live re-measure). No blocker remains for this change.

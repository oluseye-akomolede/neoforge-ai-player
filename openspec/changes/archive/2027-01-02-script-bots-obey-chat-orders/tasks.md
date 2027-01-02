# Tasks — script bots obey chat orders

## 1. Spec (this change)

- [x] 1.1 Write proposal, design and the bot-coded-agents spec delta
- [x] 1.2 `openspec validate script-bots-obey-chat-orders --strict`

## 2. Failing-first tests (before code)

- [x] 2.1 New `agent/test_agent_script_orders.py` covering the scenarios:
      order holds script then resumes; no order leaves the script unchanged;
      a second order owns the hold; glasses order equals typed chat; the
      acknowledgement; the stuck-goal bound; a non-script bot unchanged
- [x] 2.2 Run the new tests on the current code and confirm they fail for the
      reasons the scenarios name (not for a wrong fixture). Pre-change
      `agent.py`: 7 tests -> 1 failure + 2 errors, each for its named reason
      (`_ack_player_order` absent, `SCRIPT_HOLD_MAX_S` absent, glasses ack
      count 0). The other 4 assert hold/resume behaviour that already existed
      at HEAD and stay green (they guard it from regressing). The glasses test
      originally used "come here", which is a nav shortcut (a different
      pre-scan path, no L3 acceptance); changed to a plain task order.

## 3. Implementation

- [x] 3.1 `agent/agent.py`: hold release on every terminal path of the owning
      goal for a hand-written script (verified in the tree: the L3 acceptance
      path already starts the orchestrator with the goal; the orchestrator's
      `finally` releases it via `_end_script_hold(goal_id or None)`; the
      bind-refusal and the import-failure path also release it; a refused
      bind keeps the hold until the goal is terminal). No code change needed
      here, only the tests that lock it.
- [x] 3.2 `agent/agent.py`: one `api.chat` acknowledgement on accepting an
      order (after the hold, before the orchestrator thread starts).
      `_ack_player_order(sender, text)` at both L3 acceptance sites (main and
      legacy branch); never raises.
- [x] 3.3 `agent/agent.py`: `SCRIPT_HOLD_MAX_S = 600` backstop in
      `_run_script_tick`; a hold older than the bound is released with a log
      line naming the goal. A missing timestamp (`_script_hold_ts` 0.0, e.g.
      a dict set directly) means "not aged": the bound does not fire, so
      no-timestamp holds never release early (two existing suites set
      `_script_hold` directly and would otherwise redden).
- [x] 3.4 Run the new suite plus the existing agent script tests; all green:
      `test_agent_script_orders` 7 OK; with `test_agent_script_branch`,
      `test_l3_script_path`, `test_script_planner_parity`,
      `test_script_report`, `test_script_mode_gate` -> 357 OK. Glasses suites
      (command, plan-detail, status) plus `test_agent_script_orders` -> 87 OK
      (rc 0, system python 3.12).
- [x] 3.5 Mutants: remove the acknowledgement (glasses-order test red: ack
      count 0), remove the release-on-terminal path (`_end_script_hold` a
      no-op: 3 tests red), remove the bound (`if False`: stuck-goal test
      red). All three bite.

## 4. Review and live check

- [x] 4.1 Hand the rev to the lead: build the agent image, deploy to test
      (reviewer PASS at bcb87d5; lead row qitem-20270102071821-c0857b53872ff58b)
- [x] 4.0 Round-2 review fixes (reviewer CHANGES NEEDED at 56fb4b6):
      B1 the bound boundary and missing-timestamp rule written into the spec and
      code (`age > SCRIPT_HOLD_MAX_S`, `ts <= 0` not aged) with tests 10-11;
      B2 ack gated to `SCRIPT_BOTS` (`_is_script_bot`) with tests 8-9;
      B3 ack try/except pinned by test 12. New suite 12 OK; with the script
      suites 362 OK; with the glasses suites 92 OK (rc 0); mutants: `>=` at
      the bound, gate off, try/except off each redden exactly their test.
- [x] 4.2 Lead measures: a real order to Forge from the glasses route, Forge
      visibly acts, the routine resumes. Live PASS on test at bcb87d5 (07:23Z
      01-02, lead row qitem-20270102072537-08a51f73): ack "Got it, glasses,
      on it.", hold, L1 MINE dirt x3 COMPLETED items_collected=3, release,
      Forge moved; glasses plan detail 1/1 finished shown live. Prod deploy
      follows (lead, with glasses).

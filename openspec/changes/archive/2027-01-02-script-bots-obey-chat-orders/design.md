# Design notes — script bots obey chat orders

This file records the choices behind the spec delta. Where it and
`specs/bot-coded-agents/spec.md` differ, the spec wins.

## Where the order enters, and why the bot ignores it today

`_maybe_plan` (`agent/agent.py`) accepts a non-bot message as a goal. On the
L3 path (`_l3_path_enabled(bot)`, true for a bot named in `SCRIPT_BOTS`,
`planner.py` `l3_path_enabled`) it calls `_begin_script_hold(goal_id, text)`
and starts `_run_orchestrator(..., goal_id=goal_id)`. The script thread then
sees `_script_hold` in `_run_script_tick` (`agent.py`) and stops dispatching
(returns `SCRIPT_HELD`). That machinery (M3-1g task 9.8) already exists at
HEAD in this tree.

The live re-measure of 2026-01-02 on TEST (glasses row 575125e) observed a
script-mode bot receive the injected order and not move. What is missing is
not the hold: it is that nothing told the player the order was taken (no
ack), and that a goal which never becomes terminal held the script with no
upper bound (`SCRIPT_REPLAN_MAX` bounds re-plans, not wall time). This change
adds the acknowledgement and `SCRIPT_HOLD_MAX_S` as the backstop, and the
tests that lock the hold/release behaviour for a script bot receiving an
order.

For a bot with a bound hand-written script the bind of a planner script is
refused (`_bind_planner_script`, `on_script` in `_run_orchestrator`), and
`plan_orchestrator` re-plans once with the script surface withheld so the
order runs as planner steps while the hand-written script stays held; that is
the existing path, unchanged here. If the re-plan produces no steps either
the goal fails honestly (`script_bind_refused`), the hold releases in the
orchestrator's `finally`, and the script resumes.

The fix is not a new dispatcher. It is to make a hand-written script bot
obey the player's order on the path that already exists, and to make the
resume deterministic.

## Decision: order beats the routine by holding the script, not by feeding
## chat into the script

Chosen: keep the existing `_begin_script_hold` / `_end_script_hold` pair.
An accepted player order holds the script; the goal runs through the planner
(`_run_orchestrator`) exactly as it does for a non-script bot; the goal is
terminal -> the hold releases -> the script's next tick resumes the routine.

Why not a chat/orders input on `ScriptTick`: a script is a static program
written by the planner or a person; giving it an "orders" field would make
every script decide for itself whether to yield, and the script surface has no
way to run a planner goal. The runner's job is to run the program; the
agent's job is to decide who drives this tick. The hold already expresses
"the planner owns this bot right now" and already carries the goal identity.

This also means a bot in `SCRIPT_BOTS` behaves exactly like a non-script bot
while an order runs, and exactly like before when no order is running.

## Decision: what counts as an order

Unchanged from `_maybe_plan`: a message from a non-bot sender that is not
`chat_filter.is_pure_pleasantry`, on the L3 path addressed to this bot or to
all bots (or with no other bot named), and classified as a task rather than
conversation (`_is_chat_message`). The glasses route already calls
`inject_chat(bot, "glasses", text)`, which lands in the same `_maybe_plan`
pass, so a glasses order is the same order; no new addressing rule is added.

The one addition is a log line and a chat acknowledgement on acceptance, so
"the order arrived and was taken" is visible in game chat and in the log:

- `api.chat(bot, "<ack>")` once, after the hold is set and before the
  orchestrator thread starts. Only for a bot named in `SCRIPT_BOTS`
  (`_is_script_bot`): under a deployment-wide `USE_L3_PLAN_LAYER` every bot
  reaches this acceptance site, and a non-script bot's chat must gain no ack
  line ("non-script bots are unchanged"). The chat call is wrapped so a
  failing chat never stops the order: the hold stays and the thread still
  starts.

## Decision: what happens to the script while the goal runs

The script is held (`_run_script_tick` returns `SCRIPT_HELD`, no directive
dispatched, no code-time metered) for the life of the goal. This is the
behaviour the 9.8 hold already has; the change is that the goal now has a
path to finish for a hand-written script (below), and an acknowledgement.

## Decision: new order while one is running

The existing rule stands: a newer accepted goal replaces the owner of the
hold (`_begin_script_hold` stores the new `goal_id`; `_end_script_hold` only
releases when the id matches). The older orchestrator's exit therefore does
not release the newer goal's hold. The newer goal's steps are dispatched
because `_maybe_plan` clears `_plan_steps` first; the orchestrator for the
older goal keeps its own thread but its hold release is a no-op. Only the
newest goal releases the hold, and the script resumes when that goal is
terminal.

No change is needed to `_orch_cancel` for this: a new player order does not
cancel the old orchestrator thread; it supersedes the goal the hold names.
If the old thread later finishes it must not release the new hold -- the
goal-id guard already enforces that.

## Decision: when the routine resumes

On any terminal outcome of the owning goal:

- the orchestrator's `finally: self._end_script_hold(goal_id)` (success,
  failure, crash, import failure) -- already there;
- a stop ("stop" shortcut) -- `_maybe_plan`'s stop branch clears the goal
  state and the hold is released by the stop path (`_cancel_orchestrator` /
  `_halt_script_for_stop`); the script resumes only on the next goal, as
  today;
- a bound: a goal that never becomes terminal must not hold the script
  forever. The existing `SCRIPT_REPLAN_MAX` bounds re-plans, not wall time.
  This change adds `SCRIPT_HOLD_MAX_S` (default 600 s): when `_run_script_tick`
  sees a hold strictly older than the bound (age > `SCRIPT_HOLD_MAX_S`; at
  exactly the bound it still holds) it logs and releases it with
  `_end_script_hold` for the owning goal, and the script resumes. A hold with
  no timestamp recorded (`_script_hold_ts` missing, zero or negative) counts
  as not aged and is never released by the bound; a future timestamp clamps
  to age zero. The orchestrator thread is left running; it will be ignored by
  the goal-id match when it tries to release a hold that is already gone.

The bound is a backstop, not the normal path: a 10-minute order that is still
running is unusual, and the owner's experience of "the bot obeys, then
resumes its routine" should not depend on the planner finishing cleanly.

## What is not changed

- `POST /api/glasses/command` and its response shapes.
- The script surface (`script_tick.py`), the bind rules, and
  `SCRIPT_BOTS` gating.
- Non-script bots.
- The navigation shortcuts (follow/goto/stop) and their priority.

## Test strategy (failing first)

`agent/test_agent_script_orders.py`, unit level, with the same stub pattern
as `test_agent_script_branch.py`:

1. `test_order_holds_the_script_then_resumes_when_goal_is_terminal`.
2. `test_no_order_leaves_the_script_unchanged`.
3. `test_second_order_owns_the_hold_and_the_first_exit_does_not_release_it`.
4. `test_glasses_order_takes_the_same_path_as_typed_chat`.
5. `test_accepting_an_order_acknowledges_in_chat`.
6. `test_stuck_goal_cannot_hold_the_script_forever`.
7. `test_non_script_bot_is_unchanged`.
8. `test_non_script_bot_orders_get_no_ack` (B2: the ack is script-bot only).
9. `test_script_bot_ack_still_sent_when_flag_on` (B2: a named bot still acks
   under `USE_L3_PLAN_LAYER`).
10. `test_a_missing_or_negative_timestamp_never_releases_the_hold` (B1).
11. `test_the_bound_is_strictly_longer_than_the_limit` (B1 boundary).
12. `test_a_failing_ack_chat_does_not_stop_the_order` (B3: the ack's
    try/except is load-bearing).

Of the 7 original tests (5 more were added in round 2, for 12 total), 4 were
already green at HEAD (the hold/resume machinery, the replacing-owner rule and
the no-order case already existed; those tests guard it from regressing). The 3
that failed on pre-change code each failed for its named reason: the ack
helper did not exist, `SCRIPT_HOLD_MAX_S` did not exist, and the glasses order
produced no ack. The glasses test uses a plain task order, not "come here":
"come here" is a nav shortcut (FOLLOW) taken by the `_maybe_plan` pre-scan,
a different path that never reaches L3 acceptance.

A mutant run against the new code: remove the acknowledgement (glasses-order
test red), remove the release-on-terminal path (3 tests red), remove the bound
(stuck-goal test red). All three bite.

Round 2 (spec + code review at 56fb4b6, CHANGES NEEDED, three blockers):
B1 the bound's missing-timestamp rule and strict "longer than" boundary were
not in the spec and the code used `>=` — now written into the delta and the
code (`ts <= 0` is not aged, `age > bound` releases), with tests 10 and 11;
B2 the ack now runs only for a bot named in `SCRIPT_BOTS` (`_is_script_bot`),
with tests 8 and 9; B3 the ack's try/except is now pinned by test 12 (a
raising `api.chat` must not stop the order). A second mutant check: `>=` back
to `>`-less (bound at equality) reddens test 11, dropping the script-bot gate
reddens test 8, and removing the try/except reddens test 12.

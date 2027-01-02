## ADDED Requirements

### Requirement: A Script Bot Obeys A Player Order, Then Resumes Its Routine

A bot running a fixed script (named in `SCRIPT_BOTS`, with a script bound)
MUST obey a player order exactly as a non-script bot does, and MUST go back to
its routine when the order is over.

The order is the one the planning pipeline already accepts: a message from a
non-bot sender, not a pure pleasantry (`chat_filter.is_pure_pleasantry`), on
the L3 path addressed to this bot or to all bots (or with no other bot named),
and classified as a task rather than conversation. No new addressing rule is
added, and the glasses route (`POST /api/glasses/command`) is not changed: a
glasses order is injected as a message from `glasses` and takes this same path.

The order takes priority by holding the running script through the existing
hold (`_begin_script_hold` / `_end_script_hold`), not by feeding chat into the
script: while the goal runs, `_run_script_tick` returns `SCRIPT_HELD` and
dispatches nothing, and the goal runs through the planner exactly as it does
for a non-script bot. When the goal is terminal -- done, failed, crashed or
planner disabled -- the hold is released by the goal that owns it and the
script's next tick resumes the routine.

The chat input of `ScriptTick` is NOT changed by this requirement: a script is
not given an orders field, and a script does not decide whether to yield.

On accepting an order a script bot (one named in `SCRIPT_BOTS`) MUST
acknowledge it in game chat with one `api.chat` line before the planner run
starts, so a glasses user hears that the order was taken. A bot not in
`SCRIPT_BOTS` posts no acknowledgement: under a deployment-wide
`USE_L3_PLAN_LAYER` it still reaches the same acceptance site, and non-script
bots are unchanged. A failing chat call MUST NOT stop the order: the
acknowledgement never raises, the hold is still set, and the planner run
still starts.

#### Scenario: An order to a script bot is obeyed and the routine resumes
- **GIVEN** a bot in `SCRIPT_BOTS` with a script bound and ticking
- **WHEN** a player sends it a message that `_maybe_plan` accepts as a task
- **THEN** the script is held for that goal (`SCRIPT_HELD`) while the goal
  runs, and no script action is dispatched
- **AND** the planner run is started for the goal with that goal's id
- **AND** when the goal is terminal the hold is released and the next script
  tick dispatches the routine's action again

#### Scenario: An order through the glasses is the same order
- **GIVEN** the same bot and script
- **WHEN** the glasses route injects `text` as sender `glasses` (the same
  message a typed chat order produces)
- **THEN** the bot takes the same hold-and-run path and reaches the same state
  as for the typed chat message

#### Scenario: No orders leaves the script unchanged
- **GIVEN** a bot in `SCRIPT_BOTS` with a script bound
- **WHEN** no player message arrives
- **THEN** the script ticks exactly as before: no hold is set and the same
  action is dispatched

#### Scenario: A new order while one is running owns the hold
- **GIVEN** a script bot with an order running and holding the script
- **WHEN** a second order is accepted
- **THEN** the second goal becomes the hold's owner
- **AND** the first goal's terminal exit does NOT release the second goal's
  hold
- **AND** the script resumes only when the second goal is terminal

#### Scenario: Accepting an order is acknowledged in chat
- **GIVEN** a script bot and an accepted player order
- **WHEN** the goal is accepted
- **THEN** `api.chat` is called once with the bot's acknowledgement before the
  planner run starts

#### Scenario: A stuck goal cannot hold the script forever
- **GIVEN** a script bot whose goal has held the script for longer than
  `SCRIPT_HOLD_MAX_S` (default 600 s)
- **WHEN** the next script tick runs
- **THEN** the hold is released with a log line naming the goal, and the
  script resumes its routine
- **AND** the bound is the backstop, not the normal path

The bound is strictly "longer than": at exactly `SCRIPT_HOLD_MAX_S` the hold
still holds, and it is released on the first tick whose age is greater than the
bound. A hold with no timestamp recorded (`_script_hold_ts` missing, zero or
negative) counts as not aged and MUST NOT be released by the bound; a
timestamp in the future is likewise treated as age zero.

#### Scenario: The bound releases only a hold strictly older than it
- **GIVEN** a script bot whose hold's age is exactly `SCRIPT_HOLD_MAX_S`
- **WHEN** the next script tick runs
- **THEN** the hold still holds (`SCRIPT_HELD`) and the script does not
  dispatch
- **AND** on the first tick whose age is greater than the bound the hold is
  released and the script resumes

#### Scenario: A hold with no timestamp is never released by the bound
- **GIVEN** a script bot with a hold whose timestamp is missing, zero or
  negative
- **WHEN** the next script tick runs
- **THEN** the hold still holds (`SCRIPT_HELD`): an absent timestamp is never
  read as an ancient hold

#### Scenario: A non-script bot is unchanged
- **GIVEN** a bot not in `SCRIPT_BOTS`
- **WHEN** a player order arrives
- **THEN** it is planned and run exactly as today, with no hold and no script
  tick involved
- **AND** no order acknowledgement is posted in chat (the acknowledgement is a
  script bot's), even when the deployment sets `USE_L3_PLAN_LAYER` and the bot
  therefore reaches the same L3 acceptance site

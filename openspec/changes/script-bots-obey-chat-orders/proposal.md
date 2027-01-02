# Change: script bots obey chat orders (owner chose option 2)

## What the owner gets

A bot running a fixed script still listens to players. The owner says or types
an order to a script-mode bot ("Forge, come here", "mine some iron") in game
chat or through the glasses, and the bot does it. When the order is finished
(or fails, or times out) the bot goes back to its routine.

## Why

The glasses command route hands the order to the planning pipeline as an
ordinary chat instruction. For a bot in `SCRIPT_BOTS` the runner's script tick
keeps running every pass and never reads chat: the planner's goal is accepted,
but the static script keeps dispatching its own directives and the order is
never acted on. Observed live 2026-01-01/02 during the glasses re-measure:
the command was delivered and the bot did not move.

The owner answered a choice on 2026-01-02 06:52Z with option 2: teach scripted
bots to read chat orders, so they keep their routines AND obey the player.
Option 1 (take bots off `SCRIPT_BOTS`) and option 3 (ship as-is) were not
chosen.

## What changes

- New requirement in `bot-coded-agents`: a script bot holds its script while a
  player order runs through the planning pipeline, then resumes the routine
  when the goal is terminal (done, failed or timed out), and says so in chat
  when it takes the order.
- The same order through the glasses route produces the same result as typed
  chat (the glasses route itself is unchanged: it already calls the same
  pipeline).
- Everything else stays: a script with no orders ticks exactly as before; the
  hold mechanism, the goal identity and the release rules are the existing
  ones.

## Out of scope

- No mod jar change. Everything is in `agent/agent.py` and its tests.
- No change to `POST /api/glasses/command`, its auth, or its responses.
- No new chat parser: "what counts as an order" is the existing `_maybe_plan`
  rule (a message from a non-bot sender, not a pleasantry, accepted as a goal
  for this bot).
- No change to non-script bots.

## Impact

- `agent/agent.py`: the goal-hold release for the non-L3 / legacy paths, an
  acknowledgement on accepting an order, and a bound so a stuck goal releases
  the script.
- `agent/test_agent_script_orders.py` (new): failing-first tests for the
  scenarios.
- Live check: lead builds the image, deploys to test and sends a real order to
  Forge from the glasses route.

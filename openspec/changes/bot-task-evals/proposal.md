# Bot task evals: real survival tasks, local model vs frontier model

## Why

The owner (Slack 11-30 17:53Z, via control row `qitem-20261130175342-c304ba4f`):
"make a mod, or add to the ai player mod, some evals so they can fully benchmark
bot performance. Yesterday's playtest was not very impressive. The evals need to
use real-world conditions to evaluate how well the Minecraft bots actually
perform their tasks. Compare the bot harness with a local model against the same
harness with a frontier model."

Today nothing measures how often a bot finishes a real task. `agent-output-evals`
(open change) scores the model's *output* by replaying recorded prompts; it says
whether a plan parses and is valid, not whether the bot then got the iron
pickaxe. The 11-29 playtest showed task-level failures that only an end-to-end
run sees:

- `o3` "Go to the area that you cleared": planning declined (clarify), because
  the L3 planner gets no recalled memory (see `l3-ignores-semantic-memory`).
- `o4` goto (-1446,55,-646): subtask 1 criteria False on the first attempt
  (bot at -1454,60,-643), passed on retry.
- `o1` "mine all of the blocks on our current island": declined (clarify).

## What changes

The eval lives in this repo, extending the existing harness in
`agent/testing/` (`harness.py`, `world.py`, YAML tests). No new mod: orders,
world access and checks already go through the AI Player mod's HTTP API and
server commands, so a second mod would duplicate them.

1. **Real conditions.** A run uses one long-lived eval pod (extending the
   existing `world.py` lifecycle: TTL = run length) that loads the *test
   server's full mod set* from `minecraft-mods/test/current`, on normal terrain
   with a fixed seed, never the test or prod world; the arena is reset between
   trials inside it. The agent image and planning config match prod's
   mechanism: the eval bot reaches L3 the way prod's bots do, by being named in
   `SCRIPT_BOTS`, with the "L3 path on" startup line asserted. (`USE_L3_PLAN_LAYER`
   is optional; prod runs L3 through `SCRIPT_BOTS`.) Same digest as prod, so the
   eval measures the shipped harness, not a lab variant.
2. **Real order path.** Orders enter through the same intake as a player's
   order (the overlay `/telemetry/orders` queue that `_order_worker` drains),
   worded the way a player words them. Not `/api/directive`, which skips the
   classification and planning that failed in the playtest.
3. **Task suite.** About 12 tasks covering navigation, gathering, crafting
   chains, smelting, clearing, building, storage, following, recall of an
   earlier place, surviving a night, and vague orders. Each has a scripted
   setup (arena reset, items, time of day), the order text, a timeout and a
   world-state success check.
4. **A/B by model only.** An arm is a model tag. The bots' calls already all
   go to the llm-gateway's Ollama-shaped `/api/chat` with the profile's model
   tag; the gateway gains a route that sends tags with a provider prefix to that
   provider's API and returns the same envelope — as a per-field contract
   (`done_reason`, `eval_count` + `prompt_eval_count`, `format`→structured
   output, `model` = requested tag, `think` policy) that holds for whichever
   provider backs arm B (the frontier provider is not yet settled). Any field
   left unmapped is listed as a known non-model difference. Agent code is
   identical in both arms.
5. **Metrics.** Per trial: pass/fail, time to pass, model calls, tokens in/out,
   gateway queue wait vs inference time, and one failure reason from a fixed
   taxonomy. Per task and arm: success rate with its interval, median time,
   calls, and reason counts.
6. **Report.** A Markdown report per run, comparing arms task by task and
   mapping the playtest failures to the tasks that reproduce them.

## Constraints (owner)

- Never on `minecraft-data` prod. Eval pods only.
- The V100s hold one model: the local arm uses the loaded model
  (`qwen3.8:27b-q4_K_M` on 11-30) and records the tag it actually got.
- The frontier arm runs only after the owner has a dollar estimate and has OKed
  it; the estimate may come from the local arm's measured tokens but is a proxy
  (tokenisation differs across providers), and the hard stop prices from measured
  frontier usage. Model choice is the owner's and is not yet settled (asked
  11-30, `qitem-20261130175536-4028f461e4eb9010`).
- Heavy work is a bounded k8s Job, not on the VM or sigma-control1.

## Out of scope

Fixing what the evals find (for example giving L3 recalled memory). Those
become their own changes, with the eval task that exposed them as the
regression check.

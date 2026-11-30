# Tasks: bot task evals

Read `proposal.md` and `specs/bot-task-evals/spec.md` first. Extend
`agent/testing/` (harness.py, world.py, tests/*.yaml); don't start a parallel
harness. Every run is a bounded k8s Job, never on the VM or sigma-control1.

## 0. Design gate
- [ ] 0.1 Reviewer runs /egm-review on this change (large design); lead resolves findings.

## 1. Eval world
- [ ] 1.1 world.py: eval pod loads the test mod set from `minecraft-mods/test/current`, normal terrain, fixed seed; record mod-set hash, seed, agent digest.
- [ ] 1.2 Agent container uses the prod agent digest and prod planning env (`USE_L3_PLAN_LAYER` on); per-pod DB as today (`botmemory_test_<name>`).
- [ ] 1.3 Measure boot time of the full-mod eval pod and its memory peak; size limits from memory.peak.
- [ ] 1.4 Arena reset between trials via server commands (fill, clear, tp, time, kill drops); wipe the bot's semantic + plan memory rows for the trial DB.

## 2. Order path
- [ ] 2.1 Find (read, don't guess) how a player order enters `/telemetry/orders` in the mod; the harness enqueues the task order there as a player order.
- [ ] 2.2 Test: an injected order is drained by `_order_worker` and planned like a player order.

## 3. Model arms
- [ ] 3.1 llm-gateway: provider-prefixed tags (e.g. `openai/<model>`) route to that provider's chat API, returning the Ollama envelope incl. token counts; key from a Secret; unit tests.
- [ ] 3.2 Harness sets the arm's model tag in the eval bot's profile; records the tag served per call.
- [ ] 3.3 Spend meter from gateway token counts; hard stop at the approved budget.

## 4. Task suite (~12, player wording)
- [ ] 4.1 goto coords; chop 10 logs; mine 16 stone; mine 3 iron ore; craft stone pickaxe from nothing; smelt 3 iron; clear a 5x5x5 area; build a 5x5 hut; store items in a chest; come to me; go back to the area you cleared (prior step); survive one night.
- [ ] 4.2 Two vague orders modelled on the playtest (`o1`, `o3`) with a defined acceptable outcome.
- [ ] 4.3 Each task passes on a scripted "perfect bot" check (setup + success check sanity) before any model trial.

## 5. Metrics, reasons, report
- [ ] 5.1 Per-trial record (spec: Trial Metrics and Failure Reasons); failure reason classified from agent log markers, not by an LLM.
- [ ] 5.2 Report generator: per task x arm table, Wilson 95% interval, cost per arm, playtest mapping.

## 6. Runs
- [ ] 6.1 Pilot: 2 tasks x 2 trials, local arm; measure tokens per trial.
- [ ] 6.2 Lead sends owner the frontier dollar estimate; wait for OK.
- [ ] 6.3 Local arm full run (12 x 5).
- [ ] 6.4 Frontier arm full run (12 x 5) within the approved budget.
- [ ] 6.5 Lead verifies the report against raw logs and sends the owner the results.

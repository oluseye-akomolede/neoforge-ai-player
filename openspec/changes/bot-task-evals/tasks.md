# Tasks: bot task evals

Read `proposal.md` and `specs/bot-task-evals/spec.md` first. Extend
`agent/testing/` (harness.py, world.py, tests/*.yaml); don't start a parallel
harness. Every run is a bounded k8s Job, never on the VM or sigma-control1.

## 0. Design gate
- [ ] 0.1 Reviewer runs /egm-review on this change (large design); lead resolves findings.

## 1. Eval world
- [ ] 1.1 world.py / template: one long-lived pod per run (TTL = run length, not per-test); repoint the mod-load initContainer at `minecraft-mods/test/current` (today the template hardcodes `test/lightweight` at `pod-template.yaml:34` and `_patch_container_env` cannot change the initContainer); normal terrain, fixed seed; record mod-set hash, seed, agent digest.
- [ ] 1.2 Agent container uses the prod agent digest and the L3 mechanism prod uses: name the eval bot in `SCRIPT_BOTS` (prod routes its bots to L3 this way; `USE_L3_PLAN_LAYER` is optional). Assert the agent prints the "L3 path on" startup line for the eval bot. Per-pod DB as today (`botmemory_test_<name>`).
- [ ] 1.3 Measure boot time and memory peak of the full-mod pod; raise JVM heap (`MEMORY`) and the pod limit (`resources.limits.memory`) together from the measurement, and raise the readinessProbe budget and `_wait_mod_api` timeout (the repo's modded boot is 10-15 min; current budgets are ~230s probe and 120s API wait). Size limits from memory.peak.
- [ ] 1.4 Arena reset between trials via server commands (fill, clear, tp, time, kill drops), with a reset-verified check and a pod restart if reset fails. Isolation is by files, not DB rows: per-trial `emptyDir` for `AIBOT_PLANS_DIR` and `AIBOT_TRAJECTORY_DIR`, and a fresh agent process per trial (clears the in-process plan-memory index and semantic-memory cache); also wipe the per-trial DB's memory rows.

## 2. Order path
- [ ] 2.1 Harness submits each task order to `/telemetry/orders` as `kind=TEXT` with `params` a JSON object `{"text": ...}` (not a JSON-encoded string), targeting a non-officer eval bot, choosing a deliberate `player` identity, and checking the 200+`id` response (queue cap 20 returns 429 — never treat 429 as issued).
- [ ] 2.2 Test: an injected order is drained by `_order_worker` and reaches the L3 planner. Assert on the plan's task text, which equals the order text after the agent's `_resolve_marked_area` rewrite. This needs an order/goal correlation id on the `l3_plan_created` event (today the event carries none and lives in a 200-event ring) — a small agent change, separate from the mod.

## 3. Model arms
- [ ] 3.1a llm-gateway Ollama path (both arms): add `prompt_eval_count`, read from the upstream body and carried through the result and the shim, with a unit test. Base is gateway main `b843ddd` (= the live image), which already carries `done_reason` and `eval_count` on this path.
- [ ] 3.1b llm-gateway provider route: provider-prefixed tags (e.g. `deepseek/<model>`, `openai/<model>`) route to that provider's chat API and return the Ollama envelope as a per-field contract, independent of which provider backs arm B: `finish_reason`→`done_reason`, `usage`→`eval_count` plus a new `prompt_eval_count`, `format:"json"`→`response_format` (map, don't pass the raw string — a naive pass is a 400), `model`=requested tag (not the configured model), and an explicit `think` policy. Key from a Secret; unit tests mirroring `tests/test_shim_passthrough.py` per field; list any unmapped field as a known non-model difference.
- [ ] 3.2 Harness sets the arm's model tag in the eval bot's profile; records the tag served per call. Assert `L4_ENABLED=false` and `SKILL_AUTHOR_ENABLED=false` in both arms, so out-of-gateway provider calls (`l5.py`, `openai_brain.py`) cannot leak into a trial and escape the arm tag.
- [ ] 3.3 Spend meter from the gateway's measured frontier token counts; hard stop at the approved budget (not from the local-arm extrapolation).

## 4. Task suite (~12, player wording)
- [ ] 4.1 goto coords; chop 10 logs; mine 16 stone; mine 3 iron ore; craft stone pickaxe from nothing; smelt 3 iron; clear a 5x5x5 area; build a 5x5 hut; store items in a chest; come to me; go back to the area you cleared (prior step); survive one night.
- [ ] 4.2 Two vague orders modelled on the playtest (`o1`, `o3`) with a defined acceptable outcome.
- [ ] 4.3 Each task passes on a scripted "perfect bot" check (setup + success check sanity) before any model trial.

## 5. Metrics, reasons, report
- [ ] 5.1 Per-trial record (spec: Trial Metrics and Failure Reasons; tokens in/out depend on 3.1a); failure reason classified from agent log markers, not by an LLM.
- [ ] 5.2 Report generator: per task x arm table, Wilson 95% interval, cost per arm, playtest mapping.

## 6. Runs
- [ ] 6.1 Pilot: 2 tasks x 2 trials, local arm; measure tokens per trial.
- [ ] 6.2 Lead sends owner the frontier dollar estimate; wait for OK.
- [ ] 6.3 Local arm full run (12 x 5).
- [ ] 6.4 Frontier arm full run (12 x 5) within the approved budget.
- [ ] 6.5 Lead verifies the report against raw logs and sends the owner the results.

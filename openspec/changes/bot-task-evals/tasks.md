# Tasks: bot task evals

Read `proposal.md` and `specs/bot-task-evals/spec.md` first. Extend
`agent/testing/` (harness.py, world.py, tests/*.yaml); don't start a parallel
harness. Every run is a bounded k8s Job, never on the VM or sigma-control1.

## 0. Design gate
- [ ] 0.1 Reviewer runs /egm-review on this change (large design); lead resolves findings.

## 1. Eval world
- [x] 1.1 world.py / template: one long-lived pod per run (TTL = run length, not per-test); repoint the mod-load initContainer at `minecraft-mods/test/current` (today the template hardcodes `test/lightweight` at `pod-template.yaml:34` and `_patch_container_env` cannot change the initContainer); normal terrain, fixed seed; record mod-set hash, seed, agent digest.
- [x] 1.2 Agent container uses the prod agent digest and the L3 mechanism prod uses: name the eval bot in `SCRIPT_BOTS` (prod routes its bots to L3 this way; `USE_L3_PLAN_LAYER` is optional). Assert the agent prints the "L3 path on" startup line for the eval bot. Per-pod DB as today (`botmemory_test_<name>`).
- [ ] 1.3 Measure boot time and memory peak of the full-mod pod; raise JVM heap (`MEMORY`) and the pod limit (`resources.limits.memory`) together from the measurement, and raise the readinessProbe budget and `_wait_mod_api` timeout (the repo's modded boot is 10-15 min; current budgets are ~230s probe and 120s API wait). Size limits from memory.peak.
- [ ] 1.4 Arena reset between trials via server commands (fill, clear, tp, time, kill drops), with a reset-verified check and a pod restart if reset fails. Isolation is by files, not DB rows: per-trial `emptyDir` for `AIBOT_PLANS_DIR` and `AIBOT_TRAJECTORY_DIR`, and a fresh agent process per trial (clears the in-process plan-memory index and semantic-memory cache); also wipe the per-trial DB's memory rows.

## 2. Order path
- [x] 2.1 Harness submits each task order to `/telemetry/orders` as `kind=TEXT` with `params` a JSON object `{"text": ...}` (not a JSON-encoded string), targeting a non-officer eval bot, choosing a deliberate `player` identity, and checking the 200+`id` response (queue cap 20 returns 429 — never treat 429 as issued).
- [x] 2.2 Test: an injected order is drained by `_order_worker` and reaches the L3 planner. Assert on the plan's task text, which equals the order text after the agent's `_resolve_marked_area` rewrite. This needs an order/goal correlation id on the `l3_plan_created` event (today the event carries none and lives in a 200-event ring) — a small agent change, separate from the mod.

## 3. Model arms
- [x] 3.1a llm-gateway, Ollama path: carry `prompt_eval_count` from upstream
      through `ChatResponse` and the `/api/chat` shim. **Scoped by measurement**:
      at `b843ddd` (the rev the live pod runs) `done_reason` and `eval_count`
      are ALREADY carried (`app/main.py:343-344`, `:436-437`); only
      `prompt_eval_count` was missing. The earlier reading against `e37945e`
      was an unmerged 11-14 branch and overstated the gap — the lead corrected
      the base.
      Done at HEAD (gateway worktree `minecraft-wt-deepseek`, rebased onto
      `origin/main` `b843ddd`): `prompt_eval_count` added to `ChatResponse`;
      read via `data.get("prompt_eval_count")` in `_process`; threaded into the
      result; emitted in the shim envelope with the same "absent → 0 on the
      wire, None on the object" design as `eval_count`.
      *Test:* `tests/test_shim_passthrough.py::TestPromptEvalCount`, 4 tests.
      *Mutants that must red it, measured:* (M1) drop the envelope key → 2 red
      (`test_prompt_eval_count_is_the_upstream_value`,
      `test_the_two_counts_do_not_ride_each_other`), 11 green;
      (M2) `prompt_eval_count = eval_count` → 4 red, all of `TestPromptEvalCount`.
      **Measured**: `Ran 13 tests`, `OK`, rc=0 at the pre-OpenAI-path rev.
- [x] 3.1b llm-gateway, provider route: the OpenAI-backed L4 path answers the
      same per-field contract, **no key, no Secret, no paid call**. Done:
      `_process_openai_direct` now reads `usage.completion_tokens` →
      `eval_count`, `usage.prompt_tokens` → `prompt_eval_count`, and
      `choices[0].finish_reason` → `done_reason`; absent upstream fields stay
      `None` rather than a made-up 0.
      *Test:* `TestOpenAIProviderPath`, 5 tests, driven with a faked http
      client (translation, not connectivity).
      *Mutants that must red it, measured:* (M3) `eval_count=None` on the
      provider path → 1 red (`test_completion_tokens_reach_eval_count`);
      (M4) drop the `done_reason=finish_reason` mapping → 2 red
      (`test_finish_reason_reaches_done_reason`,
      `test_absent_usage_leaves_counts_none`).
      **Measured: `Ran 18 tests`, `OK`, rc=0** with all 9 new tests; every
      mutant restored `main.py` byte-identical (`cmp`).
      **Not done here, and named rather than implied:** the provider-prefixed
      TAG ROUTING (`deepseek/<model>` etc.), the `format:"json"` →
      `response_format` map, `model`=requested-tag, and the `think` policy are
      stated in 3.1 but NOT implemented — today the backend is chosen at import
      from whether `OPENAI_API_KEY` is set. Those remain open on 3.1 and need
      their own row against the real routing design.
- [ ] 3.2 Harness sets the arm's model tag in the eval bot's profile; records the tag served per call. Assert `L4_ENABLED=false` and `SKILL_AUTHOR_ENABLED=false` in both arms, so out-of-gateway provider calls (`l5.py`, `openai_brain.py`) cannot leak into a trial and escape the arm tag.
- [ ] 3.3 Spend meter from the gateway's measured frontier token counts; hard stop at the approved budget (not from the local-arm extrapolation).

## 4. Task suite (~12, player wording)
- [ ] 4.1 goto coords; chop 10 logs; mine 16 stone; mine 3 iron ore; craft stone pickaxe from nothing; smelt 3 iron; clear a 5x5x5 area; build a 5x5 hut; store items in a chest; come to me; go back to the area you cleared (prior step); survive one night.
- [x] 4.2 Two vague orders modelled on the playtest (`o1`, `o3`) with a defined acceptable outcome. Built in `task_suite.py`: `o3` (=return_to_box on the cleared box, order carries no coordinates) and `o1` (=mined, inventory-increase of mining drops >= MINE_MIN=16). Both pass only on the measured outcome; a clarify ends the trial as fail/cause asked_to_clarify (an eval has no player to answer).
- [ ] 4.3 Each task passes on a scripted "perfect bot" check (setup + success check sanity) before any model trial. Mechanism built: `agent/testing/probe_perfect_build.py` builds the perfect end state by RCON (fill/setblock/item) on a live pod and runs the task's own `world_state_check`; a check that fails its own perfect build is a harness bug. Ticked only when its live table shows PASS per world-check task.
- [ ] 4.4 (open question, evidence gathered 12-01) `world_check` must read where the
      L1 BUILD actually puts a hut. `buildShelter()` (`BuildBehavior.java:106`) sets the
      build origin to **2 blocks in front of the bot** (`origin =
      player.blockPosition().relative(facing, 2)`), then fills `x,z ∈ [0,4]` from that
      origin, walls at `y ∈ [0,2]`, roof at `y=3`. So the hut's centre is ~4 blocks from
      where the bot stands and 2 blocks ahead of it. `read_hut_regions()` instead samples
      a **centred ring** at the *spawn* column with `wall_y = spawn feet y` and an
      interior "above" probe at `cy+2` — off the actual hut in x/z AND one block low in y.
      build_hut smoke6: all 3 subtasks True, but the ring read **6** (need >=12).
      **MEASURED 12-01 (`probe_perfect_build.py --only build_hut`)**: a hut built
      EXACTLY as `buildShelter` does (origin = bot + 2*facing, offsets 0..4, roof +3),
      96 blocks written, anchor (0,118,0) — the centred-ring check read **7/16 ring
      solid (need >=12), 3/25 above**, verdict **FAIL: check rejects the bot's own hut**.
      That is a harness bug, now proven with numbers, not guessed. (For contrast
      `clear_area` PASSES its own perfect build: fill 125 cells -> air, check
      `satisfied: true` — so clear_area's check is correct and its smoke6 fail was a
      real bot miss, not a box mismatch.) Fix: re-anchor the hut check to the BUILD
      origin (from the directive/agent log) and read the 5x5 footprint across the wall
      height, rather than a centred single-y ring. Do NOT loosen the check without this
      anchor fix: the bot's own criteria are its self-report, not ground truth.
- [ ] 4.5 (finding, not fixed — needs the lead's call) smelt_iron's smoke6 failure is
      NOT the "COMPLETED skill returns empty {}" story. The trial record shows the bot
      SUCCEEDED (subtask1 world_state held 3/3 iron ingots, `settled True`) and the run
      ended `incomplete: no plan_close observed` after the 632s close ceiling — the plan
      never emitted a close for the smelt order, so the runner waited out its timeout.
      Swept the agent log for this order: zero `plan_close`. That is a product-behaviour
      question (why doesn't the smelt plan close?), not a one-line grader fix, so per the
      lead it is told first rather than fixed blind. Do not conflate with the empty-{}
      hypothesis until the plan-close path is traced.
- [ ] 4.6 (finding, 12-01, needs a decision) `return_to_box` is trivially passable: the
      box is centred on the spawn anchor and the runner does NOT move the bot out of it
      before the order. A bot that does nothing stays at spawn, which is inside the box,
      so `in_box_ok` returns True. This affects `return_to_cleared` AND `o3` (its vague
      twin): a "pass" there may be a free pass, not travelling the bot did. To grade real
      travel the bot must be displaced several blocks OUTSIDE the box before the order
      (the `come_to_me` task already does this for the stand-in player). Not fixed here —
      it changes the runner's setup path and needs the lead's call on whether o3/return
      should count as a travelled pass. The smoke6 `return_to_cleared` PASS is therefore
      NOT yet evidence the bot can return; treat it as unproven until displacement lands.
- [ ] 4.7 (12-01) store_in_chest perfect-build probe returned UNREAD, not a verdict: the
      probe wrote 2 RCON commands (setblock chest + item replace) but `read_chests` found
      no chest cell (`chest_stored_ok` correctly RAISES "no chest contents were read",
      never a silent pass — good). So the check's own correctness for store_in_chest is
      UNPROVEN either way; the probe's chest placement needs fixing first (likely
      `setblock` landing in a cell the read band/search does not cover, or a solid cell).
      Do not read this as "the check is wrong" — the check behaved correctly (raise, not
      pass). Retry after fixing the probe's placement.

## 5. Metrics, reasons, report
- [ ] 5.1 Per-trial record (spec: Trial Metrics and Failure Reasons; tokens in/out depend on 3.1a); failure reason classified from agent log markers, not by an LLM.
- [ ] 5.2 Report generator: per task x arm table, Wilson 95% interval, cost per arm, playtest mapping.

## 6. Runs
- [ ] 6.1 Pilot: 2 tasks x 2 trials, local arm; measure tokens per trial.
- [ ] 6.2 Lead sends owner the frontier dollar estimate; wait for OK.
- [ ] 6.3 Local arm full run (12 x 5).
- [ ] 6.4 Frontier arm full run (12 x 5) within the approved budget.
- [ ] 6.5 Lead verifies the report against raw logs and sends the owner the results.

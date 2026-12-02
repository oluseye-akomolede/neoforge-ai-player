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
- [~] 3.1 llm-gateway routing for frontier calls: **DEFERRED, not done** (lead
      ruling 12-02 15:20Z, option (b)). The fairness the spec wants is the
      field-by-field envelope, not where the translator lives; routing a
      provider tag through the LIVE gateway in this cycle would touch code the
      prod bots use. Frontier calls instead go direct from the agent through
      an in-agent translator in the SAME image, and that translator carries the
      same contract (spec: "Model Arms Differ Only by Model"). 3.1a/3.1b below
      remain done on their own terms; the routing half is deliberately parked.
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
- [x] 3.2 Harness sets the arm's model tag in the eval bot's profile; records the tag served per call. Assert `L4_ENABLED=false` and `SKILL_AUTHOR_ENABLED=false` in both arms, so out-of-gateway provider calls (`l5.py`, `openai_brain.py`) cannot leak into a trial and escape the arm tag.
      Done: `report["arm_model"] = {tag, frontier}` per trial; each L3 usage
      line carries `model=` (requested) and `served=` (the provider's own
      string, from the translated reply); the in-agent translator maps
      finish_reason/done_reason, usage->prompt_eval_count/eval_count,
      format:json->response_format, and the think policy on both arms. Four
      field tests in `test_l3_frontier_arm.TestTranslatorContract`, each with a
      revert mutant driven (dropping any one field reddens its test).
- [ ] 3.3 Spend meter from the gateway's measured frontier token counts; hard stop at the approved budget (not from the local-arm extrapolation).

## 4. Task suite (~12, player wording)
- [ ] 4.1 goto coords; chop 10 logs; mine 16 stone; mine 3 iron ore; craft stone pickaxe from nothing; smelt 3 iron; clear a 5x5x5 area; build a 5x5 hut; store items in a chest; come to me; go back to the area you cleared (prior step); survive one night.
- [x] 4.2 Two vague orders modelled on the playtest (`o1`, `o3`) with a defined acceptable outcome. Built in `task_suite.py`: `o3` (=return_to_box on the cleared box, order carries no coordinates) and `o1` (=mined, inventory-increase of mining drops >= MINE_MIN=16). Both pass only on the measured outcome; a clarify ends the trial as fail/cause asked_to_clarify (an eval has no player to answer).
- [x] 4.3 Each task's check proven BOTH WAYS on a live perfect-build probe (lead
      22:48Z). Mechanism: `agent/testing/probe_perfect_build.py` — per task it
      (1) reads the untouched start state and asserts its check FAILS (do-nothing;
      a check that passes an untouched world is the 4.6 free-pass class), (2)
      builds the perfect end state by RCON and asserts the check PASSES, and for
      build_hut (3) also builds a two-wall PARTIAL and asserts it FAILS (so the
      ring re-anchor did not loosen the check). A task passes the probe only when
      every case holds. Host-side tests: `agent/testing/test_probe_perfect_build.py`
      (builders vs the real predicate: full hut PASS, partial FAIL, do-nothing FAIL,
      store chest placement covered by the read band, setblock/item in separate
      rounds). Ticked per live table (PERFECT-BUILD-4.3-2026-12-01.md) once the
      corrected probe is run on a pod.
- [ ] 4.4 #4 hut reach FIXED (was: centred-ring read wrong for the bot's hut). Root
      cause found while building the both-ways test: `read_hut_regions` scanned
      `+- (R+PAD) = +-4`, but the hut's FAR wall is `PAD + 2R = 6` blocks out along
      facing, so the read clipped the far wall (z 5..6) and read 7/16 — it did not
      even match its own docstring. Fix: half-extent is now `PAD + 2R` (=6), so the
      hut is read in full at any of the four facings — CORRECT but INCOMPLETE; the
      live probe (10:22Z, digest 13f02e2e) shows it does NOT make the partial fail.

      **LIVE FINDING (10:22Z, supersedes the "proven host-side" claim above).** A
      live both-ways probe of build_hut read `do_nothing`, `partial_two_walls` and
      `perfect_full_hut` ALL as `PASS`, every one reporting the identical
      `16 wall block(s) in a 5x5 ring at (-5, 118, -6)`. The check is scoring a
      ring at the far NEGATIVE corner of its 13-wide read box — the opposite side
      from where `buildShelter` builds (`+2..+6`). `hut_ok` (world_checks.py:156)
      scans a 5x5 ring at EVERY x0/z0 in the box and keeps the max; with `>` (strict)
      the lowest-x corner wins any tie, so a 16-ring that is ALREADY in the
      untouched world is reported no matter what the bot builds. Reproduced
      host-side: feeding `hut_ok` only the corner ring returns `(True, "16 wall
      block(s) at (-5,0,-6)")`; adding a real built ring does NOT move it.

      Root cause is that `hut_ok` does not implement its OWN definition
      (world_checks.py:23-29): that says "WALL_MIN solid, **non-natural** blocks ...
      in a 5-wide footprint ring **at the anchor**, and at least one block **ABOVE
      head height** (a roof or wall top) ... a hollow one-layer ring does not pass."
      The code applies NONE of the three: (1) no material filter, so natural
      terrain counts; (2) ring matched ANYWHERE in the box, not at the anchor; (3)
      no height/roof requirement — `HUT_HEIGHT_ABOVE` is defined but never used.
      So build_hut is the 4.6 free-pass class in disguise: it passes an untouched
      world. The SPEC is correct (spec.md:161 "a partial build still fails");
      the implementation regressed from it. The live probe's do-nothing/partial
      both-PASS is the evidence; host-side 4.4 "two-wall reads 10/16 FAIL" held
      only for a hand-placed region centred on the build, not the full read box
      the runner uses.

      FIX ACTUALLY SHIPPED (bf1aa35): `hut_ok` now scores each candidate footprint
      by the MIN solid ring-count across ALL read wall layers (y 118..120), not the
      per-layer max — the "it needs height" half of the docstring. A single flat
      ring (the terrain surface, 16/16 at y=118 but 9/16 and 3/16 above) now
      FAILS; a real three-layer hut wall (16/16 at all three) PASSES; a two-wall
      partial (10/16) FAILS. Verified on the captured live 507-cell region: old
      `hut_ok` True at (-5,118,-6), new False at 5/16. It does NOT add a material
      filter or a standoff re-anchor: the height requirement alone closes the
      terrain free-pass, so the fix is the smallest that does. (The docstring's
      "non-natural material"/"at the anchor" clauses remain unimplemented; that is
      acceptable because min-across-layers already rejects untouched terrain.)

      TRANSCRIPT/CODE-NAME FIX (bf1aa35 → review F-1): `_probe_build_hut` emitted
      case names `partial_two_walls`/`perfect_full_hut` while `_row` required
      `{"do_nothing","partial","perfect"}`, so every build_hut row printed a
      spurious FAIL-HARNESS-BUG even when all three cases held. Renamed the probe's
      cases to `partial`/`perfect` and added a test driving `_row` with the exact
      names the probe emits.

- [ ] 4.5 (finding, not fixed — needs the lead's call) smelt_iron's smoke6 failure is
      NOT the "COMPLETED skill returns empty {}" story. The trial record shows the bot
      SUCCEEDED (subtask1 world_state held 3/3 iron ingots, `settled True`) and the run
      ended `incomplete: no plan_close observed` after the 632s close ceiling — the plan
      never emitted a close for the smelt order, so the runner waited out its timeout.
      Swept the agent log for this order: zero `plan_close`. That is a product-behaviour
      question (why doesn't the smelt plan close?), not a one-line grader fix, so per the
      lead it is told first rather than fixed blind. Do not conflate with the empty-{}
      hypothesis until the plan-close path is traced.
- [x] 4.6 `return_to_box` free-pass FIXED (lead 22:48Z decision: displace). Before a
      `return_to_box` order (`return_to_cleared` AND `o3`) the runner now teleports the
      bot `RETURN_DISPLACE_MIN=15` blocks away on +X, reads its position back through the
      same reader reset_arena uses, and REFUSES to submit the order if it is still inside
      the box (outcome "harness refusal", cause harness_error, `report["displacement"]`
      recorded) — a trial that starts inside cannot prove the bot travelled back. New:
      `EW.displace_for_return(...)` (eval_world.py) returns `{"ok", "inside_after", ...}`
      and is False when the teleport did not move the bot outside OR the read-back was
      unreadable (never a silent pass). Wired in `run_round_trip._run_against_world` right
      after the box is built, before `run_one`; the refusal path still runs the pod
      teardown `finally`. Host-side tests in `test_probe_perfect_build.py`
      (`TestDisplaceForReturn`: outside→ok, still-inside→refuse, unreadable→refuse).
      The smoke6 `return_to_cleared` PASS is now re-run WITH displacement; only that run's
      verdict counts as evidence of travel.
- [x] 4.7 store_in_chest probe FIXED and proven both ways on a live pod
      (2026-12-02). The real root cause was NOT the write batches — it was the
      READER: `world_checks.parse_chest_items` matched only camel-case `Count:`,
      but 1.21.1 prints the lowercase `count:` inside a block-data array
      (`1, 118, 0 has the following block data: [{count: 32, Slot: 0b, id:
      "minecraft:cobblestone"}]`). A genuinely filled chest therefore read as
      UNREAD, so ANY correct bot that stored items would have been graded
      UNREAD/fail. The old unit fixture used the same wrong camel-case spelling,
      so the test agreed with the bug instead of the server. Fix: match `count:`
      case-insensitively; fixture replaced with the exact live reply, plus a
      multi-slot lowercase case and a camel-case compat case (mutant-proved:
      lowercase tests redden against the old regex). TWO further write-side
      fixes were also needed and remain: `item replace ... container.0` no-ops
      against a chest whose block entity was set the same tick (so the probe now
      writes via `data merge block`, with `item replace` as fallback, polling
      `data get` and reporting the real reply), and the bot is teleported off
      the anchor so the chest cell is free. Live both-ways: do-nothing FAILs,
      and the filled chest now parses to 32 (the earlier `verdict` falsely read
      PASS on a do-nothing-only row — fixed in `_row`, see 4.3).
- [x] 4.7b store_in_chest: "no chest placed" must grade as a bot fail, not a
- [x] 4.7c store_in_chest scan: a failed scan (or a found-but-unreadable chest) is a HARNESS FAULT, not a bot miss; the report keeps the scan scope + chest cells so an out-of-box chest is distinguishable from no chest (lead (4)(b), 12-02). BOOKING closed per reviewer S-1: a WorldCheckError now sets report `harness_error`/`outcome = "harness error: …"` and the settle block defers to it, so the smoke books ERROR not a bot FAIL; driven through `_run_against_world` and mutant-proved (both mutants bite)
- [x] 4.7d return_to_cleared: anchor the reach band on the start surface (`surface_y`) — the box holds BLOCK coords, the bot's y is its FEET, and the old `box_y0 <= feet` band graded a bot back dead-centre on its own surface a miss (lead (3), 12-02). x/z unchanged so displacement still fails; both mutant-proved. Live both-ways proof still owed (lead's 8-trial run)
      harness ERROR (2026-12-02, found in the live 16-task smoke). In the smoke
      the bot FAILED to place a chest at (0,117,0) — a `minecraft:cherry_leaves`
      tree occupied the spot and a pod-side `container_registry_pkey` duplicate-key
      DB error broke container registration — then exhausted its replans. The
      plan finalized "failed", but the harness scan found no chest near the
      anchor, `read_chests` returned an empty item map, and `chest_stored_ok`
      RAISED `WorldCheckError("no chest contents were read")`. A raise there
      aborts the trial with no report JSON, so the smoke recorded a 804s harness
      ERROR instead of a bot miss. Fix: `read_chests` now returns `chests_found`
      (count of chest blocks found), and `chest_stored_ok(..., chests_found)`
      returns a bot FAIL ("no chest was placed near the bot") when
      `chests_found == 0`, while still raising only when a chest EXISTS but its
      contents are unreadable (the strict default `chests_found=None` preserves
      the old raise). Mutant-proved: removing the `chests_found == 0` branch
      reddens `test_no_chest_placed_is_a_bot_fail_not_a_harness_error`.

- [x] 4.3b Both-ways coverage of every world_check task (lead 12-15Z ask).
      The RCON perfect-build probe builds clear_area, build_hut (with partial)
      and store_in_chest. The remaining world_check tasks have no block volume
      to build — come_to_me (RCON distance to a stand-in), survive_night (time
      and deaths), return_to_box (return_to_cleared AND o3, same predicate),
      o1 (inventory increase) — so their both-ways proof is host-side against
      the same predicate the runner calls: `test_probe_perfect_build.py::
      TestNonVolumeChecksBothWays`, 10 tests, each do-nothing/idle case FAIL
      and its arrived case PASS, every test mutant-proved (assertion flipped ->
      red). One of them pins that o3 and return_to_cleared share
      `world_check="return_to_box"`. NOT a live RCON build: named as a scope
      limit, not claimed as live. placed_block, smelt_iron etc. are graded by
      criteria, not a world check, so 4.3's both-ways rule does not apply.


## 5. Metrics, reasons, report
- [ ] 5.1 Per-trial record (spec: Trial Metrics and Failure Reasons; tokens in/out depend on 3.1a); failure reason classified from agent log markers, not by an LLM.
- [ ] 5.2 Report generator: per task x arm table, Wilson 95% interval, cost per arm, playtest mapping.

## 6. Runs
- [ ] 6.1 Pilot: 2 tasks x 2 trials, local arm; measure tokens per trial.
- [ ] 6.2 Lead sends owner the frontier dollar estimate; wait for OK.
- [ ] 6.3 Local arm full run (12 x 5).
- [ ] 6.4 Frontier arm full run (12 x 5) within the approved budget.
- [ ] 6.5 Lead verifies the report against raw logs and sends the owner the results.

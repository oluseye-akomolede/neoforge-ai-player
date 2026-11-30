# Design review: `bot-task-evals` @ 2895193

Reviewer: minecraft-reviewer. Requested by the lead (row
`qitem-20261130175830-89adee410f3a3c8a`) as the design gate (task 0.1) before
any code, given the owner's timeline of build Tue-Wed and local results Thu
12-03.

**Instrument.** `/egm-review` is not in this seat's skill list, so I ran the
review as four parallel `egm:egm-design` lenses (order path, trial isolation,
pod feasibility, gateway route) and synthesised them myself. Two of the four
could not read the change: they were pointed at `/home/sigmastrain/minecraft/`
(the main checkout) where `openspec/changes/bot-task-evals` does not exist, and
fell back to code only. **Every spec-level claim below I re-derived against
`git show 2895193:openspec/changes/bot-task-evals/...` directly.** Code
citations are at `2895193` (agent repo) and `b843ddd` (llm-gateway) unless
noted. Where a lens cited only main-tree line numbers I did not re-pin, I say
"unverified".

Verdict up front: **the design is buildable, but not as written.** Three
must-fixes change task text before the builder starts; none is a redesign.

---

## MUST-FIX before build

### M-1. Plan-memory isolation is not achieved by task 1.4 as written [blocker]

Spec "Trials Are Independent": *"trial 2 has no stored plan or memory from
trial 1."* Task 1.4: *"wipe the bot's semantic + plan memory **rows** for the
trial DB."*

Plan memory is **file-based, not DB rows.** Verified at 2895193:

- `agent/plan_memory.py:88` — the index is built from
  `plan_store.ARCHIVE.glob("*.json")` (newest-wins per `(bot, normalised task)`,
  `:102`); `record()` (`:183`) appends to that dict; nothing persists it except
  those files.
- `agent/plan_store.py:27` — root is `$AIBOT_PLANS_DIR` (default `./agent_plans`);
  layout `<bot>_current.json` + `archive/`.
- Completed plans are recorded at `agent/plan_orchestrator.py:483-485`.
- `agent/testing/world.py:90-105` — `create_test_db` only does
  `DROP DATABASE`/`CREATE DATABASE`; it touches no files.

So a DB-row wipe leaves `agent_plans/archive/*.json` in place, and trial 2's
`lookup()` rebuilds the same template from disk. Worse, trials of one task
differ only in seed/number, which normalise away — the replay will match.
Also survives a row wipe: `plan_memory._index` in the running process (no reset
hook exists, `plan_memory.py:45,133`) and `SemanticMemory._cache`
(`semantic_memory.py:37`, cleared only on reconnect).

**Fix.** Task 1.4 must, per trial: remove `$AIBOT_PLANS_DIR/archive/*` and
`$AIBOT_PLANS_DIR/*_current.json` for the eval bot(s), set `AIBOT_PLANS_DIR`
(and `AIBOT_TRAJECTORY_DIR`) to a per-trial `emptyDir`, and start a fresh agent
process per trial (which also clears both caches). The spec's "isolated from
the live bots" needs a stated mechanism: the eval pod sets those env vars to a
pod-local path, or the claim is unbacked (the template mounts no agent volume,
`pod-template.yaml` agent container has no volumes).

### M-2. The order-path env requirement is inverted: prod does **not** set the L3 flag [blocker for the "measures the shipped harness" claim]

Proposal §1 and spec "Eval Worlds Use Real Conditions": *"`USE_L3_PLAN_LAYER`
on, same as prod."*

Verified false for prod. `agent/config.py:172`:
`USE_L3_PLAN_LAYER = os.getenv("USE_L3_PLAN_LAYER", "false")...` — **default
false**, commented "Default off so prod aibot-agent keeps its proven behavior."
Only the **test** template sets it true (`agent/testing/pod-template.yaml:157`).
The L3 path requires it or a `SCRIPT_BOTS` entry (`agent/planner.py:335-350`).

Consequence: if the eval pod does not inherit `USE_L3_PLAN_LAYER=true` (or list
the eval bot in `SCRIPT_BOTS`), every `kind=TEXT` order is refused at
`agent/agent.py:5973-5981` with a FAILED "L3 plan layer disabled" status, and
the whole run measures nothing. The eval is *supposed* to measure the L3 path;
that is the point. The spec must own the requirement (`USE_L3_PLAN_LAYER=true`
or `SCRIPT_BOTS`) **and** a startup-log assertion
(`agent.py:600-602` prints "L3 path on: …"), and the wording should say "as the
test agent", not "as prod". Correct the proposal sentence.

### M-3. "Only the model differs" does not hold at the gateway today — five contract fields [blocker for arm B]

Spec "Model Arms Differ Only by Model" + task 3.1 ("route provider-prefixed tags
… returning the Ollama envelope incl. token counts"). Verified at `b843ddd`:

- **`done_reason` never set on the OpenAI path.** `_process_openai_direct`
  (`app/main.py:238-283`) builds `ChatResponse` with no `done_reason` and no
  `usage`; `finish_reason` from OpenAI is never read. The shim then emits
  `"done_reason": None` (`:437`). The agent's `TruncatedAnswer` guard tests
  `done_reason == "length"` (`agent/config.py` / `l3_planner.py`), so on the
  frontier arm it can **never fire** — a truncation the local arm reports is
  read as "no opinion" on the frontier arm. That is a harness difference, not a
  model difference.
- **`eval_count` is `None → 0`** on the OpenAI path (`:436`), and there is no
  `prompt_eval_count` in the envelope at all — so task 5.1's "tokens in and
  out" has no source on either arm, and the frontier dollar estimate
  (task 6.2 / spec "Frontier Spend Is Approved First") has no measured basis.
- **`model` is `OPENAI_MODEL`**, the configured model, not the requested tag
  (`:275`). Spec scenario "records the model tag the gateway actually served"
  would record the wrong value.
- **`format` (JSON mode).** The agent sends `format:"json"` at 7+ sites
  (`brain.py`, `planner.py`, `l3_planner.py`). On the OpenAI path `format` is
  dropped by the options allow-list (`:254`); a naive pass-through of the
  Ollama string `"json"` into OpenAI `response_format` (which wants an object)
  is a 400. Needs explicit mapping to `response_format` and a stated residual
  (grammar-constrained vs "usually valid JSON").
- **`think`** is not in the shim model, so it is dropped before the internal
  request; fine while `AIBOT_LLM_THINK` stays false, but must be a stated
  policy for frontier tags.

**Fix.** Task 3.1 is not "route and return the envelope"; it is a per-field
contract with unit tests (mirror `tests/test_shim_passthrough.py`) covering
`finish_reason→done_reason`, `usage→eval_count`+new `prompt_eval_count`,
`format→response_format`, `model=requested tag`, `think` policy. The spec must
list any field left unmapped as a known non-model difference, so a frontier
result is not misread as "the frontier model is worse". Token comparability:
OpenAI and Qwen tokenize differently; "dollars from local tokens" is a proxy,
which is fine **only if the spec says it is a proxy** and task 3.3 prices the
hard stop from gateway-measured OpenAI usage, not the extrapolation.

---

## NOTE FOR BUILD (resolve during build, not blockers)

- **N-1. Pod lifecycle contradicts the tasks.** `harness.py:233-387` creates
  and destroys a world **per test file** (`create_world`/`wait_ready`/
  `destroy_world` in `finally`); `world.py:16` TTL 1800 s. Proposal calls it an
  "ephemeral pod (existing world.py lifecycle)", but task 1.4's arena reset
  (fill/clear/tp/time) only makes sense in one **long-lived** pod. Pick one:
  recommend **one long-lived pod per run, arena-reset between trials**, TTL set
  to the run length, plus a reset-verified check and restart-on-reset-failure.
  That removes N×boot from the cost model. State it in the spec so 1.1-1.4 are
  coherent.
- **N-2. Full-modset boot is unproven and the template points at the wrong
  bucket.** `pod-template.yaml:34` sets `MINIO_BUCKET_PATH=minecraft-mods/test/lightweight`;
  `world.py:_patch_container_env` (`:79-87`) only overrides env on the
  `mc-server` container, so nothing in the harness can repoint the initContainer
  at `test/current`. Repo's own modded-boot figure is "10-15 minutes"
  (`agent/agent.py:5995`). Readiness budget today: probe ≈ initialDelay 60 +
  period 10×18 = 230 s (`pod-template.yaml:128-139`), and
  `_wait_mod_api(timeout=120)` (`harness.py:255`) — both too short for a
  321-jar boot. Task 1.3 (measure boot + memory peak) is genuinely needed; it
  must also note `MEMORY=2G` (JVM heap) and the pod limit (3Gi) are two numbers
  to raise together. A 321-jar server will not fit 2G. 1.1 must add a template /
  world.py path for `test/current`.
- **N-3. Order path is right but "like a player" needs pinning.** A real
  player's free-text order is overlay packet → `OrderStore.submit(..., "TEXT",
  ...)` (`OverlayNetwork.java:446`, `OverlayScreen.java:1802-1806`); the HTTP
  route calls the same store (`HttpApiServer.java:1839-1840`). So a harness
  **can** submit with no mod change: POST `/telemetry/orders` with
  `bot`, `kind:"TEXT"`, `params` as an **object** `{"text": ...}` (not a
  JSON-encoded string — `HttpApiServer.java:1825-1836` handles the primitive
  case differently), `player` (defaults `"api"` — choose a deliberate eval
  identity), and `X-Api-Key` when the mod key is set. Edges to state:
  - "like a player order" must mean **free-text**; typed overlay orders bypass
    the planner (`agent/agent.py:5958-5972`). Say so in the spec.
  - The eval bot must be a **non-officer** (no `squad_members`), else TEXT fans
    out via `_run_squad_partition` (`:5939-5946`), not one plan.
  - Queue cap is 20 (`OrderStore.java:42,60`) → 429 "order queue full"; the
    harness must check for 200 + `id`, not fire-and-forget.
  - Post-submit the text is rewritten by `_resolve_marked_area`
    (`agent.py:5949`) before the planner — any assertion on the plan's task
    text must compare the rewritten text.
- **N-4. Task 2.2's assertion has no order-correlated marker.** The bot log
  proves the TEXT branch was taken (`agent.py:5982` prints the order id+text)
  but does not prove a planner call. Structured `l3_plan_created` etc. exist
  (`shared_state.push_event`) but carry **no order id** and live in a 200-event
  ring (`dashboard/state.py`). To assert "classified and planned" you need an
  order/goal correlation id on the event — a small **agent** change, so "no mod
  change" ≠ "no change". Task 2.2 should name the exact marker it asserts on;
  as written it is unbacked.

## NO ACTION / accept as-is

- Tool/function calling, images, `num_ctx`, streaming are **not** used by the
  agent (no `tools`/`images`/stream hits in `agent/`), so those provider
  divergences are not live. The gateway returns 400 on stream today, matching.
- `l5.py` (DeepSeek direct) and `openai_brain.py`/`skill_author.py` call
  providers **outside** the gateway. If they can fire mid-trial they escape the
  arm tag and task 5.1's metrics. Cheap guard: assert `L4_ENABLED=false`,
  `SKILL_AUTHOR_ENABLED=false` in the eval config (task 3.2).

---

## Overall

Sound enough to build Tuesday **after M-1, M-2, M-3 are written into the spec
and tasks**. M-2 is a one-line correction with a real failure mode; M-1 and M-3
are "the isolation and the arm are not what the task says they are" — both
cheap to fix in text and expensive to discover on Thursday. N-1 decides the pod
model and should be settled before 1.1. Nothing here needs the owner; all five
are design/spec edits the lead can resolve.

This review file is committed on branch `reviewer-bot-task-evals-11-30` (off
`origin/main` @ 2895193), **not** main. Suggested spec/task deltas for M-1, M-2,
M-3, N-1 follow as a separate commit on the same branch if the lead wants them
applied rather than just described.

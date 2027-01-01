# L3 Spec-Driven Planning Specification

## Purpose
Defines how the agent (L2) drives the LLM (L3) to plan and then execute bot tasks one subtask at a time, with a persisted plan file as the single source of truth. Splits LLM work into a one-time Phase 1 (planning) and a repeating Phase 2 (per-subtask execution). Applies to all bots: Axiom, Forge, Mystic, Scout, Tiller.

## Requirements

### Requirement: Stateless L3, L2 Owns Plan State
L3 (Ollama LLM via llm-gateway) MUST be stateless. L2 (the agent process per bot) MUST own all plan state. Plan progress is read from / written to the plan file before and after every state transition.

#### Scenario: L3 never tracks its own progress
- GIVEN a bot executing subtask 2 of 5
- WHEN L3 is called for Phase 2 (execution)
- THEN the prompt provides the full plan + the current subtask explicitly
- AND L3 is never asked to "decide which subtask is next" or "track which is done"

### Requirement: Plan File Location and Lifecycle

Each bot MUST have at most one active plan file at:
`agent_plans/{bot_name}_current.json`

Examples:
- `agent_plans/forge_current.json`
- `agent_plans/tiller_current.json`
- `agent_plans/scout_current.json`

A plan MUST be written to disk before any Phase 2 call, and any prior
`_current.json` for that bot MUST be overwritten. A plan reaching a terminal
state MUST be archived to `agent_plans/archive/{bot_name}_{timestamp}.json`,
after which no `_current` file exists for that bot. The terminal states are
`complete`, `failed`, and `cancelled`. A plan that never executed because the
planning step declined MUST still be written and archived, so the decline is
visible rather than vanishing.

#### Scenario: Plan written on Phase 1 completion
- GIVEN a bot receives a new task
- WHEN Phase 1 generates a valid plan
- THEN the plan is written to disk before any Phase 2 call
- AND any prior `_current.json` for that bot is overwritten

#### Scenario: Plan archived on completion
- GIVEN a bot's plan reaches `status = complete`
- WHEN the final subtask criterion is met
- THEN the file is moved to `agent_plans/archive/{bot_name}_{timestamp}.json`
- AND no `_current` file exists for that bot

#### Scenario: Plan archived on abandonment
- GIVEN a bot's plan is marked failed or cancelled
- WHEN cleanup runs
- THEN the file is moved to `agent_plans/archive/{bot_name}_{timestamp}.json` with `status = failed` or `status = cancelled`

#### Scenario: Declined plan is archived
- GIVEN a planning step that declined
- WHEN the plan is finalized
- THEN a failed plan carrying the decline is written and archived
- AND no subtask was ever dispatched

### Requirement: Plan JSON Schema

Plan files MUST conform to this schema:

```json
{
  "task": "string — original task text",
  "bot": "string — bot name (forge, tiller, etc.)",
  "created_at": "ISO8601 timestamp",
  "status": "planning | executing | complete | failed | cancelled",
  "subtasks": [
    {
      "id": "integer — 1-indexed",
      "description": "string — what this subtask accomplishes",
      "criteria": "string — explicit observable completion condition",
      "status": "pending | executing | complete | failed",
      "directives": ["array of directives emitted for this subtask"],
      "attempts": 0,
      "error": null
    }
  ],
  "current_subtask_id": 1,
  "meta": "object — free-form execution metadata (optional, defaults to {})"
}
```

`meta` carries values captured at plan creation that criteria evaluation
needs later. Known keys: `kills_at_start` (int — the bot's lifetime
`mob_kills` stat when the plan was created; baseline for kill-count
criteria).

`complete`, `failed`, and `cancelled` are terminal statuses. `cancelled` is
distinct from `complete`: a cancelled plan stopped short of its subtasks.

`meta` MAY additionally carry:

| key | type | meaning |
|---|---|---|
| `declined` | `clarify` \| `refuse` | the planning step declined instead of planning |
| `reason` | string | the short reason the bot spoke to the player |
| `unfinished_subtasks` | string | ids of subtasks not `complete` when the plan was failed at finalize |

#### Scenario: A written plan conforms to the schema

- **GIVEN** a bot that has just planned a task
- **WHEN** the plan file is read back
- **THEN** it carries `task`, `bot`, `created_at`, `status`, `subtasks`, and `current_subtask_id`
- **AND** each subtask carries `id`, `description`, `criteria`, `status`, `directives`, `attempts`, and `error`

#### Scenario: Kill baseline is captured at creation

- **GIVEN** a plan created for a bot with `mob_kills = 57`
- **WHEN** the plan file is written
- **THEN** `meta.kills_at_start` is 57

#### Scenario: Cancelled plan is valid and terminal

- **GIVEN** a plan cancelled by a stop
- **WHEN** the plan file is read back
- **THEN** its status is `cancelled`
- **AND** it is treated as terminal, not as an incomplete execution

#### Scenario: Declined plan preserves its reason

- **GIVEN** a plan whose planning step returned `refuse`
- **WHEN** the plan file is read back
- **THEN** its status is `failed`
- **AND** its metadata carries the decline kind and the reason the bot spoke

### Requirement: Phase 1 — Planning Call
L2 MUST call L3 once at task receipt with a planning prompt. The prompt MUST instruct L3 to:
- Decompose the task into ordered, atomic subtasks
- Define an explicit, observable completion criterion per subtask
- Prefer the machine-checkable criteria forms: "inventory has N item",
  "bot at (x, y, z)", "bot in dimension D", "killed N enemies",
  "block at (x,y,z) is B" — free-text criteria cannot be verified
- Cover EVERY action clause of the task (prepare AND travel AND fight ⇒
  all three appear as subtasks; trailing clauses MUST NOT be dropped)
- Treat non-primary dimensions (anything beyond overworld/nether/end) as
  special-purpose: do not stage work there unless the task names them
- Output ONLY valid JSON matching the plan schema (no prose, no fences)
- Keep each subtask small enough to map to 1–3 directives maximum
- Respect bot persona

#### Scenario: Planning call labeling
- GIVEN a bot initiating Phase 1
- WHEN the L3 call is made
- THEN the gateway client label is `aibot-agent:{bot_name}:PLAN`
- AND the log line at INFO is `[{bot_name}] L3 PLAN call — task: <truncated_text>`

### Requirement: Phase 2 — Execution Call

For each pending subtask, L2 MUST call L3 with an execution prompt providing:
- The full plan (so L3 has whole-task context)
- ONLY the current subtask (focused execution)
- Current world-state summary (inventory, position, nearby entities, etc.)
- The previous error if this is a retry

L3's output for Phase 2 MUST be one or more directives in the existing directive
format.

#### Scenario: Execution prompt is scoped to the current subtask
- GIVEN a bot executing subtask 3 of 5
- WHEN Phase 2 is called
- THEN the prompt contains the full plan
- AND it contains only subtask 3 as the work to do
- AND it contains the current world-state summary

#### Scenario: Retry carries the previous error
- GIVEN a subtask retrying after a failed attempt
- WHEN Phase 2 is called for it
- THEN the prompt includes the previous attempt's error

#### Scenario: Execution returns directives in the existing format
- GIVEN a Phase 2 call for a pending subtask
- WHEN L3 responds
- THEN the response is one or more directives in the existing directive format

### Requirement: Directive Normalization
Before dispatching a Phase 2 directive, L2 MUST normalize it (translation
only — no judgment):
- Uppercase `kind` and resolve known aliases: `EQUIP` → `EQUIP_ALL`
  (there is no per-item equip directive; the mod exposes bulk equip only)
- Canonicalize COMBAT targets through the mob-synonym table (e.g.
  `minecraft:pig_zombie` / `zombie_pigman` → `minecraft:zombified_piglin`,
  `wither_boss` → `wither`, `snowman` → `snow_golem`,
  `villager_golem` → `iron_golem`)
- A `kind` outside the known vocabulary MUST be surfaced to the retry
  prompt as `unknown_kind:<KIND>` so L3 can correct it, rather than
  failing silently
- A directive whose `kind` is still outside the known vocabulary after alias
  resolution MUST NOT be dispatched. The attempt fails with error
  `unknown_kind:<KIND>`. This holds whether the unknown kind was detected
  locally or flagged by l2-mcp; l2-mcp's fail-open rule applies only when
  l2-mcp is unreachable, never to a directive it has flagged.

#### Scenario: Invented EQUIP directive
- GIVEN L3 emits `{"kind": "EQUIP", "target": "armor_set"}`
- WHEN L2 normalizes the directive
- THEN it dispatches as `EQUIP_ALL` via the mod's bulk-equip endpoint
- AND the subtask does not burn an attempt on an unknown kind

#### Scenario: Renamed mob id
- GIVEN L3 emits `{"kind": "COMBAT", "target": "minecraft:pig_zombie"}`
- WHEN L2 normalizes the directive
- THEN the target is rewritten to `minecraft:zombified_piglin`

#### Scenario: Execution call labeling
- GIVEN a bot executing subtask N of M
- WHEN the L3 call is made
- THEN the gateway client label is `aibot-agent:{bot_name}:EXEC`
- AND the log line at INFO is `[{bot_name}] L3 EXEC call — subtask N/M`

#### Scenario: Invented kind is not dispatched (TEST 2026-11-13)
- GIVEN L3 emits `{"kind": "SEARCH_AND_STORE"}` and SEARCH_AND_STORE is not a
  known directive kind or alias
- WHEN the attempt is prepared for dispatch
- THEN no directive is sent to the mod
- AND the attempt fails with error `unknown_kind:SEARCH_AND_STORE`
- AND the next exec call for that subtask receives that error as `previous_error`

#### Scenario: l2-mcp flag is honoured
- GIVEN l2-mcp is reachable and returns the flag `unknown_kind:<KIND>` for a directive
- WHEN the attempt is prepared for dispatch
- THEN that directive is not dispatched and the attempt fails with `unknown_kind:<KIND>`

### Requirement: Subtask Lifecycle State Machine
L2 MUST drive subtasks through this state machine:

```
pending → executing → (complete | failed)
failed (attempts < MAX_ATTEMPTS) → pending (retry)
failed (attempts >= MAX_ATTEMPTS) → triggers replan
```

`MAX_ATTEMPTS` defaults to 3.

#### Scenario: Successful subtask flow
- GIVEN subtask 2 status=pending
- WHEN Phase 2 runs and L1 reports completion meeting the criterion
- THEN subtask 2 transitions pending → executing → complete
- AND `current_subtask_id` advances to 3
- AND the plan file is rewritten

#### Scenario: Retry on failure
- GIVEN subtask 2 status=pending, attempts=0
- WHEN L1 reports failure
- THEN subtask 2 transitions pending → executing → failed
- AND attempts increments to 1
- AND if attempts < MAX_ATTEMPTS, status flips back to pending for retry

### Requirement: Replan on Repeated Failure

When a subtask has failed MAX_ATTEMPTS times, L2 MUST call L3 with a replan
prompt providing the failed subtask plus the accumulated error.

A replan MAY change the subtask's description and approach but MUST NOT change
its completion criterion: L2 carries the original criterion through the splice
verbatim, with one evidence-gated exception — if the original criterion is
provably impossible (it targets a position outside the generated world) and the
replacement is not, the replacement MAY be accepted, and only an explicit
"keep original" escalation reply blocks it.

The spliced subtask replaces the failed subtask in place, preserving the
subtask `id`. The number of replans is tracked per subtask and bounded: once a
subtask has exhausted `MAX_REPLANS_PER_SUBTASK` replans, the plan is marked
`failed`.

#### Scenario: Replan splices new subtask
- GIVEN subtask 2 has failed and replans=0
- WHEN L2 calls L3 with the replan prompt
- THEN L3 returns a single replacement subtask object
- AND L2 validates it (schema valid, same id)
- AND L2 replaces subtask 2 in-place at the same `id`, restoring the ORIGINAL criteria string
- AND the replacement's replan count is the failed subtask's count plus one

#### Scenario: Replan attempts to weaken criteria
- GIVEN subtask 4 with criterion "killed 200 enemies" has failed
- WHEN L3's replacement subtask carries criterion "dispatched 200 hostile entities"
- THEN L2 keeps "killed 200 enemies" as the spliced subtask's criterion
- AND logs the rejected rewrite

#### Scenario: Replan refused
- GIVEN L3's replan response is invalid or fails schema validation
- WHEN L2 attempts to splice
- THEN the plan is marked `status = failed`

#### Scenario: Replans are bounded
- GIVEN a subtask that has already been replanned MAX_REPLANS_PER_SUBTASK times
- WHEN the subtask fails again
- THEN L2 does NOT replan again
- AND the plan is marked `status = failed`

### Requirement: Criteria Evaluation Strategies

L2 MUST evaluate subtask completion criteria by trying these strategies in this
order, stopping at the first that returns a verdict:

1. **Deterministic world-state query** — if the criterion is structural (e.g.
   "block placed at X,Y,Z", "inventory has 16 wheat", "bot in dimension D"),
   L2 queries world state via the mod API directly. Compound criteria joined by
   AND/&& MUST be split and EVERY clause evaluated: any checkable clause failing
   fails the criterion; all clauses checkable and passing passes it; anything
   less abstains to the later strategies.
2. **Kill-stat delta** — if the criterion names a kill count, L2 compares the
   bot's current `mob_kills` stat against `plan.meta["kills_at_start"]`;
   satisfied iff `current − baseline ≥ target`. If no baseline was captured,
   the strategy MUST report not-satisfied with the lifetime count in the reason
   rather than defer to LLM judgment. If the mod does not expose the stat, the
   strategy abstains.
3. **L1 result check** — L1 directive returns a result with status / context;
   L2 checks the result string against the criterion heuristically.
4. **L3 evaluation fallback** — if none of (1)–(3) is conclusive, L2 calls L3
   with criterion + evidence and asks for a boolean.

If no strategy decides, the evaluation returns `inconclusive` and the subtask is
NOT treated as complete.

The evaluator returns, alongside the verdict, the name of the strategy that
decided it. The strategy names are `world_state`, `kill_stat`, `result_text`,
`l3_fallback`, and `inconclusive`.

#### Scenario: Inventory check (strategy 1)
- GIVEN a subtask with criterion "inventory has 16 wheat"
- WHEN L2 queries the mod API for the bot's inventory
- THEN if wheat count >= 16, the subtask is marked complete without an L3 call
- AND the deciding strategy is reported as `world_state`

#### Scenario: Position check (strategy 1)
- GIVEN a subtask with criterion "bot at (100, 64, -200)"
- WHEN L2 queries the bot's position
- THEN strategy 1 evaluates immediately

#### Scenario: Kill-count check (strategy 2)
- GIVEN a plan with `meta.kills_at_start = 57` and a subtask with criterion "killed 200 enemies"
- WHEN L2 queries the bot's kill stat and reads `mob_kills = 260`
- THEN the delta is 203 >= 200 and the subtask is marked complete without an L3 call
- AND the deciding strategy is reported as `kill_stat`

#### Scenario: Kill-count check without baseline
- GIVEN a plan whose `meta` lacks `kills_at_start` and a subtask with criterion "killed 200 enemies"
- WHEN L2 queries the kill stat
- THEN the strategy returns NOT satisfied with the lifetime count in the reason
- AND does NOT fall through to L3 judgment

#### Scenario: Kill strategy runs before result-text
- GIVEN a subtask whose criterion names a kill count AND whose last L1 result text also contains a matching number
- WHEN L2 evaluates the criterion
- THEN the kill-stat strategy decides, not the result-text heuristic
- AND the deciding strategy is `kill_stat`

#### Scenario: No strategy decides
- GIVEN a subtask whose criterion no strategy can resolve and no model is available
- WHEN L2 evaluates the criterion
- THEN the result is NOT satisfied
- AND the deciding strategy is reported as `inconclusive`

#### Scenario: L3 fallback (strategy 4)
- GIVEN a subtask with criterion "the structure looks well-built"
- WHEN no earlier strategy can decide
- THEN L2 calls L3 with `{criterion, evidence, world_state_summary}`
- AND L3 returns `{satisfied: bool, reason: str}`
- AND the deciding strategy is `l3_fallback`

### Requirement: Bot Persona in Prompts

Phase 1 and Phase 2 prompts MUST include the bot's persona context:

- **Axiom** — generalist; plans flexibly across any task domain
- **Forge** — builder; plans in terms of materials, coordinates, construction sequences
- **Mystic** — mage; plans around enchantments, potions, magical resources
- **Scout** — explorer; plans in terms of movement, mapping, resource discovery
- **Tiller** — farmer; plans around crop cycles, soil, water, harvest sequences

A bot name with no matching persona MUST fall back to the generalist persona
rather than fail the call.

#### Scenario: Persona is included for a known bot
- GIVEN a planning call for a bot named Forge
- WHEN the prompt is built
- THEN it includes Forge's builder persona context

#### Scenario: Unknown bot name falls back to generalist
- GIVEN a planning call for a bot name not in the persona map
- WHEN the prompt is built
- THEN the generalist persona is used
- AND the call is not failed for lack of a persona

### Requirement: ollama_lock / Gateway Compatibility
The two-phase pattern adds one extra LLM call per task (planning) + extra per-subtask calls. The existing global `ollama_lock` (or its replacement, llm-gateway priority queue) already serializes GPU access. The plan layer MUST rely on that existing serialization and MUST NOT add a separate GPU lock.

#### Scenario: Concurrent bots share gateway
- GIVEN Forge and Tiller both have active plans
- WHEN both make Phase 2 calls simultaneously
- THEN llm-gateway queues them at priority=3 (specialist L3 lane)
- AND they are serialized through MAX_INFLIGHT

### Requirement: Dashboard Visibility
Plan files MUST be servable to the React dashboard via the agent's HTTP API:

| Method | Path | Returns |
|---|---|---|
| GET | /api/plans | List of all active plans (`_current.json` files) — `[{bot, status, subtask_count, current_subtask_id, current_subtask_desc, current_attempts}]` |
| GET | /api/plans/{bot} | Full plan JSON for a specific bot |
| GET | /api/plans/archive | Recent archived plans (default 50) |

#### Scenario: Dashboard surfaces active plans
- GIVEN three bots with active plans
- WHEN the dashboard polls `/api/plans`
- THEN it receives a 3-row summary suitable for a list/progress view

### Requirement: Plan-Aware Planning Entry Points

The plan layer's Phase 1 and Phase 2 calls MUST be exposed as
`plan_task()` and `execute_subtask()` (agent-side), and the L3 client must
expose the matching calls for planning, per-subtask execution, and replanning.

The legacy single-shot `decompose()` and `orchestrate()` entry points MUST NOT
be the plan-aware path: they remain in their original modules
(`agent/planner.py`, `agent/openai_brain.py`) and are not rewritten to call
`plan_task()`. Any code that still calls them is on the pre-plan path.

#### Scenario: Plan layer drives through plan_task/execute_subtask
- GIVEN a bot receiving a task with the L3 plan layer enabled
- WHEN the task is planned and executed
- THEN the planning call is `plan_task` and each subtask call is `execute_subtask`
- AND the single-shot `decompose`/`orchestrate` path is not used

#### Scenario: Legacy entry points are not the plan layer
- GIVEN the pre-plan single-shot path
- WHEN it is invoked
- THEN it does not read or write a plan file
- AND it does not go through `plan_task`/`execute_subtask`

### Requirement: Chat Is Answered, Not Planned

A player chat message addressed to a bot MUST first be classified as conversation
or order. A conversational message SHALL be answered in the bot's persona and
sent to server chat, and MUST NOT start a plan.

Classification MUST default to `task` on any error, timeout, or unrecognised
reply, so an order is never silently dropped.

#### Scenario: Character question is answered without a plan

- **WHEN** a player says "Mystic, who are you?"
- **THEN** the bot replies in server chat in its persona
- **AND** no plan file is written and no subtask is dispatched
- **AND** the agent log shows the message was handled on the conversation path

#### Scenario: A message that opens with a greeting is not discarded

- **WHEN** a player says "Hi Mystic! Who are you?"
- **THEN** the message is classified and answered on the conversation path
- **AND** it is not dropped merely because it begins with a greeting
- **AND** a message that is *only* a greeting or acknowledgement may be ignored,
  and any ignored message is logged so the drop is visible

#### Scenario: An instruction still plans

- **WHEN** a player says "Scout, gather 4 oak logs"
- **THEN** the message is classified as a task
- **AND** the plan layer runs exactly as it did before this change

#### Scenario: Classifier failure does not swallow an order

- **GIVEN** the classifier call errors or returns an unrecognised kind
- **WHEN** a player addresses the bot
- **THEN** the message is treated as a task
- **AND** the bot does not answer with a conversational reply instead of acting

### Requirement: Stop Cancels a Running Plan

A stop signal SHALL abort the bot's running plan. The plan MUST be finalized
`cancelled` — never `complete` — and the bot SHALL confirm in chat.

The abort is delivered by a per-run cancellation signal that the plan layer
checks between subtasks, before each subtask attempt, after the per-subtask
planning call returns, and before each directive is dispatched. Checking only at
the attempt boundary is not sufficient: a stop that lands while a long L3 call or
an earlier directive is in flight is set after that check, and any directive the
attempt produces would otherwise still be sent. Clearing plan state on the
agent's main thread is not sufficient on its own, because the plan runs on a
separate thread.

#### Scenario: Stop during a running plan

- **GIVEN** a bot is executing a multi-subtask plan
- **WHEN** a player says "stop"
- **THEN** the orchestrator aborts before dispatching the next subtask
- **AND** the plan is finalized `cancelled`
- **AND** the bot says "Stopping." in chat
- **AND** the plan is not reported `complete`

#### Scenario: Stop during a subtask's planning call is not overtaken by its directives

- **GIVEN** a bot is executing a subtask and its plan-time L3 call is in flight
- **WHEN** a player says "stop" before that call returns
- **THEN** none of the directives the call returns are dispatched
- **AND** the plan is finalized `cancelled`, not `complete`

#### Scenario: Stop does not lose a signal that arrives before the plan thread is listening

- **GIVEN** a stop or reset arrives in the window after the plan thread is
  started but before it publishes its cancellation signal
- **WHEN** the plan thread publishes the signal
- **THEN** it observes the stop and does not dispatch a subtask

#### Scenario: Reset cancels a running plan

- **GIVEN** a bot is executing a plan
- **WHEN** the bot's state is reset
- **THEN** the running plan is cancelled by the same signal as a stop

#### Scenario: Stop with no plan running is harmless

- **GIVEN** a bot has no plan executing
- **WHEN** a player says "stop"
- **THEN** the bot acknowledges and no plan is created or finalized

### Requirement: Clarify or Refuse Instead of Inventing

The planning step MAY return a clarification or refusal instead of a plan. When it
does, the bot SHALL say the reason in server chat and MUST NOT dispatch any
subtask, and the plan SHALL be recorded as failed with the decline preserved.

The planning prompt MUST state that declining is required rather than substituting
a different, doable-sounding task; a plausible substitution is not an acceptable
plan.

#### An order with a determinate subject is acted on, not questioned

A task is **answerable** when its subject is determinate — there is a kind of
thing to act on — even if it states no bound or names a place the bot cannot
delineate. For an answerable task the bot MUST choose a finite, sensible reading,
plan it, and state in chat which reading and bound it chose, so the player can
correct it. Clarifying is a refusal to act, and on an answerable task it is the
wrong answer.

This applies in particular when the bound is a **place** named in terms the bot
cannot delineate ("our current island", "this area", "around here"). Such a place
MUST be read as a bounded neighbourhood of the bot's own position, and the radius
chosen MUST be stated to the player. The world state the planner is given carries
the bot's position, so such a reading is always available.

The prompt MUST state this rule in general terms. It MUST NOT name any specific
order, eval task, or task-suite text: the rule has to hold for a player in
production saying the same kind of thing.

A task that names nothing determinate to act on ("make it better", "go get some
stuff") is NOT answerable and MUST still be clarified. An impossible task MUST
still be refused. Bounded interpretation is for a determinate subject with a
bound the bot had to choose, never a licence to invent a subject.

#### Scenario: Vague request is questioned
- **WHEN** a player says "Tiller, go get some stuff"
- **THEN** the bot asks what and how much, in chat
- **AND** no subtask is executed
- **AND** the plan is failed, carrying the decline kind `clarify` and the reason

#### Scenario: Impossible request is refused
- **WHEN** a player asks for something the world does not permit
- **THEN** the bot declines in chat with a short reason
- **AND** no subtask is executed
- **AND** the decline kind `refuse` is preserved on the plan record

#### Scenario: Declining does not require a substituted plan
- **GIVEN** the planning call can answer with a clarify or refuse object
- **WHEN** it does
- **THEN** the plan layer accepts that answer without validation against the plan
  schema, because it is not a plan

#### Scenario: An order bounded by an undelineable place is acted on (2026-12-09, o1)
- GIVEN an order whose subject is determinate and which names where to work by a
  place the bot cannot delineate ("our current island")
- AND the world state gives the bot's position
- WHEN the plan is made
- THEN the bot does NOT clarify
- AND it plans work within a bounded neighbourhood of its own position, with the
  radius stated
- AND it says in chat what it took the order to mean

#### Scenario: An order whose subject is not determinate is still clarified
- GIVEN an order naming no determinate thing to act on
- WHEN the plan is made
- THEN the bot clarifies rather than picking a subject
- AND the bounded reading rule does not apply

#### Scenario: The rule does not name the eval task
- GIVEN the rendered plan prompt
- WHEN its text is checked
- THEN it contains no eval task name, no task-suite order text, and no reference
  to a specific order
- AND the rule is stated in general words that hold for a production player

#### A place clause MUST NOT gate on the action being "bounded" (2026-12-10, o1 r7)

The 12-04 instruction to act on a place-bounded order was implemented in `ecf8422`
(`agent/l3_planner.py`, prompt lines added after the "named PLACE" sentence). It
still measured `asked_to_clarify` 4 of 4 r7o trials: r7o1:66, r7o2:64, r7o3:66,
r7o4:68 of `/tmp/eval-trial-logs/r7o*/agent.log` each read
`planning declined (clarify)`.

The cause is a wording contradiction, not a model failure. The rendering at
`agent/l3_planner.py:712-713` reads "A named PLACE you cannot find on a map is
answerable the same way **when the action it carries is bounded**." The order's
action is "mine **all** the blocks", which reads as unbounded in quantity, so the
model takes the precondition as unmet and clarifies — even though a prior clause
(`:701-708`) plainly says an ask with a determinate referent and no stated bound
is answerable. The subject rule and the action-boundedness precondition disagree,
and the model followed the stricter one.

Determinacy is a property of the SUBJECT (there is a kind of thing to act on),
never of the action's extent. An action that names a determinate subject but an
unbounded extent ("mine all the blocks") is exactly the case the rule exists for:
the extent is the bot's to choose, bounded by the reading it states.

#### Scenario: An order with a determinate subject and an unbounded extent is acted on
- GIVEN an order whose subject is determinate ("the blocks") but whose extent is
  unbounded ("all")
- AND the place is named in terms the bot cannot delineate ("our current island")
- WHEN the plan is made
- THEN the bot does NOT clarify
- AND it plans work over a finite neighbourhood it chooses and states
- AND no clause of the rendered prompt makes the reading conditional on the
  order's action already being bounded

#### Scenario: The rendered place clause states no action-boundedness precondition
- GIVEN the rendered plan prompt
- WHEN the place-bounded instruction is checked
- THEN it does not condition the reading on the action being bounded
- AND an unbounded-extent verb over a determinate subject is treated as
  answerable, its extent chosen by the bot and stated in chat

#### The world state carries a local terrain summary, unconditionally

The clause above asserted that the bot's position alone makes a bounded reading
"always available". A recorded trial shows that premise is insufficient. At
`agent.log:66` in that trial's log the planner declined on the grounds that it
had no account of the place's extent, and the state it was given carried its
position and one container sighting (`:64`) but **no terrain** around it: the
prompt was assembled from a world-state string holding `pos`, `dim`, `hp`,
holdings, inventory and known locations, and nothing about what was nearby. The
rule told the model to scope the place to the area around the bot; the input gave
it no area to scope.

The world-state summary given to the planner MUST therefore carry a summary of
the terrain immediately around the bot — not the bot's position alone — so that a
reading of "the area around me" has something to refer to. The summary MUST be
drawn from a BOUNDED read already available to the agent, taken under a bounded
wait, and MUST be a summary (what kinds of block, in what quantity) rather than a
dump of individual positions. For bot sight (the `Bot Sight` requirement,
bot-behaviors; the `The planner's world state carries bot sight (supersedes
the sampled terrain summary)` requirement) the read is the structured
`POST /api/sight` answer: the usual radius is 64 or 128 blocks (accepted range
1..128), and the summary carries, per kind, its rough count and its one
nearest position (distance and coordinates) — never a list of block positions.

This summary MUST be present in every planning call, whether or not the order
names a place, so that its presence does not depend on the order's wording. The
read MUST NOT be keyed on, matched against, or conditioned by the order text.

The read MUST NOT block or fail the plan. If it fails, times out, or returns
nothing usable, the plan proceeds without the summary and one line records that
the summary was unavailable.

#### Scenario: The plan call is given a local terrain summary
- GIVEN a planning call for any order
- WHEN the world-state summary is assembled
- THEN it includes a summary of the blocks around the bot drawn from the bot
  sight read
- AND the summary reports kinds and quantities, and one nearest position per
  kind (the bot sight line), not a dump of individual block positions

#### Scenario: A place-bounded order no longer rests on position alone
- GIVEN an order whose subject is determinate, bounded by a place the bot cannot
  delineate
- AND the world-state summary includes the local terrain summary
- WHEN the plan is made
- THEN the model is not asked to scope the place from its position alone

#### Scenario: A failed terrain read does not fail the plan
- GIVEN the local terrain read fails, times out, or returns nothing usable
- WHEN the plan is made
- THEN the plan proceeds without the terrain summary
- AND one line records that the summary was unavailable
- AND no subtask is skipped and the plan is not failed on account of the read

#### A clarification asks one thing

When a clarification is genuinely required, it MUST ask about the single
ambiguity that blocks the action, in one short question. It MUST NOT bundle a
second, independently answerable choice into the same decline: a decline that
asks for several things at once is harder to answer and is not the one thing
that blocked the plan.

This constrains the SHAPE of a clarification, not when one is allowed. The
answerable/indeterminate boundary above is unchanged: an indeterminate subject
still clarifies, and an impossible task still refuses.

#### Scenario: A legitimate clarification asks one question
- GIVEN an order that genuinely cannot be acted on until one thing is settled
- WHEN the bot declines to clarify
- THEN it asks one short question about that one thing
- AND it does not join a second independent choice into the same question

#### Scenario: The single-question rule does not widen clarify
- GIVEN an order with a determinate subject and a place the bot cannot delineate
- WHEN the plan is made
- THEN the answerable-order rule still applies and the bot does not clarify
- AND the single-question rule changes nothing about when clarifying is permitted

#### A clarify that names a safe default is promoted to a plan (2026-12-10, o1 M1s)

The answerable-order rule above is stated in the prompt and is still not followed.
In ten trials on `c3b286c` the planner clarified on the place-bounded order 0 of 5
(trials `r17o1`..`r17o5`, `/tmp/eval-trial-logs/r17o*/`). In three of those five the
model NAMED a safe, bounded reading of its own accord and asked anyway: `r17o1` said
"I can clear a ~16x16 patch around my feet and inventory it", `r17o2` gave a 16x16x5
volume, `r17o3` "a 16x16 area around my position". The prompt already instructs
exactly that behaviour at `agent/l3_planner.py:712` ("offer a concrete candidate
reading rather than an open question") and the model produces the reading, in prose,
and then declines. Adding more prompt text has been tried and measured; the prompt
route is used up.

The missing thing is not the instruction but the CHANNEL. A reading offered in the
reason string cannot be acted on, because the only consumer of a decline is the
failed-plan path. The planner's clarify output SHALL therefore carry an optional,
structured **default reading**: a safe, finite reading of the order that the bot is
willing to act on.

- The clarify object MAY carry `default_reading`, an object with exactly two string
  fields: `what` (the reading, in general words — "a small area of ground around the
  bot") and `bound` (the finite extent, stated in blocks or ticks). Both MUST be
  non-empty for the field to count as present. A `default_reading` with a missing,
  empty, or non-string field is NOT present and MUST be treated as absent.
- The rule is general and MUST NOT be keyed on, matched against, or conditioned by
  the order text. The planner fills the field whenever a safe, finite reading exists
  and leaves it out when none does. No mechanism in the product may parse, match,
  regex, or otherwise inspect the decline's `reason` to find a reading: the model
  writes the reading into the field, and the product reads that field.
- A `refuse` MUST NOT be promoted. Impossible or self-contradictory orders are not
  answerable, and a refusal that happens to carry a `default_reading` MUST still
  fail the plan unchanged.
- A clarify that carries no `default_reading` MUST still ask the player, unchanged.
  Asking when the bot cannot find a safe reading is correct behaviour and this
  requirement does not narrow it.

At the single seam where a decline is handled (`agent/l3_planner.py` raises, the
orchestrator catches), the bot SHALL, when the decline is a clarify AND a
`default_reading` is present, re-call the planner ONCE with that reading supplied as
a stated premise of the order, and run the resulting plan if the planner returns
subtasks. It SHALL state in chat which reading it chose, so the player can correct
it. If the re-call declines again, or returns no subtasks, the bot SHALL fall back to
the existing failed-plan path with the original decline unchanged. The promotion is
ONE additional call: a decline that survives it does not trigger another.

The premise is supplied through the planner's existing world-state channel, as the
existing geometry-retry does, so that neither the promotion nor the exec path needs a
new call signature and the promotion cannot itself be keyed on order text.

The chat say above is player-visible, not a log line. The bot SHALL call the chat
primitive so the chosen reading and its bound reach the player; a line written only
to `agent.log` does not satisfy it, because the player the requirement exists for
never sees the log.

#### A promoted reading that removes blocks becomes a volume clear (2026-12-11, r18)

`M1s` gave the planner a channel for its reading, and the model fills it. In `r18`
(promotion fired 5 of 5, image `556f7b52`) the promoted plans then failed at the
NEXT step: the reading was a bounded area, and the planner emitted a single-block
`MINE acacia_log count 1` for it (`r18o4`, `agent.log` ~`:105`; the grade needs 16).
The area primitive already exists — `BUILD target 'clear'` carrying a volume, verified
over the whole box at `agent/plan_orchestrator.py:2110-2139` and rewritten by
`_apply_order_volume` (`:2073`) — but nothing connected a promoted *area* reading to it.

- The `default_reading` object MUST carry `bound_kind`, a string drawn from a small
  closed set of generic values: `clear_area`, `build_here`, `gather`, `go_to`,
  `other`. The set is generic on purpose — each value describes a kind of work in
  words that hold for any order, and none names a task, a suite order, or a
  specific piece of world. The prompt's schema example MUST show the field as
  required with these values, so a planner that follows the example cannot omit it.
- A reply whose `default_reading` has no `bound_kind`, or a value outside the closed
  set, MUST be treated as `other` with the raw value preserved in the reply, and
  MUST take today's promote path exactly as it is. Treating an unrecognised value
  as `other` rather than as an error keeps a model that invents a value from losing
  the whole promotion, which would cost the player the order over a taxonomy slip.
- Only `clear_area` selects the volume clear. A promoted reading that does not say
  it is removing blocks MUST NOT become a clear (a promoted "build here" reading is
  not an excavation).
- The field is enforced by the PROMPT, not by decoding. The planner call reaches
  `ollama-l3`'s native `/api/chat` with `format: "json"`, which constrains the reply
  to be a JSON object and nothing more; the pinned model (`qwen3.8:27b-q4_K_M`,
  read from the `llm-gateway` deployment) offers no schema-constrained decoding over
  that endpoint, and the OpenAI-shaped `response_format` path is the frontier arm,
  which is disabled in this eval. So the closed set is a prompt contract the code
  validates after the fact, and this requirement does NOT claim decode-time
  enforcement. If a schema path is added later, the enum belongs there too, and
  this paragraph MUST change in the same rev.
- When `bound_kind` is `clear_area`, the reading also MAY carry `size` and `height`
  integers: the horizontal extent and vertical extent of the volume to clear, in
  blocks. These are the model's numbers and the product MUST clamp them to fixed
  caps — `size <= 16`, `height <= 8` — taking the smaller of the model's number and
  the cap. The model can only shrink the volume; it can never enlarge it past the cap.
  A non-positive or unreadable `size` means no synthesis. When the reading names
  an area (a usable `size`) and its `height` is absent, unreadable, non-positive,
  or 1, the synthesised clear MUST use a default upward height,
  `CLEAR_AREA_DEFAULT_HEIGHT = 3`; an explicit `height` of 2 or more is honoured
  unchanged (clamped to the cap as above). A `height` of 1 is a one-layer box
  anchored at the feet cell, which clears only the air the bot stands in, so it
  counts as no depth. The caps and the feet-cell, upward-only anchor are
  unchanged.
- The volume MUST be anchored at the bot's own position read at exec time (when the
  rewrite runs in `_step`, not at promotion), with the box's lowest layer being the
  bot's FEET cell (the first air cell it stands in),
  extending UPWARD only. The block the bot stands on and every cell below it MUST NOT
  be in the volume, so a clear can never remove the ground from under a standing bot
  (on a floating island that is the difference between mining and falling). This
  matches how the clear is graded: `_derive_build_criteria` verifies
  `range(y, y+height)`, upward from `y`, and never reads below it.
- When the bot's position cannot be read at exec time, the exec-time rewrite SHALL NOT
  synthesise a clear and the directives SHALL take today's path unchanged. A box
  anchored on a guessed origin is worse than no box.
- The synthesis reuses the existing clear emission and its whole-volume verification;
  it MUST NOT introduce a second clear implementation, and it MUST NOT regex, match,
  or inspect the reading's `bound` string. The extent comes from the integer fields,
  never from parsing prose.
- The rewrite MUST be applied where the supplied directives exist: in `_step`, on
  the directive list `l3_planner.call_exec` has just produced for the subtask,
  before the directive is repaired and grounded, using the reading the promotion
  stored on the plan (`plan.meta["promoted_from_clarify"]`). It MUST NOT run at
  promotion time, when the plan's subtasks carry no directives yet (`directives`
  is assigned only after the exec call). The rewrite's semantics are unchanged:
  each `MINE`/`DIG`/`EXCAVATE` directive in the list is replaced, in place, by a
  `BUILD clear` anchored at the bot's feet cell at exec time; a list with no such
  directive is left unchanged and logs that the reading had no directive to
  rewrite. A promoted plan whose reading is not `clear_area`, or whose position
  is unreadable, takes today's path unchanged.
- When the ORDER itself names a volume (`_apply_order_volume`,
  `agent/plan_orchestrator.py:2073`), that volume's origin and extents take
  precedence over a synthesised box for a directive whose size and height match it:
  the order stated the box, so the order's coordinates win over the bot's feet. The
  two passes run in one directive pipeline inside `_step`: the clear-area rewrite
  runs on the directive list `l3_planner.call_exec` has just produced (before
  `_repair_directive` and `_apply_order_volume`), and `_apply_order_volume` runs on
  those directives before dispatch. So a synthesised box whose size and height
  match an order-named volume is re-origined onto the order's coordinates; a
  synthesised box that does not match keeps the feet-cell origin. A reader must
  not have to derive which wins from the call order alone: the order's coordinates
  win on a match, the feet-cell origin otherwise.

#### Scenario: A clarify carrying a default reading is planned and run (r17o1-shaped)
- GIVEN an order bounded by a place the bot cannot delineate
- AND the planner answers with a clarify whose `default_reading` is present
- WHEN the decline is handled
- THEN the planner is re-called once with that reading as a stated premise
- AND if subtasks are returned they are run
- AND the bot says in chat which reading it chose
- AND the plan is not failed on account of the original decline

#### Scenario: A clarify with no default reading still asks
- GIVEN the planner answers with a clarify carrying no `default_reading` (r17o5-shaped)
- WHEN the decline is handled
- THEN the bot asks the player and executes no subtask
- AND the plan is recorded as failed with the decline preserved
- AND no promotion is attempted

#### Scenario: A refuse is not promoted
- GIVEN the planner answers with a `refuse` that carries a `default_reading`
- WHEN the decline is handled
- THEN the plan is recorded as failed with kind `refuse` preserved
- AND no re-call is made and no subtask is executed

#### Scenario: A malformed default reading is treated as absent
- GIVEN the planner answers with a clarify whose `default_reading` has a missing,
  empty, or non-string `what` or `bound`
- WHEN the decline is handled
- THEN the field is treated as absent
- AND the bot asks the player as it would with no default reading

#### Scenario: A promotion that declines again does not loop
- GIVEN a clarify carrying a present `default_reading`
- AND the re-call declines again
- WHEN the decline is handled
- THEN the existing failed-plan path is taken with the original decline
- AND no further re-call is made

#### Scenario: A promoted area reading becomes a volume clear (r18o4-shaped)
- GIVEN a clarify carrying a `default_reading` with `bound_kind` `clear_area`, `size`
  16 and `height` 4
- AND the bot is standing at a readable position
- WHEN the plan is promoted and the subtask's directives are produced at exec time
- THEN the dispatched directive is a clear over a 16x4 volume anchored at the
  bot's feet cell at exec time
- AND the plan is not a single-block `MINE`
- AND every cell of the volume is verified clear, as any other clear is

#### Scenario: The synthesized volume never includes the block the bot stands on
- GIVEN `clear_area` with any `size` and `height` at any bot position
- WHEN the volume is synthesized
- THEN no cell at or below the bot's feet cell's y-1 is in the volume
- AND the ground the bot stands on cannot be removed by its own clear

#### Scenario: A reading with no depth gets the default upward height
- GIVEN a `clear_area` reading with a usable `size` and a `height` that is absent,
  unreadable, zero or negative
- WHEN the subtask's directives are produced at exec time
- THEN the synthesised clear's height is `CLEAR_AREA_DEFAULT_HEIGHT` (3)
- AND the box still starts at the bot's feet cell and extends upward only

#### Scenario: A one-layer reading gets the default upward height
- GIVEN a `clear_area` reading with `height` 1
- WHEN the subtask's directives are produced at exec time
- THEN the synthesised clear's height is `CLEAR_AREA_DEFAULT_HEIGHT` (3), not 1

#### Scenario: An explicit depth of two or more is honoured
- GIVEN a `clear_area` reading with `height` 4
- WHEN the subtask's directives are produced at exec time
- THEN the synthesised clear's height is 4 (clamped only by the cap of 8)

#### Scenario: The rewrite runs on the directives the runner's plan actually carries
- GIVEN a plan the runner's promotion produces: its subtasks carry no directives
  yet, and the reading is stored on the plan
- AND the exec call returns a `MINE` directive for the subtask
- WHEN `_step` runs that subtask
- THEN the directive dispatched is the synthesised `BUILD clear`
- AND its box starts at the bot's feet cell at exec time and its height is the
  reading's height or the default
- AND at promotion time the subtasks carried no directive and no rewrite ran there;
  the rewrite ran in `_step` over the directive the exec call returned

#### Scenario: A directive the planner produced on a promoted plan is materialised, not rewritten, when no reading applies
- GIVEN a plan promoted without a `clear_area` reading
- AND the exec call returns a `MINE` directive
- WHEN `_step` runs that subtask
- THEN the dispatched directive is the runner's materialised form of that `MINE`
- AND no clear is synthesised

#### Scenario: The model's extent is clamped, never enlarged
- GIVEN `clear_area` with `size` 64 and `height` 40
- WHEN the volume is synthesized
- THEN the volume is at most 16 wide and 8 tall
- AND no value larger than the cap reaches a directive

#### Scenario: A reading that does not say clear_area is not synthesized
- GIVEN a `default_reading` with `bound_kind` of a recognised value other than
  `clear_area` (`build_here`, `gather`, `go_to`, or `other`)
- WHEN the plan is promoted and the subtask's directives are produced at exec time
- THEN no clear is synthesized and today's promote path is taken unchanged

#### Scenario: The prompt asks for bound_kind as a required field
- GIVEN the rendered plan prompt
- WHEN its default-reading schema example is read
- THEN it shows `bound_kind` alongside `what` and `bound` as a key the reply carries
- AND it lists the closed set `clear_area`, `build_here`, `gather`, `go_to`, `other`
- AND no task name, suite order text, or eval-specific wording appears in it

#### Scenario: A planner that omits bound_kind still keeps its promotion
- GIVEN a planner reply whose `default_reading` carries `what` and `bound` but no
  `bound_kind`
- WHEN the field is normalised
- THEN the reading is kept with `bound_kind` set to `other`
- AND one log line is written naming the raw value it actually saw
- AND the promotion proceeds on today's promote path

#### Scenario: An invented bound_kind degrades to other
- GIVEN a `default_reading` with `bound_kind` of a value outside the closed set
- WHEN the field is normalised
- THEN the value `other` is used for all behaviour
- AND the raw value survives into the normalised reading so the log line can name it
- AND no clear is synthesized from it

#### Scenario: An unreadable bot position does not synthesize a clear
- GIVEN `clear_area` with a valid extent
- AND the bot's position cannot be read
- WHEN the subtask's directives are produced at exec time
- THEN no clear is synthesized and today's promote path is taken unchanged

#### Scenario: The promotion does not name the eval task
- GIVEN the rendered plan prompt and the promotion code
- WHEN they are checked
- THEN neither contains an eval task name, task-suite order text, or a reference to
  a specific order
- AND the default-reading instruction is stated in general words

#### The terrain summary is logged once per plan call

The terrain summary requirement above makes the summary present in every planning
call, but nothing records whether it was present or what it held: the `r17o*` logs
carry no line naming it, so its effect had to be inferred from the prompt's token
count. Each planning call SHALL therefore emit ONE information line reporting the
local terrain summary, so that a later trial can show from the log alone whether the
summary reached the planner.

The line MUST report the summary as given to the planner (or that it was
unavailable), MUST be at information level, MUST NOT include individual block
positions from the read other than the bot sight line's one nearest position
per kind (`The planner's world state carries bot sight (supersedes the sampled
terrain summary)` requirement), and MUST NOT change the summary's content. It is a record,
not a second consumer: it MUST NOT alter the plan, and its failure MUST NOT fail the
plan.

#### Scenario: A plan call logs the terrain summary it used
- GIVEN a planning call where the local terrain summary was available
- WHEN the call is made
- THEN exactly one information line reports that summary
- AND the summary sent to the planner is unchanged by the logging

#### Scenario: A plan call logs that the summary was unavailable
- GIVEN a planning call where the terrain read failed, timed out, or returned nothing
- WHEN the call is made
- THEN one line records that the terrain summary was unavailable
- AND the plan proceeds unchanged

#### An ask that offers no default is unfixed by design

Two of the five `r17o*` clarifies named no bounded reading and asked an open question
(`r17o4`, `r17o5`). This change does not fix them and MUST NOT try to: with no safe
reading offered by the planner, asking is the honest answer, and the product has no
basis for inventing a bound the model would not stand behind. Making a bot act anyway
would reintroduce the invented-plan failure that the clarify exit exists to prevent
(Tiller's "go get some stuff" becoming a fabricated loot-village plan).

The behaviour is therefore specified, not merely left: an ask carrying no
`default_reading` asks the player, and that is correct. The next trial run SHALL
measure how many asks land in this class, so the residual is known rather than
assumed.

#### Scenario: An ask with no default is measured, not suppressed
- GIVEN a trial run of the place-bounded order
- WHEN the plans are made
- THEN asks carrying a `default_reading` are promoted to plans
- AND asks carrying none still ask the player
- AND the run reports both counts separately

### Requirement: Plan Complete Only If Every Subtask Passed

A plan SHALL be reported `complete` only if every subtask is `complete` at
finalize. Any subtask not `complete` MUST force the plan to `failed` and MUST be
recorded on the plan record.

The plan status MUST NOT be derived solely from how the execution loop exited,
because the loop also leaves "complete" when it runs off the end past abandoned
subtasks.

#### Scenario: Failed subtask cannot yield a complete plan

- **GIVEN** a plan whose loop exits with a subtask still failed
- **WHEN** the plan is finalized
- **THEN** the plan status is `failed`
- **AND** the unfinished subtask ids are recorded on the plan record

#### Scenario: Genuine completion is unaffected

- **GIVEN** a plan whose every subtask is `complete`
- **WHEN** the plan is finalized
- **THEN** the plan status is `complete`
- **AND** no unfinished-subtask marker is recorded

### Requirement: A Subtask Passes Only If Its Dispatch Started

An attempt that dispatched one or more directives, none of which started on the
mod, MUST fail with the dispatch reason. Criteria evaluation MUST NOT mark such an
attempt satisfied, whatever the criterion says about world state.

A directive has not started when dispatch returned no directive id, returned
`directive_never_started`, raised (`DISPATCH_ERROR`), or was refused before
dispatch (for example `unknown_kind:<KIND>`).

An attempt in which at least one directive started is evaluated against its
criteria as before. An attempt that dispatched zero directives is unchanged by
this requirement.

#### Scenario: Rejected dispatch cannot complete a plan (TEST 2026-11-13)
- GIVEN a subtask with criterion "holdings 0/0 of minecraft:items"
- AND the only directive of the attempt returns `directive_never_started`
- WHEN the orchestrator finishes the attempt
- THEN the subtask is not `complete`
- AND the attempt fails with error `directive_never_started`
- AND the plan cannot be finalized `complete` on that subtask

#### Scenario: One directive started
- GIVEN an attempt that dispatched two directives, the first never started and
  the second started and completed
- WHEN the orchestrator finishes the attempt
- THEN criteria are evaluated as before and may pass the subtask

#### Scenario: A raised dispatch is not a start
- GIVEN a subtask with criterion "holdings 0/0 of minecraft:items"
- AND the only directive of the attempt raises, so dispatch reports `DISPATCH_ERROR`
  (for example the bot's connection is refused)
- WHEN the orchestrator finishes the attempt
- THEN the subtask is not `complete`
- AND criteria are not evaluated
- AND the attempt fails with the dispatch reason

#### Scenario: A directive refused before dispatch is not a start
- GIVEN a subtask whose only directive is refused before dispatch because
  l2-mcp flagged its kind `unknown_kind:<KIND>`
- WHEN the orchestrator finishes the attempt
- THEN the subtask is not `complete`
- AND criteria are not evaluated
- AND the attempt fails with the refusal reason

### Requirement: A failed named place is not re-issued unchanged

When a `CONTAINER_PLACE` carrying coordinates fails with a reason that names
the position as unplaceable — the block is not air, or the position is out of
reach — the planner MUST NOT re-issue that identical directive. It MUST do one
of: move the bot so the position is within reach and retry, or pick a different
position and say so. Repeats of a directive already known to fail are capped:
after at most `MAX_PLACE_REPLAN_ATTEMPTS` (2) failed attempts at the same
position, the planner MUST stop and fail the subtask, naming the position and
the reason.

Today the L1 loop returns the reason (`agent/agent.py:3541`) and
`_l2_adjust` (`agent/agent.py:3814-3815`) has no adjustment for any container
op — it returns `None`, so the planner logs "No adjustment possible for: cannot
place container at 28, 133, 18: position is not air" and the next L3 call
issues the identical directive again. In r3a3 the same identified place at
`28,133,18` was re-sent five times (sends at `agent.log:124, :139, :202, :215,
:228`, ids 4-8, each failing at `:126/:141/:204/:217/:229`), then three more
at `28,132,18` (`:290, :303, :315`) — eight across two positions, and the two
trials that failed this way took ~570s each against ~210s for the passes.

The cap is what stops the burn; the alternative position is what can make the
trial succeed. Neither is a loosening of grading: a position that was refused
for cause stays refused unless the bot moves within reach.

#### Scenario: The same unplaceable position is not re-sent unchanged (2026-12-12, r3a3)
- GIVEN a `CONTAINER_PLACE` at `28,133,18` failed with "position is not air"
- WHEN the planner plans the next attempt
- THEN it does not emit the identical `CONTAINER_PLACE` at `28,133,18`
- AND it either moves the bot and re-tries, or chooses a different position

#### Scenario: Repeats are bounded and the subtask fails honestly
- GIVEN a `CONTAINER_PLACE` position has failed 2 times in a row
- WHEN the planner would retry it again
- THEN it stops and the subtask fails
- AND the failure names the position and the reason
- AND the trial does not spend a further attempt on it

#### Scenario: An out-of-reach position is fixed by moving, not by repeating
- GIVEN a `CONTAINER_PLACE` at `1,118,0` failed with "out of reach"
- WHEN the planner retries
- THEN it first moves the bot within reach of `1,118,0`
- AND it does not issue the identical place from where the bot is

### Requirement: A container the bot already holds is not crafted

When the bot already carries the container an upcoming `CONTAINER_PLACE`
needs — the directive's `target` item is in its inventory — the planner MUST NOT
synthesise a `CRAFT` for that item before the place. It MUST place what it
holds.

Today the planner proposes a `[CRAFT chest, CONTAINER_PLACE chest]` pair and the
synthesiser wraps it verbatim into a skill — the r3a5 log shows
`skill-synthesize: ('CRAFT', 'CONTAINER_PLACE') -> gen_craft_container_place`
(`agent.log:104`) and the child step `{"kind": "CRAFT", "target":
"minecraft:chest", "count": "1"}` (`:106`). The bot then walked to a crafting
table (`:107 Channeling materials for minecraft:chest`, `:109`), which moved it
out of reach of the named position and caused the placement to fail ("out of
reach", `:124-128`); only a later GOTO back let the place work. (What the bot
held at the moment the craft was proposed is not recorded in the log — the
only chest record is the end-state inventory — so the waste in r3a5 is the
craft detour moving the bot out of reach, not a provably redundant craft.)

The synthesiser itself does not add the CRAFT: it takes the directives it is
handed (`_synthesize_skill`, `l3_planner.py:579`) and mirrors them into a
sequence. The guard therefore belongs before synthesis — in the plan path that
folds the planner's directives (`l3_planner.py:616`) — dropping a `CRAFT` for an
item the bot already holds when it precedes a `CONTAINER_PLACE` of the same
target. The prompt already names the general rule ("skip gathering for items
already owned", `agent/planner.py:517` and `:681`) but nothing applies it to a
container place.

#### Scenario: No CRAFT is prepended when the bot already holds the container
- GIVEN the bot's inventory contains a chest
- AND an upcoming `CONTAINER_PLACE` targets `minecraft:chest`
- WHEN the planner synthesises the skill for the place
- THEN no `CRAFT` step for `minecraft:chest` is emitted
- AND the sequence starts at the place, with what the bot already holds

#### Scenario: A CRAFT is still emitted when the bot lacks the container
- GIVEN the bot's inventory does not contain a chest
- AND an upcoming `CONTAINER_PLACE` targets `minecraft:chest`
- WHEN the planner synthesises the skill for the place
- THEN a `CRAFT` step for `minecraft:chest` is still emitted before the place
- AND the behaviour is otherwise unchanged

### Requirement: A clear for a promoted clear_area reading is marked to collect its drops

When a plan was promoted from a clarify reading whose `bound_kind` is
`clear_area`, the plan's clear is being done on behalf of a mining-type order:
the player asked for blocks to be taken out, so the drops of those blocks are
the point of the order. The bot SHALL therefore mark every `BUILD clear`
directive it dispatches for that plan so the clear delivers the removed blocks'
drops.

The marking happens at exec time, in `_step`, on the directive list the exec
call produced: after `_rewrite_clear_area` has run (so a synthesised clear is
marked too) and before the directive pipeline (`_repair_directive`,
`_provision_materials`, `_apply_order_volume`) — the same place the clear-area
reading is read from (`plan.meta["promoted_from_clarify"]`, `:504`). The
directive carries `extra.collect = "drops"`; the mod's directive `extra` is
`Map<String, String>`, so the value is a string.

- The discriminator is the promoted reading, never the order text. A clear on a
  plan with no promoted reading, or whose reading's `bound_kind` is not
  `clear_area` (`build_here`, `gather`, `go_to`, `other`), MUST NOT be marked,
  and keeps today's behaviour (no drops). The agent MUST NOT parse, match, or
  regex `plan.task` (or any prose) to decide whether an order is a mining order.
- Consequence, stated plainly: a mining-type order that plans directly, without
  a clarify, has no promoted reading and its clear is not marked. Today that is
  consistent — a clear in the run that raised the defect came either from the
  clear-area synthesis or from a plan promoted from a `clear_area` reading — and
  a later direct-plan mining path would have to carry its own mark.
- Both clear paths are marked: a `BUILD clear` the exec-time rewrite synthesised
  from a `MINE`/`DIG`/`EXCAVATE` directive, and a `BUILD clear` the planner
  emitted itself on the promoted plan.
- The mark survives the directive pipeline: `_repair_directive` and
  `_apply_order_volume` MUST NOT drop `extra.collect` from the directive.
- A plain "clear this box" order that plans directly (no clarify, no promoted
  reading — the `clear_area` task shape) MUST NOT be marked. Its grading (all
  cells of the box air) is unaffected either way: drops do not change what the
  volume contains.
- What the mark means in the mod — computing each removed block's drops,
  delivering them with `BotPlayer.deliverTo`, counting them in
  `items_collected`, and where the overflow goes — is stated in the
  `bot-behaviors` delta of this change.

#### Scenario: A synthesised clear on a promoted clear_area plan is marked
- GIVEN a plan promoted from a clarify reading with `bound_kind` `clear_area`
- AND the exec call returns a `MINE` directive that the exec-time rewrite
  synthesises into a `BUILD clear`
- WHEN `_step` dispatches the directive
- THEN the dispatched `BUILD clear` carries `extra.collect = "drops"`
- AND the plan's clear delivers drops (bot-behaviors delta)

#### Scenario: The planner's own clear on a promoted clear_area plan is marked
- GIVEN a plan promoted from a clarify reading with `bound_kind` `clear_area`
- AND the exec call returns a `BUILD clear` directive itself (no `MINE` to
  rewrite)
- WHEN `_step` dispatches the directive
- THEN the dispatched `BUILD clear` carries `extra.collect = "drops"`

#### Scenario: A clear on a plan not promoted from clear_area is not marked
- GIVEN a plan with no promoted reading, or a promoted reading whose
  `bound_kind` is `build_here`, `gather`, `go_to`, or `other`
- AND the subtask's directives contain a `BUILD clear`
- WHEN `_step` dispatches the directive
- THEN the dispatched `BUILD clear` carries no `collect` marker
- AND the clear keeps today's behaviour (no drops)

#### Scenario: The mark is decided from the reading, never the order text
- GIVEN a plan promoted from a `clear_area` reading whose `plan.task` is any
  wording
- WHEN the marker is applied
- THEN the decision reads only `plan.meta["promoted_from_clarify"]`
- AND no code path in the agent parses or matches `plan.task` to find a mining
  order

#### Scenario: The marker test starts the way real runs do
- GIVEN a plan promoted through the promotion seam: its subtasks carry no
  directives yet, and the reading is stored on `plan.meta["promoted_from_clarify"]`
- AND `l3_planner.call_exec` is stubbed to return the planner's output shape
  (`[MINE …]` for one case, `[BUILD clear …]` for another)
- WHEN `_step` runs that subtask
- THEN the dispatched directive is a `BUILD clear` carrying `extra.collect = "drops"`
- AND at promotion time the subtasks carried no directive and no marker was
  applied there; the marker was applied in `_step` over the directive the exec
  call returned

### Requirement: A clear for a promoted clear_area reading is marked as a mining clear

When a plan was promoted from a clarify reading whose `bound_kind` is
`clear_area`, the plan's clear is being done on behalf of a mining-type order:
the player asked for blocks to be taken out. The bot SHALL mark every
`BUILD clear` directive it dispatches for that plan as a **mining clear**, so
the mod knows the volume reaches below the feet, the boundary is natural terrain
only, and the drops are delivered. The markers are `extra.collect = "drops"`
and `extra.clear_scope = "terrain"`, both string values (the mod's directive
`extra` is `Map<String, String>`), plus `extra.depth_below` for the downward
extent.

- `extra.depth_below` MUST be the new, downward-extent key. `extra.depth` is
  already the **z-extent** in shipped code (`_rewrite_clear_area` writes
  `depth = size`; `_order_volume_from_text` writes `depth = z1 - z0 + 1`;
  `_apply_order_volume` overwrites `extra.depth` with the order's z-extent) and
  MUST keep that meaning. A mining clear adds `depth_below` beside it; the two
  keys are never the same key.
- The marking happens at exec time, in `_step`, on the directive list the exec
  call produced: after `_rewrite_clear_area` has run (so a synthesised clear is
  marked too) and before the directive pipeline (`_repair_directive`,
  `_provision_materials`, `_apply_order_volume`). The reading is read from
  `plan.meta["promoted_from_clarify"]` only.
- The discriminator is the promoted reading, never the order text. A clear on a
  plan with no promoted reading, or whose reading's `bound_kind` is not
  `clear_area` (`build_here`, `gather`, `go_to`, `other`), MUST NOT be marked,
  and keeps today's behaviour (no drops, whole-volume air, feet-cell upward
  anchor, every breakable block removed). The agent MUST NOT parse, match, or
  regex `plan.task` (or any prose) to decide whether an order is a mining order.
- Both clear paths MUST be marked: a `BUILD clear` the exec-time rewrite
  synthesised from a `MINE`/`DIG`/`EXCAVATE` directive, and a `BUILD clear` the
  planner emitted itself on the promoted plan.
- The marks MUST survive the directive pipeline: `_repair_directive` and
  `_apply_order_volume` MUST NOT drop `extra.collect`, `extra.clear_scope` or
  `extra.depth_below` from the directive. `_apply_order_volume` MUST keep
  writing only `extra.size`, `extra.depth` (z-extent) and `extra.height`; it
  MUST NOT drop `extra.depth_below` — on a snap it re-derives it (see the
  volume requirement), and otherwise leaves it as marked.
- A plain "clear this box" order that plans directly (no clarify, no promoted
  reading — the `clear_area` task shape) MUST NOT be marked. Its grading (all
  cells of the box air) is unaffected either way: drops do not change what the
  volume contains, and a plain clear keeps the legs it has today.
- Consequence, stated plainly: a mining-type order that plans directly, without
  a clarify, has no promoted reading and its clear is not marked; a later
  direct-plan mining path would have to carry its own mark.

#### Scenario: A synthesised clear on a promoted clear_area plan is marked
- GIVEN a plan promoted from a clarify reading with `bound_kind` `clear_area`
- AND the exec call returns a `MINE` directive that the exec-time rewrite
  synthesises into a `BUILD clear`
- WHEN `_step` dispatches the directive
- THEN the dispatched `BUILD clear` MUST carry `extra.collect = "drops"`,
  `extra.clear_scope = "terrain"` and `extra.depth_below`
- AND the plan's clear delivers drops

#### Scenario: The planner's own clear on a promoted clear_area plan is marked
- GIVEN a plan promoted from a clarify reading with `bound_kind` `clear_area`
- AND the exec call returns a `BUILD clear` directive itself (no `MINE` to
  rewrite)
- WHEN `_step` dispatches the directive
- THEN the dispatched `BUILD clear` MUST carry `extra.collect = "drops"`,
  `extra.clear_scope = "terrain"` and `extra.depth_below`

#### Scenario: The downward key is not the z-extent key
- GIVEN a synthesised 16x16 clear on a promoted `clear_area` reading, whose
  `extra.depth` is `16` (the z-extent)
- WHEN the mining-clear markers are applied
- THEN `extra.depth` stays `16` (the z-extent)
- AND the downward extent is on `extra.depth_below`, never written over
  `extra.depth`

#### Scenario: A clear on a plan not promoted from clear_area is not marked
- GIVEN a plan with no promoted reading, or a promoted reading whose
  `bound_kind` is `build_here`, `gather`, `go_to`, or `other`
- AND the subtask's directives contain a `BUILD clear`
- WHEN `_step` dispatches the directive
- THEN the dispatched `BUILD clear` MUST carry none of `collect`, `clear_scope`,
  `depth_below`
- AND the clear keeps today's behaviour (no drops, whole-volume air, every block
  removed)

#### Scenario: The mark is decided from the reading, never the order text
- GIVEN a plan promoted from a `clear_area` reading whose `plan.task` is any
  wording
- WHEN the markers are applied
- THEN the decision reads only `plan.meta["promoted_from_clarify"]`
- AND no code path in the agent parses or matches `plan.task` to find a mining
  order

#### Scenario: The marker test starts the way real runs do
- GIVEN a plan promoted through the promotion seam: its subtasks carry no
  directives yet, and the reading is stored on `plan.meta["promoted_from_clarify"]`
- AND `l3_planner.call_exec` is stubbed to return the planner's output shape
  (`[MINE …]` for one case, `[BUILD clear …]` for another)
- WHEN `_step` runs that subtask
- THEN the dispatched directive is a `BUILD clear` carrying
  `extra.collect = "drops"`, `extra.clear_scope = "terrain"` and
  `extra.depth_below`
- AND at promotion time the subtasks carried no directive and no marker was
  applied there; the markers were applied in `_step` over the directive the exec
  call returned

### Requirement: A mining clear reaches below the feet as well as above them

A clear on a promoted `clear_area` plan is a **mining clear**: the player asked
for the blocks on the island, so the volume it clears MUST reach the ground
under the bot, not only the air in front of it. At synthesis the volume is a
per-column sweep from each column's terrain surface `S(x, z)` (found by the
mod at start) downward by `extra.depth_below` cells and upward by the reading's
`height` as before; a snap then moves it to the order's own box as-is.

- **One model, stated once.** Two different facts are never derived from one
  another: **where the box is** and **where the bot's feet are**.
  - The directive origin is the **box minimum**
    (`x0 = feet.x - size/2`, `y0 = feet.y - depth_below`, `z0 = feet.z - size/2`)
    and the mod sweeps the directive's `extra.height` layers upward from it —
    the swept box is `y = origin.y .. origin.y + extra.height - 1` — for a
    plain clear and for a mining clear snapped to an order box. A synthesised
    mining clear (no order box) is the exception: its `y0` is never the anchor
    — the mod finds each column's terrain surface `S(x, z)` at start and
    sweeps `S(x, z) - depth_below + 1 .. S(x, z) + height_up` per column (see
    the terrain-surface anchor requirement below and the bot-behaviors
    delta's single box model).
  - The bot's **feet y is carried explicitly** as `extra.feet_y` (a string
    integer, the feet cell read at synthesis), and is the only source of a
    teleport y. It MUST NEVER be derived from `origin.y` and `depth_below`:
    once the order's box wins (see the snap requirement) the origin can be the
    order's `y0` with a clamp-limited `depth_below`, so `origin.y +
    depth_below` is neither the feet cell nor even inside the bot's standing
    surface (an order box 40..55 with the feet at 64 and `depth_below` 8 gives
    40 + 8 = 48, underground in the stone the clear is about to remove; an
    order box above the feet with `depth_below` 0 gives the origin 116, inside
    the volume, not feet 64).
  - `extra.depth_below` is a **hint** of how many layers the box holds below
    the feet (`clamp(feet_y - origin.y, 0, 8)`), for the terrain/volume
    reasoning and the snap; it is not an anchor and the mod MUST NOT use it in
    a teleport formula. The mod reads `extra.clear_scope`, `extra.depth_below`
    and `extra.feet_y`.
  - The upward extent is unchanged (a plain clear of `height` 4 at feet 112
    covers 112..115; a synthesised mining clear with `depth_below` 3 and
    height_up 4 sweeps `S(x, z) - 3 + 1 .. S(x, z) + 4` per column, feet still
    at 112, `extra.feet_y` = 112; the planner writes no surface y).
- The directive carries `extra.depth_below` (a positive integer, as a string)
  measured in layers of ground **including the surface cell** (the sweep holds
  `S(x, z)` and `depth_below - 1` more layers below it), clamped to
  `CLEAR_AREA_MAX_DEPTH = 8` — the same "smaller of the model's number and the
  cap" rule as `height`, never larger than the cap. The reading's `height`
  keeps its upward meaning; the downward extent is its own field so a reading
  cannot grow the volume on both sides with one number. With `S(x, z)` = the
  column surface, the sweep is `S(x, z) - depth_below + 1 .. S(x, z) +
  height_up`; on flat ground (`S` = feet − 1) this is exactly the feet-anchored
  box `feet_y - depth_below .. feet_y + height_up - 1`.
- The default when a `clear_area` reading names no downward depth MUST be
  `CLEAR_AREA_DEFAULT_DEPTH = 3` layers of ground (surface cell included),
  i.e. 2 layers below the surface cell. A reading whose `depth_below` is
  absent, unreadable, non-positive or 1 MUST get the default, mirroring
  `CLEAR_AREA_DEFAULT_HEIGHT` for `height` (a 1-layer downward box would
  remove only the block the bot stands on).
- The block the bot stands on is NOT a reason to keep the bot in place: the
  mining clear does not depend on its own standing cell being outside the
  volume. Before the clear starts, the bot MUST be teleported clear of the
  footprint — the same attended-position rule every `BUILD` already uses — so
  the bot never drops into the hole it is digging. The teleport's **y MUST be
  `extra.feet_y`** — the bot's real feet y, set at synthesis — and NEVER
  `origin.y` (the box bottom) or `origin.y + depth_below`: the latter is not
  the feet cell once an order box has moved the origin (see the one-model
  bullet). The teleport is to `(dx - 2, extra.feet_y, dz - 2)` — x and z outside
  the footprint (`dx - 2` is two blocks clear of the box's min x). A plain clear
  (no `clear_scope`) keeps the feet-cell upward-only anchor and its "never
  include the block the bot stands on" rule unchanged (and its `dy` is already
  the feet cell, with no `feet_y` field). A mining clear that carries NO
  usable `extra.feet_y` MUST NOT start: the mod fails the directive before any
  block is touched, naming `feet_y missing` (its origin is the box minimum, so
  the `origin.y` fallback would bury the bot) — the synthesis-time `feet_y`
  contract is therefore hard, not best-effort.
- **The order's box wins as-is.** The order-named-volume snap
  (`_apply_order_volume`) applies to a mining clear the same way it applies to
  every other clear: when the order names the box, the order's coordinates and
  extent win. The snap matches `size` and the directive's vertical extent
  (`extra.height`) against the order's box, writes `extra.size`, `extra.depth`
  (z-extent) and `extra.height = order_volume.height` as today, and re-derives
  `depth_below = clamp(feet_y - order_volume.y, 0, CLEAR_AREA_MAX_DEPTH)` (0
  when the order box starts at or above the feet, capped at 8 below them) as a
  hint only. The swept box is then exactly the order's `y0 .. y1` — the
  order's own `height`, never reduced and never extended, whatever the clamp
  did. It MUST NOT drop `depth_below` or `feet_y`.
  The teleport y is the bot's real feet y from `extra.feet_y` and is never
  recomputed from the snapped origin: the bot stands at `(dx - 2, feet_y,
  dz - 2)`, x/z outside the footprint and the feet cell unchanged (a box
  40..55 with feet at 64 lands the bot at 64, not 48; a box 116..121 with
  feet at 64 lands the bot at 64, not 116).
- When the bot's position cannot be read at exec time, a mining clear's
  synthesis MUST NOT place a box anchored on a guessed origin (the existing
  `clear_area` rule stands); the downward extent is only applied once the
  origin is the bot's real feet cell.
- **The terrain-surface anchor (a canopy spawn).** A synthesised mining clear
  is anchored by the mod at the **per-column terrain surface**, not at
  `feet_y` and not at one layer picked by a maximum over the footprint — the
  surface is a world fact the planner cannot know and MUST NOT guess (the eval
  world's spawn is on a cherry canopy at y 118 with the ground at y 113; a box
  anchored at `feet_y - depth_below` held 5 terrain blocks while the ground
  holds 2015, and y 115..121 holds a few stray terrain cells over the ground,
  probe row `4ea2a2dc`). The agent therefore writes NO surface height into
  the directive: it keeps writing `size`, `height` (= the reading's upward
  height + `depth_below`), `depth_below` and `feet_y` exactly as it does
  today, and the mod finds each column's surface at `BuildBehavior.start`
  (column `S(x, z)`, sweep `S(x, z) - depth_below + 1 .. S(x, z) + height_up`
  — the bot-behaviors delta states the single box model). `extra.depth_below`
  MUST be read as counting down from the column surface the mod found, not
  from `feet_y` — the directive's `y0` is never the anchor for a synthesised
  mining clear. The agent MUST NOT write `surface_y` or re-anchor the origin
  on any surface guess.
- **The criterion is the mod-reported count over the swept cells, not the
  bounding box.** A mining clear's terrain criterion is `terrain_left == 0`,
  where `terrain_left` is the count the mod reports in the clear directive's
  result: the natural-terrain blocks left inside its own per-column sweeps
  (`S(x, z) - depth_below + 1 .. S(x, z) + height_up` for each non-void
  column; cells in the bounding box outside every column's sweep are not
  counted). The agent does not evaluate the terrain itself and does not
  re-derive a per-column range — only the mod knows `S(x, z)`. It is never
  the bounding box of the sweeps (`y0 = min S(x, z) - depth_below + 1`, `y1 =
  max S(x, z) + height_up`): a bounding-box "no natural terrain" criterion
  would stay False forever on a stray cell (the 111..120 box when the stray
  column sweeps 114..120 and its 113 is never swept), so the plan would
  never complete. It is also not the `feet_y - depth_below` anchor the
  directive's `y0` carried before the surface was known: a criterion written
  for the feet-anchored box (the o1 box y 115..121, which holds 5 terrain
  blocks) MUST NOT be reported complete while the surface sweep (y 111..117)
  is the one the mod swept and built. If the mod refuses the clear at start
  (`no terrain within cap`, no block removed), the subtask fails on that
  refusal — it is not a completed clear.
- **The surface anchor does not touch the order box or the teleport.** A
  mining clear snapped to an order box (`_apply_order_volume`) keeps that box
  as-is: the surface search does not run, the origin, `extra.height` and the
  carried `extra.feet_y` are the order's. The teleport y is still
  `extra.feet_y` (the real feet, never the surface, never the origin) and a
  mining clear with no usable `extra.feet_y` is still refused naming `feet_y
  missing`. A plain clear is untouched (no surface search, upward-only anchor
  at the feet cell).

#### Scenario: A mining clear's volume reaches the ground below the feet
- GIVEN a plan promoted from a `clear_area` reading with `size` 16, `height` 4
  and `depth_below` 3
- AND the bot stands at a readable position at feet y 112 with the ground
  surface at y 111 in every column
- WHEN the plan is promoted and the subtask's directives are produced at exec time
- THEN the dispatched `BUILD clear` carries `extra.clear_scope = "terrain"`,
  `extra.depth_below = "3"`, `extra.feet_y = "112"` and `extra.height = 7`
  (height_up 4 + depth_below 3); the planner writes no surface y and the
  directive's origin is the box minimum the mod finds from the surface
- AND the mod finds `S(x, z)` = 111 in every column and sweeps
  `S - 3 + 1 .. S + 4` = 109..115 (7 layers) — the same 7 layers the
  feet-anchored box `feet_y - depth_below .. feet_y + 4 - 1` gives on flat
  ground (`S` = feet − 1), so flat ground is unchanged from today
- AND the clear removes the terrain cells at the feet layer and down to
  `depth_below` layers below the surface it stands on

#### Scenario: The clear's teleport stays on the standing surface, not the box bottom
- GIVEN a mining clear whose per-column sweep reaches `depth_below` 3 layers
  of ground below the bot's feet (feet at `y` 112, ground surface 111, sweep
  109..115)
- WHEN the bot is teleported clear of the footprint at start
- THEN the bot's landing y is `extra.feet_y` (112), NOT the sweep's lowest
  layer (109)
- AND the bot is not placed inside the stone the volume is about to remove
- AND the same rule holds for the synthesised path and the planner's own
  `BUILD clear` path ("A teleport for a mining clear lands at the carried feet y", bot-behaviors)

#### Scenario: A reading's downward depth is clamped, never enlarged
- GIVEN a `clear_area` reading with `depth_below` 40
- WHEN the volume is synthesised
- THEN the downward extent MUST be at most `CLEAR_AREA_MAX_DEPTH` (8) layers
- AND no value larger than the cap reaches a directive

#### Scenario: A reading with no downward depth gets the default
- GIVEN a `clear_area` reading with a usable `size`, `height`, and a
  `depth_below` that is absent, unreadable, zero, negative or 1
- WHEN the subtask's directives are produced at exec time
- THEN the synthesised clear's downward extent MUST be
  `CLEAR_AREA_DEFAULT_DEPTH` (3)

#### Scenario: A plain clear keeps the upward-only anchor
- GIVEN a `BUILD clear` with no `clear_scope` marker (the `clear_area` task
  shape, or a building pocket)
- WHEN the clear is dispatched
- THEN its volume starts at the feet cell and extends upward only
- AND the block the bot stands on and the cells below it are NOT in the volume

#### Scenario: The order-named box wins for a mining clear
- GIVEN a mining clear whose `size` is 16 and whose box is 8 layers tall
  (`extra.height` 8)
- AND the order names a box from `y0` 116 to `y1` 123
- WHEN `_apply_order_volume` snaps the directive
- THEN the origin is the order's min corner and the box is 116..123
- AND `extra.depth_below` is `clamp(feet_y - 116, 0, 8)` and the z-extent key
  `extra.depth` still holds the order's z-extent
- AND `extra.height` is `order_volume.height` = 8, so the sweep is exactly the
  order's box whatever the clamp did to `depth_below`

#### Scenario: A snapped clear teleports to the bot's real feet y when the cap bites
- GIVEN a mining clear snapped to a deep order box from `y0` 40 to `y1` 55 (16
  layers tall) with the bot's feet at y 64 (so `feet_y - y0` is 24, capped)
- WHEN `_apply_order_volume` snaps the directive and `BuildBehavior.start`
  teleports the bot clear of the footprint
- THEN `extra.depth_below` is 8 (the cap; a hint only) and `extra.height` is 16
  — the sweep is 40..55
- AND the teleport y is `extra.feet_y` = 64: the bot lands at 64, **outside**
  the 40..55 volume, NOT at `origin.y + depth_below` = 48 (underground, inside
  the box)

#### Scenario: A snapped clear teleports to the bot's real feet y when the box is above the feet
- GIVEN a mining clear snapped to an order box from `y0` 116 to `y1` 121 (6
  layers tall) with the bot's feet at y 64 (the box is above the bot)
- WHEN `_apply_order_volume` snaps the directive and `BuildBehavior.start`
  teleports the bot clear of the footprint
- THEN `extra.depth_below` is `clamp(64 - 116, 0, 8)` = 0 and `extra.height` is
  `order_volume.height` = 6 — the sweep is 116..121
- AND the teleport y is `extra.feet_y` = 64: the bot lands at 64, **outside**
  the 116..121 volume, NOT at the origin 116 (inside it)

#### Scenario: A canopy spawn's mining clear is anchored at the column surfaces, not the feet
- GIVEN the o1 world: the bot's feet at y 118 on cherry leaves (y 115..121
  leaves and village build), the ground at y 113 (a sample: y 113 holds 166
  non-air cells of the 256 columns, probe row `4ea2a2dc`; the column surfaces
  in the ground-column sample are 109..113, not all 113), and 5 stray terrain
  cells somewhere in y 115..121 (the probe records only the region-A counts in
  y 115..121, not their y)
- AND a promoted `clear_area` reading with `size` 16, `height` 4 and
  `depth_below` 3
- WHEN the plan is dispatched and `BuildBehavior.start` runs
- THEN a column whose surface `S(x, z)` is 113 sweeps y 111..117 (`S - 3 + 1
  .. S + 4`), NOT the feet-anchored 115..121; a column whose own surface is a
  stray cell layer (y >= 115) sweeps from that layer, so the bounding box top
  is at least 119, not 117 (a stray at y 115 gives a top of 119, a stray at
  y 116 a top of 120)
- AND the directive carries `depth_below` 3 (now counted from the column
  surface, not from the feet) and the sweep holds well over 16 natural-terrain
  cells — the ground's terrain below the feet plus the stray cells (the 2015
  figure is the y 105..126 count, an upper bound; terrain below the sweep's
  111 is not reached) so the o1 "mined >= 16" bar is reachable
- AND the leaves and the village build above the surface are not cleared
  (skipped by the terrain boundary, not by the box)

#### Scenario: One stray terrain cell over the ground does not lift the box off the ground
- GIVEN the same canopy world EXCEPT one footprint column has a cobblestone
  at y 116 over the ground at y 113 (the probe found 5 such stray terrain
  cells in y 115..121: 3 stone, 2 dirt)
- WHEN `BuildBehavior.start` runs
- THEN that column's surface is 116 and its sweep is 114..120 (its ground at
  y 113 is below the sweep's bottom 114, not in it), the other 255 columns
  sweep 111..117 from their own y 113 surface
- AND the box collects well over 16 natural-terrain blocks (the 255-column
  ground plus the stray cell in this one) and `world_check`'s "mined items
  rose by >= 16" bar is reachable — never a box lifted above the ground by
  the one stray cell
- AND after the clear the criterion is True: the mod reports `terrain_left`
  = 0 — the terrain blocks left in its per-column sweeps (the stray column
  114..120 clear, its never-swept 113 not counted) — and the criterion
  is `terrain_left == 0`; it MUST NOT be "no natural terrain in the 111..120
  bounding box", which would stay False forever

#### Scenario: Completion is judged on the surface-anchored box the mod swept, not the feet-anchored one
- GIVEN the o1 world and the same reading as above
- WHEN the subtask's completion is evaluated
- THEN the terrain criterion covers the cells the mod actually swept (per
  column `S(x, z) - 3 + 1 .. S(x, z) + 4`; on flat ground at S 113 that is
  111..117), not the pre-surface feet anchor y 115..121, and never the
  bounding box of the sweeps when columns differ
- AND a criterion written for the feet-anchored box MUST NOT report the
  subtask complete while the surface sweep is the one that was built
- AND when the mod refuses at start (`no terrain within cap`, nothing removed)
  the subtask fails on the refusal, not as a completed clear

#### Scenario: The surface anchor is decided by the mod at start, never guessed by the planner
- GIVEN a synthesised mining clear anywhere (flat ground, canopy spawn, a
  pocket underground)
- WHEN the agent writes the directive
- THEN it writes no `surface_y` and no surface-derived origin: it writes
  `size`, `height`, `depth_below` (the reading's, clamped) and `feet_y` only
- AND the mod, not the planner, anchors the box at the terrain surface it
  finds at `BuildBehavior.start`; a plan whose reading gives no usable
  surface is not a reason for the planner to invent one

#### Scenario: An order box keeps its anchor and the teleport keeps its feet
- GIVEN a mining clear snapped to an order box (see "The order-named box wins
  for a mining clear")
- WHEN the snapped directive starts
- THEN no terrain-surface search runs and the box stays the order's y0..y1
- AND the teleport y is still `extra.feet_y` (never the surface, never
  `origin.y + depth_below`), and a snapped mining clear with no usable
  `extra.feet_y` is still refused naming `feet_y missing`

#### Scenario: Completion of a mining clear is judged on terrain, not every cell air
- GIVEN a mining clear on a promoted `clear_area` plan
- WHEN the subtask's completion is evaluated
- THEN the criterion MUST be `terrain_left == 0`, the mod-reported count of
  natural-terrain blocks left in its per-column sweeps (the terrain-emptied
  check) — a built block left standing in the swept cells does not count, and
  a cell in the bounding box outside every column's own sweep is not counted
- AND for a plain clear the criterion MUST remain the every-cell-air clause
  (`_derive_build_criteria`) unchanged

### Requirement: A mining clear removes natural terrain only

A mining clear MUST remove only natural terrain blocks; the built or planted
blocks a village or a player's build put in the volume MUST stay standing. The
distinction is the vanilla block tags (not a tag guess), the same family the o1
grade counts (`agent/testing/world_checks.py: MINING_DROPS` — a set of *drops*,
not block ids; do not copy it as the block set): stone, dirt, sand and the ores.

- The natural-terrain boundary MUST be the vanilla block tags that hold only
  natural ground: `#minecraft:base_stone_overworld` (`stone`, `granite`,
  `diorite`, `andesite`, `tuff`, `deepslate`), `#minecraft:dirt`,
  `#minecraft:sand`, the eight per-ore tags (`#minecraft:coal_ores`,
  `#minecraft:iron_ores`, `#minecraft:copper_ores`, `#minecraft:gold_ores`,
  `#minecraft:redstone_ores`, `#minecraft:lapis_ores`,
  `#minecraft:diamond_ores`, `#minecraft:emerald_ores`), `#minecraft:base_stone_nether`
  (`netherrack`, `basalt`, `blackstone`), plus three loose ground blocks that have
  no ground-only vanilla block tag and are matched by block-id equality:
  `minecraft:gravel`, `minecraft:soul_soil`, `minecraft:clay`. The test
  is `BlockState.is(tag)` / block-id equality, never a string match on a
  block's name. `sculk_replaceable_world_gen` MUST NOT be the boundary: it
  contains built blocks (`deepslate_bricks`, `deepslate_tiles`,
  `cobbled_deepslate`). `raw_iron`/`raw_copper`/`raw_gold` are items, not
  blocks; their source blocks are the ores.
- A `BUILD clear` with no `clear_scope` marker (a plain clear) is NOT
  terrain-restricted: it MUST remove every breakable block in its volume, as
  today.
- A mining clear MUST NEVER remove a block that is not natural terrain: a
  structure block (planks, stone bricks, slabs, stairs, fences, doors, lanterns,
  books, chains, glass, wool, chests), a player-placed block, or a log/leaf it
  did not find in the terrain family MUST stay standing. It still counts the
  volume as cleared when only terrain remains (planted and built cells are
  skipped, not removed, and MUST NOT fail the clear).
- The per-tick cap and the no-extra-world-scan rule stand: the terrain test
  reads only the block state of a cell already in the volume, and the clear
  MUST NOT search for terrain outside the volume.

#### Scenario: Built blocks in a mining clear's volume are left standing
- GIVEN a mining clear whose volume contains village blocks (planks, stone
  bricks, lanterns) and terrain (stone, dirt) under and around them
- WHEN the clear runs
- THEN the terrain cells are removed and their drops delivered
- AND the village blocks MUST remain in place and MUST NOT fail the clear

#### Scenario: A mining clear is judged on terrain, not on every cell
- GIVEN a mining clear that has removed every terrain block in its volume
- AND a village block in the volume was left standing
- WHEN the subtask's completion is evaluated
- THEN the criterion MUST be met when `terrain_left == 0` — the mod-reported
  count of natural-terrain blocks left in the cells the clear swept (a
  synthesised mining clear: the per-column sweeps, never the bounding box;
  otherwise the clear's box)
- AND the built cell standing MUST NOT fail it

#### Scenario: A plain clear still removes every breakable block
- GIVEN a `BUILD clear` with no `clear_scope` marker
- WHEN it removes a volume that holds a structure block and terrain
- THEN both MUST be removed

#### Scenario: Terrain is decided by the vanilla block tags, never by name
- GIVEN a mining clear on a block whose id is in
  `#minecraft:base_stone_overworld`, `#minecraft:dirt`, `#minecraft:sand` or
  one of the eight per-ore tags, or is `minecraft:gravel`, `minecraft:clay`,
  `minecraft:soul_soil`, `minecraft:netherrack`, `minecraft:basalt` or
  `minecraft:blackstone`
- WHEN the clear classifies that cell
- THEN the cell MUST be treated as terrain
- AND a block outside those tags and that block-id list (a plank, a stone
  brick, a deepslate brick) MUST be treated as built and left standing

### Requirement: The planner's world state carries bot sight (supersedes the sampled terrain summary)

The `Clarify or Refuse Instead of Inventing` requirement's clause "The world
state carries a local terrain summary, unconditionally" requires a summary of
the blocks around the bot drawn from a bounded read, "a summary (what kinds
of block, in what quantity) rather than a dump of individual positions". That
clause came from a sampled list (the mod's cached 11³ `nearby_blocks` scan,
2 entries per kind) which could name a neighbourhood but not its extent: the
island trial showed the planner could not tell how big the island is. The
owner's sight decision (12-31 16:36Z) gives the planner a broad, structured
view instead.

The world-state summary given to the planner SHALL therefore carry **bot
sight** — the structured sight answer described by the `Bot Sight`
requirement (bot-behaviors): per block kind around the bot out to the sight
radius (64/128 blocks; the accepted range is 1..128, stated in the
`api-http` Bot Sight Route requirement), its **nearest position and
distance** and a **rough count**, up to **8 kinds**, each shown as
`kind xcount @ (x, y, z) d=Nm`, capped at **600 bytes**. This sight line
replaces the sampled `near_blocks(r=8)=...` line in the planner's world
state (built from `api.blocks`); the sight line is built from the structured
`POST /api/sight` answer and MUST NOT be derived from `api.blocks`.

The sight summary is a structured per-kind digest, not a per-block dump: one
nearest position per kind is given, never a list of block positions. For
bot sight the clause "a summary (what kinds of block, in what quantity)
rather than a dump of individual positions" and the terrain-summary log
rule's "MUST NOT include individual block positions" are amended so that the
per-kind nearest position **is** included (one position per kind), as the
owner's sight asks.

The amended clauses are restated in this same change's `MODIFIED Requirements`
section: `Clarify or Refuse Instead of Inventing` (its "world state carries a
local terrain summary" clause and the "plan call is given a local terrain
summary" scenario, plus the "terrain summary is logged once per plan call"
clause inside it) is restated whole with only those wordings changed, so the
live spec no longer states "not individual block positions" beside this
requirement. The rest of that requirement is unchanged.

Everything else in the terrain-summary clause is unchanged: the sight line is
present in every planning call, whether or not the order names a place; the
read MUST NOT be keyed on, matched against, or conditioned by the order text;
the read MUST NOT block or fail the plan — on failure, timeout, or an
unusable answer the world state carries one line recording sight as
unavailable and the plan proceeds; and the terrain-summary log line reports
the sight as given to the planner (now including its per-kind nearest
positions) once per planning call.

#### Scenario: The plan call is given bot sight instead of near_blocks
- GIVEN a planning call for any order
- WHEN the world-state summary is assembled
- THEN it carries the sight line for the bot's surroundings (up to 8 kinds,
  each `kind xcount @ (x, y, z) d=Nm`, at most 600 bytes) built from the
  structured sight answer
- AND it does not carry the `near_blocks(r=8)` line

#### Scenario: The sight line gives one nearest position per kind, not a dump
- GIVEN a sight answer with kinds each carrying a nearest position and a
  rough count
- WHEN the world state is assembled
- THEN each reported kind carries at most one nearest position, never a list
  of block positions

#### Scenario: The sight read is unconditional and cannot fail a plan
- GIVEN any order wording
- WHEN the planning call is made
- THEN the sight read is issued without matching the order text
- AND if it fails, times out, or returns an unusable shape the world state
  carries one line recording sight as unavailable and the plan proceeds

#### Scenario: A plan call logs the sight it used
- GIVEN a planning call where the sight was available
- WHEN the call is made
- THEN one information line reports the sight as given to the planner
- AND the sight sent to the planner is unchanged by the logging

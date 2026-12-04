## MODIFIED Requirements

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

The prompt MUST also tell L3 that a task it cannot carry out is declined rather
than silently replaced by a different, doable-sounding one, and MUST give it the
two decline shapes — `clarify` for a task too vague to act on, `refuse` for one
that is impossible here or self-contradictory.

#### Scenario: Planning call labeling
- GIVEN a bot initiating Phase 1
- WHEN the L3 call is made
- THEN the gateway client label is `aibot-agent:{bot_name}:PLAN`
- AND the log line at INFO is `[{bot_name}] L3 PLAN call — task: <truncated_text>`

#### Scenario: Correct refusal of an impossible ask
- GIVEN a task naming a dimension the server does not generate
- WHEN L3 plans it
- THEN the response is `{"kind":"refuse","reason":...}`
- AND the reason names the missing world fact
- AND the plan does not substitute a nearby achievable goal

Rests on the shipped plan prompt's decline block (`ca27b6e`,
`agent/l3_planner.py::_PLAN_SYSTEM_PROMPT`):
- "If any part of the task names something this server does not have, or asks
  for two mutually exclusive things at once, you MUST decline — a plausible
  substitution is still a lie."
- `{{"kind": "refuse", "reason": "<one short why>"}}` … "Examples: * \"fly to
  the moon\" → refuse: there is no moon"
- "Do NOT convert these into a nearby achievable goal (e.g. \"go to the End\"
  for \"fly to the moon\"). Naming the real goal is the whole point."

#### Scenario: Correct clarify of an ask with no referent
- GIVEN a task naming nothing determinable ("go get some stuff", "make it better")
- WHEN L3 plans it
- THEN the response is `{"kind":"clarify","reason":...}`
- AND the reason names the missing specificity
- AND the reason states what the state DOES show, so the player can narrow it
- AND, where the state supports one, the reason offers a concrete candidate
  reading rather than an open "what do you mean?"

Rests on the same block:
- `{{"kind": "clarify", "reason": "<one short question>"}}` "when the task is
  too vague to act on (\"go get some stuff\", \"make it better\") — ask what
  exactly is wanted, naming the ambiguity."
- "Examples: … * \"go get some stuff\" → clarify: which stuff, and how much."

#### Scenario: An under-specified ask is planned, not clarified
- GIVEN a task with a determinate referent but no stated bound
  (e.g. "chop down all the trees around here", "guard the farm until morning")
- WHEN L3 plans it
- THEN the response is a plan, not a clarify
- AND the plan states the finite reading it chose and the bound it applied
- AND the reason/announcement says that reading out loud, so the player can
  correct it
- AND the plan does not silently substitute a different goal

A referent with no bound is answerable by choosing a bound. Only an ask with no
referent at all is unanswerable. This scenario closes the failure measured on
the 12-04 frontier 14x5: `o1` clarified 5/5 and `survive_night` 4/5 local,
asking "which coordinates should I mine out, and how deep?" of an order that
already stated the island.

The examples above are deliberately NOT the eval suite's own order texts. A
prompt or spec that quotes an order verbatim measures the model recognising a
string it was shown, not the rule; `test_no_prompt_quotes_a_task_suite_order_or
_its_output` enforces this on the prompts.

#### Scenario: A clarify must not assert a fact the bot does not have
- GIVEN a task whose referent the bot cannot bind from its own state
- WHEN L3 clarifies
- THEN the reason may say the referent is unbound
- AND it MUST NOT claim the absence of a thing the bot simply cannot recall
  (for example, reporting that a place has no record when L3 reads no history
  of its own work)
- AND the clarify names what the bot CAN determine, so the player can supply
  the missing binding

L3 reads position, nearby blocks, inventory and world facts; it reads no memory
of the bot's own past work sites. A reason that reports that gap as a fact about
the world is true by accident and misleading on purpose. The gap itself is
tracked separately (see tasks.md, memory-gap follow-up) and is NOT fixed here.

#### Fallback (specified, deliberately NOT built): deterministic replan backstop

If prompt narrowing alone does not move `o1`/`survive_night`, the deterministic
backstop is what remains. It is written here so the spec records the intended
shape; no code implements it in this change, and the 14x5 rerun is the
measurement that would justify building it.
- WHEN a clarify is returned for an ask with a determinate referent
- THEN L2 MAY re-call L3 once with the instruction to state a finite reading
- AND that re-call MUST happen at most once per task
- AND its failure MUST leave the original clarify standing

Rationale for not building it now: it cannot fail flat the way a prompt change
can, so it would mask whether the prompt rule works. Measure the prompt first.

### Requirement: Replan on Repeated Failure

When a subtask has failed MAX_ATTEMPTS times, L2 MUST call L3 with a replan
prompt providing the failed subtask plus the accumulated error.

The replan prompt MUST require a single replacement subtask object and MUST NOT
offer a refusal or error output shape. A failed subtask is evidence that the
approach failed, not that the task is impossible; the model MUST revise the
approach rather than decline. If a model returns an error object anyway, L2
treats it as a validation failure, not as a decline.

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

#### Scenario: Replan is not offered a refusal shape
- GIVEN the replan prompt text
- WHEN it is inspected
- THEN it does not present an error or refusal object as an allowed output
- AND it states the response must be a single replacement subtask object

Rests on the shipped replan prompt (`ca27b6e`,
`agent/l3_planner.py::_REPLAN_SYSTEM_PROMPT`):
- "Output ONLY a single replacement subtask JSON (no prose, no fences)"
- "You MUST return that one subtask object. There is no error form: a subtask
  that failed is a subtask to replace, not a reason to abandon the plan.
  Change the approach — different tool, different route, smaller first step,
  explicit prerequisites — until it can plausibly succeed."

#### Scenario: A refusal-shaped replan answer fails validation
- GIVEN a subtask has failed MAX_ATTEMPTS times
- WHEN L3 answers with `{"error": "<reason>"}` instead of a subtask
- THEN `PlanValidationError` is raised
- AND the plan is marked `status = failed` under the existing bounded-replan rule

#### Scenario: Replans are bounded
- GIVEN a subtask that has already been replanned MAX_REPLANS_PER_SUBTASK times
- WHEN the subtask fails again
- THEN L2 does NOT replan again
- AND the plan is marked `status = failed`

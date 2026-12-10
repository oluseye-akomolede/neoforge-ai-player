## ADDED Requirements

### Requirement: Eval Worlds Use Real Conditions
An eval run MUST execute in one long-lived eval world pod per run (not a fresh pod per trial), loading the same mod set as the test server (`minecraft-mods/test/current`), on normal terrain with a fixed seed recorded in the report. The arena is restored between trials inside that pod (see Trials Are Independent). The pod MUST NOT read or write the prod world or the test server's world. The agent in the eval pod MUST run the same image digest and the same planning configuration as prod.

#### Scenario: Eval world matches the shipped stack
- GIVEN an eval run is started
- WHEN the eval world pod becomes ready
- THEN its loaded mod list equals the test server's mod list by file name and sha256
- AND the agent image digest equals the prod agent's digest
- AND the eval bot reaches the L3 planner through the same mechanism prod uses (the eval bot is named in `SCRIPT_BOTS`; `USE_L3_PLAN_LAYER` is optional and must match whatever prod uses)
- AND the agent startup log prints the "L3 path on" line for the eval bot
- AND the report records the seed, the mod-set hash, the agent digest and the L3-path mechanism used

#### Scenario: Prod and test worlds are never touched
- GIVEN an eval run of any size
- WHEN it starts, runs and is torn down
- THEN no volume of `minecraft-data` or of the test server is mounted by any eval pod

#### Scenario: The recorded agent image is the one that ran
- GIVEN an eval trial whose pod reaches all-containers-ready
- WHEN the trial record is written
- THEN it carries the agent container's `status.containerStatuses[agent].imageID` read from that live pod
- AND an image digest requested by a template or tag is NOT sufficient on its own, because it records what was asked for rather than what ran
- AND when the image is not readable the record says so and MUST NOT carry a digest; an empty or not-yet-ready `imageID` is unreadable, never a value, because the field is populated at container creation, before readiness
- AND the record states where an unreadable image came from, naming the containers that were present when the agent container was not

### Requirement: Orders Use the Player Order Path
Each task's order MUST reach the bot through the same intake a player's order uses, with the task's natural-language wording, so that classification, planning and execution are all measured. Direct directive injection MUST NOT be used for the measured order.

#### Scenario: Order goes through the player intake
- GIVEN a task whose order is "chop 10 oak logs"
- WHEN the harness issues it
- THEN the order is submitted to `/telemetry/orders` with `kind=TEXT` and `params` as a JSON object carrying the order text (not a JSON-encoded string), to a non-officer eval bot (a bot with no squad members)
- AND the submission returns HTTP 200 with an order id (a full queue returns 429 and the harness must not treat the order as issued)
- AND the bot's order worker drains it and reaches the L3 planner
- AND the plan's task text equals the order text after the agent's own text rewrite (`_resolve_marked_area`), so an assertion on the planned text compares the rewritten text, not the submitted string

### Requirement: Task Definitions
Each eval task MUST be a declarative file giving: an id, a setup (arena reset, starting inventory, bot and player positions, time of day), the order text, a timeout, and one or more world-state success checks. A task MAY define a prior step whose outcome later steps rely on (for example a place the bot is later asked to return to).

#### Scenario: Task file is complete
- GIVEN a task file without a success check
- WHEN the suite is loaded
- THEN loading fails and names the task and the missing field

#### Scenario: Recall task uses a prior step
- GIVEN the task "go back to the place you cleared"
- WHEN it runs
- THEN its prior step orders the bot to clear an area and records that area
- AND the measured step passes only if the bot ends within the recorded area

#### Scenario: A vague order is scored on its outcome, not on asking
- GIVEN a task whose order is deliberately vague (for example "go to the area
  that you cleared", with no coordinates; or "mine all of the blocks on our
  current island"), matching the playtest transcripts where the bot asked a
  clarifying question and stopped
- WHEN the trial runs
- THEN a clarifying question ends the trial at once as a failure whose cause is
  the question, and the question is recorded, because an eval has no player to
  answer it
- AND the task passes only on its measured outcome (the bot reaches the
  previously-cleared area; the bot actually mines), so a clarify never counts
  as a pass
- AND the task names which world check or strategy settles its outcome, because
  its vague order alone cannot be graded

#### Scenario: come_to_me is not measured in v1
- GIVEN the v1 task set
- WHEN the suite runs
- THEN come_to_me is reported as "not measured: no real player on the eval server; bots cannot see other bots (BotPlayer.java:97-100)"
- AND no stand-in bot is spawned in its place
- AND come_to_me is not counted as a pass or a fail in the totals

### Requirement: Trials Are Independent
Every trial MUST start from a reset state: the arena restored, the bot's inventory and position set by the task setup, and the bot's semantic memory and plan memory isolated from other trials and from the live bots. Plan memory is file-based (`plan_store` writes `<bot>_current.json` and `archive/*.json` under `$AIBOT_PLANS_DIR`, and `plan_memory` rebuilds its index from that archive), so a reset that only wipes database rows does not isolate trials. Trial order MUST be shuffled across tasks and arms within a run.

#### Scenario: No carry-over between trials
- GIVEN trial 1 of a task stored a plan in plan memory
- WHEN trial 2 of the same task starts
- THEN `$AIBOT_PLANS_DIR` and `$AIBOT_TRAJECTORY_DIR` point at a path empty of any plan or trajectory from trial 1 (a per-trial `emptyDir`)
- AND the agent process running trial 2 started after trial 1 ended, so its in-process plan-memory index and semantic-memory cache are empty
- AND trial 2's planner receives no template recalled from trial 1

#### Scenario: A trial that is killed leaks nothing
- GIVEN a trial whose runner process is killed (SIGKILL, OOM, or an outer `timeout`) after the eval pod was created
- WHEN the pod is created
- THEN the pod carries `activeDeadlineSeconds` no larger than the task timeout plus the boot margin, so the API server kills it without any process from the runner
- AND the pod and its database are reclaimed without a manual `kubectl delete`

#### Scenario: A new run sweeps an earlier run's leftovers
- GIVEN an earlier run left an eval pod or eval database behind
- WHEN a new trial starts
- THEN a start-of-run sweep deletes eval pods and eval databases labeled with the earlier run, before the new pod is created
- AND the sweep reports what it deleted, and deletes nothing outside the eval label set

### Requirement: Model Arms Differ Only by Model
An arm MUST be defined by a model tag alone. The agent code, prompts, image and config MUST be identical across arms. Frontier model calls MAY go direct from the agent through an in-agent translator, in the SAME image as the local arm; where they do, that translator MUST satisfy the same field-by-field contract as a gateway, and nothing about the comparison may depend on where the translator lives. The contract MUST preserve, field by field: `done_reason` (mapped from the provider's finish/stop reason, so the agent's truncation guard still fires), `eval_count` (output tokens) and `prompt_eval_count` (input tokens), JSON-mode (the agent's `format: "json"` mapped to the provider's structured-output field), `model` (the tag the arm requested), the `think` policy (what the provider accepts, stated explicitly), and the served model string the provider returned, recorded per call. Any request or response field the translator cannot map MUST be listed in the report as a known non-model difference.

#### Scenario: Same harness, different model
- GIVEN arms `local` and `frontier`
- WHEN the report is produced
- THEN it shows one agent digest and one config hash for both arms
- AND each trial records the arm's model tag
- AND each L3 call records the model string the provider actually served
- AND any field the frontier route could not map is listed as a known non-model difference

#### Scenario: The in-agent translator preserves the envelope
- GIVEN a frontier reply from an OpenAI-shaped provider
- WHEN the translator normalises it
- THEN `finish_reason: "length"` becomes `done_reason: "length"` and the truncation guard fires
- AND `usage.prompt_tokens` and `usage.completion_tokens` become `prompt_eval_count` and `eval_count`
- AND the served model string is recorded for that call

#### Scenario: The frontier arm swaps only the L3 planner model and endpoint
- GIVEN an eval pod configured for the frontier arm
- WHEN its L3 planner is called
- THEN the planner's model id and endpoint are the frontier ones and nothing else differs: the same prompts, tools, task set, seed and image digest, with L4 escalation and the off-loop skill author both off
- AND the pod's existing local-planner settings are unchanged when the frontier switch is absent, so a local run cannot silently become a frontier run
- AND every trial report records the model id each arm actually served

#### Scenario: The frontier credential is referenced, never materialised
- GIVEN the frontier arm needs a provider key on the eval pod
- WHEN the pod template is configured
- THEN the key comes from an existing Kubernetes secret through `valueFrom`, by name only
- AND no key value is printed, copied into the repo, or written into a report, a log or a queue row

#### Scenario: Token counts are present on both arms
- GIVEN a completed trial on each arm
- WHEN its metrics are recorded
- THEN both arms report `prompt_eval_count` (tokens in) and `eval_count` (tokens out)
- AND a frontier reply that was truncated is reported with `done_reason` set, so a truncation is not misread as an empty answer

#### Scenario: Every L3 call logs its usage, on success and on failure
- GIVEN an L3 planner call whose reply is truncated, non-JSON, or otherwise unusable
- WHEN the call returns
- THEN its usage line is logged before the reply is parsed or rejected, so a failed call still contributes its tokens to the cost accounting
- AND the line names the served model id and the arm, so a cost table can attribute every call without reading a pod's env
- AND a field the provider did not send is logged as absent rather than as a zero

#### Scenario: The usage line understands both providers' vocabularies
- GIVEN the local arm reports `prompt_eval_count`/`eval_count` and the frontier arm reports `usage.prompt_tokens`/`usage.completion_tokens`
- WHEN the usage line is written
- THEN it carries the same two numbers whichever arm served the call
- AND a frontier reply is normalised into the shape the existing parsers read, so one parser handles both arms and a `finish_reason` of `length` still surfaces as a length stop

### Requirement: Frontier Spend Is Approved First
A frontier arm MUST NOT run until the owner has been sent a dollar estimate and has approved it. The estimate MAY be derived from the local arm's measured tokens, but MUST say so and MUST treat that as a proxy (prompt tokenisation differs across providers). The run MUST stop when the gateway's measured frontier usage reaches the approved amount; the hard stop is priced from measured frontier token counts, not from the local-arm extrapolation.

#### Scenario: Spend cap reached
- GIVEN an approved frontier budget
- WHEN measured spend reaches it mid-run
- THEN no further frontier trials start
- AND the report marks the arm incomplete with the trials that ran

#### Scenario: The measured spend survives the trial that incurred it
- GIVEN a frontier trial that has finished and been torn down
- WHEN the next trial asks whether it may start
- THEN the spend the gate compares is the sum of every finished trial's metered dollars, recorded outside the trial process
- AND that record is a run ledger file whose path is passed per run, appended once per completed trial from that trial's own pod ledger or usage lines
- AND a ledger that cannot be read, or a frontier trial that finished with no metered figure, refuses to start the next trial rather than counting it as zero
- AND a local trial appends an explicit zero, so one row exists per trial and the sum can be audited against the run

### Requirement: Trial Metrics and Failure Reasons
Each trial MUST record pass/fail, time to pass, model call count, tokens in and out, gateway queue wait and inference time, and for a failure exactly one reason from: `misread_order`, `asked_to_clarify`, `bad_plan`, `action_failed`, `stuck`, `timeout`, `harness_error`. A `harness_error` trial MUST be excluded from success rates and counted separately.

#### Scenario: Clarification is a failure with its own reason
- GIVEN a task with an unambiguous order
- WHEN the bot replies with a clarifying question instead of acting
- THEN the trial fails with reason `asked_to_clarify`

#### Scenario: The reported cause has one source of truth
- GIVEN a failed trial whose classifier names a reason (for example `bad_plan`)
- WHEN the report is written and the table is rendered
- THEN the report's top-level `cause` and the table's cause column show that same reason, never a table value with an empty JSON `cause` (one source of truth: the report, which the table renders)
- AND a passing trial records no cause on either surface

### Requirement: Grading Is Trustworthy and Never Crashes
The success verdict MUST come from the task's world-state check, not from the bot's own report of what it did; a bot's self-assessment is not ground truth. Every grading strategy MUST be able to run on any criterion without raising: the L3 fallback grader builds its prompt from a fixed template and MUST render that template correctly for any criterion text, including text that resembles a JSON example. If a grading step nevertheless fails, the trial MUST be reported as `harness_error` and excluded from success rates, never scored as a task failure.

#### Scenario: The L3 fallback grader renders its prompt
- GIVEN a subtask whose criterion reaches the L3 fallback grading strategy
- WHEN `_strategy_l3_fallback` builds its prompt from the criterion, description and last result
- THEN it produces a prompt containing those three values
- AND it does not raise, even though the template contains a literal JSON example with braces

#### Scenario: A grader crash is not a task failure
- GIVEN a trial whose grading step fails inside the pod (a non-zero exit from the evaluator)
- WHEN the trial is recorded
- THEN its outcome is `harness_error`, counted separately
- AND it is not counted as a pass or a fail in the task's success rate

### Requirement: A Success Check Must Pass a Perfect Build
Every world-state success check MUST be shown to pass a world built directly into the state its order asks for, before any model trial relies on it. A check that rejects a perfect build is a harness bug and MUST be fixed or reported as such, never read as a bot failure. The probe MUST build the ideal world by server command (fill/setblock/give) on a live eval pod and MUST run the task's own check over it, so a passing build exercises the same reader and predicate the trial uses.

#### Scenario: The perfect-build probe clears every world check
- GIVEN an eval pod and a world-check task whose end state can be built directly
- WHEN the probe fills that state by server command and runs the task's own check
- THEN the check passes, and a failure is reported as a harness bug rather than a bot failure
- AND a task graded by the bot's own criteria (not a world check) is reported as not probed, not as passed

#### Scenario: The order and the check name one box
- GIVEN a task whose order names absolute coordinates (for example a 5x5x5 area to clear)
- WHEN the trial fills those coordinates and the check scans the cleared volume
- THEN both use the same absolute box, derived from one anchor read before the order is submitted
- AND a bot that clears a different box does not pass by having cleared its own

### Requirement: Every Success Check Is Proven Both Ways
A world-state success check MUST be shown to FAIL the untouched start state before any model trial relies on it, as well as to pass a perfect build. A check that passes a world where no bot action happened is trivially satisfiable (a free pass) and MUST be fixed or reported as such. Where a check is reached by re-anchoring a read onto a structure (for example accepting a wall ring found anywhere in a read box), the probe MUST also show that a PARTIAL build — a structure that is not the whole thing — still FAILS, so re-anchoring cannot have loosened the check into accepting anything.

#### Scenario: Do-nothing start state fails every check
- GIVEN an eval pod for a world-check task and its untouched start state
- WHEN the probe runs the task's own check with no bot action taken
- THEN the check fails (the task is not already satisfied)
- AND a check that passes the untouched world is reported as a harness bug, not as a passing build

#### Scenario: A partial build still fails a re-anchored check
- GIVEN a build_hut check that accepts a wall ring found anywhere in its read box
- WHEN the probe builds only a partial hut (two of the four walls) inside that box
- THEN the check fails, so the re-anchoring did not make the check accept anything ring-shaped

#### Scenario: A hut wall needs height, not a flat ring on terrain
- GIVEN the eval world is `minecraft:normal` terrain, so the bot's untouched start state is hillside ground, not empty space
- AND a hillside's surface can already be a full 5x5 perimeter ring at one layer under the bot
- WHEN the check scores a candidate hut
- THEN it requires the perimeter ring to be solid across the whole read wall height (every read y-layer), not at a single layer
- AND the untouched terrain start state FAILS while a real three-layer wall PASSES (a flat one-layer ring does not pass)

#### Scenario: The hut read box reaches the whole hut
- GIVEN the hut `buildShelter` places, whose far wall is `standoff + 2*radius` blocks from the bot along its facing
- WHEN the check reads its block region before matching a ring
- THEN the region's reach on each axis covers that far wall in any of the four facings
- AND the perfect bot-built hut is read in full, not clipped at its far wall

#### Scenario: The chest reader parses the server's real reply
- GIVEN a chest holding items, and `data get block <pos> Items` returning
  `1, 118, 0 has the following block data: [{count: 32, Slot: 0b, id: "minecraft:cobblestone"}]`
- WHEN the store_in_chest reader parses that reply
- THEN it reads the total item count (32), matching the `count:` key the shipped
  server emits (case-insensitively), so a filled chest is never reported UNREAD
- AND a reply with no `Items` data reads as zero, while content-shaped output
  carrying no readable count reads as UNREAD, never as zero

#### Scenario: An empty chest reads as zero in each of the server's empty shapes
- GIVEN `data get block <pos> Items` on an empty chest returns one of the
  server's empty-container shapes: `Found no elements matching Items`,
  `...has the following block data: Items:[]`, or
  `...has the following block data: []` (the whole block-data is an empty list,
  with no `Items` key at all — the shape an empty chest actually printed on
  image 240efca1)
- WHEN the store_in_chest reader parses that reply
- THEN it reads zero in every case, so an empty chest is a bot FAILURE ("no
  chest holds >= 1 item(s)"), not a whole-scan harness error
- AND the bare `[]` shape is only matched when it ends the whole reply (only
  whitespace may follow): a reply that carries further text after `block
  data: []` — on the same line OR on a later line — is not read as zero
- AND a chest whose contents truly cannot be read still reads as UNREAD and is
  booked a harness fault, as before — the third empty shape does not widen
  "unreadable" into "empty"

#### Scenario: A chest the bot never placed is a bot failure, not a harness error
- GIVEN the store_in_chest scan finds NO chest block anywhere near the bot, so the item map is empty
- WHEN the harness scores the order
- THEN it records a bot FAILURE naming the scan extent ("no chest within +-4 in x/z around (x,y,z)"), not a harness error and not a claim that no chest exists anywhere
- AND only a chest that EXISTS but whose contents cannot be read is a harness error (the run has no verdict)
- AND the empty map is never silently graded as a bot that stored nothing, nor raised as a harness fault when no chest existed at all

#### Scenario: The clear-box reach band is anchored on the terrain surface
- GIVEN a clear_area box `CLEAR_RADIUS` wide and `CLEAR_HEIGHT` tall around the displaced start, handed to return_to_cleared as the bounds the bot must return inside
- AND the bot's `y` is its FEET position while the box's `y` bounds are block coordinates starting one below the feet
- WHEN the check tests whether the bot is back inside the box
- THEN standing on the same terrain surface it started on counts as inside — the reach band is anchored so that the return position the bot actually occupies on that terrain is accepted
- AND a bot displaced away from the box (well outside its x/z extent) still FAILS, so anchoring never admits a bot that did not return

#### Scenario: A chest scan that fails is a harness fault that keeps its evidence
- GIVEN the store_in_chest scan's `execute if block`/`data get block` read fails (RCON error)
- WHEN the harness scores the order
- THEN the run is booked a harness fault (no bot verdict), never a bare bot miss — the report's outcome reads as a harness error, so the smoke counts it as an ERROR rather than a failed bot trial
- AND the report records the scan's scope and every chest block the scan saw before it failed, so a chest placed outside the scanned box can be told apart from "no chest at all"
- AND a chest block that exists but whose contents cannot be read is likewise a harness fault, not a bot that stored nothing

### Requirement: A Slow Start Is Waited For, Not Refused
A trial MUST NOT fail because the agent server was slow to finish booting. The harness MUST wait for the agent's database-ready line within a bounded window and report the wait; it MUST report an error only if that line never appears, with the time waited. A container that is Ready is not proof its databases are reachable.

#### Scenario: A slow boot still grades
- GIVEN an eval pod whose agent becomes Ready before its databases are reachable
- WHEN the harness checks database reachability
- THEN it waits up to its bounded window for the agent's ready line
- AND it reports the wait, rather than refusing the trial at pod-Ready

### Requirement: A World-State Goal Is Reported Separately From Plan Closure
For a task whose success is judged on the world (strategy `world_state`), the report MUST show whether the goal was met in the world and whether the plan closed as two separate readings, not folded into a single pass. A bot that achieves the end state (for example three iron ingots settled in the world) but whose plan never emits a close has NOT passed, yet the two facts MUST both be visible so the arms stay comparable.

#### Scenario: Met goal with an unclosed plan is legible
- GIVEN a world_state task where the bot reached the world end state but the plan never closed
- WHEN the report is generated
- THEN the row shows the goal as met in the world
- AND the row shows the plan as not closed
- AND the verdict is fail, because the plan did not close

### Requirement: Eval Report
A run MUST produce a report giving, per task and arm: trials, success rate with a 95% interval, median time to pass, median calls and tokens, and failure-reason counts; plus an overall comparison and the cost of each arm. The report MUST state which playtest failures each task reproduces.

#### Scenario: A trial's report is written to disk whatever the world held
- GIVEN a trial whose world readings are keyed by cell or block coordinate (store_in_chest's per-chest item map, build_hut's hut region)
- WHEN the report is saved durably and printed
- THEN the world readings are normalised to JSON-safe keys and both write and print succeed
- AND no trial that measured its end state is left without a report file, because a later check fix must be re-gradable from the saved JSON without re-running the pod
- AND this is tested against the REAL readers' output, not a stand-in with a different shape

#### Scenario: Report compares arms per task
- GIVEN a completed run with two arms
- WHEN the report is generated
- THEN every task has one row per arm
- AND a task with fewer than the planned trials is flagged

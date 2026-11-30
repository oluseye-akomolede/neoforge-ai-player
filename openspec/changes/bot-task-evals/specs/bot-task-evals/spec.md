## ADDED Requirements

### Requirement: Eval Worlds Use Real Conditions
An eval run MUST execute in an ephemeral eval world pod that loads the same mod set as the test server (`minecraft-mods/test/current`), on normal terrain with a fixed seed recorded in the report. It MUST NOT read or write the prod world or the test server's world. The agent in the eval pod MUST run the same image digest and the same planning configuration as prod.

#### Scenario: Eval world matches the shipped stack
- GIVEN an eval run is started
- WHEN the eval world pod becomes ready
- THEN its loaded mod list equals the test server's mod list by file name and sha256
- AND the agent image digest equals the prod agent's digest
- AND `USE_L3_PLAN_LAYER` is on
- AND the report records the seed, the mod-set hash and the agent digest

#### Scenario: Prod and test worlds are never touched
- GIVEN an eval run of any size
- WHEN it starts, runs and is torn down
- THEN no volume of `minecraft-data` or of the test server is mounted by any eval pod

### Requirement: Orders Use the Player Order Path
Each task's order MUST reach the bot through the same intake a player's order uses, with the task's natural-language wording, so that classification, planning and execution are all measured. Direct directive injection MUST NOT be used for the measured order.

#### Scenario: Order goes through the player intake
- GIVEN a task whose order is "chop 10 oak logs"
- WHEN the harness issues it
- THEN the order appears in the bot's order intake as a player order
- AND the bot's log shows it being classified and planned like a player order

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

### Requirement: Trials Are Independent
Every trial MUST start from a reset state: the arena restored, the bot's inventory and position set by the task setup, and the bot's semantic memory and plan memory isolated from other trials and from the live bots. Trial order MUST be shuffled across tasks and arms within a run.

#### Scenario: No carry-over between trials
- GIVEN trial 1 of a task stored a plan in plan memory
- WHEN trial 2 of the same task starts
- THEN the bot has no stored plan or memory from trial 1

### Requirement: Model Arms Differ Only by Model
An arm MUST be defined by a model tag alone. The agent code, prompts, image and config MUST be identical across arms. Model calls for a frontier arm MUST go through the llm-gateway, which routes a provider-prefixed tag to that provider and returns the same response envelope as for a local model.

#### Scenario: Same harness, different model
- GIVEN arms `local` and `frontier`
- WHEN the report is produced
- THEN it shows one agent digest and one config hash for both arms
- AND each trial records the model tag the gateway actually served

### Requirement: Frontier Spend Is Approved First
A frontier arm MUST NOT run until the owner has been sent a dollar estimate derived from the local arm's measured tokens per trial and has approved it. The run MUST stop when its measured spend reaches the approved amount.

#### Scenario: Spend cap reached
- GIVEN an approved frontier budget
- WHEN measured spend reaches it mid-run
- THEN no further frontier trials start
- AND the report marks the arm incomplete with the trials that ran

### Requirement: Trial Metrics and Failure Reasons
Each trial MUST record pass/fail, time to pass, model call count, tokens in and out, gateway queue wait and inference time, and for a failure exactly one reason from: `misread_order`, `asked_to_clarify`, `bad_plan`, `action_failed`, `stuck`, `timeout`, `harness_error`. A `harness_error` trial MUST be excluded from success rates and counted separately.

#### Scenario: Clarification is a failure with its own reason
- GIVEN a task with an unambiguous order
- WHEN the bot replies with a clarifying question instead of acting
- THEN the trial fails with reason `asked_to_clarify`

### Requirement: Eval Report
A run MUST produce a report giving, per task and arm: trials, success rate with a 95% interval, median time to pass, median calls and tokens, and failure-reason counts; plus an overall comparison and the cost of each arm. The report MUST state which playtest failures each task reproduces.

#### Scenario: Report compares arms per task
- GIVEN a completed run with two arms
- WHEN the report is generated
- THEN every task has one row per arm
- AND a task with fewer than the planned trials is flagged

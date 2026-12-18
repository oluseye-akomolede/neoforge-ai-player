## MODIFIED Requirements

### Requirement: Escalating Search
Behaviors that search for blocks MUST use escalating search radii: 32 → 64 → 128 → 256 → 512 → 1024 blocks. Default starting radius is 256.

The default starting radius of 256 belongs to `MineBehavior` (`SEARCH_RADII` 64 → 1024, unchanged by this change). For `WideSearchBehavior` the ladder is 32 → 64 → 128 → 256 → 512 → 1024 (`SHELL_RADII`) and its default ceiling is 512 (`DEFAULT_RADIUS`).

For `WideSearchBehavior`, a caller-supplied radius (`extra.radius`, or the directive's top-level `radius` when `extra.radius` is absent or unparseable; `extra.radius` wins) is the **starting** radius, not a ceiling: the behaviour MUST search first at the supplied radius itself (clamped to `[1, MAX_RADIUS]`, not rounded up to a ladder value), and thereafter MUST continue escalating through the ladder values strictly greater than it, up to the ceiling — the default 512, or the supplied radius itself when above 512, capped at `MAX_RADIUS` (1024). A supplied radius MUST NOT stop the escalation early: when it is below a ladder value the first shell is that radius and the ladder above it is still tried; when it is above a ladder value the ladder values up to and including it are skipped because the first shell already covered them; a supplied radius at or above `MAX_RADIUS` (1024) starts at `MAX_RADIUS` and has no ladder above it.

What a caller gets on `WideSearchBehavior` today: an omitted radius arrives as `extra.radius` "512" from the `wide_search` tool (its default is `DEFAULT_RADIUS`), so the first shell is 512 and the 512 ceiling ends the search after that shell; a top-level radius of 256 (the `Directive.Builder` default) is overridden by `extra.radius`; radius 16 → 16, 32, 64, … 512; radius 64 → 64, 128, 256, 512. The non-positive/absent fallback in `resolveMaxRadius` (starts at the first ladder value 32 to the 512 ceiling) is kept as an implementation fallback for direct callers; it is not the default any shipped surface produces.

The escalation-terminates test MUST be taken on the radii actually searched (the current shell's radius vs the next shell's radius), not on two unclamped ladder values. The searched radius of each shell is the radius actually swept; the failure reason MUST report the radius actually searched.

#### Scenario: Search radius escalates on failure
- GIVEN a MineBehavior searching for diamond_ore starting at radius 256
- WHEN no diamond_ore is found within 256 blocks
- THEN the search radius MUST escalate to 512 blocks
- AND if still not found, escalate to 1024 blocks before falling back

#### Scenario: A supplied radius below the first shell is the starting shell, then the ladder continues
- GIVEN a WideSearchBehavior given `extra.radius` 16 (below the first ladder value of 32)
- WHEN the radius-16 shell completes without a match
- THEN the first shell searched radius 16 (a 3×3 grid of 16-block cells = 9 cells, cell origins at center-16, center, center+16, so the cells span blocks center-16 .. center+31 on each axis: asymmetric, reaching 31 blocks in +X/+Z)
- AND the search expands to the next ladder value above it: 32, then 64
- AND a target at ~40 blocks from the centre is not in the radius-16 shell and is found once the escalation reaches a shell whose cell grid covers it (radius 32: its grid spans to 47; radius 64: to 79, so a target at ~50 blocks is found in the radius-64 shell)
- AND a target within 16 blocks of the centre is found during the radius-16 shell (the first shell is not deferred to the ladder)

#### Scenario: A supplied radius at a ladder value continues up the ladder
- GIVEN a WideSearchBehavior given `extra.radius` 64
- WHEN the radius-64 shell completes without a match
- THEN the search expands through 128 → 256 → 512 (the default ceiling) and stops there
- AND the failure reason reports the last radius actually searched (512 blocks)

#### Scenario: extra.radius overrides the top-level field
- GIVEN a directive with a top-level radius of 256 and `extra: {"radius": "16"}`
- WHEN the search starts
- THEN the first shell searches radius 16
- AND the effective radius is not 256

#### Scenario: An omitted radius from the wide_search tool is a single 512 shell
- GIVEN a `wide_search` tool call with no `radius` parameter
- WHEN the directive reaches `WideSearchBehavior` (the tool sends `extra.radius` "512"; `extra.radius` wins over the top-level 256 default)
- THEN the first shell searches radius 512
- AND there is no ladder value above 512 within the ceiling, so the search ends after that shell and the failure reason reports 512 blocks

#### Scenario: A non-positive radius falls back to the first ladder value
- GIVEN a WideSearchBehavior with `extra.radius` absent or non-positive and a non-positive top-level radius (a direct caller; no shipped surface sends this)
- WHEN the search runs
- THEN the search starts at the first ladder value 32
- AND escalation proceeds 32 → 64 → 128 → 256 → 512 and stops at the default ceiling

#### Scenario: Failure reports the radius actually searched
- GIVEN a WideSearchBehavior given `extra.radius` 64 searching for a target that is nowhere within range
- WHEN the ladder above 64 is exhausted (128 → 256 → 512)
- THEN the failure reason states the last radius actually searched (512 blocks)
- AND it does NOT state the unclamped ladder value 1024

#### Scenario: A supplied radius above MAX_RADIUS is clamped
- GIVEN a WideSearchBehavior given `extra.radius` 4096
- WHEN the search starts
- THEN the first shell radius is 1024 (`MAX_RADIUS`)
- AND there is no ladder above it, so the search stops after that shell

## ADDED Requirements

### Requirement: Search scans MUST be budgeted per server tick
`MineBehavior.tickSearching` (and any block-scanning behaviour that runs on the server thread) MUST bound the amount of world reading it does in one server tick. A scan MUST return after at most `MineBehavior.BUDGET_BLOCK_READS_PER_TICK` block-state reads (default 4096) and resume from where it left off on the next tick; it MUST NOT run an unbounded cubic shell nest or a full column sweep inside one tick. The scan MUST keep its position across ticks so the union of the resumed scans equals the unbudgeted scan. A resumed scan MUST NOT count the same block twice, and a target found within the budgeted prefix MUST be returned without waiting for later ticks.

Tests: `MineBehaviorBudgetTest` (each tick reads at most the budget; resumed scan reads the same set as the unbudgeted scan; a radius-128 search spans more than one tick); the budget constant is named in the scenario and in the code so a mutation to the budget reddens the test.

#### Scenario: A radius-128 search does not stall the server tick
- GIVEN a MineBehavior searching for acacia_log at radius 128
- WHEN the search runs over successive ticks
- THEN each tick performs at most `MineBehavior.BUDGET_BLOCK_READS_PER_TICK` (4096) block-state reads and returns
- AND the search continues on the next tick from its saved position
- AND the whole radius-128 search completes over more than one tick

#### Scenario: The resumed scan visits the same cells as the unbudgeted one
- GIVEN a search scan split across ticks by the budget
- WHEN all its ticks complete
- THEN the set of blocks read is the same as the unbudgeted scan's set (same shells, same columns, same order)

#### Scenario: The search does not block a status poll
- GIVEN a MineBehavior searching for acacia_log at radius 128
- WHEN the agent polls `GET /bot/<name>/brain` during the search
- THEN the poll is answered within its 5 s timeout (the cached-route rule lives in the api-http delta: "Cached status routes MUST NOT wait for the server thread")
- AND no poll reports `Read timed out`


## MODIFIED Requirements

### Requirement: Escalating Search
Behaviors that search for blocks MUST use escalating search radii: 32 → 64 → 128 → 256 → 512 → 1024 blocks. Default starting radius is 256.

The default starting radius of 256 belongs to `MineBehavior` (`SEARCH_RADII` 64 → 1024, unchanged by this change). For `WideSearchBehavior` the ladder is 32 → 64 → 128 → 256 → 512 → 1024 (`SHELL_RADII`) and its default ceiling is 512 (`DEFAULT_RADIUS`).

For `WideSearchBehavior`, a caller-supplied radius (`extra.radius`, or the directive's top-level `radius` when `extra.radius` is absent or unparseable; `extra.radius` wins) is the **starting** radius, not a ceiling: the behaviour MUST search first at the supplied radius itself (clamped to `[1, MAX_RADIUS]`, not rounded up to a ladder value), and thereafter MUST continue escalating through the ladder values strictly greater than it, up to the default ceiling (512). A supplied radius MUST NOT stop the escalation early: when it is below a ladder value the first shell is that radius and the ladder above it is still tried; when it is above a ladder value the ladder values up to and including it are skipped because the first shell already covered them. A supplied radius at or above `MAX_RADIUS` (1024) starts at `MAX_RADIUS` and has no ladder above it.

What a caller gets on `WideSearchBehavior` today: an omitted radius arrives as `extra.radius` "512" from the `wide_search` tool (its default is `DEFAULT_RADIUS`), so the first shell is 512 and the 512 ceiling ends the search after that shell; a top-level radius of 256 (the `Directive.Builder` default) is overridden by `extra.radius`; radius 16 → 16, 32, 64, … 512; radius 64 → 64, 128, 256, 512. The non-positive/absent fallback in `resolveMaxRadius` (starts at the first ladder value 32 to the 512 ceiling) is kept as an implementation fallback for direct callers; it is not the default any shipped surface produces.

The escalation-terminates test MUST be taken on the radii actually searched (the current shell's radius vs the next shell's radius), not on two unclamped ladder values. The searched radius of each shell is the radius actually swept; the failure reason MUST report the radius actually searched. (Reworded by `wide-search-fixes`, which supersedes the earlier "maximum distance" wording; archive `wide-search-radius` first.)

#### Scenario: Search radius escalates on failure
- GIVEN a MineBehavior searching for diamond_ore starting at radius 256
- WHEN no diamond_ore is found within 256 blocks
- THEN the search radius MUST escalate to 512 blocks
- AND if still not found, escalate to 1024 blocks before falling back

#### Scenario: A supplied radius is the first shell and the ladder continues
- GIVEN a WideSearchBehavior given `extra.radius` 64
- WHEN the radius-64 shell completes without a match
- THEN the search expands through 128 → 256 → 512 (the default ceiling) and stops there
- AND the failure reason reports the last radius actually searched (512 blocks)

#### Scenario: A supplied radius below the first ladder value starts a smaller shell
- GIVEN a WideSearchBehavior given `extra.radius` 16
- WHEN the radius-16 shell (9 cells) completes without a match
- THEN the search expands to 32, then 64
- AND a target at ~40 blocks from the centre is not in the radius-16 shell and is found once the escalation reaches a shell whose cell grid covers it (radius 32: its grid spans to 47; radius 64: to 79, so a target at ~50 blocks is found in the radius-64 shell)
- AND a target within 4 blocks with `extra: {"radius": "4"}` is found in the single radius-4 shell (1 cell) without the 25-cell sweep

#### Scenario: extra.radius overrides the top-level field
- GIVEN a directive with a top-level radius of 256 and `extra: {"radius": "16"}`
- WHEN the search starts
- THEN the first shell searches radius 16
- AND the effective radius is not 256

#### Scenario: An omitted radius from the wide_search tool is a single 512 shell
- GIVEN a `wide_search` tool call with no `radius` parameter
- WHEN the directive reaches `WideSearchBehavior` (the tool sends `extra.radius` "512"; `extra.radius` wins over the top-level 256 default)
- THEN the first shell searches radius 512
- AND there is no ladder value above 512 within the default ceiling, so the search ends after that shell and reports 512 blocks

#### Scenario: A non-positive radius falls back to the first ladder value
- GIVEN a WideSearchBehavior whose `extra.radius` is absent or non-positive and whose top-level radius is non-positive or absent
- WHEN the search starts
- THEN the fallback implementation value applies: the search starts at 32 and escalates 32 → 64 → 128 → 256 → 512 (not the default any shipped surface produces)

#### Scenario: Failure reports the radius actually searched
- GIVEN a search with a supplied radius of 4
- WHEN the radius-4 shell completes without a match
- THEN escalation continues to 32, 64, … 512
- AND if no shell matches, the failure reason states the last radius actually searched (512 blocks, not 4)
- AND a directive with a radius-4 search over a finite region whose ladder is exhausted reports the radius of the last shell actually swept

## ADDED Requirements

### Requirement: Wide Search Radius
`WideSearchBehavior` MUST read a search radius from the `radius` key of the directive's `extra` map, and MUST fall back to the directive's top-level `radius` field when `extra.radius` is absent or unparseable. The supplied value MUST be clamped between a floor of 1 and `MAX_RADIUS`, in the manner of `AreaLootBehavior.java:77`. When no radius is supplied on a shipped surface the supplied value is `extra.radius` "512" from the `wide_search` tool (its default is `DEFAULT_RADIUS`), so the first shell is 512 and the 512 ceiling ends the search after that shell; the non-positive/absent fallback in `resolveMaxRadius` (starts at the first ladder value 32 to the 512 ceiling) is kept unchanged for direct callers. The `MineBehavior` default starting radius of 256 (`SEARCH_RADII` 64 → 1024) is unchanged by this change.

The behavior MUST report the radius it actually searched. A search stopped after a small starting radius MUST NOT report an unclamped escalation value; reporting 32 blocks after searching 4 is a false statement to the user.

#### Scenario: A small radius searches only cells within it first
- GIVEN a live request to find a target within 4 blocks without walking
- WHEN the directive carries `extra: {"radius": "4"}`
- THEN the first shell scans only the cells within 4 blocks of the centre
- AND it does NOT perform the 25-cell, 32-block sweep first
- AND the number of cells scanned is 1 for a 16-block cell size

#### Scenario: The surfaces advertise the radius
- GIVEN the `goto_and_scan` skill seed and the L3 directive vocabulary
- WHEN the model reads either surface to compose a WIDE_SEARCH directive
- THEN both name `radius` as an accepted parameter
- AND both state that it is the starting distance to search, with escalation continuing above it

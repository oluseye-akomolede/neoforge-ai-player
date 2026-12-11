# Tasks

## 1. Spec first
- [x] 1.1 Proposal + deltas: `bot-behaviors` ADDED "CONTAINER_STORE honours its named position"; `l3-spec-driven-planning` MODIFIED "Directive Normalization" with a scenario for a store naming the placed chest (all live scenarios carried verbatim).
- [x] 1.2 `openspec validate container-store-targets-placed-chest --strict` passes.

## 2. Planner carries the coordinates
- [x] 2.1 Document `x`/`y`/`z` as optional on `CONTAINER_STORE` in the directive vocabulary (`l3_planner.py`), beside `target` and `count`.
- [x] 2.2 Planner prompt rule: when a step stores into a chest the plan itself placed or named, the directive MUST carry that chest's coordinates.
- [x] 2.3 The L1 regex-synthesized store (`agent.py:3275`, the `_CONTAINER_STORE_PATTERNS` branch of `_classify_step`) keeps its coordinate-free shape; a test drives that branch and asserts it still emits none.

## 3. The behaviour honours or refuses a named position
- [x] 3.1 `ContainerStoreBehavior.java:88`: when the directive has a location and that position holds no storage block, fail with a reason naming the position instead of `progress.logEvent("No container at specified coords, searching registry")` and falling through to the registry. (Landed as `decideLocated`/`planLocated`, `dcbb2c8`.)
- [x] 3.2 A store with no coordinates is unchanged: registry search, then conjure.
- [x] 3.3 Tests: a coordinate store targets that position; a coordinate store at an empty position fails naming the position and deposits nothing elsewhere; a coordinate-free store still uses the fallback. Each reddens on its named mutant. (8 tests, `37bc2f9`; the fall-through mutant reddens the two commit-predicate tests. The rival-chest case from the spec's GIVEN clause is staged — `37bc2f9`.)

## 4. Close out
- [x] 4.1 Run the affected suites locally, bounded (`nice -n 19`, `ulimit -v 4194304`), and record the counts. (8/0 at `37bc2f9`, `--rerun-tasks`; the full suite was NOT run.)
- [x] 4.2 Reviewer PASS against this spec. (PASS at `37bc2f9`, review `32f12d8` on `origin/reviewer-bot-task-evals-11-30`.)
- [ ] 4.3 Note on row `qitem-20261209045052-f82d8ac1ae898038`.

## 5. Follow-on, NOT in this change
- [ ] 5.1 `CONTAINER_PLACE` reporting `containers_placed: 1` while the block is air is a mod change (jar + new gate hash). Spec it after 3.1 PASSes.

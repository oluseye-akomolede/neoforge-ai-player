# Tasks

## 1. Spec first
- [x] 1.1 Proposal + deltas: `bot-behaviors` ADDED "CONTAINER_STORE honours its named position"; `l3-spec-driven-planning` MODIFIED "Directive Normalization" with a scenario for a store naming the placed chest (all live scenarios carried verbatim).
- [x] 1.2 `openspec validate container-store-targets-placed-chest --strict` passes.

> 2026-12-18: the ADDED delta `CONTAINER_PLACE honours its named position` moved
> into `store-in-chest-followups`'s delta and archived with it (live on prod
> b24817a). This change stays open for the rest.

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

## 5. The place half, in scope after the r3a x5 (2026-12-12)
- [ ] 5.1 Spec: `bot-behaviors` ADDED "A skill's failure reason names the failing child's reason" (the "CONTAINER_PLACE honours its named position" requirement now lives in the archived store-in-chest-followups change, live on prod b24817a); `l3-spec-driven-planning` ADDED "A place step names where its chest goes", and Normalization passes a place's `x`/`y`/`z` through unchanged.
- [ ] 5.2 `ContainerPlaceBehavior.start()`: with all three of `x`/`y`/`z`, place exactly there; if that block is not air or out of reach, fail with a reason naming the position. No fallback to front/above/feet. Partial or absent set keeps today's path, logged.
- [ ] 5.3 `ContainerPlaceBehavior` MUST NOT report `containers_placed` unless the level accepted the chest placement at `placePos` (`setBlock` returned true), checked before XP is spent or the container is registered.
- [ ] 5.4 `SkillBehavior.finish()`: when the child failed with a failure reason, carry that reason into the skill's progress instead of `skill failed`. The eval log then shows it.
- [ ] 5.5 Tests on the real runner shape: a `[CONTAINER_PLACE, CONTAINER_STORE]` sequence carrying the same `x`/`y`/`z`, asserting the skill's failure reason is the place's named reason; a place with coordinates conjures at that block; a place with coordinates at a non-placeable block fails and places nothing; a place never reports success while the named block is air. Fixtures use the plan shape the runner produces.
- [ ] 5.6 Mutants: drop the coordinate branch from the place (front-of-bot again) must redden the place tests; restore `finish()` overwriting the child's reason must redden the skill-reason test. Verify each applies before reading the result.
- [ ] 5.7 Reviewer PASS at the rev; lead builds jar + image + the 311-mod copy; x5 with the count/hash gate.

## 6. Split out, not in this change
- [ ] 6.1 `container_registry_pkey` duplicate on a repeated place at the same position: log-only and swallowed today (`ContainerPlaceBehavior.tick()` re-registers on every place). Backlog row, blocked on `77cfe4ec`.
- [ ] 5.0-note `CONTAINER_PLACE` reporting `containers_placed: 1` while the block is air is now 5.3 above, not a separate change.

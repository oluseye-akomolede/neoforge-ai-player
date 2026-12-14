# REVIEW eb1583e — store-in-chest-followups implementation (a, b1, b2)

Verdict: **CHANGES NEEDED**

Base: `04c414b` (PASSed spec). Rev: `eb1583e` (`store-in-chest-followups: implement spec 04c414b`).
Diff scope: 6 files, 824 insertions / 11 deletions — `agent/l3_planner.py`, `agent/plan_orchestrator.py`,
`agent/test_store_in_chest_followups.py`, `openspec/changes/store-in-chest-followups/tasks.md`,
`src/main/java/.../ContainerStoreBehavior.java`, `.../ContainerStorePlanPlacedTest.java`.

Baseline at the rev: Python followups module 18 tests OK; `openspec validate store-in-chest-followups --strict` valid rc=0.

---

## BLOCKER B1 — the Java plan-first branch is not pinned by any test (mutant J1 survives)

`orderForPlan` has a `planEntry = e;` branch that prefers the container at `planned` position
(`ContainerStoreBehavior.java:124-150`). The only test that sets a `planned` position is
`ContainerStorePlanPlacedTest.the_plan_placed_position_is_chosen_first()` — and its fixture puts the
bot at `(0,118,0)`, the plan-placed chest at `(1,118,0)` (distSqr 1), and the earlier-registered barrel
at `(-7,117,8)` (distSqr 114). **The plan-placed chest is also the nearest**, so nearest-distance sort
alone picks id 3 and the test passes with the plan-first branch disabled.

Mutant J1 (applied at the rev): delete the assignment `planEntry = e;` in `orderForPlan`
(keep the `if`/`break` so the scan runs but finds nothing). Result:

- `ContainerStorePlanPlacedTest`: `tests="5" skipped="0" failures="0" errors="0"` — all five green,
  including `the_plan_placed_position_is_chosen_first()`. `GRADLE_EXIT=0`.
- Class recompiled after the source edit (`ContainerStoreBehavior.class` 17:26, source 17:25), so the
  mutant was compiled, not a stale class.
- The other two Java callers of `orderForPlan` (`the_rest_falls_back_to_nearest_by_distance`,
  `an_unusable_plan_placed_entry_is_skipped`) never pass a `planned` position or pass a non-matching one,
  so they cannot see the branch either.
- Python tests only assert `placed_at` is attached to the directive (`test_coordless_store_gets_placed_at_from_plan_placed_chest`
  and the `_step` wiring test); none drives `orderForPlan` or the selection. The choice is Java-only.

So the spec scenario "A coordinate-free store deposits into the chest the plan just placed" and task 1.3
("chest placed at `1,118,0`, an earlier container also registered — store deposits into `1,118,0`, not the
earlier one") do not have a test that can fail when the plan-first preference is removed. What the test
pins is only "a chest that happens to be nearest is chosen" — which is the old nearest behaviour.

Fix: make the fixture discriminating — the earlier-registered container must be CLOSER than the
plan-placed chest (e.g. barrel at `(0,118,1)` near the bot, plan chest at `(5,118,0)`), so that with the
plan-first branch removed the nearest sort picks the barrel and the test reddens; or add a separate test
for that shape. Re-run the J1 mutant against it and show it now reddens exactly that one test.

## Non-blocking notes

N1. `_plan_placed_position` scans all subtasks and takes the LAST coordinate-bearing `CONTAINER_PLACE`
in the plan, including one from a subtask that is not this step's. That matches the "companion
CONTAINER_PLACE in the same plan" wording but it is "most recent anywhere in the plan"; if a later
subtask places a different chest after the store's step, this attaches the wrong (later) position to an
earlier store step. Not exercised by a test; worth a sentence or a guard if a later rev touches it.

N2. `_attach_plan_placed_pos` is called in `_step` at `:1307`, after `_block_reissued_named_place` at
`:1271`; the directive list it mutates is the one that will be dispatched. Confirmed the helper is
reached on the live path.

N3. b1/b2 are wired and tested at the rev: `_block_reissued_named_place` (`:1271`), `_record_failed_place`
(`:1344`), `_drop_craft_for_held_container` in `call_exec` (`l3_planner.py:1725`). Python tests are green.

## Not established / scope

- No trial, jar, or image on `eb1583e`; the end-to-end behaviour (a real store landing in the plan chest)
  is unmeasured. Everything here is code and unit tests.
- Only the followups Python module (18 tests) and the one Java test class (5 tests) were run at the rev;
  not the full Java or Python suites.
- Java `ContainerStoreBehavior` compiles; the Gradle run reported BUILD SUCCESSFUL.

---

Verification commands (for the record):
- `git diff 04c414b eb1583e --stat`
- `python3 -m unittest agent/test_store_in_chest_followups.py` → Ran 18 tests, OK
- `openspec validate store-in-chest-followups --strict` → valid, rc=0
- mutant: remove `planEntry = e;` in `ContainerStoreBehavior.orderForPlan` → `./gradlew --no-daemon
  --max-workers=2 --rerun-tasks test --tests '*ContainerStorePlanPlacedTest'` → BUILD SUCCESSFUL,
  tests=5 failures=0; restored to sha256 56769be8…, tree clean.

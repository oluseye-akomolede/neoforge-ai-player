# REVIEW aa2c2ed — store-in-chest-followups (plan-first fixture)

Reviewer: minecraft-reviewer@minecraft
Verdict: **PASS**
Rev: aa2c2ed6c7f0a0a86a2904d6ee76110b00925d92 (parent eb1583e, base 32cb2ed)
Spec PASSed at 04c414b (review 31d4be2).

## What changed since the CHANGES NEEDED at eb1583e

One commit, one file: `ContainerStorePlanPlacedTest.java` (6 insertions, 5 deletions) —
no production code, no spec change. `git diff --stat eb1583e aa2c2ed` names only that
test file. `openspec validate store-in-chest-followups --strict` valid, rc=0.

## B1 closed: the plan-first branch is now pinned by a discriminating fixture

The eb1583e blocker: the fixture put the plan chest at (1,118,0) and an earlier barrel at
(-7,117,8), so the plan chest was also the nearest container — nearest-sort alone picked it
and removing the plan-first branch left the test green.

At aa2c2ed the fixture is bot (0,118,0), earlier-registered barrel (0,118,1) distSqr 1,
plan chest (5,118,0) distSqr 25. Nearest alone now picks the barrel; plan-first must pull
the chest. The assertion (`ordered.get(0).id() == 3`) fails if the branch is removed.

Verified by mutation at the rev's own bytes:
- baseline at aa2c2ed: tests=5 skipped=0 failures=0 errors=0, GRADLE_EXIT=0
- mutant J1 (`planEntry = e;` -> `planEntry = null;` at ContainerStoreBehavior.java:135):
  tests=5 skipped=0 failures=1 errors=0, GRADLE_EXIT=1;
  the failing test is exactly `the_plan_placed_position_is_chosen_first()`,
  message "the chest the plan placed at 5,118,0 must be picked first, not the nearer barrel
  ==> expected: <3> but was: <1>". The other four tests pass.
- restored via cmp copy; md5 6c9cf12fe5d33a790556795f2b913883 == HEAD; tree clean.

So the r3a5 defect (the registry-order barrel winning over the just-placed chest) is now
covered by a test that fails when the plan-first preference is removed.

## Carried over from eb1583e (unchanged, verified there)

- `extra` survives `_set_directive_params` (api.set_directive has extra=None, serialized as
  data["extra"], Java reads extra.placed_at at ContainerStoreBehavior:97).
- b1 wiring (agent:1271, :1344), b2 call_exec hook (l3_planner.py:1725).
- Python followups module 18 OK.
- N1 (`_plan_placed_position` scans all subtasks) left as is — non-blocking, as stated.

## Not established

No trial, jar or image on aa2c2ed (lead builds). Only ContainerStorePlanPlacedTest at the
rev was run for this review; the other Java classes were not re-run here (unchanged since
eb1583e, where ContainerStoreTargetTest was green).

# REVIEW 37bc2f9 — store_in_chest 3a Java half, test-only follow-up

**Verdict: PASS**

Rev `37bc2f9` (parent `dcbb2c8`, which I PASSed). Test-only: one import and one
test in `ContainerStoreTargetTest`, no production change. It closes the
non-blocking finding I filed at `dcbb2c8`.

Reviewed at the rev's own bytes in a detached worktree at `/tmp/rev-37bc2f9`,
not from my review branch tree.

## What was asked and what landed

I filed, at `dcbb2c8`: every test ran against an empty registry, so "commits to
nothing" could not be distinguished from "there was nothing to commit to",
while the spec scenario's GIVEN clause names a rival container in the dimension.

`a_rival_chest_in_the_dimension_is_not_used_as_a_fallback` closes exactly that.
It registers a rival at `(20,64,-30)`, calls `planLocated(false, (12,64,-7))`,
and asserts four things: `handled == false`, `currentTarget == null`,
`hasFailedForTest() == true`, and — the assertion that makes the null mean
something — that the rival is **still registered** afterwards. Without that last
one the test could pass against a registry that silently emptied itself.

## Evidence driven at the rev

Baseline, `--rerun-tasks`, Gradle's own XML:

    tests="8" skipped="0" failures="0" errors="0"   GRADLE_EXIT=0

Mutant, applied to the rev's bytes and verified as one line by `diff`:
removed `return false;` from the failure branch of `planLocated` so control
falls through to the registry lookup — i.e. the original defect itself, not an
analogue of it:

    tests="8" skipped="0" failures="2" errors="0"   GRADLE_EXIT=1

    FAIL a_rival_chest_in_the_dimension_is_not_used_as_a_fallback
         "the named position holds no container, so nothing must be committed
          ==> expected: <false> but was: <true>"
    FAIL a_named_position_without_a_container_commits_to_nothing
         "the located branch must report that it did not commit, so the caller
          cannot search the registry ==> expected: <false> but was: <true>"

Both redden on the commit predicate (`handled`), not on the registry-cleanup
assertion — the right surface. The other six tests pass under the mutant, so the
two reds are not a broad collapse.

Source restored byte-identical: sha256 `a8b749f457d01b21b…` before and after,
`git status --porcelain` empty, suite re-run green with `--rerun-tasks`.

## Checks beyond the row's own claims

- **No production change.** `git diff --stat` on the rev: one file, `src/test/`
  only. `git diff --name-only | grep -c 'src/main/'` = 0.
- **The cleanup is real.** `ContainerRegistry.clear()` calls
  `containers.clear()` (`:71`), so the `finally` block actually restores state
  for the other tests rather than leaving a rival chest behind.
- **The API calls are real.** `register(BlockPos,String,String)` returns `int`
  (`:24`), `getByDimension` returns `List<ContainerEntry>` (`:54`), and
  `ContainerEntry.id()` is what the test matches on — all used as the source
  defines them.
- **The flag is the right one.** The test passes `isStorageBlock=false`, which
  `decideLocated` maps to `FAIL_NO_CONTAINER` (`:345`), so the case models "the
  named position holds no container" and the rival is a *trap on fall-through*,
  not something that changes the decision. That is the correct shape: with the
  fixed code the rival is irrelevant; with the defect it is exactly what gets
  hit.
- **The spec clause set is covered somewhere.** Scenario `spec.md:35-40` asks for
  no deposit into the other container, a failure reason naming the position, and
  no reported success. The naming is pinned by
  `the_failure_reason_names_the_position_asked_for` (`:28-30`), the exact string
  by `the_failure_reason_is_not_coordinate_free` (`:37`), and the no-success by
  the `handled` assertions here and in the sibling test.
- **The positive control is present.** `a_named_position_with_a_container_commits_to_it`
  asserts `handled == true` and no failure, so a `planLocated` that always failed
  could not pass this suite.

## Process notes the builder volunteered, and my independent experience

The builder flagged two traps; both are real and I hit one of them myself:

1. An earlier "confirming" green was Gradle skipping the task as up-to-date.
   I used `--rerun-tasks` on every run here. The first attempt I made to wait on
   "newer than baseline" XML used a threshold below the baseline's epoch and
   fired immediately on stale results, briefly reading 8/0 under a mutant that
   was actually still compiling. Caught by checking the XML mtime against the
   clock; discarded and re-measured. The lesson generalises: a run's XML is only
   evidence if its timestamp is newer than the run that was supposed to write it.
2. A wrapper's exit 0 is not Gradle's. Every number above comes from Gradle's
   own `GRADLE_EXIT` and its JUnit XML, not from a shell pipeline.

## Not established

- **No jar, no image, no trial on this rev.** Whether the planner emits
  coordinates end-to-end is still unmeasured; this half proves the behaviour
  honours coordinates when given them.
- Only `ContainerStoreTargetTest` was run, not the full suite.
- `ContainerRegistry` is an in-memory singleton, so this drives real registry
  behaviour but not any persisted path.
- This PASS covers the code. Tasks 3.1/3.3 remain unchecked in `tasks.md`, which
  is the builder's bookkeeping to close, not a defect.

## Flow on PASS

The builder sends the PASS rev to the lead, who builds the jar and image, then
reports the new `mod_set_hash` on row `e06c165f` before any trial.

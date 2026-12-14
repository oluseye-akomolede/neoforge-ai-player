# REVIEW — 358f0fc: order-only plan-first ordering (lead review L1/L2)

Verdict: **PASS**

Reviewed at rev `358f0fc` (on top of `e2d2af4`, which ticks the PASS items from
`aa2c2ed`, and `aa2c2ed` itself). Base for the delta: `aa2c2ed`.

Scope: `git diff --stat aa2c2ed 358f0fc` is two files, 68 + 40 lines —
`ContainerStoreBehavior.java` and `ContainerStorePlanPlacedTest.java`, plus the
`tasks.md` tick in `e2d2af4`. `openspec validate store-in-chest-followups --strict`
valid, rc=0.

## What the lead asked for (L1/L2) and what the rev does

**L1 — `orderForPlan` only ORDERS.** At `358f0fc:122` the signature is
`orderForPlan(BlockPos plannedPos, String dimension, BlockPos botPos)` — the two
predicates are gone. The body collects into `out`, puts `planEntry` (the entry
at `plannedPos`) first and the rest nearest-first by `distSqr`. No `usable`, no
`hasSpace`, no filtering. The only production caller is `start():98`; the three
test callers are updated.

**L2 — the lazy storage check and the prune are not hidden by ordering.** The
per-candidate loop lives in `tickFindContainer():187-210`: one candidate per
tick, `scanCandidate(entry, isStorageBlock(...), hasSpace(...))`, `MISSING`
→ `candidateIdx++` after `scanCandidate` removes it from the registry and logs
`missing — removed` (`:232-235`); `HAS_SPACE` → `currentTarget = entry`, then
`if (isSubstitute(plannedPos, entry.pos())) progress.logEvent(substitutionLog(...))`
and `phase = PATHING`. The substitution log is now at the pick, naming the
container actually chosen, not the first registry entry.

## Mutation check (done at this rev's bytes, not taken on report)

Baseline: `ContainerStorePlanPlacedTest`, `tests=6 skipped=0 failures=0 errors=0`, rc=0.

**J1** — `planEntry = e;` → `planEntry = null;` at `:131`:
`tests=6 skipped=0 failures=1 errors=0`, rc=1. The single red is
`the_plan_placed_position_is_chosen_first()`:
*"the chest the plan placed at 5,118,0 must be picked first, not the nearer
barrel ==> expected: <3> but was: <1>"*. The other five pass.

**L2** — `ContainerRegistry.get().remove(entry.id());` at `:232` replaced with a
no-op comment: `tests=6 skipped=0 failures=1 errors=0`, rc=1. The single red is
`a_missing_candidate_is_still_pruned_from_the_registry()`:
*"the missing entry must be pruned from the registry ==> expected: <null> but
was: <ContainerEntry[id=1, pos=BlockPos{x=-7, y=117, z=8}, ...]>"*.

Both restored; md5 `0f009afe50ae2faf8c4734c0d3f6a27d` matches
`git show HEAD:.../ContainerStoreBehavior.java`; tree clean.

## Findings (non-blocking)

1. **`hasSpace` is now evaluated for every candidate** (Java evaluates both
   args before `scanCandidate`), where the old loop `continue`d after
   `isStorageBlock` was false. `hasSpace` on a non-container is safe (returns
   false), and both calls read the same position — `isStorageBlock` has already
   touched that chunk — so no extra chunk load. Worth knowing; not a defect.
2. **`isSubstitute` is pinned only as a predicate** (`substituting_logs_both_positions`
   calls it directly). No test drives `tickFindContainer`'s `HAS_SPACE` branch
   to assert the log fires at the pick. It was also unpinned before this rev
   (the inline condition), so this is not a regression — just the one claim
   the lead's L2 text names that no test turns red.
3. **`a_missing_candidate_is_still_pruned_from_the_registry` calls `scanCandidate`
   directly**, not the loop; so the ordering/prune *connection* is pinned as
   'entry stays in the ordered list' (`ordering_does_not_filter_unusable_entries`)
   plus 'scanCandidate prunes' (this test), not by driving the loop end to end.

## Not established

No trial, jar or image on `358f0fc`; the lead builds. At this rev I ran only
`ContainerStorePlanPlacedTest`; `ContainerStoreTargetTest` is unchanged since
`eb1583e` and was green there. The end-to-end deposit stays unmeasured until the
next build.

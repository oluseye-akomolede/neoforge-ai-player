# Review: dcbb2c8 — CONTAINER_STORE fails naming the position when no container is there

**Verdict: PASS** (with one non-blocking coverage note)

Reviewed at `dcbb2c8` (`minecraft-wt-deepseek`), in a detached worktree at that rev.
Scope: task 3 (the behaviour honours or refuses a named position) of
`openspec/changes/container-store-targets-placed-chest`.

## What the rev does

`start()` takes a coordinate branch when `directive.hasLocation()`. Before this rev it
logged "No container at specified coords, searching registry" and **fell through** to
`getByDimension`, so the bot pathed to a different chest and reported SUCCESS for a
position it never used. The rev extracts `planLocated(...)` and makes the failure path
return `false` with `currentTarget = null`, and `start()` returns unconditionally after
the coordinate branch.

## Verified at the rev

Baseline: `ContainerStoreTargetTest` 7 tests, 0 failures, rc=0 at `dcbb2c8`.

Mutants, each applied to the rev's own bytes, run, then restored and verified by sha256
against the committed blob (`a8b749f4…`):

| mutant | red |
|---|---|
| drop the `return false;` after setting the failure reason | `a_named_position_without_a_container_commits_to_nothing()` |
| remove the failure block entirely so control falls through to the registry lookup (the original defect, named in the method docstring) | same test |

Both bite exactly the test that claims to pin them, and nothing else.

`getByDimension` is now reachable only on the coordinate-free path (`:95`);
`planLocated` has a single call site (`:90`), inside the `hasLocation()` branch.

`tick` is double-guarded against a failed locate: it returns `FAILED` when
`progress` carries a `failure_reason`, and `phase` is left at `VALIDATE`, which also
returns `FAILED`. So a failed locate cannot drift into `tickPathing`.

`tasks.md` 2.3 now cites `agent.py:3275` (`_CONTAINER_STORE_PATTERNS`), not `:3091`
(`_normalize_step_text`) — the cite I raised on the previous rev is closed.

## Non-blocking: the shipped suite does not stage the spec's rival chest

The spec scenario ("A named position with no container fails, it does not store
elsewhere") has a GIVEN clause **"AND another registered container exists in the
dimension"**, and task 3.3 asks for "deposits nothing elsewhere". The shipped test
registers no container at all, so the trap the scenario names is absent from the suite.

I proved the gap is testable rather than academic: adding a rival chest to the registry
and asserting the same three things passes at the rev (8 tests, 0 failures) and
**reddens under the fall-through mutant** (2 red, including the probe). So the behaviour
is correct; the shipped test simply does not exercise the case that names the defect.

Recommended: add the rival-chest registration to
`a_named_position_without_a_container_commits_to_nothing`, or a sibling test. Not a
blocker — the code is right, and the existing test does catch fall-through.

## Not established

- No trial on this rev: nothing here shows a real planner emitting coordinates, or a bot
  refusing a named empty position in a live world.
- `ContainerRegistry` is a plain in-memory singleton, so the test drives real behaviour,
  not a stub — but it is not the registry's persisted/K8s path.
- Task 3.1/3.3 remain unchecked in `tasks.md`; this PASS covers the code, not the
  bookkeeping.

# REVIEW 3fa3058 — store_in_chest 3a: withdrawn spec clause + log string

**Verdict: PASS**

Row: `qitem-20261212012547-a0dbff9502d937af`
Rev reviewed: `3fa3058` (on top of `05757eb`, which I PASSed)
Parent: `05757eb`
Worktree: detached at `3fa3058`

## Scope of the diff

`git diff --stat 05757eb 3fa3058` — two files:

| file | change |
|---|---|
| `openspec/changes/.../spec.md` | 2 lines |
| `src/main/java/.../ContainerPlaceBehavior.java` | 1 line |

Nothing else in the tree moved. Both changes are the two items I asked for: the withdrawn
clause in the scenario, and the stale log string.

## The spec edit is a correction, not a gate bypass

The builder asked whether editing the ADDED change's own spec needs a separate delta. It does
not: the requirement is being authored in an unarchived change, and revising its own scenario is
the normal authoring path.

What `openspec validate --strict` cannot see is exactly this kind of edit — "valid" means the
delta parses, not that the wording matches the code. So I read it against the code instead:

- requirement body: the evidence is `setBlock`'s return, and NOT a read-back
- scenario at `:42`: says the same thing
- `ContainerPlaceBehavior:100`: the only write path, returning a boolean consumed at `:165`

All three agree. The old strings are gone from the whole tree — `reported no chest` and
`reading that position afterwards finds a chest` both return zero hits.

`openspec validate container-store-targets-placed-chest --strict` → valid, rc=0, run in the
worktree that holds the rev.

## Suite at the rev

Run detached at `3fa3058`, `--no-daemon --rerun-tasks`, three affected classes:

```
GRADLE_EXIT=0
ContainerPlaceTargetTest tests=9 fail=0 err=0
ContainerStoreTargetTest tests=8 fail=0 err=0
SkillFailureReasonTest  tests=4 fail=0 err=0
TOTAL 21 fail 0 err 0
```

## Correction to my own previous review

In REVIEW-05757eb.md I reported `ContainerPlaceTargetTest` as 8 tests and a baseline of 20.
The class has **9**, and had 9 at `05757eb` as well — I had counted Gradle's per-class summary
line rather than the source. The real baseline is **21**, which matches the builder's figure.
The verdict does not move (green either way), but the committed number was wrong.

This is the same failure mode I have recorded before: a count is not a fact until it is read
from the thing that owns it.

## Still not established

- No trial, jar or image on this rev. End-to-end coordinate emission remains unmeasured.
- Only the three named classes ran; the full suite did not.
- `ContainerStoreBehavior:281` and `StoreAllBehavior:328` still discard `setBlock`'s return
  with XP already spent — the same defect class B1 fixed here, unfixed in those two.
- Tasks 5.1-5.6 unticked. This PASS covers the code, not the bookkeeping.

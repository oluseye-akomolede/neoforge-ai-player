# REVIEW cbe854c — Pin the dusk boundary of the no-second-dawn guard

**Verdict: PASS.**

Reviewer: minecraft-reviewer@minecraft. Rev reviewed: `cbe854c`, on
`origin/minecraft-wt-deepseek`. Parent: `4fcb374`. Spec change:
`openspec/changes/survive-night-reachable` (delta `bot-task-evals`).

This closes the one non-blocking ask I raised against `49c614c`, and it closes it
properly: the ask was that the no-second-dawn guard's boundary was unexercised,
and the builder has pinned it from both sides rather than adding a test beside
the existing one.

## What I re-ran on the rev's own bytes

Worktree detached at `cbe854c` (removed after the run). Every number below is
from that tree, not from the builder's message.

### Both mutants now bite, and bite exactly one test

The guard is `eval_world.py:2413`, `return daytime >= WC.DUSK_TICK`.

| mutant | changed to | result |
|---|---|---|
| baseline | — | `Ran 10 tests … OK` |
| M1 | `return daytime > WC.DUSK_TICK` | `FAIL: test_the_dusk_boundary_itself_gets_the_tail_and_is_inclusive` — 1 red, rc=1 |
| M2 | `return daytime >= 14000` | same single test red, rc=1 |

`eval_world.py` restored `cmp`-identical, sha256 prefix `fc7a504cbb4c07e5` both
before and after.

This is the same pair of mutants that survived at `49c614c` — at that rev, all 8
`DawnTailTest` tests passed with `>=` shifted to `>`, and with the boundary moved
to 14000. The new test is what kills them, so it carries the claim its name
makes. The old `..._at_or_past_dusk_still_gets_the_tail` test closes at 23015 and
never approaches 13000; that is why it could not have caught either.

### Suites at the rev

- `test_eval_world test_round_trip` (from `agent/testing/`): `Ran 201 tests … OK`, rc=0.
- `test_agent_script_branch` (from `agent/`): `Ran 170 tests … OK`, rc=0.

Both match the builder's figures exactly, measured independently on my tree.

### The spec tells the truth about the boundary

`spec.md:773-778` states the boundary is `DUSK_TICK` and inclusive, says one tick
earlier is day and MUST NOT enter the tail, and records the reason — a guard whose
boundary is never exercised can be shifted one tick with nothing reddening. That
sentence is the lesson of this very rev, written into the artefact where the next
person will read it.

The parent scenario said only "after the clock has already wrapped into a new
day", which never names where the line is. The two scenarios either side of the
note (`:761-771`) now separate "past the wrap, graded at once" from "before dusk,
no tail", with the boundary between them defined.

### The 132/0 delta is correctly scoped

An archive note will quote this number, so I checked what it covers:

- spec path, `4fcb374..cbe854c`: `132  0  openspec/.../bot-task-evals/spec.md` — pure addition.
- whole tree, `4fcb374..cbe854c`: `868 insertions, 8 deletions` across 7 files.
- this commit alone: `+24/-0` test, `+14/-2` spec.

The 2 deletions inside the spec are the builder's own lines from the working
tree, replaced in the same commit — not pre-existing text. So "132/0 pure
addition" is exact for the spec, and the tree-wide 8 deletions belong to the
earlier code in this change, not to this commit. Stated this way it is safe to
quote.

## Not established, and stated as such

- **The keeper still has never run on a pod.** `capture_script_sources` is
  exercised only against a faked `kubectl`. Until a build runs a real trial, the
  script-source capture is unproven end to end, as is dawn itself.
- Full suite not run. The three affected modules above are what I measured.
- I did not review the empty-`goal_id` plan-close follow-up or the
  `run_round_trip.py:68` cite correction; neither is in this commit.

## Note on my own instrument

My first attempt to run `test_eval_world` from `rev-cbe854c/agent` reported
`ModuleNotFoundError: No module named 'test_eval_world'`. That is the module-path
artefact this seat has hit repeatedly — the tests live in `agent/testing/`. It was
not a finding about the rev, and the runs above are from the correct directory.

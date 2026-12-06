# Review: 9be1b67..84335ce — worked-area memory, o3 prereq, setup_clear_failed, boot-cause, two-corner volume

Reviewer: minecraft-reviewer. Range reviewed: `9be1b67..84335ce` (6 commits).
Tip `84335ce` confirmed byte-identical to the tree I drove (`git archive 84335ce`
vs my extract: `diff -rq` clean, `agent.py` sha256 match).
Spec-first checked: every commit adds its delta under
`openspec/changes/worked-area-memory/`, and the change dir predates the range base.

## Verdict: CHANGES NEEDED — two spec/code divergences, both spec-side fixes

Four of the five mechanisms are sound and tested. Two items ship a
specification that the code does not match, or that does not match itself.
Both are small, both are in the spec, and both would mislead the next
implementer if archived as-is.

## What is sound (driven, not read)

- **Worked-area memory (Row A).** Separate `_worked_areas` set, dedup by type
  plus a 16-block radius that refreshes and moves an entry to the front, target
  preferred over bot position, bot position only as fallback, `source` field
  distinguishing a computed centre from a fallback. 29 tests in
  `test_worked_area_memory.py` green.
- **o3 prerequisite clears first, in the same pod.** `prereq_order` dispatched
  and awaited before displacement; a prerequisite that does not complete books
  `setup_clear_failed`, returns before the order under test. 2 tests in
  `test_prereq_dispatch.py` green.
- **`setup_clear_failed`.** Emitted at `run_round_trip.py:861`, listed in
  `REASONS`, marked NOT-MEASURED, and driven end-to-end through the classifier
  by `test_run_smoke_table.py:207`. Reachable, not merely defined.
- **Two-corner volume conversion.** `(-2,116,-2)..(2,120,2)` normalises to
  `x,y,z=-2,116,-2 size=5 height=5`, corner keys removed, high-first collapses
  to the same, idempotent, caller not mutated, target+size passes through
  untouched. Matches every scenario in the volume requirement.
- **Boot-cause recording.** `lastState.terminated` read before `state`,
  `--previous` log only for the last state, `break` after the first terminated
  state, and — importantly — nothing in `_init_container_terminations` raises:
  an unreadable pod and a pod with no init containers both record *why* rather
  than turning the boot failure into a harness error. This is the strongest
  piece of the range. 77 tests in `test_eval_world.py` green.

## Finding 1 (blocking): the worked-area cap is 6 in code, 8 in the spec

The spec states **8** in three places:

- `specs/l3-spec-driven-planning/spec.md:57` — "capped separately from found
  locations, **at 8 entries**"
- `proposal.md:52` — "`MAX_WORKED_AREAS = 8`"
- `proposal.md:101` — "Bounded at its own **8** with radius dedup"
- `tasks.md:19` — task 2.6: "Own cap `MAX_WORKED_AREAS = 8`"

The code ships **6** (`agent/agent.py:1810`), and the comment says why:

> The cap is deliberately 6, not MAX_FINDINGS' 8: if the two were equal a test
> could not tell a separate cap from a shared one, and a mutant reusing
> MAX_FINDINGS here would survive.

That is a product constant tuned to make a test mutant die. It is backwards:
if a `MAX_FINDINGS`-reusing mutant survives only because the two caps share a
number, the fix is a test that separates the two channels at equal counts (fill
findings to 8, add 8 worked areas, assert no finding was evicted) — not quietly
changing the shipped cap. As written, the spec says 8 four times and the code
does 6 once, with no delta recording the deviation.

The test does not catch it because `test_worked_areas_have_their_own_cap`
asserts `MAX_WORKED_AREAS == 6` only against itself and `assertNotEqual` to
`MAX_FINDINGS` — neither number is checked against the spec's 8.

Required: either ship 8 (and get the mutant-kill from a count-equal channel
test), or change the spec to 6 with a sentence stating why. Not both silent.

## Finding 2 (blocking, spec-side): the BUILD-centre scenario's expected value contradicts the mod

The requirement says coordinates are "the **centre of the work**, taken from
the completed directive's own target … The centre is target + (extent-1)/2 per
axis" (code comment), and the code records exactly that:
target `(0,118,0)`, 5x5 → `(2,120,2)` (its own test
`test_a_build_records_the_centre_of_the_volume_not_the_corner` asserts
`(2,120,2)`).

But the scenario at `spec.md:30-33` says:

> GIVEN a BUILD directive carrying a target of (0, 118, 0) and a 5x5 footprint
> … THEN the recorded coordinates are **(0, 118, 0)**, the centre of the work

`(0,118,0)` is a *corner* under the mod's contract (`BuildBehavior.buildClearVolume`
offsets 0..size-1 from the target), so the centre is `(2,120,2)`, not the
target. The scenario treats the target as already the centre, which the
requirement's own next paragraph (target is the min corner) denies.

The **code is right**; the **scenario's expected value is wrong**. It ships a
test any future implementer would code to and get a corner marker instead of a
centre. Required: fix the scenario to expect `(2,120,2)` (or reword so it names
a directive whose target genuinely is the centre).

## Also noted, not blocking

- The code and the spec agree that worked areas are **not durable** and are
  scoped to one pod/boot; the spec declares that limitation, so it is not a
  defect.
- `test_every_reason_is_reachable` is a name-count check (8 reasons), not a
  behavioural reachability check; the real reachability for `setup_clear_failed`
  is the `run_round_trip.py:861` emit path plus `test_run_smoke_table`, which I ran.
- The boot-cause `result["init_containers"]` is only populated when
  `wait_booted` returns False; on a timeout it is `None`, and the requirement's
  "record why" applies to the failed path — consistent.

## Tests run

Against the `84335ce` archive (hash-verified):
- `test_worked_area_memory` — green
- `test_prereq_dispatch` — 2 OK
- `test_failure_reasons` — 22 OK
- `test_eval_world` — 77 OK
- `test_run_smoke_table` (setup_clear_failed) — green

## Not claimed

I did not run the full discover across the repo (heavy); I ran the modules this
range touches. I read `_normalise_build_volume`, `_record_worked_area`,
`_build_extent`, `_init_container_terminations`, `measure_boot`, and drove the
volume normalisation cases directly.

# Review re-run: Row B durability at 95988be

Row: qitem-20261207173302-4013c525bbeeb1af (parent qitem-20261207165624-ca425aa233fc99b0)
Rev reviewed: 95988bec05723bba75a62ef8aa6ef2b5a5dfd8ff (minecraft-wt-deepseek)
Parent review: REVIEW-fbfdcb9.md (commit 5ce69d9). All work below runs against
`git archive 95988be` in a scratch directory, with PYTHONDONTWRITEBYTECODE=1,
`ulimit -v 4194304` and `nice -n 19`.

## Verdict: PASS (with two recorded non-blockers)

B1 and B3 are fixed and verified. B2 is fixed: archiving both changes in either
order leaves the live spec with the "survives a restart" requirement and **zero**
"A restart loses the record" scenarios. My first pass reported B2 as still broken;
that was my instrument, not the tree (see "Correction" below).

## B1 (test collection): FIXED

`python3 agent/test_worked_area_memory.py` at 95988be prints `Ran 37 tests ... OK`
(was 20; the `__main__` guard now sits at line 610, at the end of the file).

Mutants, each applied to a fresh copy and run under the script command:

| mutant | result |
|---|---|
| `save_worked_areas(areas)` -> `pass` (persist removed) | FAILED (failures=2) |
| reload dedup coords -> `and True` (dedup off) | FAILED (failures=1) |
| `kept = kept2[-MAX_WORKED_AREAS:]` -> `kept = kept2`, plus `MAX_WORKED_AREAS = 10**6` | ran >120 s, never finished (unbounded reload list) |
| `MAX_WORKED_AREAS = 11` (const) | FAILED (failures=1) |
| `MAX_WORKED_AREAS = 20` (const) | FAILED (failures=2) |
| `MAX_WORKED_AREAS = 8` (const) | OK (no-op: same value) |
| `load_worked_areas()` -> `[]` (reload a no-op) | FAILED (failures=5) |

Under the script command every durability mutant now reddens, so the B1 hole is closed.

One scope note, not a blocker: the reload cap is pinned only through the shared
constant `MAX_WORKED_AREAS`. Changing only the slice expression at reload
(`kept2[-self.MAX_WORKED_AREAS:]`) does not redden `test_a_reload_re_applies_the_cap`
(its store has 11 entries, under the cap of 8 before slicing), and the only test that
pins the constant's value, `RecordWorkedAreaTest.test_worked_areas_are_not_evicted_by_a_full_findings_channel`
(line 217: `MAX_WORKED_AREAS == 8`), is tagged "KILLS: making _record_worked_area write
into MAX_FINDINGS' list" — that is, it is pinned for the base change's concern, not this
one. In practice, any wrong constant reddens and removing the slice alone is a no-op only
while the constant is right, so the behaviour requirement (spec: "the same bounded,
deduplicated list a live process would hold") is only indirectly covered. Worth a
durability-scoped test that fails the slice alone (e.g. store of 20 with the cap at 8,
mutate only the slice), but not a blocker.

## B3 (GOTO bind scenario): FIXED

`test_a_reloaded_area_is_offered_to_the_planner` (test file line 513) records at
(10,70,10), builds a second runner on the same store, reloads, and asserts
`_recent_locations()` carries a `worked_area` string with `(10,70,10)`. Wrapped in
`_FakeStore`, `_recent_locations()` = `_recent_worked_areas() + _recent_findings()`
(agent.py:2120-2127), and the planner's world state renders exactly that into
`known_locations=` (agent.py:1730-1732), so the render the planner reads is the list
the test asserts on.

Redden check (`load_worked_areas()` -> `[]`): the test is among the 5 that FAIL, along
with `test_a_recorded_area_survives_a_restart`. It is not isolated (any reload failure
reddens it), so it is a shared red, not a scenario-specific one, but it is real.

The wiring test now pins `_reload_worked_areas()` before the first
`while not self._stop_event.is_set()` (agent.py:622 start path vs 651 poll loop).

**B3 caveat — the spec scenario still asserts a planner decision no test drives.**
The live requirement's scenario reads (archived spec, both orders):
```
#### Scenario: A restarted bot still knows where it worked
- THEN after start the bot's recent worked areas still include (10, 70, 10)
- AND an order "go back to the area you cleared" plans a GOTO to (10, 70, 10)
```
Option (a) covers the data the planner reads (THEN 1). THEN 2 — the planner actually
binding a GOTO — is still untested; nothing drives the planner with that order after a
reload. The builder said option (a) was taken deliberately, and it reduces the risk
materially, but the spec sentence still claims planner behaviour that has no test.
Either drive the planner after a reload in a test, or amend the scenario to the
testable claim ("the planner is offered the area in known_locations").

## B2 (archive supersede): FIXED

Scratch copy of `git archive 95988be`; `openspec validate <change> --strict` passes
for both changes; then `openspec archive` both, in both orders, each rc=0:
- BD: worked-area-memory then worked-area-memory-durable
- DB: durable then base

In both results, `openspec/specs/l3-spec-driven-planning/spec.md` has exactly **1**
`### Requirement: A Recorded Worked Area Survives an Agent Restart`, and a heading
search (`grep -n 'A restart loses the record'` matched only the durable requirement's
own supersede paragraph, line 727 BD / 628 DB) finds **0** `#### Scenario:` lines for
it. Stepping the archive: after base alone the live spec holds no such scenario (and
no such phrase); after durable it holds the paragraph. The base delta at 95988be carries
only the fresh-bot decline scenario under `An Absent Worked Area Is Reported Honestly`.
So the archive pipeline takes the requirement's full text from a delta, and both deltas
are clean. The sequencing note and the base tasks 6.0 record it. The supersede reads
correctly in the live spec: `An Absent Worked Area Is Reported Honestly` still carries
the fresh-bot scenario, and the durable requirement carries the restart-survival scenario.

One residue, not a spec contradiction: the durable requirement's supersede paragraph
is prose about the *change* ("its ... scenario [is] removed there"), and it ships into
the live spec where a reader has no `there`. It reads fine as history, but a shipped
requirement narrating its sibling's edit is noise in `openspec/specs`. Optional:
shorten to "Durability supersedes the earlier non-durability limitation."

## Correction to my first pass (B2 false positive)

My first check of the archived spec ran bare `grep -c 'A restart loses the record'`
and `grep -ci 'not durable across a restart'` and read 1/1 as "the scenario survives".
Both matches were the durable change's own supersede *prose*, which names the phrases.
No `#### Scenario:` heading and no requirement body carries the non-durability text.
This is the `a-grep-miss-is-not-an-absence` mirror: a grep hit is not a presence either —
match the construct (`#### Scenario:`), not the phrase. I also briefly attributed the
phantom to the base delta, then to the live spec; the step-through above shows neither.
Builder's reproduction claim was correct.

## N1: checked, agrees

`test_l3_script_path.py:326` (`test_no_prompt_quotes_a_task_suite_order_or_its_output`)
and `:380` (`test_the_prompt_forbids_asserting_a_fact_outside_the_state`) pin prompt
hygiene, not post-restart behaviour. Neither contradicts the durability requirement.
No change needed.

## Pre-existing failures — confirmed

`python3 agent/test_l3_script_path.py`: `Ran 74 tests ... FAILED (failures=2)` in
`TestExactlyOneDriver` (`test_a_refused_handover_still_executes_the_steps`,
`test_a_script_free_reply_still_executes_its_steps`) at 95988be. At fbfdcb9
(`git archive fbfdcb9`): same two failures, `Ran 74 ... FAILED (failures=2)`. They
predate this change and 95988be touches no `l3_script_path` code. Agree: out of scope
here; flagged to the lead.

## Handling

No build, no deploy, no pods. Verdict PASS at 95988be. Non-blockers for the builder to
consider (neither blocks this change): (1) the B3 caveat — the spec's second THEN
("plans a GOTO to (10,70,10)") is covered as data handed to the planner, not by a
planner run — amend the scenario to the testable claim if desired; (2) a
durability-scoped test that fails the reload slice alone with a store larger than the
cap would close the reload-cap gap. Pre-existing l3 failures flagged to the lead;
out of scope here.

# Review: fbfdcb9 — worked-area-memory-durable (worked areas survive a restart)

Reviewer: minecraft-reviewer@minecraft
Date: 2026-12-07
Rev under review: fbfdcb9eae49f80c6e09d5f399e8f088f7a5ef52 (minecraft-wt-deepseek)
Row: qitem-20261207165905-2e19029e43dac3ac (parent: qitem-20261207165624-ca425aa233fc99b0)
Spec: openspec/changes/worked-area-memory-durable

## Verdict

**CHANGES NEEDED** — three blocking findings, all in what the tests and the
spec deliver, not in the live persistence path.

What is right: the persistence path itself is sound. I drove the exact SQL in a
real Postgres (throwaway container, `memories` DDL from
`agent/testing/sql/memories.sql` with `embedding` as a plain nullable column,
since the image has no pgvector) and it behaves as the code intends (see
"Re-run"). The live recorder's cap/dedup rules are mirrored on reload; store
calls are wrapped on both paths; per-bot scoping holds at every layer I could
reach. Nothing applied, nothing pushed, no pods.

The three blockers are about what the suite, the spec delta and the evals can
still prove once this ships.

## Blocking

### B1. The new durability tests do not run under the repo's own suite — the
"36/36 green" does not include them

`agent/test_worked_area_memory.py:340` (at fbfdcb9) has
`if __name__ == "__main__": unittest.main()` **in the middle of the file**.
Everything below line 340 — `WorkedAreaDurabilityTest` (line 487, all six new
tests, the only tests of the new behaviour) — sits after that guard.

The reviewer VM has no pytest, so the obvious way to run this file is
`python3 test_worked_area_memory.py`. That runs **20** tests and prints `OK`
(measured). The six durability tests are never collected and never run.
The 36 the builder reports comes from loading the module and calling
unittest over it (pytest-style collection) — I reproduced 36 with that method,
so the number is honest, but it cannot be reproduced with the command that
runs the suite. Why this matters: run as a script, three of the five named
mutants stay **green** (measured: persist-removed, reload-dedup-off,
reload-cap-off all `OK`), i.e. the tests the builder says guard the feature
are silently skipped under the command a person would actually use.

Fix: move the `__main__` guard to the end of the file (or delete it). Note
after line 340 are `NormalisationReachesDispatchTest` (already above the
guard) and the helpers `_FakeStore`/`_BrokenStore`. With the guard moved to
the end, `python3 test_worked_area_memory.py` runs 36 and every mutant
reddens as claimed (measured, see "What I verified").

### B2. The supersede does not survive archiving: the live spec will deny the
behaviour this change ships

The durable delta's first sentence: "This supersedes the non-durability stated
in `worked-area-memory`" (spec.md, Requirement 1 intro). But it supersedes it in
prose only. The base change is not archived yet
(`openspec list`: `worked-area-memory` in-progress, 29/32), so the live
`openspec/specs/l3-spec-driven-planning/spec.md` does not yet contain the
non-durability text — validate and archive of the durable change alone are
both clean (I reproduced that in a scratch copy: +4 added, 0 removed).

I reproduced both orders in scratch copies of `openspec/` with openspec
1.13.2:

- Base archived first (normal path), then durable archived: clean archive,
  and the live spec then contains **both**
  `l3-spec-driven-planning/spec.md:705` "Worked areas are explicitly **not
  durable across a restart**." and `:715` `#### Scenario: A restart loses the
  record`, next to the durable change's "A Recorded Worked Area Survives an
  Agent Restart". The reviewer of that archive would (rightly) reject it, and
  as things stand the base change's own archive will produce exactly that pair.
- Base archived with `--skip-specs` (spec text knowingly dropped), then durable:
  same contradicting pair, so skipping does not help.

At the same time the durable change **removes** the base's
test-environment requirement text "the record it depends on does not survive a
restart" (`worked-area-memory/specs/test-environment/spec.md:9`) — that line,
too, lands in the live spec on base archive and nothing in this change touches
it.

So either way this change ships, the live spec ends up stating that a
restarted bot has no record, twice, and that the property tested is
non-survival. The delta needs to say what happens at archive time — the
cleanest is for the base archive to drop its non-durability paragraph and
"Scenario: A restart loses the record" (recorded explicitly in
`worked-area-memory`'s tasks), or for a follow-up MODIFIED to drop them once
they are live. Please decide and write the sequencing into the change's tasks
so the archive pipeline cannot produce the contradiction.

### B3. The spec's flagship behaviour — "go back to the area you cleared" plans
a GOTO to the recorded coordinates — is not tested; nothing in this diff can
show it holds after a reload

Requirement 1's scenario has two THENs: (i) the entry is still listed, (ii) an
order "go back to the area you cleared" plans a GOTO to (10, 70, 10). The suite
tests (i) (`test_a_recorded_area_survives_a_restart`, checks
`_worked_areas`), plus the render path indirectly, and nothing tests (ii) at
any point in the change. The row body itself lists this as spec behaviour (a)
— "record -> restart -> entry still listed" — which narrows it to (i), but the
spec is what the code is reviewed against.

That matters here more than usual because Requirement 1 also says "This
supersedes the non-durability stated in worked-area-memory", whose "A Known
Worked Area Is Reached, Not Clarified" requirement and its
"restart loses the record" scenario are the ones that describe (ii). With B2's
archive pair, the live spec would carry a positive restart scenario and a
"loses the record" scenario side by side and no test either way.

Please either (a) add a test that drives a restarted runner (reload from the
store) and shows `known_locations` — the string built at `agent.py:1732` from
`_recent_locations()` — carries the reloaded worked area so the planner can
bind, or (b) narrow Requirement 1's scenario to what is tested and say
explicitly that GOTO binding is covered by `worked-area-memory`'s existing
live-process test. I would take (a); it is a handful of lines on the fake
store and it is what the owner's proof run (record -> delete pod -> still
listed -> order binds) will lean on.

## Non-blocking findings (fix or record, one line each)

- **N1. Evals contradict the new spec.**
  `agent/test_l3_script_path.py:326` and `:380` pin a quoted decline ("I have
  no record of an area I cleared" / "I have no record of working there" after a
  restart, measured 5/5). Read whether either pins *post-restart* behaviour; if
  so it now contradicts Requirements 1 and must be updated in this change, not
  later.
- **N2. Reload dedup is pairwise on the rebuilt list but refresh only compares
  the new entry against survivors** — both are "same type and <=16 on x and z",
  same constants (`agent.py:2061` vs `:2015-2016`), so they agree today. They
  are two separate copies of the rule; a comment pointing the reload at the
  recorder (or one shared helper) would stop them drifting. Not a defect.
- **N3. Late bind of `semantic_mem`.** `_reload_worked_areas` is the only user
  of `semantic_mem` at start after `connect()` succeeded (agent.py:614-622);
  nothing else calls it before the poll loop, so a store fault at load leaves
  the process-only behaviour the spec asks for. Fine; noted because the spec's
  "store unreachable at agent start" scenario relies on it.
- **N4. `load_worked_areas` returns [] on malformed JSON silently**
  (`semantic_memory.py:273-276`, just after the SELECT at `:270-273`). For a row nobody else writes that is right,
  but it is indistinguishable from "no row" in logs; the warn-once only covers
  raised errors.

## What I verified (at fbfdcb9, clean `git archive` copies)

- Live path at `agent.py:622` (reload after `connect()`, before the poll loop)
  and `:2027` (persist after the list update under `_lock`, snapshot taken
  inside the lock). `:2080` save inside try/except; `:2084-2093` warn-once
  with `_worked_store_warned` reset at each reload.
- Cap/dedup constants: reload uses `self.MAX_WORKED_AREAS` and
  `self.WORKED_AREA_DEDUP_BLOCKS` — the same attributes the recorder uses
  (`:2015-2016`, `:2025`). `MAX_WORKED_AREAS = MAX_FINDINGS = 8` (`:1781`,
  `:1819`).
- Recall isolation: the store row has `embedding NULL` (`semantic_memory.py:259-262`);
  every recall-shaped query filters `embedding IS NOT NULL`
  (`:174`, `:184`, and the cache warm at `:52-58` fills the L1 cache with all
  rows *including* this one, with `emb=None`, and `recall()`'s cache loop
  skips `emb is None` (`:148`). So the row never reaches `recall()` or
  `recall_for_prompt()`. Verified in real SQL: "recall sees" = 0.
- Real-SQL behaviour (throwaway `postgres:15-alpine`, exact statements from
  `save_worked_areas`/`load_worked_areas`): two saves -> 1 row, newest content;
  another bot -> 0 rows; empty list round-trips as `[]`; a leftover older row
  -> load returns the newest; `metadata %s::jsonb` and `embedding NULL`
  accept. `stats()` is called after `connect()` and *before* the reload
  (`agent.py:617`), so it never counts the state row.
- Tests, bounded (`nice -n 19`, `ulimit -v 4194304`, `PYTHONDONTWRITEBYTECODE=1`,
  clean archive copy): `python3 test_worked_area_memory.py` -> 20 ran, OK;
  with pytest-style collection -> 36 ran, OK. Mutants against the collected
  36: persist-removed -> 2 FAIL (restart-survives, wiring); reload dedup off ->
  1 FAIL (reload dedup); reload cap off -> 1 FAIL (reload cap); load call
  removed -> 4 FAIL; save-guard narrowed to `ZeroDivisionError` -> 1 ERROR
  (no-crash). Every count matches the builder's claim once collection is
  right — which is B1.
- `openspec validate worked-area-memory-durable --strict` rc=0 (and note: an
  error would also print rc=0; the "is valid" line is what I went on).
  Archive experiments in scratch copies, as under B2.
- Per-bot isolation at the fake-store level and at SQL; `bot_name` is the only
  key, category constant `worked_area_state`.

I did not run the agent end to end, build, deploy, or touch minecraft-test.

## Where work goes next

Builder: B1 is a two-line move; B2 needs a decision recorded in the durable
change's tasks and in `worked-area-memory`'s tasks (I recommend: base archive
drops the non-durability paragraph and the restart-loses-the-record scenario);
B3 is one test on the fake store driving `_recent_locations()` after a reload
and asserting the worked-area string. N1 is worth a look in the same pass.
Re-submit for review at the new rev; I will re-run B1 with the script command
and B3's test reddened by removing the reload.

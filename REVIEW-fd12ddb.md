# REVIEW fd12ddb — worked-area memory: cap 6->8 and the BUILD-centre scenario

Verdict: **PASS** (both `dd99015` blockers closed)

Rev reviewed: `fd12ddb7abf76c8e0a0802e4050d675315a00c25`, parent `84335ce`.
Reviewed against `dd99015` (my CHANGES NEEDED on `9be1b67..84335ce`).

Scope of the rev, from `git diff 84335ce fd12ddb --numstat`:

```
11  4   agent/agent.py
37 13   agent/test_worked_area_memory.py
 4  1   openspec/changes/worked-area-memory/specs/l3-spec-driven-planning/spec.md
23 23   openspec/changes/worked-area-memory/tasks.md
```

Four files, and every one of them belongs to this change. No unrelated spec
edit rides along (`unrelated-spec-edits-ride-in-code-commits`).

Method: `git archive fd12ddb` into an empty dir, `agent/agent.py` sha256
`c8255fa3d333361e0648504006d7ca63e97f2bf0acb2474602753ef7cadcf92b` matched
against `git show fd12ddb:agent/agent.py` (identical), then ran the module and
three mutants from that archive — each mutant on its own fresh copy with
`__pycache__` cleared.

## Blocker 1: `MAX_WORKED_AREAS` was 6 against a spec that says 8 — CLOSED

`agent/agent.py:1817` now reads `MAX_WORKED_AREAS = MAX_FINDINGS`, and
`:1779` reads `MAX_FINDINGS = 8`. That is the spec's number, in the spec's own
terms: `specs/.../spec.md:60` ("capped separately from found locations, at 8
entries"), `proposal.md:52` (`MAX_WORKED_AREAS = 8`, "a **separate** cap"), the
proposal's later summary ("Bounded at its own 8"), and `tasks.md:19` (2.6).

The defect I raised was not the value alone — it was the value being justified by
the test ("if the two were equal a test could not tell a separate cap from a
shared one"). That justification is gone from both the constant's comment and
the test, and the discrimination moved into behaviour. I checked the property
rather than the assertion, because `assertNotEqual(MAX_WORKED_AREAS, MAX_FINDINGS)`
appearing to be replaced by `assertEqual(MAX_WORKED_AREAS, 8)` could equally
have replaced a behaviour test with a hopelessly weak one. It did not:

- `test_worked_areas_are_not_evicted_by_a_full_findings_channel` fills `_findings`
  to `MAX_FINDINGS` (8 distinct structures, count asserted), snapshots
  `list(self._findings)`, then fills `_worked_areas` to `MAX_WORKED_AREAS` (count
  asserted) and asserts the findings list is **equal** afterwards — order
  included — plus `assertIsNot` on the two list objects.
- `test_worked_areas_do_not_displace_findings_when_either_is_full` checks the
  other direction: a full worked-area channel does not block a finding, and a
  finding does not evict worked areas.

Both run with the two caps **equal** at 8, which is the only case in which a
shared list or a shared cap could hide.

Mutants, run from the clean archive:

| Mutant | Removes | Result |
|---|---|---|
| m1: `self._worked_areas = kept[...]` -> `self._findings = kept[...]` | the separate list | **15 of 30 red** (11 ERROR + 4 FAIL) |
| m2: m1 plus `_record_finding` writing `self._findings = self._findings + [entry]` | the separate list and the shared write path | **4 of 30 red**, including both tests named above |
| m3: `out_extra["size"] = max(hi[0]-lo[0], hi[2]-lo[2]) + 1` -> drop the `+1` | the inclusive-corner arithmetic | **5 of 30 red**, including `test_the_normalised_extent_clears_exactly_the_named_box` |

The commit message's claim that "a mutant reusing `MAX_FINDINGS` changes no
behaviour" is correct and worth recording: with both caps 8, `reusing MAX_FINDINGS`
is no longer a behaviour change at all, so the old justification was defending a
mutant that does not exist. The mutants that do matter are the shared list and
the shared write path, and both redden.

## Blocker 2: BUILD-centre scenario expected `(0,118,0)` — CLOSED

`openspec/changes/worked-area-memory/specs/l3-spec-driven-planning/spec.md:30-37`
now reads, in full:

- target `(0,118,0)`, 5x5 footprint
- **AND that target is the volume's MIN CORNER, as the mod reads it**
- **THEN the recorded coordinates are (2, 120, 2), the centre of the work**
- **AND not (0,118,0): the target is a corner, so recording it as the centre
  would put the marker on the corner of the hole**

That matches the code and its test exactly:
`test_a_build_records_the_centre_of_the_volume_not_the_corner` asserts
`(2,120,2)` and `source == "directive_volume_centre(5x5)"`; the code computes
target + `(size-1)//2` / `(height-1)//2` (`agent.py`, `_record_worked_area`),
with the extent read through `_build_extent`, which mirrors the mod's own
defaults (23x12) and clamps (32x24). The scenario now says out loud what the
requirement's own volume paragraph implies, so the two no longer contradict
each other. I also re-read the two adjacent centre tests:
`test_a_build_centre_uses_the_mods_own_defaults` -> `(21,75,21)` for corner
+11/+5, and `test_a_build_centre_is_clamped_like_the_mod` -> `(15,75,15)` for a
64x99 ask.

## What I ran

From the clean `fd12ddb` archive:

- `agent/`: `python3 -B -m unittest test_worked_area_memory` -> **Ran 30, OK**
  (the `ResourceWarning: unclosed file` lines are from the AST helper's
  `open(...).read()`; cosmetic, not a finding).
- `agent/testing/`: `test_failure_reasons test_prereq_dispatch` -> **Ran 24, OK**,
  and the same 24 OK at `84335ce`. (My first attempt ran these two from `agent/`
  and got two `ModuleNotFoundError`s in *both* trees — that is my discover root,
  not the rev; `test_failure_reasons` does `from failure_reasons import ...`.)
- `openspec validate worked-area-memory --strict` -> `Change is valid`, rc 0.
  This had to run inside the archive: my worktree holds `dd99015`, four commits
  below the rev, where that change dir does not exist yet.
- `openspec validate --all --strict` -> **30 passed, 7 failed, identical in both
  trees**. I compared the invalid sets through `--json`, not the totals:
  `store-all-ae2-bettercombat`, `v11-rl-planner-tuning`, `v4-bot-vault`,
  `v5-locate-recon`, `v6-tempad-waypoints`, `v7-player-in-the-network`,
  `v8-inventory-menu-directives` — the same seven at `84335ce` and at `fd12ddb`,
  none of them this change. The builder's "openspec validate --strict green"
  holds for this change; it does not hold for the tree, and the tree was not
  green before this rev either.

## Tasks 2.x-5.3 ticked

The tick is backed for each range I could drive: 2.1-2.5 by the recorder and
dedup tests, 2.6 by the cap tests above, 3.1-3.2 by the render tests and
`_recent_locations()` ordering, 4.x by the named tests plus the three mutants,
5.1-5.3 by the o3 two-order / `setup_clear_failed` work already reviewed at
`dd99015` and unchanged here. `5.4` (state the new frozen rev) stays unticked,
which is honest — the next measurement has not run.

## Note, not a blocker

`MAX_WORKED_AREAS = MAX_FINDINGS` is an alias rather than a literal. It is
behaviourally right and it is what the spec's two numbers currently are, but if
`MAX_FINDINGS` is ever retuned the worked-area cap follows silently. The spec
pins a *number* (8), not an alias, and the test pins 8, so a retune of
`MAX_FINDINGS` alone would redden the test — that is the guard working. No
action needed.

## Remaining from the `9be1b67..84335ce` review

Both blockers from `dd99015` are closed at `fd12ddb`. Nothing in this rev
reopens the sound parts I verified there (worked-area recorder, o3 prereq before
displacement, `setup_clear_failed` emission and classification, two-corner
volume arithmetic, boot-cause recorder). `fd12ddb` is the tip of the chain.

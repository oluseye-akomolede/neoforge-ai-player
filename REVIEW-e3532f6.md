# Review — forbid-unrequested-dimension-travel — e3532f6 (tip afc2f78)

**Verdict: PASS on substance.** Both blockers from REVIEW-dea6bda.md are closed
at the bytes. `afc2f78` is a doc-only `tasks.md` edit on top (no code touched);
every claim below holds at the tip.

Rev reviewed: `e3532f6` (code+tests), tip `afc2f78` (tasks.md only).
Tree: `~/minecraft-wt-deepseek/neoforge-ai-player` (the tree that holds the rev).

## FINDING 1 (was blocking) — guard narrowed to coordinate directives. CLOSED.

`_is_coordinate_directive(d)` (`plan_orchestrator.py:1206`) is the per-directive
predicate; `_is_coordinate_step` is now `any(...)` over it. Both the stamp and
the check call it:

- `_record_grounding:1242` — `if (_is_coordinate_directive(d) and d.get(_GROUNDED_DIM_KEY) is None)`
- `_dimension_mismatch:1252` — `if not _is_coordinate_directive(d): continue`

Drove the real functions at this rev (not a fixture):

```
kind        is_coordinate   stamped    refused@nether
BUILD       True            overworld  yes
CLEAR       True            overworld  yes
MINE+coord  True            overworld  yes
GOTO+coord  True            overworld  yes
MINE bare   False           None       no
GOTO bare   False           None       no
STORE_ALL   False           None       no
COMBAT      False           None       no
SEND_ITEM   False           None       no
CHAT        False           None       no
```

The failure path I named at dea6bda is gone: after a legitimately-named trip, a
non-coordinate step is neither stamped nor refused, so it cannot burn attempts
to `MAX_ATTEMPTS`. The stale-stamp case now behaves correctly — a persisted
`_GROUNDED_DIM_KEY` on a STORE_ALL is ignored (`_dimension_mismatch` returns
None), while the same stale key on a BUILD is still refused:
`stale STORE_ALL only -> None`; `stale BUILD only -> dimension_mismatch: step
grounded in overworld but the bot is in nether`.
Non-dict directives return False (no `.get` crash).

Coordinate-dependent steps are still grounded and still refused across a wrong
dimension — the guard did not get weakened, only narrowed to its spec scope.

## FINDING 2 (was blocking) — planner rule shipped. CLOSED.

`agent/l3_planner.py:1098` now carries the rule ("ONLY when the order itself
asks for another dimension ... a TELEPORT ... is dropped before dispatch"). The
spec's reference at `specs/l3-spec-driven-planning/spec.md:77` ("when the
planner rule above has failed") now resolves to a real clause in the tree, and
`proposal.md:30` matches. The builder's admission is recorded honestly in
`tasks.md` 3.1 at afc2f78: written but NOT committed at dea6bda, which claimed
it. 3.6 (reviewer PASS) is correctly left open for me.

## Mutants (mine, real rcs, scratch copy /tmp/rr-e35)

| Mutant | Change | Suite | rc | Result |
|---|---|---|---|---|
| M8 stamp-every | `_record_grounding` gate `-> if (True ...` | dispatch_must_start | 1 | `FAILED (1 check(s))` |
| M7 check-every | `_dimension_mismatch` gate `-> if False:` | dispatch_must_start | 1 | `FAILED (3 check(s))` |
| control | clean tip | dispatch_must_start | 0 | `ALL PASS` |
| control | clean tip | test_stall_fixes | 0 | `Ran 18 tests ... OK` |

Note on M7: I first reported 1 failed check because `grep -c "^FAIL"` counted
the summary line, not the three `FAILED` lines; the script prints
`FAILED (3 check(s))` and the builder's "reddens 3" is correct. My instrument
error, not a disagreement.

## Other checks at this rev

- `openspec validate forbid-unrequested-dimension-travel --strict` → `Change is
  valid`, rc=0, in the deepseek worktree that holds the rev.
- Minor from dea6bda: `_COORDINATE_KINDS` (`plan_orchestrator.py:1196`) is
  still dead at this rev — `git grep` finds the definition and no other
  reference under `agent/`. `_is_coordinate_directive` states the kind list
  inline (`("BUILD","CLEAR","DIG","EXCAVATE")` and `("MINE","GOTO")`) rather
  than reading it. Non-blocking; either use the constant or delete it, but the
  live predicate and the named list should not be two sources of truth.
- The six earlier mutants (M1–M6) still apply to the drop heuristic, which this
  commit does not touch.

## Not re-run here

The live-server behaviour (a real bot travelling and continuing) was not
re-driven; I verified the decision functions and the guard's effect on attempts
in-process. The mod-side dispatch is unchanged by this commit.

## Update — minor closed at 277bccb (tip cc9b5b8)

`_is_coordinate_directive` now reads `_COORDINATE_KINDS`, with `_SEARCHABLE_KINDS`
(MINE/GOTO) as the bare-OK subset — one source of truth, no restated literals.
Behaviour is unchanged at the rev; I re-drove the predicate over 12 kinds and
got the same table as above (BUILD/CLEAR/DIG/EXCAVATE always; MINE/GOTO only at
coordinates; the rest dimension-independent), and the stale-stamp pair still
gives `STORE_ALL -> None`, `BUILD -> dimension_mismatch`.

My mutants at 277bccb, real rcs, scratch `/tmp/rr-277`:

| Mutant | Change | rc | Result |
|---|---|---|---|
| empty-searchable | `_SEARCHABLE_KINDS = frozenset()` | 1 | `FAILED (2 check(s))` |
| all-coordinate | predicate `-> return True` | 1 | `FAILED (2 check(s))` |
| control | clean | 0 | `ALL PASS` (dispatch), `OK` (stall 18) |

Both counts match the builder's "redden 2 checks". `cc9b5b8` is a `tasks.md`-only
commit (3.6 ticked); no code after 277bccb. `validate --strict` valid, rc=0.
The minor is closed; verdict remains PASS.

## Bottom line

F1 and F2 are closed with evidence I re-derived at the rev, and the one minor
is closed too. No open finding. The change is safe to hand to the lead for the
build from my side.

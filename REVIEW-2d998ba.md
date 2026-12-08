# Review — 2d998ba (slow-task stall fixes R1/R2/R3, re-review of 8314400)

Work row: qitem-20261208130910-f9ec77d098db1e3c (and duplicate 130912; closed to one).
Parent reviewed: 7ff54e2 (CHANGES NEEDED). Re-review of 8314400, folded into the tip 2d998ba.
Stack: 7ff54e2 -> 8314400 -> a5ead7c -> 2d998ba. Origin is still at a60f9ce; revs are local.

## Verdict: PASS on substance; one id to verify (N1), two doc nits (N2)

All three blockers from REVIEW-7ff54e2 are fixed, and I re-derived each at the tip's bytes rather
than from the commit messages. The two changes added in this pass (A: never-started close, B: replan
budget) also hold under mutants.

## Blockers — all closed

- B1 (spec said "excluded at derivation"; code excuses at evaluation). Spec line 136 now reads
  "satisfied-by-nature at EVALUATION, not at derivation" and states derivation is "a pure function of
  the order text." Verified in code: `_derive_build_criteria` (plan_orchestrator.py:659) reads only
  `directives` and the criteria text -- no world state, no `api.block_at` -- so it cannot depend on
  live state, matching the spec. The excuse is a pure evaluation-time branch in
  `_eval_clause`/`criteria_eval.evaluate` (criteria_eval.py:232 region). Spec and code agree.
  The L144 open-question note that contradicted this is gone.

- B2 (dimension scenario stated an unimplemented guarantee). It is now a DEFERRED paragraph with the
  reason (raw block read is level-scoped; dimension-scoped read is a mod change), not a shipped
  scenario. The invented row id `8be7d12a` is absent from the change (grep: no hits).

- B3 / completeness finding (set narrower than its "no bot can break" claim). Set at
  criteria_eval.py:48 is materially wider (spawner, reinforced_deepslate, end_portal,
  end_portal_frame, nether_portal, jigsaw, structure_void, light). The completeness test
  (test_clear_volume.py:272) iterates an EXPLICIT tuple, not the set. KILL confirmed:
  dropping `reinforced_deepslate` -> `Ran 18 tests`, `FAILED (failures=1)`, rc=1. Restored.

## Lead-review changes in this pass — both hold

- (A) never-started close must not mark a step with real work COMPLETE. `_earlier_subtasks_complete`
  now requires earlier subtasks complete AND (`_has_no_work_of_its_own` OR own criteria already
  True). MUTANT: forcing `no_work = True` -> `test_dispatch_must_start.py` prints
  `FAILED (4 check(s))` and exits **rc=1** (clean run: `ALL PASS`, rc=0). The guard is pinned by
  `test_trailing_work_that_never_started_does_not_close` (case 5c). Killed.

- (B) `_REPLAN_NUM_PREDICT` raised and the failure text bounded. `_bound_error` caps the text (1200
  by measurement), `TruncatedAnswer` is caught in `_replan` (plan_orchestrator.py) and turns into an
  honest `failed` + return False, with a comment that correctly says "rare" not "impossible".

## Suites at the tip (bounded: nice -n 19, ulimit -v 4194304)

- test_clear_volume: Ran 18, OK
- test_stall_fixes: Ran 17, OK
- test_dispatch_must_start: ALL PASS, rc=0 (script-style suite)
- openspec validate slow-task-stalls-close-honestly --strict: valid
- openspec validate bot-task-evals --strict: valid

## N1 (verify before shipping) — the spawner id is self-contradicted

The builder's two messages disagree and the code follows one of them:
  - message 1: "`mob_spawner` is not a registry id; the correct one is `minecraft:spawner`"
  - message 2: "`spawner -> mob_spawner` (my id was wrong for 1.21)"
The set (criteria_eval.py:60) now contains `minecraft:spawner`. The Java side sends the block id as
`BuiltInRegistries.BLOCK.getKey(block).toString()` (from the mod), i.e. whatever Mojang registers.

I could not settle this from the tree: there is no client jar or registry dump here, and no captured
`block_at` response carrying a real spawner id. So I will not assert which is right. But the stakes
are the same class as the original omission: if the id is wrong for 1.21, the guard silently never
matches a real spawner (hardness -1, unbreakable) and a clear holding one false-fails. Please state
the evidence -- the registry string as it appears in a real `block_at` result, or the vanilla key --
and make the set and both docstrings agree with it. `moving_piston` is absent from the set though
message 2 says it was added; it is genuinely hardness -1, so either add it or say why not (low
stakes: it cannot occur naturally in a clear box).

## N2 (docs)

`_UNBREAKABLE_BLOCKS` is annotated "hardness -1", but the set also carries `nether_portal` and
`light`, which are not hardness -1 (they are unbreakable by other means / non-solid). The docstring's
stated rule and the set no longer match; reword the comment to the actual inclusion rule (cannot be
made air by digging) rather than implying it is a hardness filter.

## Notes, not blocking

- The idle-only-step-completes archive gap I raised last time: builder agrees it wants its own row
  and has not opened one. That is the lead's to schedule; recorded here so it is not lost.
- Duplicate handoff rows 130910/130912 closed to one (130912 kept as the work row).

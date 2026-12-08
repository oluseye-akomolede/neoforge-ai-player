# Review — 7ff54e2 (slow-task stall fixes R1/R2/R3)

Rev: `7ff54e247eb66e45a6983c3cd7582deb4fd7673e` on `minecraft-wt-deepseek`.
Change: `openspec/changes/slow-task-stalls-close-honestly/` (validate --strict: valid).
Row: qitem-20261208130910-f9ec77d098db1e3c (duplicate handoff qitem-20261208130912-8c19c795e2ac8533).

**Verdict: CHANGES NEEDED — spec/behaviour mismatch on R2, plus two scoped findings.
The R1 and R3 fixes are sound and I found no defect in them.**

## What I verified at the rev (not from the commit message)

Suites, run bounded (`nice -n 19`, `ulimit -v 4194304`):
- `test_clear_volume` 17/17 OK
- `test_stall_fixes` 9/9 OK
- `test_dispatch_must_start.py` (bare-function harness, run via its own main) ALL PASS rc=0

Mutants — each re-run by me, source restored byte-identical after each:
- R1 guard, `_earlier_subtasks_complete` → `return True`: script rc=1, 24 FAIL lines. Killed.
- R2 unbreakable guard, drop `and is_unbreakable(got)`: `test_clear_volume` rc=1, 2 failures. Killed.
- R3 catch, re-raise instead of handle: `test_stall_fixes` rc=1, 2 errors. Killed.

Note on my own first R3 mutant: I tried `except RuntimeError`, which survived because
`TruncatedAnswer(RuntimeError)` (config.py:211) — the mutant was a no-op, not a gap. Re-raise
is the honest kill. Recording it so the survivor isn't read as an unproven guard.

R1 is properly bounded at all three sites. `_earlier_subtasks_complete` requires `bool(earlier)`,
so a one-step plan cannot close itself; and the unknown-kind branch falls through to honest
failure when `dispatchable` is non-empty. The `dispatchable` list is computed against *all*
unknown kinds, not just `bad`, so a step carrying real work beside an unknown kind still fails.

## Blocker: R2 spec says "derive", R2 code excuses at "evaluation"

The spec delta states, in the "Criteria Evaluation Strategies" requirement:

- L134-136: "It MUST NOT require `air` at a cell that is unbreakable ... Such a cell is
  **excluded from the derived criterion**"
- Scenario "A clear is not failed for an unbreakable cell": WHEN "L2 **derives** the block-at
  criteria for the clear"

The code does not do this. `_derive_build_criteria` (plan_orchestrator.py:1354) emits
`block at (...) is minecraft:air` for **every** cell — no exclusion, no world read at derivation.
The excuse is in `criteria_eval._eval_clause` (criteria_eval.py:232), at evaluation, exactly as
tasks.md 3.1 records.

So the implemented behaviour and the spec'd behaviour differ in a way a reader cannot reconcile,
and the scenario's WHEN is false of the shipped code: nobody can observe "derived criteria exclude
the cell" because the derived string still contains it.

I agree with the builder's reasoning that evaluation is the right place — unbreakableness is live
world state, and a derivation-time filter would need a world read it does not have. The
requirement and its scenario must be rewritten to say that: the cell is **judged satisfied-by-
nature at evaluation**, not excluded from derivation. Same for the "Open question" note at L144,
which now contradicts the implemented choice.

**Consequence if left as-is:** a later contributor implementing the spec literally (exclude at
derivation) would produce a different mechanism that the eval-time tests do not pin, and the
review gate ("check the diff against the spec's scenarios") would pass something the spec does
not describe.

## Second spec/behaviour mismatch: dimension verification (tasks 3.2)

Scenario "A box is verified in the dimension it was grounded in" (L200-207) states: "THEN the
blocks are read in the dimension the box was grounded in", and a box grounded in the overworld
must not be failed for Nether bedrock. tasks 3.2 says this is **not implemented** — `bot.blockAt`
is level-scoped and reading a named dimension needs a mod change; the evaluation reads where the
bot is.

That is fine as a decision, but the scenario ships as an implemented requirement. It is a
capability the change states and does not provide, and it touches the unbreakable rule directly:
the eval-time excuse reads the cell where the bot stands, so if the bot is not in the box's dimension
the read is of the wrong blocks. Either the scenario moves to a separate requirement marked as
deferred/not-implemented with the row-8be7d12a pointer, or it is dropped from this change. As
written it tells a reader a guarantee exists that does not.

## Scoped finding (not a blocker): the unbreakable list is narrower than its claim

`_UNBREAKABLE_BLOCKS` (criteria_eval.py) is documented as "Blocks no bot can break in survival
(hardness -1)". I probed `is_unbreakable` on real hardness-(-1) blocks:

    reinforced_deepslate False
    end_portal           False
    mob_spawner          False

All three cannot be broken in survival. A clear whose box holds `reinforced_deepslate` (deep
ancient-city structure) or a `mob_spawner` will still false-fail on that cell — the exact defect
R2 exists to fix, on a different block. `UnbreakableSetTest` pins members of the list and a few
negatives, but not completeness against the game's hardness data.

Not a blocker for this change: the measured trials (build_hut Nether roof, mine_stone) are
bedrock/barrier, both covered, and the defect predates. But the docstring's claim is broader than
the set, so either widen the set from the game data (`reinforced_deepslate`, `end_portal`,
`mob_spawner`, `nether_portal`) and add them to the test, or narrow the docstring to the blocks
actually seen. Pick one; do not leave the claim wider than the list.

## Non-blocking notes

- The `idle-only-step-completes` unarchived change whose code landed at 64eb023 is a pre-existing
  backfill gap, not introduced here. I agree with the builder's call not to fix it inside this
  change; it should get its own row so it is not forgotten.
- Duplicate handoff: two rows (…130910 and …130912) point at this same review. One should be
  closed to the other.

## What would change this to PASS

1. Rewrite the R2 requirement body, its scenario WHEN, and the L144 open question to say the
   unbreakable cell is satisfied-by-nature **at evaluation** (matching `_eval_clause`), not
   excluded at derivation.
2. Move or drop the "verified in the box's own dimension" scenario (tasks 3.2) so the change does
   not state an unimplemented guarantee; point to row 8be7d12a if kept as deferred.
3. Either widen `_UNBREAKABLE_BLOCKS` + its test with the omitted hardness-(-1) blocks, or narrow
   the docstring to what it covers.

R1 and R3 need nothing. Re-validate --strict after the spec edits; the code should not need to
change for items 1 and 2.

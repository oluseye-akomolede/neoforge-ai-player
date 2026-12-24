# Review — run 9 spec delta round 6 at `a514c42`

**Verdict: PASS** — the round-5 blocker and its non-blocking note are fixed, and nothing new contradicts the spec.

- Rev: `a514c42` (parent `a274ec5`, round 5). Range `a274ec5..a514c42` is 1 file, +12/−6: `design.md` only, two edits (the `maskGen` baseline sentence and the R-12e.2 summary bullet). Spec-only; no live spec, no code.
- Validation at `a514c42`: `openspec validate world-query-coarse-to-fine --strict` → valid (rc 0). `openspec validate --all --strict` → 38 passed / 7 failed of 45 (baseline), rc 1.

## What closes from REVIEW-spec-a274ec5.md

- **B1 — the R-12e.2 summary bullet no longer budgets the walk hand-back.** `design.md:1179-1183` now reads "One shared per-tick budget: the fine drain, the unknown and settled drain slices and the build slice share `TICK_BUDGET_MS = 2.0` ms per tick; no phase has its own budget. The walk hand-back is NOT budgeted: it closes the tick after the budgeted phases, and its cost lands in `other_ms`." That matches the §12e.2 body (`design.md:1113-1117`: "the walk hand-back loop is the unbudgeted close of the tick ... not a budgeted phase (its cost lands in `other_ms`)") and the normative requirement (`spec.md:683-694`).
- **N1 — the `maskGenOf(k)` baseline for a key first published while pending is stated.** `design.md:1046-1051`: a key first published while pending starts at generation `1L`, never `0L`, so a `gen0` of `0L` read before the key's first publish always differs from the published value and a posted key can never look unmoved because it was absent (citation, not a paragraph — the `0L` default for a key not in the table at `:1055-1056` is unchanged and now consistent with it).

## Hand-back grep at `a514c42`

`grep -n "hand-back" design.md` returns 16 hits; none lists the hand-back inside the budget. `:648`, `:811-814`, `:848-849`, `:945`, `:1062-1077`, `:1086`, `:1102`, `:1113`, `:1184-1192` describe it unbudgeted (signalling, dropping moved keys, 12e.3 counting, the ordering sentence, the summary bullets). The only budget sentence naming the hand-back is `:1179-1183`, which now says it is NOT budgeted.

## Non-blocking (stale copies of the bump rule beside the updated one)

The new baseline sentence at `design.md:1046-1051` is right, but two other places still state the bump rule **without** the new-pending-clause: `design.md:1021` ("bumps the per-key `maskGen` of the keys whose pending bit or answerability changed"), `spec.md:640-642` ("bumped in `publish()` for the keys whose pending bit or answerability changed since the last publish"), and `tasks.md:76` 9.2 ("bumped for the keys whose pending bit or answerability changed between publishes"). A builder implementing from `spec.md`'s requirement or `tasks.md` 9.2 would bump only on a change and miss the first-published-while-pending case — the exact path this round exists to close. One line in each: add "and every key first published while pending (starts at `1L`)". Not a blocker (the design section carries the rule), but a one-sentence follow-up would keep the three statements from diverging again.

## Verified sound at `a514c42`

- The parent `a274ec5` is the round-5 tip; the diff touches nothing but the two `design.md` hunks (one file, +12/−6).
- The summary bullets at `design.md:1175-1192` (R-12e.1 … R-12e.5) are otherwise unchanged and read the same as at `a274ec5` (R-12e.3/4/5 moved down by the inserted lines).
- The `1L` baseline is consistent with `maskGenOf(k)` returning `0L` for a key not in the table (`design.md:1055-1056`) and with the walk's "`gen0` read of `0L` before the key's first publish always differs" reasoning: absent → `0L`; first publish while pending → `1L`; the posted key's `gen0 = 0L` ≠ `1L` → the wait returns early.
- Code cites carried from round 5 still resolve (no code changed): `WorldQueryStore.java:522-541` (`publish()`), `:499` (`maskSnapshot()`), `QueryEngine.java:50-85` (`Requests`), `:335` (`applyRequests`), `WorldQueryService.java:1176-1184` (active-walk loop), `:1181`, `:1632`, `:1601`.

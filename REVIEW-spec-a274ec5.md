# Review — run 9 spec delta round 5 at `a274ec5`

**Verdict: CHANGES NEEDED** (one blocker — a stale summary bullet in the design that contradicts the requirement and the design body).

- Rev: `a274ec5` (parent `d23219a`, round 4). Range `d23219a..a274ec5` is 3 files, +69/−41: `design.md` (§12e.1, 12e.2), `specs/bot-behaviors/spec.md` (§run 9 requirements), `tasks.md` (9.2, 9.3). Two commits: `637580d` (round 5) and `a274ec5` (round 5b, the 12e.2 hand-back wording). Spec-only; no live spec, no code.
- Validation at `a274ec5`: `openspec validate world-query-coarse-to-fine --strict` → valid (rc 0). `openspec validate --all --strict` → 38 passed / 7 failed of 45 (baseline), rc 1.

## What closes from REVIEW-spec-d23219a.md

All three round-4 blockers are fixed.

- **B1 — `waitForChange` now takes the per-key data.** `WorldQueryStore.waitForChange(long sinceGen, Map<Key,Long> posted)` (unit-test seam `waitForChange(long sinceGen, Map<Key,Long> posted, long sliceNanos)`) at `design.md:1026-1027`; returns at once when `changeGen != sinceGen` OR any key in `posted` has `maskGenOf(k) != posted.get(k)` (`design.md:1028-1032`); the same signature and early return are in `spec.md:633-637`, `tasks.md` 9.2 `:76`. The `anyRequestedKeyMoved(sinceGen, gen0)` mixture is gone.
- **B2 — one type for the per-key generation.** `private long[] maskGen` published as an immutable `long[] maskGenBySlot`, read through `long maskGenOf(Key)` (and `Map<Key,Long> generationsOf(Iterable<Key>)`), `design.md:1044-1055`, `spec.md:640-644`, `tasks.md` 9.2 `:76`; "no `int[]` copy exists" stated explicitly.
- **B3 — one actor and real helper names.** "The WALK is the only actor" (`design.md:1057-1058`); the hand-back loop never inspects generations (`design.md:1058-1059`, `:1109-1112`); the walk records `gen0 = store.maskGenOf(k)` per posted key in a NEW `QueryEngine.Requests.posted` field beside the existing `queue`/`queueMap`/`drop`/`size` (`QueryEngine.java:50-85`, verified at the rev) and drops moved keys from `posted` after each `waitForChange` return (`design.md:1057-1072`, `spec.md:648-651`, `tasks.md` 9.2 `:76`). `Requests.outstanding()` and `postRequests` are gone; `applyRequests` `:335` and `applyWalkRequests` `:1632` resolve at the rev.

## Blocker

### B1 — the design's Requirements summary still puts the walk hand-back inside the shared 2.0 ms budget

`design.md:1175-1177` (under `### 12e.5 Requirements (added to the bot-behaviors spec)`):

> - **R-12e.2**: One shared per-tick budget: the fine drain, the walk hand-back, the unknown and settled drain slices and the build slice share `TICK_BUDGET_MS = 2.0` ms per tick; no phase has its own budget.

That contradicts the same document's §12e.2 body (`design.md:1109-1114`: "the walk hand-back loop is the unbudgeted close of the tick, after the phases ... not a budgeted phase (its cost lands in `other_ms`)") and the normative spec requirement (`spec.md:683-700`: "the walk hand-back loop closes the tick after the budgeted phases and is not budgeted either"). It is stale from before round 2 moved the hand-back after the budgeted phases; rounds 2–4 never updated the summary, and I did not catch it then.

A builder reading the requirement summary would budget the hand-back inside the 2.0 ms share — the exact regression §12e.2 exists to remove. Fix: delete "the walk hand-back," from the R-12e.2 bullet and say it is unbudgeted, closing the tick after the phases.

## Non-blocking

- N1 — the `maskGenOf(k)` baseline for a key first published while pending is not stated: the design says the counter is "bumped only for the keys whose pending bit or answerability changed between two publishes" (`design.md:1045-1048`) and `maskGenOf(k)` returns `0L` for a key not in the table (`:1051-1053`). A key that first appears as pending has no previous entry, so a 0L baseline would equal the initial published value and the posted-key check would not see it move. Say what the counter is initialised to on first appearance (e.g. 1L, or always bump on insert). The code review can settle the exact value.
- N2 — `design.md:1073-1074` says the hand-back loop moves after the budgeted phases; `tasks.md` 9.3 `:77` matches. No other place lists the hand-back inside the budget (grep of `hand-back` in design at the rev: only the summary bullet at `:1176-1177` is wrong).

## Verified sound at `a274ec5`

- Code cites in the new text resolve at the rev: `QueryEngine.java:50-85` (`Requests` class), `:335` (`applyRequests`), `WorldQueryService.java:1176-1184` (active-walk loop), `:1181` (`QueryEngine.applyRequests(e.getValue(), walk)`), `:1632` (`applyWalkRequests`), `WorldQueryStore.java:499` (`maskSnapshot()`), `:522-541` (`publish()`), `:1157-1235` (inside `tickUnguarded`), `WorldQueryService.java:1601` (`recordSearchAccounting(0L, ...)`).
- The spec requirement (621-652), its scenario (674-681), the shared-budget requirement (683-697), one-shared-budget scenario (705-714), the 12e.3/12e.4/12e.5 requirements (716+, 745+, 764+) and task 9.1–9.7 are internally consistent with the design body.
- Title uniqueness: the five new requirement headers (`621`, `683`, `716`, `745`, `764`) and the scenarios are distinct.

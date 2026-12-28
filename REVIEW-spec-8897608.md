# Review: run 12 spec delta, round 2 — 8897608

## Verdict

**CHANGES NEEDED** — one narrow blocker remains in the amended text. It is a
wording/consistency defect, not a design disagreement; the design itself is fine and
ready for code once the sentence is fixed.

- Commit: `8897608` (origin/minecraft-wt-deepseek), parent `4082e94`.
- Range reviewed: `4082e94..8897608`, 1 commit, 3 files —
  `openspec/changes/world-query-coarse-to-fine/specs/bot-behaviors/spec.md` (81 changed
  lines), `design.md` (18), `tasks.md` (4).
- `openspec validate world-query-coarse-to-fine --strict`: valid, rc 0 (run in a
  detached worktree at `8897608`).

## Blocker

### S1 — the amended shared-budget requirement now contradicts itself in the sentence before the reservation rule

`specs/bot-behaviors/spec.md:764-771` ("One Shared Per-Tick Budget (run 9)"), as
amended at `8897608`:

> … No phase SHALL carry its own separate budget. Each phase SHALL receive what the
> previous phases left of the shared budget; a phase that starts with no budget left
> SHALL NOT run. When cubes are queued to build (a store with a non-empty queue or a
> build in progress), the fine drain SHALL be limited to `TICK_BUDGET_MS −
> BUILD_RESERVE_MS` …

The clause "Each phase SHALL receive what the previous phases left of the shared
budget" (line 765) still says the build receives only the remainder — which is exactly
the rule the next sentence replaces. Under the new rule the build does NOT get "what
the previous phases left": when cubes are queued it gets its reserved slice even
after the drain consumed the rest of the budget (design §12g.3, `design.md:1412-1417`).
The paragraph reads logically as "the build gets only the remainder" AND "the build is
always given its reserved slice". The scenario was amended (`:780-791`), the
requirement sentence was not.

Suggested fix: qualify line 765 in place, e.g. "Each phase SHALL receive what the
previous phases left of the shared budget, except that when cubes are queued the build
slice receives its reserved slice as stated below…", or move the reservation sentence
directly after it and delete the now-wrong clause.

## Verified sound at 8897608

- **Round-1 B1, part 1 (budget):** the run-9 scenario now states the run-12 rule
  (`TICK_BUDGET_MS − BUILD_RESERVE_MS = 1.25 ms` for the drain, build reserved 0.75 ms
  in the same tick, unused slice back to the drain; old "the build waits for the next
  tick" is gone) — `:780-791`.
- **Round-1 B1, part 2 (batch size):** run 11's "one 1024-cell task per shell" text is
  replaced by nearest-first small batches capped at `MAX_BATCH_POSITIONS = 4096`
  positions, early exit after each answered batch — requirement `:220-237`, its
  scenario `:290-302`, the run-8 requirement sentence `:596-611` (also adds the stop
  rule: "the walk SHALL stop posting batches for a target once its best confirmed hit
  is closer than the minimum distance of every unread cell"), the drain scenario
  `:624-634`.
- The explicit supersede pointers: requirement heading `:220`, the run-8 requirement
  `:600-601`, design §12d.2 note `design.md:733`, design §12f.2 note
  `design.md:1271-1274` ("The run-11 text that follows is kept for the record"),
  design R-12f.4 `design.md:1321-1331`, tasks 10.1 and 10.5 (`tasks.md:87`, `:91`).
- The read-cap nit is taken: "`xs.length` … the actual positions carried — not
  `cells × 512` … a task may carry more cells when the cells are partial — and at most
  8 full ones" (`spec.md:899-915`).
- The five run-12 requirements (`:864-967`) are otherwise unchanged from `4082e94` and
  consistent with the design §12g.1–12g.5 and the code constants cited earlier
  (`TICK_BUDGET_MS 2.0`, `ROUTE_BOUND_MS 400`, `WORLD_QUERY_CAP_MS 400`,
  `FINE_READ_MS_PER_TICK 2`; the run-12 new names do not exist in code yet, as
  expected before task 11.3+).
- No leftover "1024 fine cells" / "one batched fine task per shell" / "the build waits
  for the next tick" text remains in the delta spec except where it is labelled as
  superseded (the grep at this rev: hits at `:220`, `:224`, `:296` are the new
  superseded wording; no other).

## Non-blocking notes

- **N1 — phase order is stated only in the design.** The tick order under the run-12
  rule (fine slice, column slices, build with reserved slice, second fine-drain slice
  with the remaining budget, hand-back loop) is in `design.md:1422-1426` and task 11.5
  (`tasks.md:103`), not in the requirement text. The requirement only says "the build
  runs next in the same budget" (`:924-925`). The second fine-drain slice is the mechanism
  by which the unused slice returns; naming it in the requirement would make the
  "unused part of the slice returns to the fine drain" sentence testable as written.
- **N2 — starvation-warning wording is broader than the design.** The requirement
  (`:941-946`) says "When a 5 s accounting window flushes with `build_ms == 0.0`, cubes
  still queued (`pending > 0`) and `fine_batch_carry > 0`"; design §12g.4
  (`design.md:1436-1439`) says `pending > 0` at the last tick. Minor; acceptable as is.
- **N3 — "cubes still queued" vs "a store with a non-empty queue or a build in
  progress"** are two different conditions for the reservation trigger (`:767-768` vs
  `:922-923`). The trigger wording is the same in both places, so this is consistent;
  noted only because a reader of the scenario must map `pending > 0` onto it.

## Recommendation

Fix S1 (one sentence in the run-9 budget requirement). Then the delta is PASS and
code (task 11.1 onward) can start. No other change requested.

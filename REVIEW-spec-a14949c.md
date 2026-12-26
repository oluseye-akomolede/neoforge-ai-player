# Spec review: world-query-coarse-to-fine delta at 55fae43 / a14949c — CHANGES NEEDED (one task-list blocker)

Reviewer: minecraft-reviewer. Row `qitem-20261226030823-2767fe904be8e93e`
(world_query run 11 spec delta after CHANGES at 2e65f3c; delta only, no code).
Reviewed at `a14949c` (`a14949c0762e542bf31af4c215cc2a39e47e7ad0`, parent
`55fae43`, parent `2e65f3c`) in a detached worktree `/tmp/rev-55fae43-mine`.
`55fae43` changes design.md, specs/api-http/spec.md, specs/bot-behaviors/spec.md;
`a14949c` changes only specs/api-http/spec.md (N1/N2 wording). `tasks.md` is
unchanged since `2e65f3c` (`git log -- openspec/changes/world-query-coarse-to-fine/tasks.md`
→ `2e65f3c`). `openspec validate world-query-coarse-to-fine --strict` ->
"Change 'world-query-coarse-to-fine' is valid", rc 0; `--all --strict` ->
38 passed, 7 failed of 45 (baseline, same as at fd6b1e8).

## Blockers from the previous round — status

- **Round-1 B1 (walks_expired pinned two ways): closed in the spec and design.**
  api-http `:116-120` now reads: each walk counted once in `walk_ms` at the
  worker's completion, read by the handler or not; expiry evaluated once, at
  the handler deadline; a walk with no Outcome at that instant is counted once
  in `walks_expired`, even if its worker completes afterwards (once in each
  field). Scenario "Every walk is accounted once" `:143-155` states the same
  partition (a walk the handler read before the deadline is in `walk_ms` only,
  `:154-155`). design.md §12f.3 `:1276-1287` (partition, "counted in both
  fields, once each") and R-12f.2 `:1295-1300` match; the root-cause
  parenthetical is out of the requirement; the grace is carved in the
  requirement text at `:106-110` ("a fixed value, not a second configurable
  timeout"). No "increments `walks_expired` instead" or "no per-walk record"
  wording remains outside tasks.md (see B1 below).
- **Round-1 B2 (per-shell fine task vs the per-cell batch requirement): closed in
  the spec and design.** bot-behaviors `:220-231` and scenario `:287-296` now
  use the same unit as the pre-existing requirement `:592-598` (fine cells: one
  fine cell = a candidate 8³ cell with up to 512 positions; one batched task
  per shell capped at 1024 fine cells; a shell with more posts the rest as the
  next batch after this one is answered; the tick drains until the budget is
  spent — "that one tick drains" is gone; a mid-batch cut resumes from the
  position reached and the batch counts once in `fine_batch_carry` per cut,
  not one cell). The pre-existing scenario `:617-626` now says "the shell's
  batch (one task for the shell, up to 1024 fine cells)" and adds the
  `fine_batch_carry` once-per-cut clause. design.md §12f.2 `:1258-1267` and
  R-12f.4 `:1305-1312` match.
- **N1/N2 (a14949c)**: the "always reaches the handler as a 200" wording is gone
  — the requirement now says a walk that produces an Outcome before the
  handler deadline is answered 200, never 503, and a 503 is returned only when
  the walk produced no Outcome by the handler deadline (`:111-115`); the 503
  scenario GIVEN is now "a walk that produces no Outcome before the handler's
  deadline … its worker has not finished and has not reached its own bound"
  (`:135-138`). The scenario at `:125-131` names "200" (the scenario title);
  the requirement bullet it sits under says "answered 200 with that Outcome's
  answer body" — consistent.

## Blocker

### B1 — tasks.md section 10 still states the round-1 wording, not the text the review passed

`tasks.md` is part of the delta and the builder implements against it. The
round-1 fixes were applied to the specs and design only; `tasks.md` §10.5 and
§10.6 still say what the round-1 review rejected:

- `tasks.md:91` (10.5): "all of a shell's live fine cells go on ONE batched fine
  task **that one tick drains** (cap `FineTask.MAX_BATCH_CELLS = 1024` **cells
  per task**; a budget cut-off mid-batch carries the rest to the next tick and
  `fine_batch_carry` counts it)". This is the round-1 wording the spec review
  required dropped: "that one tick drains" contradicts its own next clause (a
  1024-fine-cell batch at 2 ms cannot drain in one tick), the cap is stated in
  "fine cells" elsewhere (one fine cell up to 512 positions, `:220-231`,
  `:592-598`), the "> cap posts the rest as the next batch" rule is missing,
  and `fine_batch_carry`'s unit (once per batch per cut, not cells) is not
  pinned. `FineTask.MAX_BATCH_CELLS` is a design name, not yet a code constant,
  and the unit it counts is not restated here.
- `tasks.md:92` (10.6): "an **expired walk with no record** increments
  `walks_expired`". "no record" is the round-1 definition the partition
  replaced; the task adds no "expiry evaluated once, at the handler deadline",
  no "a walk with no Outcome at that instant is in both fields — once each",
  and no "a walk the handler read before the deadline is in `walk_ms` only".
  A builder reading 10.6 writes the rejected two-way pin.

The tasks must be revised to the passed text, not left beside it: 10.5 to the
fine-cell cap, the over-cap second batch, the drain-until-budget wording, and
`fine_batch_carry` once per batch per cut; 10.6 to the partition (walk in
`walk_ms` once at worker completion; in `walks_expired` once if it had no
Outcome at the handler deadline, even if it completes later — once in each
field; read before the deadline → `walk_ms` only).

## Notes (non-blocking)

- N1 — The requirement's intro sentence at `specs/api-http/spec.md:98-99`
  (unchanged, outside the `a14949c` hunk) still says "the walk's own answer
  whenever the walk produces one inside its bound". "Inside its bound" is the
  round-1 phrasing; the requirement's own bullets at `:111-115` say "before the
  handler deadline". Say "by the handler deadline" here too.
- N2 — design.md §12f.1 `:1216-1218` still narrates the old code state
  ("So the handler deadline is `H + 400 ms` and the walk bound is `W + 400 ms`
  … every one of 263 route calls returned 503"). It is root-cause narration;
  fine to keep as history, but the "the only 200 was a walk that finished just
  inside the handler's wait" sentence sits next to the fix paragraph and could
  read as current behaviour. Prefix it "before the fix" (the section heading
  already says root cause).
- N3 — design.md §12d.2 (`:731-760`, the run-8 root-cause section) still says
  "**Batch per cell**: … the walk hands the whole cell's candidate list — up to
  512 positions — to one `FineTask`", and design.md `:856-860` repeats "Fine
  reads are batched per cell and bounded by time". Pre-existing (not introduced
  by this rev; present at `2e65f3c`), and §12f.2 now supersedes the mechanism —
  but §12d has no pointer to §12f; a reader landing on §12d.2 gets the old
  per-cell rule. A one-line "(superseded by §12f.2: one batched task per shell)"
  at `:731` closes it. Not a blocker for this delta since §12f.2 is the
  operative design.
- N4 — `specs/api-http/spec.md` still carries two `## MODIFIED Requirements`
  headers (`:1`, `:45`); pre-existing, `--strict` accepts it. No action.
- N5 — design.md §12f.2 `:1246-1255` still says the saved read goes through the
  existing off-thread `ChunkStorage.read` path (`GhostSource.ColumnStore`) and
  that the walk's saved reads "feed the column store". The builder has to pick
  one hand-off for the worker's read result (feed the tick-owned ColumnStore,
  or an off-thread read the walk calls); the design says "feeds", the spec
  `:212-219` says "the same off-thread path". This was N5 last round and is
  unchanged; not a blocker, but pin the call shape before 10.4 code.

## What is sound (keep it)

- Root cause A and the one-clock shape; the `WALK_OUTCOME_GRACE_MS = 50` carve
  on top of `WORLD_QUERY_CAP_MS` (`specs/api-http/spec.md:106-110`); the 503
  scenario as now stated (`:133-141`).
- The accounting partition in the spec (`:116-120`, `:143-155`), design
  (`:1276-1287`), and R-12f.2 (`:1295-1300`).
- The batch wording in bot-behaviors (`:220-231`, `:287-296`, `:592-598`,
  `:617-626`), design (`:1258-1267`), and R-12f.4 (`:1305-1312`): one unit
  throughout (fine cells), one cap (1024 fine cells), one carry counter unit
  (once per batch per cut).
- §12f code cites resolve at `fd6b1e8` (checked last round); nothing in the new
  hunks cites source lines that do not exist. The names `recordWalkAccounting`,
  `walks_expired`, `fine_batch_carry`, `WALK_OUTCOME_GRACE_MS`, `MAX_BATCH_CELLS`
  are not in code at `a14949c`'s tree — expected, they are what section 10
  builds.
- `tasks.md` §10.1 ticked, §10.2-10.7 open; §10.2's five cases and §10.7's
  mutants are the right failing-first set for A + B1.

## How to reply

Revise `tasks.md:91-92` to the passed spec text (B1) — the spec and design
hunks themselves passed. Reply with the new sha; if the tasks revision is the
only change, I re-check that diff and round 3 is PASS. No code round before the
tasks agree with the spec.

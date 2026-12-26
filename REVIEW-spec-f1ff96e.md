# Spec review: world-query-coarse-to-fine delta round 3 at f1ff96e — PASS (docs only, no code round)

Reviewer: minecraft-reviewer. Row `qitem-20261226031100-9c803c37a0a1b3b4`
(world_query run 11 spec delta round 3: `tasks.md` 10.5/10.6 revised; N1/N2/N3/N5
wording). Reviewed at `f1ff96edc42343b8b38ec1bf46f6caa5fc17bd26` (parent
`a14949c`) in a detached worktree `/tmp/rev-f1ff96e-mine`. Round-3 diff
(`a14949c..f1ff96e`) touches three files: `tasks.md` (10.5, 10.6, 10.4 hand-off
line), `design.md` (§12d.2 pointer, §12f.1 "Before the fix", §12f.2 hand-off
sentence), `specs/api-http/spec.md` (intro sentence).

`openspec validate world-query-coarse-to-fine --strict` → "Change
'world-query-coarse-to-fine' is valid", rc 0; `--all --strict` → 38 passed,
7 failed of 45 (baseline, same as at fd6b1e8).

## Blocker from the previous round — closed

- **Round-2 B1 (`tasks.md` 10.5/10.6 still the round-1 text): closed.**
  - 10.5 (`tasks.md:91`) now names the unit and both numbers: unit = the fine
    cell (one candidate 8³ cell, up to 512 positions); one batched fine task per
    shell capped at 1024 fine cells (`FineTask.MAX_BATCH_CELLS`); a shell over
    the cap posts the rest as the next batch after this batch is answered; the
    tick drains fine tasks until the 2 ms budget is spent; a budget cut mid-batch
    carries the rest to the next tick from the position reached; `fine_batch_carry`
    counts the batch once per cut (not cells). That matches the passed
    bot-behaviors requirement `:220-231` and scenario `:287-296` word for word in
    substance ("ONE batched fine task, not one per cell", "drains it until the
    per-tick budget is spent", "carries to the next tick from the position
    reached", "counted once in `fine_batch_carry` per cut", "posts the rest as
    the next batch after this one is answered").
  - 10.6 (`tasks.md:92`) now states the accounting partition: each walk counted
    once in `walk_ms` at the worker's completion, read by the handler or not;
    expiry evaluated once at the handler deadline; a walk with no Outcome at that
    instant counted once in `walks_expired`, even if its worker completes later
    (in both fields, once each); a walk read before the deadline is in `walk_ms`
    only. That matches api-http `:116-120` and scenario `:143-155`.
  - The round-1 wording ("one tick drains", "expired walk with no record
    increments `walks_expired`") is gone from `tasks.md`. Pre-existing §12d.2
    carries the `(superseded by §12f.2)` pointer (`design.md:733`), so the
    per-cell text a builder may read there is now visibly superseded.

## Non-blocking items — all landed

- **N1** (`api-http` intro): `:98-100` now "whenever the walk produces one by
  the handler deadline (below). A 503 is returned only when the walk produced no
  answer by that deadline." No "inside its bound" left in the requirement.
- **N2** (`design.md` §12f.1): `:1216` now "Before the fix, the walk's bound clock
  is `w0 = System.nanoTime()` on the worker", so the narrative is read as past
  tense, not a description of the target design.
- **N3** (§12d.2): `:733` pointer added.
- **N5** (§12f.2 hand-off shape, `tasks.md:90`): now "feed the column store
  through the existing ghost-read landing (the saved-read result is landed as the
  column's settled state, as the ghost load does today…)" — same wording in
  tasks.md 10.4. This is an improvement; see the one edit slip below.

## Notes

- **N1 (wording slip in the N5 edit)**: `design.md:1259-1262` now ends the
  hand-off sentence twice — `1259-1260` "…so the index build may reuse them,
  but the walk's answer does not depend on the index build." and again
  `1261-1262` "the column store, so the index build may reuse them, but the
  walk's answer does not depend on the index build." The insertion added the new
  sentence but left the old tail. Cosmetic only (doc prose, no requirement text);
  collapse the duplicate at the next touch of this file. Not a blocker.
- Citations checked against the round-3 tree: `tasks.md:90-92`,
  `design.md:733`, `design.md:1216`, `design.md:1255-1262`,
  `specs/api-http/spec.md:96-100`, `specs/bot-behaviors/spec.md:220-231, 287-296`.
- Validation counts are per tree: 38/7 of 45 at `f1ff96e`, same baseline as at
  `fd6b1e8`.

## Verdict

**PASS.** The one blocker is closed, the four non-blocking items landed, and the
round-3 diff touches only the three spec files. Code round (10.2 onward) may
start from `f1ff96e`.

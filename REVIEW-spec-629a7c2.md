# Spec delta review: world-query-coarse-to-fine run 6 at 629a7c2 — CHANGES NEEDED

Reviewer: minecraft-reviewer@minecraft
Rev: `629a7c2` on `minecraft-wt-deepseek` (parent `c4b69fe`), round 6 of the run 6 spec delta
Scope: `git diff c4b69fe..629a7c2` — 3 delta files, +29/−19
(`openspec/changes/world-query-coarse-to-fine/{design.md,specs/bot-behaviors/spec.md,tasks.md}`). No
live-spec edit, no code. Reviewed from a detached worktree at `629a7c2`.

## Verdict

CHANGES NEEDED — one blocker (B1), one non-blocking wording note (N1).

The round-5 blocker was that the "coarse-only" fit case was claimed to answer inside the await "over
the full 512 extent". That claim is gone. In its place the delta now states an outcome rule "answers
200 inside the await if and only if its fine-read work fits the await's budget slices" and then
defines the zero-fine-read member as "every cube already built and settled, no candidate cell".
The rule is right; the definition of its member is not.

## B1 — blocker: the zero-fine-read member is impossible for an absent target, and the "pending,
not in_progress" rule disagrees with the in-progress requirement

Text at `629a7c2`:

- `specs/bot-behaviors/spec.md:121-126`: "Outcome rule for a route walk: it answers 200 inside the
  configured api-http handler await if and only if its fine-read work fits the await's budget slices
  … a walk with zero fine reads (every cube already built and settled, no candidate cell) is the
  fit-with-zero-fine-reads member of that rule, not a separate case."
- `design.md:556-560`: same rule, "A walk with zero fine reads — every cube already built and
  settled, no candidate cell — is the fit-with-zero-fine-reads member of that rule."
- `specs/bot-behaviors/spec.md:128-131` and `design.md:560-563`: "A walk whose cubes are not yet
  built answers `pending: true` (not `in_progress`): the drain/rebuild that builds them runs under
  the same per-tick budget and resumes on later ticks, so it is not an in-await case."
- `tasks.md:50` (6.3): "zero fine reads = the fit member … unbuilt cubes answer `pending: true`, not
  `in_progress`".
- `specs/bot-behaviors/spec.md:335-340`: absent targets: "a shell whose candidate cubes are all
  built … and yield no hit answers `nearest: null` (none)".
- `specs/bot-behaviors/spec.md:115-117`: "a shell not yet built answers `pending: true` without live
  block reads."

Two mechanisms in the code at this rev say the premise "every cube already built and settled, no
candidate cell" cannot hold for a target that is absent from the box:

1. **A built cube with no mask bit still goes to the fine layer.** `CoarseQuery.java:274-297`: for
   each ring cube, only `cube == null || pending.pending(...)` makes the shell pending
   (`:276-281`). A cube that is present and not pending goes to `cube.noneLoaded()` (`:282`, the
   never-generated case, counted `never_generated`) or — if it loaded anything — to the candidate
   scan. The coarse mask bit does not skip the fine read: a cube whose mask holds no bit for the
   target still yields candidate cells (the 8³-cell occupancy is over any block, not "holds a
   target"), so `FineProbe`/`FineMatch` is called per candidate cell. "No candidate cell" therefore
   only holds for an all-`noneLoaded()` box, which is a never-generated world, not the usual
   absent case (loaded chunks, target simply not in them).
2. **Absent targets settle as `nearest: null` only when every candidate cube is built**
   (`specs/bot-behaviors/spec.md:335-340`), which is the same condition as "every cube built and
   settled". So for the normal absent case: either a cube is unbuilt → the walk answers
   `pending: true` (not the "fit" member); or every cube is built → the walk does fine reads. The
   zero-fine-read member is only reachable for an all-never-generated box.

And the "not in_progress" clause contradicts the mechanism the same delta specifies:

- `specs/bot-behaviors/spec.md:307-319` (in-progress requirement, "the route awaits its walk future
  up to the route's handler await … if that expires while the walk is still waiting on a queued
  fine-read task (which includes a fine read the shared per-tick budget has not yet reached, and is
  the only in-progress state …), the route answers the documented 503 with `"reason":
  "in_progress"`."
- `QueryEngine.java:239-250`: at the deadline `inProgress = channel.waitingOnFine()`, and
  `waitingOnFine()` (`:184-186`) is `requestPending && !cancelled` — exactly "the walk is waiting on
  a queued fine-read task".
- `CoarseQuery.java:273-280`: a cube that is not built makes the shell pending, but the loop keeps
  checking the bound per cube and `CoarseQuery.java:272` sets `cutOff`; the run returns
  `Answer(..., anyPending=true, cutOff)` and `QueryEngine.java:275-276` returns
  `Outcome(null, …, inProgress)` — no answer, no `pending: true` field on the wire: the response is
  the 503 body, `"in_progress"` if a fine read is queued at expiry, `"cut_off"` otherwise. The only
  `pending: true` answer is the completed walk's per-shell `built:false` for a shell whose cubes are
  not all built, and it needs the walk to complete inside the await — for a large unbuilt extent it
  is the budget slice that ends the await, i.e. `in_progress`.

So at the await expiry a walk awaiting budgeted fine reads (including the drain/rebuild that builds
its cubes) is `in_progress` by the delta's own in-progress requirement, and `pending: true` is a
field of a returned 200, not an alternative to the 503. The round-6 text says the opposite ("not
`in_progress`", "not an in-await case").

Fix direction (one mechanism, stated the same in all four places):

- Drop the "every cube already built and settled, no candidate cell" definition of the member. The
  zero-fine-read member is "a walk that needs no fine read" — per the code that is a box whose cubes
  are settled and whose coarse scan yields no candidate cell to confirm (e.g. the never-generated
  box); do not claim it for the ordinary absent case, which does produce candidate cells.
- State the unbuilt case as the in-progress requirement already does: a walk still waiting on
  queued fine-read tasks at the await expiry answers 503 `in_progress`; a returned 200 may carry
  `pending: true` for a shell whose cubes are not all built (the walk completed inside the await).
  Either delete the "not in_progress / not an in-await case" sentence from `spec.md:128-131`,
  `design.md:560-563` and `tasks.md:50` (6.3), or restate it to match `spec.md:307-319`.

## N1 — non-blocking: "the extent size … (4 targets over the full 512 extent, 1,734 cubes …) enters
through how many fine reads the walk needs, not as a separate guarantee"

`spec.md:131-134` and `design.md:566-568`. The clause reads as a claim that the cube count enters
through fine reads; per `CoarseQuery.java:274-280` it enters through the coarse ring read (1,734
cubes' masks read from the snapshot, `design.md:175-177`), which is free of the fine budget and not
bounded by the await. Reword to "enters through the cube ledger read and the fine-read count".

## Checked and sound at 629a7c2

- Round-5 B1 fixed: no "over the full 512 extent" claim remains in the fit rule; the 512/768/1024
  figures sit in the extent-size note only.
- `spec.md:124-125`: "a walk with zero fine reads … is the fit-with-zero-fine-reads member of that
  rule, not a separate case" — the rule form itself is right; only its member definition (B1) is
  wrong.
- `design.md:551-556` and `spec.md:121-128`: the "cannot answer 200" side is consistent with
  `spec.md:307-319` (`in_progress` at await expiry, caller falls back to scan).
- The sentence that made design case (ii) look refuted ("A walk that hits a coarse bit still does
  its nearest-first fine reads") is now "Every walk that hits a coarse bit does its nearest-first
  fine reads …, so a hit belongs to the rule like any walk" — no longer a refutation.
- `tasks.md:50` (6.3) carries the rule but inherits the B1 member definition.
- Diff touches only the three files; no live-spec edit; no code change.

## Validation

- `openspec validate world-query-coarse-to-fine --strict` → `Change 'world-query-coarse-to-fine' is
  valid`, rc 0.
- `openspec validate --all --strict` → `38 passed, 7 failed (45 items)` — the baseline seen since
  `ae1d2e7`, unchanged; the name-form validates this change, the all-form fails elsewhere.
- No tests run: spec delta only, no code.

## Verdict

CHANGES NEEDED — fix B1 (the zero-fine-read member and the "pending, not in_progress" clause), then
re-review.

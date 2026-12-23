# Spec review: world-query-coarse-to-fine run 6, round 5 at c4b69fe — CHANGES NEEDED

- Reviewed rev: `c4b69fe` (round 5 of run 6; parent `d2c9f0a`; checked out detached at
  `/tmp/rev-c4b69fe-mine`; delta only — no code in this rev).
- Diff `d2c9f0a..c4b69fe`: 4 files, +72/−35 — `design.md`, `specs/api-http/spec.md`,
  `specs/bot-behaviors/spec.md`, `tasks.md`. No live-spec file is edited by this rev.
- Row: `qitem-20261223124231-99f61a6424eba04b`.
- Prior round: `REVIEW-spec-d2c9f0a.md` (commit `7a3fdff`) — B1 blocker, N1/N3/N4.
- Verdict: **CHANGES NEEDED**. Round 4's B1 (the design §5 splice) is fixed and N3
  is fixed properly (a MODIFIED Thread Safety requirement). The N4 edit is not
  correct: it names the settled-absent walk as one that "reaches its answer inside
  the await at 4 targets over the full 512 extent", but a 512 extent is 1,734 cubes
  and the settled-absent case requires them all built and settled — pending until the
  budgeted drain/rebuild finishes, not answerable inside one configured await. The
  edited paragraph also keeps the refuted "a cube already built and hit" footing and
  contradicts its own next sentence about hits (a hit does a fine read).

## 1. Validation (run at the rev, from `/tmp/rev-c4b69fe-mine`)

- `openspec validate world-query-coarse-to-fine --strict` → valid, rc 0.
- `openspec validate --all --strict` → `38 passed, 7 failed (45 items)` — the same
  baseline as rounds 3 and 4.

## 2. What round 5 did — and what still does not hold

### B1 — fixed

`design.md:182-184` now reads "…and the caller falls back to its scan; the budget (not
the await) never ends the walk. A larger extent (768: 3,750 cubes, 1024: 6,534 cubes)
reads the same way;". The sentence is no longer fused, and the claim is qualified to
the budget. No "never cut off" remains in the delta.

### N3 — addressed properly

`specs/api-http/spec.md:45-88` is now `## MODIFIED Requirements` → `### Requirement:
Thread Safety`, carrying the whole live requirement (live `openspec/specs/api-http/spec.md:48-86`:
the four body paragraphs, the "Observation endpoint runs on server thread" scenario,
and the two pool scenarios) with the world_query carve-out added to the opening
paragraph and a new scenario "World query issues its walk and awaits the walk future".
The live `CompletableFuture.join()` clause (`:49`, `:74`) is restated with the
exclusion. After archive the spec has one Thread Safety requirement and no second
requirement disagreeing with it. `design.md:264-272` describes this correctly. The
ADDED "World Query Route Thread Safety" requirement is gone.

### N1 — done

tasks.md 3.5, 5.4, 5.5, 5.6 are struck through with superseded notes; 6.2 now carries
the `in_progress` condition.

### The N4 edit — new blocker

Round 4's finding: "coarse-only (every cube answers from the snapshot without a fine
read, e.g. a cube already built and hit)" was wrong, because a hit still does a fine
read. Round 5 replaced the label with two cases in three places — `specs/bot-behaviors/spec.md:121-132`,
`design.md:555-562`, and design §12b's Consequences. The replacement says:

1. `specs/bot-behaviors/spec.md:121-129`, verbatim:

   > A walk whose fine reads all drain inside the route's configured api-http
   > handler await — the settled-absent case (every cube built and settled, no
   > candidate cell, no fine read), or a walk with fine reads that fit the
   > await's budget slices (await ÷ 50 ms ticks of the shared ≤ 2 ms/tick
   > budget) — reaches its answer inside the await at 4 targets over the full
   > 512 extent (a larger extent — 768 or 1024 start — is the same read over
   > more cubes: ≤ 3,750 and 6,534 cubes in the box, 1,734 at 512).

2. `design.md:555-562`: "A walk completes inside the await at 4 targets over the full
   512 extent in two cases: (i) the settled-absent case (every cube built and settled,
   no candidate cell, so no fine read at all), and (ii) a walk whose fine reads all
   drain within the await … A walk that hits a coarse bit still does its nearest-first
   fine reads to confirm the cell; a fine-layer walk over that extent is capped-route
   `in_progress` whenever its fine budget does not fit (a 512 start: 1,734 cubes in the
   box, 3,750 at 768, 6,534 at 1024)."

#### B1 (blocker): the settled-absent case is claimed to answer inside the await "over the full 512 extent" — the case where that is impossible

The settled-absent case is defined right there: "every cube built and settled, no
candidate cell, no fine read". A 512-extent start has 1,734 cubes
(`specs/bot-behaviors/spec.md:23-26` "the whole 512 box (1,734 cubes)", `:127`; task
6.1 `tasks.md:48` "drain/rebuild (1,010 cubes, 2.2 s) runs under the per-tick budget
and is resumable"). Those cubes become built and settled only after the drain and rebuild
run — at the per-tick budget, "resumable" by the delta's own words — which takes many
handlers' worth of time, not one configured await (a few ticks). Before that, a call
over a not-yet-built extent answers `pending: true` by the requirement's first bullet
(`specs/bot-behaviors/spec.md:118-120`, "a shell not yet built answers `pending: true`
without live block reads"), so it does not "reach its answer inside the await". The
sentence therefore claims an outcome for a scenario that is pending at that moment:
a 512 start cannot be "every cube built and settled" inside the route's configured
await unless the cubes were already settled from an earlier call (and then the walk has
no fine reads, but the first call is the one the scenario is about). This is the spec
prose misstating a behaviour that a test would fail against — the same class of error
round 4 flagged as N4 and the round 5 edit was meant to fix.

Also in the same paragraph, design's case (ii) is followed by "A walk that hits a
coarse bit still does its nearest-first fine reads to confirm the cell" and then by the
capped-route `in_progress` claim — so the text gives the "already built and hit" case
its refutation in the next sentence and still counts it as the thing that fits the
await in case (ii). The `specs/bot-behaviors/spec.md:121-128` sentence names "a walk with
fine reads that fit the await's budget slices" as the case that reaches the answer — a
walk that hit a coarse bit is that case only when its fine reads *fit*; the text no
longer says so for the hit case, and the parenthetical "e.g. a cube already built and
hit" was the thing round 4 condemned. The edit is half done: it removed the label and
put a hit's fine read back in the next sentence, but the two cases it lists still do
not decompose the population — case (i) is pending until the extent settles, and case
(ii)'s "fits" is what the following sentence contradicts for hits.

Fix direction: state the rule once in outcome terms — a route walk answers 200 inside
the configured await iff its fine-read work fits the await's budget slices (the
settled-absent walk is the fit-with-zero-fine-reads member of that class); a walk
whose fine reads exceed it answers 503 `in_progress` and the caller falls back. Drop
the "over the full 512 extent" quantification for the settled-absent case (or attach
it to the fit case alone, as the round-4 text had it before the label). In design,
move or delete "A walk that hits a coarse bit still does …" so it does not read as the
refutation of case (ii).

### Notes on the MODIFIED Thread Safety block (no action)

- `specs/api-http/spec.md:63-69` carries the live "The change MUST NOT alter which
  work runs on the server thread" paragraph into a change that does alter the
  route's thread story: the walk runs on a worker (never on the server thread
  before, either), the handler awaits the walk's future, and the fine reads hop to
  the server thread as budgeted tasks. The live requirement's own words make the
  exception explicit ("every Observation endpoint that reads world state MUST be
  wrapped in `server.execute()` + `CompletableFuture.join()`"), and the carve-out
  paragraph states it. Sound as written; the "MUST NOT alter" sentence is a live
  carry-over, not a claim the delta adds.
- The MODIFIED block restates the live scenarios unchanged
  (`specs/api-http/spec.md:70-88`), so no live scenario is dropped; the live
  requirement names are the same, so the archive replace is well-formed (this is
  the shape `openspec validate` checks and it passes).

## 3. Checked and sound at the rev

- `openspec validate` valid, rc 0; `--all` baseline unchanged at 38/7; touched paths
  are the four change files only, no live-spec edit.
- `specs/api-http/spec.md:47-88` — the MODIFIED Thread Safety requirement is a complete
  copy of live `:48-86` (same four paragraphs, same three scenarios) plus the
  carve-out paragraph text and the new world_query scenario; no live scenario is
  dropped and no requirement is left disagreeing.
- No per-handler literal remains; the single configured api-http timeout value matches
  live `openspec/specs/api-http/spec.md:484-520`.
- Direct path has no timeout and keeps the scan fallback (`specs/bot-behaviors/spec.md:269-277`,
  `:350-353`; design `:562-566`, `:575-580`).
- `in_progress` vs `cut_off` split consistent in both pages; B2 and B4 from round 3
  stay closed.
- design §5 splice (round 4 B1) fixed; "coarse-only" no longer appears in the delta.

## 4. Verdict

**CHANGES NEEDED.** One blocker: the settled-absent case is claimed to answer inside
the configured await "over the full 512 extent" (`specs/bot-behaviors/spec.md:121-129`;
`design.md:555-562` repeats it), when a 512 extent is 1,734 cubes that are pending until
the budgeted drain/rebuild settles them — the edit's own next sentence says a hit still
does a fine read. State the rule in fit terms (a walk answers inside the await iff its
fine reads fit the await's budget slices; settled-absent is the zero-fine-read member),
drop the "full 512 extent" quantification from the settled-absent case, and move the
"a walk that hits a coarse bit still does …" sentence so it does not read as the
refutation of case (ii). The MODIFIED Thread Safety block (N3) is sound; its notes
need no action.

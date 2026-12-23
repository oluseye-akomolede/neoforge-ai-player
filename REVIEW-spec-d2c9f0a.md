# Spec review: world-query-coarse-to-fine run 6, round 4 at d2c9f0a — CHANGES NEEDED

- Reviewed rev: `d2c9f0a` (round 4 of run 6; parent `268c942`; checked out detached at
  `/tmp/rev-d2c9f0a`; delta only — no code in this rev).
- Diff `268c942..d2c9f0a`: 4 files, +78/−36 — `design.md`, `specs/api-http/spec.md`,
  `specs/bot-behaviors/spec.md`, `tasks.md`. No live-spec file is edited by this rev.
- Row: `qitem-20261223124049-e0003f14d00792ab`.
- Prior round: `REVIEW-spec-268c942.md` (commit `8d2a989`) — B1 blocker, N1–N3.
- Verdict: **CHANGES NEEDED**. The direction is right — option (a) is adopted: the capped
  route walk whose fine reads exceed what fits in the configured await answers 503
  `in_progress` and the caller falls back. What blocks is one detail that now
  contradicts the section it sits in, plus two non-blocking residuals (N1, N2, N3 as
  renumbered below).

## 1. Validation (run at the rev)

- `openspec validate world-query-coarse-to-fine --strict` → `Change
  'world-query-coarse-to-fine' is valid`, rc 0.
- `openspec validate --all --strict` → `38 passed, 7 failed (45 items)` — the same
  baseline as round 3; failures are pre-existing unrelated changes.

## 2. What round 4 did

- **B1 (option a) taken.** The bot-behaviors "Built masks only, bounded time" bullet
  (`specs/bot-behaviors/spec.md:121-129`) now says the *coarse-only* walk (every cube
  answers from the snapshot without a fine read) reaches its answer inside the
  configured api-http await at 4 targets over the full 512 extent, and that a route
  walk needing more fine-read budget than fits in the configured await (await ÷ 50 ms
  ticks of the shared ≤ 2 ms/tick budget) cannot answer 200: the await expires first
  and the route answers 503 `in_progress`. Design §5 `:175-183`, §6 Latency
  `:246-253`, §12b `:547-555` and Consequences `:576-580` state the same. Good.
- **N1 partly done.** tasks.md 2.3, 3.4, 4.4, 5.1, 5.3 are struck through with
  "(superseded by 6.x …)" notes; 6.1 now says "the single configured api-http timeout
  value".
- **N2 done.** "or a worker reply" is gone from the bot-behaviors bullets, design §11
  and §12b; the bullet says the only in-progress state is waiting on a queued fine-read
  task (`specs/bot-behaviors/spec.md:309-311`).
- **N3 attempted — new finding below.** `specs/api-http/spec.md:45-60` adds
  `### Requirement: World Query Route Thread Safety` with the scenario "World query
  does not join the server thread"; the "satisfied by the wrap" argument is gone from
  the MODIFIED paragraph (`:22-30`) and design §6 Contract (`:259-269`).

## 3. Findings

### B1 (blocker): design §5 contains a sentence fragment that states the opposite of the round's own contract

`design.md:182` reads, verbatim (one line, run into the next sentence):

> `200 — and the caller falls back to its scan; the walk is never cut off A larger extent (768: 3,750 cubes, 1024: 6,534`

Two faults in that one edit:

1. "the walk is never cut off" is true only as a statement about the *budget* ("the
   budget never ends a walk"), and here is not qualified. Read in place it says the
   route walk is never cut off — which contracts the same paragraph's preceding
   sentence ("a route walk whose fine reads do not all drain within the configured
   await answers 503 `in_progress` at that await") and §12b's `"cut_off"` on the same
   page (`:545-547`, `:576-578`).
2. The sentence is fused into the next one: no period, no capitalisation — "never cut
   off A larger extent (768: 3,750 cubes, 1024: 6,534 cubes) reads the same way". The
   paragraph reads as two claims spliced; a reader cannot tell which noun sentence
   ends where. Fix: "... and the caller falls back to its scan; the budget (not the
   await) never ends the walk. A larger extent (768: 3,750 cubes, 1024: 6,534 cubes)
   reads the same way; ..." — or simply drop the clause, since §12b `:534-536` already
   states "the budget never ends a walk".

### N4 (non-blocking, residue of the same edit): "every cube answers from the snapshot without a fine read — e.g. a cube already built and hit"

`specs/bot-behaviors/spec.md:121-125` and `design.md:551-553` describe the coarse-only
walk as the one that reaches its answer inside the await. A route walk that hits a
coarse bit still does a fine read of the candidate cell to confirm the block state
(`specs/bot-behaviors/spec.md:109-112`, "nearest-first fine reads … compares the block
state directly"), so a walk over a cube "already built and hit" is *not* coarse-only —
it needs fine reads too. What actually completes inside the await is (i) the
no-hit/absent case (settled cubes, no candidate cell, no fine read), or (ii) a walk
whose fine-read work is small enough to drain inside the await. The bullet's parenthetical
("e.g. a cube already built and hit") therefore contradicts the "nearest-first fine
reads" bullet four lines above. Either name the settled-absent case and the "fine reads
that fit" case as the two that answer inside the await, or state the rule only in
budget terms (a walk whose fine reads all drain within the await answers 200; otherwise
503 `in_progress`) and drop the coarse-only label.

### N1 (non-blocking, residue — tasks.md)

- 6.2 `:50` still says the handler "answers its result or the documented 503
  (`cut_off` / `in_progress`)" — consistent — but 6.1 `:48` says "the HTTP handler
  thread awaits the walk under the single configured api-http timeout value" while 6.1's
  own text no longer says what happens when a route walk's fine reads do not fit; 6.3
  `:51` does. Fine as a task list; no action needed unless you want it uniform.
- 3.5 `:27` (not struck through) still lists "400 ms cap" as a test; 5.4 `:42` still
  says fine reads are "pumped … within its wait", 5.5 `:43` "query_ms measures the
  server-thread wait on the walk", 5.6 `:44` "deferred fine read is pumped by the
  caller's task". These are records of what those tasks were; whether to mark them is
  yours — 2.3/3.4/4.4/5.1/5.3 already are.

### N3 (non-blocking, residue — the ADDED requirement vs the live clause)

`specs/api-http/spec.md:53-60` adds an ADDED requirement whose first sentence says
the route "MUST satisfy Thread Safety through a modified clause … in place of the
`CompletableFuture.join()` on the server thread", and design `:264-269` says the live
"`server.execute()` + `CompletableFuture.join()` clause does not apply to this route".
The live `openspec/specs/api-http/spec.md:49` ("Observation endpoints … MUST be wrapped
in `server.execute()` + `CompletableFuture.join()`") and its scenario `:74` ("the
handler MUST block via CompletableFuture.join(), bounded, until the result is
available") still apply to every observation endpoint; an ADDED requirement cannot
replace an existing MUST — it only adds. A reader who archives this delta gets a live
spec in which two requirements disagree about `/api/world_query`. The machine-checkable
way is a MODIFIED **Thread Safety** requirement (it is the live requirement that owns
the `server.execute()` + `join()` MUST and its scenario) that excludes the world_query
route, or a MODIFIED of the specific clause; alternatively state the exception in the
MODIFIED "Timeouts MUST be bounded and reported" if that is the only one that bites.
The current prose ("through a modified clause", "does not apply") is the same
unsupported claim N3 named last round, restated in a new place.

## 4. Checked and sound at the rev

- `openspec validate` valid; created path set is only the change dir; live
  `openspec/specs/` untouched.
- Timeouts contract: the delta names "the single configured api-http timeout value
  (the same one configured in its one place that every bounded wait uses, not a
  per-handler literal)" (`specs/api-http/spec.md:27-30`), which matches live
  `openspec/specs/api-http/spec.md:484-520`; no per-handler literal remains.
- the direct behaviour path has no caller timeout: its walk stays
  in-progress while its fine read is queued, and the behaviour keeps its
  scan fallback (`specs/bot-behaviors/spec.md:269-277`, `:350-353`; design
  §12b `:556-560`, `:575-580`).
- The "in_progress vs cut_off" split is stated once per page and consistently
  (`specs/bot-behaviors/spec.md:302-318`, `:350-359`; design `:461-470`, `:540-547`,
  `:575-580`).
- B2 and B4 from round 3 remain closed (no "400 ms", "hard cap", "bounded join" in
  the delta bullets outside struck-through task text; absent scenario WHEN carries
  the settled precondition `specs/bot-behaviors/spec.md:411-413`).

## 5. Verdict

**CHANGES NEEDED.** The mechanism is settled and the page set is consistent except
design §5's spliced "never cut off A larger extent" sentence (`design.md:182`), which
states the opposite of the round's own route outcome (a route walk is cut off — it
gets 503 `in_progress` at the await). Fix that one paragraph (and ideally the
"already built and hit" coarse-only example, N4); the ADDED-vs-live Thread Safety
issue (N3) is the one to resolve before archive, not before this delta lands.

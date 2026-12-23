# Spec review: world-query-coarse-to-fine run 6, round 3 at 268c942 — CHANGES NEEDED

- Reviewed rev: `268c942` (round 3 of run 6; parent `13e2b0c`; checked out detached at
  `/tmp/rev-268c942`; delta only — no code in this rev).
- Diff `13e2b0c..268c942`: 4 files, +175/−155 — `design.md`, `specs/api-http/spec.md`,
  `specs/bot-behaviors/spec.md`, `tasks.md`. No live-spec file is edited by this rev.
- Row: `qitem-20261223123836-6a741e270acedbe8`.
- Prior round: `REVIEW-spec-13e2b0c.md` (commit `55f0ff8`) — B1 blocker, B2/B3/B4 residuals.

## 1. Validation (run at the rev)

- `openspec validate world-query-coarse-to-fine --strict` → `Change
  'world-query-coarse-to-fine' is valid`, rc 0.
- `openspec validate --all --strict` → `38 passed, 7 failed (45 items)` — the same
  baseline as round 2; the failures are pre-existing unrelated changes.

## 2. What round 3 fixed (verified at the rev)

- **B2 mostly closed.** Design §5 `:173-185` now states the walk off-thread and the
  server thread paying only the fine-read slice (≤ shared per-tick budget); §6 `:197-200`
  no longer says "synchronous route"; §6 Latency `:240-252` and Contract-with-api-http
  `:254-261` no longer state a bounded join or "no api-http delta"; §11's superseded note
  `:376-383` now names Accounting / Cost / Risks and each subsection is marked
  superseded or rewritten to §12b (Accounting `:474-484`, Cost/budget `:487-496`,
  Risks `:499-512`). No
  "400 ms", "hard cap", or "bounded join" remains in the bot-behaviors delta bullets.
- **B3 mostly closed.** `specs/api-http/spec.md` delta `:21-31` now says the
  `server.execute()` wrap issues the walk and the handler awaits the walk future under
  the single configured timeout value (not a per-handler literal), and every per-handler
  "400 ms cap" wording in the bot-behaviors delta is now "the route's configured handler
  await" (scenario renamed "The configured handler await is enforced").
- **B4 closed.** The absent scenario's WHEN (`specs/bot-behaviors/spec.md:403-405`) now
  carries the settled precondition ("every cube of a shell's extent has settled (built,
  with never-generated columns counted as empty)"). The old "Absent answers 200"
  scenario still overlaps it as the settled-extent restatement; that is not blocking.
- **B1 wording closed, mechanism still open.** The bot-behaviors bullets
  (`:286-318`) and design §12b (`:522-543`) now state ONE mechanism: the tick hook
  drains fine reads under the shared ≤ 2 ms/tick budget; the route handler awaits the
  walk future up to the configured api-http timeout; expiry while the walk waits on a
  queued fine read gives 503 `in_progress`, expiry with no fine read pending gives
  `cut_off`; the direct path has no timeout and keeps its scan fallback. That is
  coherent. What remains is a consequence of the chosen mechanism that the delta does
  not own yet (B1-residual below).

## 3. Findings

### B1-residual (blocker): the chosen fine-read mechanism makes the capped route fail on a walk that needs fine reads

With the chosen mechanism the walk's fine reads are drained only by the tick hook, at
most one tick's budget (≤ 2 ms of fine-read work, all queries together) per tick, and the
route handler waits at most the api-http configured timeout — the value live
`openspec/specs/api-http/spec.md:486-520` describes as "chosen so a healthy server is
never reported as timed out" (normal work completes in milliseconds). A walk that needs
more fine-read work than fits in (timeout / 50 ms tick) ticks of the shared budget can
therefore never answer 200 through the route: the handler await expires first and the
route answers 503 `in_progress`.

Where the delta contradicts itself about this:

- `specs/bot-behaviors/spec.md:119-125` ("Built masks only, bounded time"): "One call's
  walk reaches its answer inside the route's configured api-http handler await at 4
  targets over the full 512 extent … the configured api-http handler await is enforced
  on the HTTP handler thread and an over-cap call is cut off with a 503". A 512-extent
  call with candidate hits in several shells posts a fine read per candidate 8³ cell
  (nearest-first, `:109-111`); those reads are now drained only at budget per tick, and
  the delta names no path that lets such a call reach its answer under the cap.
- `design.md:530-539` (§12b, fine reads): same — "the route's handler await expiring
  gives 503 `in_progress`", "resumed on the next tick if not reached".
- `design.md:173-186` (§5, "the walk runs off the server thread; the server thread pays
  only the fine-read slice ≤ the shared per-tick query budget (2 ms)") and `:515-520`
  ("the server thread still waited up to 400 ms per route search and up to 50 ms per
  direct call") keep a 400 ms / 50 ms expectation against a budget that no longer
  admits it.

The spec must own the outcome. Either:

1. adopt the mechanism's consequence — state that a capped route walk that needs more
   fine-read budget than fits in the handler timeout answers 503 `in_progress` and the
   caller falls back (e.g. one fine-read task per tick against the tick cost), and drop
   the "reaches its answer inside the handler await at 512" claim; or
2. keep the "answers within the handler await" claim and give the capped route a path
   that can meet it (fine reads drained by the advance of the walk and posted to the
   server thread in time), stated as one mechanism on every page.

This is the same decision the lead's run 6 fix is about; the numbers do not let both
statements stand.

### N1 (non-blocking, but cheap to fix in the same round): the pre-round-3 task list still describes the superseded mechanism

`tasks.md` section 6 was updated (`:48-53`), but the earlier task lines done-text still
reads as live contract:

- `:14` task 2.3: "observation endpoint under the api-http Thread Safety/Timeouts
  contract (`server.execute()` + bounded join, 503 on expiry)"; `:48`/`:49` task 6.1/6.2
  now say the route's server task issues the walk and returns. Mark 2.3 as superseded
  by 6.x.
- `:26` task 3.4 ("the route enforces the 400 ms cap"), `:34` task 4.4 ("503 only while
  pending past 400 ms"), `:39` task 5.1 ("callers keep the synchronous bounded API …
  fine reads deferred to the caller's own server-thread task and pumped within its
  wait") and `:41` task 5.3 ("waiting for its future up to the caller's bound (route
  400 ms cap; direct path 50 ms)"). A `[x]` line is a record of what was done, not a
  statement of what holds; say so, or a later reader reads tasks.md as the current
  mechanism. `:48` (task 6.1) also still says "the HTTP handler thread awaits the walk
  up to the 400 ms cap" while 6.2 `:49` says "under the api-http single configured
  timeout value" — the same page now uses both names.

### N2 (non-blocking): "worker reply" is not a fine-read state the mechanism produces

`specs/bot-behaviors/spec.md:302-305`, `:355-359` and `design.md:460-463`, `:560-563`
name `in_progress` as "waiting on a queued fine-read task **or a worker reply**" (also
`design.md:561-562` in the Consequences list). In the
one mechanism the walk is a worker; its only resume is the server-thread fine-read task
(§12b `:530-533`). A "worker reply" wait exists only in the removed §11 pump. Either
name the queued fine read only, or say what a "worker reply" is in §12b. Minor because
both states already map to `in_progress` on the route.

### N3 (non-blocking): the route delta cites a Timeouts contract it does not modify

`specs/api-http/spec.md` delta `:28-31` says the await uses "the single configured
api-http timeout value (the same one configured in its one place that every bounded wait
uses, not a per-handler literal)". Live `openspec/specs/api-http/spec.md:49` ("MUST be
wrapped in `server.execute()` + `CompletableFuture.join()`"), `:74` ("the handler MUST
block via CompletableFuture.join(), bounded"), `:484-520` ("a request whose handler must
wait for the main server thread … the bound MUST be chosen so a healthy server is never
reported as timed out") describe a wait on the server thread. The delta's sentence "the
existing `server.execute()` + `CompletableFuture.join()` clause is satisfied by the wrap
on the issue task, and the await is on the walk's future" asserts the live clause is met
without modifying it; a reader of `openspec/specs/api-http/spec.md` alone still reads
"handler blocks in join until the result is available" and "the bound exists to
distinguish the server is stalled from the server is slow, not to police ordinary
latency". The delta should add a MODIFIED requirement (the world_query route awaits the
walk future, not the server thread) rather than argue the old clause covers it — the
"no per-handler literal" part is fine.

## 4. Checked and sound

- The live `api-http` Timeouts contract says the configured bound is not a latency
  police; the round-3 naming is consistent with that (live `:490-497`, `:516-520`).
- The delta's "the server thread never waits" is not contradicted by any remaining
  "handler blocks in join on the server thread" sentence in the change's own
  `bot-behaviors` delta.
- `specs/api-http/spec.md` delta is still declared; `design.md:258-260` now says the
  change carries one.
- All changed paths are `openspec/changes/world-query-coarse-to-fine/**`; live
  `openspec/specs/` untouched.

## 5. Verdict

**CHANGES NEEDED.** Round 3 closes B2, B3 and B4 and makes B1's wording one mechanism.
B1's remaining blocker is the outcome that mechanism forces on a capped route walk that
needs fine reads: the delta cannot both promise the answer inside the api-http handler
await at the 512 extent and drain fine reads only at a shared ≤ 2 ms/tick budget that
cannot deliver that answer before the await expires. Pick one and state it on every page
(§5, §12b, the bot-behaviors "Built masks only, bounded time" bullet); N1–N3 are cheap
cleanups for the same round.

# Review: world-query-coarse-to-fine run 13 spec delta

## Verdict

**CHANGES NEEDED** at `b89469a` — one blocker (B1): the run-13 partial-answer
clause (api-http, the flagged lead call 3) contradicts four unamended
bot-behaviors statements that still say an expired await is a 503 and "never
a 200 with a partial answer" / "never a partial 200". The delta amended the
api-http 503 requirement and one of its scenarios, but not the bot-behaviors
side of the same rule.

The rest of the delta (innermost hit shell; whole tick body under one 2 ms
budget; the withdrawn `<= ~3 ms` allowance; the api-http clause text itself)
is sound. B1 is a wording/consistency fix, not a design objection; the lead's
decision on the flagged clause is still the gating policy question (see N1).

## Commit

- Reviewed rev: `b89469ab577f1db047634df22603c23a2eb8848e` (`minecraft-wt-deepseek`).
- Delta over the run-12 code rev `ce1e08a` (spec PASS `a9552fe`): 1 commit,
  4 files, +287/−15 — `design.md` §12h (12h.1–12h.5), `specs/bot-behaviors/spec.md`
  (Settled bullet; One Shared Per-Tick Budget rewritten; two run-13
  requirements), `specs/api-http/spec.md` (partial-answer clause + amended
  503 scenario), `tasks.md` section 12 (12.1–12.6).
- Docs only; no code changed. `openspec validate world-query-coarse-to-fine
  --strict` in a worktree at `b89469a`: `Change 'world-query-coarse-to-fine'
  is valid`, rc 0.

## Blocker

### B1 — bot-behaviors still forbids the partial 200 the api-http delta adds

`api-http/spec.md` gains "Partial answer at expiry before 503 (run 13, §12h.3;
FLAGGED to the lead — this changes the 503 rule)" (`:121-133`) and the new
scenario "A walk that ran past its deadline answers its best partial answer,
not 503 (run 13)" (`:169-180`). The bot-behaviors side of the same rule is
**not** amended, and four passages still state the opposite (at least the
first two and the scenario are unambiguous conflicts; `:127-131` describes the
`in_progress` case the clause now answers 200 for):

- `bot-behaviors/spec.md:49-51` (the route description): "an expired await
  returns the documented HTTP 503 error body — never a 200 with a partial
  body."
- `bot-behaviors/spec.md:137-139` (the bounds bullet): "The configured
  api-http handler await is enforced on the HTTP handler thread; an
  over-await call is answered with the documented 503, never a partial 200."
- `bot-behaviors/spec.md:181-186` ("Scenario: The configured handler await is
  enforced"): "**THEN** the route answers the documented HTTP 503 error body
  (never a 200 with a partial answer)…"
- `bot-behaviors/spec.md:127-131` (the in_progress scenario): "the await
  expires first, the route answers 503 `"reason": "in_progress"`" — this one
  is the same case the new api-http clause now answers 200 for.

The new clause says "when the handler deadline passes and the walk has
produced no Outcome, but the walk has a best partial answer so far … the
handler SHALL answer 200 with that partial answer body … a 503 … is returned
only when the walk has no partial answer at the deadline". A reader or a test
author has two live requirements saying opposite things; a test written
against `:181-186` (503, never a partial 200) would go red on the new
scenario.

**Fix:** amend those bot-behaviors passages the same way the api-http side
was amended — the 503 sentence becomes "a 503 only when the walk has no
partial answer at the deadline; with a partial answer it is the 200 partial
answer (run 13, §12h.3)" — or mark them superseded by the api-http clause.
This is the same shape as the run-12 round-1 blocker: an ADDED block on top
of an unchanged opposite sentence.

## Verified sound at b89469a

- **Innermost hit shell (§12h.1, bot-behaviors "The Shell Walk Stops at the
  Innermost Hit Shell (run 13)", `:994-1029`).** Requirement and both
  scenarios read as stated: the walk ends at the end of the shell in which
  every target has a confirmed hit; no later shell is walked, queued or
  reported pending; `nearest` non-null; the off-spawn R64 (-48,-300) case
  expects the 25.5-block hit inside shell 64 with no later shell;
  `pending: false`, `cutOff: false`; the run-12 answer is named red. The
  "Settled" bullet (`:140-150`) is amended in place (the old "a shell after a
  hit is not scanned for hits" text now carries the run-13 reading and the
  pending-ring wait), so there is no stale Settled sentence. The old
  "later shells are reported" contract is named as superseded in §12h.1 and
  task 12.3 says the run 8/9 tests are adapted.
- **Whole tick body under one 2 ms cap (§12h.2, bot-behaviors `:1031-1068`).**
  The rewritten "One Shared Per-Tick Budget (run 9)" (`:762-816`) now puts
  `drainStoreEvents()`, the retry sweep (`tickRetry`, bounded per tick), the
  per-store `hasLevel`, the walk hand-back (`applyQueueRequests`) and the
  snapshot publish inside the one 2 ms budget or carried to the next tick,
  and withdraws the earlier `<= ~3 ms` allowance (`:795-800`: "`avg_ms <=
  2.0` ms per active tick … the earlier `<= ~3 ms` allowance is
  withdrawn"). The new requirement "The Tick Body Spends Its Whole Budget
  Under One 2 ms Cap (run 13)" (`:1031-1050`) states the same and lists the
  items; the two scenarios (`:1051-1068`) cover a busy tick and a deferred
  publish. No other `avg_ms` sentence in the spec still carries the old
  allowance (the only other `avg_ms` matches, `:795-797` and `:1056`, are
  the new `<= 2.0` rule).
- **Partial answer clause text (api-http `:121-133`, `:169-180`).** The
  clause keeps the 400 ms route bound and the 50 ms grace unchanged
  (`ROUTE_BOUND_MS` = 400, `WorldQueryService.java:1678`;
  `WALK_OUTCOME_GRACE_MS` = 50, `:1689`; `WORLD_QUERY_CAP_MS` = 400,
  `HttpApiServer.java:130`), answers 200 with the best partial answer only
  when a shell was walked, and 503 when nothing was walked. It is correctly
  marked FLAGGED to the lead (design §12h.3 `:1571-1598`, api-http `:121`),
  and task 12.5 is gated: "only if the lead's answer to the flagged clause
  allows it".
- **`openspec validate world-query-coarse-to-fine --strict`**: valid, rc 0.
- **Tasks section 12 (`tasks.md:108-117`).** 12.1–12.6 present and unticked;
  12.6 carries "reviewer PASS; hand the reviewed sha to the lead".
- **No timeout widening** (§12h.4): `ROUTE_BOUND_MS` / `WORLD_QUERY_CAP_MS`
  400 and `WALK_OUTCOME_GRACE_MS` 50 unchanged in the text, and the clause
  repeats "no widened timeout".

## Non-blocking notes

- **N1 (lead decision pending, not a blocker for the builder's wording).**
  The partial-answer clause changes the 503 rule and is FLAGGED; design §12h.3
  presents the lead's alternative (no partial-answer rule, clause dropped,
  503 stays for a walk with no Outcome at the deadline). Task 12.5 is gated
  on the lead's answer; if the lead declines, B1's fix is to drop the clause
  and the new scenario instead of amending the bot-behaviors 503 text.
- **N2 (design only).** §12h.2 says the retry sweep "keeps a cursor into a
  snapshot list of column keys" and examines at most `RETRY_SWEEP_BATCH`
  (64) columns per tick, then in the same paragraph says "within
  `ceil(n / 128)` ticks". 64 per tick gives `ceil(n / 64)`; pick one number
  so the design matches its own constant.
- **N3 (api-http).** The new clause says the walk "publishes its partial
  answer while it runs (the innermost hit shell's answer or the shells walked
  so far), never after the deadline". `walk_ms` is counted at the worker's
  completion, and the new scenario says a walk cut off at the deadline is
  counted "once in `walk_ms` and once in `walks_expired` (it had no Outcome
  at the deadline)". Confirm at task 12.5 that the partial-answer path does
  not make the walk count twice in `walk_ms` (the existing accounting counts
  at completion; a worker that later completes must not add a second count).
- **N4 (bot-behaviors, wording).** The rewritten budget requirement packs
  "runs after the budgeted phases and is bounded to two ticks" and "the walk
  hand-back and the snapshot publish are time-boxed slices inside the same
  2 ms budget" into one sentence; §12h.2 puts the hand-back after the
  budgeted phases inside the budget's remaining time. The wording is
  consistent with §12h.2 but reads like two rules; tidy if touching the
  sentence for B1 anyway.

## Recommendation

Fix B1 (amend or supersede the four bot-behaviors 503 statements), optionally
N2/N4, and resubmit. The delta's design is sound; once the bot-behaviors
wording agrees with the api-http clause, the delta is PASS and code can start
after the lead's answer on the flagged clause (task 12.5).

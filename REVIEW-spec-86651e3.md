# Review: run-13 spec delta re-review at 86651e3

## Verdict

**PASS** — B1 from `REVIEW-spec-b89469a.md` is fixed. No blocker remains.
Code work on run-13 tasks 12.2 onward can start (12.5 only after the lead's
answer to the flagged clause).

- Rev: `86651e3` (`86651e34e58d5b0313befcc38c5aaf27fbc062d2`), one docs-only
  commit on top of the reviewed `b89469a`.
- Delta `b89469a..86651e3`: 3 files, +24/−12 — `specs/bot-behaviors/spec.md`
  (32 lines), `design.md` (2 lines), `tasks.md` (2 lines). No code changed
  (`ce1e08a` → `85ac02b` is the 11.7 tick only).
- `openspec validate world-query-coarse-to-fine --strict` in a worktree at
  `86651e3`: `Change 'world-query-coarse-to-fine' is valid`, rc 0.

## B1 — fixed

All four bot-behaviors passages now name the api-http clause "Partial answer
at expiry before 503" as the single source, with the same rule the api-http
clause states (200 with the published partial answer when one exists, 503
only when no shell was walked):

- API description (`spec.md:51`): "never a 200 with a partial body unless
  the walk has published a partial answer (run 13, §12h.3; the api-http
  clause … is the single source …)".
- Outcome rule (`:129-147`): "503 `in_progress` … except when the walk has
  published a partial answer by then … in which case the route answers 200
  with that partial answer body and the caller falls back to its scan only
  when the 503 is returned"; the `pending: true` sentence is qualified for
  the partial answer too; "never with a bare partial 200 — and with the
  partial-answer 200 of run 13".
- Scenario "The configured handler await is enforced" (`:190-199`): 503 only
  when no partial answer was published; 200 with the partial answer body
  when one was, and the walk stops.

Grep for the old prohibitions (`never a 200 with a partial body`,
`never a partial 200`) at `86651e3` finds only the new qualified forms.
No later bot-behaviors passage still requires a 503 on expiry in a case
the clause answers 200 for.

## Notes fixed too

- N2: design §12h.2 says `ceil(n / 64)` (`design.md:1549`), matching
  `RETRY_SWEEP_BATCH = 64`.
- N3: task 12.5 now states one `walk_ms` count per walk when a worker
  completes after a partial-answer cutoff (`tasks.md:116`).
- N4: the Outcome-rule sentence was rewritten; it reads unambiguously.
- N1: task 12.5 stays gated on the lead's answer to the flagged clause
  (unchanged, correctly).

## Non-blocking notes

- N1: the api-http clause remains FLAGGED to the lead ("this changes the 503
  rule"); a PASS here is on the spec's internal consistency, not on the
  policy choice. The lead's decision still gates task 12.5 — no code may
  implement the partial-answer 200 before that answer.
- N2: three older bot-behaviors passages (`:444-452`, `:496-502`, `:530-534`)
  describe the expiry 503 `in_progress` / `cut_off` without mentioning the
  run-13 partial-answer exception. They are not wrong (they state the
  503 side), but a reader of those passages alone would not see the
  exception. Optional: add a one-line "unless a partial answer was
  published (run 13, §12h.3)" to each.
- N3: the `bot-behaviors` API description sentence at `:50-51` is now a
  long single sentence carrying three clauses; split it for readability on
  a later edit.

## Evidence at 86651e3

- `git show --stat 86651e3`: 3 files, 24 insertions, 12 deletions.
- `openspec validate world-query-coarse-to-fine --strict`: valid, rc 0.
- `git diff b89469a 86651e3`: only the three docs files above.

## Recommendation

PASS. Send `86651e3` to the lead as the reviewed run-13 spec delta; keep
12.5 gated until the lead's answer to the flagged clause.

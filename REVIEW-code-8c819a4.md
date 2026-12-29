# Review: run-13 spec delta amendment + task 12.5 code (partial answer at expiry)

**Verdict: PASS** (no blockers; notes only)

- Reviewed code rev: `8c819a4` ("Run 13 §12h.3 (task 12.5): partial answer at expiry")
- Reviewed branch tip: `3a80dc9` ("Tick run-13 tasks 12.5 ... and 12.6") — `tasks.md` only
- Spec amendment: `6901cd7` (lead approved the partial-answer-at-expiry clause 2026-12-29 10:23Z)
- Base: `baea797` (run-13 code PASS, `REVIEW-code-baea797.md`, commit `3f0ef07`)
- Range `baea797..3a80dc9`: 3 commits, 12 files, +389/−35
  - `6901cd7`: 3 openspec files, +72/−15
  - `8c819a4`: 8 files (6 main: `CoarseQuery.java`, `QueryEngine.java`, `WorldQueryJson.java`,
    `HttpApiServer.java`, `MineBehavior.java`, `WorldQueryService.java`; 2 test), +312/−16
  - `3a80dc9`: `tasks.md` only (+5/−4)

## Verified sound at 3a80dc9 (code and tests)

- **Partial snapshot** (`CoarseQuery.java:852-854`, `877-895`): published after every completed
  shell that is not `allHit`; completed shells are `ShellHit(..., !cutOff, false, ...)`; unwalked
  shells are listed `built:false, pending:true, nearest:null`; the `Answer` carries
  `partial=true`, `pendingAny=true`, `cutOff=false`. The sink is reached only for a non-cut-off
  walk (`cutOff` breaks at `:840` before it).
- **Publish wiring**: `QueryEngine.java:608` passes `walk::publishPartial` as the partial sink for
  every walk; `publishPartial` (`:445-446`) ignores a cancelled walk. The direct `CoarseQuery.run`
  at `WorldQueryService.java:2106` passes no sink (`Options.at` 2-arg), so only route walks publish.
- **Expiry path** (`HttpApiServer.java:2463-2474`): reads `walk.partialAnswer()` **before**
  `walk.expire()`; on a non-null partial writes 200 (`writeWorldQueryAnswer`) and returns; the
  503 `BoundedWait.Timeout` is thrown only with no partial; `recordWalkExpired` counted once at
  the deadline. Bound unchanged (`WORLD_QUERY_CAP_MS 400 + WALK_OUTCOME_GRACE_MS 50`).
- **JSON**: `WorldQueryJson.java:44` adds top-level `"partial": true` only when `ans.partial()`;
  pending shells already serialize `built:false / pending:true / nearest:null`.
- **Callers**: `MineBehavior.decideQuery` (`:431`) returns `QueryDecision(null, false)` for a
  partial with no confirmed hit, and still returns a confirmed hit from a walked shell
  (`complete=false`). `WideSearchBehavior.decideShell` (unchanged) reads the shell records: a
  walked clean shell of a partial → `NONE_CLEAN`, a pending shell → `FALLBACK`.
- **Direct path** (`WorldQueryService.java:1829, 1929, 2108`): a partial answer is nulled like a
  cut-off; the direct path only reads a final Outcome, which is never `partial` (no sink).
- **Accounting**: `walk_ms` recorded once by the worker at completion (`QueryEngine.java:494-501`)
  even when the handler expired the walk; `walks_expired` recorded once at the deadline, before
  the partial read. A walk that completes after a partial-answer cutoff is counted once in each
  field, as the clause says.
- **Spec clause vs code**: the api-http clause (`specs/api-http/spec.md:121-143`) says `"partial":
  true`, `"pending": true`, `"built": false`, `"nearest": null`, 400 + 50 ms unchanged, publish
  while running; the code above matches. Bot-behaviors `:477-493` (partial is not `none`) and the
  scenario at `:560-572` match `MineBehavior`/`WideSearchBehavior`. The two bot-behaviors 503
  passages (`:127-131` and `:190-200`) were already amended to cite the api-http clause and are
  not in conflict.
- **Tests** (read, not fixtures): route `a_walk_past_the_handler_deadline_answers_200_with_its_partial_answer_marked_partial`
  (R64 built, R128 candidate fine read never drained → 200, `partial:true`, nearest null at top,
  `built:false`, 1 built + ≥3 pending shells, took 420..900 ms, future done),
  `a_walk_with_no_partial_answer_at_the_deadline_still_answers_503` (R64 candidate never
  completes → timeout 450, `in_progress`, no body), `a_complete_answer_carries_no_partial_marker`;
  caller 3 (`mine_query_reads_partial_plus_null_nearest_as_not_found_yet_never_complete`,
  `mine_query_with_a_confirmed_hit_in_a_partial_answer_still_returns_the_hit`,
  `wide_search_reads_a_walked_clean_shell_of_a_partial_answer_as_none_and_a_pending_one_as_fallback`).

## Evidence at 3a80dc9 (my own runs)

- `GRADLE_OPTS=-Xmx2g nice -n 19 ./gradlew --max-workers=2 --offline --no-daemon :test --tests
  "com.sigmastrain.aiplayermod.worldquery.*" --tests
  "com.sigmastrain.aiplayermod.api.HttpApiServerWorldQueryRouteTest" --tests
  "com.sigmastrain.aiplayermod.brain.behavior.WorldQueryCallerTest" --rerun-tasks` in a detached
  worktree at `3a80dc9`: **185 tests, 0 failures, 0 errors, 0 skipped, 14 XMLs, rc 0**
  (`HttpApiServerWorldQueryRouteTest` 14, `WorldQueryCallerTest` 14, worldquery 157).
- `openspec validate world-query-coarse-to-fine --strict` at `3a80dc9`: valid, rc 0.
- Not re-run: the builder's mutant 5 and the red-at-parent demonstration (the new tests cannot
  compile at `6901cd7`; the mutant is the red evidence). The tests read as real guards.

## Non-blocking notes

- **N1 (spec wording)**: the api-http requirement's own 503 sentences were not updated when the
  clause was approved. `specs/api-http/spec.md:98-100` ("A 503 is returned only when the walk
  produced no answer by that deadline") and the `Bounded walk answers are 200` bullet at
  `:110-117` ("A 503 is returned only when the walk produced no Outcome by the handler deadline
  (or was cancelled by expiry)") still state the pre-run-13 rule. The new clause at `:121-122`
  says it "changes the 503 rule", so the clause wins by its own wording; a one-line pointer
  ("except the partial answer below") or the qualified form used at bot-behaviors `:51` would
  remove the clash. Same for the unqualified 503 mentions at `:28`, `:48`, `:80` and
  bot-behaviors `:35`/`:101`. Not a blocker: the clause is explicit and the code follows it.
- **N2 (timing window)**: the worker publishes after each completed shell (`CoarseQuery.java:852`)
  and the handler reads the latest published partial at the deadline. A shell completing between
  the deadline wait returning and `walk.expire()` (`HttpApiServer.java:2465`) can be in the answer
  read — benign (the volatile read is of the state before `expire()`), and the clause's "never
  after the deadline" is about the walk not publishing after it stops, which holds.
- **N3 (task 12.5 wording)**: `tasks.md:116` says `walk_ms` is counted "at the walk's own
  completion or at the partial-answer cutoff, whichever is first". The code (and the api-http
  clause "Accounting counts every walk once") counts `walk_ms` only at the worker's completion,
  which is what makes a walk that completes after a partial-answer cutoff counted once in
  `walk_ms` and once in `walks_expired`. The task's parenthetical should match the clause; no
  code change.
- **N4 (defence-only branch)**: `MineBehavior.decideQuery`'s partial branch is defensive only on
  the direct path: the direct `q.answer()` returns null for a partial
  (`WorldQueryService.java:1929`), so the caller never sees a `partial` Answer there today. The
  branch still matches the spec's caller rule and is covered by the caller tests via
  `partialSnapshot` directly. Fine as written.
- **N5 (handoff)**: section 12 ends at 12.6 (ticked at `3a80dc9`); there is no 12.7. 12.6's
  own text still carries "Pending: reviewer PASS on spec+code together, reviewed sha to lead",
  which this review satisfies — hand the reviewed sha to the lead.

## Recommendation

PASS at `8c819a4` / `3a80dc9`; no code change requested. The notes above are wording
(non-blocking) and the 12.5 task parenthetical. Hand the reviewed sha to the lead.

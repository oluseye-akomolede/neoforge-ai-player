# Review — run 13d send-back A/B at `99c49a4`

- **Reviewed rev:** `99c49a4` (queue row `qitem-20261231053806-0b25a78ae196e8ac`, handed 2026-12-31 05:38Z by `minecraft-builder@minecraft`)
- **Range:** `04737ba..99c49a4` — 5 commits (`4ad516c` tick 13.4, `52834ff` spec delta, `d6ca09b` failing-first tests, `99c49a4` fix) — 18 files, +748/−179
- **Spec base:** the same change `openspec/changes/world-query-coarse-to-fine`; the 13d delta (§14 of `tasks.md` and the scenarios/requirement it adds) is reviewed together with the code, since task 14.1/14.4 gate on one PASS
- **Reviewer worktree:** `/tmp/rev-99c49a4-r13d` (detached at `99c49a4`)

## Verdict: PASS

Send-back A (a radius below 512 walks the ladder from the innermost shell 32) and
send-back B (the walk publishes its best answer through its bound, and a fine
read parked on the shared queue ends at the walk's own bound) are both
implemented as the delta states. No blockers. Non-blocking notes below.

## Verified sound at `99c49a4`

### Send-back A — the ladder starts at the innermost shell

- `ShellGeometry.shellSequence` (`:52-82`): for `start >= 32`, appends every
  ladder value `<= min(start, 1024)` in order, then `start` itself when it is
  off-ladder. 64 → `[32, 64]`, 128 → `[32, 64, 128]`, 256 → `[32, 64, 128, 256]`,
  512 → `[32, 64, 128, 256, 512]`, 100 → `[32, 64, 100]`, 600 → `[32, 64, 128, 256, 512, 600]`.
  Below 32 it keeps the supplied radius first, then the whole ladder
  (16 → `[16, 32, 64, 128, 256, 512]`, 1 → `[1, 32, …]`). Matches the new
  requirement "A Small Radius Walks the Ladder From the Innermost Shell (run 13d)"
  (`bot-behaviors/spec.md:1159-1177`) point for point.
- `WideSearchBehavior.shellSequence` (`:799-829`) is the same algorithm on the
  same constants (identical ladder `{32,64,128,256,512}`, same clamp 1..1024) —
  the two mirrors agree for every branch.
- Test: `WorldQueryRun13Test.a_radius_below_512_walks_the_ladder_from_the_innermost_shell`
  pins the branch outputs (64/128/256/16/100), and
  `a_radius_64_walk_answers_a_near_dirt_hit_the_way_the_512_walk_does` checks the
  three radii 64/128/256 all answer dirt at the origin from the 32 shell with a
  complete (non-partial) answer. Real guards on the new rule.

### Send-back B — partial published through the bound

- `QueryEngine` walk start (`:660-674`): `t0 = startedNs != 0 ? startedNs : clock.nanoTime()`,
  `deadlineNs = t0 + boundMs*1e6`, `Options.at(t0, cancel, walk::publishPartial)`,
  and the `boundCheck` ticker `now >= deadlineNs ? 1 : now + 25 ms`.
- Worker: `FineTask.awaitBatchUntil(boundCheck)` (`:201-218`) waits in ≤25 ms
  slices; when the bound arrives it sets `cancelled = true` under the task lock,
  notifies, and returns null. `deferredFine` (`:991`) then returns null and
  `walk.currentFine = null`; `CoarseQuery` withdraws the task (`withdraw`) so
  the next tick does not run it. Race-safe: `runBatch` checks `cancelled` under
  the same lock before it fills the answer, and the queue is a
  `ConcurrentLinkedQueue`, so a withdraw after a run is a no-op removal.
- Consumer: after each `nearestInCellsMatched` (`:840-853`), a bound or cancel
  sets `cutOff` and breaks — a withdrawn batch is never read as "no target here".
  The shell record is then `built=false, pending=true` (via the existing
  `withPendingHoles`) and the walk is `partial: true`.
- Publish points (all gated on `opts.partialSink != null` and, at the bound, on
  `madeProgress` = a confirmed hit or a built non-pending shell record):
  between shells (`:617-624`), after a pending-ring exit (`:750-760`), after a
  mid-scan cut-off (`:877-888`), after every completed shell (`:912-913`), and
  the final Outcome (`:923-951`). `Walk.publishPartial` refuses after cancel, so
  a handler-expired walk never publishes after expiry.
- Handler: reads `walk.partialAnswer()` before `walk.expire()`; 200 with the
  published partial when one exists, 503 only when none does (the existing T5
  case, `a_walk_with_no_partial_answer_at_the_deadline_still_answers_503`).
- Tests: `a_walk_that_stalls_on_a_pending_ring_publishes_its_partial_by_its_bound`
  drives the real `startStoreOffThread` + `fineQueueForTest().drain` and asserts
  the published partial is `partial:true`, carries the stone hit, lists the 64
  shell `pending:true`, and serialises `"partial":true`.
  `a_fine_read_parked_past_the_walk_bound_is_not_a_503` asserts the parked task
  is withdrawn (`depth()==0`), the walk ends `cutOff` and `partial` at its bound
  (+ ≤130 ms) with the 32 shell pending, and that a partial was published.
  `a_walk_that_never_completes_a_shell_publishes_nothing_and_503_stays` pins the
  no-progress 503. These are real guards on the new mechanism, not fixtures.
- No timeout widening: `boundMs` is passed through unchanged; `awaitBatchUntil`
  slices are clamped 1..25 ms, so a fake clock with a far-future/deadline value
  cannot hang.
- Direct path (`WorldQueryService:2106`) keeps `Options.at(t0, cancel)` with no
  partial sink — unchanged.

### Spec delta text

- `api-http/spec.md:265-312` adds three scenarios under "The World Query Handler
  Waits for the Walk's Own Bounded Answer": the hit-walk 200 partial at deadline,
  the partial published through the bound (with the no-progress 503 carve-out),
  and the parked fine read ending at the walk's bound with the batch withdrawn
  and the shell not read as "no target here". Each matches the code paths above.
- `bot-behaviors/spec.md:1159-1177` carries the ladder rule and the
  publish-through-the-bound rule; `tasks.md` §14 ticks 14.1–14.3, leaves 14.4
  open pending this PASS (correct).
- `openspec validate world-query-coarse-to-fine --strict` at `99c49a4`:
  `Change 'world-query-coarse-to-fine' is valid`, rc 0.

## Evidence at `99c49a4` (reviewer's own run)

`GRADLE_OPTS="-Xmx2g" nice -n 19 ./gradlew --max-workers=2 --offline --no-daemon :test`
on the worldquery package + `api.HttpApiServerWorldQueryRouteTest` +
`brain.behavior.WorldQueryCallerTest` + `brain.behavior.WideSearchRadiusTest`,
`--rerun-tasks`, in `/tmp/rev-99c49a4-r13d`:

- **209 tests, 0 failures, 0 errors, 0 skipped**, 15 XMLs, rc 0
  (`BUILD SUCCESSFUL in 3m 51s`).
- `WorldQueryRun13Test` 18 (the 13d tests included), `HttpApiServerWorldQueryRouteTest` 15,
  `WorldQueryCallerTest` 14, `WideSearchRadiusTest` 11, `WorldQueryCostTest` 37.
- The builder's stated 209 matches this tally.

## Non-blocking notes

- **N1 (stale test name).** `WorldQueryRun13Test.a_radius_64_walk_finds_dirt_stalled_on_a_pending_ring_only_through_its_published_partial`
  describes the pre-13d stall, but its body (after the 32-first change) walks the
  32 shell, finds both targets, and never reaches the pending 64 ring and never
  uses a partial. The test still passes and asserts useful things, but its name
  and comment promise a path it no longer exercises. The stall path is covered
  by the two tests that follow it. Rename or trim in a later edit.
- **N2 (stale descriptive text of the old ladder rule).** `proposal.md:44`,
  `design.md:61-65` and `:89`, the bot-behaviors intro `:10-19`, the
  `WideSearchBehavior` comment `:800-803` ("at or above 512 the ladder from 32
  to the supplied radius"), and the earlier scenario wording at
  `bot-behaviors/spec.md:1041` ("no later shell (128, 256) is walked") still
  describe the pre-13d rule. The new requirement and scenarios state the rule;
  these passages should be amended on a later docs pass so a reader does not
  meet both.
- **N3 (pre-existing quirk, not 13d-new).** A mid-scan cut-off can set
  `overall[t]` from a hit found in an earlier group of the cut shell; if that
  makes `allHit` true for every target, `complete` is true while the cut
  shell's record is `built=false, pending=false` and its `nearest` may not be the
  true nearest (the candidate list is sorted by a distance lower bound). Mid-scan
  bound checks predate 13d (`:766`, `:793` at `04737ba`), so this is not
  introduced here; worth a follow-up ticket.
- **N4 (timing observation, no action).** The bound ticker mixes
  `clock.nanoTime()` (for `now >= deadlineNs`) with `System.nanoTime()` for the
  slice length; on the production clock these are the same source, and on a
  test's lagged fake clock the slice is clamped to 1..25 ms, so the loop cannot
  hang. Harmless.

## Recommendation

PASS. Tick task 14.4 and hand `99c49a4` to `minecraft-lead@minecraft` as the
reviewed unit for the run-13d send-back. Do not close on `04737ba` — that rev
failed the run-13c measurement and was rolled back.

Co-Authored-By: Claude Code <noreply@anthropic.com>

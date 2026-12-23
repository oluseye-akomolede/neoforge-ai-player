# Spec review: world-query-coarse-to-fine delta at da4f891 — PASS

Reviewer: minecraft-reviewer. Row `qitem-20261223053613-ec19ed1772fa7dd8`
(re-review of spec delta `da4f891`, parent `c0db467`, re-review of the
CHANGES NEEDED in `REVIEW-spec-c0db467.md`, commit `70544b8`).

Read at `da4f891` (git show of the rev; the rev is the tip of
`minecraft-wt-deepseek`, the worktree that holds the change directory).
Diff `c0db467..da4f891` (`git diff --stat`): openspec-only — `design.md`
170 lines changed (476 -> 528 lines), `spec.md` 85 (357 -> 384 lines),
`tasks.md` 11 (43 -> 44 lines); 173 insertions, 93 deletions in total.
`openspec validate
world-query-coarse-to-fine --strict` -> "Change 'world-query-coarse-to-fine'
is valid", rc 0; `--all --strict` -> 38 passed, 7 failed of 45 (baseline, same
as at c0db467 and 888d987). Both run in
`/home/sigmastrain/minecraft-wt-deepseek/neoforge-ai-player`, the worktree
that holds `da4f891` (the review worktree does not carry the change dir).

## Blockers from c0db467

### B1 — store reads off-thread — FIXED

The delta now states the walk reads a **published, immutable coarse-mask
snapshot** (spec.md:276-286: "an immutable map of built `CoarseCube` masks plus
each key's pending flag, published by the store's `publish()`"), that the walk
MUST NOT call the live `WorldQueryStore.cube(...)` / `pending(...)` (naming
the mutations: `queued`/`dirty`/`rebuildPending` and the live unsynchronised
maps), and that queueing and the pending answer are handed back to the server
thread as requests applied there in the caller's server-thread turn. design.md
:404-416 now documents exactly what the store does today (the
`queue(k, targets)` calls at `WorldQueryStore.java:227/235/254/258`,
`queued.put` + `publish()` at `:281-289`, `e.dirty=false; e.rebuildPending=true`
at `:233-234`, `pending()` reading the live maps `:269-279`, and the
`volatile Snapshot` at `:356-365` holding no masks). Verified against the code
at `da4f891`: those line cites match the store source; the snapshot is the
three-counter `Snapshot` record only. The premise is now true.

### B2 — deferred fine read left to a later tick hook — FIXED

spec.md:287-297: the caller's own server-thread task (the route's
`server.execute` task, or the direct behaviour call on the tick thread) pumps
the deferred fine reads within its wait and "the continuation is never left to
a later tick hook", so a query with a hit still answers inside the bound.
design.md:438-459 says the same (pump and wait in the same server-thread
task). Scenario "A fine read is performed on the server thread, never on the
worker" (spec.md:328-337) matches. The fine-read path is indeed hit by every
candidate cell (CoarseQuery.java:365 fine-checked via `nearestInCellMatched`,
`:427-436` calls `fine.isTarget`), so the caller-task pumping is the right
answer.

The two 503s are now distinguished: spec.md:298-304 puts
`"reason": "cut_off"` and `"reason": "in_progress"` in the 503 body. Checked
today's route: the 503 body comes from `BoundedHandler.reportTimeout`
(`BoundedHandler.java:62-64`): `{"error": ..., "timeout_ms": 400}` — today
there is no reason field, so the delta adds it as a new requirement, and the
design does not claim it exists today.

## Non-blocking items from c0db467 — all addressed

- Accounting identity: spec.md:305-311 and design.md:484-491 now say the
  identity is on the **sums across the window's active events**
  (`drain + build + live + query + other` sums equal the sum of active events'
  elapsed), not a single line's `max_ms`; `walk_ms` is outside the identity.
  Matches `WorldQueryCostTest.java:918` as read at 888d987.
- "One walk at a time per dimension store" replaced by "Each call runs its
  own walk (no serialization is added)" (spec.md:312-316, design.md:472-478).
- `pending(cx, cy, cz, shellRadius)` (design.md:392) matches the 4-arg method
  at `WorldQueryStore.java:269`.
- design.md:507-512 no longer says "same as today's snapshot-based index
  route"; it says the build completing mid-walk is seen on the next publish.

## Things checked beyond the two blockers (not blockers)

- spec.md:271-274 (callers keep the synchronous bounded API) is kept by the
  caller-task pump; the direct path's 50 ms bound (spec.md:273-274) and the
  route's 400 ms cap match `WorldQueryService.DIRECT_BOUND_MS = 50` and
  `ROUTE_BOUND_MS = 400` (`WorldQueryService.java:1185, 1193`) and
  `WORLD_QUERY_CAP_MS = 400` (`HttpApiServer.java:130`).
- The scenario "A query's walk does not run on the server tick thread"
  (spec.md:318-326) and "Cut-off and in-progress answers are unchanged and
  distinguishable" (spec.md:339-347) agree with the bullets above them.
- tasks.md 5.1-5.6 (lines 39-44) follow the revised requirements (5.2 the
  published snapshot, 5.4 the caller-task pump and the 503 reason, 5.5 the
  sums identity, 5.6 the mutants including the walk calling the live store).
- The design's new line cites for the route and direct path
  (`HttpApiServer.java:2422-2440`, `MineBehavior.java:348`) resolve at
  `da4f891` to the `server.execute` lambda and the behaviour query call.
- The old "published snapshot" wording is gone from §11; the only remaining
  "published snapshot" in the change dir is spec.md:360-363, the pre-existing
  `GET /api/world_query/index` requirement ("a published snapshot of the store
  counters (cubes, pending, bytes)"), which is accurate for the volatile
  `Snapshot` record and untouched by this delta.

## Verdict

**PASS** for the delta at `da4f891`. Both blockers from `70544b8` are fixed in
the spec and design and match the code the code review of `888d987` read; the
non-blocking notes are addressed; the change validates strictly.

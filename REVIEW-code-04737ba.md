# Review: run-13c B2 fix — a shell cut off mid-scan is listed pending at `04737ba`

**Verdict: PASS** — B2 is fixed; no blockers.

- Reviewed rev: `04737ba` ("fix(worldquery): a shell cut off mid-scan is listed pending in
  the partial answer (run 13c B2)") (`04737baf1ba449de135dfbcad154aaf7db9e8d04`), on top of
  `784b0ac`.
- Base: `784b0ac` (run-13c B1 fix, `REVIEW-code-784b0ac.md`, commits `772cd1e`, `31245ca`;
  CHANGES NEEDED on B2).
- Range `784b0ac..04737ba`: 1 commit, 3 files, +53/−3 (`CoarseQuery.java` +14/−3,
  `WorldQueryCostTest.java` +40, `tasks.md` +1/−1). No spec text changed.
- Row: `qitem-20261229143244-afbe5458fcda8ef6`.

## What is fixed (B2)

At `784b0ac` a shell the walk cut off **mid-scan** (after its ring loaded, inside the
candidate-build or fine loop, `CoarseQuery.java:845-847`) kept a record with
`built=false, pending=false` and possibly a non-null `nearest`; `withPendingHoles` kept an
existing record as it was, so a `partial:true` 200 listed that shell `pending:false`.

At `04737ba`, `withPendingHoles` (`CoarseQuery.java:923-946`, now `:932-941`) rebuilds each
ladder shell as one of three cases:

- `found != null && found.built() && !found.pending()` → the built record is kept as is
  (`:933-934`).
- `found != null` (an unbuilt or pending record — a mid-scan cut at `:846`, or a mid-ring
  cut at `:738`) → replaced by a pending record
  `new ShellHit(radius, null, 0, found.unloaded(), found.unloadedMixed(), 0, 0, false, true,
  found.neverGenerated(), found.unreadable())` (`:935-941`): `nearest:null`, `hits:0`,
  `bytes:0`, `ms:0`, `built:false, pending:true`, keeping the unloaded / never-generated /
  unreadable counts.
- `found == null` (absent from the list, not reached) → pending all-zero record as before
  (`:942`).

Both places that produce a shell list for an incomplete answer route through
`withPendingHoles`: the walk's Outcome when `holes = !complete` (`CoarseQuery.java:897`) and
the snapshot / `partialSnapshot` when `!complete` (`CoarseQuery.java:992`). A `complete`
answer is taken only when `listHasUnfinished` is false (`:984-990`, `:885-889`), so no
unfinished record survives into a complete answer un-converted. Strict JSON
(`WorldQueryJson.java:74-84`): a pending shell serialises `nearest:null, hits:0, bytes:0,
ms:0, built:false, pending:true`; the non-pending branch writes `built` from the record
(`:105-107`).

The new test `WorldQueryCostTest.a_shell_cut_off_mid_scan_is_listed_pending_with_no_hit_in_the_partial_answer`
(`WorldQueryCostTest.java:588-625`) cuts the walk in the candidate-build call (call 26,
bound 50 ms, ticker jumps to 60 ms) after the 16-shell ring loaded, with an oak candidate
at (14,70,0): asserts `cutOff`, `partial`, the 6 shell records all `built=false,
pending=true, nearest=null`, target `built=false, nearest=null`, JSON `"partial":true` and no
`"pending":false`. Without the `withPendingHoles` conversion the r=16 record is
`built=false, pending=false` and `assertTrue(h.pending())` fails — a real guard, not a
fixture.

## Verified sound at `04737ba`

- B2 fix as above (`CoarseQuery.java:932-941`); `tasks.md:128` (task 13.3b) names the new
  test and its mutant.
- `withPendingHoles` now matches its javadoc (`:917-922`: "A shell is unfinished when it is
  absent from the list, not built, or pending").
- `listHasUnfinished` (`:910-915`), the completeness rule (`:884-891`, `:975-990`), and the
  `Answer` partial/cutOff flags (`:900-906`, `:996-997`) are unchanged from `784b0ac` and
  still correct for the run-13c rule.
- `openspec validate world-query-coarse-to-fine --strict` at `04737ba`: valid, rc 0.
- No remaining stale comment in the main code about the old mid-scan shape: the only two
  `built=false` comments (`CoarseQuery.java:936`, `WorldQueryJson.java:105`) describe the
  current behaviour.

## Evidence at `04737ba` (my own run)

- `openspec validate world-query-coarse-to-fine --strict` in a detached worktree at
  `04737ba`: `Change 'world-query-coarse-to-fine' is valid`, rc 0.
- Full suite in that worktree, `--rerun-tasks`, same class set as the earlier reviews
  (`worldquery.*`, `HttpApiServerWorldQueryRouteTest`, `WorldQueryCallerTest`):
  `BUILD SUCCESSFUL`, rc 0, 14 XMLs, **192 tests, 0 failures, 0 errors, 0 skipped**
  (`WorldQueryCostTest` 28, `WorldQueryRun13Test` 12).
- I did not re-run the builder's mutant; the test logic above is the evidence that it would
  redden without the fix.

## Non-blocking notes

- The `WorldQueryJson.java:105` comment ("a shell the walk cut off mid-scan was recorded
  built=false (pending=false): serialize its real flag") still describes the pre-fix record
  shape; after this fix an incomplete answer converts that record to pending before the
  JSON sees it. Harmless; a one-line wording update if touched.
- The `built` flag for a shell that is built and not pending is the walk's own; a complete
  answer keeps the raw records unchanged (expected).
- Task 13.4's "Pending: reviewer PASS on the spec delta + code together, reviewed sha to
  the lead" is now satisfied for `04737ba`; the builder can tick it and hand `04737ba` to the
  lead.

## Recommendation

PASS at `04737ba`. Hand the reviewed sha to `minecraft-lead@minecraft` with the run-13c
spec delta + code as one reviewed unit (the code tip is `04737ba`; the spec delta PASS was
recorded at `c5f8dea` with the B1/B2 code fixes on top).

# Review: run-13c B1 fix — cut-off Outcome `partial:true` at `784b0ac`

**Verdict: CHANGES NEEDED** — B1 is fixed; one blocker (B2) on a shell cut off mid-scan.

- Reviewed rev: `784b0ac` ("Run 13c reviewer B1: a cut-off walk Outcome is partial:true too")
  (`784b0acef2b1353ee0b425fd8e3692b634302091`), on top of `c5f8dea`.
- Base: `c5f8dea` (run-13c spec delta + code, `REVIEW-code-c5f8dea.md`, commit `6c6df31`;
  CHANGES NEEDED on B1).
- Range `c5f8dea..784b0ac`: 1 commit, 4 files, +54/−13 (`CoarseQuery.java` +16/−8,
  `WorldQueryCostTest.java` +3/−2, `WorldQueryRun13Test.java` +34, `tasks.md` +2/−2).
- Row: `qitem-20261229140926-f1332776642941a9`.

## What is fixed (B1)

At `c5f8dea` a cut-off walk Outcome was answered 200 without `"partial": true` and with
its unsearched shells absent (`holes = !complete && !cutOff`, `partial = !complete &&
!cutOff`). At `784b0ac`:

- `CoarseQuery.java:894` `boolean holes = !complete;` and `:905-906` `partial: (complete &&
  !cutOff) ? (anyPending && !allHit) : true` — an incomplete Outcome is `partial:true`
  whatever its source; the 6-arg `Answer` ctor class comment updated.
- `CoarseQuery.java:897` `holes ? withPendingHoles(shellList[t], shells) : shellList[t]` now
  runs for a cut-off Outcome too; shells with no record become
  `ShellHit(radius, null, 0, 0, 0, 0, 0, false, true, 0, 0)` (`CoarseQuery.java:933`), i.e.
  `built:false, pending:true, nearest:null`.
- `WorldQueryRun13Test.java:533` T11 (`a_cut_off_walk_outcome_is_marked_partial_and_lists_the_
  unsearched_ladder_shells_pending`): a bound spent at start; asserts `partial`, `built:false`,
  the 4 shells of the ladder all `pending:true, nearest:null`, JSON `"partial":true` and
  `"pending":true`.
- `WorldQueryCostTest.java:581-584` adapted: `cut.cutOff()` and `built=false, nearest=null`
  on the cut-off answer.

## Blocker B2 — a shell cut off **mid-scan** is listed `built:false, pending:false` and may carry a `nearest`

The run-13c rule the delta adds (`api-http/spec.md:154-172`, chosen from the lead's 12:33Z
decision at `tasks.md:124`): any 200 that is not complete SHALL carry `"partial": true` and
SHALL list **every shell it did not finish** (every shell of the ladder inside the radius
without a built shell record) as a `"pending": true` (`"built": false`, `nearest: null`)
entry "whether the answer came from the walk's own bound (the walk ended at its 400 ms bound
or was cut off) or from the handler's deadline". The scenario (`api-http/spec.md:239-252`,
"or is cut off mid-shell by it") says: every shell of the ladder inside the radius **the
walk did not finish** is listed `"built": false, "pending": true, "nearest": null`. Task 13.3
(`tasks.md:128`) at `784b0ac` says "lists every ladder shell without a built record as
pending (`built:false, pending:true, nearest:null`)".

A walk cut off after the ring was loaded, inside the candidate-build / fine-scan phase of a
shell, is recorded at `CoarseQuery.java:845-847`:

```java
shellList[t].add(new ShellHit(s, hit, shellHits[t], unloaded, unloadedMixed,
        shellBytes, (int) shellMs, !cutOff, false, neverGenerated, unreadableCubes));
```

- `built = !cutOff = false`, `pending = false`, and `hit = shellNearest[t]` — which is
  non-null when an earlier candidate of this shell already matched before the bound hit.
- `withPendingHoles` (`CoarseQuery.java:923-937`) keeps that record as it finds it
  (`if (found != null) out.add(found);` at `:932`): the record exists, so no pending entry
  is produced for that shell. The only mid-scan status is the mid-*ring* cut at
  `CoarseQuery.java:732-739`, which does set `pending:true`; the mid-scan break at `:768`
  (`if (cutOff) break;` before the fine loop) and `:838`/`:854` fall through to `:845`.
- `listHasUnfinished` (`CoarseQuery.java:910-915`) counts that record as unfinished
  (`!built`), so the answer is `partial:true` (`:905`) and `TargetResult.built=false`, but
  the shell list is `built:false, pending:false, nearest:<value or null>`.
- JSON: `WorldQueryJson.java:74` serialises the pending form only `if (sh.pending())`;
  the non-pending branch writes the record's `nearest` (possibly non-null), `hits`, `bytes`,
  `ms`, `built:false` and no `"pending": true` (the `built` flag is the real one as of
  `c5f8dea`).

So a 200 from such a walk lists a shell the walk did not finish with `pending:false` and a
`nearest` that is not `null` — against `:157-172`, the scenario `:246-249`, and the task 13.3
wording. T11 does not see it: it spends the bound at start (`spentAtStart`), so every shell
comes from `withPendingHoles` as `pending:true`; the existing cut-mid-scan test
(`WorldQueryCostTest.java:556` `a_bound_spent_after_the_ring_stops_before_any_block_read`)
asserts `cutOff()`, `built=false` and `nearest == null` on the *target*, not the shell's
`pending`, so the suite stays green.

**Evidence at `784b0ac` (my probe):** a `CoarseQuery.run` with the ticker bound set to expire
at the candidate-build call of the second shell, `shells` = 16..512 ladder, origin 0,0,
radius 64: the answer is `partial=true`, `cutOff=true`, and its shell list is

```
r=16  built=false pending=false nearest=null
r=32..512 built=false pending=true nearest=null
```

That is the run-13c rule unmet for r=16.

**Fix:** in `withPendingHoles` (or at record creation at `:845-847`), a record with
`!built()` becomes the pending entry: `new ShellHit(radius, null, 0, unloaded, unloadedMixed,
0, 0, false, true, neverGenerated, unreadableCubes)` — keep the unloaded/neverGenerated
counts, drop `hit`/`hits`, set `pending=true`. The mid-ring comment at `:733-735` ("reported
cut off, not partial") should be updated to say a cut-off shell is listed pending in an
incomplete Outcome. Add a test that cuts a walk mid-scan after the ring load (candidate
build or fine batch) and asserts the cut shell is `built:false, pending:true, nearest:null`
and the JSON carries `"pending":true` and no shell `nearest` other than null.

## Verified sound at `784b0ac`

- B1 fix as listed above (`:894`, `:897`, `:905-906`; T11; `WorldQueryCostTest` adaptation).
- `withPendingHoles` order: rebuilds the ladder order and fills every absent shell with the
  pending record (`CoarseQuery.java:923-937`).
- `partialSnapshot`/`snapshot` builder (`CoarseQuery.java:959-990`): unchanged in this range;
  `complete` from records, `!complete` → partial and holes.
- `tasks.md:128` task 13.3 wording now matches the api-http rule ("without a built record").
- `openspec validate world-query-coarse-to-fine --strict` at `784b0ac`: valid, rc 0.

## Evidence at `784b0ac` (my own runs)

- `openspec validate world-query-coarse-to-fine --strict` in a detached worktree at
  `784b0ac`: `Change 'world-query-coarse-to-fine' is valid`, rc 0.
- Probe test (`WorldQueryRun13Test`-style direct `CoarseQuery.run` with the ticker bound
  spent in the candidate build): output as quoted in B2 (`partial=true`, r=16
  `built=false pending=false`, r=32..512 pending). Probe file removed again.
- Full suite (worldquery + `HttpApiServerWorldQueryRouteTest` + `WorldQueryCallerTest`,
  `--rerun-tasks`) at `784b0ac`: the run ended `BUILD FAILED` rc=1 at the XML write step
  ("Could not write XML test results for ... to file ..." for 6 classes:
  `HttpApiServerWorldQueryRouteTest`, `WorldQueryCostTest`, `WorldQueryGhostLoadTest`,
  `WorldQueryOffThreadTest`, `WorldQueryRun11Test`, `WorldQueryRun12Test`); those six XMLs
  are 0 bytes. The binary results (`build/test-results/test/binary/results.bin`) hold 191
  distinct test names, 14 classes, and no failure records; the other eight XMLs read:
  `WorldQueryRun13Test` 12/12, `WorldQueryCoreTest` 37/37, `WorldQueryRun8Test` 12/12,
  `WorldQueryRun9Test` 10/10, `WorldQueryRun6Test` 5/5, `WorldQueryRun7Test` 5/5,
  `WorldQueryCallerTest` 14/14, `WorldQueryIndexConcurrencyTest` 3/3 — all 0 failures, 0
  errors, 0 skipped. I reran those six classes alone (`--rerun-tasks`): `BUILD SUCCESSFUL`
  rc=0 in 2m 40s, and their XMLs read `HttpApiServerWorldQueryRouteTest` 15/15,
  `WorldQueryCostTest` 27/27, `WorldQueryGhostLoadTest` 25/25, `WorldQueryOffThreadTest`
  6/6, `WorldQueryRun11Test` 13/13, `WorldQueryRun12Test` 7/7 — all 0 failures, 0 errors,
  0 skipped. Together: 191 tests in 14 classes, 0 failures. The first run's XML write
  failure was an artefact of the first `:test` invocation (cause not established), not a
  test result; no test failed in either run.
- I did not re-run the builder's mutants or the red-at-base check; the B2 probe is my own
  evidence that the cut-mid-scan shape exists at `784b0ac`.

## Non-blocking notes

- N1: `withPendingHoles` javadoc (`CoarseQuery.java:920-921`) says "A shell is unfinished
  when it is absent from the list, not built, or pending" — the implementation only appends
  absent shells; the "not built or pending" part is exactly the B2 gap; fix the code and the
  javadoc together.
- N2: the cut-off record at `:845-847` keeps a partial `hit`/`shellHits` for the cut shell;
  after the B2 fix those never reach the JSON.
- N3: the `WorldQueryCostTest` cut-mid-scan test could assert the shell record's `pending`
  after the fix, so the shape is pinned there too.

## Recommendation

Send B2 back: make a mid-scan cut shell a pending record in incomplete Outcomes
(`built:false, pending:true, nearest:null`), update the `:733-735` comment, and add the
mid-scan cut test. Everything else at `784b0ac` (the B1 fix, T11, task 13.3 wording) stands.

# Code re-review: world-query coarse-to-fine at 94396a8

**Verdict: PASS** — both blockers of review `164ba8c` (REVIEW-code-4cdc8e9.md) are closed.

Rev reviewed: `94396a8` (minecraft-wt-deepseek), diff `4cdc8e9..94396a8` = 4 files, +650/-145:
`WideSearchBehavior.java`, `MineBehavior.java`, `WorldQueryCallerTest.java` (new),
`WorldQueryCoreTest.java` (visibility only). No openspec change since `4cdc8e9`;
`openspec validate world-query-coarse-to-fine --strict` valid (rc 0).

## Blocker 1 closed — one query per search, not one per shell

`WideSearchBehavior.shellQueryFor(si)` issues the query once, on the first shell, at
`shellRadii[0]`, and stores the answer (`queryAnswer` / `queryTargets`); later shells call
`decideShell(answer, ...)` on that one answer and never call `issueQuery` again. `issueQuery`
sets `queryIssued = true` on the first call whatever the outcome, so a failed/timed-out first
attempt is not retried on later shells (the guard `if (queryIssued) return FALLBACK` at
`:509`). State is cleared at the top of `start()` (`:146-149`).

`decideShell` per shell `si`: reads `shellRecord(r, shellRadii[si])`; pending/unbuilt/missing
record → FALLBACK (cell scan); a hit must confirm against the live block id or → FALLBACK;
no hit → counts are THAT shell's own ring: `ringCubes(radius, prev)`, `loaded = ring -
unloaded + mixed`; `unloaded == 0` → NONE_CLEAN else NONE_UNLOADED. `logShellNone(si, q)`
logs under the shell index that answered, with that shell's radius and counts.

Change in `MineBehavior`: the decision extracted to `decideQuery` (same semantics: nearest
hit over the id + deepslate variant, live-id re-check, complete only when every shell is
built and loaded); `queryTargetsFor` extracted. The query call is once per extent radius as
before.

## Blocker 2 closed — caller tests exist and are real

`WorldQueryCallerTest` (11 tests), over real `CoarseQuery.Answer` objects produced by
`CoarseQuery.run` on the `WorldQueryCoreTest` fake world:

- `wide_search_radius_16_start_finds_a_target_at_47_in_the_64_shell` — decides shells 16, 32,
  64 from one answer: NONE_CLEAN, NONE_CLEAN, HIT with `hitShell` 64.
- `wide_search_issues_the_query_once_across_a_no_hit_multi_shell_search` — 6-shell no-hit
  ladder issues exactly 1 query (`fetches[0] == 1`, `queryIssueCount == 1`).
- `wide_search_never_reissues_the_query_after_a_failed_first_attempt` — first fetch returns
  null; 4 shells all FALLBACK and `fetches[0] == 1`.
- `wide_search_none_counts_are_the_shells_own_ring_not_the_whole_extent` — shell 64 clean,
  shell 512 unloaded, counts = `ShellGeometry.ringCubes(64, 0)`.
- `wide_search_pending_shell_falls_back_to_the_cell_scan` — unbuilt store → FALLBACK.
- `mine_query_returns_the_nearest_hit_and_marks_it_not_complete`,
  `mine_query_on_a_fully_loaded_empty_extent_is_complete_and_skips_the_scan`,
  `mine_query_rejects_a_stale_hit_whose_live_id_is_not_the_searched_block`,
  `mine_query_with_unloaded_cubes_is_not_complete`,
  `mine_targets_are_the_id_plus_the_deepslate_variant_for_ore_and_empty_for_log_family`.
- `wide_search_query_and_budgeted_scan_agree_on_the_nearest_hit` — the query nearest equals
  the real budgeted `BlockScanCursor` first hit (distance equal) on the fixture.

## Tests run at the rev (detached worktree /tmp/rev-94396a8)

`GRADLE_OPTS=-Xmx2g ./gradlew --offline -q :test --tests '*WorldQueryCallerTest'
--tests '*WorldQueryCoreTest' --max-workers=2`: WorldQueryCallerTest **11/11**,
WorldQueryCoreTest **35/35**, rc 0. JUnit tallies read from the XML.

## My own mutants (source restored and md5-checked after each)

- **M1** remove the `if (queryIssued) return FALLBACK;` guard → **1 failure**
  (`wide_search_never_reissues_the_query_after_a_failed_first_attempt`: issued 4, expected 1).
- **M2** clear `queryAnswer`/`queryIssued` at the top of `shellQueryFor` so every shell
  re-issues → **2 failures**:
  `wide_search_issues_the_query_once_across_a_no_hit_multi_shell_search` (issued 6,
  expected 1) and the failed-first-attempt test (issued 4, expected 1).

Both original blockers are now pinned by a test that reddens when the guard is removed.

## Non-blocking notes

- The caller tests drive the real decision functions via reflection seams
  (`shellQueryFor`, `queryFetcher`, `queryTargetSupplier`); the real
  `WorldQueryService.get().query(ServerLevel, ...)` call inside `issueQuery` stays
  unexercised by unit tests (needs a Minecraft level).
- `decideShell` takes `unloaded`/`mixed` from `targets[0]`'s shell record; the other
  targets' records are checked for presence and builtness only. Same unloaded state per
  shell in practice (the store is shared), so no effect today.
- `wide_search_pending_shell_falls_back_to_the_cell_scan` is the only pending case; no test
  covers pending `built` vs pending `pending` distinction beyond that.

## Checks

| item | result |
|---|---|
| diff `4cdc8e9..94396a8` | 4 files, +650/-145 (java only) |
| openspec validate world-query-coarse-to-fine --strict | valid rc 0 |
| `:test` WorldQueryCallerTest | 11/11, 0 failures |
| `:test` WorldQueryCoreTest | 35/35, 0 failures |
| mutant M1 (queryIssued guard removed) | killed (1 fail: expected 1, was 4) |
| mutant M2 (re-issue every shell) | killed (2 fails: issued 6; issued 4) |
| tree after mutants | restored, md5 equal, `git status --porcelain` empty |

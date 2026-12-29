# Review: run-13c spec delta + code at `c5f8dea` — CHANGES NEEDED

**Verdict:** CHANGES NEEDED (one blocker, B1)

- **Reviewed rev:** `c5f8dea0ca46c6bcfb49691b160a76fa10102057` (branch `minecraft-wt-deepseek`).
- **Files:** `openspec/changes/world-query-coarse-to-fine/specs/api-http/spec.md`, `specs/bot-behaviors/spec.md`, `tasks.md`; `CoarseQuery.java`, `QueryEngine.java`, `SavedSections.java`, `WorldQueryJson.java`; tests `WorldQueryRun13Test.java`, `HttpApiServerWorldQueryRouteTest.java`.
- **Base:** `3a80dc9` (run-13 spec amendment + 12.5 PASS, `REVIEW-code-8c819a4.md`, review commit `8145bcc`). Delta `3a80dc9..c5f8dea`: 4 commits (`81d00ea`, `e08534a`, `b1a0994`, `c5f8dea`), 9 files, +544/−62.
- **Row:** `qitem-20261229134425-723173fe83f26485`.

## Blocker

### B1 — A cut-off walk Outcome answers 200 without `"partial": true` and without pending shells, contradicting the run-13c requirement

The spec the run-13c delta adds (`api-http/spec.md:154-172`, "A 200 is complete or marked partial (run 13c)") says:

> Any 200 answer that is not complete SHALL carry the top-level `"partial": true` member and SHALL list every shell it did not finish (every shell of the ladder inside the radius without a built shell record) as a `"pending": true` (`"built": false`, `nearest: null`) entry, with the target's `"built": false` — **whether the answer came from the walk's own bound (the walk ended at its 400 ms bound or was cut off)** or from the handler's deadline.

And the scenario `api-http/spec.md:239-252` ("A walk's own bounded answer with pending shells carries the partial marker (run 13c)"): GIVEN a route walk that ends at its own 400 ms bound **or is cut off mid-shell by it** with a shell inside the radius not built and a target whose `nearest` is `null` → THEN `"partial": true`, target `"built": false`, every unfinished ladder shell listed `"built": false, "pending": true, "nearest": null`.

`bot-behaviors/spec.md:1114-1122` says the same: "the walk's own bounded Outcome (bound reached, pending shell, **or cut off**) as well as the handler-deadline snapshot — SHALL carry `"partial": true` and list every shell it did not finish as pending". The lead's 12:33Z decision recorded in `tasks.md:124` is the same: "(2) any 200 that is not complete carries `partial:true` plus the unsearched/pending shells (walk bound, **cut-off** or handler deadline)".

The code excludes cut-off:

- `CoarseQuery.java:880` — `boolean allBuilt = !cutOff && !anyPending && !ladderPending;`
- `CoarseQuery.java:888` — `boolean holes = !complete && !cutOff;` (unsearched ladder shells are *not* added as pending for a cut-off)
- `CoarseQuery.java:899-900` — `return new Answer(results, plain, totalMs, clamped, ..., cutOff, !complete && !cutOff);` → **`partial = false` for every cut-off Outcome**.
- The comment at `:885-887` states the intent directly: "A cut-off Outcome keeps the pre-13c shape (its own walked shells, cutOff=true)"; `:594-598` says "a cut-off Outcome is not marked partial".

A route walk that reaches its own 400 ms bound mid-walk (`cutOff = true` set at `CoarseQuery.java:608, 648, 763, 790`) is non-complete with unbuilt shells; `HttpApiServer.java:2479` writes that Outcome with `writeWorldQueryAnswer(exchange, answer)`; `WorldQueryJson.java:44` adds `"partial": true` only when `ans.partial()`, which is false — so the 200 body is `nearest: null`, `built: false`, no `"partial": true`, and the unsearched ladder shells missing rather than listed pending. A caller (and any client following the spec's rule) reads that as a completed absent answer, which is exactly what decision 2 was meant to prevent.

The builder's commit message (`c5f8dea`) and `tasks.md:128` (task 13.3) record the narrower rule ("any incomplete non-cut-off answer"); the same task's own 12:33Z decision line (`tasks.md:124`) and the spec delta the builder wrote (`api-http:163`, `bot-behaviors:1117`) include cut-off. The spec is the source of truth: the code (and task 13.3's wording) must be brought to it.

**Fix:** in `CoarseQuery`'s Outcome assembly, treat `cutOff` like any other incomplete answer: `partial = !complete` and list the unsearched ladder shells pending (`holes = !complete`), keeping `cutOff = true` as the walk's own signal (the api-http "cut off by its own bound" shape stays "the shells scanned before the bound, the rest pending"). Fix the task 13.3 sentence to match the spec. Add a failing-first test: a walk cut off at its bound mid-ladder (or `CoarseQuery.run` with a spent bound and a radius whose ladder is not built) serialises `"partial": true`, target `built: false`, and each unbuilt ladder shell pending. No existing test covers a cut-off Outcome's serialisation: the only `cutOff()` assertions are negative (`WorldQueryRun13Test.java:174`, `HttpApiServerWorldQueryRouteTest.java:389`), and the route's partial tests (`:442`, `:538`) drive non-cut-off expiry/publish paths.

## Verified sound at `c5f8dea`

- `openspec validate world-query-coarse-to-fine --strict` → valid (rc 0).
- Target-agnostic saved-column parse (`SavedSections.java`, commit `e08534a`): every non-air palette entry becomes a label (`slot k+1`), codes are palette index + 1, `isAir` covers air/cave_air/void_air; the single-entry palette branch fills slot 1; a column parsed for one target set now resolves later targets' names through the cube's `targetIndex` lookup. The failing-first test `WorldQueryRun13Test.a_saved_column_parsed_for_one_target_set_still_answers_other_targets` (T8, `:375`) is the guard. The `targets` parameter is kept for the `GhostSource.SavedParser` seam and unused.
- All-hit publish: the walk publishes the outcome after the all-hit shell (`CoarseQuery` publish on `allHit` before the loop breaks) so a walk that found hits never ends 503 at the handler deadline; `WorldQueryRun13Test` T10 (`the_all_hit_shell_publishes_a_complete_answer_so_the_walk_never_ends_503`) and route test `a_completed_shell_publishes_and_answers_200_partial_never_503` (`HttpApiServerWorldQueryRouteTest.java:538`) cover it.
- `WorldQueryJson.java:105-107` writes each shell's real `built` flag (`built:false` for a shell the walk cut off mid-scan); previously hard-coded `true`.
- The non-cut-off completeness path (`partialSnapshot`/`snapshot`, `CoarseQuery.java:942-983`) is consistent with the spec: complete when every target hit or every ladder shell built non-pending; else `partial=true`, target `built:false`, unsearched shells pending. T9 (`:431`) and `a_complete_bounded_walk_without_hits_carries_no_partial_marker` (`:468`) pin it.
- `partialSnapshot` keeps `cutOff=false` and `Any`/`withPendingHoles` mirrors the Outcome; callers `MineBehavior.decideQuery` (`:432`) and `WideSearchBehavior.decideShell` treat `partial` as "not found yet"; `WorldQueryService` direct path discards partial/cutOff answers (`:1829`, `:1929`, `:2108`).
- `openspec` paths were the first commits (`b1a0994` before `c5f8dea`); no spec edits rode in the code commit.

## Evidence at `c5f8dea`

- Own run in detached worktree `/tmp/rev-c5f8dea-r13c` (seeded `.gradle` from the review worktree for offline MC metadata): `worldquery.*` + `HttpApiServerWorldQueryRouteTest` + `WorldQueryCallerTest`, `--rerun-tasks`: **190 tests, 0 failures, 0 errors, 0 skipped, 14 XMLs, rc 0** (WorldQueryRun13Test 11, route 15, caller 14, plus the worldquery suite classes). The builder reported 213 over a wider behaviour set; both green.
- Not re-run: the builder's mutant runs.

## Non-blocking notes

- N1: the task text `tasks.md:128` (13.3) says "any incomplete non-cut-off answer ... a cut-off Outcome keeps cutOff=true" — it disagrees with `tasks.md:124` and with the spec's "or was cut off". Fix the wording with B1 so the tasks file cannot steer a later fix back to the narrower rule.
- N2: `CoarseQuery.java:594-598` and `:885-887` comments ("a cut-off Outcome is not marked partial") document the narrow rule; update with the code.
- N3: `Answer`'s 6-arg back-compat constructor (`CoarseQuery.java:77-78`) defaults `partial` to false; with `cutOff=true` callers through that constructor would again get an unmarked cut-off answer. Check remaining callers when `partial = !complete` is introduced.
- N4: the O(N) `listHasUnfinished` inside the `allBuilt` loop per target is fine at ladder sizes (≤ 5 shells).

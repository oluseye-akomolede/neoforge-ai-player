# Review: world_query run 8 code round 7 — `6558e09`

**Verdict: PASS** (0 blockers)

- Rev: `6558e09` (branch `minecraft-wt-deepseek`, pushed)
- Range `85cbda7..6558e09`: 1 commit, 2 files, +88/−12 — `WorldQueryStore.java` (33 lines changed), `WorldQueryRun8Test.java` (+67). Code + tests only; no spec change (delta remains `c0aeae9`, round 5).
- Reviewed at a detached worktree at the rev (`/tmp/rev-6558e09-mine`).
- Validation at the rev: `openspec validate world-query-coarse-to-fine --strict` — valid (rc 0); `--all --strict` — 38 passed / 7 failed of 45 (baseline).

## What closes from `REVIEW-code-85cbda7.md`

**B1 (freshly settled column dropped while a settled pass resumes) — fixed.**
- `requeueSettledSliced` (`WorldQueryStore.java:755-813`) now merges: when `drainCursor.settled != null` and the incoming `settled` array is non-empty, it appends it to the cursor (`:764-774`), `Arrays.copyOf(drainCursor.settled, have + settled.length)` + `System.arraycopy` (`:770-773`).
- The append is safe against the pass position: `settledCol` / `settledCy` count *columns* and vertical cubes, and the new columns are appended at the tail, so the resumed indices stay valid.
- The loop bound is re-read every iteration: `while (drainCursor.settledCol < drainCursor.settled.length / 2)` (`:779`), and the complete test re-reads the (possibly grown) array (`:811`). A merge mid-slice therefore extends the pass rather than ending it early.
- The destructive `drainSettled()` poll (`GhostSource.java:292-302`) is now matched by an append, so each column arrives once and is processed once (the merge appends only the drained entries; nothing re-enters the cursor for a column already in it).
- The test `a_column_settling_while_a_settled_pass_resumes_is_not_dropped` (`WorldQueryRun8Test.java:678-742`) reproduces the review's probe: A `(0,0)` starts a pass that stops on a 1 ns budget (`:703`), B `(4,0)` arrives on a later call while the pass resumes (`:712-713`); asserts 1 + 5 + 6 = 12 holding cubes touched (`:717`) and queued (`:718`) and the pass completes (`:714`). A second store repeats the probe with an unbounded second call (`:737-741`): first slice 1 (`:737`), `second == 11` (`:740`), queue depth 12 (`:741`), `drainInProgress()` false (`:739`).

## Non-blocking (no action required)

- The comment in `requeueSettledSliced` (`:758-763`) says the merge is the "queue of settled columns awaiting their holding cube's re-queue"; the pass position (`settledCol/Cy`) is per column so the wording is fine, no change needed.
- `drainInProgress()` returns true for a landed pass too (`:942-947`); unchanged from `85cbda7`, still a single boolean for both.
- No test drives the tick-level path (`WorldQueryService.tickUnguarded` → `colStore.drainSettled()` → `requeueSettledSliced`) with a fresh settle arriving mid-pass; the store-level test covers the merge, the service call is the same line as before (`WorldQueryService.java:1213-1214`). Covered by the model; recorded as a coverage gap only.

## Verified sound at the rev

- `tickUnguarded` calls `colStore.tickRetry(tickClockNow())` (`WorldQueryService.java:1211`), then `requeueUnknownSliced` (`:1212`), then `requeueSettledSliced(colStore.drainSettled(), DRAIN_MS_PER_TICK budget)` (`:1213-1214`) — one drain per tick, every tick, so the dropped-array case is live and now merged.
- `tickBuildNanos` unchanged in this commit (the earlier `WorldQueryCoreTest.tick_budget_stops_when_spent_and_resumes_next_tick` flake seen on a partial earlier run was pre-existing and passed on re-run in the package run below; no change touched it in `6558e09`).
- Compile: `:compileJava :compileTestJava` — rc 0.

## Tests run

Fresh run at the rev, `--rerun-tasks --offline`, in the detached worktree `/tmp/rev-6558e09-mine`:

```
GRADLE_OPTS="-Xmx2g" nice -n 19 ./gradlew --max-workers=2 --offline --rerun-tasks :test --tests 'com.sigmastrain.aiplayermod.worldquery.*'
BUILD SUCCESSFUL in 5m 16s; rc=0
WorldQueryCoreTest 37, WorldQueryCostTest 27, WorldQueryGhostLoadTest 25, WorldQueryIndexConcurrencyTest 3,
WorldQueryOffThreadTest 6, WorldQueryRun6Test 5, WorldQueryRun7Test 5, WorldQueryRun8Test 12
total 120, skipped 0, failures 0, errors 0
a_column_settling_while_a_settled_pass_resumes_is_not_dropped: ran, passed (WorldQueryRun8Test.xml)
```

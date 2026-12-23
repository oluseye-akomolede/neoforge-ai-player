# Review: world_query run 8 code round 6 — `85cbda7`

**Verdict: CHANGES NEEDED** (1 blocker)

- Rev: `85cbda7` (branch `minecraft-wt-deepseek`, pushed)
- Range `195b0ff..85cbda7`: 4 files, +194/−26 — `GhostSource.java` (24 lines changed), `WorldQueryStore.java` (63), `WorldQueryRun8Test.java` (+128), `WorldQueryCoreTest.java` (5). Code + tests only; no spec change (delta remains `c0aeae9`, round 5).
- Reviewed at a detached worktree at the rev (`/tmp/rev-85cbda7-mine`).
- Validation at the rev: `openspec validate world-query-coarse-to-fine --strict` — valid (rc 0); `--all --strict` — 38 passed / 7 failed of 45 (baseline).

## What closes from `REVIEW-code-195b0ff.md`

**B1 (cap-settle race) — fixed.**
- `retryErrored` (`GhostSource.java:266-281`) no longer settles: it `continue`s when `col.requested.get()` (a read is in flight) or `col.attempts.get() >= MAX_COLUMN_READ_ATTEMPTS` (`:270-271`).
- The single settle point is `land()`'s failure path (`GhostSource.java:329-339`): `requested` set false (`:329`), and at the cap `state = UNREADABLE`, `unreadableCount++`, `settled.add(k)` (`:331-339`), leaving `requested` false and state UNREADABLE, so `request()` (`:222-233`, `cur.status() != PENDING` at `:227`, cap at `:231`), the sweep (`:270`) and every re-request skip it.
- The pre-fix probe path is closed: with the 3rd read in flight, ticks no longer settle (`:270` skips requested), and when the read fails `land()` settles exactly once.
- Test `the_cap_settles_only_after_the_last_read_lands_and_never_twice` (`WorldQueryRun8Test.java:552-620`) asserts exactly that: `unreadableTotal() == 0` while attempt 3 is in flight (`:591`, `:601`), then `1` after the failure (`:606`), one settled entry (`:608-611`), and no re-issue/re-settle on later ticks (`:614-619`).

**B2 (settled requeue non-resumable) — partially fixed; a new drop remains.** See blocker below.

## B1 (blocker) — a freshly settled column that arrives while a settled pass is resuming is silently dropped

`WorldQueryStore.requeueSettledSliced(int[] settled, long budgetNs)` (`WorldQueryStore.java:755-802`), called every tick as `store.requeueSettledSliced(colStore.drainSettled(), budget)` (`WorldQueryService.java:1213-1214`):
- `drainSettled()` (`GhostSource.java:292-302`) **polls** the settled queue — it removes the entries.
- When a previous pass is in progress (`drainCursor.settled != null`), the incoming `settled` array is never consulted: the cursor-take branch is gated on `drainCursor.settled == null` (`WorldQueryStore.java:761-766`), and from there the method only resumes `drainCursor.settled`. The freshly drained columns are discarded without a trace.
- So every column that settles on a tick while an earlier pass is still resuming (`:787-793`/`:798-800` `break`) is lost permanently: its `UNREADABLE` column is never re-queued at idle, its holding cube stays `staleUnknown`/unknown and pending. Contradicts `spec.md:480-482` (`pending` reaches 0 at idle) and the round-4/5 promise that each holding cube is re-queued once.
- The new test does not exercise it: `the_settled_requeue_is_resumable_across_ticks_and_drops_nothing` (`WorldQueryRun8Test.java:623-698`) passes all 50 columns at once (`:647-655`), then loops calling `requeueSettledSliced(new int[0], 1L)` (`:661`) until the pass completes — a fresh non-empty array is never passed while a pass is resuming.
- **Probe** (a temporary test in the package, removed after use): build 12 cubes with an unknown column — cube chunk `(0,*,0)` × 8 cy holds column `(0,0)`, cube chunk `(1,*,0)` × 8 cy (lx=4) holds column `(4,0)` — set both columns settled, then call `requeueSettledSliced(new int[]{0,0}, 1L)` (budget forces the pass to stop mid-column A), and on the next call pass the freshly settled column B `new int[]{4,0}` with an unbounded budget while A's pass is resuming.

```
PROBE2 first=1 queueDepth=1 inProgress=true
PROBE2 resume touched=5 queueDepth 1->6 inProgress=false
PROBE2 end inProgress=false queueDepth=6
message="org.opentest4j.AssertionFailedError: column (4,0) freshly settled during a pass must be re-queued ==> expected: <12> but was: <6>"
```
Column B's 8 cubes never get `queue(k, e.targets, REQ_UNKNOWN_LANDED)` — they are not in the queue (depth 6 of an expected 12), and the pass reports complete (`inProgress=false`) so nothing will revisit them.

**Fix direction:** merge the incoming `settled` columns into the cursor (append to `drainCursor.settled` when non-empty) instead of ignoring them, or don't drain until the pass is complete (have `drainSettled` append to a cursor-side list). Add a Run8 test that settles a second column while a pass is resuming and asserts its holding cubes are queued too.

## Non-blocking

- **N1:** the "a freshly settled column arrives while a pass resumes" ordering is realistic in a corrupt-world case (many columns settle over several ticks while the 2 ms/tick slice is behind), so covering it in a test matters for the fix.
- **N2:** `drainSettled()` drains columns every tick even when `requeueSettledSliced` is not reached because the store was skipped earlier in the tick (`WorldQueryService.java:1205-1216` runs before the store's tick-skip at `:1221`; the store is ticked if its column store exists) — no issue found in the current ordering; check when merging the fix.
- **N3:** `the_cap_settles_only_after_the_last_read_lands_and_never_twice` asserts the settled entry content `{1, 2}` (`WorldQueryRun8Test.java:609-611`), consistent with `Key` encoding at `GhostSource.java:272,281-282`.

## Verified sound at `85cbda7`

- `GhostSource.ColumnStore` lines: `request` `:222-233`, `retryErrored` `:264-286` (skip `:270-271`, `issueRead` `:282`), `land` failure `:326-342`, success `:344-347`, `drainSettled` `:292-302`.
- `WorldQueryStore.requeueSettledSliced` `:755-802`; the resume branch `:761-766`, the budget break `:787-793`/`:798-800`, pass completion `:802`; `drainInProgress()` `:932`.
- `WorldQueryService`: `colStore.tickRetry(tickClockNow())` `:1211`, `requeueUnknownSliced` `:1212`, `requeueSettledSliced(colStore.drainSettled(), ...)` `:1213-1214`, tick-skip check `:1221`.
- `WorldQueryCoreTest` stepper assertion change (`:1076-1081`) is a test-only fix for the existing cut-off cube assertion.
- Tests run fresh at the rev: the whole `worldquery` package (see tally below).

## Tests run

```
GRADLE_OPTS="-Xmx2g" ./gradlew --max-workers=2 --offline --rerun-tasks :test \
  --tests "com.sigmastrain.aiplayermod.worldquery.*"        (in /tmp/rev-85cbda7-mine)
BUILD SUCCESSFUL in 6m 1s; 26 actionable tasks: 8 executed, 18 up-to-date
WorldQueryCoreTest 37, WorldQueryCostTest 27, WorldQueryGhostLoadTest 25,
WorldQueryIndexConcurrencyTest 3, WorldQueryOffThreadTest 6, WorldQueryRun6Test 5,
WorldQueryRun7Test 5, WorldQueryRun8Test 11
TOTAL tests=119 failures=0 errors=0 skipped=0   (from build/test-results/test/TEST-*.xml)
```

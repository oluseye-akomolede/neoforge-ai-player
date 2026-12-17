# Code review round 3 — wide-search-fixes at b24817a: PASS

Reviewed rev `b24817a` (branch `minecraft-wt-deepseek`), parent `94908ec` (round 2),
base `32cb2ed` (main). Detached worktree `/tmp/rev-b24817a`, removed after this
review. Scope: the round-3 diff `94908ec..b24817a` — 4 files, no production logic
changed: `HttpApiServer.java` (Javadoc only) + `TickHeartbeatTest.java` +
`MineBehaviorBudgetTest.java` + `openspec/changes/wide-search-fixes/tasks.md`.

Verdict: **PASS**. Both round-2 blockers are closed, measured by re-running the
guards and mutating them myself.

## 1. Round-2 blocker 1 — health guard: closed

`TickHeartbeatTest.theHealthPathCannotReachTheServerThreadEvenIfSomebodyTries`
(`TickHeartbeatTest.java:250-298`) now walks nested types recursively through
`walkForServerOrExecutors` (`:306-338`): every declared field of `HttpApiServer` and,
reached through field types in `com.sigmastrain.aiplayermod.api.*` and nested
classes, fails if its type is `MinecraftServer` or `Executor`-assignable — except
the request pools, allowed **by identity** (`isKnownRequestPool` `:239-243`:
declaring class `HttpApiServer` + field name `requestPools` of type
`HttpApiServer$RequestPools`), and the two `RequestPools` fields named in
`KNOWN_POOL_FIELDS` (`:245-247`). The pool set seen must equal exactly
`{hopPool, dispatchPool}` (`:270-272`), so a third executor field anywhere fails.
The test also now asserts `HealthProbeListener` has its own executor-typed field
(`:291-297`) and its constructor takes no `Executor`/`MinecraftServer` (`:285-289`);
`HealthProbeListener.java:31,34` (`executor` field, `(int, HealthHandler)` ctor)
satisfies both. `HttpApiServer.RequestPools`' Javadoc (`HttpApiServer.java:66-72`)
no longer claims to hide from the guard and states the allowlist.

My own mutants on the clean rev (worktree restored md5-identical after each:

- **A** — a third `ExecutorService` field (`secretHop`) added to `RequestPools`:
  `TickHeartbeatTest` 25 tests, **1 failed** — the guard; `BUILD FAILED`.
- **C** — a new nested holder `ExtraHolder` (with an `ExecutorService hidden`) reached
  through a field `HttpApiServer.extra`, i.e. a new nested type the old shallow scan
  would not have seen: `TickHeartbeatTest` 25 tests, **1 failed** — the guard;
  `BUILD FAILED`. This is the mutant for the "recursive" claim: the walk reaches it.

## 2. Round-2 blocker 2 — budget call-site pin: closed

`MineBehaviorBudgetTest.bothScanCallSitesGoThroughTheBudgetedSeam`
(`MineBehaviorBudgetTest.java:281-310`) reads `MineBehavior.java` and asserts:
`cursor.step(` occurs exactly once (count 1, `MineBehavior.java:159`, the only call
in the file), `stepScan(` occurs 3 − 1 = 2 times as calls (lines 208 and 567 — the
definition at 158), both `tickSearching` and `searchBudgeted` bodies contain
`stepScan(`, no `Integer.MAX_VALUE` in the source (0 occurrences), and the
`stepScan` body contains `cursor.step(BUDGET_BLOCK_READS_PER_TICK` (line 159).
The end markers the test splits on (`private int countInInventory(`, line 592;
`private static String resolveItemToOre`, line 162) exist after their start
markers, so the splits are non-empty and the source-pin test runs against the real
file.

My own mutant (the reviewer's round-2 shape):

- **B** — `searchBudgeted` (`MineBehavior.java:567`) changed from `stepScan(cursor, …)`
  to `cursor.step(Integer.MAX_VALUE, (x, y, z) -> …)` directly: `MineBehaviorBudgetTest`
  9 tests, **1 failed** — `bothScanCallSitesGoThroughTheBudgetedSeam`; `BUILD FAILED`.
  (This is the exact mutant that survived round 2.)

## 3. Suites on the clean rev (my own runs, `-Xmx2g --max-workers=2 nice -n 19`)

At `b24817a` in `/tmp/rev-b24817a`, `--rerun-tasks` then the four classes:

| class | tests | failed |
|---|---:|---:|
| `TickHeartbeatTest` | 25 | 0 |
| `MineBehaviorBudgetTest` | 9 | 0 |
| `HttpApiServerCachedPollTest` | 5 | 0 |
| `WideSearchRadiusTest` | 11 | 0 |
| **total** | **50** | **0** |

`BUILD SUCCESSFUL`, rc=0. I did not re-run the full 209-test suite this round; the
round-2 full run at `94908ec` was 209/0 and the round-3 change is tests + Javadoc
only (no production logic).

`openspec validate wide-search-fixes --strict` and `wide-search-radius --strict`:
valid, rc=0 at `b24817a`.

## 4. Nits noted in rounds 1–2: confirmed fixed in tasks.md 2.5/2.6

- `MineBehaviorBudgetTest` count: 9 in the file (8 earlier + the source-text test) —
  tasks 2.6 says 9; the round-2 "7" is gone.
- 2.5 text no longer claims the 8th test pins the call site; the 8th calls
  `MineBehavior.stepScan` directly and the source-text test is named as the pin.
- The test Javadoc (`MineBehaviorBudgetTest.java:237-243`) no longer claims a
  call-site mutation turns the 8th test red; it names the source-text test.

## 5. Not blocking, left as-is

- The source-text pin is a text heuristic (as with the cached-route
  `noCachedRouteCaseHopsToTheServerThread`): a refactor calling `cursor.step`
  through an alias would slip past it. Acceptable as a second layer behind the
  behavioural seam test.
- The guard walk still skips objects held through `Object`-typed fields or arrays,
  as its comment says ("partial by construction").
- `MineBehavior.java:195,560` use `Double.MAX_VALUE` — unrelated, does not trip the
  source-text `Integer.MAX_VALUE` assertion.

## 6. Decision

PASS on `b24817a` for the wide-search-fixes code review. The lead gets the
reviewed sha from the builder; the change is ready for the lead's archive step
(`wide-search-fixes` and `wide-search-radius` together, per the spec PASS).

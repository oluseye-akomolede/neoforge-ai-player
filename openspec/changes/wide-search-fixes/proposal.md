# WIDE_SEARCH fixes — a small supplied radius still escalates, and a big search does not starve the agent's poll

## Why

Two defects the r18 x5 trials showed (row `qitem-20261216202736-c5a733d6a62e5c22`
and the lead's note on it). Both are read from the code at `32cb2ed`.

### (a) A supplied radius below the first shell never expands

`r18o2 agent.log:213` — the planner sent `WIDE_SEARCH {'target':
'minecraft:acacia_log', 'extra': {'radius': 16}}`; `:215` shows `scanning cell 1
(shell 1, radius 16)`. The 9 cells of the radius-16 shell were all it ever
searched (`cells_completed': 8` at `:328`, then `moving to cell 9/9` forever);
there is no `Expanding to shell` line in the whole log (0 hits, 3 trials). The
lead's note: "caller radius below the first shell (32) clamps every shell to 16
and never expands".

`WideSearchBehavior.java` at `32cb2ed`:

- `resolveMaxRadius` (`:384,498`) clamps the caller's radius to `[1, MAX_RADIUS]`
  — 16 is kept as 16.
- `beginShell` (`:133-134`) sets `currentRadius = min(SHELL_RADII[0] = 32, 16) =
  16`: the shell grid is `33 x 33` of 16-block cells → 3×3 = 9 cells, which
  matches the log.
- `tickExpanding` (`:361-366`) computes `nextRadius = min(SHELL_RADII[shellIndex]
  = 64, 16) = 16` and `prevRadius = SHELL_RADII[shellIndex - 1] = 32`
  **unclamped** → `nextRadius <= prevRadius` is true → "Search exhausted at
  radius 16" / `FAILED`.

So a caller radius of 16 is treated as a *maximum* and the search is
allowed to stop there — but the public `wide_search` tool's `radius` is a
*distance to search from the centre* (the earlier `wide-search-radius` change
made it a maximum). A caller who says 16 wants the area within 16 blocks
searched, and the behaviour scanned that once and stopped, silently — which
reads as "search exhausted" although 32/64/128… were never tried. The row asks:
"if supplied radius is below the first shell, first shell is that radius (clamped,
still scans the cells inside it) then escalation continues from there up to the
default ceiling."

### (b) A big search starves the agent's poll

`r18o5 agent.log:109` — `MINE {'target': 'minecraft:acacia_log'}` starts
`Searching for minecraft:acacia_log (radius 128)`, and from then on `:114,118,123…`
`Poll error: … Read timed out. (read timeout=5)` — 41 in r18o5, 44 in r18o4
(`r18o4 :111` radius 64, `:133` radius 256). `r18o5 mc-server.log:424,482,1962`:

    Can't keep up! … Running 9952ms or 199 ticks behind
    Can't keep up! … Running 43122ms or 862 ticks behind
    Can't keep up! … Running 139469ms or 2789 ticks behind

The server thread runs `MineBehavior.tickSearching` (`:160-176`) **inside one
tick**, alternating `findBlock(radius)` (`:208-245`) and `columnScan(32)`
(`:248-272`). `findBlock` runs `for r = 1..radius`: its innermost triple loop
visits the **whole cube** `(2r+1)^3` and skips the interior cells; at radius
128 that is 298.5M loop iterations and 9.63M `level.getBlockState` calls in a
single tick (at radius 256: 4.41B iterations / 68.95M reads), and `columnScan`
reads 65×65 columns × ~175 levels = 0.74M blocks in a single tick. Nothing
budgets it per tick.

Every HTTP route that needs a world read hops to the server thread through
`BotManager.getServer().execute(...)` and `boundedJoin(...)` (wait bounded to the
`joinTimeoutMs` default, 10 s — `HttpApiServer.java:70-76`). The server has
`newFixedThreadPool(4)` (`HttpApiServer.java:60-61`) and `BoundedWait`'s own
note (`BoundedWait.java:1-25`) records the 2026-10-27 incident: four stalled
hops take the whole pool and "every other route queues"; the agent poll
(timeout 5 s) fires before the 10 s bound. So during a radius-128 scan the
4-thread pool fills with `boundedJoin` waiters, the agent's `GET
/bot/<name>/brain` cannot get a thread, and the L1 loop reports `Read timed
out` 41–44 times in a trial.

The row: "(b) a big search (MINE radius 128+ in r18o4/o5) wedges the server
thread so the agent's own HTTP poll times out (5s) — the server logs 'Can't keep
up' and the agent sees poll timeouts. Fix the starvation too: budget the server
thread per tick / make the scan yield (or cache/answer the status poll without
the server thread), not just warn."

## What changes

**`bot-behaviors` — Modifies `Escalating Search`:**

1. A caller-supplied maximum radius is a **ceiling**, not a floor: the first
   shell is `min(32, maxRadius)` and the behaviour **continues escalating**
   through the shell list up to the ceiling until the ceiling is reached. With
   `maxRadius = 16`, shell 1 is 16 (9 cells, 33×33), then the ceiling is
   reached and the search stops — after the *first* shell, with the failure
   reason reporting the radius actually searched. With `maxRadius = 64`, shell 1
   is 32, shell 2 is 64; with `maxRadius = 16` the first shell is the only
   shell; with no radius, the default is unchanged (32 → 64 → 128 → 256 → 512).
   The `nextRadius <= prevRadius` exhausted test is taken on **clamped**
   radii so a cap below the next shell terminates cleanly instead of on the
   unclamped previous shell.
   - New scenario: `extra.radius` 16 → shell 1 radius 16, 9 cells; no shell 2;
     failure reason says "within 16 blocks".
   - New scenario: `extra.radius` 64 → shell 1 radius 32, shell 2 radius 64,
     then exhausted, failure reason "64 blocks".

2. **Per-tick budget for the search scan.** `MineBehavior.tickSearching` (and
   any behaviour scanning blocks on the server thread) MUST bound the work it
   does in one server tick: a scan MUST return after at most **X block reads**
   (a constant budget, e.g. 4096) and resume where it left off on the next
   tick; it MUST NOT run an unbounded `(2r+1)^3` nest or a full column sweep in
   one tick. The scan keeps its place (radius index, position in the shell /
   column) and continues across ticks. The agent's `GET /bot/<name>/brain` (and
   the other cached status routes) MUST answer from cache and MUST NOT need the
   server thread; a poll MUST NOT time out because a search tick is long.
   - New scenario: a `MINE` search at radius 128 does not block a `/brain` poll
     — the poll answers within its normal time while the scan is in progress,
     and the server tick never exceeds the budget.
   - New scenario: the scan completes the same shells/columns over successive
     ticks (the cells visited by the resumed scan are the same as an
     unbudgeted one).

3. **`api-http` — Modifies `Timeouts MUST be bounded and reported` (or adds a
   Thread Safety bullet):** the HTTP routes that hop to the server thread MUST
   NOT occupy all pool threads; a route that needs the server thread MUST
   answer within the bounded wait, and a server-thread hop MUST never leave the
   pool with no free thread for the cached routes (status / brain). Add a
   scenario: with a scan running, a status poll answers 200 within the timeout
   and the pool is not saturated.

## Out of scope

- The `wide-search-radius` change (unarchived) — it introduced `extra.radius`
  and the clamp; this change fixes the clamp semantics (1) and the starvation
  (2, 3). The two deltas are compatible; archive both together.
- The `x2/x5` CI and the lead's jar/image build.

# WIDE_SEARCH fixes — a small supplied radius is the starting shell and the ladder continues, and a big search does not starve the agent's poll

## Why

Two defects the r18 x5 trials showed (row `qitem-20261216202736-c5a733d6a62e5c22`,
`qitem-20261217101118-0b959f7a` — owner option A, last item). Both are read from the
code at `32cb2ed`.

### (a) A supplied radius below the first shell never expands

`r18o2 agent.log:213` — the planner sent `WIDE_SEARCH {'target':
'minecraft:acacia_log', 'extra': {'radius': 16}}`; `:215` shows `scanning cell 1
(shell 1, radius 16)`. The 9 cells of the radius-16 shell were all it ever
searched (`'cells_completed': 8` at `:328`, then `moving to cell 9/9` forever);
there is no `Expanding to shell` line in any of the r18/r18o/r18o2/r18o3 logs
(0 hits). The acacia was farther than 16 blocks away.

`WideSearchBehavior.java` at `32cb2ed`:

- `resolveMaxRadius` (`:482-498`) clamps the caller's radius to `[1, MAX_RADIUS]`
  — 16 is kept as 16.
- `beginShell` (`:133-134`) sets `currentRadius = min(SHELL_RADII[0] = 32, 16) =
  16`: the shell grid spans `(2·16+1)/16 → 33/16` — i.e. a 3×3 grid of 16-block
  cells = 9 cells, which matches the log.
- `tickExpanding` (`:359-380`) computes `nextRadius = min(SHELL_RADII[shellIndex]
  = 64, 16) = 16` and `prevRadius = SHELL_RADII[shellIndex - 1] = 32`
  **unclamped** → `nextRadius <= prevRadius` is true → "Search exhausted at
  radius 16" / `FAILED`.

So the supplied radius is treated as a *maximum* the search stops at. The row
asks the opposite: the supplied radius is the **starting** radius; when it is
below the first ladder value (32) the first shell is that radius and escalation
then continues through the ladder (32, 64, 128 …) up to the default ceiling. A
hard cap, if ever wanted, would be a separate explicit field — `radius` is not
one.

Two supporting facts at `32cb2ed`:

- `Directive.Builder` (`Directive.java:84`) defaults `radius` to **256** and
  `Directive.toMap` (`:70`) writes it whenever it is `> 0`, so every directive
  carries a positive radius. The HTTP route (`api/HttpApiServer.java:1406`) only
  overwrites it when the body has `radius`. `wide_search` (`agent/agent.py:5673-5701`)
  sends `extra.radius = str(p.get("radius", 512))`, i.e. even an omitted tool
  radius is recorded as 512. So "no radius supplied" is only observable as
  `extra.radius` absent/non-positive; the default is `DEFAULT_RADIUS` 512 and the
  ladder is 32 → 64 → 128 → 256 → 512 (→ 1024, `MAX_RADIUS`) when a radius is
  supplied or defaulted.
- `SkillRegistry.java:142` (`goto_and_scan` seed) and `agent/l3_planner.py`
  (the `WIDE_SEARCH` vocabulary block starts `:1355`; the MAXIMUM-distance text is `:1360-1367`) both still say radius is
  a *maximum distance* — the seed literally says *"radius is the maximum
  distance to search from that location; the search stops there instead of
  walking further."* They must be reworded alongside the behaviour or the
  planner will keep sending small radii believing they cap the search.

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
`joinTimeoutMs` default, 10 s — `api/HttpApiServer.java:70-72`, `BoundedWait.DEFAULT_TIMEOUT_MS`).
The server has `newFixedThreadPool(4)` (`api/HttpApiServer.java:78`) shared by every
route; `api/BoundedWait.java:11-25,34` records the 2026-10-27 incident: four stalled
hops take the whole pool and "every other route queues". The agent poll
(`api.py` `_get` timeout 5 s) fires before the 10 s bound. The poll is
`GET /bot/{name}/brain` (`agent.py:3618`), whose handler (`api/HttpApiServer.java:1422-1425`)
hops to the server thread, and `GET /bot/{name}/status` reads `getCachedStatus()`
without a hop (`:386`). So during a radius-128 scan the 4-thread pool fills with
`boundedJoin` waiters, the `/brain` poll queues behind them and, when it does get
a thread, its `server.execute` hop waits behind the same busy tick; the L1 loop
reports `Read timed out` 41–44 times in a trial.

The row: "(b) a big search (MINE radius 128+ in r18o4/o5) wedges the server
thread so the agent's own HTTP poll times out (5s) — the server logs 'Can't keep
up' and the agent sees poll timeouts. Fix the starvation too: budget the server
thread per tick / make the scan yield (or cache/answer the status poll without
the server thread), not just warn."

## What changes

**`bot-behaviors` — Modifies `Escalating Search`:**

1. A caller-supplied radius is the **starting** radius, not a ceiling. The first
   shell searches the supplied radius itself (clamped to `[1, MAX_RADIUS]`);
   thereafter the behaviour escalates through the ladder values strictly greater
   than it, up to the default ceiling (512 when none is supplied). Radius 16 →
   shells 16, 32, 64 (a target at ~40 blocks, outside the radius-16 grid, is covered by the radius-32 grid which spans to 47; ~50 blocks by the radius-64 grid); radius
   64 → 64, 128, 256, 512; an omitted tool radius → `extra.radius` "512" → a single
  512 shell (the 512 ceiling ends it); a non-positive/absent fallback → 32, 64, 128,
  256, 512 (implementation fallback only). The live default 256 is `MineBehavior`'s
  (`SEARCH_RADII` 64 → 1024, unchanged); `WideSearchBehavior`'s ladder is 32 → 1024
  with `DEFAULT_RADIUS` 512. The `nextRadius <= prevRadius` exhausted test is taken on the radius actually
   swept (not the unclamped ladder value), so the ladder never stops early and
   the failure reason reports the last radius actually searched.
   - Scenario: `extra.radius` 16 → first shell 16 (9 cells), then 32, then 64
     finds a target beyond the radius-16 cell grid.
   - Scenario: `extra.radius` 64 → shells 64 → 128 → 256 → 512, failure reports
     512.
   - Scenario: omitted tool radius → a single 512 shell; non-positive fallback →
     32 → 64 → 128 → 256 → 512.
2. **Per-tick budget for the search scan.** `MineBehavior.tickSearching` (and
   any behaviour scanning blocks on the server thread) MUST bound the work it
   does in one server tick: a scan MUST return after at most
   `BUDGET_BLOCK_READS_PER_TICK` block-state reads (default 4096) and resume
   from the saved position on the next tick; it MUST NOT run an unbounded
   `(2r+1)^3` nest or a full column sweep in one tick. The scan keeps its place
   (phase, shell r, x/y/z or column x/z/y) and continues across ticks. The
   resumed scan reads the same set of blocks, in the same order, as the
   unbudgeted one.
   - Scenario: a `MINE` search at radius 128 does not block a `/brain` poll — each
     tick reads at most the budget, the scan spans more than one tick, and the
     poll answers within its normal time while the scan is in progress.
   - Scenario: the scan completes the same shells/columns over successive ticks
     (same read set as an unbudgeted scan).
3. **Cached status poll — the api-http delta.** `GET /bot/<name>/brain` MUST
   answer from cached state without hopping to the server thread (whether a per-tick brain snapshot already exists is to be read in the code
   round; `/brain` at `32cb2ed` calls `bot.getBrain().toMap()` through
   `server.execute()` at `HttpApiServer.java:1422-1425`, while `status` reads
   `getCachedStatus()` at `:386`), so a long search tick cannot delay the poll. The agent's poll
   answers 200 within its 5 s timeout during a scan; no `Read timed out`.

**`api-http` — Adds `Cached status routes MUST NOT wait for the server thread` (items 3–4):**

4. Cached routes MUST NOT share the executor with routes that block on the
   server thread, so a handler waiting in `boundedJoin` cannot delay a cached
   route. The requirement is phrased by outcome (a cached route requested while
   four hops wait on a stalled server thread is answered within its timeout);
   the mechanism is the implementer's choice. The existing bounded-wait rule
   (< 10 s bound, 503 on expiry) and the four-thread hop pool are unchanged.
   This is the one home for the starvation requirement (the bot-behaviors delta
   only names the budgeted scan and its "does not block a status poll" outcome).

**Tests named by the requirements:** `WideSearchRadiusTest` (rewritten for the
starting-radius rule; `WideSearchBehavior` exposes the shell sequence), `MineBehaviorBudgetTest`
(per-tick budget, resumed-scan parity), `HttpApiServerCachedPollTest` (cached route
answers while four handlers are blocked on the server thread). Mutants red then
restored byte-identical.

## Supersession of `wide-search-radius`

`openspec/changes/wide-search-radius/` (unarchived, from earlier work) is the
change that introduced `extra.radius` reading, the `[1, MAX_RADIUS]` clamp and
the failure-message fix. Its delta is **rewritten by this change** to the
starting-radius wording (this change owns the wording; it supersedes the
"maximum distance / MUST stop there" text and its "A supplied radius caps
escalation" scenario). Both changes are archived together when this one ships:
`wide-search-radius` first (ADDS `Wide Search Radius`; its `Escalating Search`
delta is now the same text as this one's), then `wide-search-fixes` (MODIFIES
`Escalating Search`; must be validated after the first archive).

## Out of scope

- The lead's jar/image build and the x5 trial (`eval` on the reviewed sha).
- `Directive.Builder`'s 256 default for other behaviours (only `wide_search`
  omitting its radius, which sends 512, is in scope via the surfaces' wording).
- Raising the 10 s `boundedJoin` or the agent's 5 s poll timeout (the row: no
  raised timeouts).

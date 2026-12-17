## 1. Spec
- [x] 1.1 Write the proposal and spec deltas (MODIFIED Escalating Search — starting-radius rule; ADDED budgeted search scan; ADDED cached status poll; ADDED api-http cached routes do not wait for the server thread)
- [x] 1.2 Validate with `openspec validate wide-search-fixes --strict`
- [x] 1.3 Confirm the MODIFIED delta carries every live scenario (Escalating Search: "Search radius escalates on failure") and that `wide-search-radius`'s delta is rewritten to the same starting-radius wording (this change supersedes its "maximum distance" text; archive both together, `wide-search-radius` first)

## 2. Code (after the spec review PASS and the lead's code GO)
- [ ] 2.1 WideSearchBehavior: supplied radius is the starting shell (first shell = supplied radius, not min(ladder[0], r)); then escalate through ladder values strictly greater than it up to the default ceiling (512 when none) — radius 16 → 16, 32, 64…; radius 64 → 64, 128, 256, 512; `nextRadius <= prevRadius` compared on the radius actually swept; failure reason reports the last radius searched
- [ ] 2.2 MineBehavior: budget `tickSearching` per server tick with a named constant `BUDGET_BLOCK_READS_PER_TICK = 4096` (block-state reads per tick), resumable scan position across ticks for both findBlock and columnScan; same read set/order as unbudgeted
- [ ] 2.3 HTTP: `GET /bot/{name}/brain` answers from cache without a `server.execute()` hop (read first whether a per-tick brain snapshot exists — `status` uses `getCachedStatus()` at `HttpApiServer.java:386`, `/brain` hops at `:1422-1425`; a per-tick snapshot or cheaper cache is the implementer's choice); cached status routes do not share the executor with routes that block on the server thread (separate executor or caller-thread answer)
- [ ] 2.4 Surfaces: reword `goto_and_scan` seed (`SkillRegistry.java:142`) and L3 vocabulary (`agent/l3_planner.py` WIDE_SEARCH block, `:1355`; MAXIMUM text `:1360-1367`) so radius is the starting distance, escalation continues above it; `wide_search` tool (`agent/agent.py:5673-5701`, currently no docstring — add one) likewise
- [ ] 2.5 Tests: `WideSearchRadiusTest` rewritten (radius 16 → 16, 32, 64 finds target at ~40; radius 64 → 64, 128, 256, 512; omitted tool radius → single 512 shell; non-positive fallback → 32..512; failure reports last radius searched); `MineBehaviorBudgetTest` (per-tick budget, resumed parity); `HttpApiServerCachedPollTest` (cached route answered while four hops are blocked; four blocked handlers still get 503 at the bound)
- [ ] 2.6 Bounded suites: Java (GRADLE_OPTS=-Xmx2g, --max-workers=2, nice) and Python (ulimit -v 4194304, nice) with the VM limits; mutate each new guard red then restore byte-identical (md5)
- [ ] 2.7 Code review row, block this row on it, `rig send` the lead the reviewed sha

## 3. Out of scope
- The lead's jar/image build and the x5 trial
- Raising the 10 s join bound or the 5 s poll timeout

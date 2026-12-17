## 1. Spec
- [ ] 1.1 Write the proposal and spec deltas (MODIFIED Escalating Search, ADDED paced search budget, cached poll, pool starvation)
- [ ] 1.2 Validate with `openspec validate wide-search-fixes --strict`
- [ ] 1.3 Confirm the MODIFIED delta carries every live scenario (Escalating Search)

## 2. Code (after the spec review PASS and the lead's code GO)
- [ ] 2.1 WideSearchBehavior: clamp shell radii and compare clamped radii in `tickExpanding`, so a cap below the first shell still attempts the first shell (clamped) and then stops cleanly at the ceiling with the searched radius reported
- [ ] 2.2 MineBehavior: budget `tickSearching` per server tick (max block reads per tick, resume position across ticks) so a radius-128 search cannot run 298M iterations in one tick
- [ ] 2.3 HTTP: cached status routes answer from cache (no `server.execute()`); a bounded server-thread hop never takes every pool thread (a cached route still gets a thread)
- [ ] 2.4 Tests: supplied radius 16 (shell 1 radius 16, 9 cells, no shell 2, reason 16), radius 64 (32 then 64), no radius default; budgeted scan per tick + same cells; poll answers during a scan
- [ ] 2.5 Bounded suites: Python + Java with the VM limits, mutate each new guard red then restore
- [ ] 2.6 Code review row, block this row on it, `rig send` the lead the reviewed sha

## 3. Out of scope
- `wide-search-radius` (unarchived) is compatible; archive both together
- The lead's jar/image build and the x5 trial

# Tasks: world-query coarse-to-fine

Spec only in this change. Code tasks are listed for the follow-up change;
they are ticked there, not here.

## 1. Spec

- [ ] 1.1 `world-query-coarse-to-fine` spec reviewed and approved (reviewer PASS)

## 2. Follow-up code (not in this change)

- [ ] 2.1 Mod: per-chunk cube build (palette → `coarse8` masks per target id), lazy on first query, bounded per tick
- [ ] 2.2 Mod: dirty probe — chunk load/unload and block-change hook sets the chunk's slice dirty; `lastVerified` re-verify stamp (100 ticks)
- [ ] 2.3 Mod: `world_query` route — synchronous, ≤ 16 targets, radius ≤ 64 per ring, ≤ 16,384 B body, ≤ 5 ms server-thread slice with `partial` resume
- [ ] 2.4 Mod: ring search — coarse k=8 bitmap (zlib), nearest coarse hit per target (distance order, tie x/y/z), fine read from live block states, `unloaded` cells in every answer
- [ ] 2.5 Mod tests: chunk fixtures from the two sampled region files; coarse/fine byte counts within the measured range; unloaded cell → not absent; block change after build is seen in the fine layer
- [ ] 2.6 Agent: `api.world_query` client + `WideSearchBehavior` caller (shell escalation via `shellSequence`, fallback to the existing scan when the query is unavailable)
- [ ] 2.7 Agent tests: budgeted == unbudgeted answers on the existing wide-search fixtures; fallback path; unloaded cells reported
- [ ] 2.8 Measure on test: query ms and bytes for radius 64 and 512; record in the change

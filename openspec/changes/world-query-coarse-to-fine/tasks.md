# Tasks: world-query coarse-to-fine

The spec was reviewed first; the lead's code GO then put the code tasks below
in this change (2.8 is the lead's measurement run on test).

## 1. Spec

- [x] 1.1 `world-query-coarse-to-fine` spec reviewed and approved (reviewer PASS at 7b2087e)

## 2. Follow-up code (not in this change)

- [x] 2.1 Mod: per-chunk cube build (palette → `coarse8` masks per target id), lazy on first query, bounded per tick
- [x] 2.2 Mod: dirty probe — chunk load/unload and block-change hook sets the chunk's slice dirty; `lastVerified` re-verify stamp (100 ticks)
- [x] 2.3 Mod: `world_query` route — observation endpoint under the api-http Thread Safety/Timeouts contract (`server.execute()` + bounded join, 503 on expiry), ≤ 8 targets (400 above), radius clamped to 1024 with `radius_clamped`, whole extent 32..512 answered in one call with per-shell nearest/bytes/ms/unloaded, ≤ 16,384 B compact JSON answer, mask map as its own opt-in resource
- [x] 2.4 Mod: extent search — coarse k=8 cubes (zlib) tiled over the box, per-shell nearest coarse hit per target (distance order, tie x/y/z), fine read from live block states, `unloaded` cubes per shell, budgets per §5 of design.md: whole extent 24/54/150/486/1,734 cubes for 32/64/128/256/512, <= 3.9 KB (32) .. <= 278 KB (whole 512 box, 4 targets, worst hit), <= 81.3 KB all absent
- [x] 2.5 Mod tests: chunk fixtures from the two sampled region files; coarse/fine byte counts within the measured range; unloaded cell → not absent; block change after build is seen in the fine layer
- [x] 2.6 Agent: `api.world_query` client + `MineBehavior` caller first (query for the current `SEARCH_RADII` radius; `BlockScanCursor` fallback) + `WideSearchBehavior` caller (shell escalation via `shellSequence`, same fallback)
- [x] 2.7 Agent tests: budgeted == unbudgeted answers on the existing wide-search fixtures; fallback path; unloaded cells reported
- [ ] 2.8 Measure on test: query (read) ms and bytes at radius 64, 128, 256 and 512 (absent, rare-target and all-hit cases) plus the per-tick build rate (ms per cube) and the byte/time ceilings of §5; record in the change; budgets confirmed or revised before the code change is called done

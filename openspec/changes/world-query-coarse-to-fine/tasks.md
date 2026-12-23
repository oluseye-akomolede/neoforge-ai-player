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
- [ ] 2.8 Measure on test: query (read) ms and bytes at radius 64, 128, 256, 512, 768 and 1024 (absent, rare-target and all-hit cases) plus the per-tick build rate (ms per cube) and the byte/time ceilings of §5; record in the change; budgets confirmed or revised before the code change is called done

## 3. Changes for 1fe0285 defects (spec delta e27b3c1 + 9e17e84, lead direction 12:13Z/12:35Z/12:43Z)

- [x] 3.1 Ladder starts at 32 for any supplied radius ≥ 512 (512 → 32,64,128,256,512; 1024 → …1024); `ShellGeometry`/`WideSearchBehavior` mirror; tests updated
- [x] 3.2 Ghost load: load path (`hasChunk`/`getChunkNow`) never loads a chunk; unloaded columns read off-thread from saved NBT (`ChunkStorage.read` → `IOWorker.loadAsync`) and parsed from section `block_states`; never-generated chunk stays unknown/pending, nothing created
- [x] 3.3 Build ≤ 2 ms/tick: budget measured on every cube (no unconditional full cube past the cap); cheap per-section palette (no registry string per block); cube finished over later ticks, pending until whole
- [x] 3.4 Route enforces the 400 ms cap honestly: 503 only after the cap waited (50 ms direct bound maps to fallback, not a 400 ms timeout); file:line API evidence recorded in design §9b
- [x] 3.5 Failing-first tests + mutants: 512 ladder, empty-shell no block reads, 400 ms cap, unloaded chunks never loaded, build budget

## 4. Changes for 02d902b 4th task-2.8 defects (spec delta on 02d902b, lead row 2fa5c9db 17:54Z)

- [x] 4.1 Tick accounting: log once per 5 s while a build/search is active ("worldquery tick ms avg/max, cubes built, columns read") (lead ask b)
- [x] 4.2 Hold the 2 ms/tick budget for real: timing seam failing if any single tick's worldquery work exceeds budget + small slack, driven over a realistic 512-ladder cube count (lead ask c)
- [x] 4.3 Never-generated chunk is finished-and-empty (settled), not pending; count per shell `never_generated`; index settles over a partly-generated world (lead ask d — spec delta first)
- [x] 4.4 Absent answers 200 with nearest none once the extent is complete; 503 only while pending past 400 ms (lead ask e)
- [x] 4.5 Failing-first tests on 02d902b for 4.1–4.4 + code + mutants + reviewer PASS; answer (a) top frames from code/profile

## 5. Changes for 888d987 (measured query = 93 % of mod time) — lead row qitem-20261223052754-298e3e890a68ea04 05:27Z

- [ ] 5.1 Spec delta first (this section + design §11): the query walk runs off the server thread; callers keep the synchronous bounded API (wait up to the bound); coarse work on the worker, fine reads (`hasChunk`/`getBlockState`) deferred back to the server thread; answer/cut-off semantics unchanged; accounting split `query_ms` (wait) vs `walk_ms` (worker wall time); one walk at a time per store — reviewer PASS on the delta before code
- [ ] 5.2 Walk on a worker thread: enqueue the walk (`CoarseQuery.run` over the published snapshot) on a worker, serve the caller by waiting for its future up to the caller's bound (route 400 ms cap; direct path 50 ms; on expiry the same cut-off as today: 503-after-cap / `null` fallback) — the tick never runs the walk's coarse work
- [ ] 5.3 Deferred fine reads: the walk never calls `ServerLevel.getBlockState`/`hasChunk` from the worker; it defers the fine read to a server-thread continuation that performs the live reads and resumes the walk with its answer; a deferred walk is in-progress (not cut off, not "none"); a cut-off cancels the deferred read (no dangling continuation)
- [ ] 5.4 Accounting: `query_ms` measures the server-thread wait on the walk; add `walk_ms` (worker-side wall time) to the 5 s tick line; the line still balances (`drain+build+live+query+other == max`)
- [ ] 5.5 Failing-first tests + mutants: a walk whose worker is slow does not hold the tick past the bound; no `ServerLevel` read from the worker; deferred fine read resumes to the answer and stays in-progress while deferred; cut-off/in-progress answers unchanged; `query_ms`/`walk_ms` split; mutants (walk left on the server thread; fine read on the worker) bite; reviewer PASS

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

- [x] 5.1 Spec delta first (this section + design §11): the query walk runs off the server thread; callers keep the synchronous bounded API (wait up to the bound); the worker reads a published immutable coarse-mask snapshot and never calls the live `store.cube`/`store.pending` (queueing and pending handed back to the server thread); fine reads (`hasChunk`/`getBlockState`) deferred to the caller's own server-thread task and pumped within its wait; answer/cut-off semantics unchanged with the 503 reason (`cut_off` vs `in_progress`) in the body; accounting split `query_ms` (wait) vs `walk_ms` (worker wall time); each call runs its own walk (no serialization added) — reviewer PASS on the delta before code (round 2 fixes B1 snapshot premise, B2 caller's-turn fine read)
- [x] 5.2 Published coarse-mask snapshot: the store exposes an immutable map of built `CoarseCube` masks + per-key pending flag, republished by `publish()`; the walk's `CubeProvider` reads only that snapshot; the walk never calls the live `store.cube(...)`/`pending(...)` and mutates no store state; the queue/pending requests it returns are applied on the server thread in the caller's task
- [x] 5.3 Walk on a worker thread: enqueue the walk (`CoarseQuery.run` over the snapshot) on a worker pool (one walk per caller, no serialization added), serve the caller by waiting for its future up to the caller's bound (route 400 ms cap; direct path 50 ms; on expiry the same cut-off as today: 503-after-cap / `null` fallback) — the tick never runs the walk's coarse work
- [x] 5.4 Deferred fine reads: the walk never calls `ServerLevel.getBlockState`/`hasChunk` from the worker; it defers the fine read to the caller's own server-thread task (route's `server.execute` task / direct call), which pumps the live reads within its wait and resumes the walk with its answer inside the bound; a deferred walk is in-progress (not cut off, not "none"); a cut-off cancels the deferred read (no dangling continuation); the route's 503 body names `"reason": "cut_off"` vs `"in_progress"`
- [x] 5.5 Accounting: `query_ms` measures the server-thread wait on the walk; add `walk_ms` (worker-side wall time, outside the identity) to the 5 s tick line; the sums of `drain+build+live+query+other` across the window's active events equal the sum of the active events' elapsed (`maxNs`)
- [x] 5.6 Failing-first tests + mutants: a walk whose worker is slow does not hold the tick past the bound; the worker never reads the live store (snapshot only) and no `ServerLevel` read from the worker; deferred fine read is pumped by the caller's task and resumes to the answer inside the bound, stays in-progress while deferred; cut-off/in-progress 503 reasons distinct and never `nearest: null`; `query_ms`/`walk_ms` split; mutants (walk left on the server thread; fine read on the worker; walk calling the live store) bite; reviewer PASS

## 6. Changes for run 6 FAIL on c9b5427 (server thread still waited up to 400 ms) — lead row qitem-20261223120036-86b3e197b6a8d73b 12:00Z

- [ ] 6.1 Spec delta first (this section + design §12b): the server thread never waits, polls or spins on a query (route, direct path, build, drain/rebuild); the route's server task issues the walk and returns, the HTTP handler thread awaits the walk up to the 400 ms cap; fine reads hop to the server thread as small tasks under one shared per-tick budget (≤ 2 ms/tick across all queries, resumed next tick); the direct behaviour path returns at once and reads the answer on a later tick (pending → scan fallback); absent/never-generated targets settle as none (every cube of the extent built/settled: built cubes with no hit answer nearest:null; finished never-generated columns do not hold pending and are counted never_generated); drain/rebuild (1,010 cubes, 2.2 s) runs under the per-tick budget and is resumable; accounting `query_ms` is only server-thread query work; scenario "during N concurrent searches, max server-thread query time per tick ≤ budget"
- [ ] 6.2 Route: the `server.execute` task issues the walk and returns; the HTTP handler thread awaits the walk's future under the api-http single configured timeout value and answers its result or the documented 503 (`cut_off` / `in_progress`); no `join`/wait/poll/spin on the server thread
- [ ] 6.3 Fine-read task queue with one shared per-tick budget: walks post small server-thread fine-read tasks; the tick hook drains them under ≤ 2 ms/tick across all queries and resumes the workers with the answers; a fine read not reached stays queued for the next tick and the walk stays in-progress (never ended by the budget; the route's configured handler await expiring gives 503 `"in_progress"`, the direct path keeps its scan fallback)
- [ ] 6.4 Direct path: `MineBehavior`/`WideSearchBehavior` issue the query and return without waiting; the answer is read on a later tick; pending → the existing `BlockScanCursor`/cell scan fallback; no 50 ms in-tick wait
- [ ] 6.5 Absent/never-generated settle as none (built cubes with no hit → nearest:null; finished never-generated columns count never_generated, not pending); drain/rebuild (`requeueUnknownCubes`, 1,010 cubes) budgeted per tick and resumable; accounting `query_ms` = drained fine-read work only
- [ ] 6.6 Failing-first tests + mutants: a probe proving the server thread does not block on a route query (slow walk: server-thread task returns immediately, handler future unresolved until wake/cap); N concurrent searches keep per-tick server-thread query time ≤ budget; a direct call returns at once with no wait and reads the answer on a later tick (pending → fallback); absent/never-generated → none; drain/rebuild resumes across ticks; `query_ms` ≤ budget; mutants (server-thread wait restored; fine-read task unbudgeted; direct path waits) bite; reviewer PASS

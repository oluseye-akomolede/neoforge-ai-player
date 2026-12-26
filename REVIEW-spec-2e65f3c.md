# Spec review: world-query-coarse-to-fine delta at 2e65f3c — CHANGES NEEDED

Reviewer: minecraft-reviewer. Row `qitem-20261226030215-9e1e70cd6ae78368`
(world_query run 11 spec delta, lead design call A + B1; delta only, no code).

Read at `2e65f3c` (`2e65f3c6f6f1cd0b0e652fa0576e7c64d494c94c`, parent `fd6b1e8`)
in a detached worktree `/tmp/rev-2e65f3c-mine` (the review branch does not carry
the change dir). `git show --stat 2e65f3c`: 4 files, +184 lines —
`specs/api-http/spec.md` (+49), `specs/bot-behaviors/spec.md` (+31),
`design.md` (+94, §12f), `tasks.md` (+10, section 10).
`openspec validate world-query-coarse-to-fine --strict` -> "Change
'world-query-coarse-to-fine' is valid", rc 0; `--all --strict` -> 38 passed,
7 failed of 45 (baseline, same as at fd6b1e8).

## Blockers

### B1 — accounting: `walks_expired` is pinned two ways, and the scenario names a state its own GIVEN excludes

`specs/api-http/spec.md:113-116`, bullet "Accounting counts every walk once":

> a walk whose worker produced an Outcome is recorded once in `walk_ms`, whether the handler read it or not (the handler can no longer time out before the walk's answer exists; **an expired walk with no per-walk record is counted in `walks_expired`**).

`specs/api-http/spec.md:135-141`, scenario "Every walk is accounted once":

> - **GIVEN** a walk whose worker completed with an Outcome
> - **WHEN** the accounting window flushes
> - **THEN** `walk_ms` includes exactly that walk's wall time once, independent of whether the handler read the Outcome; **a walk that was expired before any Outcome was recorded increments `walks_expired` instead**

- "expired before any Outcome was recorded" is a walk whose worker has NOT produced an Outcome. The scenario's GIVEN is a walk whose worker HAS completed with an Outcome. The THEN's second clause is about the complement of its GIVEN, and its "instead" reads as "in place of the `walk_ms` record" — inviting the illegal reading that a walk with a record is not also counted, or that the second clause fires for the GIVEN walk.
- The bullet defines the counter negatively ("with no per-walk record"), not by a walk state. With completion-time recording (`design.md` §12f.3 at :1265, :1272-1276; `tasks.md` 10.6 at :92), the only walk without a completion record is one still running when the handler deadline passed. Read literally the bullet counts that walk in `walks_expired` immediately, whether or not the worker later completes; the scenario counts it only if it is never recorded. A walk expired at T whose worker completes at T+5 ms falls through both clauses: it is not "expired before any Outcome was recorded", and its Outcome was never read by the handler.
- A builder cannot write the failing-first test for 10.6 against two readings. Pin one, and write it as a partition: every walk is counted in `walk_ms` exactly once at worker completion (when it completes) and, if the handler deadline passed while it had no Outcome at that instant, exactly once in `walks_expired` — a walk can be in both (expired, then completed; each once) and the second count is never taken twice. Say whether expiry is evaluated once, at the deadline. Move the parenthetical root-cause clause "(the handler can no longer time out before the walk's answer exists…)" to design §12f.3 or cut it: it is not a requirement.
- `design.md:1275` repeats the same "increments `walks_expired` instead" wording (after :1272-1274, which say the worker records at completion independent of the handler), and R-12f.2 at `:1287-1289` repeats the bullet. Fix all three together.

### B2 — the new "one fine task per shell" bullet and scenario contradict the per-cell batch requirement in the same delta file, which is not rewritten or marked

`specs/bot-behaviors/spec.md:220-226`, new bullet "Loaded chunks are read live, one batched fine task per shell" (added inside the existing ADDED requirement "World Query Never Loads a Chunk …" at `:189`):

> All of a shell's live fine cells go on **one batched fine task that one tick drains**: **one task per shell, not one task per cell**. A batch is capped at 1024 cells; when the per-tick budget runs out **mid-batch**, the remainder carries to the next tick and each carried-over batch is counted (`fine_batch_carry`).

`specs/bot-behaviors/spec.md:282-287`, new scenario "One batched fine task per shell for loaded chunks":

> **WHEN** a shell has several live fine cells in loaded chunks / **THEN** the shell posts **at most one fine-read task**, drained by the tick under the shared per-tick budget; when the budget runs out mid-batch the rest carries to the next tick and `fine_batch_carry` counts the carry-over

Against the pre-existing requirement in the same file, "A Walk Does Not Re-Queue Built Cubes, Drains at the Budget, and Ends With Its Caller" (`:571` heading; body `:583-587`):

> A candidate cell's fine reads SHALL be posted as **one batch** to the server thread and the tick SHALL drain as many reads as fit in the per-tick budget (`FINE_READ_MS_PER_TICK = 2` ms) — reads per tick are bounded by the budget, never by a count of 1 — **resuming a batch that hits the budget from the position reached**.

and its scenario `:606-614` "A cell's fine reads drain at the 2 ms budget, not one per tick":

> **WHEN** a candidate 8³ cell has 512 candidate positions and the walk **posts them as the cell's batch** / **THEN** the tick's drain runs the cell's reads until the 2 ms budget is spent (all 512 in one tick when they fit) and returns the answers in one reply to the worker; … **a batch that hits the budget resumes next tick from the position reached**

Three disagreements, with no MODIFIED delta acknowledging any of them:

1. **Unit of the task.** Old: one batch per candidate cell (up to 512 positions = 512 cells). New: one task per shell, up to 1024 cells, "one task per shell, not one task per cell". The old sentence and scenario are neither rewritten nor marked. The delta must replace the per-cell text (a MODIFIED delta for that requirement, or strike the old sentence and scenario in the same change), not sit beside it.
2. **Drain length.** Old: a batch that hits the 2 ms budget resumes next tick from the position reached; all 512 run in one tick "when they fit". New: one batched fine task "that one tick drains" — a 1024-cell batch at 2 ms will never be drained by one tick, so the clause contradicts its own next sentence ("when the per-tick budget runs out mid-batch, the remainder carries"). Drop "that one tick drains" or replace it with the carry rule: the task is drained over one or more ticks under the 2 ms shared budget; a partial drain carries the rest.
3. **`fine_batch_carry` counts what.** The old text names no counter for a resume. New: "each carried-over batch is counted". A 1024-cell shell batch can carry several times; state the unit (carry events, or batches that carried) and pin one scenario's expected value, or the code and the test will disagree on the number.

The api-http MODIFIED Thread Safety text (`specs/api-http/spec.md:48`, unchanged by this delta) still says the only server-thread work is "its fine-read tasks" — not a blocker, but if the per-shell task lands, that sentence should not keep an unspecified unit.

## What is sound in the delta (keep it in the next round)

- **Root cause A is right, and the "one clock" shape is right.** `design.md` §12f.1 (`:1212-1234`): the walk's bound clock is `w0 = System.nanoTime()` on the worker (`QueryEngine.start`) and `t0 = clock.nanoTime()` on the worker again in `CoarseQuery.run`, while the handler awaits after the `server.execute` hop. Verified at `fd6b1e8`: `HttpApiServer.awaitAndAnswerWorldQuery` waits `walk.future().get(WORLD_QUERY_CAP_MS, …)` (:2411) after `issueWorldQuery` returned; `issueWorldQuery` (:2468-2486) awaits `issued.get(WORLD_QUERY_CAP_MS, …)` (:2486) with the walk submitted on the issuing task (:2480), so W >= H. Taking the bound origin on the issuing thread and waiting start + bound + grace on one clock is a consistent fix.
- **The grace vs the single configured value.** `specs/api-http/spec.md:106-107` says the 50 ms `WALK_OUTCOME_GRACE_MS` is "on top of the single configured api-http timeout value `WORLD_QUERY_CAP_MS`". The live api-http requirement "Timeouts MUST be bounded and reported" (`openspec/specs/api-http/spec.md:484-520`; scenario "The bound is one configured value" at :516-520: "no handler MUST define its own independent timeout constant") is the requirement this delta has to carve against explicitly, because a second constant is being added. Make that carve a sentence in the requirement rather than a parenthetical, and say whether the grace is a constant or configured.
- **Saved columns on the worker (B1) is a coherent behaviour requirement** (`specs/bot-behaviors/spec.md:212-219`, bullet "Saved columns are answered on the worker"): off-thread `ChunkStorage.read` path (the one ghost load already uses, `:200-206`), coarse and fine checks on the worker, no fine-read task posted for those cells, hit `"source": "saved"`, never-generated finished-empty. It sits beside the existing "Saved data may be stale" bullet (`:227-233`) without contradicting it.
- **The accounting mechanism is right.** Recording at worker completion instead of only on the handler success branch (`HttpApiServer.java:2420-2424` at `fd6b1e8`; `DirectQuery.answer()` at `WorldQueryService.java:1628`) is the right way to settle run 10's 8-vs-1. My run-10 N1 stays as stated: `Outcome.walkNs` is worker wall time (`System.nanoTime() - w0`), not clamped to the bound, so direct-path walks are not excluded by the 50 ms argument. `design.md:1271` now says so.
- The `design.md` §12f code cites resolve at `fd6b1e8` (`QueryEngine` 137/313/375/381/383, `CoarseQuery` 319-321/383-398, `HttpApiServer` 130/2386/2404/2411/2416/2428/2438/2440/2498, `WorldQueryStore` 913); `design.md:763` and `:1158` resolve for `GhostSource.ColumnStore.request` and `retryErrored`.
- `tasks.md` section 10 splits 10.1 (spec, ticked) from 10.2-10.7 (open); 10.2's five cases are the right failing-first set for A + B1, and 10.7 names the intended mutants.

## Notes (non-blocking)

- N1 — `specs/api-http/spec.md:105-109`: "The walk's own bounded answer … therefore always reaches the handler as a 200, never a 503". A handler starved past the 50 ms grace still times out; the scenario at `:117-124` already says "within the handler's wait". Say "whenever the handler wakes by its deadline", not "always".
- N2 — `specs/api-http/spec.md:127-133`: the 503 scenario's GIVEN says "the server thread is stalled and the walk cannot finish or reach its bound before the handler's deadline". With one clock these are different failures: the walk's own bound check runs on its worker, so a stalled server thread does not stop it reaching its bound; a stall stops the fine-read drain. Split the scenario into (a) walk bound reached -> 200 pending shell, (b) handler deadline passed before the walk produced an Outcome -> 503 + cancel.
- N3 — `specs/bot-behaviors/spec.md:585-587` pins reads per tick as bounded by `FINE_READ_MS_PER_TICK` "alone, never by a count of 1". The new 1024-cell cap is a task-size cap, not a per-tick read bound; the new bullet should say so, or a reader sees a count limit in the same file as "never by a count".
- N4 — `specs/api-http/spec.md` carries two `## MODIFIED Requirements` headers (`:1`, `:45`); pre-existing, not introduced by this rev; `--strict` accepts it. No action.
- N5 — the saved-columns bullet (`:212-219`) says the walk's saved read uses "the same off-thread `ChunkStorage.read` path the ghost load uses". `design.md` §12f.2 (`:1246-1251`) names `GhostSource.ColumnStore`; `design.md:763` is `ColumnStore.request(cx, cz, targets)`. Make sure the "walk reads saved data itself" wording does not read as the walk calling the server-thread `ColumnStore` API directly — the ColumnStore is tick-owned, so say whether the walk's worker reads through the same `ChunkStorage.read` and feeds the ColumnStore, or the ColumnStore is extended with an off-thread read the walk calls. This is a design ambiguity for the builder, not a blocker beyond B1/B2.

## How to reply

Reply with the two blocker fixes (the rewritten/ MODIFIED text for `specs/api-http/spec.md:113-116` + `:135-141` + `design.md:1274-1275`, and for the per-cell batch requirement and scenario at `specs/bot-behaviors/spec.md:583-587`, `:606-614` plus the new bullet `:220-226` and scenario `:282-287`), and I re-check at the new sha. No code round starts until the delta reads consistently.

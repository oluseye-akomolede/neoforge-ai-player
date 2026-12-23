# Review: world_query run 8 spec delta at 76daa43 (round 2)

- **Rev:** 76daa43 (`spec(world-query): run 8 delta round 2 — state retry constants, settle unreadable after cap, log read-error cause, real requeue reasons`), branch `minecraft-wt-deepseek`.
- **Range:** `7c0293f..76daa43`, 3 files, +141/−68: `design.md` §12d, `specs/bot-behaviors/spec.md` (requirement + 3 scenarios at `:469-512`), `tasks.md` section 8. Spec-only; no code, no live spec.
- **Verdict:** PASS (B1 and B2 closed; N1–N3 closed). Two non-blocking notes.

Validation, in a detached worktree at 76daa43:

- `openspec validate world-query-coarse-to-fine --strict`: `Change 'world-query-coarse-to-fine' is valid`, rc 0.
- `openspec validate --all --strict`: 38 passed, 7 failed, 45 items (the baseline).

## Round-1 blockers closed

- **B1 (retry constants unnamed) — fixed.** `COLUMN_RETRY_TICKS = 100` and `MAX_COLUMN_READ_ATTEMPTS = 3` now carry values in the design (§12d "Retry" bullet), the requirement (`specs/bot-behaviors/spec.md:475-476`) and both scenarios (`:489`, `:502-503`), and in tasks 8.1–8.2. The cap scenario asserts spacing ≥ 100 and reads ≤ 3 against those numbers.
- **B2 (`cubes_requeued` by reason) — fixed.** The four reasons now name the code's real call sites, and each resolves at the rev: `dirty` `WorldQueryStore.java:250` (`cube()` on dirty entry), `walk-requested` `:242` (new key), `:269` (target union), `:539` (`applyQueueRequests` entry), `:749` (the union there), `unknown-landed` `:713` (`requeueUnknownSliced`), `re-verify` `:273` (`cube()` stale). A first build is explicitly excluded from `cubes_requeued` and counted separately as `cubes_first_built`. The run-8 churn is now countable: an errored column's cube is re-queued under `re-verify` (`:273`) or `walk-requested`, and the errored read itself shows in `column_read_errors`.
- **N1 (priority_builds had no mechanism) — closed.** The requirement now says "while a query is pending, the cubes its walk asks for SHALL be built from a priority queue before background cubes" (`:484-485`), with a scenario (`:508-514`) and design mechanism (a separate priority queue drained first; `priority_builds` counts cubes built from it).
- **N2 (`:148` cited twice) — fixed.** The root-cause cite is now `:147` for the `compareAndSet` (`design.md:691-692`); at the rev `GhostSource.java:147` is the `compareAndSet`/return and `:148` is `pendingCount.incrementAndGet()`.
- **N3 (`other_ms` defined twice) — fixed.** It is now "the residual of the window identity already defined above (nothing new is measured into it)" (`design.md:735-737`, requirement bullet `:769-772`).

## Lead asks 18:04Z

- **Errored read records exception class and message, logged once per distinct cause, counted `column_read_errors`** — present in the requirement (`:473-474`), the first scenario (`:492-494`) and design §12d.
- **After `MAX_COLUMN_READ_ATTEMPTS` the column is UNREADABLE (terminal, not PENDING), never re-requested, holding cube not pending and finishes, shell answer carries the unreadable count** — present in the requirement (`:477-485`), the cap scenario (`:498-506`) and design ("Settle after the cap", `:705-720`). The cap scenario keeps the existing "unknown, never created" semantics distinct: an unreadable column no longer makes the cube pending.

## Non-blocking (N4–N5)

- **N4 — `walk-requested` is overloaded across two different counters.** Design `:729-735` lists `walk-requested` as one of the four `cubes_requeued` reasons AND says "A first build is `walk-requested` … counted separately as `cubes_first_built`; only a `queue()` call on a key that was already built increments `cubes_requeued`". As written a reader can take `walk-requested` to count first builds too. The rule is clear enough (first build → `cubes_first_built` only), but say so in the requirement sentence: "`walk-requested` counts only re-queues of already-built cubes; a first build is `cubes_first_built`." Same for `applyQueueRequests` `:749`, which queues a key that may be new (in-progress restart) — classify it by whether the key was already built.
- **N5 — the R64 shell size and the timing claim are unpinned.** "A 64 shell is 54 cubes" (`design.md:744-745`) and "answers within a few seconds" (`:745`, scenario `:511`) are stated but no constant or measurement backs them at this rev; the task 8.5 test ("~1700 cubes … within N ticks") leaves N and the shell's cube count open. State where 54 comes from (the shell's cube set for R64 at the build's cube-size) or drop the number; give the test a bound it can assert against the budget (`BUILD_MS_PER_TICK`).

## Verified at 76daa43

- `git diff --name-only 2440bfc..76daa43`: only the three change files (spec-only round).
- `grep -rn "priority_builds\|cubes_requeued\|column_read_errors\|UNREADABLE" --include=*.java src/`: no hits (rc 1) — as expected, this round is delta text only; the code comes next.
- All call-site cites (`:242`, `:250`, `:269`, `:273`, `:539`, `:713`, `:749`) and `GhostSource.java:147` resolve at the rev.
- No duplicate requirement title; the new requirement is at `:469`, the three scenarios at `:488-512`.
- The stale `design.md:157` "the LRU" word remains from round 7 (non-blocking, wording only).

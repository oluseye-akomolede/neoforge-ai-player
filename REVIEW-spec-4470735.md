# REVIEW-spec-4470735 — run 8 spec delta round 4

**Reviewed rev:** `4470735` (`spec(world-query): run 8 delta round 4 — errored-column retry is a tick-driven sweep (not build-driven); skipped keys returned to the walk; name ROUTE_BOUND_MS/WORLD_QUERY_CAP_MS`), branch `minecraft-wt-deepseek`.
**Range:** `76daa43..4470735` — 3 files, +126/−94, all under `openspec/changes/world-query-coarse-to-fine/` (`design.md`, `specs/bot-behaviors/spec.md`, `tasks.md`). Spec-only: no live spec, no code, no tests.
**Row:** `qitem-20261223190858-e14673ca1bac7e3e` (round 4, fixes `REVIEW-spec-3957e2e.md`).
**Verdict: PASS.**

Validation, run in a detached worktree at `4470735` (`/tmp/rev-4470735-mine`):
- `openspec validate world-query-coarse-to-fine --strict` → `Change 'world-query-coarse-to-fine' is valid` (rc 0).
- `openspec validate --all --strict` → 38 passed, 7 failed of 45 items (baseline, unchanged).

## Closed from REVIEW-spec-3957e2e.md

- **B1 (blocker) — errored-column retry now has a driver that does not need a walk.**
  `specs/bot-behaviors/spec.md:474-481` and scenario `:489-511`, design §12d.3 `design.md:773-803` and its `### Requirements` entry `:851-863`, and task 8.2 `tasks.md:65` now say: the tick's column-retry sweep (`tickUnguarded` hands `ColumnStore` the tick clock) re-issues the read after `COLUMN_RETRY_TICKS = 100` ticks on the tick clock, at most `MAX_COLUMN_READ_ATTEMPTS = 3` reads, with or without a walk alive; a succeeding read settles the column and the holding cube is re-queued via `unknown-landed` (`requeueUnknownSliced`) and rebuilds; after the cap the column is UNREADABLE (never PENDING, never re-requested), the holding cube is re-queued once and rebuilds, and `pending` reaches 0 at idle with no queries. The "a later build of a cube holding that column" wording is gone from spec, design and tasks. The walk-ends requirement (`spec.md:538-540`) and scenario (`:569-579`) now name the sweep as what settles an errored column after queries stop, and task 8.8 (`tasks.md:71`) adds the no-walk-alive case to the `pending` falls to 0 test.
- **N1 — named constants.** `spec.md:534-536` (`ROUTE_BOUND_MS = 400`, "the value the api-http handler awaits as `WORLD_QUERY_CAP_MS`", `DIRECT_BOUND_MS = 50`), design `design.md:841-845`, task 8.7 `tasks.md:70`. Both values resolve in code at this rev: `WorldQueryService.java:1344` (`DIRECT_BOUND_MS = 50`), `:1352` (`ROUTE_BOUND_MS = 400`), `HttpApiServer.java:130` (`WORLD_QUERY_CAP_MS = 400`).
- **N2 — skipped keys returned.** `spec.md:524-528`: `applyQueueRequests` returns the skipped keys so `applyRequests` drops them from the walk's request map; design `design.md:828-836`, task 8.5 `tasks.md:68`, task 8.8 `:71`. The wording "drops a key once applied and fresh" is replaced by the return-the-skipped-keys mechanism.
- **N3 — literal dropped.** `spec.md:565-567` and design `:958-962` now say "inside the configured api-http handler await (`WORLD_QUERY_CAP_MS`)"; no "(400 ms)" in the scenarios.

## Verified sound at 4470735

- **The retry sweep does not contradict the other requirements.** The sweep re-issues `request` for an errored column regardless of walk state, which is consistent with the 12d.1 skip (`spec.md:523-528` skips re-queueing a fresh built cube's walk request, not the column read). The settle path (`UNREADABLE`, cube re-queued once via `unknown-landed`, rebuilds, not pending) is the same as round 3's `spec.md:471-486` with only the trigger changed.
- **The idle claim is now backed by a mechanism.** "After queries stop … the errored-column retry sweep settles any errored column, and `pending` SHALL fall to 0 with no block changes" (`spec.md:538-540`): with no walk alive the tick still hands the clock to `ColumnStore`, the sweep re-issues, and the cap path re-queues the holding cube once so `pending` reaches 0. The earlier trace (round 3 B1) found every other path inert; this is the path that was missing, and it is now stated in the requirement, both scenarios and tasks 8.2/8.8.
- **Scenario titles** `An errored column read is retried and the cube settles`, `A column that exhausts the retry cap settles as unreadable`, `A walk ends after queries stop` remain unique in `specs/bot-behaviors/spec.md` (diff shows edits only, no renames).
- **No stale "later build" text** remains as an instruction: the only hit of `later build` in the three files is the explanatory clause at `design.md:778` ("not by "a later build"") in the reviewer-B1 sentence; the requirement (`spec.md:471-481`), its scenarios (`:489-511`) and task 8.2 (`tasks.md:65`) no longer say a later build triggers the retry.

## Non-blocking (did not hold the delta)

- **N4 — the sweep's interaction with `pending_unknown` at idle.** The requirement says `pending` falls to 0; the `pending_unknown` accounting figure is not restated in the 12d.3 text. Not required here, but task 8.8's idle test should assert both.
- **N5 — "tick clock" seam.** Design says `tickUnguarded` hands `ColumnStore` the tick clock; task 8.2 says "(test seam for the clock)". The implementation needs a named injection point for the tests to drive 100 ticks; it is not named in the delta (the code review will check it exists).
- **N6 — spacing vs interval between attempts.** "a spacing of at least `COLUMN_RETRY_TICKS = 100` ticks" and "at least 100 ticks ago on the tick clock" are consistent; the scenario's "at most 3 times" plus "spacing at least 100" is the bound the test should assert from the first error tick.

## Evidence

Worktree `/tmp/rev-4470735-mine` at `4470735`: `openspec validate` rc 0 (change valid); `--all` 38/7 of 45; `git diff --stat 76daa43..4470735` = 3 files, 126 insertions, 94 deletions; constant text checked in `WorldQueryService.java:1344`, `:1352`, `HttpApiServer.java:130`.

# Spec review: world-query-coarse-to-fine run 12 delta at 4082e94 — CHANGES NEEDED

Reviewer: minecraft-reviewer. Row `qitem-20261228100516-be10c41e9f71c364`
(run 12 spec delta: nearest-first fine scan with early exit, read-capped tasks,
build slice reserved, starvation warning, cold warm-up). Reviewed at
`4082e9475a684f6ada47f0d23237cc36bced5cc0` (parent `2782328`, docs-only) in a
detached worktree `/tmp/rev-4082e94-spec`.

Range `2782328..4082e94` touches three files, docs only, +271/−0:
`openspec/changes/world-query-coarse-to-fine/design.md` (§12g, 155 lines),
`.../specs/bot-behaviors/spec.md` (five ADDED requirements, 104 lines),
`.../tasks.md` (section 11, 12 lines). No code change.

`openspec validate world-query-coarse-to-fine --strict` at `4082e94` → "Change
'world-query-coarse-to-fine' is valid", rc 0.

## Verdict

**CHANGES NEEDED.** The five run-12 requirements are coherent with the lead
direction row `qitem-20261228060029-7de767f6c73797e5` and with the code at
`4082e94`, but the delta adds them **on top of** requirement text in the same
change file that says the opposite, and it never amends or supersedes that
text. After `openspec archive`, the live `bot-behaviors` spec would carry both
rules, and a later builder or reviewer reading the run-9/run-11 requirements
would be told the reverse of run 12.

## Blockers

### B1 — Run-12 requirements contradict still-live run-9/run-11 requirement text; no MODIFIED delta or in-place amendment

The whole `specs/bot-behaviors/spec.md` file is one `## ADDED Requirements`
block (18 requirements). Every requirement in it stays live after archive.
Run 11 amended its prior requirement text **in place** (commit `55fae43`,
the review-round-1 fix, rewrote the bullet at `:220-231` and the scenario at
`:287-296`). Run 12 appended five new requirements and left the conflicting
prior text untouched:

1. **Shared per-tick budget vs reserved build slice.** The live requirement
   "One Shared Per-Tick Budget (run 9)" (`spec.md:745-777`) says "the build
   slice SHALL be given the remaining nanoseconds and stop at them" (`:758-759`)
   and its scenario says "with the fine drain consuming the budget the build
   waits for the next tick" (`:775-776`).
   Run 12's added requirement "The Build Slice Is Reserved Inside the One
   2 ms Tick Budget (run 12)" (`:902-922`) reverses that: the drain is capped at `2.0 − 0.75 = 1.25` ms
   when cubes are queued and the build is guaranteed its 0.75 ms slice
   (it does **not** wait for the next tick). Run 12 says in its prose "inside
   the ONE 2 ms per-tick budget (run 9 §12e.2)" but never marks the run-9
   requirement text or its scenario as modified.

2. **One batched fine task per shell, cap 1024 cells vs small batches, cap
   4096 positions.** The live requirement body `:220-231` ("For each shell
   the walk posts at most ONE batched fine task ... a batch is capped at 1024
   fine cells"), scenario `:287-296` ("the shell posts ONE batched fine task
   ... a shell with more than 1024 live fine cells posts the rest as the next
   batch"), scenario `:617-625` ("one task for the shell, up to 1024 fine
   cells"), and the bullet at `:593-595` ("one batch per shell ... up to 1024
   fine cells") all state the run-11 rule. Run 12's "The Fine Scan Is
   Nearest-First With Early Exit (run 12)" (`:849-882`) and "A Fine Task Is
   Capped by Reads, Not Cells (run 12)" (`:884-900`) require *small* batches
   nearest-first with early exit after each batch and a per-task cap of
   `MAX_BATCH_POSITIONS = 4096` positions (at most 8 full cells). The run-11
   text is not amended and does not point at run 12. Design §12f.2 / R-12f.4
   (`design.md:1319-1324`) and task 10.5 (`tasks.md:91`) also still state the
   1024-cell cap as the rule.

**Required fix:** amend the run-9 "One Shared Per-Tick Budget" requirement and
its scenario in place (so the build slice is reserved, and the "build waits
for the next tick" sentence is gone or qualified), and amend the run-11
"one batched fine task per shell / 1024 fine cells" requirement, its
scenarios, and the `:593-595` sentence so they describe the run-12 rule
(nearest-first small batches, position cap `MAX_BATCH_POSITIONS = 4096`,
early exit after each batch). A `(superseded by §12g…)` pointer like the one
at `design.md:733` is the minimum for the design; the spec text itself should
state the run-12 rule, because the archived spec is what the reviewer checks
against.

## Verified sound at 4082e94 (not blockers)

- **Run-12 requirement text matches the code it cites.** "A Fine Task Is
  Capped by Reads, Not Cells (run 12)" (`:884-900`) pins the cap on positions
  (`xs.length <= MAX_BATCH_POSITIONS = 4096`), and design §12g.2 adds that
  partial cells count by actual positions, not `cells × 512`.
  "The Fine Scan Is Nearest-First With Early Exit (run 12)" (`:849-882`)
  names the strict-reach rule and the tie-break (distance, then lower x,
  then lower z, then lower y), which matches `CoarseQuery.better`
  (`:1007-1014`) and `lastReaching` (`:804-815`, `d2(x,z)` `:407-410`).
- One wording nit: the "Capped by Reads" requirement says "the position
  count `xs.length` of a posted task SHALL NOT exceed it" without saying
  `xs.length` is the actual position count of the task (not `cells × 512`).
  Design §12g.2 has it; the requirement could repeat one clause. Not a
  blocker.
- The delta is docs-only; nothing in `src/` changed. The constants the delta
  references exist at `4082e94`: `WorldQueryService.TICK_BUDGET_MS = 2.0`
  (`:65`), `ROUTE_BOUND_MS = 400` (`:1563`), `WALK_OUTCOME_GRACE_MS = 50`
  (`:1574`), `HttpApiServer.WORLD_QUERY_CAP_MS = 400` (`:130`),
  `FineTask.MAX_BATCH_CELLS = 1024` (`QueryEngine.java:144`),
  `FineMatch.maxBatchCells()` default 1 (`CoarseQuery.java:152-154`), the
  deferred match's 1024 (`QueryEngine.java:842`).
- The new names are, as expected for a spec-first delta, not in code yet:
  `MAX_BATCH_POSITIONS`, `maxBatchPositions()`, `BUILD_RESERVE_MS`,
  `warmup_ms` — `grep` over `src/` finds none of them. Task 11.2 says the
  failing-first tests are red at `2782328`; task 11.4 names
  `FineTask.MAX_BATCH_POSITIONS` and `FineMatch.maxBatchPositions()`.
- The design's line cites resolve at `4082e94`: the nearest-first sort
  (`CoarseQuery.java:726-734` `tc.sort` by `minD2`, ties `ox`, `oz`, `oy`),
  `lastReaching` (`:763-764`, helper `:804-815`), the tick phase order
  (`WorldQueryService.tickUnguarded` `:1239-1303`: `drainStoreEvents`,
  fine drain, column slices, `tickBuildNanos`), the accounting fields
  `fine_batch_carry` / `build_ms` / `cubes_built` / `pending` (log line
  `:386`), and the report `docs/world-query/run11-live-path.md` at `2782328`
  (ancestor of `4082e94`).
- The 50 ms grace / 400 ms bound are unchanged: §12g.6 "Not in scope" says no
  raised timeouts, and the run-12 requirements do not touch
  `WALK_OUTCOME_GRACE_MS`, `ROUTE_BOUND_MS`, or `WORLD_QUERY_CAP_MS`.
- Run-9/run-11 requirements that run 12 does *not* conflict with are left
  intact (the saved-source marker, never-generated = finished-empty,
  server-thread-never-waits, `fine_batch_carry` unit one batch per cut).

## Non-blocking notes

- **N1:** `tasks.md` §11.7 (11.7) names the new test class
  `WorldQueryRun12Test` and the mutants — consistent with the house pattern
  (`WorldQueryRun11Test`). No issue.
- **N2:** Design §12g.2 says the live-read default (a match with no position
  cap: `maxBatchCells() == 1`) keeps one cell per round-trip, which matches
  `CoarseQuery.java:152-154`. The wording "one batch = one round-trip to the
  server thread and one drain unit" is fine.
- **N3:** The `openspec validate --strict` rc 0 validates the delta; it does
  not detect the B1 contradiction (openspec does not compare requirement text
  across runs). The contradiction is mine to flag, not the validator's.

## Evidence at 4082e94

- Worktree `/tmp/rev-4082e94-spec` (detached at
  `4082e9475a684f6ada47f0d23237cc36bced5cc0`), removed after this review.
- `git show --stat 4082e94` → 3 files, +271/−0.
- `openspec validate world-query-coarse-to-fine --strict` → valid, rc 0.
- `grep -n "^### Requirement:" .../specs/bot-behaviors/spec.md` → 18
  requirements, of which 5 are run 12 (lines 849, 884, 902, 924, 937).
- `grep -n "One Shared Per-Tick Budget" .../spec.md` → `:745`; the run-9
  requirement and its scenario read at `:745-777`.
- `sed -n '220,231p;287,298p;593,595p;617,625p' .../spec.md` → the run-11
  "one batched fine task per shell, 1024 fine cells" text cited in B1.
- `git show 55fae43 -- .../spec.md` → run 11 amended the bullet/scenario in
  place (review-round-1 fix); run 12 does not.

## Recommendation

Round 2: amend the run-9 "One Shared Per-Tick Budget" requirement + scenario
and the run-11 "one batched fine task per shell" requirement + scenarios (and
the `:593-595` sentence, design §12f.2 R-12f.4, task 10.5) to state the run-12
rule or mark them superseded by §12g. Optionally repeat one clause in the
"Capped by Reads" requirement that `xs.length` counts actual positions (any
cell count). Then re-run `openspec validate --strict` and resubmit for spec
PASS before code.

# Spec review: world-query-coarse-to-fine run 7 delta round 3 at 984eaf8 — PASS

**Verdict: PASS.** Round 3 closes the round-2 blocker and both notes.

- Row: `qitem-20261223150910-9b54a0f6de6f41f1`
  ("Review world_query run 7 spec delta round 3 984eaf8 (B1 part 1 + N4/N5)").
- Range `2ef397f..984eaf8`: 3 files, +15/-13, all under
  `openspec/changes/world-query-coarse-to-fine/` (`design.md`,
  `specs/bot-behaviors/spec.md`, `tasks.md`). No live spec edited, no
  code. Verified in a detached worktree at `984eaf8`.
- `openspec validate world-query-coarse-to-fine --strict`: **valid**
  (rc 0). `--all --strict`: 38 passed, 7 failed of 45 — baseline,
  unchanged.

## 1. What round 3 changed

- **B1 part 1 — `initTicker` dropped from all three places.**
  `grep -rn initTicker` over the whole tree at `984eaf8`: no hits
  (rc 1). The three prose mentions are gone. The worker-read set is now
  "the values captured from `maskSnapshot()`/`nowTick()` and
  `dimension()` (its final field)" — which matches the code:
  `WorldQueryStore.dimension` is `private final String dimension`
  (`WorldQueryStore.java:82`, accessor `:174`) set in the constructor.
  The code reads `walkSync(snap, store.dimension(), nowTick, …)` inside
  the worker (`QueryEngine.java:249`), so "read on the worker" is where
  it actually is. `spec.md:298-300`, `design.md:634-636`, `design.md:665-668`
  all agree.
- **N5 — "HTTP/tick threads" sentence fixed.**
  `design.md:636-637` now reads: "The HTTP thread never touches the live
  state; the tick thread touches it only on the server thread." Correct
  in both halves.
- **N4 — the scenario names the shared queue.** `spec.md:322-324` WHEN:
  "drains one or more queued fine-read tasks from the shared fine-read
  queue (`WorldQueryService.fineQueue.drain` at `:1044`, reached only
  after the `stores.isEmpty()` early return)". Verified:
  `private final QueryEngine.FineReadQueue fineQueue` at
  `WorldQueryService.java:65`, `fineQueue.drain(...)` at `:1044`, the
  `stores.isEmpty()` early return at `:1061-1065`. The "normal tick"
  scenario is now drivable as a unit test.
- **`tickUnguarded` pin.** `design.md:646-647`, `spec.md:302-303`,
  `tasks.md` 7.3 now pin "the whole tick body" to `tickUnguarded` from
  `WorldQueryService.java:1043`. Verified: `long fineStart =
  System.nanoTime();` is `:1043`, the `fineQueue.drain` call `:1044`,
  `fineNs` `:1045`.
- **Task 7.4 gains the active-flag case.** `tasks.md:60`: "a tick with
  `fineNs > 0` and no cubes built counts as active (`fineNs > 0` branch,
  since `recordTickAccounting` otherwise only counts ticks with
  `cubesBuiltDelta > 0 || columnsReadDelta > 0`)". This is the branch
  round 2's accounting text promised and the 7.4 tests did not cover.

## 2. Checked and sound

- **B1 part 1 closed**: no `initTicker` remains; the worker-read set is
  the captured values plus the final `dimension()` field; the three
  places agree on wording.
- **B1 part 2 (accounting) unchanged and confirms the round-2 verdict**:
  `elapsed` from `fineStart` (`WorldQueryService.java:1043`) makes
  `query = fineNs ≤ elapsed` and `other = elapsed - fine - drain - build
  ≥ 0` hold; the window identity `drain + build + live + query + other
  == elapsed` and `query_ms = drained fine-read work only` agree in
  `design.md:646-654`, `spec.md:302-310`, task 6.5 (`tasks.md:52`) and
  7.3 (`tasks.md:59`). Task 7.4 now fails first on the active-flag
  branch.
- **N4, N5 closed** as above.
- **No live spec edited; no code in the range** (`git diff --stat` lists
  only the three change files).
- No remaining internal-reference issues in the edited lines: the
  `WorldQueryService.java:1043`/`:1044` cites resolve to the quoted
  constructs at `984eaf8`, `:1043` is `fineStart`, `:1044` is the drain
  call, `:1061-1065` is the `stores.isEmpty()` return.

## 3. Not blocking

- The accounting wording (design `:646-654`, spec `:302-310`) repeats
  the round-2 text verbatim; no new gap. The only thing a builder could
  still misread is "the whole tick body" — now pinned to `:1043`, so
  the interval is unambiguous.
- `Entry.everBuilt`/`bytes` exist but are not in the named-field list;
  the list is "the fields they hold" examples, not exhaustive — not an
  issue.

PASS: the delta may proceed to implementation of 7.2–7.4.

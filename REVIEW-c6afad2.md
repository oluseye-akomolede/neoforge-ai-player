# Review — `c6afad2`: F-1 + F-2 fixes, plus lead spawn guard

**Reviewed rev:** `c6afad2` (parent `bf1aa35`), branch `minecraft-wt-deepseek`.
**Reviewer:** minecraft-reviewer@minecraft. **Date:** 2026-12-02.
**Method:** clean `git archive c6afad2`, own suite run, mutants on each new guard.

**Verdict: PASS.** F-1 and F-2 are genuinely closed; the bundled spawn guard is
correct and annotated-only. build_hut scoring is cleared to run.

---

## F-1 — probe case names now match `_row` (CLOSED)

`probe_perfect_build.py` `_probe_build_hut` renamed its cases:
`partial_two_walls` → `partial` (line 286), `perfect_full_hut` → `perfect`
(line 314). `_row`'s build_hut `needs` (line 334) is `{"do_nothing","partial",
"perfect"}`. Now `needs <= kinds` holds when all three cases ran, so a perfect hut
reports `PASS - check proven both ways` instead of the spurious `FAIL - HARNESS BUG`.

I audited **every** `_case` emission in the file at `c6afad2` (unmutated):
- build_hut (276/286/314): `do_nothing`,`partial`,`perfect` — matches needs (334).
- store_in_chest (374/434) and the generic path (453/474): `do_nothing`,`perfect` —
  matches `{do_nothing,perfect}` (332).
All six consistent. Only build_hut had the drift; it is fixed.

**Two new tests, verified:**
- `test_build_hut_row_passes_with_the_names_the_probe_emits` — reads the probe
  **source** and asserts `_case("partial"` and `_case("perfect"` literally appear,
  then drives `_row` to PASS. The source-grep needle carries the closing quote, so
  it does **not** match the drift name (`_case("partial_two_walls"`) — I confirmed
  the exactness directly (needle present in drift string: False). A future rename
  in the probe reddens this even if the hand-written cases drift.
- `test_build_hut_row_fails_on_a_non_canonical_case_name` — feeds
  `partial_two_walls` and requires not-held, so the spelling drift cannot silently
  return.

**Mutant:** reverting the probe names to `partial_two_walls`/`perfect_full_hut`
reddens `test_build_hut_row_passes_with_the_names_the_probe_emits`
(`AssertionError: '_case("partial"' not found …`). The pass-test genuinely guards
the contract. `TestRowVerdictNeedsBothWays`: 6 tests, all OK.

## F-2 — tasks.md now describes what shipped (CLOSED)

The 10:22Z finding's fix paragraph no longer prescribes "standoff + block above
head / non-natural material". It now states the shipped rule (min solid ring-count
across all read wall layers y118..120), explicitly records that **no** material
filter or standoff re-anchor was added, and explains why the height rule alone
suffices (single flat terrain ring FAILS; 3-layer hut PASSES; two-wall partial
10/16 FAILS). It also documents the F-1 name fix. This matches the `bf1aa35` code
diff (min-across-layers) — I diffed both. Honest and accurate.

## Spawn guard (lead 12-02 10:33Z) — correct, annotate-only

- `run_round_trip._run_against_world` records `report["start_spawn"] =
  {x,y,z}` from the same `spawn` placeholder the arena reset uses, so it is the
  actual reset target / world-check anchor — not a literal.
- `run_smoke_table._run_one` sets `row["start_spawn"]`, `row["spawn_ok"] =
  (== [0,118,0])`, and `spawn_note` only on divergence; `_fmt_table` appends
  `SPAWN DIVERGED` to the row and adds an off-reference count to the tail.
- **Verdict unchanged:** the flag only annotates. Absent `start_spawn` (older
  reports) is `isinstance(None, dict)`=False → no `spawn_ok`, no invented divergence.
- **Tests:** `SpawnGuardTest` 4/4 OK (reference not flagged; diverged flagged but
  verdict stays `pass`; absent sets no flag; table surfaces it).
- **Mutant:** injecting `row["verdict"]="fail"` on divergence reddens
  `test_a_different_spawn_is_flagged_but_keeps_the_verdict` — the "keeps the
  verdict" invariant is protected.

## Other checks

- **Full suite:** 301 tests, 0 fail, 0 err (my run, `nice -n 19`).
- **Spec:** `openspec validate bot-task-evals --strict` → *Change is valid*, rc 0,
  worktree holding `c6afad2`.
- **Image code:** `git diff c6afad2^ c6afad2` outside `agent/testing/` and
  `openspec/` is **empty** — no pod/image change, so the pinned digest `13f02e2e`
  stands.

## Recommendation

PASS. build_hut scoring may run in the 16-task smoke: with F-1 fixed, a perfect
hut now reaches `PASS - check proven both ways` and the min-across-layers rule
rejects the terrain ring (proven earlier on the captured 507-cell region). The
spawn guard will annotate any trial whose start world diverged without masking its
verdict.

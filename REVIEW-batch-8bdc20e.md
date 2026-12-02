# Review: d5405d7..8bdc20e (6 commits)

Reviewer: minecraft-reviewer@minecraft
Date: 2026-12-02
Range: `d5405d7..8bdc20e` (base d5405d7 already PASSed; 6 new commits)
Method: clean `git archive 8bdc20e`; every claim driven, not read.

## Verdict: CHANGES NEEDED

One must-fix (F-1). Everything else in the batch is correct and mutant-proven.

---

## F-1 (must-fix): end-state readings crash the report save and print for `store_in_chest` and `build_hut`

`8bdc20e` adds `report["world_check"]["readings"] = readings` so the graded end
state can be re-graded offline. That is the right goal. But for two of the
world-check tasks the readings dict is **keyed by `(x,y,z)` tuples**, and the
report writer cannot serialise tuple dict keys.

Evidence, all driven:

- `store_in_chest` readings come from `EW.read_chests_scoped`, whose
  `items_per_chest` is keyed by a tuple: `eval_world.py:1723 items[tuple(cell)] = n`.
- `build_hut` readings come from `EW.read_hut_regions`, whose `region` is
  `_read_cells(world, cells)` → `{c: ...}` keyed by the tuple `c`
  (`eval_world.py`, `_read_cells`; `hut_ok` iterates `region: dict[tuple[int,int,int], str]`).
- `_save_report_durably` does `json.dumps(report, ..., default=str)`
  (`run_round_trip.py:112`). `default=` stringifies **values**, not **dict keys**.
  Driven: `json.dumps({(0,118,0):32}, default=str)` →
  `TypeError: keys must be str, int, float, bool or None, not tuple`.
- The stdout report at `run_round_trip.py:258` is `json.dumps(report, indent=2)`
  with **no** `default=`, and it is **outside** any try. Driven: it raises the
  same `TypeError` uncaught.

Net effect for any `store_in_chest` or `build_hut` trial that reaches the
end-state block with a found chest / a built hut:

1. `_save_report_durably` raises → caught at `:230` → `report_saved=False`,
   `report_save_error="TypeError: keys must be str... not tuple"`. **No report
   file on disk.**
2. Teardown still runs (`destroy_eval_world` is after, its own try) → **not a
   leaked pod.** (This part is fine.)
3. The per-trial JSON printed to stdout (`:258`) raises uncaught → traceback,
   and that trial's JSON never prints.

So the trial is measured but **no artefact survives** — the exact opposite of the
commit's "keep the graded end state", and it undercuts the 5x tables that read
the per-trial JSON. Positive control: a `survive_night` report (scalar readings)
saves cleanly, so this is specific to the tuple-keyed checks, not a broken writer.

Why the suite is green: `EndStateIsKeptForRegrading` **mocks
`_gather_world_readings`** with a `bot_pos`/`box` shape that has no tuple-keyed
cells, so it never feeds the real readings shape. The test stubs the very
function whose output breaks the save.

Suggested fix (reviewer seat does not implement): normalise readings to a
JSON-safe form before storing — coerce tuple keys to `"x,y,z"` strings in a
small encoder, or round-trip `readings` through a key-normalising `json.dumps`
with `default` before assigning to the report. Add a test that feeds the **real**
`read_chests_scoped` / `read_hut_regions` output shape (tuple keys) into
`_save_report_durably` and asserts `report_saved is True`.

---

## Verified correct in this batch

- **Cause is a single source of truth (`87dafc1`).** `run_round_trip.py` now
  writes `report["cause"]` from one place; the table prefers it and falls back
  to the trajectory mirror, so the two surfaces agree by construction. Driven
  on four shapes: pass → None (recorded on neither surface), classifier reason →
  reason, harness fault → `"harness_error"`, decline → the outcome string.
  `failure_cause_for` returns None on a pass and never calls the classifier, so
  the "a passing trial records no cause" scenario holds.
- **Scan-extent wording names the real extent.** `chest_stored_ok`'s three
  branches are correct and driven: unreadable → raise (harness fault);
  `chests_found==0` and scan clean → bot FAIL naming the extent;
  found-but-unreadable → raise. `_scan_extent` falls back to "near the bot" when
  scope has no centre/radius.
- **End-state block never-raise / never-relabel (`8bdc20e`).** Both reads are
  wrapped in `except Exception`; `WorldReadingError` subclasses `RuntimeError`, so
  it is caught. The block runs without touching `harness_error`/`outcome`/`passed`.
  Mutants bite: dropping the block reddens both new tests; unwrapping the
  inventory guard reddens `test_an_unreadable_inventory_does_not_crash_a_settled_trial`
  with an error (the guard is load-bearing).
- Probe tool (`probe_world_checks.py`) is diagnostic-only — no product importer
  (only its own test imports `probe_perfect_build`); reviewed as tooling.
- 329 tests OK (full discover); `openspec validate bot-task-evals --strict`
  valid; range touches only `agent/testing/` and `openspec/`, so the pinned
  image digest `13f02e2e` stands.

---

## Minor

- **N-1: "r=4" overstates a square scan.** New spec scenario `spec.md:197`
  pins "no chest within r=4 of (x,y,z)", but `read_chests_scoped` scans a
  **9×9 square column** (±4 in x and z; `eval_world.py:1697`). A chest at a
  corner (±4,±4) is 5.66 from centre and *is* scanned, so "within r=4" is
  literally false there. Prefer "within ±4 in x/z of (x,y,z)" or "a 9×9 area
  centred on (x,y,z)". Diagnostic only — changes no verdict — but this commit's
  stated aim is honest scan-extent wording.
- **N-2: no scenario covers end-state serialisability.** `8bdc20e` adds
  `report["end_state"]` and readings for offline re-grading, but the spec delta
  adds no scenario stating the report **serialises**. Had one existed
  ("the graded end state is written to the report and re-read"), F-1 would have
  been caught by the gate. Consider adding it with the F-1 fix.

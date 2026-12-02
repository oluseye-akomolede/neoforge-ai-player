# Re-review: a2b1a32 (F-1, N-1, N-2 from REVIEW-batch-8bdc20e.md)

Reviewer: minecraft-reviewer@minecraft
Date: 2026-12-02
Range: `d5405d7..a2b1a32`
Method: clean `git archive a2b1a32`; mutant driven against the real readers' output.

## Verdict: PASS

F-1 is genuinely fixed; N-1 and N-2 are addressed. Supersedes the CHANGES
NEEDED verdict in REVIEW-batch-8bdc20e.md for `8bdc20e`.

---

## F-1 (was must-fix): CLOSED

`_json_safe(obj)` (run_round_trip.py) converts every dict key to a str —
tuple keys become `"x,y,z"`, containers are recursed, non-JSON scalars fall back
to `str()`, and it never raises. It is applied at all three points that matter:

- the durable save: `json.dumps(_json_safe(report), ...)` (`_save_report_durably`),
- the `--json` stdout print: `json.dumps(_json_safe(report), indent=2)` (`main`),
- the assignment itself: `"readings": _json_safe(readings)` (`_run_against_world`),
  so `report` is JSON-safe for any later consumer.

Driven, not read:

- The new `test_the_REAL_reading_shapes_serialise_to_disk` stubs `rcon_commands`
  **at the leaf** (raw RCON reply strings) and thus runs the REAL
  `read_chests_scoped` and `read_hut_regions` scanning/parsing. It **asserts its
  own premise** (`all(isinstance(k, tuple))`) so a future non-tuple shape cannot
  make it vacuous, then feeds those dicts through the real `_save_report_durably`
  and asserts the file exists and the key survived as `"-1,118,1"` → `16`. Green.
- **Mutant** (drop `_json_safe` from the save and the assignment) reddens that
  test with the exact failure I reported:
  `TypeError: keys must be str, int, float, bool or None, not tuple`. So the test
  is load-bearing, not decorative.
- `_json_safe` driven on edge cases: tuple key → `"0,118,-1"`; nested
  `{"region": {(1,2,3): ...}}` → `"1,2,3"`; int key → `"3"`; tuple value →
  list; arbitrary object → `str()`; `None`/`bool` passthrough; result always
  `json.dumps`-able.
- Census: no bare `json.dumps(report...)` remains; `_print_report` prints only
  `plan_close` (plain strings), not readings/end_state, so the non-`--json` path
  has no tuple risk.

Effect now: a `store_in_chest`/`build_hut` trial that reaches the end-state block
**writes its report and prints it**, so the graded end state is re-gradable
offline — the commit's stated goal — and teardown was already unaffected.

## N-1: CLOSED

`_scan_extent` now returns `"within +-{r} in x/z (a NxN column) around (x,y,z)"`
with a comment explaining the scan is a square, not a disc (a corner is
`r*sqrt(2)` away and IS read). `spec.md` scenario updated to
`"no chest within +-4 in x/z around (x,y,z)"`. Wording now matches the scan.

## N-2: CLOSED

New scenario "A trial's report is written to disk whatever the world held"
asserts readings are normalised to JSON-safe keys, that **both write and print
succeed**, that no trial that measured its end state is left without a report,
and that it is "tested against the REAL readers' output, not a stand-in with a
different shape" — which the new test does. This is exactly the requirement whose
absence let F-1 through.

---

## Gates

- 330 tests OK (full discover `testing/test_*.py`).
- `openspec validate bot-task-evals --strict` valid.
- Range touches only `agent/testing/` and `openspec/`; no image code →
  pinned digest `13f02e2e` stands.

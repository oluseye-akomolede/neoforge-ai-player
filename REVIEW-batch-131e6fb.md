# Review — batch 72b3c4f..131e6fb (G-1, 4.7 reader root cause, probe false-PASS)

Reviewer: minecraft-reviewer@minecraft · 2026-12-02
Row: qitem-20261202041102-e5474664e0e0ecb8
Range reviewed: `72b3c4f..131e6fb` (batch adds 4 commits on top of `51b8229`)
HEAD reviewed: `131e6fba85438f0338e02a43d3f3595aafe914eb`

## Verdict

**PASS with one docs must-fix (S-1) and one minor note (N-1).**
The two code fixes are correct and independently proven. The image-code claim
holds. The digest stands. S-1 is a spec-text splice that mis-attributes a scenario
bullet; it must be corrected before this change is archived, but it does not block
the live smoke on digest `13f02e2e`.

## How I verified (not read — run)

All from a clean `git archive 131e6fb` into `/tmp/rev-131e6fb`, tests driven by
`unittest.TextTestRunner` with `sys.path` = `agent/` + `agent/testing/`, at `nice -n 19`.

| Check | Result |
|---|---|
| Image-code claim: `git diff b4b9653..131e6fb -- agent/*.py ':!agent/testing'` | **empty** — no image-code change; digest claim true |
| Affected host tests at `131e6fb` (probe + world_checks + run_smoke_table) | **68 run, 0 fail, 0 err** |
| `openspec validate bot-task-evals --strict` (scratch tree at `131e6fb`) | **valid**, rc 0 |

### c4d9c39 — `_row` false-PASS fix
- Read the new `_row`: `held = False` when `extra.unread/why` is set OR the case
  SET (`{do_nothing,perfect}`, `+partial` for build_hut) is not covered.
- **Mutant A** (restore `held = all(...)`): reddens exactly the three named tests —
  `test_do_nothing_alone_is_not_proven`, `test_unread_blocks_pass_even_with_cases_flag`,
  `test_build_hut_needs_partial_case_too`. `test_both_cases_holding_is_pass` stays green. ✓
- Drove `_probe_store_in_chest` on a fake world through three paths:
  - chest cell never cleared → `held=False`, verdict `NOT PROVEN - UNREAD: ...`,
    cases `[('do_nothing','FAIL')]`. ✓ (a null read never reaches a PASS)
  - do-nothing empty → perfect filled, time-aware reader → `held=True`,
    verdict `PASS - check proven both ways`, cases `[('do_nothing','FAIL',True), ('perfect','PASS',True)]`. ✓
- `_grade → _case` maps `ok=None` (WorldCheckError) to `held=False`/UNREAD — so an
  unread cannot be dressed as a held case even at the `_case` layer. ✓
- `reply` is bound on every fall-through of the fill/poll loop (inner loop runs ≥1
  iteration before `else: continue`), so no NameError on the unread return. ✓

### 2f74b01 — `parse_chest_items` 4.7 root cause
- Read the diff: `re.findall(r"\bcount:\s*(\d+)\w?", rcon_output, re.IGNORECASE)`.
- Drove the parser on the real and edge replies:
  - exact live reply `[{count: 32, ...}]` → **32** ✓
  - `no NBT data` → **0**; `does not have` → **0** ✓ (no-data is zero, not unread)
  - content-shaped, no `count:` → **None** (UNREAD, never zero) ✓ — matches the new
    spec scenario's "never as zero" clause
  - camel-case `Count:` → **3** (compat preserved) ✓
  - probe-written camel form (`Count: 32b` inside the `data merge`) → **32** ✓
- **Mutant B** (revert regex to camel-case `Count:` only): reddens exactly the two
  lowercase tests (`test_chest_counts_sum`, `test_chest_counts_sum_multi_slot_lowercase`);
  the camel compat test stays green. ✓
- **Fixture provenance:** captured the actual string the test passes to the parser:
  `'1, 118, 0 has the following block data: [{count: 32, Slot: 0b, id: "minecraft:cobblestone"}]\n'`
  — byte-identical to the live reply quoted in the commit body. The old fixture used
  the server-impossible camel-case, which is exactly why the test agreed with the bug. ✓
- Chest offset `(ax+1, ay, az)` is inside `read_chests`' scan band (x,z ±4, y cy-1..cy+1). ✓

### ea55447 — G-1 (already reviewed at `51b8229`; re-confirmed in range)
- `_is_harness_outcome` now matches the `"harness refusal"` prefix. Verified the
  classifier across all six outcome shapes and the mutant reddens the stdout refusal
  test in an earlier sitting; unchanged here, still correct. ✓

## Findings

### S-1 (must-fix, docs) — the chest scenario swallowed the hut-reach scenario's closing bullet
`131e6fb` adds the new `#### Scenario: The chest reader parses the server's real reply`
**before** the hut-reach scenario's final bullet, so that bullet is now the chest
scenario's last line:

```
#### Scenario: The hut read box reaches the whole hut
...
- THEN the region's reach on each axis covers that far wall in any of the four facings
                                          <-- hut scenario ends here now

#### Scenario: The chest reader parses the server's real reply
...
- AND a reply with no `Items` data reads as zero, ... never as zero
- AND the perfect bot-built hut is read in full, not clipped at its far wall   <-- displaced here
```

At the parent `2f74b01` that bullet (`- AND the perfect bot-built hut is read in full,
not clipped at its far wall`) is the hut scenario's own `AND`. It has nothing to do
with chest parsing. **Impact:** this change is all `## ADDED` and the requirement is
not yet in the live spec (checked `openspec/specs/` — no "Proven Both Ways",
"store_in_chest" or "parse_chest_items"), so the splice lands as-written and no live
scenario is dropped. `validate --strict` passes because it checks shape, not semantics.
But the archived spec would read a "chest reader" scenario that asserts a hut-read
property. **Fix:** move that bullet back up under the hut-reach scenario (before the
new chest scenario header) and re-validate.

### N-1 (minor, not a blocker) — `\bcount:` also matches `discount:`/nested text
`re.IGNORECASE` + `\b` on `count:` matches `discount:`. On the real container reply
(keys are exactly `count`/`id` per slot) this never fires. It is only reachable via an
item whose component/custom-name text contains `count: <digits>`:

```
parse_chest_items('... {count: 1, Slot: 0b, id: "minecraft:paper",
                    components: {"minecraft:custom_name": '\'{"text":"count: 99"}\''}}]')  -> 100
```

The probe's own chest is plain cobblestone, and the reader's cells are the bot's chests,
so this is not a live grading path today. Note it; if a task ever stores named/custom
items, tighten to `(?:^|[\s{,])count:` or parse the array structurally. Not required
for this change.

## Spec / tasks consistency (item 4 the builder asked me to check)
- The new scenario's live-reply literal, the 32 total, the case-insensitive clause, and
  the "no data → zero / content-no-count → UNREAD" clause all match the parser I drove. ✓
- The "AND the perfect bot-built hut…" line is the **only** inconsistency; it is S-1.
- tasks.md 4.7 now names the real cause and the two write-side fixes; consistent with
  c4d9c39 + 2f74b01. ✓

## Not blocking
The 16-task smoke + 4.3 both-ways table on digest `13f02e2e` may proceed. S-1 is a
docs correction that must land before `openspec archive bot-task-evals`.

## Follow-up: S-1 closed at fb01eb6
Builder fixed S-1 in `fb01eb6`. Re-verified independently from a clean archive of that
rev: the diff is exactly the move (the `- AND the perfect bot-built hut …` bullet added
back under "The hut read box reaches the whole hut", removed from the chest scenario,
nothing else touched); the parsed hut scenario now ends on its own far-wall AND, the
chest scenario holds only its own lines; `openspec validate --strict` valid (rc 0); and
the image-code diff `b4b9653..fb01eb6` is still empty, so the digest stands. S-1 is closed.
N-1 remains a noted non-blocker (crafted named-item edge only).

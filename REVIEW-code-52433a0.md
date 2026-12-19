# Code review: G2 glasses payload bound at 52433a0

Verdict: **CHANGES NEEDED** — the bound itself is implemented correctly and
measured under 16 KB, but one requirement half (player names sorted before
the cap) is not pinned by any test: a mutant that drops the sort passes the
whole suite.

Reviewed rev: `52433a0` (parent `cee42a2`, the PASSed spec delta). Base for
the whole g2 work is `9a1de6d`. Review worktree `/tmp/rev-52433a0` removed at
the end of this review.

## Scope of the diff (cee42a2..52433a0)

- `agent/dashboard/glasses.py` (+49/-16): the caps
  (`MOBS_TOP_N=5`, `PLAYERS_TOP_N=5`, `INVENTORY_TOP_N=16`, `TASK_CAP=200`,
  existing `BLOCKS_TOP_N=5`, `VIEW_CAP=300`), `_mobs` grouped by type,
  `_cap_players`, `_cap_task`, `_strip_inventory` capped.
- `agent/test_glasses_status.py` (+119): `PayloadBoundTest`.
- `openspec/changes/g2-glasses-status-endpoint/tasks.md` (6.1–6.4 ticked).

No other file touched. Spec delta unchanged from the PASSed `cee42a2`.

## What holds, verified at 52433a0

- **Crowded body**: ran `build_payload` on the rev's own crowded fixture
  (5 bots, 60+ mobs, 200 blocks, 40 players, 40 carried items, 1000-char
  task) → **9,151 bytes** compact JSON, under the 16,384 bound; 5 bots, 16
  inventory rows, `task` 200 chars, players top 5.
- **Grouping**: `sees.mobs` is `[{type, count}]`, 5 entries, count desc then
  type asc; the per-entity `name` is gone (the behaviour change the spec
  PASSed at `cee42a2`).
- **Blocks**: `sees.blocks` is `[{block, count}]`, top 5 by count.
- **Inventory**: top 16 by count desc then item asc.
- **Task**: capped at 200 chars.
- **Tests**: `python3 -m unittest test_glasses_status` at the rev → **Ran 27
  tests, OK** (1.8 s), rc 0.

## Mutants run on the rev worktree (each restored by `git checkout --`)

| # | Mutant | Result |
|---|---|---|
| M1 | mobs slice `[:MOBS_TOP_N]` → `[:50]` | **killed** (3 failures) |
| M1b | `MOBS_TOP_N = 6` | **killed** (3) |
| M2 | blocks slice → `[:50]` | **killed** (1) |
| M3 | players cap `5` → `8` | **killed** (2) |
| M4 | `_strip_inventory` uncapped (`return out`) | **killed** (2) |
| M5 | `_cap_task` uncapped | **killed** (2) |
| M6 | `_cap_players` drops the `sorted()` (cap kept, input order kept) | **SURVIVED** (27 OK) |
| M7 | mobs sort without the type tie-break | **killed** (1) |
| M8 | mobs rows carry an extra `name` field | **killed** (2) |

File md5 after each restore matched the blob at `52433a0`
(`d6cebfcab4f4e89fe75b55aa92d6f76b10df3d78`).

## Blocker

**The "sorted" half of the player cap is unpinned.** The spec requires
`sees.players` and `server.players` to be "at most 5 names, sorted"
(`spec.md:299-300`). M6 keeps the cap of 5 but returns the API's list in its
original order; all 27 tests pass. Both fixtures feed pre-sorted names
(`api._players = [f"Player{i:02d}" ...]`, test file 541 and 607), and the
"sorted" assertion (`assertEqual(server.players, sorted(server.players))`,
line 555-556) is therefore trivially true and can never fail. A near-miss
fixture (for example `["Zed", "Alice", ...]` in unsorted order, asserting the
first 5 of the sorted list) would pin it.

## Non-blocking

- `status_line` now says `5 player(s)` on a 40-player server (the count is
  taken from the capped list). The spec only says "a one-line human summary"
  and does not promise a true count; worth a line in the spec or leaving as
  is.
- `state = "busy" if (instr or steps)` now reads the capped `instr`; a plan
  whose instruction was non-empty is still non-empty after the cap, so no
  behaviour change.
- The 16,384 bound is a measured property of the current caps, not a check
  in code; a future field added without a cap would not fail a test unless
  the crowded fixture grows. Fine for phase 1.

## Verdict

CHANGES NEEDED: add an unsorted-players fixture (or otherwise pin the sort)
so M6 reddens, then this is a PASS.

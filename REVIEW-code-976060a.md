# Code review — g2-glasses-status-endpoint payload bound at 976060a

Row: qitem-20261219064916-959fe0004f7ea962
Verdict: **PASS**

Re-review of the round-2 fix (M6 survivor: `sorted()` dropped from `_cap_players`).
Parent: 52433a0 (round 2, CHANGES NEEDED). Base of the change: 95e516f (spec PASS).

## What changed (52433a0..976060a)

One commit, one file:

- `agent/test_glasses_status.py` — new `PlayersSortThenCapTest` class (+22 lines).
  Fixture `["Zed", "Alice", "Mallory", "Bob", "Eve", "Trudy"]` (unsorted), asserts
  `server.players` and `sees.players` == `["Alice", "Bob", "Eve", "Mallory", "Trudy"]`
  and `"Zed"` not in `server.players`.

No code changed.

## Suite at the rev

`python3 -m unittest test_glasses_status` → **Ran 28 tests … OK** (rc 0).
Round 2 was 27; the new class is the 28th.

## M6 mutant at the rev (the round-2 survivor)

Mutant: in `agent/dashboard/glasses.py:130` replace
`return sorted(str(p) for p in players)[:PLAYERS_TOP_N]` with
`return [str(p) for p in players][:PLAYERS_TOP_N]` (cap kept, sort removed).

Result: **1 failure / 28** —
`FAIL: test_unsorted_players_are_sorted_before_the_cap` (the new class only).
Restored by `git checkout --`; md5 `63c4ee173f47c9868f8427064b2d6b3d` matches the
committed blob; tree clean.

## Closed

- Round-2 blocker: the "at most 5 names, sorted" half was unpinned (both fixtures
  pre-sorted). The unsorted fixture pins sort-then-cap in both `server.players`
  and a bot's `sees.players`. PASS.

Unchanged from round 2 and still standing: the 16 KB bound (crowded fixture
9,151 bytes at 52433a0), the top-N caps (mobs 5 grouped by type with type
tie-break, blocks 5, players 5, inventory 16, task 200), the grouping
`[{type,count}]`, and the dropped per-entity mob `name`.

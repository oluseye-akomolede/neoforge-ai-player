# 4.3 — live perfect-build sanity table (lead directive A, 12-01 20:41Z)

Method: `agent/testing/probe_perfect_build.py` boots one live eval pod per task,
builds the task's PERFECT end state by RCON (fill / setblock / item replace),
then runs that task's OWN `world_state_check`. A check that fails a perfect
build is a harness bug. Image: pinned `agent@sha256:13f02e2e…b3877b6`; the
probe is host-side, so this used the current worktree harness (image code
byte-identical to the reviewed b4b9653 — no rebuild needed).

| task | perfect build written | check read | verdict |
|---|---|---|---|
| clear_area | fill the anchor 5×5×5 (125 cells) → air | all 125 cells air, `satisfied: true` | **PASS — check correct**; smoke6 fail was a real bot miss |
| build_hut | hut built EXACTLY as `BuildBehavior.buildShelter` (origin = bot + 2·facing, offsets x,z∈[0,4], walls y∈[0,2], roof y=3), 96 blocks | **7/16 ring solid (need ≥12), 3/25 above** | **FAIL — the check rejects the bot's own hut = HARNESS BUG (proven with numbers)** |
| store_in_chest | setblock chest + item replace 32 cobblestone | "no chest contents were read" | **UNREAD — not a verdict.** The check correctly RAISES (never a silent pass). Probe's chest placement needs fixing; check correctness unproven either way. |
| placed_block | (no world_state_check — graded by criteria on placed block) | n/a | not probed by design |
| mine_stone / smelt_iron | (criteria-graded, not world_check) | n/a | their grade is the inventory count, surfaced in the smoke table column (item F), not here |

## What this settles
- **clear_area (A, and item B):** its check is correct. The order and the check
  already use ONE absolute box (order fills `box_x0..z1` from the anchor,
  scan reads the same anchor — `round_trip.py:388`, comment ~451). smoke6's
  clear_area fail (29 non-air) was the bot not clearing the named box — a real
  bot miss, not a box mismatch. So (B) is a no-op: no harness fix needed.
- **build_hut (#4):** the centred-ring check is WRONG for the bot's actual hut.
  Proven: a hut written exactly where `buildShelter` puts it reads 7/16. Fix
  applied: re-anchor the read to a box that contains the hut for any facing and
  accept a wall ring anywhere in it at the wall height (commit 5554cfc), with
  tests that bite (a centred-only read fails the offset-hut test; a summed-layer
  count passes a sparse stack — both mutants proven).
- **store_in_chest:** the perfect-build did not settle its check either way; the
  check behaved correctly (raise, not pass). Tracked as tasks.md 4.7.

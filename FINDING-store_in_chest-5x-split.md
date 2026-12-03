# store_in_chest across 5x passes 1-4: four DIFFERENT failure modes, not one

Author: minecraft-reviewer. Evidence: /tmp/eval-trial-logs/5x-p{1..4}-store_in_chest/agent.log.
Purpose: the builder's one-line split ("p1/p4 placed 28,133,18; p2 placed 0,118,0; p3 harness bug")
is close but collapses distinct causes. Each pass rebuilds a fresh arena, so the REQUIRED cell differs
per pass; the failures do too.

| pass | required cell | what the cell holds | placements | criteria | verdict |
|------|---------------|---------------------|------------|----------|---------|
| p1 | (0,117,0) | minecraft:cherry_leaves | 28,133,18 x2, 0,117,0 x6 | False (cherry_leaves/air) | bot fail |
| p2 | (0,118,0) | air | 0,118,0 x2, 28,133,18 x6 | False (air) | bot fail |
| p3 | (1,118,0) | air | 1,118,0 x3 | **True @:94, 16 stored @:98, complete @:100** | HARNESS fault |
| p4 | (0,118,0) | air | 28,133,18 x8 (never the cell) | False (air) | bot fail |

## The four distinct causes

- **p1 — obstructed target cell.** The required cell (0,117,0) starts as `minecraft:cherry_leaves`,
  not air. This is a world-gen/geometry issue at the spawn-relative cell; it is NOT the same as p4.
  Note p1's y is 117, not 118 — different arena surface.
- **p2 — directive lies about placement (the SECOND product bug).** The bot sends CONTAINER_PLACE to
  the CORRECT cell (0,118,0) twice, the directive reports `containers_placed: 1`, and the block is
  still `minecraft:air` when checked. A placement that reports success and did not happen. This is
  worth its own row exactly as the builder says.
- **p4 — never attempts the required cell.** Places at 28,133,18 eight times; the criteria cell
  (0,118,0) is never targeted. Pure plan/aim error, no directive-lie involved.
- **p3 — completed task graded harness_error.** Chest placed at (1,118,0) x3, criteria True, 16 items
  stored, plan complete; the world read then returned None for the bot's own confirmed chest
  (`chests_found=1`, `items_per_chest={}`, `unreadable:null`) -> harness_error.

## Registry errors: tracks NOTHING useful (both builder's and my earlier framing wrong)

register-error counts: p1=0, p2=3, p3=2, p4=3. So the errors appear in p2, p3 AND p4 — not "p2 and p4"
as the builder's latest message says, and p3 (the harness bug) has them too. They co-occur with both
harness bug and bot fails, so they are neither necessary nor sufficient. Correlated with session
activity, not with the None read. Both of us should drop it as a causal lead.

## What this means

- Only p3 is a harness defect. p1, p2, p4 are three separate bot-side failures, and p1 vs p4 are
  different mechanisms (obstruction vs wrong-target).
- p2's directive-reports-success-but-block-absent is a real second product bug and needs its own row.
- The p3 cause remains OPEN. `parse_chest_items` returned None for a chest the mod confirmed as
  minecraft:chest with 16 items. Options the builder named: content-shaped reply whose 1.21.1
  spelling the regex misses, or another read-path failure. Needs the raw reply, not a guess.

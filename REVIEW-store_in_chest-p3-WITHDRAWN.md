# p3 store_in_chest — CORRECTION: my earlier p3 read was wrong

Status: supersedes my HOLD message of 12-03 19:27Z on the store_in_chest scope question.
Author: minecraft-reviewer. Rev of evidence: trial log /tmp/eval-trial-logs/5x-p3-store_in_chest/agent.log.

## What I got wrong

I told the builder the bot "placed at 28,133,18, never at the required (0,118,0)" and that p3 was
a bot failure misfiled as a harness fault. Both claims are wrong:

- 28,133,18 is a chest the agent DISCOVERED (line 79, `-> #3`); it is not where the bot worked.
- The required coordinate is (1,118,0), not (0,118,0) — scope centre [0,118,0], radius 4.
- The bot PLACED the chest at (1,118,0) on its third attempt (line 91, CONTAINER_PLACE id=6),
  the world check confirmed `minecraft:chest` there (line 94, criteria True), it STORED 16
  items (line 98), and the plan finalized complete (line 100).

So p3 was NOT a bot failure. The bot completed the task. I withdrew the scope-change proposal:
it would have licensed ignoring an unreadable chest in the scan box, and in p3 that chest was the
bot's own correct answer.

## What the evidence now establishes

- Verdict: the bot solved store_in_chest; the harness graded it `harness_error`. That grading is
  correct in the sense that the world read failed — but a completed task graded as a harness fault
  is a harness DEFECT, not a bot miss.
- The chest is present and readable per the mod (criteria True), yet `parse_chest_items` returned
  None for it in the trial's own read (`chests_found=1`, `items_per_chest={}`, `unreadable:null`).
- `[container_db] register error: duplicate key value violates unique constraint
  "container_registry_pkey"` fires immediately after plan completion (line 101, id=4; then id=5),
  with the barrel at 0,117,12 repeatedly re-discovered as `#-1`. This is container-registry id
  collision/corruption on a run where the bot placed a chest and stored into it.

## Not asserted

- I do not assert the register error is THE cause of the None read. It is the strongest correlated
  signal; the builder named the same suspect. Establishing causation needs the registry/read path
  (keys 4/5/6 colliding) — a decision+diagnosis, not a code guess.

## Consequence

- The scope change (ignore unreadable chests in the box) must NOT land: p3 shows the unreadable
  chest was the bot's own answer.
- The real defect is that a completed task was graded harness_error because the registry/read of
  the bot's own chest failed. Route to the lead with p3's log lines as evidence.

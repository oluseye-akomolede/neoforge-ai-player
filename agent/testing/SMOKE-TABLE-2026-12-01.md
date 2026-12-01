# Smoke table — one trial per task, spec 7328226 (commit 738a625 + 40ded81)

Ran 2026-12-01 on the eval-pod harness, one pod at a time, model arm as configured.
Verdicts re-derived from each trial's saved JSON `outcome` field (the driver's
first pass mis-read a nonexistent `ok`; fixed in 40ded81). come_to_me is excluded:
a spawned bot is invisible to entity lookups (BotPlayer.java:97, FollowAction), so
no player stand-in is possible — reported to the lead separately.

| task | verdict | seconds | cause |
|---|---|---|---|
| come_to_me | not measured | - | no player stand-in possible |
| talk_and_report | ERROR | - | needs_world=False; round-trip runner refuses it — must run via task_suite directly |
| give_and_count | fail | 622.7 | timeout |
| mine_stone | fail | 617.6 | timeout |
| mine_iron | pass | 46.3 | - |
| craft_pickaxe | pass | 57.0 | - |
| smelt_iron | fail | 615.8 | timeout |
| goto_coords | pass | 47.3 | - |
| placed_block | fail | 403.5 | bad_plan |
| clear_area | ERROR | - | KeyError 'box_x0': world_placeholders omits box_x0 that the filled order needs |
| build_hut | ERROR | - | RCON 90s no-answer in read_hut_regions (grading read, server RCON handler stalled) |
| store_in_chest | ERROR | - | RCON 90s no-answer in read_chests (grading read) |
| survive_night | ERROR | - | RCON TimeoutError reading daytime (grading read) |
| return_to_cleared | ERROR | - | KeyError 'box_x0' (same placeholder bug as clear_area) |

**Totals:** 3 pass, 4 fail, 6 error, 1 not measured.

## What the ERRORs are (harness defects, not bot verdicts)
- 5 of 6 are the grading READ stalling: RCON `execute`/`data get` never answers within 90s
  on a loaded 311-mod server (build_hut, store_in_chest, survive_night) — the same
  RCON-stall class the come_to_me investigation surfaced.
- 2 are a placeholder bug: `world_placeholders` omits `box_x0`/`box_x1` the filled order
  needs (clear_area, return_to_cleared).
- 1 is routing: talk_and_report has needs_world=False; the round-trip runner refuses it.

## The 4 fails
- give_and_count, mine_stone, smelt_iron: hit the ~618s plan timeout (did not finish).
- placed_block: model plan status 'failed' (bad_plan), a real bot outcome.

## The 3 passes (settled=True, strategy_matched=True)
- mine_iron 46s, craft_pickaxe 57s, goto_coords 47s.

## 3.2 asserts (live, per trial)
Every trial report shows scoring_flags = {L4_ENABLED: False, SKILL_AUTHOR_ENABLED: False}
read from the running agent config and asserted before any order is submitted.

## Hours estimate for a 5-per-task run
- Bot-measurable tasks (7): one trial summed to 2410s. Naive x5 = 3.35 h.
- BUT 3 of those 7 (give_and_count, mine_stone, smelt_iron) are at the ~618s TIMEOUT
  ceiling, not completion. Real cost for them is unknown until the hang is fixed.
- Fast passes cost ~50s/trial: 5 trials = ~4 min/task. So a clean 5-per-task run of
  the tasks that actually complete is on the order of 1-1.5 h; the full 12-task x5
  run is gated on fixing the RCON-read stall and the plan hangs first.

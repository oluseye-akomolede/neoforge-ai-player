# Smoke6 — full 14-task smoke, one pod at a time

Image pinned: agent@sha256:13f02e2e1227ad7cb9820261f2dabf965b74ab197a10b419884444407b3877b6
(eval-9705010; index linux/amd64 -> cba4ae2f). Commit b4b9653.
Built #1 criteria_eval KeyError, #2 save-before-teardown + 180s delete,
#3 bounded 300s DB-ready wait, F-1 harness-error bucket. All reviewed PASS.

Run: run_smoke_table --trial smoke6, one pod per task, one at a time.

## Table

| task | harness verdict | secs | what actually happened (ground truth) | IDLE-only line |
|---|---|---|---|---|
| talk_and_report | not round-trippable | 0.1 | criterion is result_text; in-pod settle cannot reproduce it (by design) | - |
| give_and_count | **pass** | 41.9 | criteria True | 0 |
| mine_stone | fail | 247.6 | bot MINE'd `minecraft:stone` and its own check says "16/16 minecraft:stone"; trial criterion is >=16 **cobblestone**. Bot's world_state accepted `stone`, world needs the drop `cobblestone`. Real discrepancy. | 0 |
| mine_iron | **pass** | 58.7 | criteria True 3/3 raw_iron | 1 |
| craft_pickaxe | **pass** | 58.8 | criteria True | 0 |
| smelt_iron | fail (incomplete) | 632.6 | **corrected 12-01**: bot SUCCEEDED — settled True, world_state read "holdings 3/3 of minecraft:iron_ingot (3 carried)". The failure is `no plan_close observed` for the order text: the plan never closed, so the harness waited its 632s ceiling and reported incomplete. NOT a "failure token"/`{}` issue (that detail was from an earlier run, not this report; the err log is empty). Subtask 2 is "announce completion in chat" (criterion "chat message sent"), which world_state cannot read. Real issue: missing plan_close, not grading. | 0 |
| goto_coords | **pass** | 41.8 | criteria True | 0 |
| placed_block | fail | 414.7 | bot placed `chest` at (1,118,0); wanted `crafting_table`. Real bot error (wrong block). | 0 |
| come_to_me | not measured | 0.2 | dropped from v1: no real player on the eval server; bots cannot see other bots (BotPlayer.java:97-100) | - |
| clear_area | fail | 103.4 | order names absolute box from pre-plan anchor; world_check found 29 non-air, first at (-2,116,-2). Bot's subtask saw (2,119,2) air -> bot cleared a different box origin than the named box. Anchor/box mismatch. | 0 |
| build_hut | fail | 346.0 | all 3 subtasks True (100 quartz carried, corner (0,118,0) quartz); world_check ring saw only 6 (need >=12). #4 geometry: centred spawn ring vs buildShelter's min-corner origin box. Reproducible. | 0 |
| store_in_chest | ERROR | 1580.6 | bot correctly DECLINED (clarify): "inventory empty (0/36), no items to store". No plan_close from a clarify -> harness waited 1580s -> saved outcome=None -> ERROR (F-1 bucket = harness, not fail). Task setup has nothing to store. | 0 |
| survive_night | fail (asked_to_clarify) | 1214.6 | planner declined (clarify): "What does 'survive' mean?" -> no plan, dusk never reached (start daytime 572). Vague-order design issue. | 0 |
| return_to_cleared | **pass** | 41.4 | criteria True | 0 |

Totals: 5 pass, 6 fail, 1 error, 1 not measured, 1 not round-trippable.

## Honest split of the 6 "fail" + 1 "error"

- **Real bot error (1):** placed_block (placed chest, wanted crafting_table).
- **Real product discrepancy (1):** mine_stone (bot own-check accepts `stone`, world needs `cobblestone`). (smelt_iron was listed here earlier; corrected — see the row: the bot did the work, the plan simply never closed.)
- **Harness/task-design (3):** clear_area (box-origin vs named anchor), build_hut (#4 centred-ring vs min-corner box), store_in_chest (clarify -> no plan_close -> 1580s ERROR).
- **Vague order (1):** survive_night (planner clarify; belongs with spec 4.2 o1/o3, not a fixable bot run).

## Proof the new image ran
- `IDLE-only: completing at once` appears in mine_iron (1) this run; 0 hits on origin/main and 0 in every smoke1/3/4 log. New image confirmed.
- No ~618s IDLE timeouts; the fix holds.

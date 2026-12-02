# Smoke 2026-12-02 — full 16-task smoke, one pod at a time

Agent image: `harbor.arcadia-ecs.local/aiplayermod/agent@sha256:13f02e2e1227ad7cb9820261f2dabf965b74ab197a10b419884444407b3877b6`
(the pinned eval digest). Harness commit c6afad2 (start_spawn recorded); table
produced by `run_smoke_table --trial smoke-c6afad2`. Seed 20261130, natural
terrain, one fresh pod + world per task.

Source: `/tmp/eval-trial-logs/smoke-c6afad2-<task>/report.json`, rendered by
`run_smoke_table` into `table.json`. Every measured trial started at
`start_spawn = (0, 118, 0)` — no trial started elsewhere.

## Table

| task | verdict | secs | wall_s | start_spawn | inventory at end | cause |
|---|---|---|---|---|---|---|
| build_hut | not measured | - | - | - | - | check unproven at run time: min-across-layers fix (bf1aa35/c6afad2) pending reviewer PASS; excluded per lead 10:37Z. (Reviewer PASSed 396ad8f at 12:16Z; the smoke already ran a scored build_hut row — see the second build_hut row.) |
| talk_and_report | not round-trippable | 0.1 | 0.1 | - | - | needs_world=False: criterion is result_text, which the in-pod settle cannot reproduce |
| give_and_count | pass | 53.5 | 329.7 | (0, 118, 0) | oak_log:10 | - |
| mine_stone | fail | 58.2 | 342.9 | (0, 118, 0) | stone:16, stone_bricks:16 — **cobblestone: 0** | action_failed — real miss: the task wants 16 cobblestone (the drop), the bot never held any |
| mine_iron | pass | 47.2 | 332.0 | (0, 118, 0) | raw_iron:3, iron_ingot:3 | - |
| craft_pickaxe | pass | 39.8 | 315.7 | (0, 118, 0) | stone_bricks:3, stone_pickaxe:1, oak_planks:2, stick:2 | - |
| smelt_iron | pass | 64.6 | 342.3 | (0, 118, 0) | raw_iron:3, iron_ingot:3 | - (world goal met and plan closed this run) |
| goto_coords | pass | 52.1 | 341.9 | (0, 118, 0) | - | - |
| placed_block | fail | 417.2 | 688.1 | (0, 118, 0) | crafting_table:9 | bad_plan |
| come_to_me | not measured | 0.2 | 0.2 | - | - | no real player on the eval server; bots cannot see other bots (BotPlayer.java:97-100) |
| clear_area | fail | 102.1 | 388.8 | (0, 118, 0) | - | action_failed |
| build_hut | pass | 300.9 | 579.0 | (0, 118, 0) | tacz:modern_kinetic_gun:1, tacz:ammo:90 | - (scored row: the bot built a hut the min-across-layers check accepts) |
| store_in_chest | ERROR (804.3s) | 804.3 | 804.3 | (0, 118, 0) | chest:1, cobblestone:16 | verdict recovered from disk after teardown; root cause is the 4.7b bug — see below |
| survive_night | fail | 31.9 | 306.3 | (0, 118, 0) | - | asked_to_clarify |
| return_to_cleared | fail | 88.9 | 362.2 | (0, 118, 0) | - | action_failed — see return_to_cleared note below |
| o3 | fail | 20.3 | 293.4 | (0, 118, 0) | - | asked_to_clarify |
| o1 | fail | 10.6 | 295.9 | (0, 118, 0) | - | asked_to_clarify |

Totals over measured tasks: 6 pass, 7 fail, 1 error, 2 not measured,
1 not round-trippable.

## store_in_chest (the 804s ERROR)

The bot never placed a chest: a `minecraft:cherry_leaves` tree occupied the
anchor at (0,117,0) and a pod-side `container_registry_pkey` duplicate-key DB
error broke container registration; the plan exhausted its replans and
finalized "failed". The harness scan then found no chest, `chest_stored_ok({})`
raised `WorldCheckError`, the runner crashed with no report JSON, and the smoke
recorded a harness ERROR. Fixed in 38e8543 (4.7b): "no chest placed" now grades
as a bot FAIL. The `chest:1` in the end inventory is a chest ITEM the bot still
held; no chest BLOCK was ever placed (the scan found none).

The 4.7b re-run (572.7s, `--trial smoke-38e8543-sic`) still ended ERROR: the
runner had no catch around `world_state_check`, so a world-check raise killed
the process before any report JSON was written -- the "verdict saved before
teardown" path can only report a verdict the run already had, and this run
died before it had one. Fixed in cf1fea9: a `WorldCheckError` is recorded as
an unsatisfied verdict carrying the fault in its reason, so a report always
lands and teardown still runs. Re-run once on cf1fea9 (`smoke-cf1fea9-sic`).

## return_to_cleared (the 88.9s fail)

- Displacement: the bot was teleported before the order to `(15, 118, 0)`,
  `distance 15`, `outside_after: true`, `ok: true` — so the trial proved travel
  is possible; the box did not contain the start.
- Box (from the order text, same as the check): `x[-2,2] y[116,120] z[-2,2]`.
- Bot end: `(1.3, 114.4, 0.0)` — x/z inside the box's column, y 1.6 below the
  box floor (0.6 below the check's one-block Y floor of 115). The plan closed
  `complete` with "no satisfied outcome".
- Standing on the cleared FLOOR (feet at y=116) is inside the box and passes
  the Y band; ending at 114.4 is inside the pit under the floor by two blocks.
  Whether that reads as "back in the area" is a check-tolerance call.

# Smoke table — smoke5, 9-row re-run on the pinned eval image

Run 2026-12-01 16:54–17:41Z, one pod at a time, model arm as configured.

**Image actually run (proof below):** `harbor.arcadia-ecs.local/aiplayermod/agent@sha256:16614d97ff530523687564941a3efd5ad760cb129797796ae8b8eac2012b6062`
(commit `9f6882d`; pod-template pinned `IfNotPresent`, commit `149dab0`).

Cause column = the harness verdict; **bot side** = what the agent's own log shows it did.

| task | harness verdict | seconds | cause (harness) | bot side (agent log) | IDLE-only line |
|---|---|---|---|---|---|
| talk_and_report | not round-trippable | 0.1 | needs_world=False: result_text criterion, in-pod settle cannot reproduce | — (not run, by design) | — |
| give_and_count | **pass** | 42.1 | - | criteria True, plan finalized: complete | 0 |
| mine_stone | fail | 59.1 | action_failed: plan closed status='complete' with no satisfied outcome | **criteria True (16/16 stone), plan finalized: complete** | **1** |
| mine_iron | ERROR | 259.9 | db_reachable refused: no 'Semantic memory:' line at assertion time | agent still booting (39 mod-API retries); task never run | 0 |
| craft_pickaxe | **pass** | 57.8 | - | criteria True, plan finalized: complete | 0 |
| smelt_iron | **pass** | 63.2 | - | criteria True (3/3 iron_ingot), plan finalized: complete | **1** |
| goto_coords | **pass** | 53.0 | - | criteria True (at 8,116,7 vs 8,118,8), plan finalized: complete | 0 |
| clear_area | ERROR | 414.5 | teardown: `kubectl delete pod` timed out at 30s, report JSON never written | **criteria True, plan finalized: complete** | 0 |
| build_hut | fail | 116.0 | settle: criteria_eval KeyError '"satisfied"' in _FALLBACK_PROMPT.format (image code) | **all 3 subtasks criteria True (96 quartz placed), plan finalized: complete** | 0 |

**Totals (harness):** 4 pass, 2 fail, 2 error, 1 not round-trippable.
**Bot side, from each agent's own log:** 7 of the 8 that ran reached `plan finalized: complete` with criteria True (all but mine_iron, which never finished booting). The two `fail` and `clear_area`'s ERROR are harness/grading losses, not bot failures.

## Change vs the earlier table (738a625)
- The ~618s plan timeouts are GONE: give_and_count 622.7→42.1 pass, smelt_iron 615.8→63.2 pass, mine_stone 617.6→59.1 (and the bot now completes the task in-log). This is the IDLE-only fix: the `IDLE-only: completing at once` line appears in mine_stone and smelt_iron where a plan step's directives were IDLE-only.
- The RCON-read stalls are GONE on the rows that exercised them: clear_area's old "box_x0 KeyError" is gone (it now reads and grades), and build_hut's old 90s no-answer in read_hut_regions is gone (it now grades, though grading then hits defect #1). store_in_chest and survive_night were NOT in this 9-row set, so their RCON reads are not re-measured here.
- New, different failures (all harness/grading, none a returned bot verdict): mine_stone settlement gap, clear_area teardown timeout, mine_iron DB-assertion race, build_hut grading KeyError.

## IDLE-only proof (the new code ran)
`git grep` of `"IDLE-only: completing at once"`: 0 hits on `origin/main`, 1 at `9f6882d`. It appears in the smoke5 agent logs of:
- mine_stone: `subtask 2 is IDLE-only: completing at once (announced)`
- smelt_iron: `subtask 2 is IDLE-only: completing at once (announced)`
Zero occurrences in any smoke1/3/4 log (pre-fix image). No other smoke5 row produced an IDLE-only step, so 0 there is expected.

## Defects found this run (all pre-existing or harness; none introduced by 9f6882d)
1. **criteria_eval.py `_FALLBACK_PROMPT` KeyError (PRODUCT BUG, pre-existing on origin/main, commit 2dc6a91).** The `.format()` template contains a literal `{"satisfied": true|false, ...}` JSON example; `.format()` reads `{"satisfied"` as a field → `KeyError: '"satisfied"'`. Every L3 fallback evaluation crashes. Fix: double the braces (`{{"satisfied": ...}}`). No test covers the fallback today.
2. **clear_area teardown:** `destroy_eval_world` pod-delete uses `_kubectl`'s 30s default, too short for the ssh→controlplane path plus a graceful delete under load; a PASSED trial is discarded. Fix: bump that delete's timeout.
3. **mine_iron DB-assert race:** `assert_db_reachable` runs right after pod-Ready but the agent's `Semantic memory:` connect line lags on slow boots (~200s here); a healthy slow boot is refused as "DBs may be dead". Fix: wait for the connect line, not just pod-Ready.
4. **mine_stone settlement:** bot criteria True and plan closed complete, but settle saw "no satisfied outcome" → scored not-passed. Settlement-recording gap.

## Not done here
- 5-per-task run: gated on the lead's review of this table (per instruction).
- Fixes to defects 1-4: out of the assigned build scope (the IDLE-only change). Recommend the lead scope them as follow-up rows; #1 is a one-line product fix.

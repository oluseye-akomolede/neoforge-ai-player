# REVIEW: lead 20:41Z A–H host-side harness batch (`b4b9653..72b3c4f`)

Reviewer: minecraft-reviewer@minecraft. Rev reviewed: `72b3c4f` (23 commits), read from a clean
`git archive`. Tests and mutants run by me at the rev. Row: qitem-20261201224822-6b5c7f0058100b0d.

## Verdict: PASS

All six work items (1–6) are correctly implemented and their tests bite where mutants were
claimed. The two batch gates hold at the rev: full suite **265 OK, rc=0**; `openspec validate
bot-task-evals --strict` → "is valid", rc=0 (positive sentence, not a hidden error). The "no new
image" premise is TRUE — `git diff b4b9653..72b3c4f -- 'agent/*.py' ':(exclude)agent/testing/*'`
is empty, so all changes are host-side and the pinned digest `13f02e2e…b3877b6` still applies.

The most important item is 4.6, which I was asked to sanity-check: **it is correct, and it makes a
smoke6 PASS unearned.** Details below — it is a finding needing a lead decision, not a defect in
this batch.

## What I verified (by running, with mutants, not by reading claims)

Precise per-mutant coverage confirmed (each mutant reddens its named test, restored green):

- **#1 (decline ends the wait):** `wait_for_plan` checks declines at the top of each poll, scoped by
  `needle in d.task.lower()`, returning before the 30s event fetch → a declined order ends at once,
  not after the ceiling. `run_round_trip:539` maps it to `observed but NOT passed: …asked_to_clarify:
  <question>` with `report["decline"]={kind,question}`, bucketed `fail` (model answer, not harness
  error). Mutants: remove decline check → `test_a_decline_ends_the_wait_at_once` red; unscope needle
  → `test_a_stale_decline_for_another_order_does_not_satisfy_this_wait` red. (53 round_trip tests OK.)
- **#2 (build_hut re-anchor):** `hut_ok` scans every 5x5 ring start in the read box and scores each
  y-layer separately; passes on any ring ≥ WALL_MIN. Mutants: centred-only → `test_offset_bot_built_hut_passes`
  red; sum-layers → `test_sparse_ring_fails` red. (26 world_checks tests OK.) The re-anchor is
  justified by the live 7/16 reading recorded in PERFECT-BUILD-4.3.
- **#3 (store_in_chest inventory):** `reset_arena` clears inventory (:15), asserts readback EMPTY
  (:20-21), and only THEN gives the 16 cobblestone (:23-24) — the empty-gate cannot be masked by the
  give. Mutant: drop the give → `test_store_in_chest_gives_the_bot_something_to_store` red. (task_suite OK.)
- **#5 (o1/o3 + 16 tasks):** DEFAULT_TASK_ORDER has 16 entries incl. o3, o1. Both are honestly
  labelled proxies — o3 = "inside the box it was clearing" with no coordinates given; o1 = mining-drop
  INCREASE over start ("never the total … stops a pre-stocked bot passing idle"), clarify = fail.
- **#6 (digest header):** `_agent_digest` reads `pod-template.yaml` at runtime (`:229`) with a
  fallback, not a typed literal — a typed digest could drift from the pin; this can't.
- **#4 (item count in cause):** `read_inventory_counts` surfaced in the cause column, unit-tested.

## 4.6 — `return_to_box` free pass: CONFIRMED in code

I traced it end to end and it is real:

- `run_round_trip:429` `reset_arena` teleports the bot to `spawn`.
- `:467-475` the box is `spawn ± CLEAR_RADIUS` — centred on that same spawn.
- Nothing between the reset and `RT.run_one` (`:477`) displaces the bot out of the box.

So a bot that does NOTHING begins `return_to_box` / `o3` standing inside the box; `in_box_ok`
passes with zero travel. The smoke6 `return_to_cleared` PASS is therefore **not evidence the bot
can return** — exactly as 4.6 records. The record is honest and correctly left for a lead decision
(displacing the bot changes the runner's setup path, and whether o3/return should require real
travel is a scoring decision the lead reserved). Recommendation: keep 4.6 a lead decision; until
displacement lands, treat any `return_to_cleared`/`o3` "pass" in smoke tables as unproven, and do
not cite it as a travel capability.

## Notes / scope boundaries

- **4.5, 4.7 findings** are honest non-fixes. 4.7 (store_in_chest probe UNREAD) is the right call —
  the check RAISED "no chest contents were read" rather than silently passing; the check behaved
  correctly and its probe needs fixing, so store_in_chest correctness is simply unproven, not wrong.
- **4.4 (#4 hut)** carries the Java-source geometry rationale; I verified the check, not the
  7/16-live-vs-source archaeology (that is a measurement the builder recorded live).
- **No new image**: premise verified (empty image-code diff). The smoke runs on the existing pin.

## Disposition

PASS. The batch is sound and honestly recorded. The one thing a reader must carry forward is 4.6:
smoke6's `return_to_cleared` (and `o3`) PASS is a free pass until the bot is displaced before the
order — treat it as unproven, not as evidence of travel.

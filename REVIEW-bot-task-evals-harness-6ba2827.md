# Review: bot-task-evals harness at `6ba2827`

- **Reviewed rev:** `origin/minecraft-wt-deepseek` @ `6ba2827` (extracted with `git archive` to a clean dir).
- **Against:** `openspec/changes/bot-task-evals` at the same rev — which includes the reviewer's design deltas (`dd9ef13`: M-1 file-based isolation, M-2 SCRIPT_BOTS, M-3 provider-neutral envelope, N-1..N-4).
- **Method:** every claim read from the extracted rev, not from the worktree; every cited line verified at `6ba2827`. Smoke trial `o2-give-and-count-t10` failing honestly is not counted as a finding.
- **Scope:** static review only. No trials run, no cluster touched.

## Verdict: PASS-WITH-MUST-FIXES

The design is faithfully implemented and the hard parts — "only the model differs", "a failed plan can never score passed", "401/403 and OOM are harness errors" — are real code, not comments. All five checks the row asked about hold, **except check (5)**: cleanup is not in a `finally`, so a mid-run error leaks the pod (10 Gi limit) and the DB. That one must be fixed before the first full run. Two smaller must-fixes are a wrong comment and a stray file.

## The five checks the row asked for

### (1) Planner settings come from prod's code path, not re-specified — PASS
- Model is written into the eval bot's mounted profile and read back through the agent's own `load_profiles()` (`run_round_trip.py:51`, `:39-42`) and `/api/tags` (`:64`), not hardcoded.
- No `num_predict` / `temperature` / `think` appears anywhere in `agent/testing/*.py` (grep) — they come from the profile and image, not the harness.
- L3 is reached the way prod reaches it: `SCRIPT_BOTS` = the eval bot (`eval_world.py:269`), which I verified at `6ba2827` is the exact mechanism `planner.py` honours for any listed bot.

### (2) observed / settled / complete / passed are separate; a failed plan cannot score passed — PASS
- `RunResult.observed` (`round_trip.py:54-57`) = accepted ∧ plan_found ∧ plan_close ∧ settled ≠ None. Explicitly "not the same as passed".
- `RunResult.passed` (`round_trip.py:60-72`) requires independently: `plan_matched` (this order's plan, not a stale/other-bot plan), close `status == complete`, `criteria_eval` satisfied, and `strategy_matched`. Docstring names each of the four ways a green run can lie.
- `metrics.py`: `finished` (closed at all) vs `completed` (`:66-75`, all subtasks complete) are separate; `completion_rate` returns `None`, not 0.0, when nothing closed (`:102-109`).
- `task_suite.summary` (`:135-159`) separates `passed` from `passed_as_designed` and lists `strategy_mismatches` — a world_state task that fell through to result_text is flagged, not averaged.
- Verified the builder's smoke failure is scored honestly: `plan_close` with no `task` → `metrics.py:209` reads `rec.get("task","")`, `plan_matched` fails → not passed. Correct.

### (3) 401/403 and OOM are harness errors, never scored misses — PASS
- `order_path.py:187-189`: HTTP 401/403 → `HarnessError` (distinct class, "the eval is measuring nothing"), not `OrderRejected`.
- `:182-183`: 429 → `OrderRejected` (refusal, never "issued"). `:193-195`: any other non-200 or missing `id` → `HarnessError`.
- `assert_no_oom_kill` (`order_path.py:50-`) reads cgroup `memory.events` and **raises** on an OOM; `run_round_trip.py:128` calls it after boot. An OOM aborts the run rather than scoring it.

### (4) No secret values in logs/reports — PASS
- `world.py:144-158` resolves the PG password lazily and its docstring commits to never logging the value; the error path carries the name, not the bytes.
- `eval_world.py:178-200` asserts the server declares no `AIPLAYER_API_KEY` and the agent's `MOD_API_KEY` is `""` before launch. Credential-free by assertion, matching the review rule (names + `valueFrom` only).

### (5) Pods/DBs cleaned up in `finally` — **FAIL**
- Cleanup exists (`destroy_eval_world`: pod + per-run ConfigMap + DB) but is called at two bare sites, `run_round_trip.py:123` (boot-failed branch) and `:209` (normal end), **neither inside a `try/finally`**.
- Any exception raised between `create_eval_world` (`:108`) and `:209` skips both. The obvious one is real: `assert_no_oom_kill` at `:128` **raises** on OOM — after the pod exists, before either cleanup — so an OOM leaks the pod at its 10 Gi limit and its DB. Same for any `HarnessError`/`OrderRejected` from the order submit.
- The row explicitly asked for `finally`. **Must-fix M-1.**

## Must-fixes

- **M-1 (blocker) — cleanup is not in `finally`.** `run_round_trip.py`: move pod creation into a `try`, put `destroy_eval_world(world)` in a `finally` (honouring `--keep`). An OOM at `:128`, or any `HarnessError` from `round_trip_run`, currently strands a 10 Gi pod and its DB. This is the exact failure the eval exists to avoid producing silently.
- **M-2 (doc) — a comment re-asserts the "prod is off L3" framing the lead removed.** `eval_world.py:263-265` says "prod does not set it (config default off) … a run that relied on the flag would measure a path prod never takes." Prod *does* run L3, via `SCRIPT_BOTS` (the lead's correction, confirmed: prod manifest sets `SCRIPT_BOTS`; `planner.py` honours any listed bot regardless of the flag). The *behaviour* is right (`SCRIPT_BOTS` + flag false is what the lead asked); the *comment* is the stale claim. Reword to: "flag is optional; L3 is reached via SCRIPT_BOTS as in prod." A future reader will otherwise delete `SCRIPT_BOTS` thinking the flag is what matters.
- **M-3 (housekeeping) — a 195-line review doc is inside the change dir.** `openspec/changes/bot-task-evals/REVIEW-2895193.md` will be moved into `openspec/changes/archive/` by `openspec archive`, landing in the archived change as if it were part of the spec. Delete it from the change dir (the review lives in the repo `reviews/` commits, not the change).

## Notes (not must-fixes; record or defer)

- **N-a — `SKILL_AUTHOR_ENABLED` (task 3.2) is not set anywhere.** Task 3.2 requires asserting `L4_ENABLED=false` **and** `SKILL_AUTHOR_ENABLED=false` in both arms so `l5.py`/`openai_brain.py` cannot leak a call past the gateway. `L4_ENABLED` is set (`eval_world.py:272`); `SKILL_AUTHOR_ENABLED` is absent. 3.2 is unchecked, so this is honestly "not yet", but before the frontier arm it is load-bearing — an out-of-gateway provider call would break "only the model differs".
- **N-b — failure-reason classification (task 5.1) not yet implemented.** `metrics.py` computes satisfied/finished/completed faithfully but does not map a trial to one of the seven spec reasons (`misread_order` … `harness_error`). Unchecked; flag before 5.x.
- **N-c — 3.1b is scoped honestly.** The builder correctly narrowed 3.1 to what `b843ddd` carries (`prompt_eval_count` added; `done_reason`/`eval_count` already present) and named the provider-tag routing / `format→response_format` / `model`-requested-tag / `think` as NOT implemented. That matches the M-3 provider-neutral contract; those remain open against the real routing design.

## What I verified at the cited rev (not taken on trust)

`_resolve_marked_area` (`agent.py:5697`), `_order_worker` loop (`:5897`), `OrderStore.MAX_PENDING = 20` (`OrderStore.java:42`), "No status = a SUBMISSION" (`HttpApiServer.java:1819`), `criteria_eval.evaluate(bot_name, subtask, last_result_text=…)` (`criteria_eval.py:41-42`) — all as the harness describes them.

## Conclusion

Ship after **M-1** (required), **M-2** and **M-3** (small). The harness does not re-implement the product's verdict, isolation, or order path — it drives the real ones, and the separation between "observed", "settled", "complete" and "passed" is the strongest part of the change.

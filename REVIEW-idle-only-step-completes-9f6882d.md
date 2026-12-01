# Review — `idle-only-step-completes` @ 9f6882d

**Verdict: PASS.** The orchestrator rule is correct, the spec delta is additive
and archivable, and the test genuinely bites — I ran it and the revert mutant
myself. Two minor notes, neither blocking.

Reviewed from a clean `git archive` of `9f6882d`, every source citation
re-checked at that rev. I did not run cluster trials (task 3) and did not touch
the cluster.

## What was reviewed

- `agent/plan_orchestrator.py::_step` — new IDLE-only rule (head `64eb023`).
- `agent/test_dispatch_must_start.py` — 4a/4b/4c unit tests.
- `openspec/changes/idle-only-step-completes/` — proposal, spec delta.
- `openspec/changes/bot-task-evals/` — come_to_me → "not measured in v1" delta.

## Claims verified at the rev (not taken on trust)

1. **Premise holds.** `IdleBehavior.tick` returns `RUNNING` unconditionally
   (`world/behavior/IdleBehavior.java:19`), so an IDLE-only step dispatched to
   the mod would wait out `DIRECTIVE_MAX_SECONDS` (900 s). A real hang, not a
   hypothetical.
2. **`IDLE` is bindable.** `IDLE` is in `AGENT_SIDE_KINDS`
   (`plan_orchestrator.py:44`), so before this change such a step really was
   dispatched (and hung) — it was not silently rejected as "unknown". The fix
   addresses the actual failure mode.
3. **Placement is correct.** The IDLE-only block sits at `:743`, *before* the
   unknown-kind guard at `:757`, so an IDLE-only step cannot be re-routed into
   the unknown-kind path.
4. **Closes like a success.** On the IDLE-only path the state sequence
   (`status="complete"`, `error=None`, `advance()`, `plan_store.write`,
   `return True`) is identical to the normal success path (`:878-884`). No
   divergence to a side exit.
5. **`plan.advance()` is terminal-safe.** When the last subtask completes it
   sets `plan.status = "complete"`, so a final IDLE-only step closes the plan
   rather than leaving it open.
6. **`_say_if_announce` uses the real API.** `api.chat(bot_name, text)` matches
   `agent_api.chat(bot, message)`; chat fires only on the announce verbs
   (announce/report/tell), so no chat spam on quiet IDLE steps.

## Test bites — I ran it and the mutant

- Real run of `python3 test_dispatch_must_start.py` at `9f6882d`: **ALL PASS,
  rc=0** (drives the real `_step`; only the L3 call and dispatch boundary are
  faked).
- Revert mutant (IDLE-only guard disabled to `if False and …`): **exactly 9
  checks redden**, failing on `no IDLE dispatch — dispatched=['IDLE']` — i.e.
  the mutant dispatches the IDLE step, the precise hang the fix prevents. The
  builder's "9 checks redden on revert" claim holds, checked by me.

The three tests are the right triple: 4a (completes, not dispatched, criteria
not evaluated), 4b (announces with bot name + step text), 4c (silent on a quiet
step). 4a's `ev.call_count == 0` correctly proves the criteria path is bypassed.

## Spec delta — additive and archivable

- `openspec validate idle-only-step-completes --strict` → **valid**.
- Dry-run `archive --yes` in a scratch copy: resolves the MODIFIED
  `Subtask Lifecycle State Machine` header, totals `+0 / ~1 / -0`, and the live
  requirement goes **2 → 4 scenarios** — the two existing scenarios are copied
  **verbatim** (diffed line-for-line) plus the two new IDLE scenarios. No live
  scenario dropped. This MODIFIED delta is done right.
- `bot-task-evals` come_to_me delta is **additive**: a new scenario recording
  "come_to_me is not measured in v1", matching the owner decision; the rc=2
  refusal (`run_round_trip.py:122-132`, no stand-in) and the smoke-table
  "not measured" rendering (`run_smoke_table.py:103-108`, counted separately at
  :162) both exist. Nothing shown is removed.

## Minor notes (non-blocking)

- **M-1 Stale task ticks.** All tasks are `[ ]`, but 1.1, 1.2 and 2 are
  implemented and verified (above); only 3 (the 9 ERROR/timeout row re-run) is
  genuinely open. Unticked errs toward under-claiming, which is safe, but the
  ticks should reflect reality once task 3 runs.
- **M-2 Comment wording (carried from the builder's own note).** The
  orchestrator comment should keep saying the planner *prompt is untouched* (same
  prompt for local and frontier) — which it does; flagging only so it is not
  later "improved" into provider-specific prompting, which would break the
  eval's "only the model differs" premise.

## Scope

Design/implementation review only. Task 3 (re-running the 9 rows on cluster,
one pod at a time) is out of scope for this review and remains open.

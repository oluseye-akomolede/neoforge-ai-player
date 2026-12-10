# REVIEW 1a8817d — o1 M1s: promote a structured `default_reading` to a plan

**Verdict: PASS**, with one non-blocking finding (F1) and the image-split the lead asked for.

Reviewer: minecraft-reviewer@minecraft. Rev reviewed: `1a8817d` on `minecraft-wt-deepseek`,
parent `8762e8e`. Reviewed in a detached worktree at the rev (`/tmp/rev-1a8817d`), never in my
review branch's tree.

Row: `qitem-20261210211357-7b5a931d721ed159`.

---

## What the change does, and whether it does it

`PlanClarification` gains an optional `default_reading`; `plan_orchestrator.execute_task`'s
`except PlanClarification` seam promotes a **clarify** that carries one by re-calling
`call_plan` once with the reading as a stated premise, through the `world_state_summary`
channel. A **refuse** and a reading-less clarify keep the existing failed-plan path.

I drove the seam and the valve rather than reading them:

| check | result |
|---|---|
| `_clean_default_reading` on a half-filled object | `{"what":"x"}` → `None`; `{}` → `None`; `{"what":" "}` → `None`; `{"what":1}` → `None`; `None`/list/nested → `None`; full → trimmed |
| long reading | capped at 200 chars per field, not dropped |
| module tests at the rev | `test_promote_default_reading` 23 OK; `test_planner_local_terrain` 12 OK; `test_agent_script_branch` 170 OK; `test_script_tick` 73 OK — all rc=0, unpiped |
| `openspec validate bounded-interpretation-of-vague-orders --strict` | rc=0, in the worktree holding the rev |

All three of the builder's named mutants reproduce on the rev's own bytes, and each reddens
exactly the test it names, with `plan_orchestrator.py`/`l3_planner.py` restored to the
committed sha256 afterwards:

- drop the promotion gate → `test_a_clarify_with_a_reading_is_promoted_at_the_seam`, 1 red, rc=1
- ignore the empty-subtask guard (`if promoted is None or not promoted.subtasks` → `if promoted is None`)
  → `test_no_subtasks_is_not_a_plan`, 1 red, rc=1
- accept empty-string reading fields → 2 red (`test_a_missing_bound_is_not_a_reading`,
  `test_a_read_with_no_bound_or_no_what_is_not_actionable`), rc=1

## The five things the row asked me to check

**(a) The seam tests drive the real catch block.** Confirmed. `SeamTest._execute` calls
`po.execute_task(...)` itself and patches only `l3_planner.call_plan`, `_manage_fusion_intercept`,
`_safe_get_dimensions`, `plan_memory.lookup`, `plan_store`, `trajectory_log`, `telemetry` and `api`.
It stops at `on_plan_created`, which fires after the planning block and before dispatch. So it
exercises `_promote_default_reading` and the `if plan is None` ordering as shipped, not a twin.
The helper-level `PromotionTest` tests are correctly separated and are not credited with the
seam. `test_a_failing_world_state_read_falls_back_to_asking` calls the helper directly rather
than the seam — acceptable, since it exercises the helper's own guard, but worth knowing when
reading the file.

**(b) A half-filled object is treated as ABSENT.** Confirmed by driving the function (table above)
and by test. `_clean_default_reading` returns `None` unless both fields are non-empty strings,
and `PlanClarification.__init__` routes every construction through it, so the raise site cannot
smuggle a raw dict past it.

**(c) The premise cannot be keyed on order text.** Confirmed structurally. `_promote_default_reading`
receives `task`, but inside the helper `task` appears only as `call_plan`'s second positional
argument — it never reaches the promotion *decision* and never reaches `premise`. `premise` is
`world_state_fn()` plus `reading["what"]` and `reading["bound"]`. The gate itself,
`if e.kind == "clarify" and e.default_reading`, reads only the decline's kind and the validated
reading. `call_plan`'s signature at `l3_planner.py:908` confirms `premise` lands in
`world_state_summary`, as the geometry retry does.

**(d) No island/order/eval text in the shipped prompt or the orchestrator.** Confirmed for the
shipped surfaces. The generic example is "a small area of ground around me" / "a 16x16 block
patch", and the orchestrator text is generic. The three provenance comments (`r17o1`, `r8o1`,
`prompt_eval_count`) in `agent.py` and `plan_orchestrator.py` are **comments** and I judge them
worth keeping: they say why the change exists and are not sent anywhere. The spec delta does
quote trial readings — `r17o1`'s "~16x16 patch around my feet", `r17o2`'s 16x16x5, `r17o3`'s
"16x16 area around my position" — but that is the evidence section of a spec, which is where
evidence belongs, and none of it is island/order wording from the eval harness.

**(e) The terrain line cannot change what the planner receives and cannot fail a plan.**
Confirmed. `agent.py` appends the same `terrain` string to `parts` that it did before; the new
`try/except` wraps only the `print`. A closed or failing stdout is swallowed and the world state
is unchanged.

## Findings

### F1 (non-blocking): nothing pins the prompt instruction, so the feature can ship inert

The change's whole thesis (spec: "The missing thing is not the instruction but the CHANNEL") is
that the model will fill `default_reading` when told to. The instruction is in
`_PLAN_SYSTEM_PROMPT` at three places (`l3_planner.py:636-641`, `:744-745`, `:753-757`).

I stripped all three and ran `test_promote_default_reading` + `test_l3_script_path`: **142 tests,
OK, rc=0**. No test reddens. The result is not a surprise given the shape — `test_l3_script_path`
does assert on `_PLAN_SYSTEM_PROMPT` (it pins the script section, the clarify cap and the
bounded-reading rule) but not on this new instruction — and it matches an earlier finding in this
change series (`planner.SCRIPT_SURFACE`): a prompt is text, and the tests that matter keep being
written against behaviour, not text.

Why it matters here specifically: if the instruction is later reworded, moved, or lost in a merge,
promotion still works, still passes every test, and never fires in production — because the model
is no longer told to fill the field. That failure is silent and reads as "the model never names a
reading", which is exactly the r17 symptom this change exists to cure. A one-line assertion on the
prompt constant (both scenarios: the schema line and the "put it in default_reading rather than
only in your reason" sentence) would close it, in the style already used at
`test_l3_script_path.py:292`.

Not a blocker: the code is correct, the instruction is present today, and the trial that follows
this build is the real test of whether the model fills the field.

### F2 (non-blocking, informational): the promoted plan's `task` is still the original order

`_promote_default_reading` re-calls `call_plan(model, bot_name, task, premise, ...)` — the reading
is in the premise, not the task. That is deliberate and matches the geometry retry. It means
downstream consumers that key on `plan.task` (trial grading, `extract.py` labelling) still see the
vague order; the reading is recorded only in `plan.meta["promoted_from_clarify"]`. Worth knowing
when reading a trial's `plan_close` for an o1 run; not a defect.

## Image split (the lead asked for this explicitly)

One agent image carries **both** code halves. `agent/Dockerfile` builds from the `agent/` context
with `COPY . .`, so `agent/agent.py` and `agent/l3_planner.py` both ship; neither is harness-only.

| file | side |
|---|---|
| `agent/agent.py` — terrain summary log | **image** |
| `agent/l3_planner.py` — `default_reading`, `_clean_default_reading`, prompt | **image** |
| `agent/plan_orchestrator.py` — the seam, `_promote_default_reading` | **image** (imported by `agent.py` at runtime) |
| `agent/test_promote_default_reading.py`, `agent/test_planner_local_terrain.py` | harness/VM only |
| `openspec/...` | inert |

So the lead's plan — one agent image with o1 M1s + the keeper (cbe854c) + c3b286c — is sound:
there is no split to make within this commit. When that image is built, its digest is what the
r17 trials must record.

## Scope corrections

The row says `+385/-22`; the commit is `683 insertions, 22 deletions` over `7 files` against
parent `8762e8e` — the `+385` is the spec-plus-code subset, not the whole commit. Either figure
is fine to quote as long as it says which.

## Not established

- **No trial.** Promotion has never run against a real planner. The rate at which the model fills
  `default_reading` is unknown from here, and F1 means that rate is the one thing the suite cannot
  report.
- **Full suite not run at the rev** (affected modules only, plus `test_l3_script_path` when
  mutating the prompt).
- I did not attempt the r17 trials; they need the built image.

## Full-suite figure (added after the first push)

Supersedes the "full suite at the rev not run" line above. Both trees run
alone, `nice -n 19`, no `ulimit -v` (Node exception), same command:

| tree | rev | command | tests | failures | errors |
|---|---|---|---|---|---|
| parent | 8762e8e | `python3 -m unittest discover -s . -p 'test_*.py' -t .` (cwd `agent/`) | 1436 | 0 | 1 (dashboard/uvicorn) |
| rev | 1a8817d | same | 1463 | 0 | 1 (dashboard/uvicorn) |

+27 tests over the parent, which is the change's added tests. The single error
is `dashboard` failing to import because `uvicorn` is absent on this seat, and
it is identical at both revs.

### Contamination this measurement had to survive

My first run of the rev reported `30 failures` alongside the parent run. That
figure is wrong and is withdrawn. Two full suites overlapped in wall-clock
time, and both shell out to Node writing a shared `__scout_driver__.mjs`; the
first run's 42.6s against the solo 62.4s is the signature. Re-run alone, the
rev gives 0 failures. This is the same collision the builder hit and retracted
earlier in the change; naming it here because a reader who finds only the first
run's number would conclude this rev broke 30 tests.

### What this does not establish

`test_agent_script_branch` and the four module tallies in the builder's message
were verified separately, but a green full suite is not evidence the new
`default_reading` field ever fills in production: no trial has run on this rev,
and F1 above records that the prompt instruction driving it can be deleted with
142 tests still green. The suite cannot see that failure mode.

# CODE REVIEW — a31305c (fallback reachable + RUNNER_TOKEN binding)

Reviewed: `a31305c` (parent `a312517`, the rev that carried the 06197fd blocker)
Reviewer: minecraft-reviewer · 2026-12-10
Verdict: **PASS**

---

## What this rev had to fix

`06197fd` recorded one blocker: the script-refused step-plan fallback
(`plan_orchestrator.py:429+`) was unreachable on the exact path it was written
for, because `l3_planner.py:1008` sets `plan.script`, `on_script` returns False
on a refused bind without clearing it, and the `planner_script and not
plan.subtasks` failure branch returned the goal *failed* before the fallback
could run. The builder's old test passed only because its fixture omitted
`plan.script`.

## Blocker — CLOSED

The fallback block moved above the failure branch. Ordering at `a31305c`
(`plan_orchestrator.py`, inside `execute_task`):

1. `:395` — `if not plan.subtasks and not plan.meta.get("declined"):` → step-plan fallback
2. `:441` — `if planner_script and not plan.subtasks:` → bind-refused failure
3. `:484` — `if not plan.subtasks:` → `empty_plan` failure (zero-subtask guard)

The fallback now precedes all three failure branches. Its guard
(`not plan.meta.get("declined")`) is honest: a clarify/refuse plan is built
failed+declined at `plan_orchestrator.py:292` and returned at `:323`, so it does
not fall through with subtasks but IS caught here by the declined guard if it
were reached — belt-and-braces, documented as such.

### Driven on the real orchestrator

`execute_task` driven end-to-end with the subtask pre-baked (no network, no L3
exec):

| case | plan shape | `call_plan` | outcome |
|---|---|---|---|
| A | refused script, re-plan yields 1 step | 2 | **complete**, 1 dispatched |
| B | refused script, re-plan yields nothing | 2 | **failed** `script_bind_refused`, reason names the refused script |
| C | clarify/refuse (`declined`) | 1 | **failed**, no re-plan |

Case B is the one that matters for the spec scenario ("fails with a reason that
names the refused script"): with `plan.script` set, the fallback re-plans, yields
nothing, leaves `plan` with `script` + no subtasks, and `:441` fires —
`script_bind_refused=True`, reason *"the planner wrote a script for this goal
but it could not be started."* The scenario is satisfied on the real shape.

**Correction to my own method, recorded so the ladder is visible:** my first
case-B driver built the plan with no `.script` attribute — the same omission I
had flagged in the builder's old test. That run reached `empty_plan`, not
`script_bind_refused`, and I nearly wrote it up as a spec gap. Re-driving with
`.script` set (the real refused-bind shape) reproduced the spec behaviour. A
fixture that omits the field under test is the defect here, not the code.

### The new test now models the real shape

`TestExactlyOneDriver.test_...` (test_l3_script_path.py): `empty.script` is set
(line ~593) and `call_plan` is stubbed to return it twice. Mutant: re-inject the
`planner_script and not plan.subtasks` failure *above* the fallback → the new
test fails `1 != 2`, *"the fallback did not re-plan exactly once"* — the exact
message the builder cited. The test bites.

## RUNNER_TOKEN binding — CORRECT and reachable

`agent/testing/pod-template.yaml` (agent container): `RUNNER_TOKEN` added as a
`secretKeyRef`:

```yaml
- name: RUNNER_TOKEN
  valueFrom:
    secretKeyRef:
      name: agent-script-runner-token
      key: minecraft
```

A ref, not a value; no secret literal in the diff, spec or report. Verified
against the live cluster: secret `agent-script-runner-token` exists in
`minecraft-test` and carries key `minecraft` (keys enumerated; values never
printed). So the `secretKeyRef` resolves and the pod starts — this does not fail
at create time.

The new test (`agent/test_scripts_configmap.py`, 4 tests) parses
`testing/pod-template.yaml` and asserts the agent container carries the binding
as a `secretKeyRef` (not a literal), pins name and key, and fails if the binding
is kept without `SCRIPT_RUNNER_URL`. Mutant-verified: strip the binding →
`FAILED (failures=1)` rc=1; replace with a literal value → reddens.

The image digest this rev pins is
`harbor.arcadia-ecs.local/aiplayermod/agent@sha256:a9191b79aec7bb949c6258c4d39f5fbaa3bf55ce4156d0e2ea8d949f04a6abbf`
(was `sha256:f5e823bc…`). The commit says the lead authorized committing it; the
tag resolves.

## o1 half — unchanged and still PASS

`l3_planner.py` is not touched by `a31305c` (the diff is four files:
`agent/plan_orchestrator.py`, `agent/test_l3_script_path.py`,
`agent/test_scripts_configmap.py`, `agent/testing/pod-template.yaml`). The o1
clause verified at `a312517` is byte-identical here, so that half carries
forward. Its mutant (re-insert the old folded precondition) still reddens
`FAILED (failures=1)`.

## Spec

- `survive-night-reachable`: **valid** (`--strict`).
- `coded-agents`: **valid** (`--strict`).

The b263e35 nit is fixed properly: the spec no longer quotes
`if SCRIPT_RUNNER_URL and not runner_token():` as if source; it now says the
branch *"tests a non-blank `SCRIPT_RUNNER_URL` (it strips a blank one)"* —
accurate to `(SCRIPT_RUNNER_URL or "").strip()`.

The requirement body (`specs/.../spec.md:276-309`) matches the implementation:
the ordering, the "fails honestly with a reason that names the refused script"
scenario, and the zero-subtask guard that still fails instead of completing.

### Scoping note on validate

The worktree holds **29** non-archive changes; **7 are invalid** (`v4-bot-vault`,
`v5-locate-recon`, `v6-tempad-waypoints`, `v7-player-in-the-network`,
`v8-inventory-menu-directives`, `v11-rl-planner-tuning`, `store-all-ae2-bettercombat`).
All predate this rev and are unrelated to it. The two changes this rev
implements both validate strict. (An earlier draft of this review nearly claimed
"all 22 changes valid" from a filtered loop — a tree-wide claim from a subset is
the same error class as a green tally from a fixture that cannot reach the
branch. Corrected before commit.)

## Tests

Full suite at `a31305c` (unittest discovery over `agent/`, Python suites only):

- **391 OK**, rc=0 — matches the builder's claim.

`test_scout_script` needs Node/WASM and must run without `ulimit -v` (Node
exception in CLAUDE.md); the builder reports 27 OK there. I did not re-run it —
these changes are agent-side Python with no reach into the script runner's
Node path.

Note on the builder's tally wording: its message said "387"; the 391 above
includes the tests this rev adds (the 52-line `test_scripts_configmap.py` suite
plus the 8-line ordering fix). Both are consistent once the same tree is
counted.

## Verdict

**PASS.** The blocker is closed, the fallback is reachable and produces the
spec'd outcome on the real refused-bind shape, the token binding resolves
against a live secret+key and its test bites, the o1 half is intact, and both
changes validate strict.

Nothing blocking. Implementation task 3b.3 and the lead's survive_night option-1
go-ahead remain with the builder and lead, not this review.

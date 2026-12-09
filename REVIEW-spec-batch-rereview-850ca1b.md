# Re-review: spec batch fixes at 850ca1b

Base: `79dc7d9`. Fixes reviewed at `850ca1b`. Prior review: `5e9d664`
(REVIEW-spec-batch-o1-survive-chest.md).

Verdict: **both fixes PASS.** All three changes validate `--strict` at 850ca1b
(`survive-night-reachable`, `container-store-targets-placed-chest`,
`bounded-interpretation-of-vague-orders`, each "is valid", rc=0).

---

## survive-night-reachable — blocker closed

**The blocker.** The prior review found the requirement and its scenario asserted
"every other task's deadline is unchanged at 618 s", and no 618 s deadline exists.
At `79dc7d9` the real values are:

| Knob | Where | Value |
|---|---|---|
| `--plan-timeout` / `--close-timeout` | `agent/testing/run_round_trip.py:317-318` | 900 / 900 |
| `task_timeout_s` per run | `agent/testing/run_round_trip.py:409` | `max(...)` = 900 |
| `PLAN_CLOSE_WAIT_S` | `agent/testing/eval_world.py:149` | 900 |
| `task_timeout_s` dataclass default | `agent/testing/eval_world.py:228` | 1800 |
| pod deadline | `agent/testing/eval_world.py:263` | `600 + 2 * task_timeout_s` |

The only "~618 s" is a comment at `agent/plan_orchestrator.py:846` narrating one
observed timeout. Not a constant, not configurable.

**The fix, verified at the bytes.** The requirement now names `task_timeout_s` as
the knob and carries no "618" as a configured value. I opened every line cite in
the new text at `79dc7d9`; all resolve to exactly what the spec claims:

- `eval_world.py:68` -> `EVAL_BOOT_MARGIN_S = 600` ✓
- `eval_world.py:228` -> `task_timeout_s: int = 1800` ✓
- `eval_world.py:263` -> `return EVAL_BOOT_MARGIN_S + 2 * self.task_timeout_s` ✓
- `eval_world.py:536` -> `task_timeout_s: int = 1800,` (create_eval_world) ✓
- `run_round_trip.py:317` -> `--plan-timeout ... default=900` ✓
- `run_round_trip.py:318` -> `--close-timeout ... default=900` ✓
- `run_round_trip.py:409` -> `task_timeout_s=max(args.plan_timeout, args.close_timeout),` ✓
- `plan_orchestrator.py:846` -> the "~618 s timeout" comment ✓

**The test is now able to do its job.** The scenario asserts the "no other task"
half against the 900/1800 pair the code actually reads, "so that the test reddens
if either default moves — not against a literal that nothing else in the tree
depends on". That is the property that was missing. Task 3b.1 also records the
618 error and its origin so the next reader does not repeat it.

What I did NOT re-open: the window formula (`24000 - 13000 + 1000 = 12000`), the
measured-tps handling, 3b.2's two-halves wording, 3b.3 the live trial, and the
dusk set-then-read-back shape. Unchanged by this commit; already accepted in the
prior review, and the builder has kept them as-is.

## container-store-targets-placed-chest — note closed

The store scenario has moved out of "Directive Normalization" (which keeps its 5
original scenarios and stays translation-only) into its own **ADDED**
requirement, "A store step targets the chest the plan placed". The requirement
body now does the constraining work the scenario needed, and states why it is not
normalization: "that requirement normalizes a directive's spelling and does not
judge what a directive should contain. This requirement constrains plan content."

A second scenario was added for the coordinate-less store that caused the r5q4
failure — "THEN the plan is rejected as inconsistent with the chest it
established AND it does not fall through to the registry search and deposit
elsewhere" — which names the specific harm rather than only the absence of
coordinates.

Delta structure checked: one MODIFIED block (Directive Normalization, 5
scenarios) and one ADDED block (the new requirement, 2 scenarios). No scenario
duplicated, none orphaned by the move.

## o1 — untouched

`850ca1b` does not touch `bounded-interpretation-of-vague-orders` (0 files under
that change in the commit). Prior PASS stands.

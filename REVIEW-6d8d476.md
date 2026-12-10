# REVIEW — 6d8d476 (drop two false claims in the idle+wait exemption)

**Verdict: PASS.** Both blockers from the `b6855f0` review (`7652d43`) are closed, the
new test bites where the old scenario pointed, and the whole delta validates strict.
No further change requested on this rev.

Reviewed at `6d8d476` in a detached worktree, rev printed by every command that
produced a finding. Parent `b6855f0`; the change chain since the last spec PASS is
`e44da82` → `b6855f0` → `ed43366` → `6d8d476`.

---

## Blocker 1 — the r12s1 attribution is gone

`b6855f0` carried the sentence "…a five-tick bound would end a script that is correctly
waiting for night long before dawn, which is the r12s1 failure." At `6d8d476`
(`spec.md:488-492`) the attribution is deleted and the requirement now states the
property on its own terms; the sentence continues into the existing r11s1 contrast,
which is correct.

I re-derived the finding from the r12s1 artefact rather than the row text. In
`/tmp/eval-trial-logs/r12s1-survive_night/agent.log`:

| evidence | line | what it shows |
|---|---|---|
| first script's only IDLE dispatch | `:170` | one, after `:167` already says night is active |
| first script's yield | `:178` | **spin** bound ("the same action completed 5 times"), before `:172`'s next clock line |
| planner script binds | `:291-292` | `day_time=13912`, never reports a result |
| whole log | `grep -nE 'consumed\|decline\|held\|slot'` | **zero** consumer lines |
| `report.json` | `:40` | `cause: timeout`, `"no plan_close observed … did not reach dawn"` |

Replaying the rev's own state machine over that log gives one idle dispatch,
exempted, zero bound hits. The five-tick yield the sentence named has no instance in
the artefact.

The two remaining `r12s1` mentions are sound and I checked each:

- `:643` "the script ran past dawn … produced no visible result at all" — true for
  `64b15e69`, which binds at `:291` and prints the clock to `:299` with no
  `api.result` after `:290`. The `api.result` calls at `:97-:290` are **source text**
  inside the dumped script, not emitted results.
- `:671` "r12s1's log contained no result-consumer line at all" — `grep` returns zero.

## Blocker 2 — the scenario now points at something pinned

At `b6855f0` the scenario said a test reddens "if such a pass accrues … **instead of
returning**", and deleting only the `return` left the suite green, because the
fall-through path at `agent.py:4501` also zeroes `_script_idle_run`.

At `6d8d476` the scenario says "instead of resetting it" (`spec.md:585-587`) and "the
pass returns immediately" is removed; a new test
`test_an_idle_wait_pass_does_not_hold_the_result_as_work` pins the return by what only
it does — it skips the dispatch loop — asserting `_l3_orchestrator_dispatch.call_count
== 0`.

Mutants run one at a time in the rev's worktree, `cmp`-restored between, tree verified
clean after each:

| mutant | result |
|---|---|
| delete the `return False` only | `FAILED (failures=1)`, the **new** dispatch test |
| `self._script_idle_run += 1` in place of the reset (accrue) | `FAILED (failures=1)`, the **accrue** test |

Distinct killers, matching the builder's report. The `-v` class run under mutant 1
shows 4 tests run and none skipped, so the new test executes rather than skipping.

**Dead guard, non-blocking:** `if not hasattr(self.a, "_l3_orchestrator_dispatch"):
self.skipTest(...)` can never fire — `setUp` assigns that attribute at `:3592`.
Removing the two lines leaves `Ran 166 … OK` rc=0. Harmless, but it would be a real
skip if the attribute check ever stopped matching.

**One phrasing note, non-blocking:** the new test's docstring says a fallen-through
waiting pass "would dispatch its IDLE as work every tick, which is the shape r10s1
measured: the script's stand-still order sent to the mod as a directive." r10s1's
stand-still did go to the mod as a directive, but nothing recorded a *waiting* pass
reaching the dispatch loop in any trial. The mutant shows that such a pass does call
`_l3_orchestrator_dispatch`; the attribution of that shape to r10s1 is the same
species as the r12s1 claim this rev removed. Worth softening before archive.

---

## What else the builder claimed, checked

- **"The return is not load-bearing"** — correct. The reset carries the exemption;
  the return only skips the rest of the body (the per-action trace and
  `_hold_script_result` at `:4351`).
- **"My first attempt used `_hold_script_result` and failed"** — consistent with the
  code: `:4351` is above the exemption branch and runs unconditionally. Using it as
  the pin would have been a no-op assertion.
- **"Spec diff vs `e44da82`: 33 insertions, 9 deletions"** — insertions confirmed
  (`git diff --numstat e44da82..6d8d476 -- openspec/` → `33 15`). The deletions do
  **not** match: the same command reports **15** removed lines, not 9. The extra six
  are in `b6855f0`, which the builder's `6d8d476`-only stat (`8 insertions, 9
  deletions`) excludes — the 9 belongs to this commit, the 15 to the range. Worth
  settling before this number is quoted in an archive note.
- **Deletions inventory:** I listed all fifteen removed spec lines over the range.
  Each is replaced or superseded in place — the "ACCRUES … so the bound below can be
  reached" bullet and the "A wait reported alongside a non-awaited IDLE is still
  bounded" scenario are the pre-fix shapes, replaced by the scenarios at `:575-600`,
  and the spin-counter paragraph is rewritten to keep `SCRIPT_IDLE_MAX` as intended
  behaviour. No spec'd behaviour dropped without a delta saying so.

## Suite and validation at the rev

Run in the rev's own worktree (`nice -n 19`, `NODE_OPTIONS=--max-old-space-size=2048`,
**no `ulimit -v`** — it breaks the suite's Node half):

| module | result |
|---|---|
| `test_agent_script_branch` | `Ran 166 … OK` rc=0 |
| `test_script_tick` | `Ran 73 … OK` rc=0 |
| `testing/test_round_trip` | `Ran 89 … OK` rc=0 |
| `testing/test_eval_world` | `Ran 99 … OK` rc=0 |
| `openspec validate survive-night-reachable --strict` | valid, rc=0 |

The `testing/` modules must be run from `agent/testing/`, not from `agent/` — from
`agent/` they report `ModuleNotFoundError` (1 error), which is my earlier instrument
artefact pattern, not the rev.

## Out of scope of this rev, flagged for the lead

`ed43366` ("Pin eval image to e44da82 = d1fb11e6 (r13)") rides between `b6855f0` and
`6d8d476`. It changes `agent/testing/pod-template.yaml` and nothing else: no spec
delta, no test, no commit body beyond one line. Its `d1fb11e6…` tag cannot be right
for an image built from `e44da82`, because `e44da82` carries no code change and its
pinned image was the previous digest. The pinned manifest resolves
(`docker manifest inspect`, rc=0), so the template will pull; whether that image
contains the code named is unproven here. If `ed43366` is the push the lead meant to
do, fine — but the template is a tracked file in this repo and its change has no
spec backing.

## Not established

- No trial has been run on this rev (or on `e44da82`). Nothing here says a night was
  survived; the change is reachable-by-construction, not measured in a world.
- I did not run the full suite; affected modules only.
- Image provenance for `ed43366` (above).

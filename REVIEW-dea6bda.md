# Review: dea6bda (+1573aa9) — forbid-unrequested-dimension-travel

**Verdict: CHANGES NEEDED.** Two findings; both are in shipped code and both
contradict the spec this change adds. The guard machinery is otherwise sound —
six mutants redden, the drop heuristic behaves correctly on hard cases, and
the normal-path suites are green. But the guard's *scope* is wider than the
spec permits, and a piece of the spec's design (the planner rule) was not
shipped at all.

Reviewed at the tip, `1573aa9` (task ticks only; no agent code after
`dea6bda`). Spec at `2264ea3`. Change:
`openspec/changes/forbid-unrequested-dimension-travel`.

## What is correct

**Six mutants, all redden with a named failing check.** Built each from the
review row's own repro and ran `test_dispatch_must_start.py` in a scratch copy:

| mutant | what it removes | rc | failing checks |
|---|---|---|---|
| M1 | `_drop_unrequested_travel` call | 1 | 1 |
| M2 | pre-dispatch `mismatch` guard | 1 | 1 |
| M3 | post-dispatch `mismatch_after` branch | 1 | 1 |
| M4 | `_record_grounding` (returns early) | 1 | 1 |
| M5 | order never names the destination | 1 | 1 — `the TELEPORT was dispatched` |
| M6 | every grounded comparison fails | 1 | 7 |

M5's single red is the right one: it kills exactly the "order **does** name
the dimension, so the TELEPORT dispatches" case, which is finding (2) below
holding correctly.

**The drop heuristic behaves on the hard cases.** I did not take the
`\b` comment on faith; I drove `_drop_unrequested_travel` directly:

```
no dimension named            kept=0 dropped=1
names nether plainly          kept=1 dropped=0
names the nether              kept=1 dropped=0
names nether dimension id     kept=1 dropped=0
NETHER uppercase              kept=1 dropped=0
only word "nethermost"        kept=0 dropped=1   <- \b does hold
bot already in nether         kept=1 dropped=0   (same-dim, no-op)
end dest, order says nether   kept=0 dropped=1   <- naming the nether does not
                                                     authorise an End trip
```

So the "unrequested" test is neither over- nor under-inclusive on realistic
orders, and the deliberate no-rewrite rule is honoured (dropped and logged,
destination never changed).

**Task 2.3 is answered.** `_current_dimension` pre-exists the diff
(`api.status(bot).get("dimension")`), and the diff adds no new mod call — no
new `api.*`, `_get`/`_post`, or HTTP reference in `dea6bda`. Claim holds.

**Honest failure on the Nether clear.** `mismatch_after` sets
`satisfied, strategy, reason = False, "dimension_mismatch", mismatch_after`
and names both dimensions, rather than passing. The
"not judged in another dimension" requirement is met for the evaluated path.

**Suites at the rev:** `test_dispatch_must_start` ALL PASS rc=0;
`test_stall_fixes` OK rc=0.

## Finding 1 (blocking) — the guard is broader than the spec: it refuses steps that do not depend on coordinates

The spec scopes the requirement narrowly:

> A step **whose completion depends on block coordinates** (BUILD, `clear`/`dig`/
> `excavate`, MINE at coordinates, GOTO at coordinates) MUST record the
> dimension its coordinates were grounded in...

and the code even contains the predicate that implements exactly that —
`_is_coordinate_step` (BUILD/CLEAR/DIG/EXCAVATE always; MINE/GOTO only with
coordinates), with two unit tests in `test_stall_fixes.py:397-406` pinning it.

**It is never called by the guard.** `_record_grounding` and
`_dimension_mismatch` stamp and check *every* directive, regardless of kind.
Demonstrated at `dea6bda`:

```
_is_coordinate_step(STORE_ALL)              = False    <- spec: not coordinate-bound
_record_grounding([STORE_ALL], overworld)   -> _grounded_dim stamped
_dimension_mismatch(that, the_nether)       = "dimension_mismatch: ..."  <- refused
```

Same for `COMBAT`. So a non-coordinate step is refused on a dimension change
even though the spec says it should not be.

**This is not theoretical, and it is not self-healing.** Because
`_record_grounding` never rewrites (correctly, by design), a legitimate trip
leaves non-coordinate steps permanently refused:

```
attempt 1 (overworld): grounded = minecraft:overworld
bot travels to the nether (order NAMED the nether — the drop correctly kept it)
attempt 2 (nether):    mismatch -> refused
_record_grounding again: still minecraft:overworld   (never rewritten)
next attempt:          still refused
```

Each refusal does `subtask.attempts += 1`, and at `MAX_ATTEMPTS` it replans
or fails the plan. So an order that explicitly names the Nether can have its
post-travel work (e.g. `STORE_ALL` into a Nether chest, `COMBAT`) burn every
attempt and fail — on the exact path this change is meant to *allow*. The
spec's own negative scenario ("A same-dimension step is unaffected") passes,
but the dimension-change path was never exercised with a non-coordinate step,
which is the seam between the two suites: the predicate is pinned in
isolation, and the consumer uses a different rule.

**Fix direction.** Gate `_record_grounding` (or the mismatch check) on
`_is_coordinate_step`, or stamp only coordinate-carrying directives, so the
guard matches the spec's kind list. Either way a coordinate-dependent step
must still be grounded and refused; only the over-reach should go.

## Finding 2 (blocking, smaller) — the spec's "planner rule above" was not shipped

The row lists `agent/l3_planner.py (planner prompt rule)` as in scope, and the
commit body says it adds a "planner prompt rule so the model stops emitting
cross-dimension gathers". The added requirement's guard paragraph depends on
it existing:

> The guard MUST hold even when **the planner rule above** has failed, because
> that rule is prompt-level and the model can ignore it.
> (`specs/l3-spec-driven-planning/spec.md:77`)

But `dea6bda` does not touch `agent/l3_planner.py` (its changed files are
`plan_orchestrator.py` and `test_dispatch_must_start.py` only), and
`l3_planner.py`'s last change is `88eaaa0`, unrelated. A grep for any
cross-dimension-travel rule in the prompt finds nothing. So the spec
references a rule that does not exist, and the first line of defence the guard
paragraph is written around is absent.

The guard is not inert without it (that is the point of a backstop), so this
does not make the change unsafe on its own — but a shipped spec must not
describe a rule the code does not have, and the review row believes the file
was touched. Fix: either add the prompt rule and tick the task, or drop the
"planner rule above" reference and the row's claim so the spec describes what
shipped.

## Minor (non-blocking)

- `_COORDINATE_KINDS` (`plan_orchestrator.py:1196`) is dead: defined and
  referenced nowhere, and its literal list duplicates what
  `_is_coordinate_step` builds inline. Related to Finding 1 — if the guard is
  gated on the predicate, this constant should either be used or removed.
- The post-dispatch re-read uses `eval_dim = after_dim or current_dim`, i.e.
  it trusts the earlier read when the newer one fails. That is a reasonable
  fail-safe (a failed status call must not invent a mismatch), noted only so
  it is a recorded choice.

## Deliberate items from the row, confirmed not reported as defects

- Planner rule is prompt-level and ignorable; guard is the backstop — accepted
  (see Finding 2 on the rule's actual absence).
- The drop logs and consumes, never rewrites — verified.
- Test 8e pins the dimension-read order (read 1 grounding, read 2 eval) —
  consistent with the code's two `_current_dimension` calls.

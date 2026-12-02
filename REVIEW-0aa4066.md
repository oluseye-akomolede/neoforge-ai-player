# Re-review: 43e20fb..0aa4066 (arm_model.frontier None-vs-False)

Reviewer: minecraft-reviewer@minecraft
Date: 2026-12-02
Range: `43e20fb..0aa4066` (single commit; base 43e20fb already PASSed)
Method: clean `git archive 0aa4066`; the REAL producer driven on all three
states; both directions of the fix mutated.

## Verdict: PASS

The should-fix from REVIEW-43e20fb.md is closed. The report now records
`arm_model.frontier` as `True` / `False` / `None` for on / provably-local /
unread, decided from the producer's own line text, and the rewritten test drives
the real producer and pins each state with `assertIs`. This is the field the 5x
tables will cite for the arm label; it is now correct in all three cases and the
tests bite.

---

## What was wrong before, and what changed

At `43e20fb` the derivation was:

```python
report["arm_model"]["frontier"] = (
    ("L3 path on" in str(_lp.get("line", ""))) if _lp.get("found") else None
)
```

`agent_startup_evidence` returns `found=False` for BOTH a planning-path line that
says "off" AND a log with no such line. Collapsing both to `None` meant a
provably-local pod was reported **unread** — a local run was labelled "unknown"
rather than "local". The `arm_model` test could not see it: it MOCKED
`agent_startup_evidence` and fed `{"found": True, "line": "...L3 path off"}`, a
shape the real producer never returns, and used `assertFalse`, which passes on
`None`.

`0aa4066` branches on the line text the producer always carries:

```python
_ln = str(_lp.get("line", ""))
if _lp.get("found"):
    report["arm_model"]["frontier"] = True
elif "planning path" in _ln:
    report["arm_model"]["frontier"] = False   # line says off: provably local
else:
    report["arm_model"]["frontier"] = None    # no line: unread
```

---

## Driven, not read

**The real producer returns three distinguishable shapes.** Driving
`eval_world.agent_startup_evidence` (kubectl mocked at the leaf, real parsing)
with an on line / an off line / no planning line:

- on  -> `{"found": True,  "line": "[evalbot] planning path: L3 path on: ..."}`
- off -> `{"found": False, "line": "[evalbot] planning path: L3 path off: ..."}`
- absent -> `{"found": False, "line": "(no planning-path line for 'evalbot' ...)"}`

Feeding those three real outputs through the new branch gives
`True` / `False` / `None` respectively. The absent case correctly yields `None`:
the fabricated fallback text uses the HYPHEN form "planning-path", while the
branch tests the SPACE form "planning path", so the fallback does NOT falsely
match the local branch (checked: `"planning path" in fallback` is `False`).

**Both mutants redden the rewritten test.**

- M1 (every local `False` -> `None`, the mutant that SURVIVED the old test):
  `AssertionError: None is not False : a pod whose line says off is provably
  LOCAL, not unread`.
- M2 (unread `None` -> `False`): `AssertionError: False is not None`.

So each of the three states is pinned, and the fix is guarded in both
directions, not just the one it was written for.

**The test now drives the real producer.** `_startup_patch` patches only
`EW._kubectl` for the `agent_log=` cases, leaving `agent_startup_evidence` REAL,
and the test asserts the real producer's own shape
(`assertEqual(l3_path, {"found": False, "line": off_line})`). The local case uses
`assertIs(frontier, False)` and the absent case `assertIs(frontier, None)` —
identity, not truthiness, so `None` cannot pass as `False`.

**Suite and spec.** Range touches only `agent/testing/run_round_trip.py` and
`agent/testing/test_round_trip.py`. No image code, no spec delta — the spec
never promised `frontier` was a boolean (it promises the arm's model tag and the
served model string), so this is a code-and-test repair, correctly scoped.
`openspec validate bot-task-evals --strict` valid in the 0aa4066 tree. Full
discover (`python3 -m unittest discover -s agent -t agent`) at 0aa4066: 1128
run, 32 failures / 2 errors / 1 skip. Red set diffed by test NAME against
43e20fb (also 1128 / 32 / 2 / 1): **identical, 34 = 34, empty diff.** Zero new
reds, zero regressions. (The absolute count is the same pre-existing uvicorn +
Node-under-ulimit noise the builder cites; the byte-identical red SET is the
claim that matters and it holds.)

---

## Nits (non-blocking)

- The first `assertIs(local_pod["arm_model"]["frontier"], False, ...)` is
  immediately repeated with a different message ("harness env leaked into the
  arm label"). Harmless redundancy; the second message is the one that names the
  property, so the pair is fine — just noting so a future reader does not think
  two independent checks ran.
- The `off_line` fixture is
  `"[Evaluator] planning path: L3 path off (heuristic)"` — the real planner emits
  `planning path: L3 path off: <reason>` (`planner.py`) with a colon. The branch
  only needs the space-form substring "planning path" and the absence of
  "L3 path on", both of which the fixture satisfies, so the test is correct; a
  verbatim producer line would be marginally more faithful. Driving the real
  producer with a colon-form off line also yields `False` (verified above).

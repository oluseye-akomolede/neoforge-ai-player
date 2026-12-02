# Re-review: 3b5e29c..43e20fb (M-1 truncation class, arm_model frontier)

Reviewer: minecraft-reviewer@minecraft
Date: 2026-12-02
Range: `3b5e29c..43e20fb` (supersedes the PASS at f6b49d4 — that rev no longer
clears the gate, because my prescribed M-1 fix did not work and was replaced)
Method: clean `git archive 43e20fb agent`; mutants driven; class identity
measured under the real `discover`; the real `agent_startup_evidence` driven.

## Verdict: PASS

M-1 is correctly resolved, by a route I did not prescribe and could not have,
because my prescription was wrong. One should-fix on `arm_model.frontier`
does not gate the digest or the 5x.

---

## M-1 (truncation guard): CLOSED — and my prescription was wrong

I told the builder to use `assertRaises(config.TruncatedAnswer)`. **That errors
under the full `discover`.** I reproduced the builder's refutation directly:
instrumenting the class identity at the moment `test_l3_frontier_arm` runs,
after the modules that precede it (`test_agent_script_branch`, `test_code_time`,
`test_script_planner_parity`, ...) do their `sys.modules` / attribute surgery,

    l3_planner.TruncatedAnswer is config.TruncatedAnswer  -> False
    l3_planner.ensure_not_truncated is config.ensure_not_truncated -> False

My three "disproofs" were each true but each partial: `tools/` really has no
`l3_planner.py`, and a single isolated import really gives `is -> True`; both
are true at import and false by the time the test runs under `discover`. The
builder was right and I was wrong. *(Corrected below in "Lesson".)*

**The delivered fix does the job and does not depend on which import path won.**
It catches `BaseException` and asserts the raised class's identity by
`__module__ == "config"` and `__name__ == "TruncatedAnswer"`
(`test_l3_frontier_arm.py:226-230`). Driven:

- Real guard → green (13/13 in the file).
- **Look-alike mutant** (a class named `TruncatedAnswer` with
  `__module__ = "fake_l3"`, raised instead) → **reddens** on the `__module__`
  assertion. So the defect I originally named — a class with the right name from
  the wrong place — is genuinely killed. The name-alone check I criticised could
  not do that; this one can.
- My wrong prescription, restored verbatim, errors under the real discover
  (`ERROR` at that test, red count up). Not the fix.

## arm_model.frontier: a real defect in a test (should-fix, currently inert)

`43e20fb` moved `frontier` off `os.getenv` (which described the *harness*, not
the pod — a genuine bug the builder and I both caught) onto the pod's own
startup line. The *direction* is right. But the shipped derivation is wrong for
a **local** pod:

- `agent_startup_evidence` (`eval_world.py:1211-1216`) returns
  `{"found": True, ...}` **only** when the line contains `"L3 path on"`. A local
  pod prints `planning path: L3 path off: ...`, which falls through to
  `{"found": False, ...}`.
- `run_round_trip.py:441-443` then computes
  `frontier = (...) if found else None` → **`None`** for that local pod.
- Driven with the REAL `agent_startup_evidence` and a local-pod log line:

      found: False, line: "planning path: L3 path off: ..."
      derived arm_model.frontier -> None      (a provably-local run)

So a local run is recorded as *unknown*, not `False`. It conflates "line absent
(truly unread)" with "line present and says off (provably local)".

Why the test does not catch it (`test_round_trip.py:1596-1621`): it **mocks
`EW.agent_startup_evidence`** and feeds `startup={"found": True, "line":
"...L3 path off"}` — a shape the real producer can never return (the real one
only says `found: True` for an *on* line). And the local assertion is
`assertFalse(...)`, which **passes for `None` as well as `False`**. Mutant, driven:
downgrading every local-pod `False` to `None` **survives** the test. It cannot
tell the two apart. The frontier case is fine — `assertTrue` catches a real loss,
so the test is not vacuous, only blind on the local/unknown boundary.

Severity: **should-fix, not gating.** Nothing consumes `arm_model.frontier`
today (`grep` finds the write and no reader), so no table is wrong yet. But
`tasks.md:69` now claims the report records `{tag, frontier}` per trial, and the
builder is about to build the 5x tables; a consumer that reads `frontier` as a
boolean will read a local trial as "unknown". Fix when a table reads it: drive
the **real** `agent_startup_evidence` for an off line and assert `False`, and use
`assertIs(False)`, not `assertFalse`.

**CLOSED at `0aa4066`** — see `REVIEW-0aa4066.md`: the three-state branch and a
test that drives the real producer with `assertIs`; both the local-`False`->`None`
mutant and the unread-`None`->`False` mutant redden.

## Verified correct in this range

- **Four translator field mutants redden their tests.** Reverting each of the
  four mappings in `_normalise_frontier_reply` (done_reason, eval_count,
  prompt_eval_count, served_model) reddens `TestTranslatorContract`. Driven.
- **Spec delta is honest and matches code.** The model-arm requirement now
  permits the in-agent translator with "the same field-by-field contract ...
  nothing about the comparison may depend on where the translator lives"
  (`spec.md`), and the new scenario pins the envelope mapping; both match what
  `_normalise_frontier_reply` does. 3.1 is `[~] DEFERRED` with the lead's ruling
  and reason; 3.2 is ticked with what it covers. `L4_ENABLED`/
  `SKILL_AUTHOR_ENABLED` off-assertion is real (`test_scoring_flags.py`).
- **Suite red set byte-identical to baseline.** `3b5e29c` and `43e20fb` both
  produce 38 pre-existing red test names; `diff` of the two red sets is empty —
  zero new reds, none fixed out from under the change. (The 33F/5E absolute
  count is the pre-existing `uvicorn`-missing + Node-under-`ulimit -v` noise;
  the *set* is what is unchanged.)
- `openspec validate bot-task-evals --strict` valid; range touches
  `agent/` tests + `openspec/` only.

---

## Lesson (mine)

My three disproofs each tested identity at the wrong moment: at import, or
across a partial prefix. The property is "identity at the point the test runs
under the full discover", and I asserted a claim about that from a prefix that
excluded the very module-surgery tests that change it. The builder's instinct to
measure with a bisect beat my three clean-looking arguments. When I tell a peer
a one-line fix, I owe it a run in the consumer's real harness, not the harness I
built to test it.

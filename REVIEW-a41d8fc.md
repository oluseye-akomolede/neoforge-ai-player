# Review: 322b972..a41d8fc (pod template secret wiring, frontier thinking field, spend cap)

Reviewer: minecraft-reviewer@minecraft
Date: 2026-12-03
Range: `322b972..a41d8fc` (322b972 is my prior PASS tip)
Method: clean `git archive a41d8fc`; every claim driven, not read.

## Verdict: CHANGES NEEDED

Two must-fix, both in the "ships but never runs" class: the spend cap is never
called by any production path, and the template wires the provider key to an env
var the frontier planner does not read. The three fixes the commit is *about*
(thinking field, reasoning-token accounting, switch-off) are correct and driven.

The 5x run in flight is local-arm only, so neither defect is overspending today.
Both must be fixed before any frontier trial is started.

---

## F-1 (must-fix): the $4 spend gate has no production caller

`l3_planner.assert_can_start_trial()` is the gate that refuses to start a trial
at the $4 stop mark under the owner's $5 cap. It is correct in isolation, and
`test_the_gate_refuses_to_start_a_trial_at_the_stop_mark` proves it raises.

But **nothing in the product calls it.** Repo-wide census (excluding tests):

```
$ grep -rn "assert_can_start_trial" agent/ | grep -v test_
<none>
```

Every caller is in `agent/testing/test_l3_frontier_arm.py`. No trial driver —
not `run_round_trip.py`, not any evaluate/loop module — consults it before
starting a trial. So the accumulator (`charge_call`) accrues spend for frontier
calls, and no code ever reads the total to stop. The cap is documentation.

The test demonstrates the gate *works when called*; it does not establish that
anything *calls* it. That is the exact shape of "a passing gate can be inert":
the assertion is real, the wiring is absent.

Suggested fix (reviewer seat does not implement): call
`assert_can_start_trial()` at the start of each trial, before any frontier call,
and make the caller raise/abort the run rather than the test. Add a test that
drives the *trial entry point* (not the predicate) with a pre-charged spend over
the mark and asserts the run refuses to start.

## F-2 (must-fix): the template sets `DEEPSEEK_API_KEY`, the frontier planner reads `L3_FRONTIER_KEY`

The pod template references the provider key by `secretKeyRef` into env
**`DEEPSEEK_API_KEY`**. That is a legitimate existing variable — `skill_author.py`
and `l5.py` consume it for their own DeepSeek calls, so the template is right for
*them*.

The frontier planner, however, reads its bearer key from a **different** env var:

- `l3_planner.py:90`: `L3_FRONTIER_KEY = os.getenv("L3_FRONTIER_KEY", "")`
- `l3_planner.py:140`: the `Authorization: Bearer` header is built from it.

The template never sets `L3_FRONTIER_KEY`. Driven: with the template's own env
(`DEEPSEEK_API_KEY` set, `L3_FRONTIER_KEY` unset) and both frontier URL+model set
to turn the arm on, `l3_post` emits **no `Authorization` header** — the frontier
call goes out unauthenticated. A `401` is then received, which the re-grade path
would treat as a model failure, corrupting an arm comparison rather than failing
loud.

Why the suite is green: `test_l3_frontier_arm` patches `l3_planner.L3_FRONTIER_KEY`
directly, so the tests exercise the planner with a key present and never touch the
template→code wiring. The green suite excludes the half that ships.

Note the spec does not catch this: "The frontier credential is referenced, never
materialised" (spec.md:114) requires `valueFrom`, by name only — which the template
does. The var-name mismatch is a code/wiring defect the spec is silent on.

Suggested fix: have the template's frontier key land in `L3_FRONTIER_KEY` (add a
`secretKeyRef` for it, or have `l3_planner` fall back to `DEEPSEEK_API_KEY` if the
intent is one shared key). Add a test that builds the planner's key from the
*template's env var set* and asserts the header is present.

---

## Verified correct in this batch

- **Frontier thinking field matches the local arm.** The frontier body now sends
  DeepSeek's `thinking: {"type": "enabled"|"disabled"}` from `LLM_THINK` instead
  of Ollama's `think`. With the default `LLM_THINK=false`, frontier sends
  `disabled` and local sends `think:false` — the two arms are aligned, closing the
  "frontier ran thinking-ON vs local OFF" divergence the builder named. (Note:
  `frontier_thinking_field()` at `l3_planner.py` is shadowed by the payload's
  `thinking` when the caller's payload already carries it — same value, harmless
  redundancy, not a defect.)
- **Reasoning tokens are logged, never double-charged — driven.** `charge_call`
  reads `reasoning_tokens` into `rt`, logs it, and the cost formula charges only
  `completion_tokens` (`ct`); `rt` is never in the cost. I built the
  double-charge mutant (add `rt` to the output cost) and
  `test_reasoning_tokens_are_not_charged_as_extra_output` reddens with the exact
  arithmetic: `0.63 != 0.42` (the 500 000 reasoning tokens × $0.42/M). The
  builder's corrected test asserts the money, not the log line, and it bites.
  This is the one the builder asked me to drive specifically — confirmed.
- **The switch really is off with empty values — driven.**
  `frontier_enabled() = bool(L3_FRONTIER_MODEL and L3_FRONTIER_URL)` returns
  `False` with both empty. Nothing in the repo sets either at trial start, so the
  image behaves as today unless an operator sets both. Confirmed.
- **No secret value in the template.** A census for literal key material in
  `pod-template.yaml` finds none; the key is `secretKeyRef` only.

## Suite / regression

Full discover (`python -m unittest discover -s agent -t agent`) at parent
`322b972` and tip `a41d8fc`: **34 red lines each, red set byte-identical (empty
diff)**. This range introduces no new failing test. (The builder cited "two
pre-existing failures `test_a_real_trial_end_to_end` / `test_shipped_prompt`" —
neither name exists anywhere in the tree. The pre-existing reds are real, but not
by those names; since the set is identical at parent and tip, this range caused
none of them regardless of their labels.)

---

## Not blocking, for the record

The in-flight 5x run on digest `43fb5757` is local-arm only (`frontier_enabled()`
is False), so F-1 and F-2 are latent, not active overspend. They gate any
frontier run, not the local re-label.

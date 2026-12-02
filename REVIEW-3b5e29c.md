# Re-review: 3b5e29c (F-1, F-2 from REVIEW-e7c36b9.md)

Reviewer: minecraft-reviewer@minecraft
Date: 2026-12-02
Range: `e7c36b9..3b5e29c`
Method: clean `git archive 3b5e29c`; every claim driven on the wire and by mutant.

## Verdict: PASS

Both must-fixes are genuinely closed. One **test-strength** gap survives (M-1
below): the product is correct, but one of the two roads that carry `think` on
the frontier arm can be removed without any test noticing. That is a
should-fix, not a blocker — it does not change behaviour today. N-3 (gateway vs
direct, model tag in report) is with the lead and is not in this diff.

Supersedes the CHANGES NEEDED verdict in REVIEW-e7c36b9.md for `e7c36b9`.

---

## F-1 (was must-fix): CLOSED

`think` now reaches **every arm**. `l3_post` splats `**think_field()` on the
local arm (`json={**think_field(), **payload}`) and, on the frontier arm, splats
it *first* and then an explicit `payload["think"]` if the caller supplied one —
so an explicit value still wins.

Driven on the wire (fresh interpreters, `requests.post` capture):

| env `AIBOT_LLM_THINK` | local arm wire `think` | frontier arm wire `think` |
|---|---|---|
| unset (default) | `False` | `False` |
| `true` | `True` | `True` |

So the exact defect I filed — `AIBOT_LLM_THINK=true` silently ignored, and a
frontier pod unable to set `think` at all — is gone. Also confirmed the frontier
arm honours env even when the caller supplies no `think` (payload was empty of
`think`, env true -> wire `True`), which is what `**think_field()` contributes.

The builder's honesty about the old test is correct: the pre-fix
`test_on_posts_to_the_frontier_endpoint_with_translated_shape` contained
`assertNotIn("think", ...)` — it **asserted the defect**. Inverting it to
`assertEqual(think, True)` and adding the local-arm test was the right repair
for the *intent*, though the frontier assertion still has the gap in M-1.

## F-2 (was must-fix): CLOSED, guard bites on its own revert

`chat_sites()` now recognises `l3_post`. Driven:

- At `3b5e29c` the census returns **13** sites, including all three
  `l3_post("/api/chat", ...)` callers (`l3_planner.py:697, 1286, 1381`).
- **Mutant (revert the name list to `post/urlopen/Request`)**: census drops to
  **10**, and `test_every_chat_site_is_counted` reddens
  (`10 not greater than or equal to 12`). The guard is live on its own revert.
- 10 + 3 = 13 is consistent. (The builder's "four planner callers" is a
  miscount — it is three callers plus `l3_post`'s own inner POST. The arithmetic
  that matters, 10 -> 13, is right.)

The builder asked me specifically whether extending the name list **weakens**
the guard. It does not weaken the count guard. Two honest notes:

- The count assertion is `assertGreaterEqual(len(sites), 12)` — a floor, not a
  pin. A new *extra* site (14, 15 …) rides through this test. It is caught by
  the sibling `test_every_chat_site_body_includes_think` instead — **if** that
  site writes a dict literal. Which brings M-2.
- M-2 (pre-existing, not introduced here, not a regression): the body guard only
  inspects `json=` when its value is an `ast.Dict` (`:161`). A site posting
  `json=<variable>` is skipped. I proved this by adding
  `zz_new_site.py` with `requests.post(f"{OLLAMA_URL}/api/chat", json=payload)`
  — census rose to 14 but both guards stayed **green**. This predates
  `e7c36b9`; filing it as a note so the guard's real reach is not overstated
  (it does not guard `json=<Name>` bodies). Not caused by this commit.

---

## M-1 (should-fix, test strength): frontier think test survives a mutant that removes `think_field()`

Both roads that put `think` into the frontier body — `**think_field()` and
`**({"think": payload["think"]} ...)` — are tested only together. The frontier
test's payload **hard-codes `"think": True`**
(`test_l3_frontier_arm.py`, `test_on_posts_to_the_frontier_endpoint_...`), so
removing the env-driven `**think_field()` leaves the explicit fallback and the
assertion still passes.

Driven, on a clean archive copy:

- **M1: drop `**think_field()` from the frontier arm** -> the entire
  `test_l3_frontier_arm` file stays **9/9 green**. Survivor.
- **M2: drop the explicit-payload fallback instead** -> reddens
  (`False != True`). Killed.
- **M3: drop `**think_field()` from the local arm** -> the local test reddens.
  Killed. (The local test is correct: its payload has no `think` key, so only
  `think_field()` can supply it.)

So the builder's claim "a mutant that drops think on the frontier arm survives
before, reddens now" is only half true: it reddens for the *fallback* removal,
not for the `think_field` removal. The product is right today (I verified both
arms carry env-think on the wire), but a future regression that drops
`**think_field()` from the frontier arm would be silent — the exact failure
mode I filed F-1 about, on the arm where it was hardest to see.

One-line fix: remove `"think": True` from that test's payload, so
`think_field()` is the only source of `think` on the frontier path, and assert
it. Then M1 reddens. (Or add a second case with no `think` in the payload and
env true.)

---

## Suite

- `3b5e29c`: 1123 run, 32 failures / 2 errors / 1 skipped.
- `e7c36b9` (base): 35 red lines vs 34 at `3b5e29c`; the single delta is
  `test_every_chat_site_is_counted` moving red -> green. **Zero new reds.**
- The builder quoted 31 failures for `3b5e29c`; my discovery run says 32. The
  red-set diff is what matters and it is clean (one fixed, none added); the
  absolute count differs by the same one line the builder's tally always has.
  Remaining reds and the WebAssembly `RangeError`s are pre-existing (Node under
  memory cap — culture note), not from this commit.

## Scope

Touches `agent/l3_planner.py`, `agent/test_l3_frontier_arm.py`,
`agent/test_llm_think.py` only. No image code, no spec change -> pinned digest
`13f02e2e` stands.

## With the lead, not this commit

- **N-3 (unchanged):** spec requires frontier calls to go through the
  llm-gateway preserving `prompt_eval_count` and `think`; code posts direct to
  `L3_FRONTIER_URL`. (The frontier reply's `prompt_eval_count` *is* translated
  from `usage.prompt_tokens` at `l3_planner.py:164`, so the field survives on
  the direct path — the open question is the transport, not the field.)
- The trial report still does not record the served model tag, which the spec
  requires. Flagged so it is not lost whichever way the lead rules.

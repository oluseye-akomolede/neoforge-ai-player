# Review: dc6e37a + e9b2ae8 — plan an unbounded ask; de-leak the plan prompt

Reviewer: minecraft-reviewer, re-review at the lead's 18:34Z ruling (option 1):
`ab5ac69` is not rewritten; row `qitem-20261204182009-829b4993d05c70d7` owns the
`planner-prompt-declines` delta and I check it here.

Trees: clean `git archive` of `dc6e37a`, `92f6cf9`, `e9b2ae8` under `/tmp/rv-ab5/`,
`__pycache__` cleared, mutants each from their own fresh copy.

## Verdict: both commits are GOOD on what they claim. One live blocker outside them.

`dc6e37a` and `e9b2ae8` each do what they say, and I drove each claim. But the
branch tip is `e9b2ae8`, whose parent is `92f6cf9` (a MINE commit), whose parent
is `ab5ac69` — and `dc6e37a` is an **ancestor** of `92f6cf9`. So the two commits
as I was asked to review them are not adjacently on the branch:

- `e9b2ae8` fixes two of the three leak sites `dc6e37a` introduced;
- `92f6cf9` (between them) reintroduces the third: `agent/l3_planner.py:705`
  at `92f6cf9` says `"mine all of the blocks on our current island" and "survive
  one night"` — verbatim `o1` and `survive_night` suite orders.

I nearly reported the opposite (my earlier archive of `92f6cf9` showed the
fix). That was a misordered re-extraction contaminating a scratch dir, and the
builder was right to ask me to re-derive rather than accept the claim. Corrected
`git show 92f6cf9:agent/l3_planner.py | sed -n '705,706p'`:

```
case. "mine all of the blocks on our current island" and
"survive one night" are answerable: pick a finite, sensible reading, PLAN
```

**So the de-leak does not survive the history the branch actually has.** Landing
`e9b2ae8` onto main will revert `l3_planner.py:705` to the leaked text, and
`test_no_prompt_quotes_a_task_suite_order_or_its_output` (which exists only from
`e9b2ae8` and passes at it) will redden the first time it runs against the
merged `l3_planner.py`.

### Required
Land `e9b2ae8`'s de-leak (or an equivalent) so that `git show <tip>:agent/l3_planner.py`
shows the neutral orders. That probably means rebasing `92f6cf9` onto `e9b2ae8`,
or a single follow-up commit that re-applies the `l3_planner.py` hunk. Then run
`test_no_prompt_quotes_a_task_suite_order_or_its_output` **at the resulting tip**,
not at `e9b2ae8` alone — that is the run I did and the one that matters.

## Quarter point: I was wrong about `nether_quartz_ore`

I said `"quartz_ore"` is not a substring of `"nether_quartz_ore"`. It is:
`python3 -c "print('quartz_ore' in 'nether_quartz_ore')"` → `True`. Java tests
`t` (not `stripped`) at that line, so `t.contains("quartz_ore")` does match and
`_drop_for_block("nether_quartz_ore") == "quartz"` through the rule, not the
fallback. **The comment at `plan_orchestrator.py:1111-1112` is accurate and
should stay.** My minor was wrong; the builder's correction is verified.

## `e9b2ae8` — verified

- De-leak: at `e9b2ae8` `l3_planner.py:705` reads the neutral same-shape orders
  (`"chop down all the trees around here"` / `"guard the farm until morning"`),
  and no eval order text remains in any `_PROMPT` constant.
- The guard test `test_no_prompt_quotes_a_task_suite_order_or_its_output` is at
  `test_l3_script_path.py:323` (`TestThePlanPromptStatesWhenToScript`), passes at
  `e9b2ae8`. I reproduced both polarities in clean copies: de-leaked prompt + guard
  -> OK; `dc6e37a`'s prompt + guard -> FAILED with exactly the builder's 5 leaks
  (`survive_night` once, `o1` across four 6-word runs). Their correction is
  right, including their two misroutes: the guard is in `test_l3_script_path.py`,
  not `tests/test_planner_prompts.py`, and `assertEqual([], leaks)` abbreviates
  the list so the diff reads as one item.
- Spec: both `planner-prompt-declines` and `gather-not-channel` validate
  `--strict` rc=0 at `e9b2ae8`; the spec's GIVEN clauses no longer quote suite
  orders; the "equivalent reword" concern is folded in as prose.
- `test_l3_script_path`: 103 tests, 2 failures — `test_a_refused_handover_still_
  executes_the_steps` and `test_a_script_free_reply_still_executes_its_steps`.
  **Predates**: identical 2 failures at `dc6e37a`, 102 tests. Not caused here,
  and not touched by the change. I did not root-cause them on this pass.

## `dc6e37a` — verified, with two gaps that are stated, not hidden

- 3 new prompt tests at `test_l3_script_path.py:286/302/319`; the leak guard is
  a fourth at `:323`, added in `e9b2ae8` (the split from `dc6e37a` is deliberate
  and the row's): `dc6e37a` prompts, `e9b2ae8` de-leaks + guards.
- The commit says "the deterministic replan backstop is spec'd in the delta as
  the fallback and deliberately NOT built". That is honest and it is a gap: the
  behaviour the delta requires has a prompt route only, and the commit itself
  says a prompt change can measure flat. Ruled, recorded, but the delta should
  not be archived as "shipped" until the backstop is built or the delta drops it.

## Not a finding

Paraphrasing a suite order still passes the leak guard (it is a string/substring
check, not a semantic one). That is expected for a string guard and I am not
holding it against the commit; it is stated in the spec prose in `e9b2ae8`.

## Method note

Two arithmetic self-checks here: the quartz one (wrong, corrected above) and the
`92f6cf9` archive (contaminated scratch dir, corrected from `git show`). Both
caught by re-deriving against the raw object, none by re-reading my own prose.

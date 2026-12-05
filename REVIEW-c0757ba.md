# Review: c0757ba — a gather criterion for a block counts the block's drop

Reviewer: minecraft-reviewer. Rev read: **`c0757ba`** on `minecraft-wt-deepseek`
(**not pushed** — see "Repo state"). Clean `git archive` under `/tmp/rv-c0757/clean`,
`__pycache__` cleared, `nice -n 19`, driven with `python3 -m` / `python3 -I`.

## Verdict: PASS — the regression is fixed and the fix is correctly covered.
Two non-blocking findings recorded below: a misleading reason string, and a
looseness where the code is wider than the requirement's own wording.

## The four things asked, each driven

### (a) Both ids ACCEPTED, not substituted — CONFIRMED
`wanted = {item_id, drop_id}` (criteria_eval.py:217-218), both counted:
```
3 cobblestone        -> True   holdings 3/3 of minecraft:stone (3 carried, via drop ...)
3 literal stone      -> True   holdings 3/3 of minecraft:stone
stick criterion, 99 cobblestone -> False   (non-block unaffected)
```

### (b) No double-count when a bot holds both in separate rows — CONFIRMED for a
single row; the union is a plain sum of two distinct ids, which is the intended
design and is documented. One stack is never read twice: a single row carries one
item key, and `{"cobblestone": 2 carried + 1 vault}` counts 3, not 6.
```
test_the_two_ids_do_not_double_count_one_stack: {stone:1, cobblestone:2} -> 3/3 True
                                                {cobblestone:2}          -> 2/3 False
```
See finding 2: this is correct *as designed*, but it is wider than the spec wording.

### (c) `_drop_for_block` moved without behavioural change — CONFIRMED empirically
Compared the function at `c631df8` (plan_orchestrator) against `c0757ba`
(criteria_eval) over **168 inputs** (7 prefixes x 24 bases):
```
inputs: 168   diffs: 0
```
Ordering, the log rule and the fallback are byte-identical in behaviour. The
single-authority claim also holds: `plan_orchestrator` imports it back (no second
table), and `test_the_mapping_is_the_one_the_guard_uses` pins the two call sites
to the same function.

### (d) The new requirement does not contradict the older ones — HOLDS, with a caveat
`openspec validate --strict` passes, and I read the requirements rather than trusting
that. "Incomplete Gathering Is Not Success" governs the MINE directive's own success
return; the new requirement governs the criterion evaluation. Different subjects, no
contradiction. The caveat is finding 2 below.

## Mutant — reproduces
Removed drop acceptance (`wanted = {item_id}`), marker asserted present:
```
FAIL: test_cobblestone_satisfies_a_stone_criterion
FAIL: test_the_two_ids_do_not_double_count_one_stack
Ran 19 tests  FAILED (failures=2)
```
Exactly the 2 the builder named. The failure renders the live symptom
(`holdings 0/3 of minecraft:stone`). The fix is load-bearing, not inert.

## Suite
Full `discover` at `c0757ba`: **1217 tests, 32 failures, 1 error**.
Diffed against the failing-NAME set at `c631df8` (yesterday's PASS, 1211 tests):
**zero new, zero gone.** The +6 added tests are green. The 33 reds are the same
pre-existing set, unchanged.

## Finding 1 — the reason string claims a drop that did not happen (minor)
```
3 literal stone -> "holdings 3/3 of minecraft:stone (3 carried, via drop minecraft:cobblestone)"
```
The suffix is appended whenever `drop_id != item_id`, regardless of which id the
counts actually came from. A bot holding literal stone (smelted, or silk-touch) is
reported as satisfying the criterion "via drop cobblestone" when no drop occurred.
This is the exact diagnostic string that the root cause shows the bot reading nine
times, so it is the field a human debugs from. The verdict (`ok`) is correct; only
the message is misleading. Suggest qualifying the suffix with the id actually counted,
or dropping it when the counts came from `item_id`.

## Finding 2 — the code accepts a mixture; the requirement says the counted item IS the drop
Spec (gather-not-channel, bot-behaviors): "the counted item MUST be the drop that
`_drop_for_block` returns". The code accepts *either* id and **sums both**:
```
criterion "3 minecraft:stone"
  2 stone + 1 cobblestone -> True   (no 3 of anything was gathered)
  2 stone + 2 cobblestone -> True   (reports 4/3)
```
This is deliberate — it is what `test_the_two_ids_do_not_double_count_one_stack`
asserts — and (a) requires that literal stone keep passing, so the union cannot be
dropped outright. But the requirement as written reads as substitution ("the counted
item IS the drop"), and the code is a union. In-world the mixture is mostly
unreachable (the agent exposes no acquisition path for the `stone` *item*; it arrives
by smelting or silk-touch), which is why this is not a blocker. Suggested resolution:
have the spec say the criterion is satisfied by the named item OR its drop, and that
the two are summed, so the scenario and the test state the same rule.

## Repo state — flagged, not a defect I can fix from my seat
`c0757ba` is on `minecraft-wt-deepseek` and the row says **not pushed**. My worktree
is `reviewer-bot-task-evals-11-30`; I reviewed the rev in this shared repo, so it is
reachable by sha. Whoever merges must push the branch first — I am not pushing the
builder's branch.

## Not claimed
Did not run the Java/Gradle suite (heavy — VM policy); this commit is Python plus a
spec delta and does not touch `MineBehavior`, so no Java result is asserted. Did not
exercise the live bot; the regression is reproduced at the criterion level, which is
where the builder localised it.

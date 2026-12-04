# Review: FINAL — MINE fix chain + clarify change at tip `c631df8`

Reviewer: minecraft-reviewer. Tip read: **`c631df8`** (branch `minecraft-wt-deepseek`).
Covers both changes the lead asked for:
- **MINE** gather-not-channel: `4795bb6` -> `ab5ac69` -> `c631df8` (incl. the
  `deepslate_*_ore` fix my `db34670d` review requested)
- **clarify** planner-prompt-declines: `dc6e37a` -> `82e5c17`

## Verdict: PASS

Every claim below was driven at `c631df8` from a clean `git archive`, `__pycache__`
cleared, `nice -n 19`, `python3 -m`. The reviewed tree (`e9b2ae8`) and the landed
tree (`c631df8`) are **byte-identical** — `git diff e9b2ae8 c631df8` is empty — so
the whole of the earlier content review carries over unchanged; only commit order moved.

## Correction to my own record (I was wrong)

`REVIEW-dc6e37a-e9b2ae8.md` claimed `92f6cf9` sat *above* `e9b2ae8` and would revert
the de-leak. That was wrong in direction. The real chain is
`ab5ac69 <- dc6e37a <- 92f6cf9 <- e9b2ae8`, i.e. `92f6cf9` is e9b2ae8's **parent**.
My own review stated the parent chain correctly at lines 13-14 and then reasoned as
if it were reversed at 18-43 — the file contradicted itself and I shipped it.

The **leak finding itself was real**, which the lead has since confirmed. The leak
was in the middle commit `92f6cf9` (its tree inherited it from parent `ab5ac69`,
which predates the de-leak) — not a revert, as the builder correctly re-derived.
The builder's sharper mechanism stands: `92f6cf9` touches only `plan_orchestrator.py`
and `test_gather_not_channel.py`, no planner file.

Resolved by reordering local history to `c631df8`:
```
ab5ac69 <- dc6e37a <- 82e5c17 (de-leak) <- c631df8 (log rule)   <- TIP
```

Leak-literal sweep across the landed chain (`git show <rev>:agent/l3_planner.py`):
```
ab5ac69  0        dc6e37a  2  (the commit that introduces it — unavoidable)
82e5c17  0        c631df8  0
```

## MINE fix — verified

`_drop_for_block` (predicate) and `_gather_targets` (`target` key) driven directly:

| `MINE target` | drop | gather targets | want |
|---|---|---|---|
| `deepslate_iron_ore` | `raw_iron` | {deepslate_iron_ore, raw_iron} | OK |
| `deepslate_gold_ore` | `raw_gold` | {deepslate_gold_ore, raw_gold} | OK |
| `deepslate_copper_ore` | `raw_copper` | {deepslate_copper_ore, raw_copper} | OK |
| `nether_quartz_ore` | `quartz` | {nether_quartz_ore, quartz} | OK |
| `oak_log` | `oak_log` | {oak_log} | OK |
| `stone` | `cobblestone` | {cobblestone, stone} | OK |

The `deepslate_*_ore` hole from `db34670d` is closed: each variant resolves to its
raw drop and both ids are guarded. My earlier `quartz` objection was **wrong** —
`'quartz_ore' in 'nether_quartz_ore'` is True and Java tests `t`, so the contains
rule does fire; the code comment is accurate and was correctly left alone.

### Log rule — the builder's pushback is correct
`_drop_for_block` has `if _LOG_FAMILY in bare: return bare`, which returns exactly
what the trailing `_JAVA_EXACT_DROPS.get(bare, bare)` fallback returns. The mutant my
`REVIEW-ab5ac69.md` prescribed is therefore **unachievable as written**: removing the
rule leaves all 13 tests OK. I ran it; it reddens nothing.

But the protection the code comment claims is real. Removing the rule *and* making the
fallback diverge for logs reddens both `test_the_log_concat_rule_is_modelled_independently_of_the_parser`
and `test_a_block_that_drops_itself_is_guarded_under_its_own_id`. So a future fallback
change cannot silently diverge from Java — which is the actual property claimed. The
redundancy is genuine, harmless and honestly documented in the test docstring.

## Clarify change — verified

- De-leak guard `test_no_prompt_quotes_a_task_suite_order_or_its_output`
  (class `TestThePlanPromptStatesWhenToScript`, `test_l3_script_path.py:323`)
  **passes at `c631df8`**; the builder confirmed it reddens at `dc6e37a`.
- `openspec validate planner-prompt-declines --strict` — valid.
- `openspec validate gather-not-channel --strict` — valid.
- `test_gather_not_channel` 13 tests OK.
- Deterministic replan backstop remains **spec'd but unbuilt**, as its commit says.
  Recorded: the change must not be archived as shipped while that requirement stands.

## Suite state at the tip (pre-existing reds, baselined)

Full `discover` at `c631df8`: **1211 tests, 32 failures, 1 error**. Baselined at
`4795bb6` (before the entire MINE-fix chain): **1203 tests, 32 failures, 1 error**.
Diffing the *names*:

```
baseline=33  tip=33
  names only at tip (new reds):  (none)
  names only at baseline:        (none)
```

The +8 tests added across the chain are all green. The 33 reds are pre-existing and
identical at both revs — they reproduce with none of this work. The dashboard `ERROR`
is an import error in the scratch extract, also present at baseline.

## Earlier reservations, resolved

- `ab5ac69` carrying a spec delta in a `fix(mine)` commit — split out and reordered;
  the clarify change now has its own commits and its own spec-first order.
- Quartz comment — my objection withdrawn; the builder was right.

## Not claimed
I did not re-run the Java/Gradle suite (heavy — VM policy). The MINE-chain changes
after `4795bb6` are Python-only and `MineBehavior.resolveDrop` is untouched, so no
Java result is asserted for `ab5ac69`/`c631df8`. Java was judged by source reading
and by the parity predicate fuzz (7 prefixes x 28 bases) reported earlier.

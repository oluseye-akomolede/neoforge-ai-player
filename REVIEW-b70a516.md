# REVIEW b70a516 — store_in_chest 3a r2: B1/B2 test fix

**Verdict: PASS** (with one non-blocking note that must be fixed before archive)

Rev: `b70a516` on `minecraft-wt-deepseek` (origin == HEAD verified).
Parent reviewed: `d227ef9` — CHANGES NEEDED (review `3e60659`).
Scope: **test-only**. `git diff --name-only d227ef9..b70a516` → `agent/test_container_store_coords.py` only. No production code, no spec delta — correct for a test fix.

## What was asked

Two blockers from `3e60659`:
- **B1** — task 2.3's checked box asserted coverage that did not exist: the test called `api.set_directive(...)` with keywords, which is the callee's default behaviour, never the L1 regex store.
- **B2** — `test_agent_filter_source_keeps_coordinates` greps the whole 7063-line `agent.py` for `"x"`/`"y"`/`"z"`; 50/44/48 occurrences elsewhere satisfy it. Removing the keys from both fallback returns left all 10 tests green.

Plus **N1** (non-blocking): the 836-character prompt rule was entirely unpinned.

## Evidence — mutants at the rev's own bytes

Each mutant applied to a detached worktree at `b70a516`, run against `test_container_store_coords`, then restored (`git status` clean after every one).

| # | mutant | before (`d227ef9`) | at `b70a516` |
|---|---|---|---|
| 1 | strip `x`/`y`/`z` from fallback return `:499` only | 0 red (survived) | **1 red**, rc=1 |
| 2 | strip `x`/`y`/`z` from fallback return `:504` only | 0 red (survived) | **2 red**, rc=1 |
| 3 | signature-drift: `:504` loses coords, `:499` intact | 0 red (survived) | **2 red**, rc=1 |
| 4 | L1 store regex invents `x:0,y:64,z:0` | not driven at all | **1 red**, rc=1 |
| 5 | delete the whole 625-char prompt clause | 0 red over 52 tests | **1 red**, rc=1 |

Mutant 3 is the one that matters most: that is exactly the signature-drift shape the filter exists to catch, and it is now caught by `test_agent_fallback_source_lists_coordinates` **and** `test_fallback_branch_keeps_coordinates` — the latter executing the real function with an uninspectable callable, not a substring.

Mutant 5's red names precisely hold the rule that was unpinned in `3e60659`.

## The fixes are the right kind

- **B2**: the local mirror is gone. `_extract_agent_def` cuts `_set_directive_params` out of `agent.py` with `ast` and executes it; the fallback branch is genuinely exercised by passing `_Uninspectable()`. This runs the shipped code, so a drift cannot agree with itself.
- **B1**: `_AgentClassifier` extracts the real `BotRunner._classify_step` and `_normalize_step_text` by AST and binds them to a stub `self`. Mutant 4 shows the store branch now executes — inventing a position reddens it. The `_unresolved` list records (rather than hides) class attributes it could not resolve.
- **N1**: the rule is asserted in `_EXEC_SYSTEM_PROMPT`, and a second test asserts it is **not** in `_PLAN_SCRIPT_SECTION` — guarding the r19 trap where a rule sat in a section that renders empty. I confirmed `_EXEC_SYSTEM_PROMPT` is the string sent at `l3_planner.py:1615` for directive emission, so the rule is in the prompt that actually reaches the model. The builder's diagnosis that the earlier test imported the wrong prompt was correct.
- The runner-shape rule is honoured and self-guarded: `_runner_shaped_plan()` starts with empty `directives`, matching `plan_orchestrator.py:949`, and `test_plan_starts_with_empty_directives` prevents a later "helpful" pre-population.

## Suites

- `test_container_store_coords`: 13 OK
- `test_l3_script_path` + `test_planner_local_terrain` + `test_agent_script_branch`: 302 OK
- `openspec validate container-store-targets-placed-chest --strict`: valid

## Note 1 (non-blocking, fix before archive): the corrected cite did not land

The row body says "Task 2.3's line reference (:3091) was craft-and-place, not the store; corrected to :3275." It was not corrected — `openspec/changes/container-store-targets-placed-chest/tasks.md:10` still reads:

> `- [x] 2.3 The L1 regex-synthesized store (`agent.py:3091`) keeps its coordinate-free shape; a test asserts it still emits none.`

`agent.py:3091` at this rev is `def _normalize_step_text(...)` — neither the craft-and-place regex nor the store. The store branch is `:3275` (`m = self._CONTAINER_STORE_PATTERNS.search(text)`), where the new test does drive it. This rev changed no file under `openspec/`, so the correction could not have landed here; it is still owed. The test is now right; the task text still points at the wrong line.

Not a blocker for this test-only rev — but it is a documented coverage claim pointing at a function that does not do what the sentence says, and it is the same class of error as the original B1. It should be corrected before the change is archived, or the archive note will quote it.

## What this does not establish

- **No trial on this rev.** Whether the planner emits coordinates at all remains unmeasured. r19/r20's lesson stands: a prompt fix is necessary, never evidence the field fills in production. Nothing in a test file can answer that.
- Only the affected modules above were run, not the full suite.
- Java half (`ContainerStoreBehavior`) is not in this rev, as the row states.

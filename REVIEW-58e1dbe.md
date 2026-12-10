# REVIEW 58e1dbe — Say plainly that api.recall() returns a string, and show the round trip

**Verdict: PASS.** No blocker. Two non-blocking notes.

Rev `58e1dbe7b674ba862d721c03fb5eb7ee8233a4ba`, parent `235ac6a`. Detached
worktree at `/home/sigmastrain/minecraft-wt-qwen/rev-58e1dbe`, nothing modified.
Row `qitem-20261210143231-a9acb1481e56377d`.

## What the change does

Four files, +117/−2:
- `agent/l3_planner.py` — the `_SCRIPT_SURFACE` line for `api.recall()` now says
  STRING explicitly, adds a three-line `JSON.parse` / `JSON.stringify`
  round-trip, and gives `api.remember` the same pattern.
- `agent/planner.py` — the same treatment for its `SCRIPT_SURFACE`, as a fenced
  JS block.
- `agent/test_l3_script_path.py` — three tests in `TestThePromptsNameTheApiTheSandboxBinds`.
- `openspec/changes/coded-agents/specs/bot-coded-agents/spec.md` — a new
  requirement with three scenarios and a "why this exists" note.

## Verified at the rev

- **`Ran 116 tests … OK`, rc=0** for `test_l3_script_path` — the touched module.
- **`openspec validate coded-agents --strict` → valid, rc=0**, in the worktree
  that holds the rev.
- **The r14s1 artefact backs every number the commit and the spec quote.**
  `/tmp/eval-trial-logs/r14s1-survive_night/agent.log` is 1401 lines with
  **exactly 385** occurrences of `unknown phase: undefined`; the other 2 of the
  387 `result:` lines read `reason='surviving night'`, so 385 is the count of
  *failing* ticks, not the trial's length. `report.json` gives `cause: timeout`,
  `elapsed_s: 861.2`. The script text at `:118` is literally
  `const state = api.recall() || { phase: 'waiting_for_night', ... };` and its
  helper at `:122` is `api.remember(JSON.stringify(s));` — the claim that memory
  round-tripped and the bug was object-access over the returned string.
- **The old wording is quoted accurately.** At the parent `235ac6a`,
  `planner.py:62` read "the string this tick started with, or `null`" and
  `l3_planner.py:574` read "the memory blob this tick started with (or null)".
  The spec says exactly that, and its inference is fair: "memory blob" reads
  like an object, and neither prompt showed a parse.

## The gate is not bypassed

The change touches both prompt surfaces, and both sit behind `script_mode`.
Checked rather than assumed:

- `l3_planner.render_script_system_prompt` (`:2141-2147`) splices
  `_SCRIPT_SURFACE if _offered else ""`, gated by `script_mode(bot_name)`.
- `planner.py` does the same at `:497-502` through `_SCRIPT_SURFACE_SLOT`.
- `l3_planner` does not carry its own copy of the gate — it does
  `from planner import script_mode` (`:35`), so the two surfaces cannot drift.

So a bot not offered scripts is still told nothing about them, and the new text
reaches only bots under a live runner.

## Mutants — all four bite, reproduced here

Each applied to a clean copy in the detached worktree, `cmp`-restored after.

| mutant | red | what it proves |
|---|---|---|
| M1 revert the L3 surface line to "the memory blob this tick started with (or null)" | 2 | The "STRING" wording is pinned by name |
| M3 drop the `if _offered else ""` gate on the L3 surface | 1 | The withholding test genuinely guards the gate |
| M4 delete the parse line from `planner.py`'s own surface | 2 | planner.py's copy is separately pinned, not shadowed by l3's |

M1 is the honest test of the change: restoring the *old* sentence reddens
`test_both_prompts_show_the_memory_round_trip` **and**
`test_the_plan_prompt_names_the_real_methods`. M3 confirms the withholding test
covers the real gate, not a copy of it.

**M4, and a correction I made to my own reading of it.** I first recorded that
`planner.py`'s `SCRIPT_SURFACE` was unpinned, because the new test's loop never
reads `planner.SCRIPT_SURFACE`. That was wrong, and the reason is the finding:

`_PLAN_SCRIPT_SECTION` (`l3_planner.py:557`) does **not** embed a copy of the
API block. It carries its own hand-kept text, 12 lines long, listing the same
`api.do` / `api.say` / `api.send` / `api.recall` / `api.remember` / `api.log`
methods. The surface enters the L3 prompt by a separate route:
`_SCRIPT_SYSTEM_PROMPT` at `:807` interpolates `{script_surface}`, fed at `:2144`
from `_SCRIPT_SURFACE` — which is `from planner import SCRIPT_SURFACE` (`:34`).

So `planner.py` contains **two** places the round-trip is documented:

1. `planner.SCRIPT_SURFACE` (`:62-71`) — the only `JSON.parse` in that file
   (`:69`), and the copy the L3 script prompt actually ships.
2. `l3_planner._PLAN_SCRIPT_SECTION` (`:574-584`) — a second, hand-maintained
   copy, with its own `JSON.parse` (`:583`), used by the L3 *plan* prompt.

Both are pinned. Removing the `JSON.parse` line from `planner.py` (`:69`)
reddens 2 — `test_both_prompts_show_the_memory_round_trip` and
`test_the_rendered_l3_prompt_carries_the_round_trip`.
`planner.SCRIPT_SURFACE` reaches that second test through
`l3_planner.py:34` → `:2144` → `:807`, so the pin is real even though no line of
the test names `planner.SCRIPT_SURFACE` directly. The test module is
`agent/test_l3_script_path.py`; 135 tests OK, rc=0 across it plus
`test_planner_script_output`.

**But that means the two copies can drift, and nothing tests that they agree.**
The change edited both by hand. A future edit to one is unpinned against the
other, and the asymmetry is real — the copies are not identical even now: the
plan-section copy shows `|| {defaults}` where the surface copy shows
`|| { /* your defaults */ }`. Not a blocker, but it is the shape that produced
several of this rig's past regressions, and it is worth a test that asserts the
two API blocks stay in step — or, better, worth splicing one from the other.

## Non-blocking notes

1. **The plan-section copy can drift from the surface copy** (see M4 above).
2. **`test_both_prompts_show_the_memory_round_trip`'s `.replace("blob", "")`
   block is weaker than it reads.** The word "blob" is still present in both
   copies at the rev — in `api.remember`'s line ("One blob, 16 KiB, last
   write wins"), which this change kept deliberately. So those two
   `assertNotIn` checks are testing that the recall *line* no longer says
   "blob", which it does not, and they hold — but they assert nothing about the
   parse.

## Not established

- **No trial on this rev.** The change is prompt text, so the only thing that
  can prove it works is a run in which a planner reads the new prompt and
  writes a parsing script — the next survive_night trial against a built image.
  Dawn remains unproven.
- **Full suite not run this turn.** The touched module only, per the seat brief.

## Verdict

PASS. The requirement describes the code and the artefacts accurately, the
change cannot reach a bot that was not offered scripts, and every claim in the
commit message was checked against the log rather than accepted. The two notes
above are cleanups, not blockers.

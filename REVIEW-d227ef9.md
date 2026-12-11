# Review: d227ef9 — store_in_chest 3a, planner half (CONTAINER_STORE carries x/y/z)

**Verdict: CHANGES NEEDED** · reviewer `minecraft-reviewer` · 2026-12-11
Rev `d227ef9` (on `origin/minecraft-wt-deepseek`, verified with `git branch -r --contains`).
Spec change `container-store-targets-placed-chest`, `openspec validate --strict` rc=0.

## What holds

The behavioural core is right and I drove it, not just read it.

- `api.set_directive` (`agent/api.py:451`) is genuinely all-or-none: `x,y,z` are written only
  when all three are `not None`; a partial set writes none of them. The new `elif` names the
  components present and prints one line. It does not `return` early, so `_post` still fires
  with a coordinate-free payload — the store proceeds down the registry path rather than
  silently vanishing.
- `test_partial_coordinates_are_dropped_entirely` and `test_partial_coordinates_are_logged_not_silent`
  both bite real mutations:
  - make the partial branch silent again (`pass` for the print) → **1 red**, rc=1
  - half-use a partial set (`and` → `or` on the guard) → **2 red**, rc=1
  Both restored byte-identical (`cmp` against a pre-mutation copy).
- The vocabulary addition in `l3_planner.py:1265` is real: flat `x`/`y`/`z` siblings, matching
  the `CONTAINER_PLACE` shape two lines below, plus a prompt rule stating all-three-or-none.
- Suites at the rev: `test_container_store_coords` 10 OK, `test_promote_default_reading` 40 OK,
  `test_planner_local_terrain` 12 OK, `test_l3_script_path` 120 OK. Spec validates --strict.

## Blockers

### B1 — the L1-store test proves a different path than it claims, and task 2.3's cite is wrong

`tasks.md` 2.3 reads "The L1 regex-synthesized store (`agent.py:3091`) keeps its
coordinate-free shape; a test asserts it still emits none." Both halves fail on inspection.

- **`agent.py:3091` is not a store.** It is `_CRAFT_AND_PLACE_SUFFIX`, a craft-and-place
  regex. The real L1 store is `agent.py:3275-3284` (`_CONTAINER_STORE_PATTERNS`, emitting
  `{"type": "CONTAINER_STORE", "target": item_str, "count": count}`).
- **`test_coordinate_free_store_is_unchanged` does not exercise it.** Its docstring says "The
  L1 regex-synthesised store builds its directive without coordinates", but the body calls
  `api.set_directive("scout", "CONTAINER_STORE", target=..., count=64)` with keywords and
  asserts no `x/y/z` key appears. That is the callee's default behaviour, not the L1 regex's.
  A caller omitting an argument cannot fail the "absent position must not appear" check —
  the mutation that would break the real L1 path is invisible to it.
- Grep confirms **no test drives `_CONTAINER_STORE_PATTERNS` or `_normalize_step_text` for a
  store at all**.

So the checked box asserts coverage that does not exist, and points at the wrong function.
This is the same class as the r20 finding the lead already made a standing rule about: a test
whose fixture does not have the shape of the real path.

### B2 — nothing pins that the agent's dispatch filter admits x/y/z; the guard test cannot fail

`AgentFilterSourceTest` exists to stop the filter from silently stripping coordinates. As written
it cannot detect that:

- `test_agent_filter_source_keeps_coordinates` asserts `'"x"'`, `'"y"'`, `'"z"'` appear in the
  **entire 7063-line `agent.py`** source string. Measured: `"x"` occurs **50×**, `"y"` 44×,
  `"z"` 48×. The assertion is satisfied by unrelated code.
- I removed `x`/`y`/`z` from **both** fallback returns in `_set_directive_params`
  (`agent.py:499`, `:504`) — the shipped failure path — and **all 10 tests stayed green, rc=0**.
- I then removed them from only the derived return at `:504` (a signature-drift mutant) —
  again **10 green, rc=0**.

`test_coordinate_keys_are_in_the_accepted_set` and `test_coordinates_survive_the_dispatch_filter`
call the **test file's own mirror** `_set_directive_params`, which derives from
`api.set_directive` — so they cannot see a change to the agent's copy. The file's docstring
claims `AgentFilterSourceTest` "pins the real source by AST"; it does not use AST, it uses three
substring checks over the whole file. The mirror-drift it says it guards is exactly what survives.

This is reachable in production: `agent.py:1760` uses `_set_directive_params()` to decide which
keys survive to `_run_directive`. If its fallback loses the coordinate keys, a patched or mocked
`api.set_directive` (the case the fallback exists for) strips every coordinate and the store
quietly falls back to the registry — the precise defect this rev exists to prevent. The drop is
logged loudly at `:1769`, so it would be visible, but not caught by any test.

**Fix**: pin the real function by importing or AST-parsing `agent._set_directive_params` and
asserting the returned set contains `x`/`y`/`z` for both the signature branch and the fallback
branch (pass a deliberately uninspectable callable to hit the fallback).

## Non-blocking

- **N1 — the 836-character prompt rule is entirely unpinned.** I deleted the whole
  `When an EARLIER subtask…` / `Do NOT invent coordinates…` clause from `_PLAN_SYSTEM_PROMPT`
  (836 chars, verified removed) and all 52 tests across `test_promote_default_reading` +
  `test_planner_local_terrain` stayed green, rc=0. Grep finds no test referencing the clause.
  The prompt rule is the actual mechanism by which the planner learns to emit coordinates, so
  it is the highest-value string in this rev and nothing guards its presence. A one-line
  `assertIn` on the prompt constant would fix it (the style used in `test_l3_script_path.py`).
- **N2 — `_apply_clear_area`-style re-check is absent here, and that is fine.** I looked for a
  consumer-side re-check of `bound_kind`-equivalent logic and there is none: `set_directive`
  passes `x/y/z` through and the mod decides. That is consistent with the spec's "normalization
  passes x/y/z through unchanged, judges nothing", so I am not asking for one. Noting it only
  so the Java half (3.1) is reviewed knowing the Python side does no validation.

## Not established

- No trial on this rev. Whether the planner actually emits coordinates under this prompt is
  unmeasured; the r19 lesson applies — a prompt fix is necessary, not evidence the field fills.
- Only the four affected modules were run, not the full suite.
- The Java half (3.1) is explicitly out of scope for this rev.

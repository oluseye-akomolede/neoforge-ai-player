# Review: c3b286c — o1 M1+M3 (terrain premise repair, one-question clarify)

**Verdict: PASS**

Reviewed at `c3b286c` in a detached worktree. Parent `4fcb374`.

## What this rev does

Two spec-first additions under `bounded-interpretation-of-vague-orders`:

- **M1** — `agent/agent.py` adds `_local_terrain_summary()`, appended in
  `_l3_orchestrator_world_state`, so every plan call carries a kinds-and-counts
  summary of the blocks around the bot.
- **M3** — `agent/l3_planner.py` `_PLAN_SYSTEM_PROMPT`: the clarify rule is now
  explicitly one question, the worked example no longer models a bundled
  "which stuff, and how much", and the state-offer is bounded against becoming
  a second question.

## Verified by running

| check | result |
|---|---|
| affected modules (`test_planner_local_terrain`, `test_l3_script_path`, `test_agent_script_branch`, `test_script_tick`) | **370 OK, rc=0** |
| `openspec validate bounded-interpretation-of-vague-orders --strict` | rc=0 |
| `openspec validate survive-night-reachable --strict` | rc=0 |

Each of the builder's three mutants was re-applied to the rev's own bytes and
each reddens exactly one named test:

| mutant | red |
|---|---|
| drop `parts.append(self._local_terrain_summary())` | `test_the_world_state_includes_the_summary` |
| `_local_terrain_summary(self, task: str = "")` | `test_the_read_is_not_keyed_on_the_order_text` |
| restore `"go get some stuff" → clarify: which stuff, and how much.` | `test_the_clarify_example_does_not_model_a_bundled_question` |

All three rc=1. `agent/agent.py` and `agent/l3_planner.py` restored
`cmp`-identical; sha256 `e3d1d340…` and `06cc9ab4…` before and after.

## M1: the degraded paths hold, driven against odd shapes

The `try` wraps only the `api.blocks` call, so I drove the method against
response shapes the writer might not have pictured. No shape raises:

    normal envelope    -> near_blocks(r=8)=stonex2, dirtx1 (of 3 sampled)
    bare list          -> near_blocks(r=8)=dirtx1, stonex1 (of 2 sampled)
    None               -> near_blocks=unavailable (unreadable shape)
    {"other": 1}       -> near_blocks=unavailable (unreadable shape)
    {"blocks": "oops"} -> near_blocks=unavailable (unreadable shape)
    [{"block":"stone"}, "junk", 7] -> near_blocks(r=8)=stonex1 (of 3 sampled)
    {"block": ["stone"]}           -> near_blocks(r=8)=['stone']x1 (of 1 sampled)
    []                 -> near_blocks=none within 8
    "garbage"          -> near_blocks=unavailable (unreadable shape)

The empty-list / unreadable-shape split is the one that matters: "the world is
empty" and "I could not read the world" stay distinct, so a broken read cannot
masquerade as bare terrain.

**No new read and no new timeout:** `api.blocks` is the existing
`_post(f"/bot/{bot}/blocks", {"radius": radius})` at `api._post`'s default
`timeout=5`, and the radius is fixed at `LOCAL_TERRAIN_RADIUS = 8`.

**Cannot be keyed on order text, structurally:** `world_state_fn` is typed
without arguments and called as `world_state_fn()` at
`plan_orchestrator.py:265`, `:270`, `:425` — it has no channel through which an
order could reach it.

## M3: the prompt change is coherent

The clarify branch now says "ONE thing … Do not bundle a second, separately
answerable choice", keeps the state-offer, and explicitly bounds it ("without
turning that into a second question"). The worked example drops the bundled
form. "When clarify is allowed is unchanged" is true: the `NOT this case`
sentence and the unbounded-extent rule are untouched by this diff.

## Image split, for the lead — confirmed from the build, not from memory

**5 files changed.** Exactly **two** run in the pod, and both are in the agent
image:

- `agent/agent.py` — `_local_terrain_summary` at `:1897`, called at `:1888`;
  plus the `_keep_script_source` keeper.
- `agent/l3_planner.py` — `agent/agent.py:2496`/`:2508` import it at runtime, and
  `agent/Dockerfile` builds the image with `COPY . .` from the `agent/` context,
  so it ships.

**Harness-only (this VM, no image):** `agent/test_l3_script_path.py`,
`agent/test_planner_local_terrain.py`, and the spec delta.

So the lead's plan — **one agent image carrying o1 + the keeper + cbe854c** — is
correct: all three of its code halves are image-side.

## Spec delta does not quote the order or the decline text

Checked the `bounded-interpretation-of-vague-orders` delta against `4fcb374`
independently of the builder's claim:

- deletions: **0** (pure addition)
- every quoted string in the added lines: `"always available"`, `"the area
  around me"` — neither is order text nor decline text
- grep for `mine all`, `our current island`, `go get some stuff`, `which stuff`,
  `how much`, `planning declined`, `declined (clarify)`, `Tiller` across the
  added lines: **no matches**

The r8o1 evidence is cited by `file:line` only (`agent.log:66`), as the spec
rule requires.

**Scope note for the archive:** `203/0` is the **spec** total across both
changes at this rev. The whole tree over `4fcb374..c3b286c` is **1191/12**.
Quote it as "spec delta".

## On the duplicated-looking 8 lines

The builder asked whether the requirement's restatement of the r7 outcome reads
as duplication. It does not, and cutting it would lose the point: the existing
r7 clause asserts *position ⇒ a bounded reading is available*, which is exactly
the premise r8o1 disproved. The new requirement exists because that premise was
wrong, and it has to say what replaces it. Keeping the restatement is what lets
a reader see the correction rather than wonder why a second requirement covers
ground the first one already claimed.

## Not established

- **No trial on this rev.** The terrain summary has never been seen by a real
  planner against a real world; dawn and o1 remain unproven end to end.
- Full suite not run — the four affected modules only (370 tests).
- I did not independently confirm the r8o1 log line `agent.log:66` exists at
  that path; I confirmed the spec cites it by reference only, which is what the
  rule requires.

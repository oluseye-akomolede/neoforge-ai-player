# REVIEW ddcb07c — o1 M1s: clear_area synthesis, player say, promoted label

Row: `qitem-20261211003656-7047685a9e93e556`
Rev: `ddcb07c` on `minecraft-wt-deepseek`
Reviewed in a detached worktree at `ddcb07c` (not on my review branch, whose tree
holds a different rev).

## Verdict: PASS, with two non-blocking findings and one routing fact.

The four items do what the row says. I drove each mechanism through the rev's own
code rather than reading the tests.

---

## What I drove

### (1) The synthesis

`_apply_clear_area` rewrites `MINE`/`DIG`/`EXCAVATE` directives into one
`BUILD target=clear` at the bot's feet cell, upward only, with `size`/`height`
clamped by `CLEAR_AREA_MAX_SIZE=16` / `CLEAR_AREA_MAX_HEIGHT=8`.

Ran the rev's `_apply_clear_area` with its own reading shape (size 16, height 4)
under a patched feet cell of `(10, 64, -7)`:

    rewritten: 1
    synthesised origin: (2, 64, -15) extent: (16, 4, 16)
    criterion volume x: 2 .. 17  y: 64 .. 67  z: -15 .. 0
    feet cell in x/z footprint: True
    standing block (fy-1) inside volume: False

`y` starts at the feet cell and runs up; `fy-1` is outside. That matches what
`_derive_build_criteria` (`:1848`, clear branch at `:1865-1878`) will verify
(`range(y, y+height)`), so the directive and its verification agree on the box.

### (a) The position shape — checked, and it is the dict shape

`test_the_bots_feet_cell_is_read_from_the_mods_position_dict` feeds
`{"x": -48.6, "y": 59.0, "z": -47.2}` and asserts `(-49, 59, -48)`. That is the
producer's real shape (`BotPlayer.formatPos` returns `Map<String,Double>`), not a
tuple fixture, and `agent.py:2326` reads the same dict form. The list branch exists
but nothing test-only depends on it.

### (b) The per-subtask vs per-plan claim — correctly NOT claimed

The docstring in `test_only_the_subtask_that_digs_is_rewritten` says so in as many
words, and the assertion it does make (`plan.subtasks[1].directives` unchanged) holds
under both shapes. I did not find any test or comment asserting the per-subtask
assignment is defended.

### (3) The promoted label

`Why.promoted` / `Why.label` render `promoted; <reason>`; `reason` stays one of the
seven and `Why.__post_init__` still raises on an eighth. `run_round_trip._why` emits
`label` and `promoted` alongside `reason`/`detail`/`measured`.

### (4) The chat say

Sits in the `PlanClarification` catch block, wrapped in `try/except` so a chat
failure cannot undo a good plan — verified by reading `:315-330`: the `except` logs
a warning and the plan continues.

---

## Findings

### N1 (non-blocking) — the synthesis is gated only on `bound_kind`, not on there
being a dig to replace

`_apply_clear_area` rewrites any `MINE`/`DIG`/`EXCAVATE` in the plan. A promoted
reading with `bound_kind: clear_area` whose plan also contains a *build* leaves the
build alone — correct, and I verified it: a plan holding only a `BUILD shelter`
directive is rewritten zero times. So a "build here" plan cannot become a clear.
I note this only because the spec sentence is "a promoted reading that does not say it
is removing blocks MUST NOT become a clear": the code's weaker guard (only digs are
rewritten) happens to give the same outcome here. It would not if a future reading
carried both.

### N2 (non-blocking) — `bound_kind` is matched case-sensitively in two places

`_clean_default_reading` keeps the field only when it is exactly `"clear_area"`, and
`_apply_clear_area` compares the same. I ran `bound_kind: "Clear_Area"` through
`_clean_default_reading`: the field is dropped, so the reading degrades to today's
promote path. That is fail-safe (no wrong clear), but it means a model that varies the
case silently loses the synthesis with only an info log. Worth a note, not a block.

### N3 (non-blocking) — the order-volume snap can move a synthesised clear

The spec says the volume is "anchored at the bot's own position read at promotion
time". It is, when the synthesis runs. But the dispatch step that follows applies
`_apply_order_volume(directives, _order_volume_from_text(plan.task))` at
`plan_orchestrator.py:893`, and that snap re-origins **any** `BUILD target=clear`
whose extent matches a box the task text names. I demonstrated it: a synthesised clear
at `(2,64,-15)` with extent 16x4, under a task naming `from (-2,64,-10) to (13,67,5)`,
becomes `(-2,64,-10)` — the named corner, not the feet cell.

The *boxes* agree (both 16x4, both `y` starting at 64), so the snap is the harmless
kind: the task names a box and the bot is standing inside it. It only bites if the
task names a box the bot is **not** in, and then the model's own reading would have
had to be wrong. I could not construct a case from the promoted shapes without
inventing a reading that names coordinates the bot is not at. Recorded rather than
blocked. Note also that the row's own claim — "no regex anywhere" — is true of the
synthesis; the snap that runs immediately after it in the same step *is* a regex over
`plan.task`. That is pre-existing and not this rev's, but the spec paragraph reads as
though the clear's coordinates are final at synthesis time, and they are not.

---

## Mutant re-check

Rebuilt the builder's gate mutant with the gate at the *other* layer (dropped
`if "clarify" not in kinds: return False` from `_promoted`, i.e. the harness half).
It reddens 2 tests (`test_a_clarify_with_no_promoted_plan_is_still_an_ask`,
`test_a_refuse_never_promotes_even_with_a_subtask_close`), rc=1. File restored,
sha256 `42c4b87d411f837a` == the committed blob.

The six mutants the row names were not re-run individually; the two I rebuilt (the
synthesis gate at the harness layer, and the no-kind path in `_apply_clear_area`) both
behave as claimed.

## Test tallies, run at the rev

    (cd agent && python3 -m unittest test_promote_default_reading test_planner_local_terrain)  -> Ran 45, OK, rc=0
    (cd agent/testing && python3 -m unittest test_failure_reasons)                            -> Ran 25, OK, rc=0
    openspec validate bounded-interpretation-of-vague-orders --strict                          -> valid

The 205-test `test_round_trip`/`test_eval_world` pair was not re-run here; the row
reports it and I did not independently reproduce that number. Full suite not run.

## Routing

`ddcb07c` and its three ancestors (`9121acb`, `060b5fa`, `1a8817d`) are **not on
`origin/minecraft-wt-deepseek`**, which still ends at `c5c6c00`. The branch on the
builder's seat carries the rev; the pushed branch does not. That matters because the
lead builds from pushed commits — `9121acb` is itself a `pod-template` repin to
`eval-060b5fa`, an image that a pushed branch cannot produce.

## Not established

- No trial on this rev; whether the model emits `bound_kind` at all is unmeasured.
- The keeper (`_keep_script_source`) and this synthesis are both agent-side and only
  exist once an image carries them; `9121acb` pins `eval-060b5fa`, and this rev is
  newer than that pin.
- Full suite not run.

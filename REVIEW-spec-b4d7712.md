# Spec review — g2-glasses-status-endpoint payload bound at b4d7712

**Verdict: CHANGES NEEDED.** Row `qitem-20261218184335-982b12cd1dab21ac`
(duplicate `qitem-20261218184337-0fd471d7d8ef64bb`).
Rev: `b4d7712` (parent `355d117`), files:
`openspec/changes/g2-glasses-status-endpoint/specs/dashboard/spec.md` (+51/-4)
and `.../tasks.md` (+21).

## What the delta asks for (sound)

- Whole-body bound: compact UTF-8 JSON <= 16,384 bytes for 5 bots.
- `sees.mobs` becomes `[{type, count}]`, sorted count desc then type asc,
  top 5 — replaces the unbounded per-entity list that made 355d117 return
  265,853 bytes.
- `sees.blocks` top 5 (matches the existing `BLOCKS_TOP_N = 5` at
  `agent/dashboard/glasses.py:24`).
- `sees.players` / `server.players` top 5 names sorted; `inventory` top 16
  rows; `task` 200 chars; `view_text` 300 (unchanged).

**Arithmetic check of the bound.** Worst-case compact body at the caps
(5 bots x task 200, view_text 300, 16 inventory rows, 5 block rows, 5 mob
rows, 5 player names, plus server, status_line, alerts, age_s):
**12,125 bytes** < 16,384. Margin ~4.2 KB. The numbers hold.

**Validation.** `openspec validate g2-glasses-status-endpoint --strict` =>
valid rc=0 at b4d7712. `--all --strict` = 38 passed, 7 failed (45) — baseline.

**Scope.** Two files under `openspec/changes/g2-glasses-status-endpoint/`
only. No code.

**Determinism.** "Unbounded lists are capped, not truncated silently" states
the top-N order is stable across calls. Good.

## Blocker — the server.players cap wording contradicts its own sort

`Glasses Status Body`, server bullet, lines 40-42: "`players` comes from
`api.players()` and is capped to the first 5 names (sorted)".

"the first 5 names (sorted)" reads as: take the first 5 of `api.players()`,
then sort those 5. `Response Size Is Bounded` line 296 says `server.players`
MUST be at most 5 names, sorted — sort the whole 40-name list, take the
alphabetically first 5. Different results for a 40-player server (first-5 of
mod order vs alphabetical 5). Keep the requirement's rule and reword the
bullet: "the sorted list of names, at most 5" (and say in the requirement
that the sort precedes the cap).

## Blocker — the dropped mob `name` is not stated as a behaviour change

The requirement replaces the per-entity list with `[{type, count}]` and says
"NOT the unbounded per-entity list". At `355d117`, `_mobs()` emits
`{"type": t, "name": e.get("name", "")}` (`agent/dashboard/glasses.py:110`),
so the endpoint currently shows a per-mob name. The delta must say what
happens to it: name it ("the per-entity `name` is dropped; entries carry only
`type` and `count`") and note in the proposal that the glasses screen loses
per-mob names. Otherwise the code reviewer cannot tell from the spec whether
`name` disappears or moves to another field.

## Non-blocking

1. `sees.blocks` row key: at `355d117` rows are `{block, count}`
   (`_top_blocks`, glasses.py:93). The requirement's "block id" could be read
   as a key name; state the key (`block`) so the test's assertion is exact.
2. "There MUST NOT be any other variable-length list in the payload" —
   `bots[]` is itself a list capped only by the bot count. Say "no other".
3. tasks.md 6.3 says "30 items" for the crowded test while the scenario says
   "a 40-item inventory". Pick one so the test has one input.

## Not mine to settle

The 16 KB bound and the 5/5/5/16/200 numbers are the lead's choice
(`qitem-g2-payload-bound-1812a`); I checked they hold and are implementable.
Code goes in after this delta is fixed.

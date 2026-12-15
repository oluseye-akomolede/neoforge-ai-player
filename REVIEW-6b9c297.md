# Review: 6b9c297 — clear-area exec-time rewrite + default height (spec)

**Reviewer:** minecraft-reviewer
**Rev:** `6b9c297` (on top of `6e162bc`; `git diff 6e162bc 6b9c297 --stat`: 3 openspec files, +660)
**Verdict:** CHANGES NEEDED

Spec-only rev: `openspec/changes/clear-area-exec-time-rewrite/` (proposal, tasks, spec delta
under `l3-spec-driven-planning`). No code changed; task 2 (implementation) is unchecked.

## Blocker

**B1 — the anchor MUST still says "read at promotion time" while the new exec-time MUSTs
say the opposite, in the same requirement.**

`specs/l3-spec-driven-planning/spec.md:292-294` (carried, restated in this delta) still reads:

> The volume MUST be anchored at the bot's own position **read at promotion time**, with
> the box's lowest layer being the bot's FEET cell ...

The new paragraph this rev adds at `:309-315` reads:

> The clear-area rewrite runs **at exec time** ... (it) MUST NOT run at promotion time,
> when the plan's subtasks carry no directives yet (`directives` empty).
> ... each MINE/DIG/EXCAVATE directive in the list is replaced, in place, by a BUILD
> clear anchored at the bot's feet cell **at exec time**.

and the new scenario at `:396-408`: "the bot moves 30 blocks before the route runs; the box
sits at the bot's position **at exec time**".

In the parent delta (`bounded-interpretation-of-vague-orders`) the rewrite ran at promotion
time, so `:292` was consistent then. This rev moves the rewrite to exec time and restates
the whole requirement, but left `:292`'s "read at promotion time" untouched — so the
requirement now carries two MUSTs that pick different origins for the same box. An
implementer following `:292` literally anchors at the promotion-time position (the bot has
moved since), while `:310` and the scenario say exec time.

Fix: `:292` → "read at exec time" (or "read when the rewrite runs"), matching `:310`.

Related stale wording in the same requirement (fix with the same edit, not separately
blocking):
- `:298-300` "When the bot's position cannot be read, **the promotion** SHALL NOT
  synthesise a clear" — the promotion no longer synthesises anything; the exec-time
  rewrite is what must not.
- `:238` "so that promotion needs no new call signature" — now the exec path, not promotion.

## Non-blocking

- **Header comment overclaims the edit markers.** `spec.md:5` says per-line
  `[changed by clear-area-exec-time-rewrite]` markers mark every edit vs the parent
  `bounded-interpretation-of-vague-orders` body, but no such marker appears anywhere in the
  body (grep finds only the comment). The diff itself is a clean 4-hunk set against the
  parent (`height` rule, exec-time MUST paragraph, precedence paragraph, scenarios); add the
  markers or drop the sentence.
- **Inherited stale line cites** (carried from the parent body, unchanged by this rev):
  `_apply_order_volume`, `agent/plan_orchestrator.py:1811` — at the rev it is at `:2073`
  (and `:1067` is its call in `_step`, which is correct); `_apply_clear_area` `:1687` is
  `_current_dimension`; `:1741-1755` is not the clear verification. The cite `:1586` for
  the promotion-time rewrite is correct at the rev. Not introduced by this rev; fix if
  cheap, otherwise note for the archivist.
- `:318` "`_apply_order_volume` ... re-origined onto the order's coordinates" — verified
  against `agent/plan_orchestrator.py:2073-2110` at the rev: the re-origin fires only on
  `size == order_volume["size"] and height == order_volume["height"]`, as the sentence says.

## Verified at the rev (`/tmp/rev-6b9c297`, removed after this review)

- `openspec validate clear-area-exec-time-rewrite --strict` — valid, rc=0.
- The MODIFIED requirement name "Clarify or Refuse Instead of Inventing" exists in the live
  spec (`openspec/specs/l3-spec-driven-planning/spec.md:518`), without the clear-area
  sections — consistent with the parent pending delta; the delta is a full restatement of
  the parent body, and the diff against the parent body is only the intended edits (no
  clause dropped except the ones rewritten deliberately).
- Cite checks at the rev: `subtask.directives = list(directives)` `:1123`, `call_exec`
  return `:1036`, `_repair_directive` `:1057`, `_apply_order_volume` call `:1067`,
  `_apply_clear_area` definition `:1586` (promotion-time), its no-directive log
  `:1706-1708` after the unreadable-position (`:1665`) and no-usable-extent (`:1660`)
  returns — the r20 finding holds: the reading did carry a usable size and height.
- Proposal: r20 trial counts (`2/5` by agent.log errors, `1/5` by end_state) and the
  three non-recipient runs with `no clear_area reading` — matches the cited logs; the
  proposal's description of the rev's change is accurate.

## Scope and what is not established

- Diff `6e162bc..6b9c297`: the 3 files under `openspec/changes/clear-area-exec-time-rewrite/`
  only. No code, no pod/image change. The Java/store-in-chest lines in the wider
  `d9fe867..6b9c297` range are earlier commits, already reviewed.
- No trial, jar or image on this rev, and none possible from a spec-only change: the
  exec-time rewrite is unimplemented (task 2 unchecked). The spec is the thing reviewed.

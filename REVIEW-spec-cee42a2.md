# Review — g2-glasses-status-endpoint payload-bound spec re-review at cee42a2

Rev: `cee42a2` (parent `b4d7712`; base `355d117`). Row: `qitem-20261218184532-de261c4b3569afc7`.
Verdict: **PASS**.

## Scope

`git diff --stat b4d7712 cee42a2` = 3 files, +26/-12, all under
`openspec/changes/g2-glasses-status-endpoint/`:

- `specs/dashboard/spec.md` (field list, Response Size Is Bounded, scenario input)
- `proposal.md` (new "## Behaviour changes" section)
- `tasks.md` (5.2 ticked, 6.3 input 30 -> 40 items)

No live `openspec/specs/` file touched — the spec delta is still the pending
change, so it lands unchanged in the archive.

## Round-1 blockers (REVIEW-spec-b4d7712, bf8a376) — closed

1. **server.players sort-then-cap.** `spec.md:41` now reads "`api.players()`
   as the sorted list of names, at most 5"; the bullet no longer says "capped
   to the first 5 names (sorted)". One rule on both sides (`:300` agrees).
2. **Dropped per-entity mob name stated as behaviour change.** `spec.md:295-297`
   names it: the per-entity `{type, name}` rows the feed emitted before this
   bound, the `name` dropped and only type and count remain. The old shape is
   confirmed in the code at this rev (`agent/dashboard/glasses.py:96-110`,
   `_mobs` emits `{"type": t, "name": e.get("name", "")}`), so the delta is
   describing a real change from the code, not a hypothetical. `proposal.md:116-121`
   carries the matching "Behaviour changes" note for the screen.

## Non-blocking round-1 points — all taken

- `sees.blocks` is `[{block, count}]` at both the bullet (`spec.md:48-50`) and
  the requirement (`:298`).
- "No other variable-length list" now names `bots[]`, `server.players`, the
  three capped `sees` lists and the capped `inventory` (`:303-305`).
- Scenario input 30 -> 40 items (`:325`) matches task 6.3 (`tasks.md:119-120`).

## Numbers still hold

The 16 KB bound was not changed by this rev; my round-1 worst-case body at the
caps was 12,125 bytes. The only input this rev changes is the scenario's
30 -> 40 items, which is a larger input that still caps at 16 rows; the body
estimate is unchanged.

## Validation at cee42a2

- `openspec validate g2-glasses-status-endpoint --strict` — `Change
  'g2-glasses-status-endpoint' is valid`, rc 0.
- `openspec validate --all --strict` — 38 passed, 7 failed (45 items),
  the same baseline as round 1.

## Note for the lead

5.2 is ticked with the lead's TEST deploy of `355d117` (18:42Z) and prod held
for the bound. The bound is code (tasks 6.x), not this spec diff; this PASS
clears the *delta* only. When the bound code lands it is a new code review.

`/tmp/rev-cee42a2` removed.

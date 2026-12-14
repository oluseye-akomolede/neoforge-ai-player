# store_in_chest follow-ups: wrong container, repeated place, needless craft

## Why

The `store_in_chest` x5 on 3fa3058 (`fec1ad5b`, mod set `e72acb34`) passed 2/5.
3a's two halves are delivered and confirmed: the planner emits coordinates on
both directives, and the chest lands at the named position. The three failures
that remain are three separate defects the run exposed, and the owner chose
option A on 2026-12-14: fix the specs for all three here.

## What

Three specs, each covering one observed defect:

- (a) `bot-behaviors` — **a coordinate-free `CONTAINER_STORE` binds to the
  container the plan placed.** In r3a5 the store had no coordinates, the
  registry returns an arbitrary first entry (no sort, hash-bucket order), and
  the plan's chest at `1,118,0` stayed empty while a store reported
  `items_stored: 16`; a barrel at `-7,117,8` was the only container registered
  earlier.
- (b1) `l3-spec-driven-planning` — **a failed named place is not re-issued
  unchanged.** In r3a3 the same `CONTAINER_PLACE` at `28,133,18` failed "not
  air" and was re-sent five times (ids 4-8), then three more at `28,132,18`
  (ids 9-11) — eight sends across two positions.
- (b2) `l3-spec-driven-planning` — **a container the bot already holds is not
  crafted.** In r3a5 the planner proposed `[CRAFT chest, CONTAINER_PLACE
  chest]`, walked to a crafting table and lost reach (the log does not record
  whether the bot held a chest at that moment).

No code in this change. Each item is spec-first; the implementation follows its
own review.

## Round 2 — a named CONTAINER_PLACE walks into reach before it fails

The option-A implementation above was built and run as `store_in_chest` x5 on
`eval-358f0fc`: 2/5, gate clean (311 mods, image `fbf12b14`, modset `ae211a70`).
All three failures are the same refusal: `cannot place container at 1, 118, 0:
out of reach` (r5f1 `agent.log:113, :134`; r5f2 and r5f5 the same shape). The
(b1) guard then correctly refuses an unchanged retry (`agent.log:146`), so the
plan ends at subtask 1 with the chest still in inventory.

Cause: `ContainerPlaceBehavior` at 358f0fc computes `inReach` with
`MAX_PLACE_REACH = 5.0` (`:28`; the comparison is `:54`) and `decideNamed` fails
`out of reach` (`:172`) without ever moving the bot. The bot had walked to a
crafting table to craft the chest and was 36.3 blocks from `1,118,0` by straight
line (dx 27.6, dy 15, dz 18.2; `end_state bot_pos 28.6,133.0,18.2`). In r5f3 the
planner happened to emit a `GOTO 1,118,0` before the retry (`:134-141`) and the
place then completed — the walk the behaviour should have done itself.

- `bot-behaviors` — **MODIFIED `CONTAINER_PLACE honours its named position`**
  (the 3a requirement, still pending in `container-store-targets-placed-chest`):
  the out-of-reach half is rewritten to walk into reach before failing, not-air
  stays immediate. The walk uses the mod's existing navigation — the inline
  `player.move(MoverType.SELF, ...)` + `GoToAction.shouldJump` `GotoBehavior`
  performs (no `moveToward` helper exists there; Craft/Brew/WideSearch each
  carry their own private one) — on a new `MAX_WALK_TICKS` constant on
  `ContainerPlaceBehavior`, sized like `GotoBehavior.MAX_TICKS = 600`; that is
  the "walk budget" the requirement names. It fails naming the position only if
  no path is found or the budget expires. Not-air stays an immediate fail.

The b2 craft guard is left as is: it did not fire because it should not have —
the bot did not hold a chest before crafting (`mc-server.log`: crafted from 2
oak logs), so the "needless craft" premise did not hold for these runs.

## Not in this change

The `container_registry_pkey` duplicate (a separate backlog row, blocker
`77cfe4ec`) and the `ContainerStoreBehavior:281` / `StoreAllBehavior:328`
`setBlock`-return discard remain their own items.

## References

- `openspec/changes/container-store-targets-placed-chest` — 3a, the change that
  shipped the coordinates path these follow-ups build on.
- r3a5: `/tmp/eval-trial-logs/r3a5-store_in_chest/agent.log` (`:104-157`).
- r3a3: `/tmp/eval-trial-logs/r3a3-store_in_chest/agent.log` (`:124-146`).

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
  container the plan placed.** In r3a5 the store had no coordinates and took
  the first registry id; the 16 cobblestone went into a barrel at `-7,117,8`
  while the plan's chest at `1,118,0` stayed empty.
- (b1) `l3-spec-driven-planning` — **a failed named place is not re-issued
  unchanged.** In r3a3 the same `CONTAINER_PLACE` at `28,133,18` failed "not
  air" and was re-sent seven times.
- (b2) `l3-spec-driven-planning` — **a container the bot already holds is not
  crafted.** In r3a5 the planner proposed `[CRAFT chest, CONTAINER_PLACE
  chest]` while the bot held a chest, walked to a crafting table and lost reach.

No code in this change. Each item is spec-first; the implementation follows its
own review.

## Not in this change

The `container_registry_pkey` duplicate (a separate backlog row, blocker
`77cfe4ec`) and the `ContainerStoreBehavior:281` / `StoreAllBehavior:328`
`setBlock`-return discard remain their own items.

## References

- `openspec/changes/container-store-targets-placed-chest` — 3a, the change that
  shipped the coordinates path these follow-ups build on.
- r3a5: `/tmp/eval-trial-logs/r3a5-store_in_chest/agent.log` (`:104-157`).
- r3a3: `/tmp/eval-trial-logs/r3a3-store_in_chest/agent.log` (`:124-146`).

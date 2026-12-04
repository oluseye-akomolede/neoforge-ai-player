# Gather tasks gather; provisioning never conjures their target

## Why

`mine_stone` fails 0/5 on both the local and the frontier arm. The trial log
(`smoke-c6afad2-mine_stone`, agent.log L70-L76) shows the whole failure in five
lines:

```
material pre-provision: 16 more minecraft:stone needed — channeling in chunks
Directive sent: CHANNEL {'target': 'minecraft:stone', 'count': 16} -> accepted (id=1)
Directive COMPLETED: {'xp_levels_gained': 7, 'items_channeled': 16}
Directive sent: MINE {'target': 'minecraft:stone', 'count': 16} -> accepted (id=2)
Directive COMPLETED: {'items_collected': 0, 'blocks_mined': 16}
```

Two defects compound, and the second makes the first reachable:

1. **Provisioning channels the gather target.** `_provision_materials`
   (`agent/plan_orchestrator.py:1100-1112`) treats an inventory criterion as a
   material shortfall and prepends `CHANNEL stone 16` to the very subtask whose
   directive is `MINE stone 16`. It inserts the item the subtask exists to
   obtain, so the subtask's world-state criterion ("holdings 16/16 of
   minecraft:stone") is satisfied by stock that was channelled, not gathered.

2. **MINE matches block *substrings*, so it breaks `stone_bricks`.** 
   `matchesBlock` (`MineBehavior.java:281-287`) matches on
   `blockId.contains(search)`, so `minecraft:stone_bricks` matches a search for
   `stone`. `findBlock` scans the bot's own Y shell first, and after the
   pre-provision the bot is standing beside the arena's stone_bricks wall.
   `stone_bricks` drops nothing to a hand without a pickaxe, so
   `tickMining` (`MineBehavior.java:452-460`) breaks 16 blocks, collects zero
   drops, and reports `blocks_mined: 16, items_collected: 0`.

Defect 2 is latent on every arm — a gather-by-substring match can always light
on a different block type. Defect 1 is what makes it fire: with the target
already in inventory the bot never needs to walk to natural stone, so the only
"stone" it can reach is its own build.

## What Changes

- **Provisioning skips gather targets.** A shortfall for a material that some
  directive in the same subtask is itself meant to acquire (MINE/FARM target,
  or a harvest criterion) is not channelled. Provisioning exists to give a
  *consumer* (BUILD, CRAFT) material it cannot make; it must never pre-fill a
  *producer*'s output.
- **Block matching is type-exact.** `matchesBlock` will no longer accept a
  different block type whose id merely contains the search text. Family
  matching that is intended (ore variants: `iron_ore` matching
  `deepslate_iron_ore`) stays, because it is matched deliberately rather than
  falling out of a substring test.
- **`items_collected` reports gathered drops only**, and MINE does not count a
  block as mined unless its drop was actually received. A break whose drops go
  nowhere is not a gathered item.

## Impact

- Affected specs: `bot-behaviors` (ADDED block-identity matching and
  gather-counters requirements), `l3-spec-driven-planning` (ADDED provisioning
  requirement).
- Affected code: `src/main/java/com/sigmastrain/aiplayermod/brain/behavior/MineBehavior.java`
  (`matchesBlock`, `tickMining`, `findBlock` call sites),
  `agent/plan_orchestrator.py` (`_provision_materials`).
- No grading or world-check predicates change. No task-name-specific code.
- The MINE channel-fallback (search exhausted → channel) is a separate,
  existing documented behaviour and is not changed by this proposal.

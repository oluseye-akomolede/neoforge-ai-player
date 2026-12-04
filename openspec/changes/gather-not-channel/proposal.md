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
  and the item that target *drops*) is not channelled. Provisioning exists to
  give a *consumer* (BUILD, CRAFT) material it cannot make; it must never
  pre-fill a *producer*'s output. `stone` is guarded both as `stone` and as
  `cobblestone`, because the eval criterion counts the drop.
- **Block matching is type-exact.** `matchesBlock` accepts a block only when it
  is the searched block, an ore variant of it (`iron_ore` →
  `deepslate_iron_ore`), or a member of a deliberately-matched family (`log` →
  `oak_log`). A search for `stone` no longer selects `stone_bricks` or
  `cobblestone`.
- **`items_collected` reports delivered drops only.** `tickMining` counts what
  `deliverTo` actually delivered, not what `Block.getDrops` returned.
- **Incomplete gathering is not SUCCESS.** A break that yields nothing is not
  progress; after a short run of empty breaks the behaviour fails with a reason
  naming the cause (no tool that can harvest the block) rather than completing
  at zero items.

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

## Known limit, stated rather than hidden

`mine_stone`'s setup gives the bot **no pickaxe**
(`agent/testing/task_suite.py`, the task's `EvalTask`), and vanilla stone —
like stone_bricks — drops nothing to a bare hand. So this change alone does
**not** make `mine_stone` pass: with the fixes it will honestly fail ("gained
no items: the bot lacks a tool that can harvest it") instead of reporting
success at zero. That is the intended outcome of "never report success with 0
items". Making the task *pass* needs a separate decision about whether a bot
should craft a pickaxe first; it is not smuggled in here, and the eval setup is
deliberately left unchanged.

Vanilla drop-without-tool semantics could not be confirmed at source on this VM
(the NeoForge sources jar ships only `net/neoforged`, no vanilla
`net/minecraft`, and the test harness has no bootstrapped registry), so the
tests pin our own delivered-vs-computed path rather than vanilla's rules.

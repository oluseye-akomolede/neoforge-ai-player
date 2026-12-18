# Delta for bot-behaviors

## ADDED Requirements

### Requirement: A marked clear delivers the removed blocks' drops

`BuildBehavior` in clear mode MUST deliver the drops of each block it removes
when the directive carries `extra.collect = "drops"` — the mark the
`l3-spec-driven-planning` delta puts on a clear done for a mining-type order.
The delivery is the one `MineBehavior` already does: before
`destroyBlock(pos, false, player)`, compute the drops
(`Block.getDrops(state, level, pos, blockEntity, player,
player.getMainHandItem())`), deliver each stack with
`BotPlayer.deliverTo(player, drop)`, and for each stack that delivered at least
one item add the delivered count to the progress counter `items_collected`.

- `items_collected` counts what was DELIVERED, not what was computed: a block
  whose drop list is empty (e.g. a tool the bot is not carrying) adds nothing
  to it. A block that yields no drop is still cleared and does not fail the
  clear — the clear's goal is air, not items; unlike `MineBehavior`, an empty
  break does NOT fail the directive.
- Drops that do not fit go where `BotPlayer.deliverTo` → `BotPlayer.deliver`
  sends them: as much as fits in the carried inventory, the overflow into the
  bot's vault (`BotVault.deposit`), never dropped on the ground. That matches
  `MineBehavior`'s current behaviour; this requirement introduces no new
  overflow rule.
- The per-tick cap is unchanged: `CLEAR_BLOCKS_PER_TICK = 16` cells examined per
  tick in the clear loop (`BuildBehavior.java:164`); the drop work rides on the
  same loop iteration, on the cells the blueprint already names.
- No world scan beyond the blueprint: the clear MUST NOT look for, sweep, or
  collect dropped items elsewhere, and MUST NOT search blocks beyond the
  blueprint's own cells. `destroyBlock(pos, false, player)` is still called with
  drops disabled (`false`) so no item entity is ever spawned by the clear.
- A clear with no `collect` marker keeps today's behaviour exactly: the block is
  destroyed and nothing is delivered (`Visible, Verifiable Construction`'s "no
  item drops" for the building pocket stays true). The mark is the whole
  difference between the two.

#### Scenario: A marked clear delivers drops and counts them
- GIVEN a `BUILD clear` directive whose `extra.collect` is `"drops"`
- WHEN the clear loop removes a non-air breakable block whose drops are non-empty
- THEN each drop stack is delivered with `BotPlayer.deliverTo` before the block
  is destroyed
- AND `items_collected` rises by the delivered count
- AND the block is destroyed with drops disabled (`destroyBlock(pos, false, player)`)
  so no item entity is spawned

#### Scenario: A block whose drops do not fit goes to the vault
- GIVEN a marked clear and a bot whose carried inventory is full
- WHEN a removed block yields drops
- THEN the overflow is deposited into the bot's vault, never dropped on the
  ground
- AND `items_collected` still counts the full delivered amount (the count
  `BotPlayer.deliver` returns is the whole stack)

#### Scenario: A block with no drops is cleared without failing
- GIVEN a marked clear and a block whose `Block.getDrops` list is empty for the
  bot's tool
- WHEN the clear loop removes it
- THEN the block is destroyed and the clear continues
- AND `items_collected` adds nothing for it
- AND the clear does not fail on account of the empty drop

#### Scenario: A plain clear is unchanged
- GIVEN a `BUILD clear` directive with no `collect` marker (the `clear_area`
  task shape, or a building pocket)
- WHEN the clear loop removes blocks
- THEN the blocks are destroyed with drops disabled and nothing is delivered
- AND `items_collected` is unchanged

#### Scenario: The per-tick cap and the scanned cells are unchanged
- GIVEN a marked clear of any volume
- WHEN it ticks
- THEN at most `CLEAR_BLOCKS_PER_TICK` (16) blueprint cells are examined per tick
- AND the drop computation reads only the block state of a cell already in the
  blueprint and the bot's main-hand item
- AND no search or scan runs beyond the blueprint's cells

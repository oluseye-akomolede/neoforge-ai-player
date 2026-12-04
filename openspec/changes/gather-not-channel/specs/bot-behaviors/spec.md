## ADDED Requirements

### Requirement: Block Identity Matching

MineBehavior's search MUST match a candidate block by its identity, not by
whether the block id merely contains the search text as a substring. A search
for `stone` MUST NOT match `stone_bricks`, `smooth_stone_slab` or any other
distinct block type. The namespace prefix (`minecraft:`) is not part of a block's
identity for matching purposes.

Intended family matching MUST be preserved. These are matched deliberately and
must keep working:

- A log search (`log`) matches the log family (`oak_log`, `birch_log`, ...) —
  see "Log Family Matching" below.
- An ore search still matches its deepslate and other-slate variants
  (`iron_ore` matches `deepslate_iron_ore`), per "Ore Variant Matching".

The rule that separates them: `stone` is a block that exists in its own right,
so it matches only ordinary stone. `log` and `iron_ore` are *families* whose
members are named by suffixing or prefixing a variant word; those keep their
family match.

#### Scenario: Building blocks do not satisfy a natural-block search
- GIVEN a MINE directive whose target is `stone`
- AND the bot is standing beside a wall of `minecraft:stone_bricks`
- WHEN MineBehavior scans for `stone`
- THEN `minecraft:stone_bricks` MUST NOT be selected
- AND the search MUST NOT break a `stone_bricks` block

#### Scenario: Log family matching is preserved
- GIVEN a MINE directive whose target is `log`
- WHEN MineBehavior scans
- THEN `minecraft:oak_log` (and the other log species) MUST still be matched

#### Scenario: Deepslate ore still matches its base ore search
- GIVEN a MINE directive whose target is `iron_ore`
- WHEN MineBehavior scans
- THEN `minecraft:deepslate_iron_ore` MUST still be matched

### Requirement: MINE Reports Only Items It Actually Gained

`items_collected` MUST report items actually received into the bot's inventory
or vault from broken blocks, and MUST NOT include items that were channelled,
pre-provisioned, or otherwise granted by a path other than mining. A block break
that yields no drop MUST NOT increase `items_collected`.

`items_collected` and `items_channeled` are separate counters. Channeling the
target MUST NEVER be reported as collecting it.

#### Scenario: Channelled stock is not reported as collected
- GIVEN a MINE directive for 16 `stone`
- AND 16 stone were channelled to the bot before the directive ran
- WHEN MineBehavior mines blocks
- THEN `items_collected` MUST count only mined drops
- AND the channelled 16 MUST appear only in `items_channeled`

### Requirement: Incomplete Gathering Is Not Success

MineBehavior MUST NOT return SUCCESS for a gather directive when the number of
items actually gained is short of the requested count. If it cannot obtain the
requested items — because the target cannot be found, the drops are not
droppable, or the bot lacks the required tool — it MUST report the shortfall and
say so, rather than completing with zero items gained.

The behavior MUST NOT silently complete on its `blocks_mined` count alone. A
block that was broken but yielded nothing did not produce the requested item.

If the bot has a route to the required tool (it can craft or obtain one), it MAY
take it. If it does not, it MUST fail the directive with a reason that names
what it needs, so L2/L3 can replan. Inventing the item is not an acceptable path
here: a gather directive exists to test that the bot gathers.

#### Scenario: Gathering that gained nothing does not report success
- GIVEN a MINE directive for 16 `stone`
- WHEN MineBehavior breaks blocks but gains no items
- THEN it MUST NOT return SUCCESS
- AND the failure reason MUST say what was missing (for example, no usable tool)

#### Scenario: A shortfall is reported, not completed
- GIVEN a MINE directive for 16 `stone`
- WHEN MineBehavior gains 4 items and can gain no more
- THEN it MUST NOT report the directive as complete
- AND the reported reason MUST distinguish "gained 4" from "gained 16"

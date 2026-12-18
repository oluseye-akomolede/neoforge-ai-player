# Bot Behaviors Specification

## Purpose
Defines the behavior state machines that execute directives — their phases, timing constants, and observable patterns.

## Requirements

### Requirement: Phase-Based State Machines
Each Behavior MUST be implemented as a phase-based state machine that returns BehaviorResult (RUNNING, SUCCESS, FAILED) on each tick.

#### Scenario: Behavior returns result each tick
- GIVEN a MineBehavior in the "mining" phase
- WHEN the server ticks
- THEN the behavior MUST return RUNNING while mining is in progress
- AND return SUCCESS once all requested blocks have been mined

### Requirement: Channeling Speed
All behaviors that involve meditation or channeling MUST use 1-2 ticks per XP level (near-instant at 20 TPS). Conjuring uses 2 ticks per level, meditation uses 2 ticks per level, and channeling uses 1 tick per item and 1 tick per level.

#### Scenario: Uniform channeling speed
- GIVEN any behavior that needs to meditate for XP
- WHEN it enters its meditation phase
- THEN it gains 1 XP level every 1-2 ticks

### Requirement: Escalating Search
Behaviors that search for blocks MUST use escalating search radii: 32 → 64 → 128 → 256 → 512 → 1024 blocks.

The default starting radius of 256 belongs to `MineBehavior` (`SEARCH_RADII` 64 → 1024, unchanged by this change). For `WideSearchBehavior` the ladder is 32 → 64 → 128 → 256 → 512 → 1024 (`SHELL_RADII`) and its default ceiling is 512 (`DEFAULT_RADIUS`).

For `WideSearchBehavior`, a caller-supplied radius (`extra.radius`, or the directive's top-level `radius` when `extra.radius` is absent or unparseable; `extra.radius` wins) is the **starting** radius, not a ceiling: the behaviour MUST search first at the supplied radius itself (clamped to `[1, MAX_RADIUS]`, not rounded up to a ladder value), and thereafter MUST continue escalating through the ladder values strictly greater than it, up to the ceiling — the default 512, or the supplied radius itself when above 512, capped at `MAX_RADIUS` (1024). A supplied radius MUST NOT stop the escalation early: when it is below a ladder value the first shell is that radius and the ladder above it is still tried; when it is above a ladder value the ladder values up to and including it are skipped because the first shell already covered them; a supplied radius at or above `MAX_RADIUS` (1024) starts at `MAX_RADIUS` and has no ladder above it.

What a caller gets on `WideSearchBehavior` today: an omitted radius arrives as `extra.radius` "512" from the `wide_search` tool (its default is `DEFAULT_RADIUS`), so the first shell is 512 and the 512 ceiling ends the search after that shell; a top-level radius of 256 (the `Directive.Builder` default) is overridden by `extra.radius`; radius 16 → 16, 32, 64, … 512; radius 64 → 64, 128, 256, 512. The non-positive/absent fallback in `resolveMaxRadius` (starts at the first ladder value 32 to the 512 ceiling) is kept as an implementation fallback for direct callers; it is not the default any shipped surface produces.

The escalation-terminates test MUST be taken on the radii actually searched (the current shell's radius vs the next shell's radius), not on two unclamped ladder values. The searched radius of each shell is the radius actually swept; the failure reason MUST report the radius actually searched.

#### Scenario: Search radius escalates on failure
- GIVEN a MineBehavior searching for diamond_ore starting at radius 256
- WHEN no diamond_ore is found within 256 blocks
- THEN the search radius MUST escalate to 512 blocks
- AND if still not found, escalate to 1024 blocks before falling back

#### Scenario: A supplied radius below the first shell is the starting shell, then the ladder continues
- GIVEN a WideSearchBehavior given `extra.radius` 16 (below the first ladder value of 32)
- WHEN the radius-16 shell completes without a match
- THEN the first shell searched radius 16 (a 3×3 grid of 16-block cells = 9 cells, cell origins at center-16, center, center+16, so the cells span blocks center-16 .. center+31 on each axis: asymmetric, reaching 31 blocks in +X/+Z)
- AND the search expands to the next ladder value above it: 32, then 64
- AND a target at ~40 blocks from the centre is not in the radius-16 shell and is found once the escalation reaches a shell whose cell grid covers it (radius 32: its grid spans to 47; radius 64: to 79, so a target at ~50 blocks is found in the radius-64 shell)
- AND a target within 16 blocks of the centre is found during the radius-16 shell (the first shell is not deferred to the ladder)

#### Scenario: A supplied radius at a ladder value continues up the ladder
- GIVEN a WideSearchBehavior given `extra.radius` 64
- WHEN the radius-64 shell completes without a match
- THEN the search expands through 128 → 256 → 512 (the default ceiling) and stops there
- AND the failure reason reports the last radius actually searched (512 blocks)

#### Scenario: extra.radius overrides the top-level field
- GIVEN a directive with a top-level radius of 256 and `extra: {"radius": "16"}`
- WHEN the search starts
- THEN the first shell searches radius 16
- AND the effective radius is not 256

#### Scenario: An omitted radius from the wide_search tool is a single 512 shell
- GIVEN a `wide_search` tool call with no `radius` parameter
- WHEN the directive reaches `WideSearchBehavior` (the tool sends `extra.radius` "512"; `extra.radius` wins over the top-level 256 default)
- THEN the first shell searches radius 512
- AND there is no ladder value above 512 within the ceiling, so the search ends after that shell and the failure reason reports 512 blocks

#### Scenario: A non-positive radius falls back to the first ladder value
- GIVEN a WideSearchBehavior with `extra.radius` absent or non-positive and a non-positive top-level radius (a direct caller; no shipped surface sends this)
- WHEN the search runs
- THEN the search starts at the first ladder value 32
- AND escalation proceeds 32 → 64 → 128 → 256 → 512 and stops at the default ceiling

#### Scenario: Failure reports the radius actually searched
- GIVEN a WideSearchBehavior given `extra.radius` 64 searching for a target that is nowhere within range
- WHEN the ladder above 64 is exhausted (128 → 256 → 512)
- THEN the failure reason states the last radius actually searched (512 blocks)
- AND it does NOT state the unclamped ladder value 1024

#### Scenario: A supplied radius above MAX_RADIUS is clamped
- GIVEN a WideSearchBehavior given `extra.radius` 4096
- WHEN the search starts
- THEN the first shell radius is 1024 (`MAX_RADIUS`)
- AND there is no ladder above it, so the search stops after that shell

### Requirement: Ore Variant Matching
MineBehavior MUST handle ore variants by stripping namespaces, extracting the base material name, and matching any block containing both the base name and "ore".

#### Scenario: Slate ore variant matched
- GIVEN a search for "allthemodium_ore"
- WHEN scanning blocks
- THEN "allthemodium:allthemodium_slate_ore" is matched
- AND "allthemodium:deepslate_allthemodium_ore" is also matched

### Requirement: Item-to-Ore Name Resolution
MineBehavior MUST resolve item names to their corresponding ore block names before searching. When a directive target is an item name (e.g., "lapis_lazuli", "redstone", "diamond"), tickSearching() MUST map it to the ore block name (e.g., "lapis_ore", "redstone_ore", "diamond_ore") via `resolveItemToOre()` before passing it to `findBlock()`.

#### Scenario: Mining by item name finds ore blocks
- GIVEN a MINE directive with target "lapis_lazuli"
- WHEN tickSearching() runs
- THEN "lapis_lazuli" is resolved to "lapis_ore" before block scanning
- AND both "minecraft:lapis_ore" and "minecraft:deepslate_lapis_ore" are matched

#### Scenario: Mining by ore name still works
- GIVEN a MINE directive with target "iron_ore"
- WHEN tickSearching() runs
- THEN resolveItemToOre() returns null (no mapping needed)
- AND the search proceeds with "iron_ore" as before

### Requirement: Safe Y Positioning
GotoBehavior and FollowBehavior MUST adjust target Y coordinates upward if the destination is inside a solid block.

#### Scenario: No clipping into terrain
- GIVEN a goto target at (100, 64, 200) where Y=64 is solid stone
- WHEN the bot navigates there
- THEN the target Y is adjusted upward until a non-solid block is found
- AND the bot arrives on top of the surface

### Requirement: Cross-Dimension Follow
FollowBehavior MUST support cross-dimension teleportation when the target is in a different dimension.

#### Scenario: Follow across dimensions
- GIVEN a bot following "Steve" in the overworld
- WHEN Steve enters the nether
- THEN after a search delay (40 ticks), the bot teleports to the nether near Steve

### Requirement: Self-Healing Crafting
CraftBehavior MUST resolve full recipe chains and channel missing ingredients via XP when they cannot be found in inventory or the world.

#### Scenario: Missing crafting ingredient channeled via XP
- GIVEN a CraftBehavior executing a directive to craft a diamond_pickaxe
- WHEN the bot has sticks but no diamonds in inventory and none are findable in the world
- THEN the behavior MUST channel diamonds via XP meditation before proceeding with crafting

### Requirement: Self-Healing Brewing
BrewBehavior MUST resolve potion recipe chains, channel missing ingredients (including water bottles and blaze powder), and find or channel a brewing stand.

#### Scenario: Missing brewing stand channeled
- GIVEN a BrewBehavior executing a directive to brew a healing potion
- WHEN no brewing stand is found within the search radius
- THEN the behavior MUST channel a brewing stand via XP and place it before proceeding

### Requirement: Channeling Fallback
When MineBehavior cannot find the target block after exhausting all search radii, it MUST fall back to channeling the item via XP if it exists in the TransmuteRegistry.

#### Scenario: Mine falls back to channeling
- GIVEN a MineBehavior searching for ancient_debris
- WHEN all search radii up to 1024 have been exhausted with no blocks found
- THEN the behavior MUST fall back to channeling ancient_debris via XP if it exists in the TransmuteRegistry
- AND report the fallback in the progress events

### Requirement: Container Conjuring
ContainerStoreBehavior MUST conjure a new chest (3 XP) when no container with available space exists within search radius.

#### Scenario: Chest conjured when none available
- GIVEN a ContainerStoreBehavior attempting to store 64 cobblestone
- WHEN no container with free space is found within the search radius
- THEN the behavior MUST conjure a new chest at a cost of 3 XP and place it near the bot

### Requirement: Behavior Timing Constants
All behaviors MUST respect the following timing constants:

| Behavior | Constant | Value | Description |
|----------|----------|-------|-------------|
| ChannelBehavior | TICKS_PER_ITEM | 1 | Ticks per item conjured |
| ChannelBehavior | TICKS_PER_LEVEL | 1 | Ticks per meditation level |
| MineBehavior | TICKS_PER_LEVEL | 1 | Ticks per meditation level |
| CraftBehavior | TICKS_PER_LEVEL | 1 | Ticks per meditation level |
| BrewBehavior | CHANNEL_TICKS_PER_LEVEL | 1 | Ticks per meditation level |
| EnchantBehavior | TICKS_PER_LEVEL | 1 | Ticks per meditation level |
| EnchantBehavior | ENCHANT_DURATION | 20 | Ticks for enchanting animation (1 second) |
| ContainerPlaceBehavior | CHANNEL_TICKS | 5 | Ticks for container conjuring |
| GotoBehavior | MAX_TICKS | 600 | Timeout for navigation |
| ConjureAction | TICKS_PER_LEVEL | 2 | Ticks per meditation level (conjure ritual) |
| MeditateAction | TICKS_PER_LEVEL | 2 | Ticks per meditation level (meditate action) |

#### Scenario: Navigation times out
- GIVEN a GotoBehavior navigating to distant coordinates
- WHEN 600 ticks elapse without arriving
- THEN the behavior MUST return FAILED with a timeout reason

### Requirement: Deterministic Enchanting
EnchantBehavior MUST support deterministic enchanting by accepting a specific enchantment name and level. When a specific enchantment is provided, the behavior uses `ItemStack.enchant(holder, level)` to apply it directly. When no enchantment is specified, it falls back to vanilla random enchanting via `EnchantmentHelper.selectEnchantment()`.

#### Scenario: Deterministic enchantment application
- GIVEN an EnchantBehavior with target "sharpness 5 on diamond_sword"
- WHEN the behavior executes
- THEN it resolves "sharpness" via EnchantmentRegistry to get a `Holder<Enchantment>`
- AND applies Sharpness V directly to the diamond sword via `ItemStack.enchant(holder, 5)`
- AND 5 XP levels are deducted (1 per enchantment level)

#### Scenario: Random enchantment fallback
- GIVEN an EnchantBehavior with no specific enchantment
- WHEN the behavior executes
- THEN it uses `EnchantmentHelper.selectEnchantment()` with the specified tier option (0=basic, 1=mid, 2=max)
- AND all selected enchantments are applied to the item

### Requirement: BUILD Blueprint Contract
BuildBehavior MUST read the blueprint name from the directive's `target`
field, accepting `extra.shape` as a fallback, and MUST map common
blueprint synonyms onto the real set (pillar/watchtower→tower,
gate/door→wall, cube/keep/house/fortress→shelter). The real blueprints
are: shelter, wall, farm, tower, platform. Wall accepts
`extra.size|length|width` (length) and `extra.height`; tower accepts
`extra.height`; platform accepts `extra.size`. When the directive
carries non-zero x/y/z, they are the world-space build origin and the
bot teleports adjacent before placing; otherwise the bot's position is
the origin.

#### Scenario: L3 emits shape in extra
- GIVEN a BUILD directive `{"x":-9,"y":67,"z":-9,"extra":{"shape":"wall","material":"netherrack","size":21,"height":8}}`
- WHEN the behavior starts
- THEN it builds a 21-long, 8-high netherrack wall with origin (-9,67,-9)
- AND not a default shelter at the bot's position

#### Scenario: Invented blueprint name
- GIVEN a BUILD directive with target "pillar"
- WHEN the behavior starts
- THEN the tower blueprint is used and the alias is logged

### Requirement: Visible, Verifiable Construction
Fortress/stronghold construction MUST use `minecraft:quartz_block` as the
build material — never a terrain-native material (user directive,
2026-07-10). Terrain-native construction is invisible to players and
unfalsifiable to block criteria (natural blocks auto-pass). Structures
MUST be built in a cleared pocket: the `clear` blueprint excavates a
size×height×size volume (skipping unbreakable blocks, no item drops)
before walls go up.

#### Scenario: Quartz fortress in the nether
- GIVEN a stronghold build task in the nether
- WHEN L3 plans construction
- THEN the first build subtask clears a pocket larger than the footprint
- AND all wall/tower/keep materials are minecraft:quartz_block
- AND the derived excavation criterion checks air at the pocket's center

### Requirement: Combat Target Provisioning
Fake players do not trigger natural mob spawning, so CombatBehavior MUST
provision its own targets: when no matching target is found for
NO_TARGET_THRESHOLD ticks, it spawns a wave near the bot — of the
directive's specific target type when one is named, otherwise of generic
hostiles. Target-type matching MUST ignore the `minecraft:` namespace
(entity short strings carry no namespace).

If the directive's target does not resolve to a registered entity type
(e.g. a pseudo-target like "hostile_entity"), COMBAT MUST degrade to a
hostile-only sweep rather than filter on the unresolvable name — the
matcher and the spawner MUST always agree on what counts as a target.

#### Scenario: Specific-target sweep in an empty area
- GIVEN a COMBAT directive with target "minecraft:zombified_piglin" and no matching mobs in radius
- WHEN NO_TARGET_THRESHOLD ticks elapse without a target
- THEN a wave of zombified piglins is spawned near the bot
- AND the bot engages them (namespace stripped before matching)

#### Scenario: Pseudo-target degrades to hostile-only
- GIVEN a COMBAT directive with target "hostile_entity"
- WHEN the behavior starts and EntityType.byString finds no such type
- THEN the sweep runs in hostile-only mode (any Monster/Enemy matches)
- AND spawned waves are engageable rather than invisible to the matcher

### Requirement: Ceiling-Dimension Ground Placement
Any behavior that repositions a bot or spawns entities via terrain height
(patrol, wave spawning, dimension teleport) MUST NOT use the raw
MOTION_BLOCKING heightmap in dimensions with a ceiling — it resolves to
the top of the bedrock roof. Use a downward scan from below the ceiling
for a standable air pocket over solid, non-lava ground
(`BotPlayer.safeGroundY`).

#### Scenario: Teleport into the nether
- GIVEN a TELEPORT directive to minecraft:the_nether at (0, 70, 0)
- WHEN the bot arrives
- THEN its Y is below the nether's logical height (not on the bedrock roof)

### Requirement: Combat Enchantment Activation
CombatBehavior MUST activate weapon enchantments during attacks. Since bots use direct `hurt()` instead of `player.attack()`, the behavior MUST manually call `EnchantmentHelper.modifyDamage()` for damage-boosting enchantments (Sharpness, Smite, Bane of Arthropods) and `EnchantmentHelper.doPostAttackEffectsWithItemSource()` for post-attack effects (Fire Aspect, Knockback, Looting).

#### Scenario: Sharpness bonus applied in combat
- GIVEN a bot holding a diamond sword with Sharpness V
- WHEN the bot attacks a zombie
- THEN the base weapon damage is modified by `EnchantmentHelper.modifyDamage()` adding the Sharpness bonus
- AND Fire Aspect, Knockback, and other post-attack effects are triggered via `doPostAttackEffectsWithItemSource()`

### Requirement: Channel Auto-Registration
ChannelBehavior MUST auto-register items in the TransmuteRegistry when it encounters an item not already known. It checks ConjureAction's vanilla cost table for a known cost, and if found, registers the item automatically.

#### Scenario: Unknown item auto-registered during channeling
- GIVEN a ChannelBehavior attempting to channel "iron_ingot" on a fresh server
- WHEN "iron_ingot" is not in the TransmuteRegistry
- THEN the behavior checks ConjureAction.getVanillaCost("iron_ingot")
- AND if a cost is found, auto-registers it in the TransmuteRegistry
- AND proceeds with channeling without user intervention

### Requirement: Wide Search Behavior
WideSearchBehavior MUST implement a coordinated expanding-cube search across one or more bots using a checkerboard cell grid pattern. The search area is divided into CELL_SIZE x CELL_SIZE (16x16) cells in XZ. Cells are assigned round-robin across bots by index: cell i goes to bot (i % bot_count). This creates an interleaved checkerboard pattern so each bot covers the full area evenly rather than a contiguous sector. The behavior MUST support searching for both blocks and entities with fuzzy name matching.

#### Scenario: Single-bot wide search finds a block
- GIVEN a WideSearchBehavior with target "diamond_ore" at center (0, 64, 0)
- WHEN the bot scans expanding shells (32 → 64 → 128 → 256 → 512 → 1024)
- THEN blocks matching "diamond_ore" (including deepslate variants) are detected
- AND the bot navigates to the found block and reports its position

#### Scenario: Multi-bot coordinated search with checkerboard grid
- GIVEN 5 bots each receive a WIDE_SEARCH directive with the same center and target
- WHEN bot_index=0..4 and bot_count=5 are specified in the extra params
- THEN each shell's cells are divided round-robin: cell 0→bot 0, cell 1→bot 1, ..., cell 5→bot 0, etc.
- AND no two bots scan the same cell
- AND each bot searches multiple non-contiguous cells per shell (e.g., 58 cells each at radius 128)

#### Scenario: Fuzzy entity matching
- GIVEN a WideSearchBehavior with search_type=entity and target "cow"
- WHEN scanning entities in the search area
- THEN entities whose type ID or display name contains "cow" are matched
- AND typos within Levenshtein distance of 25% of the query length are tolerated

### Requirement: Wide Search Mapping Data
WideSearchBehavior MUST record notable blocks (ores, containers, spawners) encountered during scanning into the ProgressReport scan data buffer. The agent MUST be able to drain this data via GET /bot/{name}/scan_data to feed it into the terrain database.

#### Scenario: Ores discovered during search
- GIVEN a WideSearchBehavior scanning for "ancient_debris"
- WHEN iron_ore and diamond_ore blocks are encountered during the scan
- THEN those blocks are recorded in the progress report scan data
- AND the agent can poll /bot/{name}/scan_data to retrieve and store them

### Requirement: Layered Search Strategy
MineBehavior MUST alternate between two search strategies on each SEARCHING tick: shell-based scanning (existing expanding cubic shells at escalating radii) and column scanning (full Y depth from bot position down to bedrock within a smaller XZ radius of 32). This provides both wide horizontal coverage and deep vertical coverage without overloading any single tick. Column scan results are recorded for future reference via `drainColumnScanResults()`. Radius escalation only occurs on shell scan misses.

#### Scenario: Alternating search finds deep ore
- GIVEN a MineBehavior searching for diamond_ore on the surface
- WHEN tick 1 runs shell-based search at the bot's Y level (finds nothing)
- AND tick 2 runs column scan from bot Y down to bedrock within XZ radius 32
- THEN the column scan finds diamond_ore at y=-50 below the bot
- AND the bot navigates to and mines the ore

#### Scenario: Column scan records ore positions
- GIVEN a MineBehavior running a column scan
- WHEN iron_ore and gold_ore blocks are found during the scan
- THEN all found positions are recorded in columnScanResults
- AND they can be drained via `drainColumnScanResults()` for terrain mapping

### Requirement: Wide Search Tick Safety
All world reads in WideSearchBehavior MUST execute on the server tick thread. The behavior runs inside BotBrain.tick() which is called from ServerTickEvent.Post, ensuring tick safety. The per-tick scan budget MUST be capped to prevent tick overruns.

#### Scenario: Scan budget prevents lag
- GIVEN a WideSearchBehavior scanning a large area
- WHEN the scan loop runs on a server tick
- THEN at most 2048 blocks are checked per tick
- AND the server tick rate is not degraded

### Requirement: Wide Search Radius
`WideSearchBehavior` MUST read a search radius from the `radius` key of the directive's `extra` map, and MUST fall back to the directive's top-level `radius` field when `extra.radius` is absent or unparseable. The supplied value MUST be clamped between a floor of 1 and `MAX_RADIUS`, in the manner of `AreaLootBehavior.java:77`. When no radius is supplied on a shipped surface the supplied value is `extra.radius` "512" from the `wide_search` tool (its default is `DEFAULT_RADIUS`), so the first shell is 512 and the 512 ceiling ends the search after that shell; the non-positive/absent fallback in `resolveMaxRadius` (starts at the first ladder value 32 to the 512 ceiling) is kept unchanged for direct callers. The `MineBehavior` default starting radius of 256 (starts at 256; ladder 64 → 1024) is unchanged by this change.

The behavior MUST report the radius it actually searched. A search stopped after a small starting radius MUST NOT report an unclamped escalation value; reporting 32 blocks after searching 4 is a false statement to the user.

#### Scenario: A small radius searches only cells within it first
- GIVEN a live request to find a target within 4 blocks without walking
- WHEN the directive carries `extra: {"radius": "4"}`
- THEN the first shell scans only the cells within 4 blocks of the centre
- AND it does NOT perform the 25-cell, 32-block sweep first
- AND the number of cells scanned is 1 for a 16-block cell size

#### Scenario: The surfaces advertise the radius
- GIVEN the `goto_and_scan` skill seed and the L3 directive vocabulary
- WHEN the model reads either surface to compose a WIDE_SEARCH directive
- THEN both name `radius` as an accepted parameter
- AND both state that it is the starting distance to search, with escalation continuing above it

### Requirement: Search scans MUST be budgeted per server tick
`MineBehavior.tickSearching` (and any block-scanning behaviour that runs on the server thread) MUST bound the amount of world reading it does in one server tick. A scan MUST return after at most `MineBehavior.BUDGET_BLOCK_READS_PER_TICK` block-state reads (default 4096) and resume from where it left off on the next tick; it MUST NOT run an unbounded cubic shell nest or a full column sweep inside one tick. The scan MUST keep its position across ticks so the union of the resumed scans equals the unbudgeted scan. A resumed scan MUST NOT count the same block twice, and a target found within the budgeted prefix MUST be returned without waiting for later ticks.

Tests: `MineBehaviorBudgetTest` (each tick reads at most the budget; resumed scan reads the same set as the unbudgeted scan; a radius-128 search spans more than one tick); the budget constant is named in the scenario and in the code so a mutation to the budget reddens the test.

#### Scenario: A radius-128 search does not stall the server tick
- GIVEN a MineBehavior searching for acacia_log at radius 128
- WHEN the search runs over successive ticks
- THEN each tick performs at most `MineBehavior.BUDGET_BLOCK_READS_PER_TICK` (4096) block-state reads and returns
- AND the search continues on the next tick from its saved position
- AND the whole radius-128 search completes over more than one tick

#### Scenario: The resumed scan visits the same cells as the unbudgeted one
- GIVEN a search scan split across ticks by the budget
- WHEN all its ticks complete
- THEN the set of blocks read is the same as the unbudgeted scan's set (same shells, same columns, same order)

#### Scenario: The search does not block a status poll
- GIVEN a MineBehavior searching for acacia_log at radius 128
- WHEN the agent polls `GET /bot/<name>/brain` during the search
- THEN the poll is answered within its 5 s timeout (the cached-route rule lives in the api-http delta: "Cached status routes MUST NOT wait for the server thread")
- AND no poll reports `Read timed out`

### Requirement: One physical container holds one immutable positive id

The container registry (`ContainerRegistry`, the mod's in-memory map, and
`ContainerDB`, the Python-side Postgres store) MUST hold at most one entry per
**position and dimension**, and every id handed out MUST be a positive integer.
A container's id is decided once — by the mod's `register` — and never
replaced by a second discovery, a restart or a re-sync; the DB row records
that id.

- **A failed insert is a failure, not an id.** `ContainerDB.register` MUST
  return a positive id only when Postgres accepted the row. On any failure
  (constraint violation, connection error, anything else) it MUST return
  `None` (or raise) and MUST NOT return a negative sentinel such as `-1`.
  The caller (the discovery loop) MUST NOT record it in `_cache` and MUST NOT
  log `Discovered ... -> #<id>` when the insert returned no id (the id was
  already minted by the mod in the POST before the insert); the barrel stays
  unregistered in the DB this tick and the next discovery tick retries under
  the same id. A negative id MUST NEVER be a key in the mod's
  registry, in `_cache`, or appear as a `Discovered` id in the log.
- **A second discovery of the same position resolves to the existing id.** If
  the position+dimension already has an id (in `_cache` or in the mod's
  registry), the discovery MUST use that id — it MUST NOT create a second entry
  under another id and MUST NOT post a new id for it. The log line then names
  the existing id. A `POST /containers` for a position+dimension that already
  has an id is idempotent: it keeps the existing id and returns it.
- **The mod accepts an id only as written and only positive.**
  `POST /containers` carrying `id` MUST reject a non-positive id (`0` or
  negative) with HTTP 400 and MUST NOT insert it into the registry. `id` is
  the mod-minted id a DB row carries; `registerWithId` stores the entry under
  that id and
  raises `nextId` to at least `id + 1`; `register` mints `nextId++` as today.
  Two containers at the same position+dimension MUST NOT both exist in the
  registry: `registerWithId` at an occupied position keeps the existing id
  (does not create a second entry), and `register` at an occupied position
  returns the existing id instead of minting a new one (`POST /containers`
  without `id` at an occupied position likewise returns the existing id — see
  the `api-http` delta).
- **Who mints ids — exactly one runtime minter, the mod's `register`.**
  Two minters with overlapping ranges cannot be reconciled from either side's
  view: with DB max 3 the mod can mint 4 for a barrel it just placed
  (`ContainerPlaceBehavior:249`, `ContainerStoreBehavior:391,477`,
  `ContainerWithdrawBehavior:73`, `StoreAllBehavior:332` — all call
  `ContainerRegistry.register`) and the discovery loop's `SERIAL` nextval can
  also be 4 for a different barrel, and the client cannot see the mod's
  `nextId` (no endpoint exposes it). The spec therefore has **one** runtime
  minter:
  - **The mod's `register` mints every runtime id** (`nextId++`, starting at
    1, raised by `registerWithId` to `id + 1`). It is the only place a new
    container id is created while the process runs.
  - **The discovery loop posts WITHOUT an id.** `POST /containers` without
    `id` calls `register`: it mints `nextId++` at a free position and
    returns the **existing id** at an occupied one. The agent takes the id
    from the response and inserts the row into the DB **explicitly** under
    that id (`INSERT ... VALUES (id, ...)`, not the `SERIAL` default). The
    `SERIAL` default is never used at runtime and the DB never mints (below).
  - **The DB stays the durable store.** The mod's `nextId` is in-process and
    its ids are known to the DB by `sync_from_mod`; a fresh process restores
    `nextId` from the DB through the startup `sync_to_mod`
    (`registerWithId` raises `nextId` to `id + 1`), so after a restart the
    first mod-side mint is `max(DB) + 1`. Because the mod is the only minter,
    the discovery's id and a placed container's id come from the same counter
    and cannot coincide.
  - **The DB table is the durable store; the `SERIAL` default is never a
    source of ids.** Every runtime id is explicit (from the mod's `register`,
    passed to `ContainerDB.register` or written by `sync_from_mod`), so the
    `SERIAL` sequence is not used at runtime and no `setval` is required: the
    DB does not mint, and its sequence is irrelevant to id assignment. The
    table keeps `SERIAL PRIMARY KEY` only as schema (out of scope to change).
    A primary-key collision therefore cannot arise (only one minter exists);
    if one is seen anyway, it is a bug to report, not a case to swallow.
  - **A `register` call MUST NOT mint at a position the DB already holds an
    id for** — it returns the existing id (and that id is the DB row's id,
    because the startup `sync_to_mod` posted DB ids into the mod with
    `registerWithId`, and the mod keeps the first id at an occupied
    position). A mod entry whose position the DB does not hold is inserted
    by `sync_from_mod` under the mod's id. A primary-key
    conflict can therefore no longer arise from two minters; if one is seen,
    it is a bug to report, not a case to swallow.

#### Scenario: A DB insert failure is not turned into a negative id

- GIVEN the DB holds rows at ids 1 and 2 (loaded into `_cache` by `connect`,
  which selects `WHERE NOT removed`), the mod's `nextId` is 3, and the
  discovery loop finds a barrel at a NEW position (0, 117, 12) the DB does
  not hold
- WHEN the discovery posts `POST /containers` without an id (the mod mints 3
  and returns it) and the explicit-id DB insert then fails for any reason
  (connection error, constraint violation, anything else)
- THEN `ContainerDB.register` returns no id (`None`) and `-1` is nowhere in
  `_cache`, the mod's registry or the log
- AND the discovery does NOT log `Discovered ... -> #<id>` for it and does
  NOT add an entry to `_cache`; the barrel stays unregistered this tick
- AND on the next discovery tick the same barrel posts without an id again,
  the mod's `register` returns the existing id 3 (no new entry), the explicit
  insert now succeeds, and the barrel is registered on that first retry
- AND no entry exists under a negative id after the whole sequence

#### Scenario: A second discovery of the same barrel keeps the first id

- GIVEN the barrel at (0, 117, 12) was registered as id 3 (so `_cache` and
  the mod's registry both hold it; `exists_at` reads `_cache` and returns
  true)
- WHEN the discovery loop sees the same position again (a `POST /containers`
  without an id) — and separately a `POST /containers` for that
  position+dimension arrives with that id
- THEN the registry still holds exactly one entry for that position+dimension
  and its id is 3
- AND the no-id response carries id 3; the discovery loop skips the POST, the
  DB insert and the log entirely (`_cache` already holds the position), so no
  `Discovered ... -> #4` is ever logged and no second entry `#4` exists; the
  id-carrying POST answers 200 with id 3

#### Scenario: The mod mints, the discovery follows — a placed barrel and a discovered barrel never share an id

- GIVEN the DB holds container rows at ids 1 and 2 (loaded into `_cache` by
  `connect`; startup `sync_to_mod` posted them into the mod, so the mod's
  `nextId` is 3) and the mod's registry holds both at their DB ids
- WHEN a bot places a barrel A (not in the DB yet) and `register` mints 3 for
  it, and then the discovery loop finds a different barrel B at (0, 117, 12)
- THEN the discovery posts `POST /containers` **without** an `id`; the mod's
  `register` mints 4 for B (never 3) and returns it; the agent inserts B's row
  explicitly under 4 (no `SERIAL` default, no setval)
- AND no two containers hold the same id: A is 3, B is 4; no `duplicate key`
  and no conflict report occurs
- AND a later discovery of a third barrel posts without an id and gets 5, and
  `sync_from_mod` inserts A under its mod id 3
- AND a second discovery of B at (0, 117, 12) posts without an id, the mod's
  `register` returns the existing id 4 (no new entry, no new id), and no row
  is inserted for it

#### Scenario: After a stale restart the first discovery gets an id above the DB max on the first try

- GIVEN the DB holds a container row with id 2 (loaded into `_cache` by
  `connect`, so `sync_from_mod` inserts nothing for it on a warm cache), and
  the mod's registry holds that row at id 2
- WHEN a fresh agent process starts (`connect` → `sync_to_mod`) and the
  discovery loop then finds a new barrel at (0, 117, 12)
- THEN the startup `sync_to_mod` posted the DB id 2 with `registerWithId`,
  which raised the mod's `nextId` to 3, and the discovery's `POST /containers`
  without an id gets the mod-minted id 3
- AND the agent inserts the row explicitly under 3 and posts it; no
  `duplicate key` error, no `SERIAL` default and no setval is involved, and
  no retry tick occurs
- AND with an empty DB (`connect` → `sync_to_mod` with nothing to post) the
  mod's `nextId` starts at 1 and the first discovery gets id 1

#### Scenario: A soft-deleted row does not shadow a new container

- GIVEN the DB holds a row at (0, 117, 12) with `removed = TRUE`, id 3 (a
  fresh `connect`'s `_load_cache` selects `WHERE NOT removed`, so `_cache`
  does not hold it and `exists_at` returns false for that position), and the
  mod's registry does not hold it either
- WHEN a container is discovered at (0, 117, 12)
- THEN the discovery registers a new row with a new positive id and the mod's
  registry holds that new id, not the removed one

### Requirement: Placed and discovered containers share one id rule

A container placed by a bot (`ContainerPlaceBehavior`, `ContainerStoreBehavior`,
`ContainerWithdrawBehavior` call `ContainerRegistry.register`) and a container
discovered by the agent (`nearby_containers` → `ContainerDB.register`) land in
the same registry and the same DB table. Both MUST satisfy the one-id rule in
"One physical container holds one immutable positive id" and the HTTP rule in
the `api-http` delta: the mod's own `register` at an occupied position returns
the existing id, a `registerWithId` at an occupied position keeps the existing
id, and the discovered path takes its id from the mod's `register` (POST
without an id) rather than minting a local one.

#### Scenario: A placed chest and a re-discovered chest are one entry

- GIVEN the mod's registry holds a chest at (5, 118, 0) registered locally as
  id 1, the DB row for it is id 1 (a `sync_from_mod` ran after the placement
  directive, so `_cache` holds the chest at id 1)
- WHEN the agent's discovery loop sees the same chest
- THEN `exists_at` is true, so the loop posts nothing, inserts nothing and
  logs nothing; no second entry and no second row is created; the chest is
  still id 1 in both places
- AND when a second world process starts with the DB row id 1, the startup
  `sync_to_mod` has raised `nextId` to at least 2, so its next `register`
  mints 2 (or higher) and never collides with the existing row

#### Scenario: A discovered barrel keeps the DB id in the mod after a restart

- GIVEN the DB holds a barrel at (0, 117, 12) with id 3
- WHEN a fresh agent process starts
- THEN `sync_to_mod` posts `{"id": 3, ...}` and the mod's registry holds the
  barrel under id 3 (not under a locally minted id) and `nextId` is at least 4

### Requirement: A coordinate-free store binds to the container the plan placed

A `CONTAINER_STORE` that carries no coordinates MUST bind to the container this
plan placed — the container at the coordinates a companion `CONTAINER_PLACE` in
the same plan placed — and only when that container is gone or full does it
fall back to the nearest usable container by distance, not to whatever the
registry returns first.

Today a coordinate-free store takes the first entry the registry returns
(`ContainerStoreBehavior.java:95` → `tickFindContainer` `:121`), and the
registry's `getByDimension` (`ContainerRegistry.java:54-60`) iterates
`containers.values()` with no sort — `ConcurrentHashMap` order, which is hash
bucket order, not insertion order and not id order. The first entry is
arbitrary. In r3a5 the log shows the bot's chest at `1,118,0` placed but empty,
a coordinate-free store that completed `items_stored: 16`, and a barrel at
`-7,117,8` registered as the only container before the store — so the store's
success went somewhere other than the plan's chest. (The log does not name the
deposit destination; the empty chest plus a successful store plus registry
order is the inference.)

The bind MUST prefer, in this order:

1. a container at the coordinates a companion `CONTAINER_PLACE` in the same
   plan placed, if the store carries them (the normal path);
2. otherwise the container at the coordinates a companion `CONTAINER_PLACE` in
   this plan placed, looked up by position (NOT by `placedBy` or `createdAt` —
   `ContainerRegistry.register` is called on lookup miss too,
   `ContainerStoreBehavior.planLocated:371` and
   `ContainerWithdrawBehavior.java:73`, with `placedBy=bot` and a fresh
   `createdAt`, and nothing reads `placedBy`);
3. otherwise the nearest container in this dimension that has space.

A store that binds to a container other than the one the plan placed MUST say
so in its progress log, naming both the position it chose and the position the
plan placed, so a reader can tell the two apart. It MUST NOT silently report
success for a container that is not the plan's.

This requirement changes how the fallback chooses; it does not add a new
directive or loosen any check. The coordinates path (requirement
"CONTAINER_STORE honours its named position", 3a) is unchanged and still takes
precedence whenever the directive carries `x`, `y`, `z`.

#### Scenario: A coordinate-free store deposits into the chest the plan just placed
- GIVEN the bot placed a chest at `1,118,0` in this plan
- AND a `CONTAINER_STORE` carrying no `x`, `y`, `z` follows it
- AND another container is registered earlier in the same dimension
- WHEN the store runs
- THEN it deposits into the chest at `1,118,0`
- AND the chest holds the items
- AND the earlier-registered container is untouched

#### Scenario: A coordinate-free store falls back to the nearest usable container
- GIVEN no container was placed by this plan
- AND several containers in this dimension have space
- WHEN the store runs
- THEN it binds to the nearest one by distance from the bot
- AND not to whichever one was registered first

#### Scenario: A coordinate-free store that is not the plan's container says so
- GIVEN the plan placed a chest at P
- AND the coordinate-free store binds to a container at Q, Q != P
- WHEN the store completes
- THEN its progress log records both P and Q
- AND the store does not report a silent success that hides the substitution

#### Scenario: A coordinate-free store still works with no placement in the plan
- GIVEN a plan with no `CONTAINER_PLACE`
- AND a coordinate-free `CONTAINER_STORE`
- WHEN the store runs
- THEN it binds to a usable container in the dimension, as today
- AND this requirement does not turn a working generic store into a failure

### Requirement: CONTAINER_PLACE honours its named position

A `CONTAINER_PLACE` directive MAY carry coordinates. When all three of `x`, `y`,
`z` are present, those coordinates name the block the chest MUST be conjured
into, and the behaviour MUST place exactly there or fail. It MUST NOT substitute
a different position derived from where the bot happens to stand or which way it
faces.

A place with coordinates whose named block is not air MUST fail immediately,
with a reason naming the position, without walking and without attempting a
placement: walking cannot make a blocked block placeable. (This clause supersedes
the out-of-reach half of the earlier "not air, or out of reach -> fail" rule.)

A place with coordinates whose named block is air but out of the bot's reach
MUST first walk the bot to a standable spot within reach of the named block,
re-check that the block is still air, and then place — or fail naming the
position. It MUST fail naming the position and say it is unreachable only if
no path is found to within reach, or the walk does not arrive within the walk
budget named below. It MUST NOT fail the moment the bot is out of reach while
a walk can still reach the block. It MUST NOT place elsewhere on any of these
paths: the chest still goes at the named block or the behaviour fails naming
it.

The walk uses the mod's existing navigation: the per-behaviour movement
`GotoBehavior` performs (its own `player.move(MoverType.SELF, ...)` step plus
`GoToAction.shouldJump`, inline — `GotoBehavior` has no `moveToward` helper;
`CraftBehavior`, `BrewBehavior` and `WideSearchBehavior` each carry their own
private `moveToward` of the same shape). It adds no new directive and no raised
timeout. The walk budget is a new `MAX_WALK_TICKS` constant on
`ContainerPlaceBehavior`, sized like `GotoBehavior.MAX_TICKS = 600` (`:37`);
that name is the referent for "the walk budget" — `ContainerPlaceBehavior` has
no overall tick budget today (only `CHANNEL_TICKS = 5` at `:26`), and the other
behaviours' budgets differ (Brew `MAX_WAIT_TICKS = 500`, Craft/WideSearch none,
agent `DIRECTIVE_MAX_SECONDS = 900`), so the budget is named and defined here
rather than inherited from an ambiguous "existing" one.

A place with coordinates MUST NOT fall back to the block in front of the bot,
the block above it, or the bot's own cell. Reporting success for a chest
conjured somewhere else is the defect this requirement removes: a plan that
names a position is not served by a chest at a different one, however
successfully the conjuring itself completes.

Coordinates are all-or-none, on the same rule as the store. A directive carrying
some but not all of `x`, `y`, `z` MUST be treated as carrying no coordinates at
all, and is logged as such. A partial set is never half-used.

A place with no coordinates keeps today's behaviour: it conjures a chest at the
block the bot faces, falling back to the block above and then its own cell. That
path is what serves an order that asks for a chest without naming a place.

A place that reports success MUST leave a chest at the position it reports. The
behaviour MUST NOT report `containers_placed` for a successful place unless the
world accepted the chest placement at that position. The evidence is the level's
own result for the placement call (`setBlock` returning true), not a read-back of
the block state: the read-back is what made the earlier check unfirable, and a
block entity conjured in the same tick is not reliably visible to a subsequent
read anyway.

#### Scenario: A place with coordinates conjures at exactly that block
- GIVEN a `CONTAINER_PLACE` carrying `x`, `y`, `z` at a block that is air and within reach
- WHEN the behaviour runs
- THEN it conjures the chest into that block, regardless of where the bot stands or faces
- AND `containers_placed` reports it, on the evidence above (not a read-back of
  the block, which this behaviour does not perform)

#### Scenario: A named position that is not air fails, it does not fall back
- GIVEN a `CONTAINER_PLACE` carrying coordinates whose named block is not air
- AND the block in front of the bot is air
- WHEN the behaviour runs
- THEN it does not walk and does not conjure a chest in front of the bot, above it, or in its own cell
- AND it fails with a reason naming the position it was told to use
- AND it does not report `containers_placed`

#### Scenario: A named place out of reach walks into reach and then places
- GIVEN a `CONTAINER_PLACE` at `1,118,0`, which is air, and the bot is out of reach
- AND a path exists to a standable spot within reach of `1,118,0`
- WHEN the behaviour runs
- THEN it walks the bot to that spot (within `MAX_WALK_TICKS`)
- AND re-checks that the named block is still air
- AND places the chest at `1,118,0`
- AND `containers_placed` reports it

#### Scenario: A named place out of reach with no path fails naming the position
- GIVEN a `CONTAINER_PLACE` at a named block that is air but out of reach
- AND no path exists to a standable spot within reach of it
- WHEN the behaviour runs
- THEN it stops after the path attempt reports no path (no repeated move steps after that)
- AND the reason names the position and says it is unreachable
- AND it does not place a chest anywhere else
- AND it does not report `containers_placed`

#### Scenario: A named place in reach does not walk
- GIVEN a `CONTAINER_PLACE` at a named block that is air and within reach of the bot
- WHEN the behaviour starts
- THEN it places at the named block without walking
- AND it does not issue a movement step

#### Scenario: A place never reports success for a chest that is not there (2026-12-12, r3a3)
- GIVEN a `CONTAINER_PLACE` carrying coordinates at a named position
- WHEN the behaviour reports `containers_placed` as complete
- THEN the block at that named position is a chest
- AND a run that reports the place complete while the named block is air is a
  failure of this requirement, not a success

#### Scenario: A place with no coordinates still conjures in front of the bot
- GIVEN a `CONTAINER_PLACE` with `target` and no coordinates
- WHEN the behaviour runs
- THEN it conjures the chest at the block the bot faces, as today
- AND this path is unchanged by this requirement

#### Scenario: A partial coordinate set is not half-used on a place
- GIVEN L3 emits a `CONTAINER_PLACE` carrying some but not all of `x`, `y`, `z`
- WHEN the directive is prepared for dispatch
- THEN it is treated as carrying no coordinates
- AND it follows the coordinate-less path, with a log line recording the partial
  set and which components were present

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

### Requirement: A mining clear reaches below the feet and leaves the bot clear

A `BUILD clear` marked `extra.clear_scope = "terrain"` (a **mining clear**) is
for a mining-type order: it MUST clear the volume that reaches the ground under
the bot as well as the air in front of it. The blueprint the mod builds is the
same one clear mode already sweeps, extended downward.

- **One model, stated once.** The directive origin is the **box minimum**
  (`x0, y0, z0`) and the sweep is the directive's own `extra.height` layers
  from the origin upward: the box is `y = origin.y .. origin.y + extra.height
  - 1` for a plain clear and for a mining clear snapped to an order box. A
  **synthesised** mining clear (no order box) is the exception to the origin
  anchor: the mod finds each footprint column's own terrain surface `S(x, z)`
  at `BuildBehavior.start` and sweeps that column `S(x, z) - depth_below + 1 ..
  S(x, z) + height_up` (see the surface-anchor requirement below); the
  directive's `y0` is never the anchor for it. At synthesis a mining clear's
  `extra.height` is the existing upward height plus `extra.depth_below` (the
  layers of ground the sweep reaches below the column surface, counting the
  surface cell itself, clamped to `CLEAR_AREA_MAX_DEPTH = 8`, default
  `CLEAR_AREA_DEFAULT_DEPTH = 3`); after an order-volume snap it is the
  order's box height as-is (`_apply_order_volume`).
  A mining clear sweeps exactly its `extra.height` — the plain-clear floor of 3
  MUST NOT lift a snapped box of 1 or 2 layers (the order box above the feet
  snaps with `depth_below` 0; a height of 2 is swept as 2, never 3). The mod
  reads `extra.clear_scope`, `extra.depth_below` (the downward extent, a hint
  only; never an anchor for a synthesised clear) and `extra.feet_y`; it MUST
  NOT read `extra.depth` for the downward extent (that key is the z-extent).
- `BuildBehavior.start` MUST teleport the bot clear of the footprint before the
  clear runs — the attended-position rule every `BUILD` already uses — so a bot
  is never left standing on a cell the volume is about to remove. For a mining
  clear the teleport's **y MUST be the carried `extra.feet_y`** — the bot's
  real feet y, set at synthesis — and NEVER `origin.y` or `origin.y +
  depth_below`: once an order box has moved the origin that sum is not the
  feet cell (a box 40..55 with feet 64 gives 48, underground inside the box;
  a box 116..121 above the feet gives 116, inside the volume). The teleport is
  to `(dx - 2, extra.feet_y, dz - 2)`, x/z outside the footprint. A mining
  clear that carries NO usable `extra.feet_y` MUST NOT start: it MUST fail the
  directive before any block is touched, with a failure reason naming
  `feet_y missing` — the origin is the box minimum, so falling back to it
  would still bury the bot. For a plain clear (no `clear_scope` marker, no
  `feet_y` field) the anchor and the no-below-feet rule SHALL be unchanged
  (its `dy` is the feet cell, and it keeps the `origin.y` fallback).
- The clear computes and delivers the drops of each removed block exactly as
  the `collect` requirement says (`Block.getDrops(…, player.getMainHandItem())`
  → `BotPlayer.deliverTo`, counted in `items_collected` only for what was
  delivered, overflow to the vault).

#### Scenario: A mining clear removes the ground below the feet
- GIVEN a `BUILD clear` with `extra.clear_scope = "terrain"`, extra.depth_below
  3, `extra.height` 7 (`height + depth_below`) and `extra.feet_y` 112
- WHEN the clear runs with the directive origin at the box minimum (y 109)
- THEN the sweep covers 109 through 115 (the layers above the feet from 112 to
  115, the feet layer 112 itself, and three ground layers 111..109 below it)
- AND the cells at the feet layer (112) and down to 109 are in the sweep

#### Scenario: A short snapped box above the feet is swept as-is
- GIVEN a mining clear snapped to an order box 116..117 (height 2) with the
  feet at 64, so `extra.depth_below` is 0
- WHEN the clear volume is built
- THEN it sweeps 2 layers (116 and 117), not 3 — the plain-clear floor of 3
  MUST NOT lift a mining clear's snapped height

#### Scenario: The mining clear's teleport does not bury the bot
- GIVEN a mining clear whose directive origin is `y` = feet `- depth_below`
- WHEN `BuildBehavior.start` teleports the bot clear of the footprint
- THEN the bot's y is `extra.feet_y` (the feet cell), not the directive's
  origin y and not `origin.y + depth_below` when an order box moved the origin
- AND the bot is not placed inside the stone the volume is about to remove

#### Scenario: A mining clear without feet_y refuses to start
- GIVEN a `BUILD clear` with `extra.clear_scope = "terrain"` and `collect =
  "drops"` but no (or an unusable) `extra.feet_y`
- WHEN `BuildBehavior.start` runs
- THEN the directive fails with reason `feet_y missing` and no block is removed
- AND a plain clear with no `feet_y` still starts, anchored on its `dy`
  (the feet cell)

#### Scenario: The downward extent is clamped to the cap
- GIVEN `extra.depth_below` 40
- WHEN the clear volume is built
- THEN the downward extent is at most `CLEAR_AREA_MAX_DEPTH` (8) layers

#### Scenario: A plain clear does not reach below the feet
- GIVEN a `BUILD clear` with no `clear_scope` marker
- WHEN the clear volume is built
- THEN the volume starts at the origin (the feet layer) and extends upward
  only

### Requirement: The mining clear's box is anchored at the local terrain surface

A mining clear carries no order box; its volume is where the natural terrain
is, and the natural terrain is not where the bot's feet are. The eval world is
`level-type: normal`, seed `20261130`: the bot spawns at feet y 118 on a cherry
canopy and village build, while the ground is at y 113 — five layers below the
feet — so a box anchored at `feet_y - depth_below` (y 115..121) holds 5 terrain
blocks out of 1792 cells while the ground y 105..126 holds 2015 (measured by
the `fill … air replace #tag` probe, row `4ea2a2dc`). The mod MUST therefore
find the **per-column terrain surface** at execution time — each footprint
column's own surface, from the same vanilla tags the terrain boundary uses —
and anchor each column on it; the planner MUST NOT guess a surface height.

- **The surface anchor.** For a mining clear (`collect = "drops"` and
  `clear_scope = "terrain"`) that carries no order box (not snapped by
  `_apply_order_volume` — see the l3 requirement), the box is anchored on the
  **terrain surface** the mod finds at execution time. The surface is a
  fact about the world, not a single layer: the eval world's top layers hold
  stray terrain blocks over built ground (the probe found 5 terrain cells in
  y 115..121 — 3 stone, 2 dirt — over a ground at y 113, row `4ea2a2dc`), and
  any one of them not standing on the ground would take a highest-cell
  surface back up above the ground. The surface is therefore **per column**,
  never a single layer chosen by a maximum over the footprint.
- **The surface is per column.** (`height_up` below is the reading's upward
  height: `height_up = extra.height - depth_below`, `extra.height` the
  reading's upward height plus `depth_below` as today.) Each of the 256
  footprint columns is read
  on its own: from `feet_y` down to `feet_y - CLEAR_MAX_DEPTH_BELOW` (cap
  `CLEAR_MAX_DEPTH_BELOW = 8`), the first natural-terrain cell is that
  column's surface `S(x, z)` — one state read per cell with early exit (the
  same tags as `isNaturalTerrain`: `#base_stone_overworld`,
  `#base_stone_nether`, `#dirt`, `#sand`, the eight per-ore tags, and the
  loose ground block ids `gravel`, `soul_soil`, `clay`), found in
  `BuildBehavior.start` from the loaded level (no new chunk load, no world
  scan beyond the footprint), only `feet_y .. feet_y - 8` — at most 9 cells
  per column. A column with no terrain cell in that range is a **void column**
  (a pillar of water, a deep overhang, a build to the floor): it is skipped,
  contributes no box cell, and does not stop the other columns.
- **The box is the union of the column sweeps.** Each non-void column sweeps
  `S(x, z) - depth_below + 1 .. S(x, z) + height_up` (`depth_below` the
  reading's, default 3, capped at 8; `height_up = extra.height -
  depth_below`, the reading's upward height — the sweep's total vertical span
  is `height_up + depth_below = extra.height`, the same total vertical span
  the feet-anchored box had). `depth_below` is the number of ground layers the
  sweep counts below the surface, the surface cell `S(x, z)` included: at
  `depth_below` 3 the sweep holds `S`, `S-1`, `S-2` — three ground layers —
  matching today's feet anchor (`feet-1 .. feet-3`), so a flat-ground surface
  anchor is the same box the feet anchor gave (`S = feet - 1`: sweep
  `feet - depth_below .. feet + height_up - 1`). The x/z footprint is
  unchanged (`origin.x .. origin.x + size - 1`, `origin.z .. origin.z + size -
  1`). The mod's reported box for the criterion is the bounding box of the
  swept cells: `x, z` the footprint, `y0 = min { S(x, z) } - depth_below + 1`,
  `y1 = max { S(x, z) } + height_up`. Inside that bounding box a column
  carries cells only between its own `S(x, z) - depth_below + 1` and `S(x, z)
  + height_up`; a cell in the bounding box that is outside a column's own
  sweep (a tall bump beside a low ground) is not part of the clear and is
  not removed. On flat ground every `S(x, z)` equals the one surface and the
  bounding box is `S - depth_below + 1 .. S + height_up` — the surface anchor,
  which equals the feet-anchored `feet_y - depth_below .. feet_y + height_up
  - 1` when the feet stand on the ground (feet 112, S 111: sweep 109..115).
- **The downward extent is counted from the column surface, not the feet.**
  `extra.depth_below` MUST count down from `S(x, z)` (the column's terrain
  surface, surface cell included), not from `feet_y`: on a canopy spawn with
  ground at y 113 the column's bottom is `113 - 3 + 1 = 111` (y 111..117 for
  height_up 4), never `feet_y - depth_below` (y 115). The cap
  (`CLEAR_AREA_MAX_DEPTH = 8`) still bounds `depth_below`.
- **A stray terrain cell does not move the box.** A terrain cell standing
  over the ground — one cobblestone at y 116 over ground at y 113 — is that
  column's own surface: the column's `S(x, z)` is 116 and its sweep is 114..120
  (`116 - 3 + 1 .. 116 + 4`); the column's ground at y 113 is NOT in that
  sweep (it lies below the sweep's bottom 114), and the other 255 columns
  anchor on their own y 113 ground (sweep 111..117). The box collects the
  ground of the 255 columns and the stray cell in this one — well over 16
  natural-terrain blocks — never a box lifted above the ground by one stray
  cell. (The stray cell is terrain, so it is removed too.)
- **No terrain within the cap is a refusal.** When NO footprint column has a
  terrain cell in `feet_y .. feet_y - CLEAR_MAX_DEPTH_BELOW` (a void, a deep
  build overhang, a body of water over stone beyond the cap), the mining clear
  MUST NOT start: `BuildBehavior.start` fails the directive naming `no terrain
  within cap` and removes no block — a refusal, never a silent 5-terrain-block
  clear. A single void column beside solid ones is not a refusal; the solid
  columns clear as usual.
- **Teleport y stays `extra.feet_y`.** The bot stands above the box (on the
  canopy, feet 118, box 111..117) and the teleport keeps its y at the feet:
  `(dx - 2, extra.feet_y, dz - 2)`. `extra.feet_y` is still required (a
  mining clear without a usable `extra.feet_y` still fails naming `feet_y
  missing`), and the teleport y is still never derived from the origin or the
  surface. The order-box snap is unchanged: when an order names a box, that
  box wins as-is (origin, `extra.height`, the carried `feet_y`), the
  terrain-surface anchor is NOT applied, and the snap re-derives `depth_below`
  as a hint from `feet_y - order.y0` exactly as today.
- **Completion checks the swept cells only, never the bounding box.** The
  agent cannot see the terrain surface at plan time (no planner guess), and
  the sweep is per column (`S(x, z) - depth_below + 1 .. S(x, z) + height_up`),
  so a cell in the bounding box that lies outside a column's own sweep (the
  stray column's ground at y 113 beside its 114..120 sweep, a bump above the
  feet in a low column) is NOT swept and is NOT removed. There is ONE
  mechanism, the mod-reported count: the mod reports `terrain_left` in the
  clear directive's result — the number of natural-terrain blocks left inside
  its own per-column sweeps (`S(x, z) - depth_below + 1 .. S(x, z) +
  height_up` for each non-void column; cells in the bounding box outside every
  column's sweep are not counted) — and the terrain criterion IS `terrain_left
  == 0`. The agent never evaluates the terrain itself and never re-derives a
  per-column range. A criterion that reads "no natural terrain in the
  reported bounding box" would stay False forever whenever the box spans
  sweeps at different heights (the 111..120 bounding box of a stray-cell
  world, while 113..113 of that column was never swept); it MUST NOT be
  used. A mining clear whose criterion was written for `feet_y - depth_below`
  (y 115..121) MUST NOT pass while the surface sweep (y 111..117) is the one
  it built.
- A plain clear (no `clear_scope`) is unchanged: its box starts at the origin
  (the feet cell) upward, no surface search, no refusal.
- The runner-shaped fixture is the probe's row `4ea2a2dc` world: a 16x16
  footprint at feet y 118 on cherry leaves with village build above and a
  ground at y 113 (stone, dirt, coal, iron, emerald ore), read from the
  column data (`/tmp/o1dump/raw.json`'s per-layer histogram and the 5 ground
  columns).

#### Scenario: A canopy spawn clears the terrain at the column surfaces, not the leaves at the feet
- GIVEN a mining clear with `extra.height` 7 (a 4-layer upward reading plus
  `depth_below` 3) and `extra.feet_y` 118, on the o1 world: cherry leaves and
  village build at y 115..121, the ground at y 113 (a sample: y 113 holds 166
  non-air cells of the 256 footprint columns, probe row `4ea2a2dc`; the
  column surfaces in the ground-column sample are 109..113, not all 113), and
  5 stray terrain cells somewhere in y 115..121 (3 stone, 2 dirt — the probe
  records only the region-A counts in y 115..121, not their y)
- WHEN `BuildBehavior.start` runs
- THEN a column whose surface `S(x, z)` is 113 sweeps `111..117` (`S - 3 + 1
  .. S + 4`), not `115..121`; a column whose own surface is one of the stray
  cell layers (a terrain cell at y >= 115) sweeps from that layer, so the
  bounding box top is at least 119, not 117 (a stray at y 115 gives a top of
  119, a stray at y 116 a top of 120)
- AND the bounding box is the top of the highest column sweep over the whole
  footprint — at least 16 natural-terrain blocks are swept (the ground's
  terrain below the feet plus the stray cells), well above the 5 the
  feet-anchored 115..121 box held; the 2015 figure is the y 105..126 count
  and is an UPPER BOUND only (the sweep is 111..117 on a y 113 column, so
  terrain below 111 is not reached)
- AND the leaves at the feet layer are skipped (not terrain) and stay standing

#### Scenario: A stray terrain cell over the ground does not lift the box off the ground
- GIVEN a mining clear on flat ground at y 113 (each column's surface 113,
  `depth_below` 3, `height_up` 4) EXCEPT one column with a cobblestone at y 116
  standing over the same ground at y 113 (a stray village/boulder block)
- WHEN `BuildBehavior.start` runs
- THEN that column's surface is 116 and its own sweep is `114..120`
  (`116 - 3 + 1 .. 116 + 4`), its ground at y 113 is NOT in that sweep (below
  114), and the other 255 columns sweep `111..117` from their own surface
- AND the box collects well over 16 natural-terrain blocks — the 255-column
  ground plus the stray cell in this one — never a box lifted above the
  ground by the one stray cell
- AND the stray cobblestone (terrain at 116) is itself removed, the leaves
  and build beside it stay standing
- AND once the clear finishes, the mod reports `terrain_left` = 0 — the
  natural-terrain blocks left in its per-column sweeps (the stray column's
  sweep 114..120 is clear; its never-swept ground at 113 is outside the sweep
  and is NOT counted) — so the criterion `terrain_left == 0` is True; it is
  NOT over the 111..120 bounding box, which would stay False forever because
  that column's 113 was never swept

#### Scenario: Flat ground gives exactly today's box
- GIVEN a mining clear on flat ground where the feet stand on the ground:
  feet 112, the block under the feet is terrain, so every column's surface
  `S(x, z)` is 111; `depth_below` 3, `height_up` 4 (`extra.height` 7)
- WHEN `BuildBehavior.start` runs
- THEN each column sweeps `111 - 3 + 1 .. 111 + 4` = `109..115`
- AND that is exactly the feet-anchored box `feet_y - depth_below ..
  feet_y + 4 - 1` = `109..115` the pre-surface model gave for the same GIVEN
  (S = feet - 1): `depth_below` counts the surface cell, so flat ground is
  unchanged from today
- AND the scene still clears the terrain under and around the feet (109..115
  holds the ground)

#### Scenario: No terrain within the cap is a refusal, not a silent clear
- GIVEN a mining clear whose column layers from the feet down to `feet_y -
  CLEAR_MAX_DEPTH_BELOW` (y 110 with feet at 118) hold no natural-terrain
  block at all (only leaves, planks, glass, or air)
- WHEN `BuildBehavior.start` runs
- THEN the directive fails naming `no terrain within cap`
- AND no block is removed and the clear does not start

#### Scenario: An order box keeps its own anchor
- GIVEN a mining clear snapped to an order box 40..55 (16 layers) with the
  feet at 64
- WHEN `BuildBehavior.start` runs
- THEN the box is the order's 40..55 as-is — no terrain-surface search, no
  re-anchoring, `depth_below` 8 is a hint only
- AND the teleport y is still `extra.feet_y` (64), outside the box

### Requirement: A mining clear removes natural terrain only

For a `BUILD clear` with `extra.clear_scope = "terrain"`, the clear loop MUST
remove a cell only when the block at that cell is natural terrain, decided from
the vanilla block tags (`BlockState.is(tag)`) and block-id equality:
`#minecraft:base_stone_overworld`, `#minecraft:dirt`, `#minecraft:sand`, the
eight per-ore tags (`#minecraft:coal_ores`, `#minecraft:iron_ores`,
`#minecraft:copper_ores`, `#minecraft:gold_ores`, `#minecraft:redstone_ores`,
`#minecraft:lapis_ores`, `#minecraft:diamond_ores`, `#minecraft:emerald_ores`),
`#minecraft:base_stone_nether` (`netherrack`, `basalt`, `blackstone`), plus three
loose ground blocks that have no ground-only vanilla block tag and are matched
by block-id equality: `minecraft:gravel`, `minecraft:soul_soil`,
`minecraft:clay`. Every other block in the volume — planks, stone bricks,
deepslate bricks, slabs, stairs, fences, doors, lanterns, books, chains, glass,
wool, chests, logs and leaves — is skipped and left standing. The test is
`BlockState.is(tag)` / block-id equality, never a string match on a block's
name; `sculk_replaceable_world_gen` MUST NOT be the boundary (it contains
`deepslate_bricks`, `deepslate_tiles`, `cobbled_deepslate`).

- A skipped cell MUST NOT be a failure: the clear completes when its reported
  `terrain_left` is 0 — the natural-terrain blocks left in the cells the clear
  actually swept (for a synthesised mining clear the per-column sweeps `S(x, z)
  - depth_below + 1 .. S(x, z) + height_up`, never the bounding box that spans
  them; otherwise the clear's box) — and the built cells that stand are the
  intended outcome.
- A plain clear (no `clear_scope`) MUST NOT be restricted: it removes every
  breakable block in its volume, as today.
- The classification reads only the block state of a cell the blueprint
  already names (`CLEAR_BLOCKS_PER_TICK = 16` per tick, no new world scan).
- A cell that cannot be broken (hardness < 0, or unbreakable) SHALL be skipped,
  as today.

#### Scenario: A structure block in a mining clear's volume is left standing
- GIVEN a mining clear whose volume holds `minecraft:spruce_planks`,
  `minecraft:stone_bricks`, `minecraft:lantern` and `minecraft:stone`
- WHEN the clear loop visits those cells
- THEN the stone is removed and its drops delivered
- AND the planks, bricks and lantern are skipped and left in the world

#### Scenario: Completion is "no terrain left", not "every cell air"
- GIVEN a mining clear whose volume held terrain and village blocks
- WHEN the terrain has been removed and a village block still stands
- THEN the clear reports complete (no terrain remains)
- AND the standing built cell is not a failure

#### Scenario: A plain clear still removes every breakable block
- GIVEN a `BUILD clear` with no `clear_scope` marker
- WHEN its volume holds a structure block and terrain
- THEN both are removed

#### Scenario: Terrain is decided by the vanilla tags
- GIVEN a cell whose block is in `#minecraft:base_stone_overworld`,
  `#minecraft:dirt`, `#minecraft:sand` or one of the eight per-ore tags, or is
  `minecraft:gravel`, `minecraft:soul_soil`, `minecraft:clay`,
  `minecraft:netherrack`, `minecraft:basalt` or `minecraft:blackstone`
- WHEN the mining clear classifies the cell
- THEN it is treated as terrain
- AND a cell whose block is in none of those tags and is not one of the three
  loose ground blocks (`gravel`, `soul_soil`, `clay`) (a plank, a stone brick,
  a deepslate brick) is treated as built and skipped

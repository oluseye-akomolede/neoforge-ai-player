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

### Requirement: Coarse-to-Fine World Query

The mod MUST answer a **world query** — "where is the nearest block of id `T`
within `R` of an origin" — by searching a compressed, multi-level view of the
world: coarse k=8 occupancy bitmaps first, then fine detail only for the
coarse cells that can hold the target. The query is consumed by bot code; the
consumer learns only the answers the behaviour reports (for example a found
position), not a world-state cube. The route answers over the **full search
extent in one call**: `R` is the radius the caller searches (1..1024, clamped
to 1024 with `radius_clamped: true`), covered by `shellSequence` (the ladder 32, 64, 128, 256, 512 and the supplied
radius when it is not on the ladder; a starting radius at or above 512 walks
the ladder up from 32 to its own radius, so a large radius never misses a
target a smaller radius finds: start 512 → 32, 64, 128, 256, 512; start 768 →
32, 64, 128, 256, 512, 768; start 1024 → 32, 64, 128, 256, 512, 1024). The answer is per shell: for
each shell in the extent the nearest hit and the shell's own bytes, time and
unloaded cube count — the whole ring 128, 256 or 512 is covered, not just the
first 64. The work a call may do is fixed and advertised in the answer as
`bytes.plain` and `ms` with the budgets over the whole extent at 4 targets:
the box of half-side `s` is `2s+1` wide (a square, `cellsFor`) and full height
(6 cubes of 64), so it holds `ceil((2s+1)/64)² × 6` 64³ cubes — 24 (32),
54 (64), 150 (128), 486 (256), 1,734 (512) — and the shells are nested rings
over that one box (ring = box minus the inner box: 24, 30, 96, 336, 1,248).
At most 4 × 41 B = 164 B per hit cube and 4 × 12 B = 48 B per cube without
the target (12–41 B per 8³ cube measured), so the whole 512 box (1,734 cubes) is at most
278.0 KB of zlib masks (every cube a hit for all 4 ids), 81.3 KiB when all
absent, and 433.5 KB uncompressed; the 512 ring alone is ≤ 199.9 KB (all
hit); 256 is ≤ 53.8 KB; 64 is ≤ 4.8 KB. The mask build is never on the call
path: it is a bounded background task (≤ 2 ms per server tick), a call
answers from the cubes already built (`pending` for shells not yet built),
transient memory ≤ 4 MB (masks 0.44 MB plain + one chunk's sections at a
time), and the call's walk answers for a 512 start (4 targets; larger extents
scale with cube count — 3,750 at 768, 6,534 at 1024 — and the route's configured api-http handler await
cuts a call it does not finish off with 503); the server thread does not wait for
the walk (the walk runs on a worker; the server thread spends only fine-read
tasks, inside the shared per-tick budget). Two bounds apply: the
**machine-readable query answer** (positions, distances, per-shell counters)
is a compact JSON body of at most 16,384 bytes, and the **mask map** (the
per-cube cache as a re-zipped, single-entry cache file, `/api/world_query/index`
for a bounding box) is served as a separate opt-in resource whose size is the
sum of the coarse cubes in the box (the 278 KB whole-512-box figure above);
when a mask map answer for a box exceeds the route's response cap (after
re-zipping as one blob) it is refused with HTTP 413 — k=8 is the coarse level
already, so the caller narrows the box or asks fewer targets. At most 8 target ids per
call (more are rejected with 400). The route is an **observation** endpoint
under the existing `api-http` Thread Safety and Timeouts requirements: the
route's `server.execute()` task only issues the query and returns at once;
the HTTP handler thread awaits the walk's result future under the api-http
single configured timeout value, and an expired await returns the documented HTTP 503 error body — never a 200 with a
partial body unless the walk has published a partial answer (run 13, §12h.3; the api-http clause "Partial answer at expiry before 503" is the single source for this case: 200 with that partial answer when one exists, 503 only when no shell was walked). The
measured reference is one 64³ cube: coarse 37 B + fine 368 B = 384 B (pooled
median of 9 hits), worst single hit 1,587 B; a full 64³ RLE cube is 10,066 B
median (worst 37,947 B).

#### Scenario: Nearest target found in the starting ring

- **WHEN** `world_query` is called for `minecraft:oak_log`, origin (0, 64, 0),
  radius 64, and a loaded chunk in that ring holds oak logs
- **THEN** the answer names the nearest oak log position and its distance
  inside each shell, the first hit shell is reported, `hits` is at least 1,
  `ring.unloaded` is 0, and the compact response body is at most 16,384 bytes

#### Scenario: Target absent from the ring

- **WHEN** `world_query` is called over a ring all of whose cells are loaded and no block of the target id is present
- **THEN** the answer is `nearest: null` with `ring.unloaded: 0` — absent over the loaded ring — and every shell of the extent is reported in `shells` with its mask bytes (12 B for the empty 64³ cube, measured)

#### Scenario: Target present but rare

- **WHEN** the target exists in the searched extent only as a few scattered
  blocks (for example 3 diamond ores in the 1,734-cube 512-block box; 8,388,608–4,294,967,296
  blocks and 512–262,144 coarse cells per target), and every coarse cube not
  holding it is a flat 12-byte mask
- **THEN** the coarse masks for the extent are dominated by absent cubes (the
  measured per-cube zlib of a hit cube is 12–41 B, an absent cube 12 B),
  the hit cubes narrow the fine read to the few 8³ cells that hold the target,
  the answer returns the nearest hit in the first shell that holds one, and
  the reported `bytes.plain` and `ms` stay within the design.md §5
  budgets for the extent (whole 512 box ≤ 278 KB worst case, 81.3 KiB all
  absent), and no full-cube RLE is sent for an absent cube

#### Scenario: Unloaded cells are never reported as absent

- **WHEN** part of the query ring is in unloaded chunks and the target is not found in the loaded part
- **THEN** the answer is `nearest: null` with `ring.unloaded` greater than 0 and the unloaded cell count in the answer; the query MUST NOT claim the target is absent from the ring. Out past the loaded chunks (radius 512 commonly spans chunk borders), each shell reports its own unloaded cube count, and the search continues into the next shell only when the caller's ladder says so (unloaded is "unknown", not "absent")

#### Scenario: A block change after build is seen

- **WHEN** a block is placed or broken in a loaded chunk after its cube slice was built, and a query follows
- **THEN** the fine read sees the current block state and the coarse mask is re-verified (dirty chunk or `lastVerified` older than 100 ticks); no stale hit is reported

#### Scenario: The search callers use the query with a fallback

- **WHEN** `MineBehavior` (its budgeted `BlockScanCursor` search) or `WideSearchBehavior` (its `shellSequence` ladder) searches for a block target and the world query is available
- **THEN** the caller issues one `world_query` for its search extent — `MineBehavior` for the current `SEARCH_RADII` radius, `WideSearchBehavior` for its current shell — and gets the nearest hit position and shell; on `nearest: null` it advances its ladder as today; the hit position and escalation match the existing scan. When the query is unavailable (older mod, error, timeout — including the 503), the caller uses its existing `BlockScanCursor` scan unchanged as the fallback

#### Scenario: Limits are enforced

- **WHEN** a call names more than 8 targets, or a search radius above 1024, or the call does not answer within the configured timeout
- **THEN** more than 8 targets are rejected with HTTP 400, a radius above 1024 is clamped to 1024 and the answer carries `radius_clamped: true`, and an expired wait (on the HTTP handler thread) returns the HTTP 503 error body the caller falls back on

### Requirement: World Query Read Cost Is Bounded

The query call MUST read only already-built coarse masks and the fine detail
of candidate cells; it MUST NOT deflate masks, build cubes, or scan the whole
extent past a hit while serving a call. The bounds are:

- **Cached mask bytes**: each cube's compressed size is computed once when
  the cube is built and cached; a call reports `bytes` from the cache and
  never deflates a mask again.
- **Nearest-first fine reads**: candidate 8³ cells are visited in
  nearest-first order per shell; the fine read stops as soon as no remaining
  candidate cell can hold a nearer hit than the best confirmed one. The
  fine layer compares the block state (block / block id) directly, not a
  formatted registry-key string per block position.
- **Built masks only, bounded time**: a call reads the built masks of the
  shells in its extent; a shell not yet built answers `pending: true` without
  live block reads. The walk runs on a worker thread; the server thread
  spends at most the shared per-tick query budget (≤ 2 ms) on the call's
  fine-read tasks, never a waited budget. Outcome rule for a route walk: it answers 200 inside the configured
  api-http handler await if and only if its fine-read work fits the await's
  budget slices (await ÷ 50 ms ticks of the shared ≤ 2 ms/tick budget) — a
  walk that needs no fine read (its cubes are settled and its coarse scan
  yields no candidate cell to confirm, e.g. a never-generated box) is the
  fit-with-zero-fine-reads member of that rule, not a separate case; the
  ordinary absent case does produce candidate cells and does its fine reads
  like any walk. A route walk whose fine reads exceed what fits cannot
  answer a complete Outcome inside the await: the await expires first, and
  the route answers 503 `"reason": "in_progress"` (it is still waiting on
  queued fine-read tasks, including one the per-tick budget has not reached
  yet) — except when the walk has published a partial answer by then
  (run 13, §12h.3: a built inner shell with a hit, or the shells walked so
  far), in which case the route answers 200 with that partial answer body
  and the caller falls back to its scan only when the 503 is returned.
  A walk still waiting on queued fine-read tasks at the await expiry with
  no partial answer is `in_progress`; a returned 200 may carry
  `pending: true` for a shell whose cubes are not all built (the walk
  completed inside the await, or the partial answer carries the remaining
  shells pending).
  The extent size (4 targets over the full 512 extent, 1,734 cubes; 768 or
  1024 start: ≤ 3,750 and 6,534 cubes) enters through the cube ledger read
  and the fine-read count, not as a separate guarantee. The configured api-http handler
  await is enforced on the HTTP handler thread; an over-await call is
  answered with the documented 503 when the walk has no partial answer,
  never with a bare partial 200 — and with the partial-answer 200 of run 13,
  §12h.3, when the walk has published one (api-http "Partial answer at
  expiry before 503" is the single source for the deadline answer).
- **Settled**: the shell walk stops as soon as the innermost shell that holds
  a hit has produced it; a shell after a hit is not scanned for hits (the
  answer reports that hit shell and no later hit), so a near hit does not pay
  for the far shells or for the later shells' cubes (run 13, §12h.1: once
  every target has a hit, the walk answers from it — no further shell is
  walked, queued or marked pending; a shell after a hit never turns the
  answer into `pending` or hides the hit). A shell that was walked before the
  hit and reported pending with nothing to wait on (the walk did not wait on
  it) does not keep the answer pending once every target is settled, and a
  target held in a pending ring that the walk waited on inside its bound is
  answered from the first shell that holds its hit when that ring settles —
  never `nearest: null` while a built inner shell already holds a hit.
- **No block reads for an empty shell**: in a built shell that holds no
  target bit, no candidate cell exists and the fine layer is not called; the
  work is iterating the shell's built masks, never a scan of the blocks.

#### Scenario: A call costs the same on the second run and never deflates

- **WHEN** a query is run twice over the same built cubes
- **THEN** the mask bytes reported are the cached values (the deflate count
  per query is zero), and the reported `bytes` are unchanged between the
  runs

#### Scenario: Fine reads stop at the nearest confirmed hit

- **WHEN** a shell holds candidate cells at several distances
- **THEN** the fine layer visits candidate cells nearest-first and stops
  once no further candidate can beat the best confirmed hit; the number of
  live block reads for the shell is bounded by the candidates nearer than
  the hit plus the cells of equal distance

#### Scenario: A shell not yet built is pending, not a live scan

- **WHEN** the query is called and some cubes of a shell have not been built
  yet by the background builder
- **THEN** that shell answers `built: false, pending: true` with no live
  block reads and no cube builds triggered by the call; the shells that are
  built answer normally; the call answers within its own walk and the api-http configured
  handler await applies on the HTTP handler thread (at a 512 start; larger extents
  scale with cube count, see the scenario above)

#### Scenario: The configured handler await is enforced

- **WHEN** a call does not complete within the route's configured api-http handler await
- **THEN** the route answers the documented HTTP 503 error body when the walk
  has published no partial answer (never a bare 200 with a partial answer),
  and the caller runs its scan fallback; when the walk has published a
  partial answer by the deadline (run 13, §12h.3), the route answers 200
  with that partial answer body instead, and stops the walk; the 503 is
  sent only after the route has actually waited the configured await — a call that
  ends sooner with no answer is not reported as a timeout

#### Scenario: A large starting radius never misses a target a smaller radius finds

- **WHEN** a query is issued with a starting radius at or above 512 (for
  example 512 or 1024) and a target lies within 64 blocks of the origin
- **THEN** the shell walk starts at 32 and ascends the ladder (32, 64, 128,
  256, 512, and the supplied radius when it is above 512), so the nearest hit
  inside the smaller shells is found in its own shell and is never reported as
  `nearest: null` because only the outer ring was scanned

### Requirement: World Query Never Loads a Chunk (Loaded Live, Unloaded From Saved Data, Never Generated)

The world query (both the fine read path and the background index build) MUST
NOT load, tick or generate a chunk. A loaded chunk is read live; an unloaded
chunk's saved data is read off the server thread; a never-generated chunk is
finished-and-empty (settled, reported as a count), never created.

- **Loaded chunks read live**: the call path reads a block through the
  already-loaded view (`hasChunk` then `getBlockState`); the build reads a chunk
  column through the chunk source's already-loaded view (`getChunkNow`). The
  server tick never waits for disk.
- **Unloaded chunks read off the server thread ("ghost load")**: for a chunk
  column the build finds not loaded, a background worker reads that chunk's
  saved NBT from the region storage (the 1.21.1 API: `ChunkStorage.read` →
  `IOWorker.loadAsync` → `RegionFileStorage.read`, design §9b), parses the
  section palettes and builds the coarse mask entry for that column, then
  discards it. Neither the chunk nor the
  region file is loaded on the server thread; the chunk is never loaded, ticked
  or generated. A chunk that has no saved data (never generated) has nothing in
  it to find: it is finished-and-empty for the query (it does not hold the cube
  pending), and the count of never-generated columns in each shell is reported
  so the caller can see how much of the shell was empty world; nothing is
  created for it.
- **Saved columns are answered on the worker**: the walk itself reads the
  saved data of an unloaded generated column (the same off-thread
  `ChunkStorage.read` path the ghost load uses, never on the server thread),
  runs the coarse check and the fine block check on the worker thread, and
  posts no fine-read task for those cells. It does not wait for tick-budgeted
  cube builds to answer from saved data. A saved data hit is marked
  `"source": "saved"`. A column with no saved data (never generated) counts as
  finished-empty.
- **Loaded chunks are read live, small read-capped fine tasks, nearest first** (run 12, §12g; supersedes run 11's one 1024-cell task per shell): a loaded
  chunk is read live on the server thread under the shared 2 ms per-tick
  budget. The shell's live candidate cells are sorted nearest-first (by the
  cell's minimum possible distance to the origin) and posted in small
  batches, not one 1024-cell task per shell. One fine task carries at most
  `FineTask.MAX_BATCH_POSITIONS = 4096` candidate positions (the read cap,
  `FineMatch.maxBatchPositions()`); the cell count per task follows from the
  position cap (at most 8 full 512-position fine cells; more when the cells
  are partial). After each answered batch the walk updates the best
  confirmed hit and the reach limit and posts no further batch once the best
  hit is closer than the minimum distance of every cell not yet read
  (strict reach; tie-break unchanged). The tick drains batches under the per-tick
  budget; when the budget runs out mid-batch, the remainder carries to the
  next tick and the batch is counted once in `fine_batch_carry` (a carry
  unit = one batch cut by the budget, not one cell).
- **Saved data may be stale**: an unloaded chunk's disk copy can be older than
  its last live state. A hit in a chunk that is not loaded is reported from the
  chunk's saved data without loading it, and the answer marks that hit as from
  saved data (it may be stale): the hit's `nearest` object carries
  `"source": "saved"`. A chunk that is loaded is read live and its hit carries
  no `source` field. Loading a chunk to confirm a hit is never done: loading is
  what lagged the server. The caller handles staleness when it arrives (a block
  that is gone means a normal re-search), not the query.
- **Bounded per tick**: the build runs at most ≤ 2 ms of server-thread work per
  tick, measured on every cube it builds; a cube needing more time is finished
  over later ticks (still pending until whole); the disk reads run on a worker
  thread, not on the server tick.
- **Cheap per block**: a section's palette is indexed once per palette entry,
  not once per block position, so no registry-key string is formatted per
  block.
- **Tick under budget**: a 512-block search neither loads a chunk nor pushes a
  server tick past its budget.

#### Scenario: A 512 search never loads a chunk and keeps the server tick under budget

- **WHEN** a 512-block radius search runs on a store whose extent reaches
  chunks that are not loaded, and the server ticks
- **THEN** no chunk is loaded, ticked or generated by the query or the build;
  each tick's world-query work stays within the per-tick budget; unloaded
  columns are read from their saved data off the server thread; a column with
  no saved data (never generated) is finished-and-empty (settled, not pending;
  nothing created) and counted in the shell's `never_generated` count; and a
  target in a chunk that is loaded is found as before

#### Scenario: An unloaded chunk's saved data is read off the server thread

- **WHEN** the build reaches a chunk column that is not loaded and that has
  saved data
- **THEN** a background worker reads the chunk NBT from region storage, parses
  its section palettes and builds the cube entry for that column, then discards
  the parsed data; the server thread never reads the region file; the chunk
  stays unloaded

#### Scenario: A hit in an unloaded chunk is reported from saved data and marked saved

- **WHEN** the targeted block is in a chunk that is not loaded, whose saved
  data holds that block, and the search answers
- **THEN** the chunk is not loaded to confirm the hit; the answer's `nearest`
  names the block and carries `"source": "saved"` (the hit may be stale); the
  same applies to a shell `nearest`

#### Scenario: Saved columns of a shell are answered on the worker in one pass

- **WHEN** an R=64 search round an origin with unloaded generated columns
  runs from an idle, cold index (no cube built yet)
- **THEN** the walk answers within `ROUTE_BOUND_MS` (400 ms) with a hit from
  saved data, marked `"source": "saved"`; no fine-read task is posted for
  the unloaded cells; no chunk is loaded; a never-generated column counts as
  finished-empty, not pending

#### Scenario: Small read-capped fine batches, nearest first, for loaded chunks (run 12)

- **WHEN** a shell has several live fine cells in loaded chunks
- **THEN** the walk posts the shell's candidate cells nearest-first in small
  batches, each fine task carrying at most `MAX_BATCH_POSITIONS = 4096`
  candidate positions (at most 8 full 512-position fine cells), not one
  1024-cell task per shell; the tick drains a batch until the per-tick budget
  is spent and a budget cut carries the remainder to the next tick from the
  position reached, counted once in `fine_batch_carry` per cut; after each
  answered batch the walk stops and answers once the best hit is closer than
  the minimum distance of every unread cell and posts no further batch

#### Scenario: A hit in a loaded chunk is read live and not marked saved

- **WHEN** the targeted block is in a chunk that is loaded and the search
  answers
- **THEN** the hit is confirmed by the live level read and its `nearest` object
  carries no `source` field

#### Scenario: A never-generated chunk is finished-and-empty, never created

- **WHEN** the build reaches a chunk column that is not loaded and has no
  saved data
- **THEN** the column counts as finished-and-empty for the cube (the cube
  settles: it is not pending for that column, and no query stays pending on it),
  the shell reports how many of its columns were never generated
  (`never_generated`), and no chunk, region or generation work is started for
  it

#### Scenario: The build stays within its per-tick budget and the index settles

- **WHEN** the build queue holds cubes to build and the server ticks
- **THEN** the work the tick hook does for the query index is bounded by the
  per-tick budget (≤ 2 ms per tick), a cube needing more time is continued on
  the following ticks (still pending until complete), and the query index
  settles (pending returns to 0) once the queued cubes are built; a
  drain/rebuild of many cubes (for example 1,010 cubes, measured 2.2 s) is
  run the same way: a bounded slice per tick, resuming on later ticks, never
  to completion inside one tick — a
  never-generated column does not hold a cube pending, so the index can settle
  over a partly-generated world

#### Scenario: Absent answers 200 with nearest none once the extent is complete

- **WHEN** a target is not present in the searched extent and every cube of
  that extent has settled (built, never-generated columns counted as empty)
- **THEN** the answer is 200 with `nearest: null` (none found), not a 503; a
  503 is returned only while a cube of the extent is still pending when the
  route's configured handler await expires

#### Scenario: The direct behaviour path is time-bounded

- **WHEN** `MineBehavior` or `WideSearchBehavior` calls the query directly
  (tick thread, not the HTTP route)
- **THEN** the call returns at once without waiting for the walk; the answer
  is read on a later tick, and while it is pending the behaviour uses its
  existing `BlockScanCursor` scan / cell scan; the tick thread is never held
  or waited on by a query (no 50 ms in-tick wait)

### Requirement: The World Query Store Has One Owner Thread

The live store state — the `built` and `queued` maps and the `Entry` fields
they hold (`dirty`, `rebuildPending`, `staleUnknown`, `targets`,
`builtTick`) — MUST be touched only on the server (tick) thread. A dirty or
unload event that arrives on any other thread — a block break fired on a
region-engine worker, a chunk load/unload event fired on a chunk-worker
thread, a level unload — MUST only enqueue a request into a thread-safe
queue, drained by the tick on the server thread before its drain/rebuild
and build slices. A store `get` (the `built` map is insertion-ordered, `accessOrder`
false, so a `get` is not a structural change and eviction is FIFO) MUST NOT
race any other thread's `publish()` iteration over `built`. The snapshot and clock reads are taken on the
calling (server) thread before the walk worker starts; the worker reads only
the values captured from them, and `dimension()` (its final field).

The tick's measured elapsed MUST start at `fineStart` (the whole tick body,
pinned to `tickUnguarded` from `WorldQueryService.java:1068`, `fineStart` at `:1075`);
the per-tick fine-read drain time (`fineNs`) MUST be added to `query_ms` on
every tick (not only when no store is registered), including ticks with no
built cubes, and the window identity
`drain + build + live + query + other` MUST equal elapsed with
`other = elapsed - fine - drain - build ≥ 0`. `query_ms` is the drained
fine-read work only.

#### Scenario: A dirty event from a foreign thread never races publish

- **WHEN** a block-break or chunk event arrives on a worker thread while
  any other thread is iterating `built` in `publish()` (e.g. the server
  thread's tick mid-publish)
- **THEN** the worker thread only enqueues a dirty request (no store state
  access), the tick drains it on the server thread before building and
  publishing, and no `ConcurrentModificationException` is thrown; cubes are
  built and walks answer

#### Scenario: The fine-read drain is counted in query_ms on a normal tick

- **WHEN** a tick with a registered store drains one or more queued
  fine-read tasks from the shared fine-read queue (`WorldQueryService.fineQueue.drain`
  at `:1076`, reached only after the `stores.isEmpty()` early return)
- **THEN** the tick's measured elapsed starts at `fineStart`, the fine-read
  drain's elapsed time (`fineNs`) is added to `query_ms` for that tick, the
  tick counts as active even if it built no cubes, and the window identity
  `drain + build + live + query + other` equals elapsed with
  `other = elapsed - fine - drain - build ≥ 0`

### Requirement: The Server Thread Never Waits on a Query

The server tick thread MUST NOT wait, poll or spin for a query's walk or
for a deferred fine read — not for the route's walk, not for a direct
behaviour call, and not to finish a build or a rebuild/drain. Measured on
run 6 (build `c9b5427`): the server thread still waited up to 400 ms per
route search.

- **The route walk is waited on by the HTTP handler thread**: the route's
  `server.execute` task only issues the query (one server-thread step; it
  starts the walk off the server thread and returns) and returns its result
  answerable later; the HTTP handler thread awaits the walk's future up to
  the route's handler await, which is the api-http single configured timeout
  value (the same value every bounded observation wait uses, not a
  per-route literal) — the await is HTTP-thread wall time, not server-thread
  time. The handler's answer comes from the walk's result future; the
  server thread is not joined by the handler's wait.
- **Fine reads hop to the server thread as small tasks and share one
  per-tick budget** (the one mechanism): a walk needing a live block-state
  read (`hasChunk` / `getBlockState`) posts a small server-thread task (the
  read and the resume of the worker with its answer) and yields. The tick
  hook drains those tasks in the tick under **one shared per-tick budget**
  (all queries together, ≤ 2 ms/tick), not per query and not unbounded. A
  fine read the budget did not reach stays queued for the next tick — the
  walk is still **in-progress** (waiting on its fine-read task), never a
  cut-off, never `none`. Server-level reads are only ever done by this
  server-thread task, never on the HTTP handler thread and never on the
  worker. What happens to an in-progress walk depends only on its caller:
  - the **route** awaits its walk future up to the route's handler await,
    which is the api-http single configured timeout value (no per-handler
    literal); if that expires while the walk is still waiting on a queued
    fine-read task (which includes a fine read the shared per-tick budget
    has not yet reached, and is the only in-progress state: there is no
    separate worker-reply state), the route answers the documented 503
    with `"reason": "in_progress"`. The queued task stays queued and is
    drained under the budget on a later tick; the walk is never ended by the
    budget, only by its own caller's timeout (a walk the timeout ended with
    no fine read pending — the worker still walking — is `"reason":
    "cut_off"`). An in-progress walk is never reported as `none`.
  - the **direct behaviour path** has no caller timeout: its walk stays
    in-progress for as long as its fine read is queued, and the behaviour
    keeps using its existing scan fallback the whole time (see the next
    bullet).
- **The direct behaviour path does not wait in the tick**: `MineBehavior` /
  `WideSearchBehavior` (on the server thread) issue the query and return
  without waiting; the answer is read on a later tick (pending → the
  existing scan fallback, never a 50 ms in-tick wait). No bound is waited
  on the server thread and the direct path has no timeout of its own: its
  walk's answer is consumed only after a later tick's fine-read drain has
  resumed the walk (the caller polls the walk's result on later ticks), and
  until then the caller uses its existing scan/cell fallback — a fine read
  the budget has not reached simply means the caller keeps falling back.
- **Absent and never-generated targets settle as `none`**: a shell whose
  candidate cubes are all built (the snapshot's `Mask` is answerable, not
  pending) and yield no hit answers `nearest: null` (none) — a finished
  extent with nothing in it is a final `none`, not a cut-off or pending.
  A cube whose columns are finished-and-empty (`CoarseCube.noneLoaded()`
  with `neverGeneratedCount() > 0`, marked by `markNeverGenerated` when a
  column read finds no saved data) does not hold the shell pending, is
  counted per shell as `never_generated`, and contributes no hit. There is
  no separate index answering "no candidate cube": the answer comes from the
  walk over the published mask snapshot (built cubes' coarse occupancy) and
  the per-cube never-generated flags it carries. A **partial** answer
  (`"partial": true`, run 13 §12h.3; lead condition 2026-12-29 10:23Z) is
  never read as `none`: a bot caller (`MineBehavior`, `WideSearchBehavior`
  and the other direct callers) treats `partial` + `nearest: null` as "not
  found yet" — it keeps its scan fallback, does not record the extent as
  proved empty (`queryCompleteRadius` / `queryTried`), and never settles
  the search on it; only a complete answer (not partial) with every shell
  built, loaded and hitless settles as `none`.
- **Build and drain/rebuild paths are budgeted and resumable**: the
  drain/rebuild path (`WorldQueryStore.requeueUnknownCubes`, called from
  `WorldQueryService.tickUnguarded` before the build slice; measured 1010
  landed cubes → 2.2 s in one tick) runs in bounded slices under the tick's
  per-tick budget instead of to completion inside one tick; the slice cursor
  (the landed-column index and cube index reached) is held by the tick's
  drain state (the store/tick-unguarded side, not per call), the drain
  resumes from it on the next tick, and a slice that stops between cubes
  leaves later cubes' `staleUnknown` unset and unqueued until the resume —
  the write path for a landed column is idempotent (`staleUnknown` is
  already true) so a resumed slice never double-queues; the build path keeps
  its per-store per-tick budget.
- **The worker never reads or mutates the live store**: the walk reads the
  coarse masks from a **published, immutable coarse-mask snapshot**; it
  never calls the live `WorldQueryStore.cube(...)` / `pending(...)` and
  mutates nothing. Queueing an unbuilt, dirty or stale cube and the
  `pending` answer are handed back to the server thread as requests applied
  there; a cube past `REVERIFY_TICKS` still answers from the snapshot and is
  re-queued on the server thread (stale-while-revalidate).
- **Answer and cut-off semantics are unchanged, and the two 503s are
  distinguishable**: the route's 503 body names `"reason": "cut_off"` when
  the route's handler await expired while the worker was still walking with
  no fine read pending, and `"reason": "in_progress"` when it expired while
  the walk was still waiting on a queued fine-read task (one the per-tick
  budget has not drained yet); never a `nearest: null`; a cut-off is never
  "none".
- **The tick accounting shows the split**: `query_ms` is only the
  server-thread time actually spent on query work (the fine-read tasks);
  the walk's own wall time is reported separately (`walk_ms`, worker-side,
  outside the identity); `drain + build + live + query + other` equals the
  sum of the active events' elapsed on the sums across the window, not a
  single line's `max_ms`.
- **Each call runs its own walk (no serialization is added)**: a worker pool
  runs a walk per caller; no walk is started for a shell whose cubes are
  still pending.

#### Scenario: The server thread does not block on a query

- **WHEN** the route handler issues a query through its server-thread
  task, and a walk that is slow (or a long fine-read queue) is running
- **THEN** the server-thread task returns control immediately after issuing
  the query; the handler thread awaits the walk's result up to the route's
  configured handler await (the api-http single timeout value); the server
  thread is never joined, waited or spun on by the walk or the handler; the
  tick's `query_ms` is at most the fine-read work the tick did (≤ the
  per-tick budget), not the walk time

#### Scenario: During N concurrent searches, per-tick server-thread query time stays inside the budget

- **WHEN** N concurrent route searches each have a fine read queued at the same time
- **THEN** in every tick the server thread spends at most the shared
  per-tick query budget (≤ 2 ms) across all of them on fine-read tasks; a
  fine read the tick did not reach stays queued for the next tick and its
  walk stays in-progress (never ended by the budget; a walk's caller decides
  what an in-progress walk answers: the route's documented 503
  `"reason": "in_progress"` when its handler await expires, the direct
  path's scan fallback)

#### Scenario: The direct behaviour path returns without waiting

- **WHEN** `MineBehavior` or `WideSearchBehavior` issues a query on the
  server tick thread
- **THEN** the call returns at once without waiting for the walk or a fine
  read; the answer is read on a later tick, and while it is pending the
  caller uses the existing scan fallback; no 50 ms in-tick wait occurs

#### Scenario: Absent and never-generated targets settle as none

- **WHEN** every cube of a shell's extent has settled (built, with
  never-generated columns counted as empty) and yields no hit, or a cube's
  columns are finished-and-empty and marked never-generated
- **THEN** the answer is `nearest: null` (none), never a cut-off, pending or
  an unloaded column; the shell's `never_generated` count carries the
  never-generated columns and holds nothing pending

#### Scenario: A partial answer with null nearest is "not found yet" for a bot caller (run 13)

- **GIVEN** a direct-path caller (`MineBehavior` or `WideSearchBehavior`)
  reads a partial answer body (`"partial": true`, some shells walked, the
  rest `"pending": true`) whose `nearest` is `null` for the target
- **WHEN** the caller decides what the answer means (its complete/decide
  step)
- **THEN** it treats the result as "not found yet", not "none in range":
  it does not mark the extent complete or proved empty, it keeps its scan
  fallback, and it never records the target as settled absent; a complete
  (non-partial) answer with every shell built, loaded and hitless is still
  the only `none`

### Requirement: Errored Column Reads Are Retried Bounded, Then Settle Unreadable

The world_query index SHALL not stall on a saved-data read that errors. A
column whose read fails SHALL stay PENDING (unknown, never created) and SHALL
record its exception class and message once per distinct cause, counted in
the 5 s tick accounting line. The tick's column-retry sweep SHALL re-issue
the read after `COLUMN_RETRY_TICKS = 100` ticks on the tick clock, at most
`MAX_COLUMN_READ_ATTEMPTS = 3` reads per column, with or without a walk
alive (an errored column is not left PENDING until a query rebuilds its
cube); a read that then succeeds SHALL settle the column and the holding
cube SHALL rebuild (unknown-landed). After the last attempt fails the
column SHALL be marked UNREADABLE — not PENDING — so it is never re-requested,
the holding cube is re-queued once, rebuilds and is no longer pending, and
the shell answer carries the unreadable column count. The 5 s line SHALL carry
`cubes_requeued` (every `queue()` that enqueues an already-built cube, by
the path that made it: `dirty`, `walk-requested`, `unknown-landed`,
`re-verify`), `cubes_first_built`, `priority_builds`, `column_read_errors`
(by cause) and `unreadable`. While a query is pending, the cubes its walk
asks for SHALL be built from a priority queue before background cubes.

#### Scenario: An errored column read is retried and the cube settles

- **WHEN** a cube's build requests the saved-data read of an unloaded column,
  the read errors, and `COLUMN_RETRY_TICKS = 100` ticks pass on the tick
  clock with no query and no walk alive
- **THEN** the first read leaves the column PENDING and not in flight, the
  error class and message are logged once per distinct cause and counted; the
  tick's retry sweep re-issues the read with no walk or rebuild needed; a
  succeeding read settles the column (ABSENT for no saved data, READY for
  parsed data), the holding cube is re-queued (unknown-landed) and rebuilds
  to a non-pending state

#### Scenario: A column that exhausts the retry cap settles as unreadable

- **WHEN** a column's saved-data read errors on every attempt, with queries
  stopped and no walk alive
- **THEN** the tick's retry sweep reads the column at most
  `MAX_COLUMN_READ_ATTEMPTS = 3` times, at a spacing of at least
  `COLUMN_RETRY_TICKS = 100` ticks; after the cap the column is marked
  UNREADABLE (never PENDING, never re-requested), the holding cube is
  re-queued once, rebuilds, is no longer pending, and `pending` reaches 0; a
  shell answer carries the `unreadable` column count alongside
  `never_generated`

#### Scenario: A pending query's shell builds ahead of the background queue

- **WHEN** a query is pending for an R64 shell while the background queue
  holds a large number of cubes
- **THEN** the cubes that shell asks for are built from the priority queue
  before background cubes, `priority_builds` counts them, and the R64 shell
  answers within a few seconds

### Requirement: A Walk Does Not Re-Queue Built Cubes, Drains at the Budget, and Ends With Its Caller

The world_query store SHALL NOT rebuild a cube that a live walk already
caused to be built: `applyQueueRequests` SHALL skip a key whose `built`
entry is healthy (not dirty, no rebuild pending, no unknown columns) and
covers the requested targets — fresh or past `REVERIFY_TICKS` alike, since
a stale mask is still served (stale-while-revalidate) — and SHALL return
the skipped keys so `applyRequests` drops them from the walk's request map
— the walk's request map SHALL hold only keys the walk still needs work
for (absent, dirty, unknown, not covering the targets) and the per-tick
hand-back only those. The store's own stale read (`cube()` past
`REVERIFY_TICKS`) still re-queues the cube for `re-verify` in the
background; a walk hand-back never counts it. A shell's live candidate cells' fine reads SHALL be posted
nearest-first in small batches to the server thread, each fine task capped
at `MAX_BATCH_POSITIONS = 4096` candidate positions (run 12, §12g; the cell
count per task follows from the position cap) and the tick SHALL drain as many
reads as fit in the per-tick budget (`FINE_READ_MS_PER_TICK = 2` ms) — reads per
tick are bounded by the budget, never by a count of 1 — resuming a batch
that hits the budget from the position reached, counted once in
`fine_batch_carry` per cut. The walk SHALL stop posting batches for a
target once its best confirmed hit is closer than the minimum distance of
every unread cell. A walk started off the server thread
SHALL carry its caller's bound (the route's `ROUTE_BOUND_MS = 400`, the
value the api-http handler awaits as `WORLD_QUERY_CAP_MS`; the direct
path's `DIRECT_BOUND_MS = 50`) and SHALL end (answer or cut-off) when the
bound passes; an expired walk SHALL be removed from the active-walk set on
the next tick and apply no further requests. After queries stop, no walk
stays alive, the errored-column retry sweep settles any errored column,
and `pending` SHALL fall to 0 with no block changes.

#### Scenario: A built cube is not re-queued by a walk that keeps running

- **WHEN** a walk requested a cube, the cube is built (healthy and
  covering the targets — fresh, or already past `REVERIFY_TICKS` when the
  walk waited long enough on fine reads or a later shell), and the walk's
  next tick hand-back runs while the walk is still alive
- **THEN** `applyQueueRequests` skips the key, `cubes_requeued` does not
  count it, the cube is built once, and `pending` falls monotonically to 0
  after queries stop with no block changes

#### Scenario: A cell's fine reads drain at the 2 ms budget, not one per tick

- **WHEN** a candidate 8³ cell has 512 candidate positions and the shell's
  batch (a small read-capped task, at most `MAX_BATCH_POSITIONS = 4096`
  positions) carries it
- **THEN** the tick's drain runs the batch's reads until the 2 ms budget is
  spent (all 512 in one tick when they fit) and returns the answers in one
  reply to the worker; reads per tick are bounded by
  `FINE_READ_MS_PER_TICK` alone, never by a count of 1; a batch that hits
  the budget resumes next tick from the position reached and counts once in
  `fine_batch_carry`

#### Scenario: A common block near spawn answers 200 with a hit inside the handler await

- **WHEN** a query for a common block (stone or dirt) near spawn runs on a
  loaded area with a large background queue pending
- **THEN** the route answers 200 with `nearest` non-null inside the
  configured api-http handler await (`WORLD_QUERY_CAP_MS`): the shell's
  cubes build first and the cell's fine reads drain at the budget

#### Scenario: A walk ends after queries stop

- **WHEN** a route query's handler await expires, or a direct query's
  bound passes, and no further queries are issued
- **THEN** the walk carries its caller's bound (`ROUTE_BOUND_MS` /
  `DIRECT_BOUND_MS`, not 0), ends (cut-off or answer) when the bound
  passes, is removed from the active-walk set on the next tick, and applies
  no further requests; no walk stays alive or re-adds cubes after queries
  stop, the retry sweep settles any errored column, and `pending` reaches 0

### Requirement: World Query Route Inputs Are Robust

The route MUST honour the request's `dimension` field and answer every
request with a status:

- the `dimension` field (default `minecraft:overworld`) selects the
  dimension whose store is queried; a request naming `minecraft:the_nether`
  answers from that dimension's store, not the overworld's;
- an unexpected exception while serving the request returns an error status
  (500) with a JSON error body, never a dropped connection or a hang;
- `GET /api/world_query/index` is safe to call while the server thread is
  building cubes: it reads a published snapshot of the store counters
  (cubes, pending, bytes) and never iterates the live store's maps, so it
  cannot raise `ConcurrentModificationException` and never reports a partial
  or torn state.

#### Scenario: A dimension-named request is answered from that dimension

- **WHEN** `POST /api/world_query` names `"dimension": "minecraft:the_nether"`
- **THEN** the request is parsed (the dimension field is read as a string,
  not the body object), the answer is built from the nether's store, and a
  response status (200 or an error status) is returned; the client never
  hangs

#### Scenario: An unexpected exception returns an error status

- **WHEN** the handler fails unexpectedly while serving a query
- **THEN** the response is an error status with a JSON error body; the
  connection is closed normally and no request is left unanswered

#### Scenario: The index route is safe during a build

- **WHEN** `GET /api/world_query/index` is called while the tick thread is
  mutating the store (building cubes, marking dirty)
- **THEN** the route answers 200 from a consistent snapshot of
  cubes/pending/bytes and never raises a concurrent-modification error

### Requirement: A Pending Ring Is Waited For Inside the Walk Bound (run 9)

A walk that finds a ring pending SHALL NOT answer that ring `pending` and
move on while its bound still has time. The walk worker SHALL wait for the
store to settle the ring — off the server thread, re-reading the store's
current state (not the snapshot frozen at walk start) — and SHALL ask the
store's priority queue for the pending ring's cubes so the tick builds
them first. The wait SHALL be a bounded wait on the store's named change
signal: `WorldQueryStore` carries a NEW `changeLock` and
`Condition changeCondition`; `WorldQueryStore.publish()` takes
`changeLock`, increments `changeGen`, swaps `maskSnapshot`/`snapshot`, and
signals `changeCondition` whenever the published state changes, and the
worker calls `WorldQueryStore.waitForChange(sinceGen, posted)` where
`posted` maps each key the walk posted for the pending ring to the
`maskGenOf(k)` it read just before posting it — returns at once if
`changeGen != sinceGen` or any posted key's `maskGen` differs from its
`posted` value, otherwise awaits the signal for at most the slice
(min(remaining bound, 25 ms)) — then takes a fresh `MaskSnapshot` from
`WorldQueryStore.maskSnapshot()` and re-checks the ring against it. The
store SHALL also keep a per-key `maskGen` counter, bumped in `publish()`
for the keys whose pending bit or answerability changed since the last
publish and every key first published while pending (starts at `1L`), published as an immutable `long[] maskGenBySlot` read through
`long maskGenOf(Key)` (and `Map<Key,Long> generationsOf(Iterable<Key>)`);
the walk records each posted key's generation in its own `Requests`
entry before posting its request and treats a key as still outstanding
only while that generation is unchanged — a wait SHALL return as soon as a
posted key's generation moves, so a ring that settles wakes the walk
without waiting out the slice; after each `waitForChange` return the WALK
(not the tick) removes from its `posted` set every key whose `maskGenOf`
moved since `gen0` and keeps the rest in `Requests.queue`. The ring SHALL be answered
`pending` (with `built: false`) only
when the walk's bound ends while the ring is still pending, or the caller
cancelled the walk. A ring that settles inside the bound SHALL run its
fine cells at the shared per-tick budget, so a common block (stone or
dirt) that is in the world only as saved data — in a chunk that is
generated on disk and NOT loaded — answers with a non-null `nearest` at
R=64 within the configured api-http handler await (`WORLD_QUERY_CAP_MS`)
once the ring is built; the answer's `built` is true, `pending` is false,
and no chunk is loaded by the query.

#### Scenario: A saved-only column answers a common-block query at R=64

- **WHEN** a query for a common block (stone or dirt) asks R=64 around an
  origin whose chunk columns are unloaded (not loaded, never read live)
  and the area's saved data exists on disk with the block in it, and no
  chunk registration happens (the query never loads a chunk)
- **THEN** the walk waits (off the server thread, inside `ROUTE_BOUND_MS`)
  for the ring to build from saved data, the ring's fine cells are read at
  the shared budget, and the answer is 200 with `nearest` non-null within
  `WORLD_QUERY_CAP_MS` (or, for a cold store, within a few seconds of the
  first ask and within `WORLD_QUERY_CAP_MS` on the next); `built` is true
  and `pending` is false for the shell that holds the block

#### Scenario: A pending ring answers pending only after the bound

- **WHEN** the store cannot settle a ring inside the walk's bound (cubes
  queued behind a large backlog, or an unreadable column still settling)
- **THEN** the walk keeps waiting until the bound passes, and only then
  answers that ring `pending` with `built: false`; the walk ends at the
  bound and applies no further requests, and the active-walk set is empty
  on the next tick

### Requirement: One Shared Per-Tick Budget (run 9)

The world_query tick SHALL spend ONE shared budget per tick across its
work phases: `TICK_BUDGET_MS = 2.0` ms (the single configured value) for
the fine-read drain, the per-store column slices (landed-column drain then
settled-column drain) and the cube build slice together, in that order —
the order `tickUnguarded` runs them. `drainStoreEvents()` runs first in
the tick body — inside the same 2 ms budget (run 13, §12h.2: every
server-thread item of the tick body runs under the one budget or is
bounded/spread across ticks; `other_ms` is near zero). The walk hand-back
loop (and the per-tick bookkeeping beside it: the errored-column retry
sweep, the per-store dimension lookup, the after-build snapshot publish)
runs after the budgeted phases and is bounded to two ticks: the walk
hand-back and the snapshot publish are time-boxed slices inside the same
2 ms budget and a slice that runs out carries its remaining items to the
next tick (a walk's `Requests` and a store's dirty publish flag are
durable, so a carried item is applied on the next tick and nothing is
lost); the retry-sweep scan advances a bounded number of columns per
tick; the hand-back does not wait on the server thread (the walk, not
the hand-back, waits for the settle and drops its own `posted` keys
whose `maskGen` moved, 12e.1). No phase SHALL carry its own separate budget. Each
phase SHALL receive what the previous phases left of the shared budget —
except the build slice, which when cubes are queued receives its reserved
0.75 ms slice as stated below — and a phase that starts with no budget
left SHALL NOT run. When cubes are queued
to build (a store with a non-empty queue or a build in progress), the fine
drain SHALL be limited to `TICK_BUDGET_MS − BUILD_RESERVE_MS` (run 12, §12g.3:
`BUILD_RESERVE_MS = 0.75` ms) so the build slice is always given its
reserved slice of the shared budget — the build slice stops at the end of
its slice and the unused part of the slice returns to the fine drain for the
rest of the tick; when no cube is queued the drain keeps the whole budget.
`query_ms` remains the drained fine-read work only, inside the per-tick
identity; `walk_ms` remains the worker's walk wall time, outside it. The
5 s accounting line's `avg_ms` per
active tick (the whole tick body, including `other_ms`) SHALL NOT exceed
the one configured budget — `avg_ms <= 2.0` ms per active tick when the
phases are doing work (run 13, §12h.2; the earlier `<= ~3 ms` allowance is
withdrawn) — and `other_ms` (the part of the tick body not in the work
phases and the live reads) SHALL be near zero (see "The Tick Body Spends
Its Whole Budget Under One 2 ms Cap (run 13)").

#### Scenario: Phases share one 2 ms budget in a tick

- **WHEN** a tick has fine reads to drain, landed columns to re-queue from
  and cubes to build all at once
- **THEN** the fine drain, the landed and settled drain slices and the
  build slice each get only what is left of the 2 ms shared budget (the
  walk hand-back runs after them as a time-boxed slice inside the same
  budget; its remainder carries to the next tick — run 13, §12h.2); the measured tick body is
  bounded by that budget, not by the sum of per-phase budgets; with the
  phases cheap the build runs in the same tick after them, and with the fine
  drain consuming the budget it is limited to `TICK_BUDGET_MS −
  BUILD_RESERVE_MS` so the build still gets its reserved 0.75 ms slice in
  the same tick, the unused slice returning to the drain (run 12, §12g.3)

### Requirement: A Walk Does Not Re-Request a Queued or Built-Unknown Cube (run 9)

A walk hand-back SHALL NOT re-request a key that is already in the store's
`queued` map with targets covering the request (it is already being built),
nor a built cube whose unknown columns have a saved-data read in flight or
a retry due. `applyQueueRequests` SHALL skip those keys and return them,
and the caller SHALL drop them from the walk's request map; `cubes_requeued`
SHALL NOT count them as `walk-requested`. Under load, while walks run on
a large pending area, `cubes_requeued.walk-requested` SHALL count only keys
that genuinely need the walk's re-request (not built and not queued,
dirty, not covering the targets).

#### Scenario: A walk's repeated hand-backs do not re-queue a queued cube

- **WHEN** a walk requests a cube that is not built yet, the cube is queued
  and the walk's next tick hand-back runs before the cube is built
- **THEN** `applyQueueRequests` skips the key, the walk's request map drops
  it, `cubes_requeued` does not count it, the cube is built once, and
  `pending` falls to 0 after queries stop

#### Scenario: A walk does not re-request a cube whose unknown column is being read

- **WHEN** a built cube has an unknown column whose saved-data read is in
  flight (or whose retry is due in the retry sweep) and a walk re-requests
  it on its next tick hand-back
- **THEN** the key is skipped and dropped from the walk's map, the cube is
  rebuilt only when the column lands (unknown-landed), and the walk does
  not drive its rebuild

### Requirement: A Column at the Read Cap With No Read In Flight Settles Unreadable (run 9)

A column that reached `MAX_COLUMN_READ_ATTEMPTS`, has no read in flight
and is still PENDING SHALL settle UNREADABLE on the tick's retry sweep
(not skipped as "settled by land()"): it is marked UNREADABLE, counted in
`unreadable`, never re-requested, and its holding cube is re-queued once
(unknown-landed) and rebuilds to a finished state. `pending_unknown` SHALL
reach 0 at idle once every column has landed or settled, and no cube SHALL
stay pending with no read in flight and no retry due.

#### Scenario: A column left PENDING at the read cap settles on the next sweep

- **WHEN** a column has `attempts >= MAX_COLUMN_READ_ATTEMPTS`, no read in
  flight, and its state is still PENDING
- **THEN** the next tick's retry sweep marks it UNREADABLE, its key is
  queued in `settled`, its holding cube is re-queued once and rebuilds
  with the column settled (unreadable, not unknown), and `pending_unknown`
  falls to 0 at idle

### Requirement: Route Walks Are Accounted Like Direct Walks (run 9)

The route's off-thread walk SHALL record its accounting like the direct
path's, through the same `recordSearchAccounting(elapsedNs, walkNs, …)`:
the worker's walk wall time (`walk_ms`) appears in the 5 s line when the
route serves a query, and the fine reads that walk's cells drain are the
tick's own drained fine-read work (`query_ms`, `fineNs`), counted inside
the per-tick identity. A route walk SHALL NOT add server-thread time of
its own to `query_ms` (its call passes `elapsedNs = 0`, as the direct
path does at :1601); `walk_ms` stays outside the per-tick identity, as
its definition already says. So a run's searches are visible in the
accounting and not reported as `query_ms=0, walk_ms=0`.

#### Scenario: A route query shows its walk in the accounting line

- **WHEN** the route issues a walk through the off-thread path, the tick
  drains at least one of its fine reads, and the 5 s accounting window
  flushes
- **THEN** `query_ms` (the drained fine reads) and `walk_ms` (the worker's
  walk wall time) are non-zero for that window, `query_ms` is inside the
  tick identity `drain + build + live + query + other = elapsed`, and
  `walk_ms` is reported beside it, not inside it

### Requirement: The Fine Scan Is Nearest-First With Early Exit (run 12)

For each open target in a shell, the walk SHALL visit the shell's candidate
cells nearest-first (by the cell's minimum possible squared distance to the
origin) in SMALL batches, and SHALL stop and answer as soon as a confirmed
hit is closer than the minimum distance of every candidate cell not yet read:
the walk SHALL NOT post a further batch for that target once no remaining
cell can reach the best confirmed hit (the existing strict-reach rule — equal
distance still reads, so the tie-break by lower x, then lower z, then lower y
is exact). A common block near spawn (an all-hit shell) MUST be answered from
the first batch or two; a rare target whose inner cells read empty SHALL
still be found in an outer cell and end the scan once no unread cell can
reach it.

#### Scenario: A common block near spawn answers from the first batch or two

- **GIVEN** an all-hit shell around the origin for a common target (stone or
  dirt) and a route walk over a loaded area
- **WHEN** the walk sends the shell's candidate cells nearest-first in small
  batches
- **THEN** after the first (or second) answered batch the best confirmed hit
  is closer than the minimum distance of every unread cell, the walk answers
  with a non-null `nearest`, and it posts no further batch for that target
  (the count of fine tasks posted before the answer is small)

#### Scenario: A rare target found in an outer cell ends the scan

- **GIVEN** a target whose inner cells read empty and whose only hit is in an
  outer cell of the shell
- **WHEN** the walk has read the inner cells (no hit), then reads the outer
  cell
- **THEN** the nearest hit in the outer cell is recorded, no unread cell can
  reach it, the walk stops reading and answers with that hit, and the per-task
  read cap was never exceeded

### Requirement: A Fine Task Is Capped by Reads, Not Cells (run 12)

One fine task SHALL carry at most `MAX_BATCH_POSITIONS = 4096` candidate
positions (the read cap; cells per task follow from it — an 8³ fine cell has
up to 512 in-ring positions, so at most 8 full cells), so any one task
completes in about one 2 ms tick's drain slice (or two with the build slice
reserved) and a budget cut resumes it at its cursor on the next tick. The
read cap is a single constant; the position count of a posted task
(`xs.length`, the actual positions carried — not `cells × 512`) SHALL NOT
exceed it, so a task may carry more cells when the cells are partial (fewer
than 512 positions each) and at most 8 full ones.

#### Scenario: A task never carries more than the read cap

- **WHEN** a route walk scans a shell with many live candidate cells
- **THEN** every fine task it posts carries at most `MAX_BATCH_POSITIONS =
  4096` positions, the cell count per task follows from the position cap (at
  most 8 full 512-position cells), and a task that hits the tick budget is
  carried and resumed from its cursor

### Requirement: The Build Slice Is Reserved Inside the One 2 ms Tick Budget (run 12)

The tick SHALL keep ONE shared per-tick budget `TICK_BUDGET_MS = 2.0` (run 9
§12e.2) and, when cubes are queued to build (a store with a non-empty queue
or a build in progress), SHALL limit the fine drain so the build gets a
reserved slice of that budget (`BUILD_RESERVE_MS = 0.75` ms): the drain is
given at most `2.0 − 0.75 = 1.25` ms, the build runs next in the same
budget, and the unused part of the slice returns to the fine drain for the
rest of the tick. When no cube is queued the drain keeps the whole 2 ms. No
phase has a budget of its own: the total stays one 2 ms per tick
(`drain + build + live + query + other == elapsed`). A window with queued fine
work (fine carry > 0) MUST still build cubes: `cubes_built > 0` and
`build_ms > 0` whenever cubes are queued.

#### Scenario: A window with fine carry still builds cubes

- **WHEN** concurrent route walks keep the fine queue carrying (fine carry >
  0) while cubes are queued to build
- **THEN** the tick still spends its reserved slice in `tickBuildNanos`,
  `cubes_built > 0` and `build_ms > 0` in that window, the total per-tick
  budget is one 2 ms, and the unused slice returns to the fine drain

### Requirement: A Starvation Warning Is Logged Once Per Window (run 12)

When a 5 s accounting window flushes with `build_ms == 0.0`, cubes still
queued (`pending > 0`) and `fine_batch_carry > 0`, the service SHALL log one
warning line for that window naming the window's numbers; a healthy window
logs no warning, and the warning is never logged more than once per window.

#### Scenario: The run-11 failure shape logs one warning per window

- **WHEN** a tick window has queued cubes, fine carry > 0, and no build ran
- **THEN** one warning line is logged for that window with the numbers, and
  no second warning is logged for the same window

### Requirement: The First Cube Build Is Warmed Up Off Every Query's Clock (run 12)

At server start the service SHALL run one throwaway cube build (a scratch
store/cube whose result is discarded and never served by the route) so the
first real build does not pay the cold-JIT stall (~430 ms measured in run 11).
The warm-up runs once per server start, is not on any query's clock (it
contributes to no query's `walk_ms` or `query_ms`), and is logged once as
`warmup_ms`.

#### Scenario: The first real query does not pay the cold-JIT build stall

- **WHEN** the server has just started and the first route query arrives
- **THEN** the throwaway warm-up build has already run, the first query's
  shell build runs in the normal tick budget (not 430 ms), and the warm-up
  appears in no walk's or query's timing

### Requirement: The Shell Walk Stops at the Innermost Hit Shell (run 13)

The walk SHALL stop walking shells as soon as the innermost shell that holds
a hit has produced it: when every target has a confirmed hit in the shells
walked so far, the walk SHALL end at the end of that shell and SHALL NOT
walk, read, queue or report any later shell. A shell after a hit SHALL NOT be
reported as pending (so the answer is never `pending: true` because of a
later shell, and the shells list ends at the hit shell), a target's `nearest`
SHALL NOT be `null` for a target whose hit is in the hit shell, and the walk
SHALL NOT answer `pending` or `null` when a built inner shell already holds
a hit. A target still open after the innermost shells are walked (a hit in a
later shell) is found in that shell as before, and a ring the walk waited on
inside its bound is answered from the first shell that holds the hit once it
settles.

#### Scenario: An off-spawn query answers from the innermost shell that holds the hit

- **GIVEN** the off-spawn location (-48, -300) (a cold column whose saved
  data the run-12 live server read, the ground truth: a common block hit
  25.5 blocks from the origin, within shell 64) and an R64 query whose
  shells are not all built when the walk starts
- **WHEN** the shell-64 ring settles (the walk waits on it inside its bound)
- **THEN** the walk answers from the innermost built shell with that
  25.5-block hit (`nearest` non-null, distance 25.5), no later shell (128,
  256) is walked or reported pending, `pending: true` is false and the
  `cutOff` is false; the run-12 answer (shells 64/128/256 pending,
  `nearest: null`, `still_pending: true`) is red

#### Scenario: A near hit answers before the walk's bound

- **WHEN** a route query runs over built cubes with an all-hit shell whose
  hit is a few blocks from the origin
- **THEN** the walk ends at the end of that shell, the answer is 200 with a
  non-null `nearest`, the server time is clearly under the 400 ms bound (the
  walk does not pay for the later shells' cubes), and no shell after the hit
  shell appears in the answer

### Requirement: The Tick Body Spends Its Whole Budget Under One 2 ms Cap (run 13)

Every server-thread item of the world_query tick body SHALL run under the ONE
shared 2 ms budget (`TICK_BUDGET_MS = 2.0`) or be bounded/spread across
ticks, so `other_ms` (the tick body not attributable to the work phases and
the live reads) is near zero: the per-tick `drainStoreEvents()`, the
errored-column retry sweep (`GhostSource.ColumnStore.tickRetry` — a bounded
number of columns examined per tick, the rest on the next tick, so an
all-errored column map is never walked in one tick), the per-store dimension
lookup (`hasLevel`) only for stores with queued work, the walk hand-back loop
(`applyQueueRequests`) and the snapshot `publish()` (including the publish
the build does, and an explicit/pending publish after the budgeted phases,
one time-boxed publish slice with a dirty flag so a deferred publish is never
lost) SHALL be time-boxed slices inside the same budget or carry over to the
next tick. The 5 s accounting line's `avg_ms` per active tick SHALL be `<=
2.0` ms (the configured budget itself, not a multiple of it), and `other_ms`
SHALL be small (near zero; the only remaining other-cost is the fixed
per-tick bookkeeping that cannot be bounded away). No timeout is widened
(`ROUTE_BOUND_MS` / `WORLD_QUERY_CAP_MS` 400 ms and the 50 ms grace stay).

#### Scenario: Every work item of the tick is inside the budget

- **WHEN** a tick has fine work, landed columns, queued cubes and a live
  walk with queued requests, and the retry sweep has columns to examine
- **THEN** the tick body's elapsed time is the 2 ms budget plus the fixed
  per-tick bookkeeping only; `other_ms` is near zero; `avg_ms` over the
  window is `<= 2.0`; the walk hand-back and the publish are applied within
  their slice or carried to the next tick; the retry sweep examines at most
  its bounded batch of columns per tick and the remaining columns are
  examined on later ticks (nothing errored is skipped forever)

#### Scenario: A deferred publish is not lost

- **WHEN** the after-build publish runs out of its slice with cubes built
  since the last publish
- **THEN** the store's snapshot is republished on the next tick within the
  same budget before any query reads the store, and no query observes a
  built cube as `pending`

### Requirement: A Saved Column Answers Every Target, and an Incomplete Answer Says So (run 13c)

Lead decisions 2026-12-29 12:33Z (run-13c trace, `docs/world-query-run13c-trace-3a80dc9.md`).

- **Saved columns are target-agnostic**: the column store SHALL keep every
  non-air palette block of a saved section when it parses the column, never
  only the target ids of the query that first requested the column. A
  column that settled READY for one query's targets SHALL still answer a
  later query for other targets (the stored label is compared to the later
  query's target names), so an off-spawn column first read for one target
  set never hides the blocks of another target set. The parse never
  re-reads the region file for a new target set.
- **One completeness rule for every 200**: an answer is complete only when
  every target has a confirmed hit, or every shell of the ladder to the
  radius is built and not pending. Any other answer — the walk's own
  bounded Outcome (bound reached, pending shell, or cut off) as well as the
  handler-deadline snapshot — SHALL carry `"partial": true` and list every
  shell it did not finish as pending (`built: false`, `nearest: null`),
  with the target's `"built": false`. A cut-off shell recorded with
  `built: false` SHALL serialize `"built": false`, never `true`.
- **503 only when nothing is answerable**: the walk SHALL publish its best
  answer after every completed shell, including the all-hit shell that
  ends it, and the handler-deadline snapshot SHALL return whatever hits and
  built shell records exist (marked partial only when incomplete). A walk
  that found hits therefore never ends as 503.

#### Scenario: A saved column parsed for one target set still answers other targets

- **GIVEN** an unloaded chunk column whose saved section palette holds dirt,
  grass and deepslate, first read for a query whose only target is stone
  (the column settles READY with no stone)
- **WHEN** a later query asks for stone, dirt, deepslate and grass at the
  same column
- **THEN** the later query finds the dirt, deepslate and grass in the READY
  column (the saved data answers every target), and the region file is not
  read again

#### Scenario: A walk's own bounded answer with an unbuilt shell is marked partial

- **GIVEN** a walk that ends at its own 400 ms bound (or is cut off) with a
  shell to the radius not built (`pending`) and no hit for the target
- **WHEN** the answer is serialized
- **THEN** the body has `"partial": true`, the target has `"built": false`
  and `nearest: null`, and every unfinished shell of the ladder is listed
  `"built": false, "pending": true`; a complete answer (every target hit,
  or every shell to the radius built) has no `"partial"` marker

#### Scenario: An all-hit walk never ends as 503

- **GIVEN** a route walk whose shells up to the hit shell are built and the
  hit shell holds a confirmed hit for every target, and whose handler
  deadline passes before the walk's Outcome is read
- **WHEN** the handler deadline passes
- **THEN** the handler answers 200 with the walk's published answer (the
  hit, the built shells before it), never 503; 503 is returned only when no
  shell is built and no hit is confirmed

### Requirement: A Small Radius Walks the Ladder From the Innermost Shell (run 13d)

Lead send-back 2026-12-31 04:26Z (run-13c measurement, finding A).

- **Every radius below the top of the ladder starts at the innermost shell**:
  the shell sequence of a supplied radius below 512 SHALL be the ladder from
  32 up to and including the supplied radius — 64 → 32, 64; 128 → 32, 64,
  128; 256 → 32, 64, 128, 256 — exactly as a radius of 512 or more already
  walks 32, 64, … up to its radius. Only a radius below the ladder's first
  value keeps its own value as the first shell (16 → 16, 32, 64, …; 1 → 1,
  32, …), and a radius off the ladder (100) walks the ladder up to it and
  then its own value. The walk never starts on its biggest shell.
- **The walk's best answer is published through its bound**: the walk
  SHALL publish its best answer when it makes progress (a confirmed fine
  hit, a saved-column hit, a built shell record) and again when its bound
  arrives, before the walk ends. A walk through the ladder (an
  innermost shell without a hit) that has confirmed a hit or read a built
  shell record SHALL therefore have published a partial answer by its bound
  even when it has spent the bound inside a pending ring, so the route
  handler answers 200 partial at its deadline instead of 503. Only a walk
  that has made no progress at all (no shell built, no hit confirmed)
  leaves the handler deadline to answer 503.

#### Scenario: A small radius walks the innermost shell first and finds a near hit there

- **GIVEN** a world where a radius of 512 finds dirt at the query origin,
  and the 32 shell (6 columns of cubes) is built while a larger shell (64,
  128 or 256) cannot be built inside the walk's bound
- **WHEN** a world_query asks for that target at radius 64, 128 or 256 from
  the same origin
- **THEN** the walk's first shell is 32, the dirt is found at distance 0.0
  inside the walk's 400 ms bound (not at the bound), and the walk ends at
  its innermost hit shell with `"partial"` absent
- **AND** when dirt is only outside 32 (at 40 blocks) and the 64 shell is
  built inside the bound, the 32 shell reports no hit and the 64 shell
  finds it — the ladder escalated as before

#### Scenario: A partial answer is published at the bound when the walk stalls inside a pending ring

- **GIVEN** a bounded walk that confirmed a hit (or has a built shell
  record) and is waiting inside a pending shell when its bound is reached
- **WHEN** the walk ends at its bound with its Outcome not yet read by the
  handler
- **THEN** the walk has published a partial answer before ending (its hits,
  its built shell records, every shell it did not finish pending, `"partial":
  true`), and the handler deadline answers 200 from it, not 503

### Requirement: Bot Sight

The mod MUST answer a **sight** query — "what block kinds are around the bot,
out to a radius, and how near and how many" — by reading the
world-query coarse-to-fine map the mod already builds. Sight is a **read
path** over the same 64³ coarse cubes, not a second index: it MUST NOT start a
new world scan, rebuild a cube, or add a per-cube kind index of its own.

**Presence and tallies on the same cube.** While a coarse cube is built from
a section's palette (live or saved), the same build loop that sets the
per-target mask bits MUST also:
- set a **presence bit** in a 512-bit `any` layer for every 8³ cell that holds
  at least one non-air block, and
- tally a **block count per block kind** seen in the cube (`kind → count`),
  counted over the cube's blocks from the section palette.

These are filled from the same palette walk for every cube, whether or not
the cube's targets include those kinds; the per-target masks and the existing
`world_query` answer are unchanged.

**The sight walk.** A sight call names an origin, a dimension, and a radius
(the accepted range is **1..128**, stated once in the `api-http` Bot Sight
Route requirement; 64 and 128 are the usual values; a radius above 128 is
clamped to 128 with `radius_clamped: true`; below 1 or a missing radius is
rejected). It
walks **shells outward** from the origin up to the radius over
the presence masks — the same nested-ring ladder that `world_query` uses,
starting at 32 — in **nearest-first** (lower-bound distance) order. For each
occupied 8³ cell in distance order a **bounded fine read** resolves the block
kind(s) actually in that cell; the fine reads run on the world-query fine
queue under the shared per-tick budget, and the walk runs off the server
thread. The walk MUST NOT wait on the server thread.

**The structured answer.** The answer is a compact JSON object — per block
kind present in the walked shells:
- **`kind`**: the block id,
- **`nearest`**: the position `{x, y, z}` and exact distance `dist` of the
  first confirmed fine hit of that kind in distance order,
- **`count`**: a **rough count** — the sum of the per-kind block tallies of
  the cubes covered by the shells walked (a lower bound when the answer is
  partial).

`kinds` is ordered by nearest distance ascending (ties by kind id) and holds
at most **12 kinds** (a `top` the caller may lower; never more than 12). The
whole body is at most **8,192 bytes**. `partial: true` marks an answer whose
walk did not finish its extent; a cube not yet built or outside a loaded chunk
is **unknown**, never counted as an absence or a zero count. A kind with no
confirmed nearest (only tallied, never fine-read) MUST NOT be reported as a
nearest hit.

**Bounds and expiry.** A sight call follows the `api-http` thread-safety
contract: the route's `server.execute()` task only issues the walk; the HTTP
handler thread awaits the walk's result future under the single configured
timeout value; expiry is the documented HTTP 503 error body — never a 200
with a partial body unless the walk has published a partial answer (the
"Partial answer at expiry before 503" clause is the single source). A walk
that has made progress (a built shell record or a confirmed hit) publishes
its best answer by its own bound with `partial: true`; a walk that has made
no progress answers 503. No timeout is widened for sight.

**The planner's view.** The agent's world state given to the planner carries
the sight of the area around the bot, built from the structured sight answer
(the `l3-spec-driven-planning` requirement "The planner's world state carries
bot sight (supersedes the sampled terrain summary)"): up to **8 kinds**, each `kind xcount @ (x, y,
z) d=Nm` — nearest position and distance, and the rough count — capped at
**600 bytes**. The sight read is unconditional (MUST NOT be keyed on or
conditioned by the order text), degrades to an `unavailable` line on failure,
timeout, or an unusable shape, and never blocks or fails a plan. It replaces
the sampled `near_blocks(r=8)` line in the planner's world state.

#### Scenario: Nearest and rough count for a kind around the bot
- GIVEN a bot standing on an island with grass, dirt, sand and oak logs within
  64 blocks in loaded chunks
- WHEN a sight call is made for the bot's position, radius 64
- THEN the answer lists those kinds, each with its nearest position and
  distance and a rough count, ordered by nearest distance, at most 12 kinds
  and at most 8,192 bytes

#### Scenario: Sight reads the same cubes, not a new scan
- GIVEN coarse cubes already built for the extent around the origin
- WHEN a sight call is made
- THEN the walk reads those cubes' presence masks and per-kind tallies and
  issues only bounded fine reads for occupied cells in the shared per-tick
  budget; no cube is rebuilt and no world scan is started for the call

#### Scenario: Unbuilt or unloaded cells are unknown, not absent
- GIVEN part of the sight extent is an unbuilt cube or an unloaded chunk
- WHEN a sight call is made
- THEN the answer carries `partial: true` and does not report that kind as
  absent or give it a count that excludes the unknown part; a kind seen only
  in a tally and never confirmed by a fine read has no nearest hit

#### Scenario: A kind's rough count is a lower bound when the walk is cut off
- GIVEN a sight walk that publishes a partial answer at its own bound
- THEN the answer is a 200 with `partial: true` and each `count` is a lower
  bound; a walk that made no progress answers 503

#### Scenario: A valid radius is walked to its value
- WHEN a sight call names radius 128, or 100
- THEN 128 is walked in full (shells 32, 64, 128), and 100 is walked to 100
  (shells 32, 64, 100) with `radius_clamped` not set

#### Scenario: A radius above 128 is clamped
- WHEN a sight call names radius 512
- THEN it is clamped to 128 (`radius_clamped: true`) and walked to 128

#### Scenario: A bad radius or origin is rejected
- WHEN a sight call names radius 0, or a missing radius, or a malformed
  origin
- THEN the request is rejected with 400 and no walk is issued

#### Scenario: The planner sees the sight each turn
- GIVEN a planning call for any order
- WHEN the world-state summary is assembled
- THEN it carries the sight line for the bot's surroundings (up to 8 kinds,
  each with nearest position, distance and rough count), built from the
  structured sight answer and not from `api.blocks`; the line is at most 600
  bytes and replaces the `near_blocks(r=8)` line

#### Scenario: A failed sight read does not fail the plan
- GIVEN the sight route is unreachable, times out, or returns an unusable
  shape
- WHEN the planning call is made
- THEN the world state carries one line recording the sight as unavailable
  and the plan proceeds without it

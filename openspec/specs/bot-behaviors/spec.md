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

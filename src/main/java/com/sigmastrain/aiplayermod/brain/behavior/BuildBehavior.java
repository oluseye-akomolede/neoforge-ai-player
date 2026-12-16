package com.sigmastrain.aiplayermod.brain.behavior;

import com.sigmastrain.aiplayermod.AIPlayerMod;
import com.sigmastrain.aiplayermod.bot.BotPlayer;
import com.sigmastrain.aiplayermod.brain.BehaviorResult;
import com.sigmastrain.aiplayermod.brain.Directive;
import com.sigmastrain.aiplayermod.brain.ProgressReport;
import net.minecraft.core.BlockPos;
import net.minecraft.core.Direction;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.resources.ResourceLocation;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.world.InteractionHand;
import net.minecraft.world.item.BlockItem;
import net.minecraft.world.item.Item;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.context.UseOnContext;
import net.minecraft.tags.BlockTags;
import net.minecraft.world.level.block.Block;
import net.minecraft.world.level.block.state.BlockState;
import net.minecraft.world.phys.BlockHitResult;
import net.minecraft.world.phys.Vec3;

import java.util.*;

/**
 * Places blocks from inventory following a predefined blueprint.
 * Directive target = blueprint name (shelter, wall, farm, tower, platform);
 * extra "shape" is accepted as a fallback, and common synonyms (pillar,
 * gate, cube, keep, ...) map onto the real blueprints.
 * Directive extra "material" = block registry ID (default: cobblestone).
 * Directive x/y/z (if non-zero) = build origin; otherwise the bot's position.
 * Extra "size"/"length"/"width" and "height" parameterize wall/tower/platform.
 */
public class BuildBehavior implements Behavior {
    private final ProgressReport progress = new ProgressReport();

    private List<int[]> blueprint; // relative offsets [dx, dy, dz]
    private String materialId;
    private BlockPos origin;
    private int placeIndex;
    private int placeCooldown;
    private int blocksPlaced;
    private int totalBlocks;
    private String blueprintName;

    private static final int PLACE_INTERVAL = 4; // ticks between placements
    private static final int MAX_REACH = 6;

    // L3 vocabulary → real blueprints (war-game finding B1: L3 invents shapes)
    private static final Map<String, String> BLUEPRINT_ALIASES = Map.of(
            "pillar", "tower",
            "watchtower", "tower",
            "gate", "wall",
            "door", "wall",
            "cube", "shelter",
            "keep", "shelter",
            "house", "shelter",
            "fortress", "shelter",
            "excavate", "clear",
            "dig", "clear");

    // "clear" excavates instead of placing (finding 21 follow-up: structures
    // must be built in a cleared pocket, not embedded in solid terrain).
    private boolean clearMode;
    // Spec: "A marked clear delivers each removed block's drops". extra.collect
    // = "drops" on a BUILD clear means the clear is on behalf of a mining-type
    // order: deliver each removed block's drops like MineBehavior does.
    // Unmarked clears keep destroyBlock(pos, false): no drops.
    private boolean collectDrops;
    // Spec: "A clear for a promoted clear_area reading is marked as a mining
    // clear". extra.clear_scope = "terrain" on a marked clear: break only
    // natural-terrain blocks (leaves built blocks standing), complete when no
    // natural-terrain block remains in the volume. Unmarked clears remove
    // every breakable block as before.
    private boolean terrainOnly;
    // Spec: the mining clear's vertical extent is height + depth_below layers
    // from the directive origin (the box minimum); the feet cell is origin.y
    // + depthBelow. extra.depth stays the z-extent. 0 for a plain clear.
    private int depthBelow;
    // Spec: the teleport y is the bot's real feet y carried explicitly as
    // extra.feet_y, NEVER origin.y + depthBelow -- an order-volume snap can
    // move the origin to the order's y0 with a clamp-limited depth_below, so
    // that sum is not the feet cell (48 for a box 40..55 with feet at 64;
    // 116 for a box above the feet). null when the directive carries none.
    private Integer feetY;
    // Spec: a synthesised mining clear is anchored on the per-column terrain
    // surface S(x, z); a mining clear SNAPPED to an order box (extra.order_box
    // set by _apply_order_volume) keeps the order's box as-is and never runs
    // the surface search. A plain clear is untouched.
    private boolean orderBox;
    // Per-column surface: the footprint column's own terrain surface, found at
    // start (feet_y down to feet_y - CLEAR_MAX_DEPTH_BELOW, first natural-
    // terrain cell). One span per non-void column: [x, z, y0, y1] where y0 =
    // S - depthBelow + 1 and y1 = S + heightUp. The swept volume is the union
    // of the spans, never a bounding box: a column's own sweep is all it
    // clears and all terrain_left counts.
    private List<int[]> clearSpans;
    private int clearSize;
    private int clearHeightUp;
    private static final int CLEAR_MAX_DEPTH_BELOW = 8;
    private static final int CLEAR_BLOCKS_PER_TICK = 16;

    /**
     * Spec: "Only natural-terrain blocks are broken by a mining clear".
     * Vanilla ground tags from GameEvent.Tags (see TerrainClearTags in the
     * test), then three loose ground blocks that carry no ground-only vanilla
     * block tag, matched by block id. NEVER a string match on a block name,
     * and NOT sculk_replaceable_world_gen (it holds deepslate_bricks,
     * deepslate_tiles, cobbled_deepslate -- built blocks).
     */
    static boolean isNaturalTerrain(BlockState state) {
        if (state == null) return false;
        if (state.is(BlockTags.BASE_STONE_OVERWORLD)
                || state.is(BlockTags.BASE_STONE_NETHER)
                || state.is(BlockTags.DIRT)
                || state.is(BlockTags.SAND)
                || state.is(BlockTags.COAL_ORES)
                || state.is(BlockTags.IRON_ORES)
                || state.is(BlockTags.COPPER_ORES)
                || state.is(BlockTags.GOLD_ORES)
                || state.is(BlockTags.REDSTONE_ORES)
                || state.is(BlockTags.EMERALD_ORES)
                || state.is(BlockTags.LAPIS_ORES)
                || state.is(BlockTags.DIAMOND_ORES)) {
            return true;
        }
        ResourceLocation id = BuiltInRegistries.BLOCK.getKey(state.getBlock());
        return LOOSE_GROUND_IDS.contains(id.toString());
    }

    private static final java.util.Set<String> LOOSE_GROUND_IDS = java.util.Set.of(
            "minecraft:gravel", "minecraft:soul_soil", "minecraft:clay");

    /**
     * Spec: the clear's teleport y is the bot's real feet y -- the explicit
     * extra.feet_y set at synthesis, never derived from origin.y and
     * depth_below (once an order box wins the origin is the order's y0 and a
     * capped depth_below gives 48 for feet at 64 -- underground inside the
     * box; an order box above the feet gives the origin 116, inside the
     * volume). For a plain clear (no feet_y) the old origin.y stands.
     */
    static int clearTeleportY(int originY, Integer feetY) {
        return feetY != null ? feetY : originY;
    }

    /**
     * Spec: a mining clear (clear_scope=terrain) MUST carry feet_y; its origin
     * is the box minimum, so the origin fallback would bury the bot. Such a
     * directive must not start -- it fails naming 'feet_y missing'. A plain
     * clear keeps the origin.y fallback.
     */
    static boolean miningClearRefusesMissingFeet(boolean terrainOnly, Integer feetY) {
        return terrainOnly && feetY == null;
    }

    /**
     * The clear's swept vertical extent, in layers from the origin: the box's
     * own height (`extra.height`). A mining clear (clear_scope=terrain) keeps
     * the box AS-IS wherever the clamp put `depth_below` — the snap sets
     * `depth_below` to 0 when the order box starts at or above the feet, so
     * keying on `depthBelow` would send a 1-2 layer above-feet box through the
     * plain-clear floor of 3 and sweep past the order's own height. A plain
     * clear keeps the old clamp(height, 3, 24, 12).
     */
    static int clearVolumeHeight(boolean miningClear, int height) {
        if (!miningClear) return clamp(height, 3, 24, 12);
        return Math.min(Math.max(height, 0), 24 + CLEAR_MAX_DEPTH_BELOW);
    }

    /**
     * Spec: a synthesised mining clear (collect=drops, clear_scope=terrain,
     * no order_box marker) is anchored by the mod at the per-column terrain
     * surface S(x, z), NOT at feet_y. Returns the column's surface, or null
     * when no natural-terrain cell lies in [feetY - CLEAR_MAX_DEPTH_BELOW,
     * feetY].
     */
    static Integer findColumnSurface(java.util.function.Function<BlockPos, BlockState> reader,
                                     BlockPos columnBase, int feetY) {
        return findColumnSurface(columnBase, feetY,
                p -> { BlockState st = reader.apply(p); return st != null && isNaturalTerrain(st); });
    }

    /** Pure geometry: the predicate says whether the cell is natural terrain. */
    static Integer findColumnSurface(BlockPos columnBase, int feetY,
                                     java.util.function.Predicate<BlockPos> isTerrain) {
        int bottom = feetY - CLEAR_MAX_DEPTH_BELOW;
        for (int y = feetY; y >= bottom; y--) {
            if (isTerrain.test(columnBase.atY(y))) return y;
        }
        return null;
    }

    /**
     * Spec: a column whose own surface is S sweeps S - depth_below + 1 ..
     * S + height_up (depth_below counts ground layers INCLUDING S). Flat
     * ground (S = feet - 1, feet 112, depth_below 3, height_up 4) gives
     * 109..115; a canopy spawn (S 113) gives 111..117.
     */
    static int[] columnSweep(int surfaceY, int depthBelow, int heightUp) {
        return new int[]{surfaceY - depthBelow + 1, surfaceY + heightUp};
    }

    /**
     * Spec: the surface anchor over the whole footprint. Each non-void
     * column's span is [ox, oz, y0, y1] with y0 = S - depth_below + 1 and
     * y1 = S + height_up (offsets from origin.x/origin.z; y absolute).
     * Returns null when NO column has a terrain cell within the cap -- the
     * "no terrain within cap" refusal (a void column alone is skipped, it
     * does not refuse). Uses the same path start() runs, over a predicate so
     * the geometry is unit-testable without the block registry.
     */
    static List<int[]> anchorSpans(BlockPos origin, int size, int feetY,
                                   int depthBelow, int heightUp,
                                   java.util.function.Predicate<BlockPos> isTerrain) {
        List<int[]> spans = new ArrayList<>();
        boolean anyTerrain = false;
        for (int ox = 0; ox < size; ox++) {
            for (int oz = 0; oz < size; oz++) {
                Integer s = findColumnSurface(origin.offset(ox, 0, oz), feetY, isTerrain);
                if (s == null) continue;
                anyTerrain = true;
                int[] sweep = columnSweep(s, depthBelow, heightUp);
                spans.add(new int[]{ox, oz, sweep[0], sweep[1]});
            }
        }
        return anyTerrain ? spans : null;
    }

    /** The same anchor over the loaded level's block states. */
    static List<int[]> anchorSpans(java.util.function.Function<BlockPos, BlockState> reader,
                                   BlockPos origin, int size, int feetY,
                                   int depthBelow, int heightUp) {
        return anchorSpans(origin, size, feetY, depthBelow, heightUp,
                p -> { BlockState st = reader.apply(p); return st != null && isNaturalTerrain(st); });
    }

    /** The swept cells of a synthesised clear as blueprint offsets from origin. */
    static List<int[]> spansToBlueprint(List<int[]> spans, int originY) {
        List<int[]> blocks = new ArrayList<>();
        for (int[] s : spans) {
            for (int y = s[2]; y <= s[3]; y++) {
                blocks.add(new int[]{s[0], y - originY, s[1]});
            }
        }
        return blocks;
    }

    /**
     * Spec: terrain_left is the count of natural-terrain blocks left in the
     * mod's OWN per-column sweeps (never the bounding box: a cell in the
     * bounding box outside every column's sweep is not counted).
     */
    static int countTerrainLeft(java.util.function.Function<BlockPos, BlockState> reader,
                                BlockPos origin, List<int[]> spans) {
        return countTerrainLeft(origin, spans,
                p -> { BlockState st = reader.apply(p); return st != null && isNaturalTerrain(st); });
    }

    /** Pure geometry: counts terrain cells left inside the spans ONLY. */
    static int countTerrainLeft(BlockPos origin, List<int[]> spans,
                                java.util.function.Predicate<BlockPos> isTerrain) {
        int left = 0;
        for (int[] s : spans) {
            int x = origin.getX() + s[0];
            int z = origin.getZ() + s[1];
            for (int y = s[2]; y <= s[3]; y++) {
                if (isTerrain.test(new BlockPos(x, y, z))) left++;
            }
        }
        return left;
    }

    /**
     * Spec: the surface anchor is the mod's own synthesis of a mining clear
     * (no order box). An order box snapped by _apply_order_volume carries
     * extra.order_box and keeps the order's box as-is.
     */
    static boolean usesSurfaceAnchor(boolean terrainOnly, boolean orderBox) {
        return terrainOnly && !orderBox;
    }

    /**
     * Spec: an order box keeps its box as-is, so its terrain_left swept cells
     * are one span per footprint column over the box's own layers.
     */
    static List<int[]> orderBoxSpans(int size, int y0, int height) {
        List<int[]> spans = new ArrayList<>();
        for (int ox = 0; ox < size; ox++) {
            for (int oz = 0; oz < size; oz++) {
                spans.add(new int[]{ox, oz, y0, y0 + height - 1});
            }
        }
        return spans;
    }

    @Override
    public void start(BotPlayer bot, Directive directive) {
        progress.reset();
        progress.setPhase("preparing");

        // Blueprint name: target field, else extra "shape" (the form L3 tends
        // to emit), else default shelter. Resolve synonyms onto real blueprints.
        String rawName = directive.getTarget() != null && !directive.getTarget().isEmpty()
                ? directive.getTarget()
                : directive.getExtra().getOrDefault("shape", "shelter");
        blueprintName = rawName.toLowerCase();
        if (BLUEPRINT_ALIASES.containsKey(blueprintName)) {
            AIPlayerMod.LOGGER.info("[{}] BUILD blueprint '{}' aliased to '{}'",
                    bot.getPlayer().getName().getString(), blueprintName,
                    BLUEPRINT_ALIASES.get(blueprintName));
            blueprintName = BLUEPRINT_ALIASES.get(blueprintName);
        }
        materialId = directive.getExtra().getOrDefault("material", "minecraft:cobblestone");
        if (!materialId.contains(":")) materialId = "minecraft:" + materialId;

        int size = parseIntExtra(directive, 0, "size", "length", "width");
        int height = parseIntExtra(directive, 0, "height");
        clearMode = "clear".equals(blueprintName);
        collectDrops = clearMode
                && "drops".equals(directive.getExtra().get("collect"));
        terrainOnly = clearMode
                && "drops".equals(directive.getExtra().get("collect"))
                && "terrain".equals(directive.getExtra().get("clear_scope"));
        // depth_below is a mining-clear mark: set only when the directive
        // carries one (the agent sets it for collect=drops clears); an absent
        // or non-positive value is 0 layers below the feet.
        depthBelow = clearMode && directive.getExtra().containsKey("depth_below")
                ? clamp(parseIntExtra(directive, 0, "depth_below"), 0,
                        CLEAR_MAX_DEPTH_BELOW, 0)
                : 0;
        // Spec: the teleport y is the carried feet y, never origin.y +
        // depth_below. Set at synthesis; present on every mining clear.
        // Spec: a mining clear snapped to an order box (_apply_order_volume)
        // carries extra.order_box and keeps the order's box as-is: the
        // surface search does not run. Absent = a synthesised mining clear.
        orderBox = clearMode && directive.getExtra().containsKey("order_box");
        feetY = clearMode && directive.getExtra().containsKey("feet_y")
                ? parseIntExtra(directive, Integer.MIN_VALUE, "feet_y")
                : null;
        if (feetY != null && feetY == Integer.MIN_VALUE) feetY = null;
        // Spec: a mining clear (clear_scope=terrain) MUST carry feet_y; the
        // origin is the box minimum, so falling back to it would land the bot
        // underground. Fail the directive rather than start without it. A
        // plain clear keeps the origin.y fallback.
        if (miningClearRefusesMissingFeet(terrainOnly, feetY)) {
            progress.setFailureReason("feet_y missing");
            AIPlayerMod.LOGGER.warn("[{}] BUILD clear refused: feet_y missing",
                    bot.getPlayer().getName().getString());
            return;
        }
        // clear volume: the box's own height (extra.height) in layers from
        // the origin. A mining clear (clear_scope=terrain) keeps it as-is; a
        // plain clear uses the old clamp(height, 3, 24, 12).
        int clearSizeResolved = clamp(size, 3, 32, 23);
        int clearHeight = clearVolumeHeight(terrainOnly, height);
        blueprint = clearMode
                ? buildClearVolume(clearSizeResolved, clearHeight)
                : getBlueprint(blueprintName, size, height);
        if (blueprint == null) {
            progress.setFailureReason("Unknown blueprint: " + blueprintName
                    + ". Available: shelter, wall, farm, tower, platform, clear");
            return;
        }

        ServerPlayer player = bot.getPlayer();
        // Explicit directive coordinates win; all-zero means "build here".
        double dx = directive.getX(), dy = directive.getY(), dz = directive.getZ();
        if (dx != 0 || dy != 0 || dz != 0) {
            origin = new BlockPos((int) dx, (int) dy, (int) dz);
            // Stand adjacent to the origin so the build is attended. For a
            // clear the origin is the box minimum: land on the feet cell
            // (origin.y + depthBelow), not the box bottom.
            bot.teleport(dx - 2, clearMode ? clearTeleportY((int) dy, feetY) : dy,
                    dz - 2);
        } else {
            origin = player.blockPosition().relative(Direction.fromYRot(player.getYRot()), 2);
        }

        // Spec: a synthesised mining clear (collect=drops, clear_scope=terrain,
        // no order_box) is anchored at the per-column terrain surface S(x, z).
        // Each footprint column digs from feet_y down to feet_y - 8 for its
        // first natural-terrain cell; the column sweeps S - depth_below + 1
        // .. S + height_up and the swept volume is the union of those spans,
        // never a bounding box. No terrain in any column within the cap is a
        // refusal (no silent 5-block clear). An order box and a plain clear
        // keep their existing boxes.
        clearSpans = null;
        clearSize = clearSizeResolved;
        clearHeightUp = Math.max(0, clearHeight - depthBelow);
        if (clearMode && terrainOnly) {
            // Spec: the cells terrain_left counts are the cells the clear
            // actually swept: for a synthesised mining clear the per-column
            // sweeps; for an order box, its box.
            clearSpans = new ArrayList<>();
            if (usesSurfaceAnchor(terrainOnly, orderBox)) {
                var level = player.serverLevel();
                int feet = feetY != null ? feetY : origin.getY();
                List<int[]> spans = anchorSpans(level::getBlockState, origin, clearSize,
                        feet, depthBelow, clearHeightUp);
                if (spans == null) {
                    progress.setFailureReason("no terrain within cap");
                    AIPlayerMod.LOGGER.warn("[{}] BUILD clear refused: no terrain within cap",
                            player.getName().getString());
                    return;
                }
                clearSpans = spans;
                blueprint = spansToBlueprint(spans, origin.getY());
            } else {
                clearSpans = orderBoxSpans(clearSize, origin.getY(), clearHeight);
            }
        }
        placeIndex = 0;
        placeCooldown = 0;
        blocksPlaced = 0;
        totalBlocks = blueprint.size();

        // Working-set prep: make room and pre-load the build material.
        if (!clearMode) {
            if (bot.freeSlots() < 4) bot.flushToVault(4, materialId);
            bot.ensureCarried(materialId, Math.min(totalBlocks, 64));
        }

        progress.logEvent("Building " + blueprintName + " at " + origin.toShortString()
                + " with " + materialId + " (" + totalBlocks + " blocks)");
        bot.systemChat("Building " + blueprintName + " (" + totalBlocks + " blocks)", "aqua");
        AIPlayerMod.LOGGER.info("[{}] BUILD {} at {} with {} ({} blocks)",
                player.getName().getString(), blueprintName, origin, materialId, totalBlocks);
    }

    /**
     * Spec: "A marked clear delivers each removed block's drops". Deliver each
     * drop stack through {@code deliver} (BotPlayer.deliverTo in the field:
     * carried inventory first, overflow to the vault) and count only what was
     * DELIVERED in items_collected — the same accounting as MineBehavior.
     * A stack the bot cannot receive (deliver returns 0) is skipped: the block
     * is still cleared and the clear does not fail.
     *
     * <p>Separate from the clear loop so the accounting is unit-testable
     * without a ServerLevel.
     */
    static int deliverDrops(
            java.util.function.ToIntFunction<ItemStack> deliver,
            List<ItemStack> drops,
            ProgressReport progress) {
        int total = 0;
        for (ItemStack drop : drops) {
            int delivered = deliver.applyAsInt(drop);
            if (delivered <= 0) continue;
            progress.increment("items_collected", delivered);
            total += delivered;
        }
        return total;
    }

    private static int parseIntExtra(Directive directive, int fallback, String... keys) {
        for (String key : keys) {
            String v = directive.getExtra().get(key);
            if (v != null) {
                try {
                    return Integer.parseInt(v.trim());
                } catch (NumberFormatException ignored) {
                }
            }
        }
        return fallback;
    }

    @Override
    public BehaviorResult tick(BotPlayer bot) {
        if (progress.toMap().containsKey("failure_reason")) {
            return BehaviorResult.FAILED;
        }

        if (placeIndex >= blueprint.size()) {
            String verb = clearMode ? "cleared" : "placed";
            progress.logEvent("Build complete: " + blocksPlaced + "/" + totalBlocks + " " + verb);
            bot.systemChat((clearMode ? "Cleared " : "Built ") + blueprintName
                    + " (" + blocksPlaced + " blocks)", "green");
            // Spec: after a mining clear, report the mod's own terrain_left --
            // the natural-terrain blocks left in the cells the clear actually
            // swept: for a synthesised mining clear the per-column sweeps
            // (clearSpans), for an order box its box (clearSpans as well).
            // Never the bounding box that spans the sweeps. The agent's
            // terrain criterion IS terrain_left == 0. A plain clear reports
            // none.
            if (clearMode && terrainOnly && clearSpans != null) {
                var level = bot.getPlayer().serverLevel();
                int left = countTerrainLeft(level::getBlockState, origin, clearSpans);
                progress.putResult("terrain_left", left);
            }
            return BehaviorResult.SUCCESS;
        }

        if (placeCooldown > 0) {
            placeCooldown--;
            return BehaviorResult.RUNNING;
        }

        ServerPlayer player = bot.getPlayer();

        if (clearMode) {
            progress.setPhase("clearing (" + placeIndex + "/" + totalBlocks + ")");
            var level = player.serverLevel();
            int processed = 0;
            while (placeIndex < blueprint.size() && processed < CLEAR_BLOCKS_PER_TICK) {
                int[] off = blueprint.get(placeIndex);
                BlockPos pos = origin.offset(off[0], off[1], off[2]);
                BlockState st = level.getBlockState(pos);
                // Spec: a mining clear breaks natural terrain only; a built
                // block (planks, bricks, stripped wood, lanterns, ...) is left
                // standing and is not a failure. A plain clear still removes
                // every breakable block.
                boolean breakable = !st.isAir() && st.getDestroySpeed(level, pos) >= 0
                        && (!terrainOnly || isNaturalTerrain(st));
                if (breakable) {
                    if (collectDrops) {
                        // Same sequence as MineBehavior.java:500-511: compute
                        // drops with the main-hand tool BEFORE the break,
                        // deliver each stack (BotPlayer.deliverTo -> carried
                        // inventory, overflow to the vault), and count only
                        // what was DELIVERED in items_collected. A block whose
                        // drops never reach the bot is still cleared and does
                        // not fail the clear.
                        var be = st.hasBlockEntity() ? level.getBlockEntity(pos) : null;
                        List<ItemStack> drops = Block.getDrops(st, level, pos, be, player,
                                player.getMainHandItem());
                        deliverDrops(stack -> BotPlayer.deliverTo(player, stack),
                                drops, progress);
                        level.destroyBlock(pos, false, player);
                    } else {
                        level.destroyBlock(pos, false);
                    }
                    blocksPlaced++;
                }
                placeIndex++;
                processed++;
            }
            placeCooldown = 1;
            return BehaviorResult.RUNNING;
        }

        progress.setPhase("building (" + placeIndex + "/" + totalBlocks + ")");

        int[] offset = blueprint.get(placeIndex);
        BlockPos target = origin.offset(offset[0], offset[1], offset[2]);

        BlockState existing = player.level().getBlockState(target);
        if (!existing.isAir() && !existing.canBeReplaced()) {
            String existingId = BuiltInRegistries.BLOCK.getKey(existing.getBlock()).toString();
            if (existingId.equals(materialId)) {
                placeIndex++;   // already correct — skip
                return BehaviorResult.RUNNING;
            }
            // Wrong block inside our own blueprint footprint (debris from an
            // earlier round pinned Tiller's quartz wall forever): replace it.
            if (existing.getDestroySpeed(player.level(), target) < 0) {
                placeIndex++;   // unbreakable — skip
                return BehaviorResult.RUNNING;
            }
            player.serverLevel().destroyBlock(target, false);
        }

        int slot = findMaterialSlot(player);
        if (slot < 0) {
            // Carried stock exhausted — page more in from the vault before
            // giving up. The vault is the bot's real holdings; the 36 slots
            // are only the working set.
            int remaining = totalBlocks - placeIndex;
            int pulled = bot.ensureCarried(materialId, Math.min(remaining, 64));
            if (pulled > 0) {
                slot = findMaterialSlot(player);
                progress.logEvent("Withdrew " + materialId + " from vault to continue");
            }
            if (slot < 0) {
                progress.setFailureReason("Out of " + materialId + " ("
                        + blocksPlaced + "/" + totalBlocks + " placed, vault empty too)");
                return BehaviorResult.FAILED;
            }
        }

        int prevSelected = player.getInventory().selected;
        if (slot < 9) {
            player.getInventory().selected = slot;
        } else {
            ItemStack hotbar = player.getInventory().getItem(0);
            ItemStack material = player.getInventory().getItem(slot);
            player.getInventory().setItem(0, material);
            player.getInventory().setItem(slot, hotbar);
            player.getInventory().selected = 0;
        }

        bot.lookAt(target.getX() + 0.5, target.getY() + 0.5, target.getZ() + 0.5);

        ItemStack held = player.getMainHandItem();
        if (held.getItem() instanceof BlockItem blockItem) {
            BlockHitResult hit = new BlockHitResult(
                    Vec3.atCenterOf(target), Direction.UP, target, false);
            UseOnContext ctx = new UseOnContext(player, InteractionHand.MAIN_HAND, hit);
            blockItem.useOn(ctx);
            blocksPlaced++;
            progress.increment("blocks_placed");
        }

        if (slot >= 9) {
            player.getInventory().selected = prevSelected;
        }

        placeIndex++;
        placeCooldown = PLACE_INTERVAL;
        return BehaviorResult.RUNNING;
    }

    private int findMaterialSlot(ServerPlayer player) {
        Item target = BuiltInRegistries.ITEM.get(ResourceLocation.parse(materialId));
        for (int i = 0; i < 36; i++) {
            ItemStack s = player.getInventory().getItem(i);
            if (!s.isEmpty() && s.is(target)) return i;
        }
        // Fallback: any block item in inventory
        for (int i = 0; i < 36; i++) {
            ItemStack s = player.getInventory().getItem(i);
            if (!s.isEmpty() && s.getItem() instanceof BlockItem) return i;
        }
        return -1;
    }

    private static List<int[]> getBlueprint(String name, int size, int height) {
        return switch (name) {
            case "shelter" -> buildShelter();
            case "wall" -> buildWall(clamp(size, 3, 64, 9), clamp(height, 1, 16, 3));
            case "farm" -> buildFarm();
            case "tower" -> buildTower(clamp(height > 0 ? height : size, 3, 32, 8));
            case "platform" -> buildPlatform(clamp(size, 3, 32, 7));
            default -> null;
        };
    }

    private static int clamp(int v, int min, int max, int fallback) {
        if (v <= 0) return fallback;
        return Math.max(min, Math.min(max, v));
    }

    // 5x5x4 enclosed shelter with door gap
    private static List<int[]> buildShelter() {
        List<int[]> blocks = new ArrayList<>();
        // Floor
        for (int x = 0; x < 5; x++)
            for (int z = 0; z < 5; z++)
                blocks.add(new int[]{x, -1, z});
        // Walls (3 high)
        for (int y = 0; y < 3; y++) {
            for (int x = 0; x < 5; x++) {
                blocks.add(new int[]{x, y, 0});
                blocks.add(new int[]{x, y, 4});
            }
            for (int z = 1; z < 4; z++) {
                blocks.add(new int[]{0, y, z});
                if (!(y < 2 && z == 2)) { // door gap on front wall
                    blocks.add(new int[]{4, y, z});
                }
            }
        }
        // Roof
        for (int x = 0; x < 5; x++)
            for (int z = 0; z < 5; z++)
                blocks.add(new int[]{x, 3, z});
        return blocks;
    }

    // Parametric wall: length blocks long, height blocks high
    private static List<int[]> buildWall(int length, int height) {
        List<int[]> blocks = new ArrayList<>();
        for (int x = 0; x < length; x++)
            for (int y = 0; y < height; y++)
                blocks.add(new int[]{x, y, 0});
        return blocks;
    }

    // 7x7 tilled farm area with water center (just the border + rows)
    private static List<int[]> buildFarm() {
        List<int[]> blocks = new ArrayList<>();
        // Border
        for (int x = 0; x < 7; x++) {
            blocks.add(new int[]{x, 0, 0});
            blocks.add(new int[]{x, 0, 6});
        }
        for (int z = 1; z < 6; z++) {
            blocks.add(new int[]{0, 0, z});
            blocks.add(new int[]{6, 0, z});
        }
        // Row markers at y=0 (interior)
        for (int x = 1; x < 6; x++)
            for (int z = 1; z < 6; z++)
                blocks.add(new int[]{x, -1, z});
        return blocks;
    }

    // 3x3 tower, parametric height, with interior ladder space
    private static List<int[]> buildTower(int height) {
        List<int[]> blocks = new ArrayList<>();
        for (int y = 0; y < height; y++) {
            for (int x = 0; x < 3; x++) {
                for (int z = 0; z < 3; z++) {
                    if (x == 1 && z == 1) continue; // hollow interior
                    blocks.add(new int[]{x, y, z});
                }
            }
        }
        // Cap
        for (int x = 0; x < 3; x++)
            for (int z = 0; z < 3; z++)
                blocks.add(new int[]{x, height, z});
        return blocks;
    }

    // Excavation volume: size x height x size, bottom-up from origin
    private static List<int[]> buildClearVolume(int size, int height) {
        List<int[]> blocks = new ArrayList<>();
        for (int y = 0; y < height; y++)
            for (int x = 0; x < size; x++)
                for (int z = 0; z < size; z++)
                    blocks.add(new int[]{x, y, z});
        return blocks;
    }

    // Parametric flat platform (size x size)
    private static List<int[]> buildPlatform(int size) {
        List<int[]> blocks = new ArrayList<>();
        for (int x = 0; x < size; x++)
            for (int z = 0; z < size; z++)
                blocks.add(new int[]{x, 0, z});
        return blocks;
    }

    @Override
    public String describeState() {
        return "Building " + blueprintName + " (" + blocksPlaced + "/" + totalBlocks + ")";
    }

    @Override
    public ProgressReport getProgress() { return progress; }

    @Override
    public void stop() {}
}

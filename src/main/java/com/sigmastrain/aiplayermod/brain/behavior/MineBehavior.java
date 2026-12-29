package com.sigmastrain.aiplayermod.brain.behavior;

import com.sigmastrain.aiplayermod.bot.BotPlayer;
import com.sigmastrain.aiplayermod.brain.BehaviorResult;
import com.sigmastrain.aiplayermod.brain.Directive;
import com.sigmastrain.aiplayermod.brain.ProgressReport;
import com.sigmastrain.aiplayermod.worldquery.CoarseQuery;
import com.sigmastrain.aiplayermod.worldquery.WorldQueryService;
import net.minecraft.core.BlockPos;
import net.minecraft.core.particles.ParticleTypes;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.resources.ResourceLocation;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.sounds.SoundEvents;
import net.minecraft.sounds.SoundSource;
import net.minecraft.world.item.Item;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.Items;
import net.minecraft.world.level.block.Block;
import net.minecraft.world.level.block.state.BlockState;
import net.minecraft.world.phys.Vec3;

import java.util.*;

/**
 * L1 Mine behavior with escalating search radius and channeling fallback.
 *
 * Escalation chain:
 *   search(64) → search(128) → search(256) → search(512) → search(1024) → channel items
 */
public class MineBehavior implements Behavior {
    private enum Phase {
        SEARCHING, EQUIPPING, PATHING, MINING, CHANNELING
    }

    private final ProgressReport progress = new ProgressReport();
    private Directive directive;
    private Phase phase;

    private String targetBlock;
    private int targetCount;
    private int maxRadius;
    private BlockPos targetPos;
    private int totalMined;

    // Escalating search
    private static final int[] SEARCH_RADII = {64, 128, 256, 512, 1024};
    private int radiusIndex;
    // Coarse-to-fine world query: tried once per radius (and per target) before
    // the budgeted block scan. When the query has no hit (or is unavailable) the
    // existing BlockScanCursor scan runs unchanged. -1 = not tried.
    private int queryTriedRadius = -1;
    private String queryTriedTarget;
    /** Radius and target for which the query proved the extent empty (built, loaded, no hit). */
    private int queryCompleteRadius = -1;
    private String queryCompleteTarget;

    // Column scan state
    private static final int COLUMN_SCAN_RADIUS = 32;
    private boolean useColumnScan;
    private final List<BlockPos> columnScanResults = new ArrayList<>();

    // Budgeted scan state: a scan runs across ticks, reading at most this many
    // block states per tick. The cursor keeps the position so the next tick
    // resumes where this one stopped.
    public static final int BUDGET_BLOCK_READS_PER_TICK = 4096;
    private BlockScanCursor scanCursor;
    private boolean scanIsColumn;
    private BlockPos scanNearest;
    private double scanNearestDist;

    // Channeling state
    private int channelTicks;
    private int channelTotal;
    private int channelXpCost;
    private String channelItemId;

    // Pre-check
    private boolean preCheckPassed;

    // A block that breaks but yields nothing (no tool that can harvest it) is
    // not progress. Give up after this many consecutive empty breaks so a bot
    // without a pickaxe fails with a reason instead of "succeeding" at 0 items.
    private static final int EMPTY_BREAKS_BEFORE_FAIL = 3;
    private int emptyBreaks;


    private static final double MINE_REACH = 4.5;
    private static final int BLOCKS_PER_TICK = 3;
    private static final int TICKS_PER_LEVEL = 1; // snappier rituals (user, 2026-08-04)

    /**
     * A blank target is a failed directive, not a search for block "".
     *
     * This is the second line of defence, not the first: the agent's binding
     * refuses a MINE with no target (action_binding._REQUIRED_FIELDS). On
     * 2026-11-22 a script got one past it, and here the null reached the
     * getTarget() -> toLowerCase() path and NPE'd in tick() on every server
     * tick. The agent fixes the cause; this keeps the mod's half of the
     * contract true even when something upstream does not.
     */
    private static void requireTarget(Directive directive) {
        String target = directive.getTarget();
        if (target == null || target.isBlank()) {
            throw new IllegalArgumentException(
                    "MINE requires a block id as its target; got " + target);
        }
    }

    @Override
    public void start(BotPlayer bot, Directive directive) {
        requireTarget(directive);
        this.directive = directive;
        this.targetBlock = directive.getTarget();
        this.targetCount = directive.getCount() > 0 ? directive.getCount() : 1;
        this.maxRadius = directive.getRadius();
        this.totalMined = 0;
        this.radiusIndex = 0;
        this.useColumnScan = false;
        this.emptyBreaks = 0;
        this.queryTriedRadius = -1;
        this.queryCompleteRadius = -1;
        this.queryCompleteTarget = null;
        progress.reset();

        // NOTE: no "already have enough" early-exit. L3 computes incremental
        // counts ("have 64, mine 36 more"), so ensure-ownership semantics
        // deadlocked topping up a stack (stronghold finding C1: bots pinned at
        // 64/100 forever). MINE count=N now always means "mine N more".
        String dropId = resolveDrop(targetBlock);
        if (dropId != null) {
            ServerPlayer player = bot.getPlayer();
            Item dropItem = BuiltInRegistries.ITEM.get(ResourceLocation.parse(dropId));
            if (dropItem != Items.AIR) {
                int owned = countInInventory(player, dropItem);
                progress.logEvent("Owned at start: " + owned + "x " + dropId
                        + " (mining " + targetCount + " more)");
            }
        }

        enterPhase(Phase.SEARCHING);
    }

    @Override
    public BehaviorResult tick(BotPlayer bot) {
        if (preCheckPassed) {
            return BehaviorResult.SUCCESS;
        }
        if (totalMined >= targetCount) {
            progress.logEvent("Target count reached: " + totalMined);
            return BehaviorResult.SUCCESS;
        }

        return switch (phase) {
            case SEARCHING -> tickSearching(bot);
            case EQUIPPING -> tickEquipping(bot);
            case PATHING -> tickPathing(bot);
            case MINING -> tickMining(bot);
            case CHANNELING -> tickChanneling(bot);
        };
    }

    /**
     * One tick's slice of a search scan: reads at most
     * {@link #BUDGET_BLOCK_READS_PER_TICK} positions from {@code cursor} and
     * returns how many it read. Both search call sites (the SEARCHING phase and
     * the inline batch-mining search) go through here, so the per-tick budget
     * is wired in one place and a test can pin it without a Minecraft world.
     */
    static int stepScan(BlockScanCursor cursor, BlockScanCursor.BlockVisitor visitor) {
        return cursor.step(BUDGET_BLOCK_READS_PER_TICK, visitor);
    }

    private static String resolveItemToOre(String search) {
        return switch (search) {
            case "lapis_lazuli" -> "lapis_ore";
            case "redstone" -> "redstone_ore";
            case "diamond" -> "diamond_ore";
            case "emerald" -> "emerald_ore";
            case "coal" -> "coal_ore";
            case "quartz" -> "nether_quartz_ore";
            case "raw_iron" -> "iron_ore";
            case "raw_gold" -> "gold_ore";
            case "raw_copper" -> "copper_ore";
            default -> null;
        };
    }

    private BehaviorResult tickSearching(BotPlayer bot) {
        ServerPlayer player = bot.getPlayer();
        ServerLevel level = player.serverLevel();
        BlockPos center = player.blockPosition();
        String search = targetBlock.toLowerCase();
        String stripped = search.contains(":") ? search.substring(search.indexOf(':') + 1) : search;
        String oreResolved = resolveItemToOre(stripped);
        if (oreResolved != null) search = oreResolved;

        // The search is split across ticks: each tick reads at most
        // BUDGET_BLOCK_READS_PER_TICK block states and keeps the cursor so the
        // next tick resumes at the same position. A scan that finishes without
        // a match alternates to the other scan kind and escalates exactly as the
        // unbudgeted search did.
        if (scanCursor == null) {
            scanIsColumn = !useColumnScan;
            useColumnScan = scanIsColumn;
            scanNearest = null;
            scanNearestDist = Double.MAX_VALUE;
            int radius = SEARCH_RADII[Math.min(radiusIndex, SEARCH_RADII.length - 1)];
            radius = Math.min(radius, maxRadius);
            // Coarse-to-fine query first, once per radius/target, on the shell
            // (radius) leg of the alternation. A hit is the nearest block within
            // the radius; no hit (or query unavailable, busy, 503) falls through
            // to the unchanged budgeted BlockScanCursor scan.
            if (!scanIsColumn && !queryTried(radius)) {
                BlockPos hit = tryWorldQuery(level, center, radius, search);
                if (hit != null) {
                    scanCursor = null;
                    queryTriedRadius = -1;
                    queryTriedTarget = null;
                    queryCompleteRadius = -1;
                    radiusIndex = 0;
                    targetPos = hit;
                    progress.logEvent("Found " + targetBlock + " at " + hit.toShortString() + " (world_query)");
                    enterPhase(Phase.EQUIPPING);
                    return BehaviorResult.RUNNING;
                }
            }
            scanCursor = scanIsColumn
                    ? BlockScanCursor.column(center.getX(), center.getY(), center.getZ(),
                            COLUMN_SCAN_RADIUS, level.getMinBuildHeight())
                    : BlockScanCursor.shell(center.getX(), center.getY(), center.getZ(),
                            radius, level.getMinBuildHeight(), level.getMaxBuildHeight());
        }

        // The query answered the current radius completely (every shell built and
        // loaded, no hit): the BlockScanCursor over the same radius has nothing to
        // add, so skip it and treat the leg as exhausted below.
        if (!scanIsColumn && queryProvedEmpty(Math.min(
                SEARCH_RADII[Math.min(radiusIndex, SEARCH_RADII.length - 1)], maxRadius))) {
            queryCompleteRadius = -1;
            queryCompleteTarget = null;
            exhaustShellLeg(bot, level);
            return BehaviorResult.RUNNING;
        }

        final String baseFinal = search.contains(":") ? search.substring(search.indexOf(':') + 1) : search;
        final String oreBase = baseFinal.endsWith("_ore") ? baseFinal.substring(0, baseFinal.length() - 4) : null;
        BlockScanCursor cursor = scanCursor;
        stepScan(cursor, (x, y, z) -> {
            BlockPos pos = new BlockPos(x, y, z);
            BlockState state = level.getBlockState(pos);
            if (state.isAir()) return false;
            String id = BuiltInRegistries.BLOCK.getKey(state.getBlock()).toString();
            if (!matchesBlock(id, baseFinal, oreBase)) return false;
            if (scanIsColumn) {
                columnScanResults.add(pos);
            }
            double dist = center.distSqr(pos);
            if (dist < scanNearestDist) {
                scanNearestDist = dist;
                scanNearest = pos;
            }
            return true;
        });

        if (scanNearest != null) {
            BlockPos nearest = scanNearest;
            scanCursor = null;
            scanNearest = null;
            radiusIndex = 0;
            targetPos = nearest;
            progress.logEvent("Found " + targetBlock + " at " + nearest.toShortString());
            enterPhase(Phase.EQUIPPING);
            return BehaviorResult.RUNNING;
        }

        if (!cursor.isExhausted()) {
            // Budget spent, scan incomplete: the next tick resumes here.
            return BehaviorResult.RUNNING;
        }

        scanCursor = null;
        if (scanIsColumn) {
            if (!columnScanResults.isEmpty()) {
                progress.logEvent("Column scan found " + columnScanResults.size() + " " + targetBlock
                        + " blocks below (r=" + COLUMN_SCAN_RADIUS + ")");
            }
            return BehaviorResult.RUNNING; // alternate to the shell scan next tick
        }

        // Shell scan finished with no match: escalate the radius, as the
        // unbudgeted search did on a shell miss. exhaustShellLeg enters
        // CHANNELING itself when the ladder is spent; the tick reports RUNNING.
        exhaustShellLeg(bot, level);
        return BehaviorResult.RUNNING;
    }

    /**
     * The shell leg for the current radius is exhausted (the scan finished with
     * no match, or the query proved the radius empty): escalate the radius, as
     * the unbudgeted search did, and channel when the ladder is spent.
     */
    private BehaviorResult exhaustShellLeg(BotPlayer bot, ServerLevel level) {
        int radius = SEARCH_RADII[Math.min(radiusIndex, SEARCH_RADII.length - 1)];
        radius = Math.min(radius, maxRadius);
        radiusIndex++;
        int nextRadius = radiusIndex < SEARCH_RADII.length
                ? Math.min(SEARCH_RADII[radiusIndex], maxRadius)
                : maxRadius;

        if (radiusIndex >= SEARCH_RADII.length || nextRadius <= radius) {
            progress.logEvent("Could not find " + targetBlock + " within " + radius + " blocks, channeling");
            bot.systemChat("Channeling " + targetBlock + " (not found in " + radius + "b)", "light_purple");
            return startChanneling(bot);
        }

        progress.logEvent("Expanding search to " + nextRadius + " blocks");
        return BehaviorResult.RUNNING;
    }

    public List<BlockPos> drainColumnScanResults() {
        List<BlockPos> results = new ArrayList<>(columnScanResults);
        columnScanResults.clear();
        return results;
    }

    private boolean queryTried(int radius) {
        return queryTriedRadius == radius && Objects.equals(queryTriedTarget, targetBlock);
    }

    /**
     * One coarse-to-fine query for the current radius (design §7): targets are
     * the searched block id (plus the deepslate ore variant for ore searches, and
     * nothing for the log family, which falls back to the scan). Returns the
     * nearest confirmed hit, or null when the query is unavailable, still
     * building, or found nothing — the caller then runs the existing scan.
     */
    /** The in-progress off-thread query (task 6.2 direct path): issued, answer read on a later tick. */
    private WorldQueryService.DirectQuery pendingQuery;
    private int pendingQueryRadius = -1;
    private List<String> pendingQueryTargets;

    private BlockPos tryWorldQuery(ServerLevel level, BlockPos center, int radius, String search) {
        String base = search.contains(":") ? search.substring(search.indexOf(':') + 1) : search;
        // The log family ("log"/"logs") names dozens of block ids: over the
        // route's 8-target limit, so it is left to the scan (design §7).
        List<String> targets = queryTargetsFor(base);
        if (targets.isEmpty()) return null;
        try {
            // Task 6.2 (design §12b): the direct path ISSUES the query and
            // returns at once (no in-tick wait, no 50 ms bound). The answer is
            // read on a later tick; meanwhile the caller keeps its scan
            // fallback (still in-progress → null → the scan runs).
            WorldQueryService.DirectQuery q = pendingQuery;
            if (q == null || pendingQueryRadius != radius || !targets.equals(pendingQueryTargets)) {
                // A new radius or target set: abandon the old walk and issue one.
                if (q != null) q.abandon();
                q = WorldQueryService.get().queryDirect(
                        level, center.getX(), center.getZ(), radius, targets.toArray(new String[0]));
                pendingQuery = q;
                pendingQueryRadius = radius;
                pendingQueryTargets = targets;
                return null; // in-progress: this tick's scan leg runs
            }
            CoarseQuery.Answer answer = q.answer();
            if (answer == null) return null; // still in-progress: the scan fallback continues
            // Settled: once per radius/target (matches the old "tried" mark).
            queryTriedRadius = radius;
            queryTriedTarget = targetBlock;
            pendingQuery = null;
            pendingQueryRadius = -1;
            pendingQueryTargets = null;
            QueryDecision d = decideQuery(answer, targets, base, pos ->
                    BuiltInRegistries.BLOCK.getKey(
                            level.getBlockState(pos).getBlock()).toString());
            if (d.hit() != null) {
                return new BlockPos(d.hit().x(), d.hit().y(), d.hit().z());
            }
            if (d.complete()) {
                queryCompleteRadius = radius;
                queryCompleteTarget = targetBlock;
            }
        } catch (Throwable t) {
            // Query unavailable (older/partial state, error): fall back to scan.
            return null;
        }
        return null;
    }

    /** The query targets for a searched base id: the id itself, plus the deepslate
     *  variant for an ore search (matchesBlock matches both). Empty for the log
     *  family (over the route's 8-target limit — left to the scan, design §7). */
    static List<String> queryTargetsFor(String base) {
        if (base.equals("log") || base.equals("logs")) return List.of();
        List<String> targets = new ArrayList<>(2);
        targets.add("minecraft:" + base);
        if (base.endsWith("_ore")) targets.add("minecraft:deepslate_" + base);
        return targets;
    }

    /** What a world-query answer means to the mine search: the confirmed nearest
     *  hit (or null), and whether the answer proved the extent empty (every shell
     *  built, loaded and without unloaded cubes — the scan can be skipped). */
    record QueryDecision(CoarseQuery.Hit hit, boolean complete) {}

    /**
     * Decide a mine-search query answer (design §7, spec "The search callers
     * use the query with a fallback"): the nearest hit over the asked targets,
     * re-verified against the live block id (defence in depth), and whether
     * the answer is complete (every shell built, loaded, no unloaded cubes —
     * only then does the query prove absence and skip the scan).
     */
    static QueryDecision decideQuery(CoarseQuery.Answer answer, List<String> targets, String base,
                                     java.util.function.Function<BlockPos, String> liveId) {
        if (answer == null || answer.targets() == null) return new QueryDecision(null, false);
        String oreBase = base.endsWith("_ore") ? base.substring(0, base.length() - 4) : null;
        CoarseQuery.Hit best = null;
        for (String t : targets) {
            CoarseQuery.TargetResult r = answer.targets().get(t);
            if (r == null || r.nearest() == null) continue;
            CoarseQuery.Hit hit = r.nearest();
            String id = liveId.apply(new BlockPos(hit.x(), hit.y(), hit.z()));
            if (!matchesBlock(id, base, oreBase)) continue;
            if (best == null || CoarseQuery.better(hit, best)) best = hit;
        }
        if (best != null) return new QueryDecision(best, false);
        // Run 13 §12h.3 (lead condition 10:23Z): a partial answer with no
        // confirmed hit is "not found yet", never "none in range" — it never
        // proves the extent empty (the caller keeps its scan fallback and
        // never records queryCompleteRadius).
        if (answer.partial()) return new QueryDecision(null, false);
        CoarseQuery.TargetResult first = answer.targets().get(targets.get(0));
        boolean complete = first != null && first.built();
        if (first != null) {
            for (CoarseQuery.ShellHit sh : first.shells()) {
                if (sh.pending() || !sh.built() || sh.unloaded() > 0) { complete = false; break; }
            }
        }
        return new QueryDecision(null, complete);
    }

    /**
     * Whether the query proved nothing of the target in the current radius
     * (every shell built and loaded, no hit): the BlockScanCursor scan over
     * the same radius has nothing to add, so the caller treats the leg as
     * exhausted and the ladder escalates as before.
     */
    private boolean queryProvedEmpty(int radius) {
        return queryCompleteRadius == radius && Objects.equals(queryCompleteTarget, targetBlock);
    }

    /**
     * Does {@code blockId} satisfy a search for {@code searchBase}?
     *
     * <p>Identity, not substring. The previous rule was
     * {@code blockId.contains(search)}, which made a search for {@code stone}
     * select {@code stone_bricks}: the bot mined its own wall, broke 16 blocks
     * that yield nothing to a hand, and reported {@code blocks_mined:16
     * items_collected:0} as SUCCESS (14x5 smoke, mine_stone).
     *
     * <p>Three rules, in order:
     * <ol>
     *   <li>Exact id — {@code stone} matches {@code stone} and nothing else.</li>
     *   <li>Ore variants — {@code iron_ore} matches {@code deepslate_iron_ore}
     *       and other slate prefixes. Deliberate, see "Ore Variant Matching".</li>
     *   <li>Log family — {@code log} matches {@code oak_log} and every other
     *       species, but NOT {@code log_...} names that are another block.</li>
     * </ol>
     * Anything else must match exactly, so {@code cobblestone} no longer
     * satisfies a search for {@code stone}.
     */
    static boolean matchesBlock(String blockId, String searchBase, String oreBase) {
        String id = bareId(blockId);
        String want = bareId(searchBase);

        if (id.equals(want)) return true;

        // Ore variants: "<variant>_<ore>" where <ore> is the searched base ore.
        // "iron_ore" -> "deepslate_iron_ore". Guarded to ore searches so a
        // short base like "stone" can never sweep in unrelated blocks.
        if (oreBase != null && id.endsWith(want) && !id.equals(want)) {
            String variantPrefix = id.substring(0, id.length() - want.length());
            if (variantPrefix.endsWith("_")) return true;
        }

        // Log family: "log" matches "<species>_log", and only that.
        if (want.equals("log") || want.equals("logs")) {
            return id.endsWith("_log") || id.equals("log");
        }

        return false;
    }

    /** Strip the namespace so {@code minecraft:stone} and {@code stone} compare equal. */
    private static String bareId(String id) {
        if (id == null || id.isEmpty()) return "";
        int colon = id.indexOf(':');
        return colon >= 0 ? id.substring(colon + 1) : id;
    }

    private BehaviorResult startChanneling(BotPlayer bot) {
        ServerPlayer player = bot.getPlayer();
        int remaining = targetCount - totalMined;

        // Resolve what item the block drops
        channelItemId = resolveDrop(targetBlock);
        if (channelItemId == null) {
            progress.setFailureReason("Cannot channel: unknown drop for " + targetBlock);
            return BehaviorResult.FAILED;
        }

        // Calculate XP cost using ConjureAction cost table logic
        channelXpCost = getConjureCost(channelItemId) * remaining;

        // Auto-meditate if not enough XP
        if (player.experienceLevel < channelXpCost) {
            int needed = channelXpCost - player.experienceLevel;
            player.giveExperienceLevels(needed);
            progress.logEvent("Meditated for " + needed + " XP levels");
        }

        channelTotal = remaining;
        channelTicks = Math.max(5, channelXpCost * TICKS_PER_LEVEL);
        enterPhase(Phase.CHANNELING);
        return BehaviorResult.RUNNING;
    }

    private BehaviorResult tickChanneling(BotPlayer bot) {
        ServerPlayer player = bot.getPlayer();
        ServerLevel level = player.serverLevel();
        Vec3 pos = player.position();

        // Particles every 3 ticks
        if (channelTicks % 3 == 0) {
            level.sendParticles(ParticleTypes.PORTAL,
                    pos.x, pos.y + 1.0, pos.z, 2, 0.8, 0.5, 0.8, 0.2);
            level.sendParticles(ParticleTypes.END_ROD,
                    pos.x, pos.y + 1.5, pos.z, 1, 0.3, 0.3, 0.3, 0.02);
        }

        channelTicks--;
        if (channelTicks > 0) return BehaviorResult.RUNNING;

        // Complete channeling
        Item item = BuiltInRegistries.ITEM.get(ResourceLocation.parse(channelItemId));
        if (item == Items.AIR) {
            progress.setFailureReason("Channel failed: invalid item " + channelItemId);
            return BehaviorResult.FAILED;
        }

        ItemStack stack = new ItemStack(item, channelTotal);
        player.giveExperienceLevels(-channelXpCost);
        bot.deliver(stack);
        totalMined += channelTotal;
        progress.increment("items_channeled", channelTotal);
        progress.logEvent("Channeled " + channelTotal + "x " + channelItemId
                + " (cost " + channelXpCost + " levels, vault-backed)");

        level.sendParticles(ParticleTypes.END_ROD,
                pos.x, pos.y + 1.0, pos.z, 15, 0.5, 0.8, 0.5, 0.1);
        level.playSound(null, player.blockPosition(),
                SoundEvents.ENDERMAN_TELEPORT, SoundSource.PLAYERS, 0.7f, 1.2f);

        bot.systemChat("Channeled " + channelTotal + "x " + channelItemId, "light_purple");
        return BehaviorResult.SUCCESS;
    }

    private BehaviorResult tickEquipping(BotPlayer bot) {
        ServerPlayer player = bot.getPlayer();
        ServerLevel level = player.serverLevel();
        BlockState state = level.getBlockState(targetPos);

        if (state.isAir()) {
            enterPhase(Phase.SEARCHING);
            return BehaviorResult.RUNNING;
        }

        int bestSlot = -1;
        float bestSpeed = 1.0f;
        for (int i = 0; i < player.getInventory().getContainerSize(); i++) {
            ItemStack stack = player.getInventory().getItem(i);
            if (stack.isEmpty()) continue;
            float speed = stack.getDestroySpeed(state);
            if (speed > bestSpeed) {
                bestSpeed = speed;
                bestSlot = i;
            }
        }

        if (bestSlot >= 0) {
            if (bestSlot >= 9) {
                bot.swapSlot(bestSlot, player.getInventory().selected);
            } else {
                player.getInventory().selected = bestSlot;
            }
        }

        enterPhase(Phase.PATHING);
        return BehaviorResult.RUNNING;
    }

    private BehaviorResult tickPathing(BotPlayer bot) {
        ServerPlayer player = bot.getPlayer();
        ServerLevel level = player.serverLevel();

        if (level.getBlockState(targetPos).isAir()) {
            enterPhase(Phase.SEARCHING);
            return BehaviorResult.RUNNING;
        }

        Vec3 target = Vec3.atCenterOf(targetPos);
        double dist = player.position().distanceTo(target);

        if (dist > MINE_REACH) {
            BlockPos adjacent = findStandingPos(level, targetPos);
            player.teleportTo(adjacent.getX() + 0.5, adjacent.getY(), adjacent.getZ() + 0.5);
        }

        bot.lookAt(targetPos.getX() + 0.5, targetPos.getY() + 0.5, targetPos.getZ() + 0.5);
        enterPhase(Phase.MINING);
        return BehaviorResult.RUNNING;
    }

    private BlockPos findStandingPos(ServerLevel level, BlockPos target) {
        // Try adjacent positions for existing air pockets
        BlockPos[] offsets = {
            target.north(), target.south(), target.east(), target.west(),
            target.above().north(), target.above().south(), target.above().east(), target.above().west(),
            target.above(2),
        };
        for (BlockPos pos : offsets) {
            if (level.getBlockState(pos).isAir() && level.getBlockState(pos.above()).isAir()) {
                return pos;
            }
        }
        // Underground ore — carve a 2-high standing pocket adjacent to the target
        BlockPos stand = target.above();
        level.destroyBlock(stand, false);
        level.destroyBlock(stand.above(), false);
        return stand;
    }

    private BehaviorResult tickMining(BotPlayer bot) {
        ServerPlayer player = bot.getPlayer();
        ServerLevel level = player.serverLevel();

        for (int i = 0; i < BLOCKS_PER_TICK; i++) {
            BlockState state = level.getBlockState(targetPos);

            if (state.isAir()) {
                enterPhase(Phase.SEARCHING);
                return BehaviorResult.RUNNING;
            }

            if (state.getDestroySpeed(level, targetPos) < 0) {
                progress.logEvent("Unbreakable block at " + targetPos.toShortString());
                enterPhase(Phase.SEARCHING);
                return BehaviorResult.RUNNING;
            }

            // Instant break: compute drops, deliver them, destroy block.
            // items_collected counts what was DELIVERED, not what was computed:
            // a break whose drops never reach the bot (no pickaxe on stone,
            // full inventory and no vault) must not read as a collected item.
            net.minecraft.world.level.block.entity.BlockEntity be =
                    state.hasBlockEntity() ? level.getBlockEntity(targetPos) : null;
            List<ItemStack> drops = Block.getDrops(state, level, targetPos, be, player, player.getMainHandItem());
            int gained = 0;
            for (ItemStack drop : drops) {
                int delivered = BotPlayer.deliverTo(player, drop);
                if (delivered <= 0) continue;
                progress.increment("items_collected", delivered);
                gained += delivered;
            }
            level.destroyBlock(targetPos, false, player);
            totalMined++;
            progress.increment("blocks_mined");

            if (gained == 0) {
                // Broke a block and got nothing from it. Keep mining other
                // candidates, but never let this read as progress toward the
                // requested count — otherwise the directive "succeeds" having
                // collected zero and the gather criterion is met by nothing.
                emptyBreaks++;
                if (emptyBreaks >= EMPTY_BREAKS_BEFORE_FAIL) {
                    progress.setFailureReason("Mined " + emptyBreaks + "x " + targetBlock
                            + " but gained no items: the bot lacks a tool that can harvest it");
                    return BehaviorResult.FAILED;
                }
            } else {
                emptyBreaks = 0;
            }

            if (totalMined >= targetCount) {
                progress.logEvent("Target count reached: " + totalMined);
                return BehaviorResult.SUCCESS;
            }

            // Search for the next block inline for batch mining, spending at
            // most one tick's budget. If the scan is not finished (or found
            // nothing) the SEARCHING phase resumes the same cursor next tick.
            String search = targetBlock.toLowerCase();
            BlockPos next = searchBudgeted(level, player.blockPosition(), search);
            if (next == null) {
                enterPhase(Phase.SEARCHING);
                return BehaviorResult.RUNNING;
            }
            targetPos = next;

            // Teleport if needed
            if (player.position().distanceTo(Vec3.atCenterOf(targetPos)) > MINE_REACH) {
                BlockPos adjacent = findStandingPos(level, targetPos);
                player.teleportTo(adjacent.getX() + 0.5, adjacent.getY(), adjacent.getZ() + 0.5);
            }
        }
        return BehaviorResult.RUNNING;
    }

    /**
     * One tick-budgeted shell-scan step for the inline batch-mining search.
     * Returns the nearest match found within this step, or null when the
     * budget ran out or no match was found (caller moves to SEARCHING, which
     * resumes the same cursor).
     */
    private BlockPos searchBudgeted(ServerLevel level, BlockPos center, String search) {
        String stripped = search.contains(":") ? search.substring(search.indexOf(':') + 1) : search;
        String oreResolved = resolveItemToOre(stripped);
        if (oreResolved != null) search = oreResolved;

        if (scanCursor == null || scanIsColumn) {
            int radius = SEARCH_RADII[Math.min(radiusIndex, SEARCH_RADII.length - 1)];
            radius = Math.min(radius, maxRadius);
            scanCursor = BlockScanCursor.shell(center.getX(), center.getY(), center.getZ(),
                    radius, level.getMinBuildHeight(), level.getMaxBuildHeight());
            scanIsColumn = false;
            scanNearest = null;
            scanNearestDist = Double.MAX_VALUE;
        }

        final String searchBase = search.contains(":") ? search.substring(search.indexOf(':') + 1) : search;
        final String oreBase = searchBase.endsWith("_ore") ? searchBase.substring(0, searchBase.length() - 4) : null;
        final BlockPos centerPos = center;
        BlockScanCursor cursor = scanCursor;
        stepScan(cursor, (x, y, z) -> {
            BlockPos pos = new BlockPos(x, y, z);
            BlockState state = level.getBlockState(pos);
            if (state.isAir()) return false;
            String id = BuiltInRegistries.BLOCK.getKey(state.getBlock()).toString();
            if (!matchesBlock(id, searchBase, oreBase)) return false;
            double dist = centerPos.distSqr(pos);
            if (dist < scanNearestDist) {
                scanNearestDist = dist;
                scanNearest = pos;
            }
            return true;
        });

        BlockPos found = scanNearest;
        scanNearest = null;
        if (found != null || cursor.isExhausted()) {
            // Found, or the whole shell was swept with no match: the next
            // step starts a fresh scan. Otherwise keep the cursor so the
            // SEARCHING phase resumes at the same position next tick.
            scanCursor = null;
        }
        return found;
    }

    private int countInInventory(ServerPlayer player, Item item) {
        int total = 0;
        for (int i = 0; i < 36; i++) {
            ItemStack s = player.getInventory().getItem(i);
            if (!s.isEmpty() && s.is(item)) {
                total += s.getCount();
            }
        }
        return total;
    }

    /**
     * Resolve what item a block drops (simplified mapping for common ores/blocks).
     * Public so {@code SkillOutputResolver} composes the drop table this
     * behavior enforces at runtime — no re-encoding.
     */
    public static String resolveDrop(String blockTarget) {
        String t = blockTarget.toLowerCase();
        String stripped = t.contains(":") ? t.substring(t.indexOf(':') + 1) : t;
        if (t.contains("iron_ore")) return "minecraft:raw_iron";
        if (t.contains("gold_ore")) return "minecraft:raw_gold";
        if (t.contains("copper_ore")) return "minecraft:raw_copper";
        if (t.contains("coal_ore")) return "minecraft:coal";
        if (t.contains("diamond_ore")) return "minecraft:diamond";
        if (t.contains("emerald_ore")) return "minecraft:emerald";
        if (t.contains("lapis_ore")) return "minecraft:lapis_lazuli";
        if (t.contains("redstone_ore")) return "minecraft:redstone";
        if (t.contains("quartz_ore")) return "minecraft:quartz";
        if (t.contains("ancient_debris")) return "minecraft:ancient_debris";
        if (t.contains("log")) return "minecraft:" + (t.contains(":") ? t.split(":")[1] : "oak_log");
        if (t.contains("cobblestone")) return "minecraft:cobblestone";
        if (stripped.equals("stone")) return "minecraft:cobblestone";
        if (stripped.equals("sand") || stripped.equals("red_sand")) return "minecraft:sand";
        if (stripped.equals("gravel")) return "minecraft:gravel";
        if (stripped.equals("dirt")) return "minecraft:dirt";
        if (stripped.equals("clay")) return "minecraft:clay_ball";
        if (t.contains("obsidian")) return "minecraft:obsidian";
        // Generic fallback: try minecraft:<target> as item
        String id = t.contains(":") ? t : "minecraft:" + t;
        try {
            Item item = BuiltInRegistries.ITEM.get(ResourceLocation.parse(id));
            if (item != Items.AIR) return id;
        } catch (Exception ignored) {}
        return null;
    }

    private int getConjureCost(String itemId) {
        // Mirror ConjureAction cost table
        return switch (itemId) {
            case "minecraft:dirt", "minecraft:cobblestone", "minecraft:sand",
                 "minecraft:gravel", "minecraft:clay_ball", "minecraft:oak_log",
                 "minecraft:spruce_log", "minecraft:birch_log", "minecraft:jungle_log",
                 "minecraft:acacia_log", "minecraft:dark_oak_log" -> 1;
            case "minecraft:coal", "minecraft:raw_copper" -> 2;
            case "minecraft:raw_iron", "minecraft:raw_gold", "minecraft:lapis_lazuli",
                 "minecraft:redstone", "minecraft:quartz" -> 3;
            case "minecraft:emerald" -> 5;
            case "minecraft:diamond" -> 15;
            case "minecraft:ancient_debris" -> 25;
            case "minecraft:obsidian" -> 4;
            default -> 8;
        };
    }

    private void enterPhase(Phase newPhase) {
        this.phase = newPhase;
        progress.setPhase(newPhase.name().toLowerCase());
    }

    @Override
    public String describeState() {
        return switch (phase) {
            case SEARCHING -> "Searching for " + targetBlock + " (radius " + SEARCH_RADII[Math.min(radiusIndex, SEARCH_RADII.length - 1)] + ")";
            case EQUIPPING -> "Equipping tool";
            case PATHING -> "Teleporting to " + (targetPos != null ? targetPos.toShortString() : "target");
            case MINING -> "Mining " + targetBlock + " (" + totalMined + "/" + targetCount + ")";
            case CHANNELING -> "Channeling " + channelItemId + " (" + channelTicks / 20 + "s)";
        };
    }

    @Override
    public ProgressReport getProgress() {
        return progress;
    }

    @Override
    public void stop() {
        targetPos = null;
        phase = Phase.SEARCHING;
        columnScanResults.clear();
    }
}

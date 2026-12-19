package com.sigmastrain.aiplayermod.brain.behavior;

import com.sigmastrain.aiplayermod.AIPlayerMod;
import com.sigmastrain.aiplayermod.bot.BotPlayer;
import com.sigmastrain.aiplayermod.brain.BehaviorResult;
import com.sigmastrain.aiplayermod.brain.Directive;
import com.sigmastrain.aiplayermod.brain.ProgressReport;
import com.sigmastrain.aiplayermod.worldquery.CoarseQuery;
import com.sigmastrain.aiplayermod.worldquery.ShellGeometry;
import com.sigmastrain.aiplayermod.worldquery.WorldQueryService;
import net.minecraft.core.BlockPos;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.world.entity.Entity;
import net.minecraft.world.entity.LivingEntity;
import net.minecraft.world.entity.MoverType;
import net.minecraft.world.phys.AABB;
import net.minecraft.world.phys.Vec3;

import java.util.*;

/**
 * L1 Wide Search behavior — coordinated expanding-cube search across multiple bots.
 *
 * The cube is divided into a grid of cells (CELL_SIZE x CELL_SIZE in XZ).
 * Cells are assigned round-robin across bots, creating an interleaved checkerboard pattern.
 * Each bot paths to its next cell, scans the full Y column, then moves on.
 * The cube expands in shells until the target is found or max radius is reached.
 *
 * L3 composable: an LLM issues WIDE_SEARCH to N bots with bot_index 0..N-1.
 */
public class WideSearchBehavior implements Behavior {
    private enum Phase {
        PATHING_TO_CELL, SCANNING_CELL, FOUND_PATHING, EXPANDING, DONE
    }

    private final ProgressReport progress = new ProgressReport();

    private Phase phase;
    private String searchTarget;
    private String searchType;
    private int botIndex;
    private int botCount;
    private BlockPos center;
    /** The shell radii this search will actually sweep, in order. Built once at
     *  start() from the caller-supplied radius: the supplied radius itself
     *  (clamped to [1, MAX_RADIUS]) first, then every ladder value strictly
     *  greater than it, up to the ceiling. */
    private int[] shellRadii;

    private static final int[] SHELL_RADII = {32, 64, 128, 256, 512, 1024};
    private static final int CELL_SIZE = 16;
    /** Ceiling for a caller-supplied radius. Unlike AreaLootBehavior — whose
     *  MAX_RADIUS is 64 because a loot cube grows in all three dimensions — a
     *  wide search exists to reach the far shells, so the ceiling is the last
     *  shell rather than a small constant. */
    private static final int MAX_RADIUS = SHELL_RADII[SHELL_RADII.length - 1];
    /**
     * The radius an unconfigured search stops at. Preserved from before
     * radius handling existed: 512, not the 1024 ceiling.
     */
    static final int DEFAULT_RADIUS = 512;
    /** Radius the current shell was actually clamped to. The unclamped
     *  SHELL_RADII entry is not what the bot searched, so the failure message
     *  must use this instead. */
    private int currentRadius;
    private int shellIndex;

    // Cell grid for current shell
    private List<int[]> myCells;
    private int cellIdx;

    // Current cell scan state
    private int cellOriginX, cellOriginZ;
    private int scanX, scanZ, scanY;
    private boolean cellScanDone;

    private BlockPos foundPos;
    private String foundId;
    /** The bot this search runs for (set in start); used by the world-query shell short-cut. */
    private BotPlayer searchBot;

    // Movement
    private Vec3 moveTarget;
    private double yVelocity;
    private int ticksStuck;
    private Vec3 lastPos;

    private static final int BLOCKS_PER_TICK = 2048;
    private static final double SPRINT_SPEED = 0.4;
    private static final double FLY_SPEED = 0.8;
    private static final double GRAVITY = 0.08;
    private static final double JUMP_VELOCITY = 0.42;
    private static final int NAV_TIMEOUT = 600;
    private int navTicks;

    @Override
    public void start(BotPlayer bot, Directive directive) {
        progress.reset();
        searchBot = bot;

        searchTarget = directive.getTarget();
        if (searchTarget == null || searchTarget.isBlank()) {
            progress.setFailureReason("No search target specified");
            phase = Phase.DONE;
            return;
        }

        Map<String, String> extra = directive.getExtra();
        searchType = extra.getOrDefault("search_type", "block");
        botIndex = parseIntOr(extra.get("bot_index"), 0);
        botCount = parseIntOr(extra.get("bot_count"), 1);
        // The caller-supplied radius is the STARTING shell, not a ceiling:
        // the first shell is that radius, and escalation continues through
        // the ladder values above it up to the default ceiling (or is a
        // single shell when the supplied radius is at or above it). See
        // shellSequence(). extra.radius wins over the top-level field because
        // the skill surface teaches extra for AREA_LOOT and the model reuses
        // that shape here; the top-level field stays supported for direct API
        // callers. Absent means the wide_search tool's default extra.radius
        // (512), a single 512 shell.
        int startRadius = resolveStartRadius(extra.get("radius"), directive.getRadius());
        shellRadii = shellSequence(startRadius);

        if (directive.hasLocation()) {
            center = new BlockPos((int) directive.getX(), (int) directive.getY(), (int) directive.getZ());
        } else {
            center = bot.getPlayer().blockPosition();
        }

        shellIndex = 0;
        yVelocity = 0;
        ticksStuck = 0;
        lastPos = null;
        foundPos = null;
        foundId = null;

        progress.logEvent("Wide search: target=" + searchTarget + " type=" + searchType
                + " center=" + center.toShortString() + " bot " + (botIndex + 1) + "/" + botCount
                + " cell_size=" + CELL_SIZE);
        bot.systemChat("Search: " + searchTarget + " [bot " + (botIndex + 1) + "/" + botCount + "]", "aqua");

        beginShell();
    }

    private void beginShell() {
        int radius = shellRadii[Math.min(shellIndex, shellRadii.length - 1)];
        currentRadius = radius;

        // Coarse-to-fine query for this shell (design §7): one call replaces
        // the cell round-robin. Entity searches keep the entity scan. On a hit
        // the bot paths to the block exactly as today; on none it escalates;
        // when the query cannot answer (unavailable, error, pending cubes, more
        // candidates than the route's 8-target limit) the existing cell scan
        // runs unchanged as the fallback.
        if (!"entity".equalsIgnoreCase(searchType)) {
            ShellOutcome q = tryShellQuery(radius);
            switch (q.kind) {
                case HIT -> {
                    onFound(searchBot, q.pos, q.id);
                    return;
                }
                case NONE_CLEAN -> {
                    progress.logEvent("Shell " + (shellIndex + 1) + ": radius=" + radius
                            + " world_query none (" + q.loadedCubes + " loaded cubes, 0 unloaded)");
                    phase = Phase.EXPANDING;
                    progress.setPhase("expanding");
                    return;
                }
                case NONE_UNLOADED -> {
                    String report = "no target found in " + q.loadedCubes + " loaded cubes ("
                            + q.unloadedCubes + " unloaded"
                            + (q.unloadedMixed > 0 ? ", " + q.unloadedMixed + " mixed" : "") + ")";
                    progress.logEvent("Shell " + (shellIndex + 1) + ": radius=" + radius + " " + report);
                    progress.putResult("unloaded_report", report);
                    progress.putResult("unloaded_cells", q.unloadedCubes);
                    phase = Phase.EXPANDING;
                    progress.setPhase("expanding");
                    return;
                }
                default -> { /* FALLBACK: run the existing cell scan below */ }
            }
        }

        // Build cell grid and assign round-robin
        List<int[]> allCells = cellsFor(center.getX(), center.getZ(), radius);

        myCells = new ArrayList<>();
        for (int i = botIndex; i < allCells.size(); i += botCount) {
            myCells.add(allCells.get(i));
        }

        cellIdx = 0;
        progress.logEvent("Shell " + (shellIndex + 1) + ": radius=" + radius
                + " total_cells=" + allCells.size() + " my_cells=" + myCells.size());

        if (myCells.isEmpty()) {
            phase = Phase.EXPANDING;
            progress.setPhase("expanding");
            return;
        }

        startNextCell();
    }


    /**
     * The 16-block cell origins a shell of {@code radius} around
     * {@code (centerX, centerZ)} sweeps: one column per cell origin along x,
     * then along z, exactly as {@link #beginShell()} lays them out. Each cell
     * covers {@code CELL_SIZE x CELL_SIZE} blocks from its origin; the grid
     * spans (2*radius + 1) blocks on a side rounded up to whole cells.
     */
    static List<int[]> cellsFor(int centerX, int centerZ, int radius) {
        int minX = centerX - radius;
        int maxX = centerX + radius;
        int minZ = centerZ - radius;
        int maxZ = centerZ + radius;
        List<int[]> allCells = new ArrayList<>();
        for (int cx = minX; cx <= maxX; cx += CELL_SIZE) {
            for (int cz = minZ; cz <= maxZ; cz += CELL_SIZE) {
                allCells.add(new int[]{cx, cz});
            }
        }
        return allCells;
    }

    private void startNextCell() {
        if (cellIdx >= myCells.size()) {
            phase = Phase.EXPANDING;
            progress.setPhase("expanding");
            return;
        }

        int[] cell = myCells.get(cellIdx);
        cellOriginX = cell[0];
        cellOriginZ = cell[1];
        scanX = cellOriginX;
        scanZ = cellOriginZ;
        scanY = -9999;
        cellScanDone = false;

        moveTarget = new Vec3(cellOriginX + CELL_SIZE / 2.0, center.getY(), cellOriginZ + CELL_SIZE / 2.0);
        navTicks = 0;
        phase = Phase.PATHING_TO_CELL;
        progress.setPhase("pathing_to_cell");
    }

    @Override
    public BehaviorResult tick(BotPlayer bot) {
        if (phase == Phase.DONE) {
            if (foundPos != null) return BehaviorResult.SUCCESS;
            return progress.toMap().containsKey("failure_reason")
                    ? BehaviorResult.FAILED : BehaviorResult.SUCCESS;
        }

        return switch (phase) {
            case PATHING_TO_CELL -> tickPathingToCell(bot);
            case SCANNING_CELL -> tickScanningCell(bot);
            case FOUND_PATHING -> tickFoundPathing(bot);
            case EXPANDING -> tickExpanding(bot);
            default -> BehaviorResult.RUNNING;
        };
    }

    private BehaviorResult tickPathingToCell(BotPlayer bot) {
        ServerPlayer player = bot.getPlayer();
        Vec3 pos = player.position();
        double dist = pos.distanceTo(moveTarget);
        navTicks++;

        if (dist < 12.0 || navTicks > NAV_TIMEOUT) {
            phase = Phase.SCANNING_CELL;
            progress.setPhase("scanning_cell");
            return BehaviorResult.RUNNING;
        }

        moveToward(bot, player, moveTarget, dist);
        return BehaviorResult.RUNNING;
    }

    private static final Set<String> NOTABLE_BLOCKS = Set.of(
            "ore", "chest", "barrel", "spawner", "ancient_debris", "obsidian",
            "diamond", "emerald", "lapis", "redstone", "gold", "iron",
            "amethyst", "sculk_sensor", "sculk_shrieker", "end_portal_frame"
    );

    private static boolean isNotable(String blockId) {
        String stripped = blockId.contains(":") ? blockId.substring(blockId.indexOf(':') + 1) : blockId;
        for (String keyword : NOTABLE_BLOCKS) {
            if (stripped.contains(keyword)) return true;
        }
        return false;
    }

    private BehaviorResult tickScanningCell(BotPlayer bot) {
        ServerPlayer player = bot.getPlayer();
        ServerLevel level = player.serverLevel();

        if ("entity".equalsIgnoreCase(searchType)) {
            return tickEntityScan(bot, player, level);
        }

        int minY = level.getMinBuildHeight();
        int maxY = level.getMaxBuildHeight();

        if (scanY == -9999) {
            scanX = cellOriginX;
            scanZ = cellOriginZ;
            scanY = minY;
        }

        int cellEndX = cellOriginX + CELL_SIZE;
        int cellEndZ = cellOriginZ + CELL_SIZE;
        int blocksThisTick = 0;

        while (blocksThisTick < BLOCKS_PER_TICK && !cellScanDone) {
            BlockPos pos = new BlockPos(scanX, scanY, scanZ);

            if (!level.getBlockState(pos).isAir()) {
                String blockId = BuiltInRegistries.BLOCK.getKey(level.getBlockState(pos).getBlock()).toString();

                if (isNotable(blockId)) {
                    progress.recordBlock(pos.getX(), pos.getY(), pos.getZ(), blockId);
                    progress.increment("notable_blocks");
                }

                if (fuzzyMatch(blockId, searchTarget)) {
                    onFound(bot, pos, blockId);
                    return BehaviorResult.RUNNING;
                }
            }

            blocksThisTick++;
            progress.increment("blocks_scanned");

            scanY++;
            if (scanY > maxY) {
                scanY = minY;
                scanZ++;
                if (scanZ >= cellEndZ) {
                    scanZ = cellOriginZ;
                    scanX++;
                    if (scanX >= cellEndX) {
                        cellScanDone = true;
                    }
                }
            }
        }

        if (cellScanDone) {
            cellIdx++;
            progress.increment("cells_completed");
            startNextCell();
        }

        return BehaviorResult.RUNNING;
    }

    private BehaviorResult tickEntityScan(BotPlayer bot, ServerPlayer player, ServerLevel level) {
        double r = currentShellRadius();
        AABB searchBox = new AABB(
                cellOriginX, center.getY() - r, cellOriginZ,
                cellOriginX + CELL_SIZE, center.getY() + r, cellOriginZ + CELL_SIZE);

        for (Entity entity : level.getEntities(player, searchBox)) {
            if (!(entity instanceof LivingEntity le)) continue;
            if (!le.isAlive()) continue;
            if (entity instanceof ServerPlayer) continue;

            String typeId = entity.getType().toShortString().toLowerCase();
            String name = entity.getName().getString().toLowerCase();

            if (fuzzyMatch(typeId, searchTarget) || fuzzyMatch(name, searchTarget)) {
                BlockPos ePos = entity.blockPosition();
                onFound(bot, ePos, typeId + " '" + name + "'");
                return BehaviorResult.RUNNING;
            }
        }

        progress.increment("entity_scans");
        cellIdx++;
        progress.increment("cells_completed");
        startNextCell();
        return BehaviorResult.RUNNING;
    }

    private void onFound(BotPlayer bot, BlockPos pos, String id) {
        foundPos = pos;
        foundId = id;
        progress.logEvent("FOUND: " + id + " at " + pos.toShortString());
        progress.increment("targets_found");
        bot.systemChat("Found " + id + " at " + pos.toShortString(), "green");

        moveTarget = Vec3.atCenterOf(pos);
        navTicks = 0;
        phase = Phase.FOUND_PATHING;
        progress.setPhase("found_pathing");
    }

    /**
     * Outcome of the world query for the current shell (design §7).
     * <ul>
     *   <li>{@code HIT}: the query answered the shell's extent and found the
     *       nearest target; path to it as today.</li>
     *   <li>{@code NONE_CLEAN}: answered, no hit, {@code unloaded == 0} — the
     *       target is absent over the loaded extent; escalate.</li>
     *   <li>{@code NONE_UNLOADED}: answered, no hit, some cubes unloaded
     *       (unknown, not absent); escalate with the counts reported.</li>
     *   <li>{@code FALLBACK}: the query could not answer (unavailable, error,
     *       pending cubes, no candidate ids or more than the 8-target limit):
     *       the existing cell scan runs unchanged.</li>
     * </ul>
     */
    private static final class ShellOutcome {
        enum Kind { HIT, NONE_CLEAN, NONE_UNLOADED, FALLBACK }
        final Kind kind;
        final BlockPos pos;
        final String id;
        final int loadedCubes;
        final long unloadedCubes;
        final long unloadedMixed;

        private ShellOutcome(Kind kind, BlockPos pos, String id, int loadedCubes,
                             long unloadedCubes, long unloadedMixed) {
            this.kind = kind;
            this.pos = pos;
            this.id = id;
            this.loadedCubes = loadedCubes;
            this.unloadedCubes = unloadedCubes;
            this.unloadedMixed = unloadedMixed;
        }

        static ShellOutcome fallback() {
            return new ShellOutcome(Kind.FALLBACK, null, null, 0, 0, 0);
        }

        static ShellOutcome hit(BlockPos pos, String id) {
            return new ShellOutcome(Kind.HIT, pos, id, 0, 0, 0);
        }

        static ShellOutcome none(boolean clean, int loaded, long unloaded, long mixed) {
            return new ShellOutcome(clean ? Kind.NONE_CLEAN : Kind.NONE_UNLOADED,
                    null, null, loaded, unloaded, mixed);
        }
    }

    /**
     * One coarse-to-fine query for the current shell's extent (design §7,
     * spec "The search callers use the query with a fallback").
     *
     * <p>Targets are the registered block ids that {@link #fuzzyMatch}
     * accepts for {@code searchTarget} — the exact set the cell scan matches —
     * capped at the route's 8-target limit: an empty set (no block id can
     * match, e.g. an entity-style target) or more than 8 candidates is not a
     * query case and the existing cell scan runs.
     *
     * <p>The call is made with the current shell radius ({@code radius}); the
     * answer covers the ladder from that radius upward (one call, not one per
     * shell). A hit in any shell of that extent is the nearest one overall;
     * the caller gets the hit shell from {@code nearest.shell()}. When no
     * target is in the extent the shell counts come from the shell records:
     * a shell not yet built (pending) means the query cannot answer, so the
     * cell scan runs; otherwise {@code unloaded} is summed over the shells
     * from this radius up.
     */
    private ShellOutcome tryShellQuery(int radius) {
        if (searchBot == null) return ShellOutcome.fallback();
        try {
            ServerLevel level = searchBot.getPlayer().serverLevel();
            List<String> targets = new ArrayList<>();
            for (var entry : BuiltInRegistries.BLOCK.entrySet()) {
                String id = entry.getKey().location().toString();
                if (fuzzyMatch(id, searchTarget)) {
                    targets.add(id);
                    if (targets.size() > 8) return ShellOutcome.fallback(); // over the route limit
                }
            }
            if (targets.isEmpty()) return ShellOutcome.fallback();
            CoarseQuery.Answer answer = WorldQueryService.get().query(
                    level, center.getX(), center.getZ(), radius, targets.toArray(new String[0]));

            // The nearest hit across the targets and the shells of the extent.
            CoarseQuery.Hit best = null;
            String bestId = null;
            for (String t : targets) {
                CoarseQuery.TargetResult r = answer.targets().get(t);
                if (r == null) continue;
                CoarseQuery.Hit hit = r.nearest();
                if (hit == null) continue;
                if (best == null || betterHit(hit, best)) {
                    best = hit;
                    bestId = t;
                }
            }
            if (best != null) {
                BlockPos pos = new BlockPos(best.x(), best.y(), best.z());
                String id = BuiltInRegistries.BLOCK.getKey(level.getBlockState(pos).getBlock()).toString();
                if (!fuzzyMatch(id, searchTarget)) return ShellOutcome.fallback();
                progress.logEvent("Shell " + (shellIndex + 1) + ": radius=" + radius
                        + " world_query hit in shell " + best.shell());
                return ShellOutcome.hit(pos, id);
            }

            // No hit: aggregate the shell records for the shells this call covered
            // (the ladder from radius up). The first target's records name the
            // shells; counts are identical across targets.
            CoarseQuery.TargetResult first = answer.targets().get(targets.get(0));
            if (first == null) return ShellOutcome.fallback();
            int loadedCubes = 0;
            long unloadedCubes = 0;
            long unloadedMixed = 0;
            int[] seq = ShellGeometry.shellSequence(radius);
            for (int i = 0; i < seq.length; i++) {
                int shRadius = seq[i];
                CoarseQuery.ShellHit sh = null;
                for (CoarseQuery.ShellHit s : first.shells()) {
                    if (s.radius() == shRadius) { sh = s; break; }
                }
                if (sh == null) return ShellOutcome.fallback();
                if (shRadius < radius) continue;
                // Not built yet: the query did not answer for this shell, so it
                // cannot prove absence. Fall back to the cell scan (the old path,
                // which never claims absence) rather than treating the shell as clear.
                if (sh.pending() || !sh.built()) return ShellOutcome.fallback();
                unloadedCubes += sh.unloaded();
                unloadedMixed += sh.unloadedMixed();
                int prev = i > 0 ? seq[i - 1] : 0;
                int ringCubes = ShellGeometry.ringCubes(shRadius, prev);
                loadedCubes += Math.max(0, ringCubes - sh.unloaded() + sh.unloadedMixed());
            }
            if (unloadedCubes == 0) {
                return ShellOutcome.none(true, loadedCubes, 0, 0);
            }
            return ShellOutcome.none(false, loadedCubes, unloadedCubes, unloadedMixed);
        } catch (Throwable t) {
            return ShellOutcome.fallback();
        }
    }

    /** Distance, then lower x, then lower z, then lower y (design §5.2, same as CoarseQuery). */
    static boolean betterHit(CoarseQuery.Hit a, CoarseQuery.Hit b) {
        if (a == null) return false;
        if (b == null) return true;
        if (a.dist() != b.dist()) return a.dist() < b.dist();
        if (a.x() != b.x()) return a.x() < b.x();
        if (a.z() != b.z()) return a.z() < b.z();
        return a.y() < b.y();
    }

    private BehaviorResult tickFoundPathing(BotPlayer bot) {
        ServerPlayer player = bot.getPlayer();
        Vec3 pos = player.position();
        double dist = pos.distanceTo(moveTarget);
        navTicks++;

        if (dist < 4.0 || navTicks > NAV_TIMEOUT) {
            progress.logEvent("Arrived at target: " + foundId);
            phase = Phase.DONE;
            progress.setPhase("done");
            return BehaviorResult.SUCCESS;
        }

        moveToward(bot, player, moveTarget, dist);
        return BehaviorResult.RUNNING;
    }

    private BehaviorResult tickExpanding(BotPlayer bot) {
        int nextIndex = shellIndex + 1;
        // The escalation-terminates test is taken on the radii actually
        // searched: the sequence is strictly increasing by construction, so
        // we are done when there is no next entry or it is not larger.
        if (nextIndex >= shellRadii.length || shellRadii[nextIndex] <= currentRadius) {
            // Report what was actually searched — the radius of the last
            // shell that ran (currentRadius), never an unsearched ladder value.
            int searchedRadius = Math.max(currentRadius, 0);
            progress.logEvent("Search exhausted at radius " + searchedRadius + " — target not found");
            progress.setFailureReason("Target '" + searchTarget + "' not found within " + searchedRadius + " blocks");
            bot.systemChat("Search failed: " + searchTarget + " not found", "red");
            phase = Phase.DONE;
            return BehaviorResult.FAILED;
        }

        shellIndex = nextIndex;
        int nextRadius = shellRadii[shellIndex];
        progress.logEvent("Expanding to shell " + (shellIndex + 1) + " radius=" + nextRadius);
        beginShell();
        return BehaviorResult.RUNNING;
    }

    private int currentShellRadius() {
        return shellRadii[Math.min(shellIndex, shellRadii.length - 1)];
    }

    /**
     * Resolve the caller-supplied starting radius from the two places a caller
     * can put it. {@code extraRadius} (the skill/script surface) wins when
     * present and parseable; {@code topLevelRadius} (the direct API field) is
     * the fallback. The result is clamped to [1, MAX_RADIUS].
     *
     * <p>A zero or negative value means "unset" on both surfaces — Directive's
     * builder default is 256 and the HTTP layer only records a radius when it
     * is positive — so a non-positive input falls back to the first ladder
     * value (32, {@code SHELL_RADII[0]}). That path is an implementation
     * fallback for direct callers; no shipped surface sends a non-positive
     * radius (the wide_search tool always sends extra.radius).
     */
    static int resolveStartRadius(String extraRadius, int topLevelRadius) {
        int requested = topLevelRadius;
        if (extraRadius != null) {
            try {
                int parsed = Integer.parseInt(extraRadius.trim());
                if (parsed > 0) requested = parsed;
            } catch (NumberFormatException ignored) {
                // Unparseable extra falls back to the top-level field.
            }
        }
        if (requested <= 0) requested = SHELL_RADII[0];
        return Math.max(1, Math.min(requested, MAX_RADIUS));
    }

    /**
     * The shells a search starting at {@code startRadius} will sweep, in order.
     *
     * <p>The supplied radius is the STARTING radius, not a ceiling. The first
     * shell is {@code startRadius} itself (clamped to [1, MAX_RADIUS]), then
     * every ladder value strictly greater than it up to a ceiling equal to the
     * supplied radius when it is above the default ceiling, else the default
     * ceiling (512):
     * <ul>
     *   <li>start 16  → 16, 32, 64, 128, 256, 512</li>
     *   <li>start 64  → 64, 128, 256, 512</li>
     *   <li>start 512 → 512 (one shell)</li>
     *   <li>start 1024 → 1024 (one shell; at MAX_RADIUS there is no ladder above)</li>
     * </ul>
     * A supplied radius below 512 escalates at most to 512; a supplied radius
     * at or above 512 is its own single shell. The sequence strictly increases
     * so the escalation loop always terminates.
     */
    static int[] shellSequence(int startRadius) {
        int start = Math.max(1, Math.min(startRadius, MAX_RADIUS));
        int ceiling = Math.min(start >= DEFAULT_RADIUS ? start : DEFAULT_RADIUS, MAX_RADIUS);
        int[] buf = new int[SHELL_RADII.length + 1];
        int n = 0;
        buf[n++] = start;
        for (int ladder : SHELL_RADII) {
            if (ladder > start && ladder <= ceiling) {
                buf[n++] = ladder;
            }
        }
        return Arrays.copyOf(buf, n);
    }

    static boolean fuzzyMatch(String candidate, String query) {
        String c = candidate.toLowerCase();
        String q = query.toLowerCase();

        if (c.equals(q) || c.contains(q)) return true;

        String cStripped = c.contains(":") ? c.substring(c.indexOf(':') + 1) : c;
        String qStripped = q.contains(":") ? q.substring(q.indexOf(':') + 1) : q;

        if (cStripped.equals(qStripped) || cStripped.contains(qStripped)) return true;

        if (qStripped.endsWith("_ore")) {
            String oreBase = qStripped.substring(0, qStripped.length() - 4);
            if (cStripped.contains(oreBase) && cStripped.contains("ore")) return true;
        }

        String qNorm = qStripped.replace(' ', '_');
        if (cStripped.contains(qNorm)) return true;

        if (qStripped.length() >= 4 && levenshtein(cStripped, qStripped) <= Math.max(1, qStripped.length() / 4))
            return true;

        return false;
    }

    private static int levenshtein(String a, String b) {
        int[] prev = new int[b.length() + 1];
        int[] curr = new int[b.length() + 1];
        for (int j = 0; j <= b.length(); j++) prev[j] = j;
        for (int i = 1; i <= a.length(); i++) {
            curr[0] = i;
            for (int j = 1; j <= b.length(); j++) {
                int cost = a.charAt(i - 1) == b.charAt(j - 1) ? 0 : 1;
                curr[j] = Math.min(Math.min(curr[j - 1] + 1, prev[j] + 1), prev[j - 1] + cost);
            }
            int[] tmp = prev;
            prev = curr;
            curr = tmp;
        }
        return prev[b.length()];
    }

    private void moveToward(BotPlayer bot, ServerPlayer player, Vec3 target, double dist) {
        Vec3 currentPos = player.position();
        double heightDiff = Math.abs(target.y - currentPos.y);

        if (heightDiff > 4.0) {
            Vec3 dir = target.subtract(currentPos).normalize();
            double moveSpeed = Math.min(FLY_SPEED, dist);
            player.moveTo(
                    currentPos.x + dir.x * moveSpeed,
                    currentPos.y + dir.y * moveSpeed,
                    currentPos.z + dir.z * moveSpeed);
            yVelocity = 0;
            bot.lookAt(target.x, target.y, target.z);
            return;
        }

        Vec3 direction = target.subtract(currentPos).normalize();
        if (player.onGround()) {
            yVelocity = 0;
            if (com.sigmastrain.aiplayermod.actions.GoToAction.shouldJump(player, direction)) {
                yVelocity = JUMP_VELOCITY;
            }
        } else {
            yVelocity -= GRAVITY;
        }

        if (lastPos != null && currentPos.distanceTo(lastPos) < 0.01) {
            ticksStuck++;
            if (ticksStuck > 20) {
                player.moveTo(currentPos.x + direction.x * 2.0, currentPos.y + 1.0,
                        currentPos.z + direction.z * 2.0);
                yVelocity = 0;
                ticksStuck = 0;
            }
        } else {
            ticksStuck = 0;
        }
        lastPos = currentPos;

        player.move(MoverType.SELF, new Vec3(direction.x * SPRINT_SPEED, yVelocity, direction.z * SPRINT_SPEED));
        bot.lookAt(target.x, target.y, target.z);
    }

    private static int parseIntOr(String val, int def) {
        if (val == null) return def;
        try { return Integer.parseInt(val); }
        catch (NumberFormatException e) { return def; }
    }

    @Override
    public String describeState() {
        String base = "Wide search for " + searchTarget;
        return switch (phase) {
            case PATHING_TO_CELL -> base + " — moving to cell " + (cellIdx + 1)
                    + "/" + (myCells != null ? myCells.size() : "?")
                    + " [bot " + (botIndex + 1) + "/" + botCount + "]";
            case SCANNING_CELL -> base + " — scanning cell " + (cellIdx + 1)
                    + " (shell " + (shellIndex + 1) + ", radius " + currentShellRadius() + ")";
            case FOUND_PATHING -> base + " — found " + foundId + ", moving to it";
            case EXPANDING -> base + " — expanding search";
            case DONE -> foundPos != null
                    ? base + " — found at " + foundPos.toShortString()
                    : base + " — not found";
        };
    }

    @Override
    public ProgressReport getProgress() {
        return progress;
    }

    @Override
    public void stop() {
        phase = Phase.DONE;
    }
}

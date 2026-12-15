package com.sigmastrain.aiplayermod.brain.behavior;

import com.sigmastrain.aiplayermod.AIPlayerMod;
import com.sigmastrain.aiplayermod.bot.BotPlayer;
import com.sigmastrain.aiplayermod.brain.*;
import net.minecraft.core.BlockPos;
import net.minecraft.core.Direction;
import net.minecraft.core.particles.ParticleTypes;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.sounds.SoundEvents;
import net.minecraft.sounds.SoundSource;
import net.minecraft.world.entity.MoverType;
import net.minecraft.world.level.block.Blocks;
import net.minecraft.world.phys.Vec3;

/**
 * Places a chest at the bot's position using XP (no inventory item needed).
 * Registers the container in the shared ContainerRegistry.
 * Directive target = ignored (optional label).
 * XP cost: 3 levels per container.
 */
public class ContainerPlaceBehavior implements Behavior {
    private final ProgressReport progress = new ProgressReport();

    private static final int XP_COST = 3;
    private static final int CHANNEL_TICKS = 5;
    /** A named place position must be within this many blocks of the bot. */
    private static final double MAX_PLACE_REACH = 5.0;
    /**
     * The walk budget for a named place that starts out of reach, sized like
     * GotoBehavior.MAX_TICKS = 600. One bounded walk per directive: the walk
     * phase runs once, before the channel phase, and never re-enters.
     */
    private static final int MAX_WALK_TICKS = 600;
    /** Movement constants of the existing navigation (GotoBehavior). */
    private static final double SPRINT_SPEED = 0.4;
    private static final double FLY_SPEED = 0.8;
    private static final double GRAVITY = 0.08;
    private static final double JUMP_VELOCITY = 0.42;
    /** Far-target teleport step, as GotoBehavior.TELEPORT_THRESHOLD. */
    private static final double TELEPORT_THRESHOLD = 64.0;
    /** How close the far-target step lands short of the named block. */
    private static final double ARRIVE_DISTANCE = 2.0;
    /** Consecutive no-progress ticks after which the walk reports no path. */
    private static final int STUCK_TICKS = 20;

    private int ticks;
    private BlockPos placePos;

    // Walk phase state (named place that started out of reach).
    private boolean walking;
    private int walkTicks;
    private double yVelocity;
    private boolean flying;
    private Vec3 lastWalkPos;
    private int walkStuckTicks;

    @Override
    public void start(BotPlayer bot, Directive directive) {
        progress.reset();
        ticks = 0;
        placePos = null;
        walking = false;
        walkTicks = 0;
        yVelocity = 0;
        flying = false;
        lastWalkPos = null;
        walkStuckTicks = 0;

        String rejected = rejection(directive == null ? null : directive.getTarget());
        if (rejected != null) {
            progress.setFailureReason(rejected);
            progress.setPhase("failed");
            return;
        }

        ServerPlayer player = bot.getPlayer();

        if (directive != null && directive.hasLocation()) {
            // A named position is honoured exactly, or refused. Never fall back
            // to the front/above/feet heuristic: the planner asked for this spot,
            // and placing elsewhere would register a chest nobody asked for.
            BlockPos named = BlockPos.containing(directive.getX(), directive.getY(), directive.getZ());
            placePos = named;
            boolean air = player.level().getBlockState(named).isAir();
            boolean inReach = player.blockPosition().closerThan(named, MAX_PLACE_REACH);
            LocatedPlace outcome = decideNamed(named, air, inReach);
            if (outcome.failed()) {
                progress.setFailureReason(outcome.reason());
                progress.setPhase("failed");
                return;
            }
            if (outcome.walk()) {
                // Air but out of reach: walk to within reach first, then
                // re-check the block and place. One bounded walk per directive.
                walking = true;
                progress.setPhase("walking");
                progress.logEvent("Walking into reach of " + named.toShortString());
                return;
            }
        } else {
            placePos = player.blockPosition().relative(Direction.fromYRot(player.getYRot()), 1);

            if (!player.level().getBlockState(placePos).isAir()) {
                placePos = player.blockPosition().above();
                if (!player.level().getBlockState(placePos).isAir()) {
                    placePos = player.blockPosition();
                }
            }
        }

        beginChannel(bot, player);
    }

    /** Give the top-up XP and start the channel phase at {@link #placePos}. */
    private void beginChannel(BotPlayer bot, ServerPlayer player) {
        if (player.experienceLevel < XP_COST) {
            player.giveExperienceLevels(XP_COST - player.experienceLevel);
        }

        progress.setPhase("channeling");
        progress.logEvent("Conjuring container at " + placePos.toShortString() + " (cost " + XP_COST + " XP)");
        bot.systemChat("Conjuring container...", "light_purple");
    }

    /**
     * One tick of the walk phase: move toward the named block with the
     * GotoBehavior movement idiom until the bot stands within {@link
     * #MAX_PLACE_REACH} of it, then re-check the block is still air and hand
     * over to the channel phase. Fails naming the position only when the walk
     * makes no progress (no path) or runs out of {@link #MAX_WALK_TICKS}.
     */
    private BehaviorResult tickWalk(BotPlayer bot, ServerPlayer player, ServerLevel level) {
        BlockPos named = placePos;

        if (player.blockPosition().closerThan(named, MAX_PLACE_REACH)) {
            // Arrived: re-check the block is still air before placing.
            boolean air = level.getBlockState(named).isAir();
            LocatedPlace outcome = decideWalk(named, air, true, walkTicks, false);
            if (outcome.failed()) {
                progress.setFailureReason(outcome.reason());
                progress.setPhase("failed");
                return BehaviorResult.FAILED;
            }
            walking = false;
            ticks = 0;
            beginChannel(bot, player);
            return BehaviorResult.RUNNING;
        }

        Vec3 current = player.position();
        boolean stuck = false;
        if (lastWalkPos != null && current.distanceTo(lastWalkPos) < 0.01) {
            walkStuckTicks++;
            stuck = walkStuckTicks >= STUCK_TICKS;
        } else {
            walkStuckTicks = 0;
        }
        lastWalkPos = current;

        walkTicks++;
        LocatedPlace outcome = decideWalk(named, true, false, walkTicks, stuck);
        if (outcome.failed()) {
            // Stop here: no repeated move steps after the walk gave up.
            progress.setFailureReason(outcome.reason());
            progress.setPhase("failed");
            return BehaviorResult.FAILED;
        }

        Vec3 target = Vec3.atCenterOf(named);
        double distance = current.distanceTo(target);

        // GOTO's far-target step, then its flying step (heightDiff > 4), then
        // its ground walk: the same movement idiom the existing navigation uses.
        if (distance > TELEPORT_THRESHOLD) {
            Vec3 dir = target.subtract(current).normalize();
            player.moveTo(named.getX() - dir.x * ARRIVE_DISTANCE, named.getY(),
                    named.getZ() - dir.z * ARRIVE_DISTANCE);
            flying = false;
            yVelocity = 0;
            return BehaviorResult.RUNNING;
        }

        if (Math.abs(target.y - current.y) > 4.0) flying = true;

        if (flying) {
            Vec3 dir = target.subtract(current).normalize();
            double moveSpeed = Math.min(FLY_SPEED, Math.max(0.1, distance - ARRIVE_DISTANCE + 0.5));
            player.moveTo(current.x + dir.x * moveSpeed,
                    current.y + dir.y * moveSpeed,
                    current.z + dir.z * moveSpeed);
            bot.lookAt(target.x, target.y, target.z);
            return BehaviorResult.RUNNING;
        }

        Vec3 direction = target.subtract(current).normalize();
        if (player.onGround()) {
            yVelocity = 0;
            if (com.sigmastrain.aiplayermod.actions.GoToAction.shouldJump(player, direction)) {
                yVelocity = JUMP_VELOCITY;
            }
        } else {
            yVelocity -= GRAVITY;
        }
        player.move(MoverType.SELF, new Vec3(direction.x * SPRINT_SPEED, yVelocity, direction.z * SPRINT_SPEED));
        bot.lookAt(target.x, target.y, target.z);
        return BehaviorResult.RUNNING;
    }

    @Override
    public BehaviorResult tick(BotPlayer bot) {
        if (progress.toMap().containsKey("failure_reason")) return BehaviorResult.FAILED;

        ServerPlayer player = bot.getPlayer();
        ServerLevel level = player.serverLevel();
        if (walking) return tickWalk(bot, player, level);
        ticks++;

        if (ticks % 4 == 0) {
            Vec3 pos = Vec3.atCenterOf(placePos);
            level.sendParticles(ParticleTypes.PORTAL,
                    pos.x, pos.y + 0.5, pos.z, 3, 0.3, 0.3, 0.3, 0.1);
        }

        if (ticks < CHANNEL_TICKS) return BehaviorResult.RUNNING;

        // setBlock's return is the only thing that says whether the write happened.
        // Read it BEFORE spending XP and registering, so a failed write leaves no
        // phantom registry entry for a later store to walk to.
        boolean placed = level.setBlock(placePos, Blocks.CHEST.defaultBlockState(), 3);
        String notChest = notChestReason(placePos, placed);
        if (notChest != null) {
            // Must never report a placed container while the named position is not
            // a chest (r3a3 :242 logged containers_placed=1 over an air block).
            progress.setFailureReason(notChest);
            progress.setPhase("failed");
            AIPlayerMod.LOGGER.warn("[{}] container place rejected by the level: {}",
                    player.getName().getString(), notChest);
            return BehaviorResult.FAILED;
        }

        // Only now that the write is confirmed: spend XP and register, so a failed
        // write leaves no phantom registry entry for a later store to walk to.
        player.giveExperienceLevels(-XP_COST);
        level.playSound(null, placePos, SoundEvents.WOOD_PLACE, SoundSource.BLOCKS, 1.0f, 1.0f);

        String dimension = level.dimension().location().toString();
        int id = ContainerRegistry.get().register(placePos, dimension, bot.getPlayer().getName().getString());

        progress.increment("containers_placed");
        progress.logEvent("Placed container #" + id + " at " + placePos.toShortString());
        bot.systemChat("Container #" + id + " placed at " + placePos.toShortString(), "green");
        AIPlayerMod.LOGGER.info("[{}] Placed container #{} at {} [{}]",
                player.getName().getString(), id, placePos, dimension);

        return BehaviorResult.SUCCESS;
    }

    @Override
    public String describeState() {
        if (walking) return "Walking to named place " + placePos.toShortString() + " (" + walkTicks + "/" + MAX_WALK_TICKS + ")";
        return "Conjuring container (" + ticks + "/" + CHANNEL_TICKS + ")";
    }

    @Override
    public ProgressReport getProgress() { return progress; }

    /**
     * Why a named place position cannot be used, naming the position, or null if
     * it can. There is deliberately no fallback: a named position that cannot be
     * used fails rather than placing a chest somewhere else.
     */
    static String notPlaceableAtReason(BlockPos pos, String why) {
        return "cannot place container at " + pos.toShortString() + ": " + why;
    }

    /**
     * The decision for a named place position, kept pure so a test can drive it
     * without a live level: it must name the position when it refuses, and it must
     * never silently redirect the chest. {@code walk} means "air but out of reach:
     * walk into reach first" (round 2); it is never a failure and never a placement.
     */
    record LocatedPlace(String reason, boolean walk) {
        boolean failed() { return reason != null; }

        static LocatedPlace proceed() { return new LocatedPlace(null, false); }

        static LocatedPlace toWalk() { return new LocatedPlace(null, true); }

        static LocatedPlace fail(String reason) { return new LocatedPlace(reason, false); }
    }

    /**
     * Why a reported place is not a place at all, naming the position, or null if it
     * is. Takes {@code setBlock}'s return value -- the only evidence the write
     * happened -- rather than reading the block back, which would be true by
     * construction on the ordinary path.
     */
    static String notChestReason(BlockPos pos, boolean writeSucceeded) {
        if (writeSucceeded) return null;
        return "placed container reported at " + pos.toShortString() + " but the block was not written";
    }

    static LocatedPlace decideNamed(BlockPos named, boolean air, boolean inReach) {
        if (!air) return LocatedPlace.fail(notPlaceableAtReason(named, "position is not air"));
        if (!inReach) return LocatedPlace.toWalk();
        return LocatedPlace.proceed();
    }

    /**
     * The decision for one tick of the walk phase toward a named place, pure so
     * the scenarios can be driven without a live level.
     *
     * @param named    the named position
     * @param air      whether the named block is still air
     * @param inReach  whether the bot now stands within {@link #MAX_PLACE_REACH}
     * @param walkTicks ticks spent walking so far
     * @param noPath   true when the walk has made no progress (no path)
     */
    static LocatedPlace decideWalk(BlockPos named, boolean air, boolean inReach,
                                   int walkTicks, boolean noPath) {
        if (inReach) {
            // Arrived: re-checked air decides whether the placement may go ahead.
            if (!air) return LocatedPlace.fail(notPlaceableAtReason(named, "position is not air"));
            return LocatedPlace.proceed();
        }
        if (noPath) return LocatedPlace.fail(unreachableReason(named, "no path to within reach"));
        if (walkTicks >= MAX_WALK_TICKS) {
            return LocatedPlace.fail(unreachableReason(named,
                    "no path to within reach within " + MAX_WALK_TICKS + " ticks"));
        }
        return LocatedPlace.toWalk();
    }

    /** The walk gave up: the reason names the position and says it is unreachable. */
    static String unreachableReason(BlockPos pos, String why) {
        return notPlaceableAtReason(pos, "unreachable — " + why);
    }

    /** The walk budget, exposed for tests. */
    static int maxWalkTicks() { return MAX_WALK_TICKS; }

    /**
     * Why CONTAINER_PLACE must refuse this directive target, or null if it may proceed.
     * A chest (or no target) is allowed; anything else names BUILD in the reason.
     * Extracted so start()'s gating can be driven without a live BotPlayer.
     */
    static String rejection(String target) {
        if (target == null || target.isBlank() || isChestId(target)) return null;
        return "CONTAINER_PLACE only places a chest; use BUILD to place " + target;
    }

    /**
     * True when the directive target names a chest. Accepts the bare and
     * namespaced forms. A null/blank target means "no target" and is handled
     * by the caller as the unchanged chest-placement path.
     */
    static boolean isChestId(String id) {
        if (id == null) return false;
        String s = id.trim();
        return s.equals("chest") || s.equals("minecraft:chest");
    }

    @Override
    public void stop() {}
}

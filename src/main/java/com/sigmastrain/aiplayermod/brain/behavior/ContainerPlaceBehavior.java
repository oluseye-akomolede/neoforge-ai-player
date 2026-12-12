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
    private int ticks;
    private BlockPos placePos;

    @Override
    public void start(BotPlayer bot, Directive directive) {
        progress.reset();
        ticks = 0;
        placePos = null;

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
        } else {
            placePos = player.blockPosition().relative(Direction.fromYRot(player.getYRot()), 1);

            if (!player.level().getBlockState(placePos).isAir()) {
                placePos = player.blockPosition().above();
                if (!player.level().getBlockState(placePos).isAir()) {
                    placePos = player.blockPosition();
                }
            }
        }

        if (player.experienceLevel < XP_COST) {
            player.giveExperienceLevels(XP_COST - player.experienceLevel);
        }

        progress.setPhase("channeling");
        progress.logEvent("Conjuring container at " + placePos.toShortString() + " (cost " + XP_COST + " XP)");
        bot.systemChat("Conjuring container...", "light_purple");
    }

    @Override
    public BehaviorResult tick(BotPlayer bot) {
        if (progress.toMap().containsKey("failure_reason")) return BehaviorResult.FAILED;

        ServerPlayer player = bot.getPlayer();
        ServerLevel level = player.serverLevel();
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
     * never silently redirect the chest.
     */
    record LocatedPlace(String reason) {
        boolean failed() { return reason != null; }

        static LocatedPlace proceed() { return new LocatedPlace(null); }

        static LocatedPlace fail(String reason) { return new LocatedPlace(reason); }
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
        if (!inReach) return LocatedPlace.fail(notPlaceableAtReason(named, "out of reach"));
        return LocatedPlace.proceed();
    }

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

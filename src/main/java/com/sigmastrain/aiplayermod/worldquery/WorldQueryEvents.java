package com.sigmastrain.aiplayermod.worldquery;

import net.minecraft.server.level.ServerLevel;
import net.neoforged.bus.api.SubscribeEvent;
import net.neoforged.fml.common.EventBusSubscriber;
import net.neoforged.neoforge.event.level.BlockEvent;
import net.neoforged.neoforge.event.level.ChunkEvent;
import net.neoforged.neoforge.event.level.LevelEvent;

/**
 * Dirty probe for the coarse world query (design §5, task 2.2).
 *
 * <p>A single block-change listener (BreakEvent + EntityPlaceEvent) marks the
 * cube holding the position dirty; chunk load/unload marks the chunk column's
 * cubes dirty. A change the hook misses (explosion, piston, our own direct
 * setBlock) is bounded by the 100-tick {@code lastVerified} re-verify stamp in
 * {@link WorldQueryStore}, and the fine layer is live in any case.
 */
@EventBusSubscriber(modid = "aiplayermod")
public final class WorldQueryEvents {

    private WorldQueryEvents() {}

    @SubscribeEvent
    public static void onBlockBreak(BlockEvent.BreakEvent event) {
        if (event.getLevel() instanceof ServerLevel level) {
            WorldQueryService.get().onBlockChange(level, event.getPos().getX(), event.getPos().getY(), event.getPos().getZ());
        }
    }

    @SubscribeEvent
    public static void onBlockPlace(BlockEvent.EntityPlaceEvent event) {
        if (event.getLevel() instanceof ServerLevel level) {
            WorldQueryService.get().onBlockChange(level, event.getPos().getX(), event.getPos().getY(), event.getPos().getZ());
        }
    }

    @SubscribeEvent
    public static void onChunkLoad(ChunkEvent.Load event) {
        if (event.getLevel() instanceof ServerLevel level) {
            var pos = event.getChunk().getPos();
            WorldQueryService.get().onChunkChange(level, pos.x, pos.z);
        }
    }

    @SubscribeEvent
    public static void onChunkUnload(ChunkEvent.Unload event) {
        if (event.getLevel() instanceof ServerLevel level) {
            var pos = event.getChunk().getPos();
            WorldQueryService.get().onChunkChange(level, pos.x, pos.z);
        }
    }

    @SubscribeEvent
    public static void onLevelUnload(LevelEvent.Unload event) {
        if (event.getLevel() instanceof ServerLevel level) {
            WorldQueryService.get().onLevelUnload(level);
        }
    }
}

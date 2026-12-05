package com.sigmastrain.aiplayermod.brain.behavior;

import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * CONTAINER_PLACE places a chest and nothing else. A non-chest target must take
 * the fail-honestly path (a reason naming BUILD) rather than conjuring a chest
 * and reporting success for the wrong block.
 *
 * <p>The behaviour's {@code start} needs a live BotPlayer and level, so the
 * gate it branches on is exposed as a static predicate and tested directly.
 * Mutant: make {@link ContainerPlaceBehavior#isChestId} return true for any
 * id and {@link #a_crafting_table_target_is_not_a_chest} reddens, which is the
 * live defect this exists to prevent (a chest placed where a crafting_table
 * was asked for, reporting containers_placed: 1).
 */
class ContainerPlaceTargetTest {

    @Test
    void a_crafting_table_target_is_not_a_chest() {
        assertFalse(ContainerPlaceBehavior.isChestId("minecraft:crafting_table"));
        assertFalse(ContainerPlaceBehavior.isChestId("crafting_table"));
    }

    @Test
    void a_namespaced_chest_is_a_chest() {
        assertTrue(ContainerPlaceBehavior.isChestId("minecraft:chest"));
    }

    @Test
    void a_bare_chest_is_a_chest() {
        assertTrue(ContainerPlaceBehavior.isChestId("chest"));
    }

    @Test
    void a_chest_target_tolerates_surrounding_space() {
        assertTrue(ContainerPlaceBehavior.isChestId("  minecraft:chest  "));
    }

    @Test
    void nothing_else_is_a_chest() {
        assertFalse(ContainerPlaceBehavior.isChestId("minecraft:furnace"));
        assertFalse(ContainerPlaceBehavior.isChestId("minecraft:trapped_chest"),
                "a trapped chest is a different block; placing a plain chest is not what was asked");
    }
}

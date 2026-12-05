package com.sigmastrain.aiplayermod.brain.behavior;

import com.sigmastrain.aiplayermod.brain.Directive;
import com.sigmastrain.aiplayermod.brain.DirectiveType;
import org.junit.jupiter.api.Test;

import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertDoesNotThrow;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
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

    // The tests above pin the predicate. These drive the decision start() now calls,
    // so a mutant that drops the call site (leaving isChestId defined but unused)
    // reddens instead of surviving.

    @Test
    void a_non_chest_target_is_rejected_with_a_reason_naming_build() {
        String reason = ContainerPlaceBehavior.rejection("minecraft:crafting_table");
        assertNotNull(reason, "a crafting_table target must be refused, not conjured as a chest");
        assertTrue(reason.contains("BUILD"), "the reason must tell the caller to use BUILD: " + reason);
        assertTrue(reason.contains("minecraft:crafting_table"),
                "the reason must name the block that was actually wanted: " + reason);
    }

    @Test
    void a_chest_target_is_not_rejected() {
        assertNull(ContainerPlaceBehavior.rejection("minecraft:chest"));
        assertNull(ContainerPlaceBehavior.rejection("chest"));
    }

    @Test
    void an_absent_or_blank_target_is_not_rejected() {
        assertNull(ContainerPlaceBehavior.rejection(null), "no target means plain conjure-a-chest");
        assertNull(ContainerPlaceBehavior.rejection("   "));
    }

    @Test
    void a_blank_target_does_not_reject_surrounding_space_chest() {
        assertNull(ContainerPlaceBehavior.rejection("  minecraft:chest  "));
    }

    // These drive start() ITSELF, with a null BotPlayer. A wired gate runs before
    // anything touches the bot, records the failure and returns; a mutant that
    // drops the call site falls through to bot.getPlayer() and NPEs. That is what
    // makes a wiring mutant red instead of surviving on the predicate tests above.

    private static Directive directiveTargeting(String target) {
        return Directive.builder(DirectiveType.CONTAINER_PLACE).target(target).build();
    }

    @Test
    void start_refuses_a_non_chest_target_before_touching_the_bot() {
        var behavior = new ContainerPlaceBehavior();
        assertDoesNotThrow(() -> behavior.start(null, directiveTargeting("minecraft:crafting_table")),
                "the gate must return before any bot access; an NPE here means the call site is gone");

        Map<String, Object> report = behavior.getProgress().toMap();
        assertEquals("failed", report.get("phase"), "a refused directive must be recorded as failed");
        Object reason = report.get("failure_reason");
        assertNotNull(reason, "a refused directive must record why: " + report);
        assertTrue(String.valueOf(reason).contains("BUILD"),
                "the recorded reason must name BUILD: " + reason);
        assertTrue(String.valueOf(reason).contains("minecraft:crafting_table"),
                "the recorded reason must name the block actually wanted: " + reason);
    }

    @Test
    void start_does_not_refuse_a_chest_target() {
        var behavior = new ContainerPlaceBehavior();
        // It will NPE on the null bot past the gate, which is exactly the signal
        // that a chest target was NOT refused. Assert that specific outcome.
        assertThrows(NullPointerException.class,
                () -> behavior.start(null, directiveTargeting("minecraft:chest")),
                "a chest target must pass the gate; reaching bot access is correct here");
        assertNull(behavior.getProgress().toMap().get("failure_reason"),
                "a chest target must not leave a failure reason behind");
    }
}

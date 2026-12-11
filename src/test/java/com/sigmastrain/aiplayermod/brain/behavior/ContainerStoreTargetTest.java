package com.sigmastrain.aiplayermod.brain.behavior;

import com.sigmastrain.aiplayermod.brain.ContainerRegistry;
import net.minecraft.core.BlockPos;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * CONTAINER_STORE honours a named position. When the plan names a chest, the
 * items go there or the behaviour fails naming that position -- it must never
 * fall through to the registry and deposit in some other chest while reporting
 * success.
 *
 * <p>The behaviour's {@code start} needs a live BotPlayer and level, so the
 * failure text it sets is exposed as a static helper and tested directly.
 * Mutant: drop the {@code return} that follows the failure so control falls
 * through to {@code getByDimension}, and the wrong-container path returns.
 */
class ContainerStoreTargetTest {

    @Test
    void the_failure_reason_names_the_position_asked_for() {
        String reason = ContainerStoreBehavior.noContainerAtReason(new BlockPos(12, 64, -7));

        assertTrue(reason.contains("12"), "x must appear: " + reason);
        assertTrue(reason.contains("64"), "y must appear: " + reason);
        assertTrue(reason.contains("-7"), "z must appear: " + reason);
    }

    @Test
    void the_failure_reason_is_not_coordinate_free() {
        String reason = ContainerStoreBehavior.noContainerAtReason(new BlockPos(1, 2, 3));

        assertEquals("No container at 1, 2, 3", reason);
    }

    @Test
    void distinct_positions_yield_distinct_reasons() {
        String a = ContainerStoreBehavior.noContainerAtReason(new BlockPos(1, 70, 1));
        String b = ContainerStoreBehavior.noContainerAtReason(new BlockPos(1, 71, 1));

        assertFalse(a.equals(b),
                "a reason that cannot distinguish positions cannot tell the player where it failed");
    }

    @Test
    void an_empty_named_position_decides_to_fail() {
        assertEquals(ContainerStoreBehavior.LocatedOutcome.FAIL_NO_CONTAINER,
                ContainerStoreBehavior.decideLocated(false),
                "no container at the named position must fail, so the caller cannot reach the registry search");
    }

    @Test
    void a_storage_named_position_decides_to_use_it() {
        assertEquals(ContainerStoreBehavior.LocatedOutcome.USE_IT,
                ContainerStoreBehavior.decideLocated(true));
    }

    /**
     * The live defect was not a wrong reason string -- it was recording a failure
     * and then continuing into the registry search anyway, so the bot pathed to a
     * different chest and reported SUCCESS. This drives the real branch and pins
     * that it commits to nothing when the named position holds no container.
     *
     * <p>Mutant: let {@code planLocated} proceed past the failure (return true, or
     * look the position up before deciding) and this reddens, because
     * {@code currentTargetForTest()} is then non-null or no failure was recorded.
     */
    @Test
    void a_named_position_without_a_container_commits_to_nothing() {
        ContainerStoreBehavior behavior = new ContainerStoreBehavior();
        BlockPos named = new BlockPos(12, 64, -7);

        boolean handled = behavior.planLocated(false, named, "minecraft:overworld", "bot");

        assertFalse(handled,
                "the located branch must report that it did not commit, so the caller cannot search the registry");
        assertTrue(behavior.hasFailedForTest(), "a failure must be recorded");
        assertEquals(null, behavior.currentTargetForTest(),
                "the bot must not be committed to any chest when the named position holds none");
    }

    /**
     * The spec scenario's GIVEN clause in full: "AND another registered container
     * exists in the dimension". Without a rival chest in the registry the test
     * above cannot distinguish "commits to nothing" from "there was nothing to
     * commit to" -- and the trap the scenario names is exactly the rival: a
     * fall-through would find it and store there.
     *
     * <p>Mutant: let {@code planLocated} fall through to the registry and this
     * reddens on the rival's id, not merely on a boolean.
     */
    @Test
    void a_rival_chest_in_the_dimension_is_not_used_as_a_fallback() {
        ContainerRegistry registry = ContainerRegistry.get();
        registry.clear();
        BlockPos rival = new BlockPos(20, 64, -30);
        int rivalId = registry.register(rival, "minecraft:overworld", "someone-else");

        try {
            ContainerStoreBehavior behavior = new ContainerStoreBehavior();
            BlockPos named = new BlockPos(12, 64, -7);

            boolean handled = behavior.planLocated(false, named, "minecraft:overworld", "bot");

            assertFalse(handled, "the named position holds no container, so nothing must be committed");
            assertEquals(null, behavior.currentTargetForTest(),
                    "the bot must not be committed to ANY chest, and in particular not to rival #" + rivalId
                            + " at " + rival);
            assertTrue(behavior.hasFailedForTest(), "a failure naming the position must be recorded");
            assertTrue(registry.getByDimension("minecraft:overworld").stream()
                            .anyMatch(e -> e.id() == rivalId),
                    "the rival chest must still be registered, so its absence above is not an empty registry");
        } finally {
            registry.clear();
        }
    }

    /**
     * The positive control: when the named position DOES hold a container, the
     * branch commits to that position. Without this, a {@code planLocated} that
     * always failed would pass the test above.
     */
    @Test
    void a_named_position_with_a_container_commits_to_it() {
        ContainerStoreBehavior behavior = new ContainerStoreBehavior();
        BlockPos named = new BlockPos(3, 70, 3);

        boolean handled = behavior.planLocated(true, named, "minecraft:overworld", "bot");

        assertTrue(handled, "a position holding a container must be committed to");
        assertFalse(behavior.hasFailedForTest(), "no failure may be recorded on the success path");
    }
}

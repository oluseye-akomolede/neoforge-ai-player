package com.sigmastrain.aiplayermod.brain.behavior;

import net.minecraft.core.BlockPos;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * CONTAINER_PLACE honours a named position. When the plan names where the chest
 * goes, it is placed there or the behaviour fails naming that position -- it must
 * never fall back to the front/above/feet heuristic and conjure a chest somewhere
 * the planner did not ask for.
 *
 * <p>{@code start} needs a live BotPlayer and level, so the refusal text is
 * exposed as a static helper and tested directly.
 * Mutant: delete the named-position branch so control always runs the heuristic,
 * and the place lands at the bot's facing block instead of the named one.
 */
class ContainerPlaceTargetTest {

    @Test
    void a_named_position_that_is_air_and_in_reach_proceeds() {
        ContainerPlaceBehavior.LocatedPlace outcome =
                ContainerPlaceBehavior.decideNamed(new BlockPos(0, 118, 0), true, true);

        assertFalse(outcome.failed(), "an air, reachable named position must be used: " + outcome.reason());
    }

    @Test
    void a_named_position_that_is_not_air_fails_naming_it() {
        ContainerPlaceBehavior.LocatedPlace outcome =
                ContainerPlaceBehavior.decideNamed(new BlockPos(0, 118, 0), false, true);

        assertTrue(outcome.failed(), "a blocked named position must fail, not redirect");
        assertTrue(outcome.reason().contains("0, 118, 0"), outcome.reason());
        assertTrue(outcome.reason().contains("not air"), outcome.reason());
    }

    @Test
    void a_named_position_out_of_reach_fails_naming_it() {
        ContainerPlaceBehavior.LocatedPlace outcome =
                ContainerPlaceBehavior.decideNamed(new BlockPos(3, 118, 4), true, false);

        assertTrue(outcome.failed(), "an unreachable named position must fail, not redirect");
        assertTrue(outcome.reason().contains("3, 118, 4"), outcome.reason());
        assertTrue(outcome.reason().contains("out of reach"), outcome.reason());
    }

    @Test
    void a_write_that_did_not_happen_is_not_a_success() {
        // r3a3 :242 reported containers_placed=1 while :243 found air. The evidence
        // is setBlock's return, not reading the block back (true by construction).
        String reason = ContainerPlaceBehavior.notChestReason(new BlockPos(1, 118, 0), false);

        assertNotNull(reason, "a place whose write failed must not report success");
        assertTrue(reason.contains("1, 118, 0"), reason);
    }

    @Test
    void xp_and_registration_come_after_the_write_check() throws Exception {
        // Pins control-flow ORDER, which no runtime test can reach without a live
        // ServerLevel. It is a source assertion, not a behavioural one: it would not
        // notice the calls moving into a helper, and if that refactor happens this
        // test must be re-pointed rather than deleted.
        String src = java.nio.file.Files.readString(java.nio.file.Path.of(
                "src/main/java/com/sigmastrain/aiplayermod/brain/behavior/ContainerPlaceBehavior.java"));
        // Anchored on the calls by name so an unrelated reformat of the assignment
        // does not turn this red, but looking up the LAST occurrence of each: the
        // class also refunds XP on an earlier path (:73 giveExperienceLevels), and
        // indexOf would anchor on that one and compare the wrong pair.
        int write = src.lastIndexOf("setBlock(placePos");
        int check = src.lastIndexOf("notChestReason(placePos,");
        int xp = src.lastIndexOf("giveExperienceLevels(");
        int register = src.lastIndexOf("register(placePos");

        assertTrue(write > 0 && check > 0 && xp > 0 && register > 0, "anchors must all be present");
        assertTrue(write < check, "the write must be captured before it is judged");
        assertTrue(check < xp, "XP must not be spent before the write is confirmed");
        assertTrue(check < register, "a losing position must not be registered as a container");
    }

    @Test
    void a_write_that_happened_is_a_success() {
        assertNull(ContainerPlaceBehavior.notChestReason(new BlockPos(1, 118, 0), true));
    }

    @Test
    void the_refusal_names_the_position_asked_for() {
        String reason = ContainerPlaceBehavior.notPlaceableAtReason(new BlockPos(1, 118, 0), "block is minecraft:stone");

        assertTrue(reason.contains("1"), "x must appear: " + reason);
        assertTrue(reason.contains("118"), "y must appear: " + reason);
        assertTrue(reason.contains("0"), "z must appear: " + reason);
    }

    @Test
    void the_refusal_carries_the_cause() {
        String reason = ContainerPlaceBehavior.notPlaceableAtReason(new BlockPos(1, 118, 0), "out of reach");

        assertEquals("cannot place container at 1, 118, 0: out of reach", reason);
    }

    @Test
    void distinct_positions_yield_distinct_reasons() {
        String a = ContainerPlaceBehavior.notPlaceableAtReason(new BlockPos(1, 118, 0), "out of reach");
        String b = ContainerPlaceBehavior.notPlaceableAtReason(new BlockPos(1, 118, 1), "out of reach");

        assertFalse(a.equals(b),
                "a refusal that cannot distinguish positions cannot tell the player where it failed");
    }
}

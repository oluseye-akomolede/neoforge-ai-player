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
    void a_named_position_out_of_reach_walks_into_reach_and_then_places() {
        // Round 2: air but out of reach does not fail at once — it walks into
        // reach, re-checks air, and places.
        BlockPos named = new BlockPos(3, 118, 4);
        ContainerPlaceBehavior.LocatedPlace start =
                ContainerPlaceBehavior.decideNamed(named, true, false);
        assertFalse(start.failed(), "out of reach must not fail while a walk can reach it");
        assertTrue(start.walk(), "out of reach must enter the walk phase, not place");

        // After the walk the bot stands within reach in a walk phase tick: place.
        ContainerPlaceBehavior.LocatedPlace arrived =
                ContainerPlaceBehavior.decideWalk(named, true, true, 10, false);
        assertFalse(arrived.failed(), "in reach with air must place: " + arrived.reason());
        assertFalse(arrived.walk(), "in reach must not keep walking");
    }

    @Test
    void a_named_place_out_of_reach_with_no_path_fails_naming_the_position_unreachable() {
        BlockPos named = new BlockPos(1, 118, 0);
        ContainerPlaceBehavior.LocatedPlace outcome =
                ContainerPlaceBehavior.decideWalk(named, true, false, 5, true);

        assertTrue(outcome.failed(), "no path must fail, not keep walking");
        assertFalse(outcome.walk());
        assertTrue(outcome.reason().contains("1, 118, 0"), outcome.reason());
        assertTrue(outcome.reason().contains("unreachable"), outcome.reason());
    }

    @Test
    void a_named_place_out_of_reach_whose_walk_times_out_fails_unreachable() {
        BlockPos named = new BlockPos(1, 118, 0);
        ContainerPlaceBehavior.LocatedPlace outcome =
                ContainerPlaceBehavior.decideWalk(named, true, false,
                        ContainerPlaceBehavior.maxWalkTicks(), false);

        assertTrue(outcome.failed(), "a walk that never arrived within budget must fail");
        assertTrue(outcome.reason().contains("1, 118, 0"), outcome.reason());
        assertTrue(outcome.reason().contains("unreachable"), outcome.reason());
    }

    @Test
    void a_named_place_in_reach_does_not_walk() {
        ContainerPlaceBehavior.LocatedPlace outcome =
                ContainerPlaceBehavior.decideNamed(new BlockPos(1, 118, 0), true, true);

        assertFalse(outcome.failed());
        assertFalse(outcome.walk(), "in reach must place without walking");
    }

    @Test
    void a_named_position_not_air_never_walks() {
        // Not air is checked before reach: a blocked block is not made
        // placeable by walking, so it fails at once even from out of reach.
        ContainerPlaceBehavior.LocatedPlace outcome =
                ContainerPlaceBehavior.decideNamed(new BlockPos(1, 118, 0), false, false);

        assertTrue(outcome.failed(), "a blocked named position must fail at once");
        assertFalse(outcome.walk(), "not air must not walk");
        assertTrue(outcome.reason().contains("1, 118, 0"), outcome.reason());
        assertTrue(outcome.reason().contains("not air"), outcome.reason());
    }

    @Test
    void a_walk_that_arrives_to_a_block_that_is_no_longer_air_fails_naming_it() {
        BlockPos named = new BlockPos(1, 118, 0);
        ContainerPlaceBehavior.LocatedPlace outcome =
                ContainerPlaceBehavior.decideWalk(named, false, true, 10, false);

        assertTrue(outcome.failed(), "re-checked air false must fail");
        assertTrue(outcome.reason().contains("1, 118, 0"), outcome.reason());
        assertTrue(outcome.reason().contains("not air"), outcome.reason());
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
    void the_walk_decision_precedes_any_move_step() throws Exception {
        // The spec's no-path clause: "it stops after the path attempt reports no
        // path (no repeated move steps after that)". tickWalk needs a live
        // ServerPlayer to run, so this pins control-flow ORDER in the source: the
        // decideWalk check must appear before the first movement call, so its
        // FAILED return precedes any move. A source assertion, like
        // xp_and_registration_come_after_the_write_check; re-point if it refactors.
        String src = java.nio.file.Files.readString(java.nio.file.Path.of(
                "src/main/java/com/sigmastrain/aiplayermod/brain/behavior/ContainerPlaceBehavior.java"));
        int walkStart = src.indexOf("private BehaviorResult tickWalk(");
        int decision = src.indexOf("decideWalk(named, true, false, walkTicks, stuck)", walkStart);
        int move = src.indexOf("player.move(", walkStart);

        assertTrue(walkStart > 0 && decision > walkStart && move > walkStart, "anchors must all be present");
        assertTrue(decision < move, "the walk decision must be consulted before the movement step");
    }

    @Test
    void distinct_positions_yield_distinct_reasons() {
        String a = ContainerPlaceBehavior.notPlaceableAtReason(new BlockPos(1, 118, 0), "out of reach");
        String b = ContainerPlaceBehavior.notPlaceableAtReason(new BlockPos(1, 118, 1), "out of reach");

        assertFalse(a.equals(b),
                "a refusal that cannot distinguish positions cannot tell the player where it failed");
    }
}

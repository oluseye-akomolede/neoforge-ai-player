package com.sigmastrain.aiplayermod.brain.behavior;

import com.sigmastrain.aiplayermod.brain.ContainerRegistry;
import net.minecraft.core.BlockPos;
import org.junit.jupiter.api.Test;

import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * store-in-chest-followups (a): a coordinate-free store binds to the container
 * the plan placed, measured by position not by registry order or placedBy.
 *
 * <p>r3a5: the plan placed a chest at 1,118,0 (subtask 1) then a coordinate-
 * free store (subtask 2). The registry returned the earlier barrel at -7,117,8
 * first, so the 16 cobblestone went there while the plan's chest stayed empty.
 *
 * <p>These drive the real static decisions the behaviour uses; the mutant is
 * restoring the registry order (drop the planEntry-first branch) and the
 * plan-position test reddens.
 */
class ContainerStorePlanPlacedTest {

    private static ContainerRegistry.ContainerEntry entry(int id, BlockPos pos) {
        return new ContainerRegistry.ContainerEntry(id, pos, "minecraft:overworld", "bot", 0L);
    }

    @Test
    void the_plan_placed_position_is_chosen_first() {
        ContainerRegistry.ContainerEntry barrel = entry(1, new BlockPos(0, 118, 1));
        ContainerRegistry.ContainerEntry chest = entry(3, new BlockPos(5, 118, 0));
        // Registry returns the barrel first (hash order), and the barrel is CLOSER
        // to the bot than the plan chest: nearest-first alone would pick the barrel.
        List<ContainerRegistry.ContainerEntry> dim = List.of(barrel, chest);

        List<ContainerRegistry.ContainerEntry> ordered = ContainerStoreBehavior.orderForPlan(
                dim, new BlockPos(5, 118, 0), new BlockPos(0, 118, 0));

        assertEquals(3, ordered.get(0).id(),
                "the chest the plan placed at 5,118,0 must be picked first, not the nearer barrel");
        assertEquals(2, ordered.size(), "ordering only: no entry is dropped here");
    }

    @Test
    void the_rest_falls_back_to_nearest_by_distance() {
        ContainerRegistry.ContainerEntry far = entry(1, new BlockPos(50, 70, 50));
        ContainerRegistry.ContainerEntry near = entry(2, new BlockPos(2, 70, 0));
        List<ContainerRegistry.ContainerEntry> ordered = ContainerStoreBehavior.orderForPlan(
                List.of(far, near), null, new BlockPos(0, 70, 0));

        assertEquals(2, ordered.get(0).id(), "with no plan position the nearest container comes first");
        assertEquals(1, ordered.get(1).id(), "the far one follows");
    }

    @Test
    void ordering_does_not_filter_unusable_entries() {
        // Lead review L1/L2: orderForPlan only orders. A missing entry stays in the
        // ordered list so tickFindContainer sees it lazily and prunes it.
        ContainerRegistry.ContainerEntry barrel = entry(1, new BlockPos(-7, 117, 8));
        List<ContainerRegistry.ContainerEntry> ordered = ContainerStoreBehavior.orderForPlan(
                List.of(barrel), new BlockPos(1, 118, 0), new BlockPos(0, 118, 0));

        assertEquals(1, ordered.size(), "an entry that is not the plan position must not be dropped by ordering");
        assertEquals(1, ordered.get(0).id());
    }

    @Test
    void placed_at_is_read_from_the_directive_extra() {
        assertEquals(new BlockPos(1, 118, 0), ContainerStoreBehavior.parsePosition("1 118 0"));
        assertEquals(new BlockPos(-7, 117, 8), ContainerStoreBehavior.parsePosition("  -7   117 8 "));
        assertNull(ContainerStoreBehavior.parsePosition(null));
        assertNull(ContainerStoreBehavior.parsePosition("1 118"));
        assertNull(ContainerStoreBehavior.parsePosition("x y z"));
    }

    @Test
    void substituting_logs_both_positions() {
        String line = ContainerStoreBehavior.substitutionLog(
                new BlockPos(1, 118, 0), new BlockPos(-7, 117, 8));
        assertTrue(line.contains("1, 118, 0"), "plan position must be named: " + line);
        assertTrue(line.contains("-7, 117, 8"), "chosen position must be named: " + line);
    }

    @Test
    void a_missing_candidate_is_still_pruned_from_the_registry() {
        // Lead review L2: ordering must not hide the lazy storage check, which
        // prunes an entry whose block is gone. The entry stays in the ordered list,
        // tickFindContainer sees it, and scanCandidate removes it and logs it.
        ContainerRegistry registry = ContainerRegistry.get();
        registry.clear();
        int id = registry.register(new BlockPos(-7, 117, 8), "minecraft:overworld", "bot");
        try {
            ContainerRegistry.ContainerEntry entry = registry.get(id);
            ContainerStoreBehavior behavior = new ContainerStoreBehavior();

            assertEquals(ContainerStoreBehavior.ScanOutcome.MISSING,
                    behavior.scanCandidate(entry, false, false),
                    "a candidate that is not a storage block is not a usable target");
            assertNull(registry.get(id), "the missing entry must be pruned from the registry");
        } finally {
            registry.clear();
        }
    }
}

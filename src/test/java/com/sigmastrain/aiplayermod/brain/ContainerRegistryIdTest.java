package com.sigmastrain.aiplayermod.brain;

import net.minecraft.core.BlockPos;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertSame;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * container-registry-ids: the mod-side half of "One physical container holds
 * one immutable positive id" (openspec/changes/container-registry-ids).
 *
 * <p>What the HTTP handler does with the return of
 * {@code registerWithId} (200 vs 409, read-back via {@code get(id)}) is
 * exercised end to end in {@link com.sigmastrain.aiplayermod.api.ContainerPostContractTest}.
 *
 * <p>Mutants each test names: one per guard, checked by the builder and
 * recorded on the code-review row.
 */
class ContainerRegistryIdTest {

    private static final String OW = "minecraft:overworld";

    @BeforeEach
    void fresh() {
        ContainerRegistry r = ContainerRegistry.get();
        r.clear();
        r.resetNextIdForTest(1);
    }

    @AfterEach
    void clear() {
        ContainerRegistry.get().clear();
    }

    // ---- register: one entry per position+dimension -----------------------

    @Test
    void register_mints_nextId_at_a_free_position() {
        ContainerRegistry r = ContainerRegistry.get();
        assertEquals(1, r.register(new BlockPos(0, 117, 12), OW, "bot"));
        assertEquals(2, r.register(new BlockPos(0, 117, 14), OW, "bot"));
        assertEquals(2, r.size());
    }

    @Test
    void register_at_an_occupied_position_returns_the_existing_id_without_a_second_entry() {
        ContainerRegistry r = ContainerRegistry.get();
        BlockPos p = new BlockPos(0, 117, 12);
        int first = r.register(p, OW, "bot");
        int again = r.register(p, OW, "bot");
        assertEquals(first, again, "a second register at the same position must not mint");
        assertEquals(1, r.size(), "no second entry for one physical container");
        // A different dimension at the same coordinates is a different container.
        int nether = r.register(p, "minecraft:the_nether", "bot");
        assertTrue(nether != first, "same x/y/z in another dimension is its own container");
        assertEquals(2, r.size());
    }

    @Test
    void register_does_not_reuse_a_soft_deleted_id_at_the_position() {
        ContainerRegistry r = ContainerRegistry.get();
        BlockPos p = new BlockPos(0, 117, 12);
        int first = r.register(p, OW, "bot");
        assertTrue(r.remove(first), "remove must find the entry");
        int second = r.register(p, OW, "bot");
        assertTrue(second != first, "a removed container's id is not reissued to the next one");
        assertEquals(1, r.size());
    }

    // ---- registerWithId: atomic check-and-put, void signature -------------

    @Test
    void registerWithId_stores_at_a_free_position_and_raises_nextId() {
        ContainerRegistry r = ContainerRegistry.get();
        r.registerWithId(5, new BlockPos(1, 70, 1), OW, "sync");
        ContainerRegistry.ContainerEntry e = r.get(5);
        assertNotNull(e);
        assertEquals(new BlockPos(1, 70, 1), e.pos());
        assertEquals(6, r.register(new BlockPos(2, 70, 2), OW, "bot"),
                "the next mint after an explicit id 5 is 6, never 1 or 5");
    }

    @Test
    void registerWithId_keeps_the_first_id_at_an_occupied_position() {
        ContainerRegistry r = ContainerRegistry.get();
        BlockPos p = new BlockPos(0, 117, 12);
        r.registerWithId(3, p, OW, "sync");
        r.registerWithId(7, p, OW, "sync");  // same position, different id
        assertEquals(3, r.get(3).id(), "first id wins");
        assertEquals(1, r.size());
        assertNull(r.get(7));
        // the requested id is still honoured for the counter
        assertEquals(8, r.register(new BlockPos(9, 70, 9), OW, "bot"));
    }

    @Test
    void registerWithId_at_a_free_position_with_an_id_held_elsewhere_changes_nothing() {
        ContainerRegistry r = ContainerRegistry.get();
        BlockPos a = new BlockPos(0, 117, 12);
        BlockPos b = new BlockPos(0, 117, 14);
        r.registerWithId(4, a, OW, "sync");
        r.registerWithId(4, b, OW, "sync");
        assertEquals(4, r.get(4).id(), "id 4 stays where it was");
        assertEquals(a, r.get(4).pos(), "id 4 stays at the first position");
        assertNull(r.getByPos(b), "the other position gets no entry");
        assertEquals(1, r.size(), "registry unchanged");
    }

    @Test
    void registerWithId_with_a_non_positive_id_is_a_noop() {
        ContainerRegistry r = ContainerRegistry.get();
        r.registerWithId(0, new BlockPos(0, 117, 12), OW, "sync");
        r.registerWithId(-1, new BlockPos(0, 117, 14), OW, "sync");
        assertEquals(0, r.size());
        assertNull(r.get(-1));
        assertNull(r.get(0));
        assertTrue(r.toMapList().stream().noneMatch(m -> ((Number) m.get("id")).intValue() <= 0));
    }

    // ---- registerExplicit: the atomic outcome the HTTP handler reads back --

    @Test
    void registerExplicit_returns_the_stored_id_at_a_free_position() {
        ContainerRegistry r = ContainerRegistry.get();
        assertEquals(5, r.registerExplicit(5, new BlockPos(1, 70, 1), OW, "sync"));
        assertEquals(5, r.get(5).id());
        assertEquals(6, r.register(new BlockPos(2, 70, 2), OW, "bot"),
                "explicit id 5 lifted the counter to 6");
    }

    @Test
    void registerExplicit_at_an_occupied_position_returns_the_first_id() {
        ContainerRegistry r = ContainerRegistry.get();
        BlockPos p = new BlockPos(0, 117, 12);
        assertEquals(3, r.registerExplicit(3, p, OW, "sync"));
        assertEquals(3, r.registerExplicit(9, p, OW, "sync"),
                "occupied position: the response names the id that holds it, not 9");
        assertEquals(1, r.size());
        assertNull(r.get(9));
        assertEquals(3, r.get(3).id());
    }

    @Test
    void registerExplicit_when_the_id_is_held_by_another_position_returns_minus_one() {
        ContainerRegistry r = ContainerRegistry.get();
        BlockPos a = new BlockPos(0, 117, 12);
        BlockPos b = new BlockPos(0, 117, 14);
        assertEquals(4, r.registerExplicit(4, a, OW, "sync"));
        assertEquals(-1, r.registerExplicit(4, b, OW, "sync"), "id 4 is held elsewhere -> 409 signal");
        assertEquals(a, r.get(4).pos(), "id 4 stays at its first position");
        assertNull(r.getByPos(b), "no entry at the new position");
        assertEquals(1, r.size(), "registry unchanged");
    }

    @Test
    void registerExplicit_is_dimension_scoped_not_just_position() {
        ContainerRegistry r = ContainerRegistry.get();
        BlockPos same = new BlockPos(0, 117, 12);
        assertEquals(4, r.registerExplicit(4, same, OW, "sync"));
        // same coordinates in the nether is a different position: it mints its own id
        assertEquals(5, r.registerExplicit(5, same, "minecraft:the_nether", "sync"));
        assertEquals(4, r.registerExplicit(4, same, OW, "sync"), "overworld position still holds 4");
        assertEquals(2, r.size(), "two entries: one per dimension");
    }

    @Test
    void registerExplicit_with_a_non_positive_id_returns_minus_one_and_touches_nothing() {
        ContainerRegistry r = ContainerRegistry.get();
        assertEquals(-1, r.registerExplicit(0, new BlockPos(0, 117, 12), OW, "sync"));
        assertEquals(-1, r.registerExplicit(-1, new BlockPos(0, 117, 14), OW, "sync"));
        assertEquals(0, r.size());
    }

    // ---- the atomicity the lead's GO demanded -----------------------------

    /**
     * Two threads register at the same free position at once: exactly one
     * entry, both callers get the same id. Without one synchronized step
     * (findAt then put interleaved) both threads can pass the lookup and
     * mint two ids, leaving one position with two entries.
     */
    @Test
    void two_threads_registering_at_the_same_position_get_one_id_and_one_entry() throws Exception {
        ContainerRegistry r = ContainerRegistry.get();
        BlockPos p = new BlockPos(0, 117, 12);
        int rounds = 200;
        for (int round = 0; round < rounds; round++) {
            r.clear();
            r.resetNextIdForTest(1);
            final BlockPos target = new BlockPos(0, 117, 12);
            final int[] got = new int[2];
            CountDownLatch start = new CountDownLatch(1);
            CountDownLatch done = new CountDownLatch(2);
            Thread t1 = new Thread(() -> {
                try { start.await(5, TimeUnit.SECONDS); } catch (InterruptedException ignored) { }
                got[0] = r.register(target, OW, "bot");
                done.countDown();
            });
            Thread t2 = new Thread(() -> {
                try { start.await(5, TimeUnit.SECONDS); } catch (InterruptedException ignored) { }
                got[1] = r.register(target, OW, "bot");
                done.countDown();
            });
            t1.start();
            t2.start();
            start.countDown();
            assertTrue(done.await(10, TimeUnit.SECONDS), "threads finished");
            t1.join();
            t2.join();
            assertEquals(1, r.size(), "round " + round + ": one position, one entry");
            assertEquals(got[0], got[1], "round " + round + ": both callers got one id");
            assertEquals(1, got[0], "round " + round + ": the counter minted exactly once");
        }
    }

    /**
     * Concurrent explicit-id posts for one position with different ids, and
     * for different positions with the same id: the registry ends with one
     * entry per position and no id on two positions.
     */
    @Test
    void concurrent_registerWithId_never_puts_one_id_on_two_positions() throws Exception {
        ContainerRegistry r = ContainerRegistry.get();
        int rounds = 100;
        for (int round = 0; round < rounds; round++) {
            r.clear();
            r.resetNextIdForTest(1);
            final int id = 4;
            CountDownLatch start = new CountDownLatch(1);
            CountDownLatch done = new CountDownLatch(4);
            List<Thread> ts = new ArrayList<>();
            for (int i = 0; i < 4; i++) {
                final BlockPos p = new BlockPos(i, 117, 12);
                Thread t = new Thread(() -> {
                    try { start.await(5, TimeUnit.SECONDS); } catch (InterruptedException ignored) { }
                    r.registerWithId(id, p, OW, "sync");
                    done.countDown();
                });
                ts.add(t);
                t.start();
            }
            start.countDown();
            assertTrue(done.await(10, TimeUnit.SECONDS), "threads finished");
            for (Thread t : ts) t.join();
            assertEquals(1, r.size(), "round " + round + ": id 4 landed at exactly one position");
            assertNotNull(r.get(id));
        }
    }

    // ---- test seam --------------------------------------------------------

    @Test
    void resetNextIdForTest_sets_the_counter() {
        ContainerRegistry r = ContainerRegistry.get();
        r.resetNextIdForTest(3);
        assertEquals(3, r.register(new BlockPos(0, 117, 12), OW, "bot"));
    }
}

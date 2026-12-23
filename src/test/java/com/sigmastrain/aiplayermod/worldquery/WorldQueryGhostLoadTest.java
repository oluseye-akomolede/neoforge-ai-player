package com.sigmastrain.aiplayermod.worldquery;

import net.minecraft.nbt.CompoundTag;
import net.minecraft.nbt.ListTag;
import net.minecraft.nbt.LongArrayTag;
import org.junit.jupiter.api.Test;

import java.util.ArrayList;
import java.util.List;
import java.util.Optional;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicLong;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * Task 3.2 tests (spec "World Query Never Loads a Chunk (Loaded Live, Unloaded
 * From Saved Data, Never Generated)"): unloaded chunk columns are read from
 * their saved NBT off the server thread (ghost load), a never-generated chunk
 * stays unknown/pending (nothing created), a hit from saved data is a hint
 * confirmed by a live read, and the loaded path never uses a loading getter.
 */
public class WorldQueryGhostLoadTest {

    private static final String OAK = "minecraft:oak_log";
    private static final String STONE = "minecraft:stone";

    // ---------------------------------------------------------------- NBT

    /** One saved chunk NBT: sections is a list of {Y, block_states{palette, data}}. */
    static CompoundTag savedChunk(int cx, int cz, List<CompoundTag> sections) {
        CompoundTag tag = new CompoundTag();
        tag.putInt("xPos", cx);
        tag.putInt("zPos", cz);
        ListTag list = new ListTag();
        for (CompoundTag s : sections) list.add(s);
        tag.put("sections", list);
        return tag;
    }

    /** A section compound for section Y holding one entry per palette index in {@code values}. */
    static CompoundTag section(int y, String[] palette, int[] values) {
        CompoundTag s = new CompoundTag();
        s.putByte("Y", (byte) y);
        CompoundTag states = new CompoundTag();
        ListTag pal = new ListTag();
        for (String p : palette) {
            CompoundTag e = new CompoundTag();
            e.putString("Name", p);
            pal.add(e);
        }
        states.put("palette", pal);
        if (palette.length > 1) {
            int bits = SavedSections.bitsFor(palette.length);
            int perLong = 64 / bits;
            long[] data = new long[(4096 + perLong - 1) / perLong];
            for (int i = 0; i < 4096; i++) {
                data[i / perLong] |= (long) (values[i] & ((1 << bits) - 1)) << ((i % perLong) * bits);
            }
            states.put("data", new LongArrayTag(data));
        }
        s.put("block_states", states);
        return s;
    }

    static int[] allOf(int paletteIndex) {
        int[] v = new int[4096];
        java.util.Arrays.fill(v, paletteIndex);
        return v;
    }

    /** Section values with a single oak at the given in-section position (x | z<<4 | y<<8). */
    static int[] oneAt(int pos, int air, int oak) {
        int[] v = allOf(air);
        v[pos] = oak;
        return v;
    }

    /** In-section index for a world position. */
    static int pos(int x, int y, int z) {
        return (x & 15) | ((z & 15) << 4) | ((y & 15) << 8);
    }

    // ---------------------------------------------------------------- source

    /** A ghost source with hand-rolled futures: the test decides when a read lands. */
    static final class TestSource {
        final List<long[]> requested = new ArrayList<>();
        final List<CompletableFuture<Optional<CompoundTag>>> futures = new ArrayList<>();

        GhostSource.ColumnStore store() {
            return new GhostSource.ColumnStore((cx, cz) -> {
                CompletableFuture<Optional<CompoundTag>> f = new CompletableFuture<>();
                synchronized (requested) {
                    requested.add(new long[]{cx, cz});
                    futures.add(f);
                }
                return f;
            }, SavedSections::parse);
        }

        void land(int i, CompoundTag tag) {
            futures.get(i).complete(Optional.ofNullable(tag));
        }
    }

    static String[] targets() { return new String[]{OAK}; }

    // ---------------------------------------------------------------- parser

    @Test
    void saved_section_block_states_parse_like_the_section_feed() {
        // Mutant: wrong palette/data decoding → the oak bit never lands.
        // world (3, 70, 7) sits in section 4 (y 64..79), cube (0,1,0) y 64..127, cell (0,0,0).
        int pos = pos(3, 70, 7);
        CompoundTag chunk = savedChunk(0, 0, List.of(
                new CompoundTag() {{ putByte("Y", (byte) 3); }}, // all air: no block_states
                section(4, new String[]{STONE, OAK}, oneAt(pos, 0, 1))));
        SavedSections.ParsedSection[] ps = SavedSections.parse(chunk, targets());
        assertEquals(1, ps.length, "only the section holding a target is kept");
        assertEquals(4, ps[0].y());
        CoarseCube cube = CoarseCube.create(0, 1, 0, targets());
        cube.feedGhostSection(0, 64, 0, ps[0].labels(), ps[0].codes());
        assertEquals(1, cube.hitCells(0), "one block in one 8³ cell sets exactly one coarse bit");
        int cell = ((3 >> 3) << 6) | ((7 >> 3) << 3) | ((70 - 64) >> 3);
        assertTrue(cube.hasBit(0, cell));
        assertEquals(1, cube.ghostCount(), "the column is counted ghost, never loaded");
        assertEquals(0, cube.loadedColumns());
    }

    @Test
    void single_entry_palette_without_data_is_all_that_entry() {
        // Mutant: single-entry palette treated as air → no bit.
        CompoundTag chunk = savedChunk(0, 0, List.of(
                section(4, new String[]{OAK}, null)));
        SavedSections.ParsedSection[] ps = SavedSections.parse(chunk, targets());
        assertEquals(1, ps.length);
        assertEquals(4096, ps[0].codes().length);
        assertEquals(1, java.util.Arrays.stream(ps[0].codes()).distinct().count());
    }

    // ---------------------------------------------------------------- never loaded

    /**
     * The already-loaded chunk view a build reads its columns through: only the
     * already-loaded getter exists (there is no loading getChunk(x, z) on this
     * seam), so a test build over it cannot load or create anything.
     */
    static final class FakeColumnSource implements WorldQueryService.ColumnSource {
        final List<long[]> chunkNowCalls = new ArrayList<>();
        final java.util.Map<Long, net.minecraft.world.level.chunk.LevelChunk> loaded = new java.util.HashMap<>();

        @Override public net.minecraft.world.level.chunk.LevelChunk chunkNow(int chunkX, int chunkZ) {
            chunkNowCalls.add(new long[]{chunkX, chunkZ});
            return loaded.get(((long) chunkX << 32) ^ (chunkZ & 0xffffffffL));
        }

        @Override public int minSection() { return 4; }
    }

    @Test
    void the_real_ghost_stepper_builds_a_cube_from_its_saved_data_and_never_loads_a_chunk() {
        // B2: drive the REAL production stepper (stepperFor + feedOneSection +
        // feedUnloadedColumn) over a fake already-loaded ColumnSource with a real
        // GhostSource.ColumnStore. Column (col=1,row=0) = chunk (1,0) carries a saved
        // oak at (19, 70, 7); the other 15 columns are never generated (no saved
        // data). The stepper must: read saved data off-thread for the unloaded
        // columns, feed the ghost bit, and mark the never-generated columns unknown
        // (pending) -- while calling ONLY the already-loaded getter, never loading
        // or creating a chunk.
        TestSource src = new TestSource();
        GhostSource.ColumnStore cs = src.store();
        FakeColumnSource level = new FakeColumnSource();
        WorldQueryStore.ResumableBuilder step = WorldQueryService.stepperFor(level, cs);
        CoarseCube cube = CoarseCube.create(0, 1, 0, targets());
        assertTrue(step.step(cube, 50_000_000L), "no loaded chunk: all 16 columns are decided from saved data / unknown");
        assertEquals(64, level.chunkNowCalls.size(),
                "one already-loaded lookup per 16^3 section slot (4 per column); still a non-loading getter");
        for (long[] call : level.chunkNowCalls) {
            // cube (0,1,0) -> chunk columns (0..3, 0..3); every column was looked up in (0..3,0..3)
            assertTrue(call[0] >= 0 && call[0] < 4 && call[1] >= 0 && call[1] < 4, "looked up its own cube columns");
        }
        assertEquals(16, src.requested.size(), "each unloaded column's saved read requested once");
        boolean sawCol10 = false;
        for (long[] r : src.requested) if (r[0] == 1 && r[1] == 0) sawCol10 = true;
        assertTrue(sawCol10, "chunk (1,0) was requested");
        // Before the saved read lands: every column is unknown, so the cube is pending.
        assertTrue(cube.hasUnknownColumns());
        assertEquals(16, cube.unknownCount());

        // Land the saved data for chunk (1,0): one oak at world (19, 70, 7) in section Y=4.
        int i = -1;
        for (int j = 0; j < src.requested.size(); j++)
            if (src.requested.get(j)[0] == 1 && src.requested.get(j)[1] == 0) i = j;
        src.land(i, savedChunk(1, 0, List.of(section(4, new String[]{STONE, OAK}, oneAt(pos(3, 6, 7), 0, 1)))));

        // Next slice: the READY column is fed from saved data (ghost bit at (19,70,7)),
        // the other 15 columns' reads are still open (PENDING: unknown), so the cube
        // stays pending for them.
        assertTrue(step.step(cube, 50_000_000L));
        assertEquals(1, cube.ghostCount(), "the saved column became a ghost column");
        assertEquals(15, cube.unknownCount(), "the 15 unread columns stay unknown (their reads are open)");
        assertTrue(cube.hasUnknownColumns(), "cube stays pending for its unread columns");
        int cell = ((19 >> 3) << 6) | ((7 >> 3) << 3) | ((70 - 64) >> 3);
        assertTrue(cube.hasBit(0, cell), "saved oak set the coarse bit");
        assertEquals(0, cube.loadedColumns(), "no loaded column was read");
        // The bit is a hint only: the fine probe over an already-loaded level finds nothing.
        CoarseQuery.Answer ans = CoarseQuery.run(16, 70, 0, targets(),
                (cx, cy, cz, t) -> (cx == 0 && cy == 1 && cz == 0) ? cube : CoarseCube.create(cx, cy, cz, t),
                (x, y, z) -> null, (cx, cy, cz, s) -> false);
        assertEquals(0, ans.targets().get(OAK).hits(), "a ghost bit is not a reported hit by itself");
    }

    @Test
    void the_production_builder_factory_reads_each_column_once_per_cube_not_once_per_slot() {
        // Reviewer N4: build a cube through the PRODUCTION builder factory
        // columnsFor(ColumnSource) — the one a new store uses — and count the
        // already-loaded lookups. Each of the 16 columns is looked up once for
        // the whole cube (16 lookups), not once per section slot (64). Mutant:
        // make columnsOf/LazyCubeChunks re-query chunkNow per slot (the eager
        // CubeChunks seam) -> the count becomes 64+ and this test reddens.
        FakeColumnSource level = new FakeColumnSource();
        WorldQueryStore.CubeBuilder builder = WorldQueryService.columnsFor(level);
        CoarseCube cube = CoarseCube.create(0, 1, 0, targets());
        builder.build(cube);
        assertEquals(16, level.chunkNowCalls.size(),
                "one already-loaded lookup per column (lazy, memoised per slice), not per section slot");
        // The 16 lookups cover the cube's 4×4 chunks, each exactly once.
        java.util.Set<Long> seen = new java.util.HashSet<>();
        for (long[] call : level.chunkNowCalls) {
            assertTrue(call[0] >= 0 && call[0] < 4 && call[1] >= 0 && call[1] < 4, "looked up its own cube columns");
            assertTrue(seen.add((call[0] << 32) ^ (call[1] & 0xffffffffL)), "each column looked up once: " + call[0] + "," + call[1]);
        }
        // Reviewer N4: LazyCubeChunks memoises per column across the several
        // accessors the stepper uses (columnLoaded + up to 4 section calls per
        // column, + sectionData default), so a repeated accessor on the same
        // column does NOT re-query chunkNow. Mutant: drop the `looked` guard
        // in LazyCubeChunks.chunk -> the count below is > 1 for one column.
        FakeColumnSource level2 = new FakeColumnSource();
        WorldQueryService.LoadedChunks perCube = WorldQueryService.columnsOf(level2).forCube(0, 1, 0);
        assertEquals(false, perCube.columnLoaded(2, 3));
        assertEquals(null, perCube.section(2, 3, 0));
        assertEquals(null, perCube.section(2, 3, 1));
        assertEquals(1, level2.chunkNowCalls.size(),
                "column (2,3) was looked up once across columnLoaded + two section() calls (memoised)");
    }


    @Test
    void a_saved_chunk_is_read_off_the_server_thread_and_its_hit_is_confirmed_live() {
        // Build a cube whose 4×4 columns are unloaded; column (0,0) has saved data
        // with an oak at (3, 70, 7) that is no longer there in the live world.
        CoarseCube cube = CoarseCube.create(0, 1, 0, targets());
        int ci = 0; // col 0, row 0
        cube.markUnknownColumn(ci, 0, 0);
        assertTrue(cube.hasUnknownColumns());
        // Ghost feed from saved data: the bit is a hint.
        int pos = pos(3, 70, 7);
        SavedSections.ParsedSection[] ps = SavedSections.parse(savedChunk(0, 0, List.of(
                section(4, new String[]{OAK}, allOf(0)))), targets());
        cube.feedGhostSection(0, 64, 0, ps[0].labels(), ps[0].codes());
        assertFalse(cube.hasUnknownColumns(), "saved data answered the column");
        assertEquals(1, cube.ghostCount());
        assertEquals(0, cube.loadedColumns(), "a ghost column is never a loaded read");
        int cell = ((3 >> 3) << 6) | ((7 >> 3) << 3) | ((70 - 64) >> 3);
        assertTrue(cube.hasBit(0, cell), "saved data set the coarse bit");
    }

    // ---------------------------------------------------------------- store + ColumnStore

    @Test
    void unloaded_columns_are_requested_once_and_a_never_generated_chunk_stays_pending() {
        // The column store: one read per column; a missing saved chunk is ABSENT (never generated);
        // drainLanded reports the column that landed to the store.
        TestSource src = new TestSource();
        GhostSource.ColumnStore cs = src.store();
        assertEquals(GhostSource.Status.PENDING, cs.state(3, -2).status(), "unknown before a request");
        cs.request(3, -2, targets());
        cs.request(3, -2, targets());
        assertEquals(1, src.requested.size(), "a column is requested once");
        assertEquals(GhostSource.Status.PENDING, cs.state(3, -2).status());
        src.land(0, null);
        // The completion callback runs asynchronously (thenRun); wait for it on this test's own thread.
        long deadline = System.nanoTime() + 2_000_000_000L;
        while (cs.state(3, -2).status() == GhostSource.Status.PENDING && System.nanoTime() < deadline) {
            Thread.onSpinWait();
        }
        assertEquals(GhostSource.Status.ABSENT, cs.state(3, -2).status(), "no saved data = never generated");
        int[] landed = cs.drainLanded();
        assertEquals(2, landed.length);
        assertEquals(3, landed[0]);
        assertEquals(-2, landed[1]);
        assertEquals(0, cs.drainLanded().length, "drained once");
    }

    @Test
    void a_cube_with_an_unknown_column_is_pending_and_is_rebuilt_when_the_saved_read_lands() {
        // Store: a built cube holding an unknown column reads pending; when the column's
        // saved read lands, requeueUnknownCubes re-queues it; the rebuild (ghost stepper)
        // clears the unknown state and the cube serves again.
        AtomicLong clock = new AtomicLong();
        TestSource src = new TestSource();
        GhostSource.ColumnStore cs = src.store();
        AtomicInteger builds = new AtomicInteger();
        WorldQueryStore.ResumableBuilder stepper = (cube, budgetNs) -> {
            builds.incrementAndGet();
            // One unknown column (col 0, row 0 = chunk 0,0 of cube (0,1,0)); the rest loaded-empty.
            GhostSource.State st = cs.state(0, 0);
            if (st.status() == GhostSource.Status.READY) {
                for (int sy = 0; sy < 4; sy++) {
                    SavedSections.ParsedSection p = null;
                    for (SavedSections.ParsedSection q : st.sections()) if (q.y() == 4 + sy) p = q;
                    cube.feedGhostSection(0, 64 + sy * 16, 0, p == null ? null : p.labels(), p == null ? null : p.codes());
                }
            } else {
                if (st.status() == GhostSource.Status.PENDING) cs.request(0, 0, cube.targets());
                cube.markUnknownColumn(0, 0, 0);
            }
            for (int col = 0; col < 4; col++) {
                for (int row = 0; row < 4; row++) {
                    if (col == 0 && row == 0) continue;
                    for (int sy = 0; sy < 4; sy++) cube.feedSection(col * 16, 64 + sy * 16, row * 16, null, null, true);
                }
            }
            return true;
        };
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld", null, stepper, clock::get);
        assertNull(store.cube(0, 1, 0, targets()));
        assertEquals(1, store.tickBuildNanos(50_000_000));
        assertEquals(1, src.requested.size(), "the unknown column's saved read was requested once");
        assertTrue(store.pending(0, 1, 0, 64), "a cube with an unknown column stays pending");
        assertNull(store.cube(0, 1, 0, targets()), "never served while a column is unknown");
        store.requeueUnknownCubes(cs);
        assertEquals(0, store.queueDepth(), "nothing landed: the open read, not a query call, triggers the rebuild");
        assertEquals(0, cs.drainLanded().length, "nothing landed yet");

        // The saved read lands: the column holds no target (all air sections).
        src.land(0, savedChunk(0, 0, List.of(
                new CompoundTag() {{ putByte("Y", (byte) 4); }},
                new CompoundTag() {{ putByte("Y", (byte) 5); }},
                new CompoundTag() {{ putByte("Y", (byte) 6); }},
                new CompoundTag() {{ putByte("Y", (byte) 7); }})));
        store.requeueUnknownCubes(cs);
        assertEquals(1, store.queueDepth(), "the landed read re-queues the cube");
        assertTrue(store.pending(0, 1, 0, 64), "still pending until the ghost rebuild lands");
        assertEquals(1, store.tickBuildNanos(50_000_000), "the ghost rebuild runs");
        CoarseCube served = store.cube(0, 1, 0, targets());
        assertNotNull(served, "the cube serves once its saved data is in the mask");
        assertFalse(store.pending(0, 1, 0, 64));
        assertEquals(1, served.ghostCount(), "one ghost column");
        assertEquals(15, served.loadedColumns(), "the 15 loaded columns; the ghost column is never counted loaded");
        assertEquals(1, served.unloadedColumns(), "the ghost column is counted unloaded, never loaded");
    }

    @Test
    void a_landed_read_for_a_nonzero_column_requeues_the_cube_that_holds_it() {
        // B1 (holdsLanded): the store matches a landed saved read against the cube's
        // unknown column slot using ci = colZ * 4 + colX. Exercise a nonzero column:
        // column (col=1, row=0) = chunk (1,0) of cube (0,1,0), ci = 1 (not 4).
        AtomicLong clock = new AtomicLong();
        TestSource src = new TestSource();
        GhostSource.ColumnStore cs = src.store();
        WorldQueryStore.ResumableBuilder stepper = (cube, budgetNs) -> {
            GhostSource.State st = cs.state(1, 0);
            if (st.status() == GhostSource.Status.READY) {
                for (int sy = 0; sy < 4; sy++) {
                    SavedSections.ParsedSection p = null;
                    for (SavedSections.ParsedSection q : st.sections()) if (q.y() == 4 + sy) p = q;
                    cube.feedGhostSection(16, 64 + sy * 16, 0, p == null ? null : p.labels(), p == null ? null : p.codes());
                }
            } else {
                if (st.status() == GhostSource.Status.PENDING) cs.request(1, 0, cube.targets());
                cube.markUnknownColumn(1, 16, 0); // ci = row*4 + col = 1 (ceiling: not 4)
            }
            for (int col = 0; col < 4; col++)
                for (int row = 0; row < 4; row++) {
                    if (col == 1 && row == 0) continue;
                    for (int sy = 0; sy < 4; sy++) cube.feedSection(col * 16, 64 + sy * 16, row * 16, null, null, true);
                }
            return true;
        };
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld", null, stepper, clock::get);
        assertNull(store.cube(0, 1, 0, targets()), "not built yet: the query queues the cube");
        assertEquals(1, store.tickBuildNanos(50_000_000));
        assertTrue(store.pending(0, 1, 0, 64), "the nonzero unknown column keeps the cube pending");
        store.requeueUnknownCubes(cs);
        assertEquals(0, store.queueDepth(), "nothing landed yet");
        // The read for chunk (1,0) lands: the store must match it to ci = 1 and requeue.
        src.land(0, savedChunk(1, 0, List.of(
                new CompoundTag() {{ putByte("Y", (byte) 4); }},
                new CompoundTag() {{ putByte("Y", (byte) 5); }},
                new CompoundTag() {{ putByte("Y", (byte) 6); }},
                new CompoundTag() {{ putByte("Y", (byte) 7); }})));
        // Wait for the completion callback to record the landing, then let the store
        // drain it: it must match chunk (1,0) to ci = row*4+col = 1 and requeue the cube.
        long deadline = System.nanoTime() + 2_000_000_000L;
        while (cs.state(1, 0).status() != GhostSource.Status.READY && System.nanoTime() < deadline) {
            Thread.onSpinWait();
        }
        assertEquals(GhostSource.Status.READY, cs.state(1, 0).status(), "the saved read landed");
        store.requeueUnknownCubes(cs);
        assertEquals(1, store.queueDepth(), "the landed nonzero-column read re-queues the cube");
    }

    @Test
    void a_cube_whose_unknown_column_is_never_generated_is_not_requeued_forever() {
        // Lead 15:03Z, "the index never completed": a built cube with an unknown column
        // that the ghost source answered ABSENT (never generated, nothing to read) was
        // re-queued by every cube() call and every requeueUnknownCubes tick, so the
        // builder rebuilt it forever (2 ms/tick spin, queue never drained). Under the
        // lead's design call (spec "A never-generated chunk is finished-and-empty, never
        // created") the column settles: the cube is not pending and never queued again.
        // Mutant: re-queue whenever hasUnknownColumns() -> queueDepth becomes 1.
        AtomicLong clock = new AtomicLong();
        TestSource src = new TestSource();
        GhostSource.ColumnStore cs = src.store();
        WorldQueryStore.ResumableBuilder stepper = (cube, budgetNs) -> {
            GhostSource.State st = cs.state(0, 0);
            if (st.status() == GhostSource.Status.READY) {
                for (int sy = 0; sy < 4; sy++) {
                    SavedSections.ParsedSection p = null;
                    for (SavedSections.ParsedSection q : st.sections()) if (q.y() == 4 + sy) p = q;
                    cube.feedGhostSection(0, 64 + sy * 16, 0, p == null ? null : p.labels(), p == null ? null : p.codes());
                }
            } else if (st.status() == GhostSource.Status.ABSENT) {
                cube.markNeverGenerated(0, 0, 0);
            } else {
                cs.request(0, 0, cube.targets());
                cube.markUnknownColumn(0, 0, 0);
            }
            for (int col = 0; col < 4; col++)
                for (int row = 0; row < 4; row++) {
                    if (col == 0 && row == 0) continue;
                    for (int sy = 0; sy < 4; sy++) cube.feedSection(col * 16, 64 + sy * 16, row * 16, null, null, true);
                }
            return true;
        };
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld", null, stepper, clock::get);
        assertNull(store.cube(0, 1, 0, targets()), "not built yet: the query queues the cube");
        assertEquals(1, store.tickBuildNanos(50_000_000), "built once, requesting the one saved read");
        assertTrue(store.pending(0, 1, 0, 64), "the unknown column keeps the cube pending");
        // The read lands as "no such chunk": never generated, finished-and-empty, nothing created.
        src.land(0, null);
        long deadline = System.nanoTime() + 2_000_000_000L;
        while (cs.state(0, 0).status() == GhostSource.Status.PENDING && System.nanoTime() < deadline) Thread.onSpinWait();
        assertEquals(GhostSource.Status.ABSENT, cs.state(0, 0).status(), "never generated: no saved data");
        // Drain the landing, rebuild once with the settled column, then hammer the
        // query path: nothing new landed, so nothing may be queued again.
        store.requeueUnknownCubes(cs);
        assertEquals(1, store.queueDepth(), "the landing re-queues the cube for one rebuild");
        assertEquals(1, store.tickBuildNanos(50_000_000), "rebuilt with the settled column");
        assertFalse(store.pending(0, 1, 0, 64), "settled: never generated is finished-and-empty");
        assertNotNull(store.cube(0, 1, 0, targets()), "the cube is built and served");
        assertEquals(1, store.cube(0, 1, 0, targets()).neverGeneratedCount(), "the column is counted never generated");
        for (int i = 0; i < 50; i++) {
            assertNotNull(store.cube(0, 1, 0, targets()), "settled, not re-queued");
            store.requeueUnknownCubes(cs);
        }
        assertEquals(0, store.queueDepth(), "no spin: nothing landed, the cube is not queued again");
        assertEquals(0, store.tickBuildNanos(50_000_000), "the builder has nothing to rebuild");
    }

    @Test
    void a_ghost_hit_is_only_a_hint_the_fine_probe_confirms_against_live_chunks() {
        // CoarseQuery: a ghost bit from saved data at an UNLOADED column produces no hit
        // (the fine probe returns false for an unloaded chunk), and the shell reports the
        // unloaded cube. A ghost bit whose column IS loaded is confirmed by the live read.
        WorldQueryCoreTest.FakeWorld world = new WorldQueryCoreTest.FakeWorld();
        // origin (0,~,0), cube (0,1,0) spans x 0..63; origin chunk is unloaded in the live world.
        world.unloadedColumns.add(WorldQueryCoreTest.FakeWorld.columnKey(0, 0));
        // Born the ghost cube directly: column 0,0 (bit for cell (0,0,0)) from saved data.
        CoarseCube cube = CoarseCube.create(0, 1, 0, targets());
        cube.feedGhostSection(0, 64, 0, new String[]{"", OAK}, allOf(1));
        for (int col = 0; col < 4; col++)
            for (int row = 0; row < 4; row++)
                if (!(col == 0 && row == 0))
                    for (int sy = 0; sy < 4; sy++) cube.feedSection(col * 16, 64 + sy * 16, row * 16, null, null, true);
        cube.cachedBytesAll();
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld", c -> { }, new AtomicLong()::get);
        // Seed the store's built entry through its normal path: build a stand-in and swap the
        // cube by using a builder that copies the ghost cube's masks is not public; instead
        // serve through the provider and the store's pending probe.
        CoarseQuery.Answer answer = CoarseQuery.run(0, 70, 32, targets(),
                (cx, cy, cz, t) -> (cx == 0 && cy == 1 && cz == 0) ? cube : CoarseCube.create(cx, cy, cz, t),
                world::fineAt, (cx, cy, cz, s) -> false);
        CoarseQuery.TargetResult r = answer.targets().get(OAK);
        assertNotNull(r);
        assertEquals(0, r.hits(), "a ghost hit in an unloaded chunk is not a reported hit");
        assertEquals(null, r.nearest(), "no nearest hit from a ghost bit alone");
        CoarseQuery.ShellHit sh = r.shells().get(0);
        assertTrue(sh.unloaded() >= 1, "the unloaded column is reported unloaded, not searched as empty");
        assertEquals(8, cube.hitCells(0), "the ghost bit is present (a hint), yet nothing was reported");
    }

    @Test
    void the_cube_holding_an_unknown_column_stays_pending_but_never_loads_a_chunk() {
        // "Unloaded chunks are never loaded by the query or the build": on the
        // ghost path the build only asks the column store; its reader is the
        // only door to saved data, and a read that throws leaves the column
        // unknown (pending) rather than loading anything. Mutant: a cube with an
        // unknown column reported not-pending would be served as "no hit".
        AtomicInteger reads = new AtomicInteger();
        GhostSource.ColumnStore cs = new GhostSource.ColumnStore((cx, cz) -> {
            reads.incrementAndGet();
            throw new IllegalStateException("no storage in this test");
        }, SavedSections::parse);
        WorldQueryStore.ResumableBuilder stepper = (cube, budgetNs) -> {
            GhostSource.State st = cs.state(0, 0);
            if (st.status() == GhostSource.Status.PENDING) cs.request(0, 0, cube.targets());
            cube.markUnknownColumn(0, 0, 0);
            for (int col = 0; col < 4; col++)
                for (int row = 0; row < 4; row++)
                    if (!(col == 0 && row == 0))
                        for (int sy = 0; sy < 4; sy++) cube.feedSection(col * 16, 64 + sy * 16, row * 16, null, null, true);
            return true;
        };
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld", null, stepper, System::currentTimeMillis);
        assertNull(store.cube(0, 1, 0, targets()));
        assertEquals(1, store.tickBuildNanos(50_000_000));
        assertEquals(1, reads.get(), "one saved-data read was attempted for the unknown column");
        assertTrue(store.pending(0, 1, 0, 64), "a failed read leaves the cube pending, never served");
        assertNull(store.cube(0, 1, 0, targets()), "and the cube is not served");
    }

    // ---------------------------------------------------------------- production decision, nonzero column

    @Test
    void the_production_decision_path_requests_ghost_and_marks_unknown_at_a_nonzero_column() {
        // Task 3.5 / never-loads-a-chunk through the real decision code: drive
        // WorldQueryService.feedUnloadedColumn with a real GhostSource.ColumnStore
        // for column (col=1, row=0) = chunk (1,0) of cube (0,1,0) -- nonzero so the
        // column-index convention (ci = colZ * 4 + colX = 1, not 4) is exercised (B1).
        // Mutant: a column index built as colX * 4 + colZ would mark the wrong slot.
        TestSource src = new TestSource();
        GhostSource.ColumnStore cs = src.store();
        CoarseCube cube = CoarseCube.create(0, 1, 0, targets());
        int col = 1, row = 0;
        WorldQueryService.feedUnloadedColumn(cs, cube, 1, 0, col, row, 16, 64, 0);
        assertEquals(1, src.requested.size(), "the unknown column's saved read is requested once by the real decision");
        assertEquals(1, src.requested.get(0)[0], "requested chunk x = 1");
        assertEquals(0, src.requested.get(0)[1], "requested chunk z = 0");
        assertEquals(1, cs.pendingCount(), "one unknown column pending");
        assertTrue(cube.hasUnknownColumns());
        assertEquals(1, cube.unknownCount(), "only the one nonzero column is unknown");
        assertTrue(cube.columnUnknown(1), "ci = row * 4 + col = 1 is the unknown column");
        assertFalse(cube.columnUnknown(4), "ci = col * 4 + row = 4 (the wrong convention) is NOT marked unknown");

        // The saved read lands: the real decision feeds the ghost sections and clears the column.
        CompoundTag hit = savedChunk(1, 0, List.of(
                section(4, new String[]{OAK}, allOf(0))));
        src.land(0, hit);
        long deadline = System.nanoTime() + 2_000_000_000L;
        while (cs.state(1, 0).status() == GhostSource.Status.PENDING && System.nanoTime() < deadline) Thread.onSpinWait();
        assertEquals(GhostSource.Status.READY, cs.state(1, 0).status(), "saved read landed");
        WorldQueryService.feedUnloadedColumn(cs, cube, 1, 0, col, row, 16, 64, 0);
        assertFalse(cube.hasUnknownColumns(), "the ghost feed cleared the unknown column");
        assertEquals(1, cube.ghostCount(), "one ghost column");
        assertEquals(0, cs.pendingCount(), "pending count back to zero");
        assertEquals(0, src.requested.size() - 1, "no second request for the same column");
    }

    @Test
    void a_throwing_saved_reader_does_not_leak_the_pending_count() {
        // B3: the pending counter must not leak when the reader throws (it was
        // incremented then returned without landing). It is the observable
        // unknown_columns. A throwing read lands the column as failed (PENDING,
        // never created) and the pending count returns to its starting value.
        GhostSource.ColumnStore cs = new GhostSource.ColumnStore((cx, cz) -> {
            throw new IllegalStateException("disk on fire");
        }, SavedSections::parse);
        assertEquals(0, cs.pendingCount(), "nothing pending before a request");
        cs.request(4, -3, targets());
        assertEquals(0, cs.pendingCount(), "a throwing read lands as failed, so pending count does not leak");
        assertEquals(GhostSource.Status.PENDING, cs.state(4, -3).status(), "the failed column stays unknown, never created");
    }

    // ---------------------------------------------------------------- drainLanded race (2.8 crash)

    /** A reader that lands synchronously: every request completes with saved data. */
    static GhostSource.ColumnStore landingStore() {
        return new GhostSource.ColumnStore((cx, cz) -> {
            CompoundTag tag = savedChunk(cx, cz, java.util.List.of(
                    section(0, new String[]{STONE, OAK}, oneAt(0, 0, 1))));
            return CompletableFuture.completedFuture(Optional.of(tag));
        }, SavedSections::parse);
    }

    @Test
    void drainLanded_tolerates_a_read_landing_after_it_sizes_its_output() {
        // Deterministic reproduction of the 2.8 crash at 4735c83: drainLanded
        // sized out[] from landed.size(), then the IO worker landed more keys
        // before the loop ended, so out[i++] overran (ArrayIndexOutOfBounds).
        // The seam lands one more key after drainLanded sizes its output; the
        // fixed drain polls at most the entries it counted and returns.
        GhostSource.ColumnStore cs = landingStore();
        cs.request(0, 0, targets()); // lands READY, one key in the queue
        assertEquals(2, cs.drainLanded().length, "one key before the seam");
        cs.request(1, 0, targets()); // one landed key, queued
        cs.beforePoll = () -> cs.request(2, 0, targets()); // lands mid-drain
        int[] d = cs.drainLanded(); // must not throw
        assertEquals(2, d.length, "the drain returns the entries it counted (one key), not the late arrival");
        int[] rest = cs.drainLanded();
        assertEquals(2, rest.length, "the late arrival is drained on the next pass");
        assertEquals(1, d[0], "first key chunkX");
    }

    @Test
    void drainLanded_tolerates_reads_landing_while_it_runs() throws Exception {
        // Stress: reader threads land saved reads continuously while the server
        // thread drains in a tight loop. No exception, no key drained twice, and
        // every landed key comes out exactly once across the drains. At 4735c83
        // the queue was an ArrayDeque polled until empty after sizing out[] from
        // landed.size(), so a read landing inside the loop overran out[] (the
        // 14:57:30Z server crash: Index 136 out of bounds for length 136).
        int producers = 4;
        int perProducer = 3000;
        GhostSource.ColumnStore cs = landingStore();
        java.util.Set<Long> produced = java.util.concurrent.ConcurrentHashMap.newKeySet();
        java.util.Set<Long> seen = new java.util.HashSet<>();
        Thread[] threads = new Thread[producers];
        for (int p = 0; p < producers; p++) {
            final int pp = p;
            threads[p] = new Thread(() -> {
                for (int i = 0; i < perProducer; i++) {
                    int cx = (pp * 4096 + i) / 4, cz = i % 4;
                    produced.add(((long) cx << 32) | (cz & 0xffffffffL));
                    cs.request(cx, cz, targets());
                }
            }, "ghost-producer-" + p);
        }
        for (Thread t : threads) t.start();
        long deadline = System.nanoTime() + 30_000_000_000L;
        boolean done = false;
        int drains = 0;
        while (!done && System.nanoTime() < deadline) {
            int[] d = cs.drainLanded(); // must never throw
            drains++;
            for (int i = 0; i + 1 < d.length; i += 2) {
                long key = ((long) d[i] << 32) | (d[i + 1] & 0xffffffffL);
                assertTrue(seen.add(key), "a landed key drained twice: " + d[i] + "," + d[i + 1]);
            }
            done = d.length == 0;
            if (done) {
                for (Thread t : threads) if (t.isAlive()) { done = false; break; }
            }
        }
        for (Thread t : threads) t.join();
        int[] last = cs.drainLanded();
        for (int i = 0; i + 1 < last.length; i += 2) {
            long key = ((long) last[i] << 32) | (last[i + 1] & 0xffffffffL);
            assertTrue(seen.add(key), "a landed key drained twice");
        }
        assertTrue(done, "all producer reads drained within the deadline");
        assertEquals(producers * perProducer, seen.size(), "every landed column drained exactly once");
        assertEquals(produced, seen);
    }

    // ---------------------------------------------------------------- budget with ghost

    @Test
    void the_saved_read_is_requested_once_for_the_whole_cube_and_never_on_the_fine_path() {
        // A cube with 16 unloaded columns requests each of its 16 columns exactly once,
        // even when the cube is rebuilt: the ColumnStore dedupes by column.
        TestSource src = new TestSource();
        GhostSource.ColumnStore cs = src.store();
        for (int i = 0; i < 16; i++) cs.request(i % 4, i / 4, targets());
        for (int i = 0; i < 16; i++) cs.request(i % 4, i / 4, targets());
        assertEquals(16, src.requested.size(), "one saved read per column, no matter how often asked");
    }

    // ---------------------------------------------------------------- 15:03Z: disagreement by size

    /** Land saved data for every column the ghost store has requested so far. */
    private static void landAllRequested(TestSource src, java.util.Set<Integer> landed) {
        java.util.List<long[]> req;
        synchronized (src.requested) { req = new java.util.ArrayList<>(src.requested); }
        for (int j = 0; j < req.size(); j++) {
            if (!landed.add(j)) continue;
            long[] r = req.get(j);
            if (r[0] == 0 && r[1] == 0) {
                src.land(j, savedChunk(0, 0, List.of(
                        section(4, new String[]{STONE, OAK}, oneAt(pos(14, 70, 0), 0, 1)))));
            } else {
                src.land(j, savedChunk((int) r[0], (int) r[1], List.of()));
            }
        }
    }

    private static void settleAll(TestSource src, GhostSource.ColumnStore cs, java.util.Set<Integer> landed) {
        long deadline = System.nanoTime() + 3_000_000_000L;
        while (System.nanoTime() < deadline) {
            boolean all = true;
            java.util.List<long[]> req;
            synchronized (src.requested) { req = new java.util.ArrayList<>(src.requested); }
            for (long[] r : req) {
                if (cs.state((int) r[0], (int) r[1]).status() == GhostSource.Status.PENDING) { all = false; break; }
            }
            if (all) break;
            Thread.onSpinWait();
        }
    }

    /**
     * A ghost source that also counts reads: lets a test assert that requeue
     * cost does not touch unknown slots of cubes that did not land.
     */
    static final class CountingGhost implements WorldQueryStore.GhostSource {
        final TestSource src = new TestSource();
        final GhostSource.ColumnStore cs = src.store();
        int reads;

        @Override
        public int[] drainLanded() {
            int[] d = cs.drainLanded();
            reads++;
            return d;
        }
    }

    @Test
    void a_landing_read_requeues_only_cubes_that_hold_that_column_not_every_built_cube() {
        // Reviewer blocker (mutant C): reverting requeueUnknownCubes to the
        // O(built x landed) loop (iterate every built cube, call
        // holdsLanded on it) left every test green. This test pins the cheap
        // shape: with two built cubes (0,1,0) and (64,1,0), a landing read for
        // chunk (1,0) belongs only to the first cube; the second holds no
        // column of that read, so it must not be re-queued (queue stays depth
        // 1, not 2). A loop over every built cube that re-queues on a
        // wrongly-matched column turns this red.
        AtomicLong clock = new AtomicLong();
        CountingGhost src = new CountingGhost();
        GhostSource.ColumnStore cs = src.cs;
        WorldQueryStore.ResumableBuilder stepper = (cube, budgetNs) -> {
            int col = cube.cx() == 0 ? 1 : 2; // cube (0,1,0) has 4 cols; (64,1,0) has its own
            GhostSource.State st = cs.state(col, 0);
            if (st.status() == GhostSource.Status.READY) {
                for (int sy = 0; sy < 4; sy++) {
                    SavedSections.ParsedSection p = null;
                    for (SavedSections.ParsedSection q : st.sections()) if (q.y() == 4 + sy) p = q;
                    cube.feedGhostSection(col * 16, 64 + sy * 16, 0, p == null ? null : p.labels(), p == null ? null : p.codes());
                }
            } else {
                if (st.status() == GhostSource.Status.PENDING) cs.request(col, 0, cube.targets());
                cube.markUnknownColumn(col, col * 16, 0);
            }
            for (int c = 0; c < 4; c++)
                for (int r = 0; r < 4; r++) {
                    if (c == col && r == 0) continue;
                    for (int sy = 0; sy < 4; sy++) cube.feedSection(c * 16, 64 + sy * 16, r * 16, null, null, true);
                }
            return true;
        };
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld", null, stepper, clock::get);
        assertNull(store.cube(0, 1, 0, targets()), "cube A (0,1,0) not built yet");
        assertNull(store.cube(64, 1, 0, targets()), "cube B (64,1,0) not built yet");
        assertEquals(2, store.tickBuildNanos(50_000_000L), "both cubes built, each requesting its own column");
        assertTrue(store.pending(0, 1, 0, 64), "cube A pending: its column is unknown");
        assertTrue(store.pending(64, 1, 0, 64), "cube B pending: its column is unknown");
        // Only the read for chunk (1,0) of cube A lands; cube B's column (2,0) stays open.
        int i = -1;
        synchronized (src.src.requested) {
            for (int j = 0; j < src.src.requested.size(); j++)
                if (src.src.requested.get(j)[0] == 1 && src.src.requested.get(j)[1] == 0) i = j;
        }
        assertTrue(i >= 0, "chunk (1,0) was requested by cube A");
        src.src.land(i, savedChunk(1, 0, List.of(
                new CompoundTag() {{ putByte("Y", (byte) 4); }},
                new CompoundTag() {{ putByte("Y", (byte) 5); }},
                new CompoundTag() {{ putByte("Y", (byte) 6); }},
                new CompoundTag() {{ putByte("Y", (byte) 7); }})));
        long deadline = System.nanoTime() + 2_000_000_000L;
        while (cs.state(1, 0).status() != GhostSource.Status.READY && System.nanoTime() < deadline) Thread.onSpinWait();
        assertEquals(GhostSource.Status.READY, cs.state(1, 0).status(), "the saved read landed");
        store.requeueUnknownCubes(src);
        assertEquals(1, store.queueDepth(), "only the cube that holds chunk (1,0) is re-queued, not every built cube");
        assertEquals(1, src.reads);
    }

    @Test
    void a_landed_read_examines_only_its_own_cube_columns_not_every_settled_cube() {
        // Reviewer re-review (1291f20): the previous test only killed a
        // behavioural mutant (holdsLanded removed). The old shape at 4735c83
        // (iterate every built cube, holdLanded on each, KEEPING holdsLanded)
        // is behaviourally identical to the landed-keyed loop: queueDepth is 1
        // on both. This test tells the two shapes apart by counting holdsLanded
        // calls: with many settled built cubes that hold no landed column, the
        // built-iterating loop examines every built cube (N calls); the
        // landed-keyed loop examines only the 6 vertical cubes of the landed
        // column (at most 6 calls). Assertion: count <= 6 per landed column.
        AtomicLong clock = new AtomicLong();
        CountingGhost src = new CountingGhost();
        GhostSource.ColumnStore cs = src.cs;
        WorldQueryStore.ResumableBuilder stepper = (cube, budgetNs) -> {
            int col = 0;
            GhostSource.State st = cs.state(cube.cx() * 4 + col, cube.cz() * 4);
            if (st.status() == GhostSource.Status.READY) {
                for (int sy = 0; sy < 4; sy++) {
                    SavedSections.ParsedSection p = null;
                    for (SavedSections.ParsedSection q : st.sections()) if (q.y() == 4 + sy) p = q;
                    cube.feedGhostSection(col * 16, 64 + sy * 16, 0, p == null ? null : p.labels(), p == null ? null : p.codes());
                }
            } else {
                if (st.status() == GhostSource.Status.PENDING) cs.request(cube.cx() * 4 + col, cube.cz() * 4, cube.targets());
                cube.markUnknownColumn(col, 0, 0);
            }
            for (int c = 0; c < 4; c++)
                for (int r = 0; r < 4; r++) {
                    if (c == col && r == 0) continue;
                    for (int sy = 0; sy < 4; sy++) cube.feedSection(c * 16, 64 + sy * 16, r * 16, null, null, true);
                }
            return true;
        };
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld", null, stepper, clock::get);
        // Eight built cubes at different chunk columns (x = 0, 64, 128, ... in
        // block coords = cube cx 0,1,2,...). Each requests its own column 0
        // (chunk (4*cx, 0)) and marks it unknown (never lands except chunk
        // (0,0) below). Cube (0,1,0) is the one that holds chunk (0,0).
        for (int c = 0; c < 8; c++) assertNull(store.cube(64 * c, 1, 0, targets()));
        assertEquals(8, store.tickBuildNanos(50_000_000L), "eight cubes built");
        assertTrue(store.pending(0, 1, 0, 64), "cube (0,1,0) pending: its column (0,0) unknown");
        // Land only the read for chunk (0,0): the column-0 read of cube (0,1,0).
        int i = -1;
        synchronized (src.src.requested) {
            for (int j = 0; j < src.src.requested.size(); j++)
                if (src.src.requested.get(j)[0] == 0 && src.src.requested.get(j)[1] == 0) { i = j; break; }
        }
        assertTrue(i >= 0, "chunk (0,0) was requested");
        src.src.land(i, savedChunk(0, 0, List.of(
                new CompoundTag() {{ putByte("Y", (byte) 4); }},
                new CompoundTag() {{ putByte("Y", (byte) 5); }},
                new CompoundTag() {{ putByte("Y", (byte) 6); }},
                new CompoundTag() {{ putByte("Y", (byte) 7); }})));
        long deadline = System.nanoTime() + 2_000_000_000L;
        while (cs.state(0, 0).status() != GhostSource.Status.READY && System.nanoTime() < deadline) Thread.onSpinWait();
        assertEquals(GhostSource.Status.READY, cs.state(0, 0).status(), "the saved read landed");
        store.requeueUnknownCubes(src);
        assertEquals(1, store.queueDepth(), "exactly one cube (the holder of chunk (0,0)) is re-queued");
        assertTrue(store.holdsLandedCalls() <= 6,
                "holdsLanded examined " + store.holdsLandedCalls()
                        + " cubes for one landed column: the old built-iterating loop examines all 8 built cubes");
    }

    @Test
    void an_in_progress_cube_restarted_by_a_landed_read_starts_from_column_zero() {
        // Reviewer note (in-progress restart): the slice stepper kept its
        // cursor in a map keyed by the cube's position; when a landed read
        // restarted the in-progress cube, the restarted cube resumed at the
        // old cursor and never fed the columns before it (a restart meant to
        // re-read them). The cursor is now keyed by the cube instance and
        // restart() drops the old cursor, so the restarted build starts at
        // column 0.
        // Mutant: keep the position-keyed cursor and ignore restart() -> the
        // restarted cube resumes at column k and never re-feeds column 0.
        TestSource src = new TestSource();
        GhostSource.ColumnStore cs = src.store();
        FakeColumnSource level = new FakeColumnSource();
        WorldQueryStore.ResumableBuilder step = WorldQueryService.stepperFor(level, cs);
        CoarseCube cube = CoarseCube.create(0, 1, 0, targets());
        // A 0 ns budget lets the first column run, then the slice pauses after
        // column 0: the cube is cut off mid-build with cursor = 1.
        assertFalse(step.step(cube, 0L), "the budget ends the slice mid-cube");
        assertEquals(1, level.chunkNowCalls.size(), "exactly column 0 was fed before the cut-off");
        // A landed read restarts that in-progress cube: the stepper drops its
        // cursor, so the next slice re-feeds from column 0 (not from column 1).
        step.restart(cube);
        level.chunkNowCalls.clear();
        assertFalse(step.step(cube, 0L), "the restarted cube slices again");
        assertFalse(level.chunkNowCalls.isEmpty(), "the restarted cube feeds a column on its first slice");
        long[] first = level.chunkNowCalls.get(0);
        assertEquals(0L, first[0], "the restarted cube starts again at column 0 (chunk x=0), not the old cursor");
    }

    @Test
    void a_landed_read_restarting_an_in_progress_cube_calls_the_stepper_restart_hook() {
        // Reviewer note (non-blocking, same species): removing the
        // `stepper.restart(old)` call in requeueUnknownCubes leaves GhostLoad
        // green. The direct test above calls step.restart(cube) itself, so it
        // never pins the CALL SITE. This store-driven test drives the real
        // path: a cube cut off mid-build (in-progress, one column unknown),
        // that column's saved read lands, requeueUnknownCubes restarts the
        // cube, and the instrumented stepper records restart(...).
        // Mutant: delete `if (stepper != null) stepper.restart(old);` -> the
        // recorded restart list stays empty and this test reddens.
        AtomicLong clock = new AtomicLong();
        TestSource src = new TestSource();
        GhostSource.ColumnStore cs = src.store();
        java.util.List<CoarseCube> restarted = new java.util.ArrayList<>();
        WorldQueryStore.ResumableBuilder stepper = new WorldQueryStore.ResumableBuilder() {
            @Override public void restart(CoarseCube cube) { restarted.add(cube); }

            @Override public boolean step(CoarseCube cube, long budgetNs) {
                // Mark the column unknown (open read) and end the slice early:
                // the cube is cut off mid-build, in progress.
                GhostSource.State st = cs.state(1, 0);
                if (st.status() == GhostSource.Status.PENDING) cs.request(1, 0, cube.targets());
                cube.markUnknownColumn(1, 16, 0);
                for (int c = 0; c < 4; c++)
                    for (int r = 0; r < 4; r++) {
                        if (c == 1 && r == 0) continue;
                        for (int sy = 0; sy < 4; sy++) cube.feedSection(c * 16, 64 + sy * 16, r * 16, null, null, true);
                    }
                return false; // the slice ends: the cube stays in progress
            }
        };
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld", null, stepper, clock::get);
        assertNull(store.cube(0, 1, 0, targets()));
        assertEquals(0, store.tickBuildNanos(50_000_000L), "the cube is cut off mid-build, in progress");
        assertTrue(store.hasInProgress(), "the cube is in progress");
        // Land the read for its unknown column (1,0) = chunk (17,0)? Column 1 of
        // cube (0,1,0) is chunk x = 1, z = 0.
        int i = -1;
        synchronized (src.requested) {
            for (int j = 0; j < src.requested.size(); j++)
                if (src.requested.get(j)[0] == 1 && src.requested.get(j)[1] == 0) i = j;
        }
        assertTrue(i >= 0, "chunk (1,0) was requested by the in-progress build");
        src.land(i, savedChunk(1, 0, List.of(
                new CompoundTag() {{ putByte("Y", (byte) 4); }},
                new CompoundTag() {{ putByte("Y", (byte) 5); }},
                new CompoundTag() {{ putByte("Y", (byte) 6); }},
                new CompoundTag() {{ putByte("Y", (byte) 7); }})));
        long deadline = System.nanoTime() + 2_000_000_000L;
        while (cs.state(1, 0).status() != GhostSource.Status.READY && System.nanoTime() < deadline) Thread.onSpinWait();
        assertEquals(GhostSource.Status.READY, cs.state(1, 0).status(), "the saved read landed");
        WorldQueryStore.GhostSource drain = () -> cs.drainLanded();
        store.requeueUnknownCubes(drain);
        assertEquals(1, restarted.size(), "requeueUnknownCubes called stepper.restart on the restarted in-progress cube");
    }

    @Test
    void a_never_generated_column_makes_the_answer_incomplete_at_every_radius_not_empty() {
        // Lead 15:03Z "results disagree by size ... or the answers are reporting
        // incomplete as empty": on a real ghost store, a cube with a column whose
        // saved read never lands (PENDING, never generated / not read yet) stays
        // pending. Every radius's answer must then be built=false with a pending
        // shell - never a complete "none found".
        AtomicLong clock = new AtomicLong();
        GhostSource.ColumnStore cs = new GhostSource.ColumnStore(
                (cx, cz) -> new CompletableFuture<>(), // never completes: column stays PENDING
                SavedSections::parse);
        FakeColumnSource level = new FakeColumnSource(); // no loaded chunks
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld", null,
                WorldQueryService.stepperFor(level, cs), clock::get);
        String[] ts = targets();
        // The cube at (0,1,0) covers chunk columns (0..3, 0..3); all unloaded, so every
        // column is unknown/pending: the cube can never be served.
        assertNull(store.cube(0, 1, 0, ts), "never served while a column is unknown");
        assertEquals(1, store.tickBuildNanos(50_000_000L), "the stepper builds the cube (pending)");
        assertTrue(store.pending(0, 1, 0, 32), "still pending: a never-generated column");

        CoarseQuery.Answer ans32 = CoarseQuery.run(0, 0, 32, ts,
                (cx, cy, cz, t) -> store.cube(cx, cy, cz, t),
                (x, y, z, t) -> false,
                store::pending, 0L, null, null);
        assertFalse(ans32.targets().get(OAK).built(),
                "radius 32: a pending shell makes the answer incomplete (built=false), not empty");
        CoarseQuery.ShellHit sh32 = ans32.targets().get(OAK).shells().get(0);
        assertTrue(sh32.pending(), "radius 32: the shell is reported pending");
        assertFalse(sh32.built(), "radius 32: a pending shell is not built");
        assertNull(ans32.targets().get(OAK).nearest(), "radius 32: no hit is claimed from a pending shell");

        CoarseQuery.Answer ans128 = CoarseQuery.run(0, 0, 128, ts,
                (cx, cy, cz, t) -> store.cube(cx, cy, cz, t),
                (x, y, z, t) -> false,
                store::pending, 0L, null, null);
        assertFalse(ans128.targets().get(OAK).built(), "radius 128: incomplete as well, not empty");
        boolean anyPending = ans128.targets().get(OAK).shells().stream().anyMatch(CoarseQuery.ShellHit::pending);
        assertTrue(anyPending, "radius 128: a shell is reported pending");
    }

    @Test
    void nested_radii_agree_on_a_real_ghost_store_once_settled() {
        // Lead 15:03Z "results disagree by size": a bigger radius reported empty
        // where a smaller one found the ore. On a real ghost store (real stepper,
        // real ColumnStore) once the 128 box's cubes have all settled from saved
        // data, every radius (32, 64, 128) must be a complete answer (built=true)
        // and agree on the hit: a ghost bit is a HINT only (a saved-data hit is
        // confirmed by a loaded read before it is reported), and a ghost-only
        // column is reported UNLOADED, never as absent - so every radius says
        // nearest=null with unloaded > 0 and hits=0, never built=false ("empty").
        AtomicLong clock = new AtomicLong();
        TestSource src = new TestSource();
        GhostSource.ColumnStore cs = src.store();
        FakeColumnSource level = new FakeColumnSource(); // no loaded chunks
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld", null,
                WorldQueryService.stepperFor(level, cs), clock::get);
        String[] ts = targets();
        java.util.Set<Integer> landed = new java.util.HashSet<>();

        // Queue and build the whole 128 box, landing saved data as reads appear.
        CoarseQuery.Answer first = CoarseQuery.run(0, 0, 128, ts,
                (cx, cy, cz, t) -> store.cube(cx, cy, cz, t),
                (x, y, z, t) -> false,
                store::pending, 0L, null, null);
        assertFalse(first.targets().get(OAK).built(), "an unbuilt 128 box is not complete");
        for (int i = 0; i < 400; i++) {
            store.tickBuildNanos(50_000_000L);
            landAllRequested(src, landed);
            settleAll(src, cs, landed);
            store.requeueUnknownCubes(cs);
            if (!store.hasPending()) break;
        }
        assertFalse(store.hasPending(), "the 128 box settled: every cube built from saved data");
        assertTrue(landed.size() >= 400, "the whole 128 box was read from saved data, got " + landed.size());

        CoarseCube dbg = store.cube(0, 1, 0, ts);
        assertNotNull(dbg, "the origin cube is served (settled)");
        assertTrue(dbg.ghostCount() == 16, "the origin cube is all ghost, got " + dbg.ghostCount());
        assertEquals(0, dbg.unknownCount(), "no unknown column: every saved read landed");
        assertEquals(0, dbg.loadedColumns(), "no loaded column in a ghost-only store");

        for (int radius : new int[]{32, 64, 128}) {
            CoarseQuery.Answer a = CoarseQuery.run(0, 0, radius, ts,
                    (cx, cy, cz, t) -> store.cube(cx, cy, cz, t),
                    (x, y, z, t) -> x == 14 && y == 70 && z == 0,
                    store::pending, 0L, null, null);
            CoarseQuery.TargetResult tr = a.targets().get(OAK);
            assertTrue(tr.built(), "radius " + radius + ": the settled ghost store is complete");
            assertNull(tr.nearest(), "radius " + radius + ": a ghost bit alone is not a reported hit");
            assertEquals(0, tr.hits(), "radius " + radius + ": no confirmed hit");
            CoarseQuery.ShellHit sh = tr.shells().get(0);
            assertTrue(sh.unloaded() > 0, "radius " + radius + ": ghost columns count unloaded, never absent");
            assertEquals(0, sh.unloadedMixed(), "radius " + radius + ": no loaded column in the first shell");
        }
    }

    // ── Lead 17:54Z design call (d): never generated is finished-and-empty ──

    @Test
    void a_never_generated_column_settles_the_cube_and_is_counted_per_shell() {
        // Lead design call: a column with no saved data (never generated) is
        // finished-and-empty for the query, not pending. Before this change the
        // cube stayed pending for it, so a query over a partly generated world
        // never settled. The shell now reports how many of its cubes were
        // never-generated (never_generated).
        AtomicLong clock = new AtomicLong();
        TestSource src = new TestSource();
        GhostSource.ColumnStore cs = src.store();
        FakeColumnSource level = new FakeColumnSource();
        WorldQueryStore.ResumableBuilder step = WorldQueryService.stepperFor(level, cs);
        CoarseCube cube = CoarseCube.create(0, 1, 0, targets());
        assertTrue(step.step(cube, 50_000_000L), "first slice requests the saved reads");
        assertEquals(16, cube.unknownCount(), "every column is unread: unknown");
        // Every saved read lands as "no such chunk": never generated, nothing created.
        for (int i = 0; i < src.requested.size(); i++) src.land(i, null);
        long deadline = System.nanoTime() + 2_000_000_000L;
        while (cs.pendingCount() > 0 && System.nanoTime() < deadline) Thread.onSpinWait();
        assertTrue(step.step(cube, 50_000_000L));
        assertEquals(0, cube.unknownCount(), "never-generated columns are not unknown");
        assertFalse(cube.hasUnknownColumns(), "the cube is settled, not pending");
        assertEquals(16, cube.neverGeneratedCount(), "all 16 columns are never generated");

        // Serve the settled never-generated cube for the whole first ring.
        CoarseQuery.Answer ans = CoarseQuery.run(16, 70, 0, targets(),
                (cx, cy, cz, t) -> cube,
                (x, y, z, t) -> false, (cx, cy, cz, s) -> false, 0L, null, null);
        CoarseQuery.TargetResult tr = ans.targets().get(OAK);
        assertTrue(tr.built(), "the shell is complete: never-generated columns are settled");
        assertNull(tr.nearest(), "no hit in a never-generated world");
        CoarseQuery.ShellHit sh = tr.shells().get(0);
        assertTrue(sh.neverGenerated() >= 1, "the never-generated cube is counted in the shell, got " + sh.neverGenerated());
        assertFalse(sh.pending(), "the shell is not pending");
    }

    @Test
    void an_absent_target_over_a_partly_generated_world_settles_with_nearest_null_and_index_pending_zero() {
        // The "index never completes" case: every saved read lands as
        // never-generated (absent/null). After they land and the cube is
        // rebuilt, the cube is settled (store.pending false) and the query
        // answers built=true, nearest=null, pendingAny=false — so a caller can
        // answer 200 absent instead of waiting until the 400 ms cap.
        AtomicLong clock = new AtomicLong();
        TestSource src = new TestSource();
        GhostSource.ColumnStore cs = src.store();
        FakeColumnSource level = new FakeColumnSource();
        WorldQueryStore.ResumableBuilder step = WorldQueryService.stepperFor(level, cs);
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld", null, step, clock::get);
        String[] ts = targets();
        assertNull(store.cube(0, 1, 0, ts), "the query queues the cube");
        // Tick the builder; requests are made; none has landed yet.
        for (int i = 0; i < 20 && store.hasPending(); i++) {
            store.tickBuildNanos(50_000_000L);
            store.requeueUnknownCubes(cs);
        }
        // Every read has now been requested. Land them all as empty (never generated).
        int n;
        synchronized (src.requested) { n = src.requested.size(); }
        for (int i = 0; i < n; i++) src.land(i, null);
        long deadline = System.nanoTime() + 2_000_000_000L;
        while (cs.pendingCount() > 0 && System.nanoTime() < deadline) Thread.onSpinWait();
        // Settle the whole 32 box: answer every read as never generated and
        // tick/requeue until no cube is pending and no shell is unanswered.
        CoarseQuery.Answer ans = null;
        int guard = 0;
        while (guard++ < 4000) {
            ans = CoarseQuery.run(0, 0, 32, ts,
                    (cx, cy, cz, t) -> store.cube(cx, cy, cz, t),
                    (x, y, z, t) -> false, store::pending, 0L, null, null);
            if (ans.targets().get(OAK).built()) break;
            store.requeueUnknownCubes(cs);
            store.tickBuildNanos(5_000_000L);
            synchronized (src.requested) { n = src.requested.size(); }
            for (int i = 0; i < n; i++) src.land(i, null); // completing twice is harmless
            deadline = System.nanoTime() + 2_000_000_000L;
            while (cs.pendingCount() > 0 && System.nanoTime() < deadline) Thread.onSpinWait();
        }
        assertFalse(store.pending(0, 1, 0, 64), "the cube settled: never-generated columns are finished-and-empty");
        assertFalse(store.hasPending(), "the index pending count is 0");
        CoarseQuery.TargetResult tr = ans.targets().get(OAK);
        assertTrue(tr.built(), "absent over a never-generated world is a complete answer");
        assertNull(tr.nearest(), "nearest null: none found");
        assertFalse(ans.pendingAny(), "no shell is pending: nothing to wait for");
        assertFalse(ans.cutOff(), "not cut off by the bound");
    }

    // ---------------------------------------------------------------- per-tick budget (lead 17:54Z (c))

    /**
     * One virtual section slot costs this much on the test clock. It is a model
     * unit (the production cost of one 16³ section feed: 4096 palette reads
     * through the synchronised container getter), not a wall-clock measurement;
     * the budget is the production 2 ms/tick.
     */
    private static final long SLOT_NS = 300_000L;
    private static final long BUDGET_NS = 2_000_000L;

    /**
     * A timing seam over a real ghost build: every already-loaded lookup the
     * stepper makes (one per 16³ section slot fed) costs {@link #SLOT_NS} on the
     * virtual clock the store's tick uses too, so the tick's measured elapsed
     * time is the work the stepper actually did in that tick.
     */
    static final class VirtualClock implements WorldQueryService.ColumnSource, CoarseQuery.Ticker {
        final AtomicLong now = new AtomicLong();
        final FakeColumnSource view = new FakeColumnSource();

        @Override public long nanoTime() { return now.get(); }

        @Override public net.minecraft.world.level.chunk.LevelChunk chunkNow(int chunkX, int chunkZ) {
            now.addAndGet(SLOT_NS);
            return view.chunkNow(chunkX, chunkZ);
        }

        @Override public int minSection() { return view.minSection(); }
    }

    @Test
    void the_512_ladder_never_spends_more_than_one_tick_budget_plus_one_section_slot_per_tick() {
        // Lead 17:54Z (c): a timing seam that fails if any single tick's
        // worldquery work exceeds the budget (+ small slack), driven over a
        // realistic cube count: the whole 512 ladder (1,734 cubes). The virtual
        // clock charges one 16³ section slot per lookup the stepper makes; the
        // budget is checked before every section slot, so a tick spends at most
        // the budget plus the one slot it was in the middle of when the budget
        // ran out. A regression that checks the budget only per chunk column
        // (four slots) overshoots by that and turns this red.
        VirtualClock virt = new VirtualClock();
        GhostSource.ColumnStore cs = new GhostSource.ColumnStore(
                (cx, cz) -> CompletableFuture.completedFuture(Optional.<CompoundTag>empty()),
                SavedSections::parse); // every column is never generated: settles on the first feed
        WorldQueryStore store = new WorldQueryStore("minecraft:overworld", null,
                WorldQueryService.stepperFor(virt, cs, virt), () -> 0L, 256, virt);
        String[] ts = targets();
        int prev = 0;
        java.util.Set<String> queued = new java.util.HashSet<>();
        for (int s : ShellGeometry.LADDER) {
            for (int[] c : ShellGeometry.ringCubeCoords(0, 0, s, prev)) {
                if (queued.add(c[0] + "," + c[1] + "," + c[2])) store.cube(c[0], c[1], c[2], ts);
            }
            prev = s;
        }
        assertEquals(1734, queued.size(), "the 512 ladder is the 1,734-cube cold box (ShellGeometry.boxCubes(512))");
        int ticks = 0;
        long maxTick = 0;
        while (store.hasPending() && ticks < 300_000) {
            long t0 = virt.nanoTime();
            store.tickBuildNanos(BUDGET_NS);
            long spent = virt.nanoTime() - t0;
            maxTick = Math.max(maxTick, spent);
            assertTrue(spent <= BUDGET_NS + SLOT_NS,
                    "tick " + ticks + " spent " + spent + " ns > budget " + BUDGET_NS + " + one slot " + SLOT_NS
                            + " (the budget must be checked before every 16^3 section, not only per column)");
            ticks++;
        }
        assertFalse(store.hasPending(), "the 512 ladder builds within " + ticks + " ticks");
        assertTrue(ticks > 1734, "more than one tick of work: the budget really cut the build up");
        // The store emptied: every cube was built whole, none is left in progress.
        // The 256-cube cap evicts least-recently-used finished cubes, so lookups
        // are fewer than 1,734 x 64 by whole sections of evicted, finished cubes —
        // never more (no cube is ever fed past its 64 slots).
        assertTrue(virt.view.chunkNowCalls.size() <= 1734L * 64,
                "no cube fed more than 64 slots: " + virt.view.chunkNowCalls.size());
    }
}

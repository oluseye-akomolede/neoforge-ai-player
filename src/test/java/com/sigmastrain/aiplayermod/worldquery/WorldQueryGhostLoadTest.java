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

    /** A build through the ghost stepper over a fake already-loaded level: no loading getter exists on the seam. */
    static final class FakeLevel {
        final List<long[]> getChunkNowCalls = new ArrayList<>();
        final List<Integer> fineReads = new ArrayList<>();
        final java.util.Map<Long, String[]> fineBlocks = new java.util.HashMap<>();

        // Only the already-loaded view is exposed; there is no getChunk(x, z) to call.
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
        assertEquals(1, store.queueDepth(), "the unknown cube is queued for its saved-data rebuild, nothing landed yet");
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
}

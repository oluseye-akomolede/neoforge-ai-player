package com.sigmastrain.aiplayermod.worldquery;

import java.io.ByteArrayOutputStream;
import java.util.Arrays;
import java.util.zip.Deflater;

/**
 * The coarse layer of one 64³ query cube: a 512-bit occupancy mask per target
 * block id (k=8: 8×8×8 = 512 coarse cells of 8³ blocks; bit index
 * {@code (lx << 6) | (lz << 3) | ly} in cell coordinates 0..7). A bit is set
 * when the cell contains at least one block of that target id in a loaded
 * chunk.
 *
 * <p>Pure Java: the mask is fed through {@link #feedSection} (palette-index
 * form), so it can be built from a chunk's palette without a Minecraft world,
 * and {@link #zlibBytes} measures the compressed size the budgets are stated
 * in (12 B for an empty 512-bit mask, 12–41 B for a hit cube measured).
 *
 * <p>Load state of the cube's 4×4 chunk columns: a cube is <em>loaded</em>
 * (all chunk columns loaded), <em>unloaded</em> (none) or <em>mixed</em>
 * (some loaded). A mixed cube is read from its loaded chunks and counted as
 * unloaded: 1 in the shell's unloaded count — it cannot prove absence.
 */
public final class CoarseCube {

    public static final int CELLS = 512;
    public static final int WORDS = 8; // 8 longs = 512 bits
    public static final int CELL_SHIFT = 3; // 8 blocks per coarse cell side
    /** Chunk columns per cube side: 64 / 16 = 4. */
    public static final int COLUMNS = 4;

    private final String[] targets;
    private final long[] masks; // per target id, ordered, 8 longs each
    private final int cx, cy, cz;

    /**
     * Bot sight (openspec/changes/bot-sight): the 512-bit {@code any} layer —
     * a bit set for every 8³ cell that holds at least one non-air block,
     * filled from the same palette walk as the per-target masks
     * ({@link #applyBits}), whether or not those kinds are targets.
     */
    private final long[] presence = new long[WORDS];
    /**
     * Bot sight: per-block-kind block count over the cube, tallied in the
     * same palette walk ({@link #applyBits}) from the section palette's block
     * labels — a {@code kind → count}, not a second index. A kind never seen
     * is absent from the map.
     */
    private final java.util.Map<String, Integer> tally = new java.util.HashMap<>();

    private int loadedColumns;
    private int unloadedColumns;
    /** Which of the 16 chunk columns (4×4) have been fed at least one section. */
    private final boolean[] columnSeen = new boolean[COLUMNS * COLUMNS];
    /**
     * Run 11 B1: which chunk columns of this cube were read LIVE (a loaded
     * chunk, set by {@link #feedSection} with loaded=true). An unloaded
     * column's tiles are answered from saved data on the walk's worker.
     */
    private final boolean[] loadedLive = new boolean[COLUMNS * COLUMNS];
    /**
     * Columns whose mask bits came from saved NBT off the server thread (ghost
     * load, task 3.2): a hint only, never a loaded read; a hit is confirmed by
     * a live read (see {@code CoarseQuery}'s fine probe).
     */
    private final boolean[] ghostColumn = new boolean[COLUMNS * COLUMNS];
    /**
     * Columns that are unloaded and whose saved-data read is still open: the
     * cube stays pending for that column and nothing is created for it. Only
     * the ghost-loading builder sets this; a plain unloaded feed leaves it
     * false (existing unloaded semantics, counted unloaded only).
     */
    private final boolean[] unknownColumn = new boolean[COLUMNS * COLUMNS];
    /**
     * Columns that are unloaded and have no saved data (never generated): the
     * column is finished-and-empty for the query (spec "A never-generated chunk
     * is finished-and-empty, never created"): it does not hold the cube
     * pending, and the count is reported per shell as {@code never_generated}.
     */
    private final boolean[] neverGenerated = new boolean[COLUMNS * COLUMNS];
    /**
     * Columns whose saved-data read failed {@code MAX_COLUMN_READ_ATTEMPTS}
     * times and settled UNREADABLE (design §12d.3): finished (not pending for
     * the cube), counted per shell as {@code unreadable}, never created.
     */
    private final boolean[] unreadable = new boolean[COLUMNS * COLUMNS];

    private CoarseCube(int cx, int cy, int cz, String[] targets) {
        this.cx = cx;
        this.cy = cy;
        this.cz = cz;
        this.targets = targets.clone();
        this.masks = new long[targets.length * WORDS];
    }

    /** An empty cube for cube coordinate {@code (cx, cy, cz)} tracking {@code targets}. */
    public static CoarseCube create(int cx, int cy, int cz, String[] targets) {
        return new CoarseCube(cx, cy, cz, targets);
    }

    /** A cube none of whose chunk columns were loaded: unknown, never "absent". */
    public static CoarseCube unloaded(int cx, int cy, int cz, String[] targets) {
        CoarseCube c = new CoarseCube(cx, cy, cz, targets);
        c.unloadedColumns = COLUMNS * COLUMNS;
        return c;
    }

    /** Target index of a block id, or -1 when the id is not one this cube tracks. */
    public int targetIndex(String blockId) {
        for (int t = 0; t < targets.length; t++) {
            if (targets[t].equals(blockId)) return t;
        }
        return -1;
    }

    /**
     * Feed one 16³ chunk section whose world origin is {@code (sx0, sy0, sz0)}.
     * {@code palette} maps palette index → block id; {@code index} holds a
     * palette index per position in section order {@code (sy << 8) | (sz << 4)
     * | sx} (or {@code null} for an all-air section). {@code loaded} says
     * whether the section's chunk was loaded; an unloaded section counts one
     * unloaded column (callers feed each of the cube's 16 sections of the
     * column in order: 4 y-cubes × 4 sections). Positions outside the cube are
     * ignored.
     */
    public void feedSection(int sx0, int sy0, int sz0, String[] palette, int[] index, boolean loaded) {
        // A cube spans 4×4 = 16 chunk columns (16×16 each) and 4 vertical
        // sections per column (64 blocks tall). Record the column's load state
        // once, from the first section fed for it; the column index is the
        // column's corner inside the cube.
        int colX = Math.floorDiv(sx0, 16) - cx * COLUMNS;
        int colZ = Math.floorDiv(sz0, 16) - cz * COLUMNS;
        boolean inCube = colX >= 0 && colX < COLUMNS && colZ >= 0 && colZ < COLUMNS;
        if (inCube) {
            int ci = colZ * COLUMNS + colX;
            if (!columnSeen[ci]) {
                columnSeen[ci] = true;
                if (loaded) loadedColumns++; else unloadedColumns++;
            }
            if (loaded) {
                // A live read answered this column: not unknown/unreadable any more.
                unknownColumn[ci] = false;
                unreadable[ci] = false;
                neverGenerated[ci] = false;
                loadedLive[ci] = true;
            }
        }
        if (!loaded) return;
        applyBits(sx0, sy0, sz0, palette, index);
    }

    /**
     * Feed a deep-copied section read off the server thread from a chunk's
     * saved NBT (ghost load, task 3.2). The column is counted as unloaded
     * (never a loaded read) and marked ghost; the mask bits are a hint only:
     * a fine hit from a ghost bit is confirmed by a live read before it is
     * reported (the fine probe checks {@code hasChunk} first). A ghost feed on
     * a column that was already fed loaded leaves the loaded state alone.
     */
    public void feedGhostSection(int sx0, int sy0, int sz0, String[] palette, int[] index) {
        int colX = Math.floorDiv(sx0, 16) - cx * COLUMNS;
        int colZ = Math.floorDiv(sz0, 16) - cz * COLUMNS;
        if (colX >= 0 && colX < COLUMNS && colZ >= 0 && colZ < COLUMNS) {
            int ci = colZ * COLUMNS + colX;
            if (!columnSeen[ci]) {
                columnSeen[ci] = true;
                unloadedColumns++;
            }
            if (!ghostColumn[ci]) {
                ghostColumn[ci] = true;
                unknownColumn[ci] = false; // saved data answered this column
                neverGenerated[ci] = false;
                unreadable[ci] = false;
            }
        }
        if (palette == null || palette.length == 0 || index == null || index.length == 0) return;
        applyBits(sx0, sy0, sz0, palette, index);
    }

    /**
     * Mark one of the 16 chunk columns (by {@code ci = colZ * 4 + colX}) as
     * unknown: unloaded with its saved-data read still open (a pending ghost
     * read). The cube stays pending for that column.
     */
    public void markUnknownColumn(int ci, int sx0, int sz0) {
        if (ci < 0 || ci >= COLUMNS * COLUMNS) return;
        if (!columnSeen[ci]) {
            columnSeen[ci] = true;
            unloadedColumns++;
        }
        if (!ghostColumn[ci] && !neverGenerated[ci]) {
            unknownColumn[ci] = true;
        }
    }

    /**
     * Mark one of the 16 chunk columns (by {@code ci = colZ * 4 + colX}) as
     * never generated: unloaded with no saved data. The column is
     * finished-and-empty (it does not hold the cube pending) and counted in
     * the shell's {@code never_generated} count; nothing is created for it.
     */
    public void markNeverGenerated(int ci, int sx0, int sz0) {
        if (ci < 0 || ci >= COLUMNS * COLUMNS) return;
        if (!columnSeen[ci]) {
            columnSeen[ci] = true;
            unloadedColumns++;
        }
        if (!ghostColumn[ci]) {
            neverGenerated[ci] = true;
            unknownColumn[ci] = false;
        }
    }

    private void applyBits(int sx0, int sy0, int sz0, String[] palette, int[] index) {
        if (palette == null || palette.length == 0 || index == null || index.length == 0) return;
        // Resolve the palette entries to target indices once per section.
        int[] palTarget = new int[palette.length];
        Arrays.fill(palTarget, -1);
        for (int p = 0; p < palette.length; p++) palTarget[p] = targetIndex(palette[p]);
        // Bot sight: the palette's non-air kinds once per section (slot 0 is
        // air, "" — see SectionData / SavedSections). A palette entry whose
        // label is the empty string or a vanilla air id is not a block kind:
        // it sets no presence bit and is not tallied.
        boolean[] palNonAir = new boolean[palette.length];
        String[] palKind = new String[palette.length];
        for (int p = 0; p < palette.length; p++) {
            String label = palette[p];
            boolean air = label == null || label.isEmpty()
                    || "minecraft:air".equals(label) || "minecraft:cave_air".equals(label)
                    || "minecraft:void_air".equals(label);
            if (!air) { palNonAir[p] = true; palKind[p] = label; }
        }
        int cx0 = cx * ShellGeometry.CUBE, cy0 = cy * ShellGeometry.CUBE, cz0 = cz * ShellGeometry.CUBE;
        for (int i = 0; i < index.length; i++) {
            int p = index[i];
            if (p < 0 || p >= palTarget.length) continue;
            int lx = (sx0 + (i & 15)) - cx0;
            int ly = (sy0 + ((i >> 8) & 15)) - cy0;
            int lz = (sz0 + ((i >> 4) & 15)) - cz0;
            if (lx < 0 || lx >= 64 || ly < 0 || ly >= 64 || lz < 0 || lz >= 64) continue;
            int cell = ((lx >> CELL_SHIFT) << 6) | ((lz >> CELL_SHIFT) << 3) | (ly >> CELL_SHIFT);
            if (palNonAir[p]) {
                // Bot sight: every non-air block sets its cell's presence bit
                // and adds one to its kind's tally, target or not.
                presence[cell >>> 6] |= 1L << (cell & 63);
                tally.merge(palKind[p], 1, Integer::sum);
            }
            int t = palTarget[p];
            if (t < 0) continue;
            masks[t * WORDS + (cell >>> 6)] |= 1L << (cell & 63);
        }
    }

    /** True when every chunk column of the cube was loaded. */
    public boolean fullyLoaded() { return loadedColumns == COLUMNS * COLUMNS; }
    /** True when no chunk column of the cube was loaded: unknown, not absent. */
    public boolean noneLoaded() { return loadedColumns == 0; }
    /** True when some but not all chunk columns of the cube were loaded. */
    public boolean mixed() { return loadedColumns > 0 && loadedColumns < COLUMNS * COLUMNS; }
    /** True when the cube holds data for at least one loaded column. */
    public boolean hasLoaded() { return loadedColumns > 0; }

    /** Unloaded chunk columns in this cube (never-fed included). */
    public int unloadedCount() { return (COLUMNS * COLUMNS) - loadedColumns; }

    public int loadedColumns() { return loadedColumns; }
    public int unloadedColumns() { return unloadedColumns; }

    /**
     * Columns whose mask came from saved NBT off the server thread (ghost
     * load, task 3.2): a hint only, never a loaded read.
     */
    public int ghostCount() {
        int n = 0;
        for (boolean g : ghostColumn) if (g) n++;
        return n;
    }

    /**
     * True when at least one chunk column of the cube is unknown: unloaded
     * with its saved-data read still open (pending). The cube stays pending
     * for that column (task 3.2). A never-generated column is NOT unknown: it
     * is finished-and-empty (settled) and counted separately.
     */
    public boolean hasUnknownColumns() {
        for (boolean u : unknownColumn) if (u) return true;
        return false;
    }

    /** Whether chunk column {@code ci = colZ * 4 + colX} of the cube is unknown (read open). */
    public boolean columnUnknown(int ci) {
        return ci >= 0 && ci < COLUMNS * COLUMNS && unknownColumn[ci];
    }

    /** Number of chunk columns of the cube whose saved data is not known yet (read open). */
    public int unknownCount() {
        int n = 0;
        for (boolean u : unknownColumn) if (u) n++;
        return n;
    }

    /** Whether chunk column {@code ci = colZ * 4 + colX} of the cube is never generated (finished-and-empty). */
    public boolean columnNeverGenerated(int ci) {
        return ci >= 0 && ci < COLUMNS * COLUMNS && neverGenerated[ci];
    }

    /** Number of chunk columns of the cube that are never generated (finished-and-empty). */
    public int neverGeneratedCount() {
        int n = 0;
        for (boolean g : neverGenerated) if (g) n++;
        return n;
    }

    /**
     * Mark one of the 16 chunk columns (by {@code ci = colZ * 4 + colX}) as
     * unreadable: its saved-data read failed {@code MAX_COLUMN_READ_ATTEMPTS}
     * times and settled UNREADABLE. Finished (does not hold the cube pending),
     * counted per shell as {@code unreadable}; nothing is created for it.
     */
    public void markUnreadableColumn(int ci, int sx0, int sz0) {
        if (ci < 0 || ci >= COLUMNS * COLUMNS) return;
        if (!columnSeen[ci]) {
            columnSeen[ci] = true;
            unloadedColumns++;
        }
        if (!ghostColumn[ci]) {
            unreadable[ci] = true;
            unknownColumn[ci] = false;
            neverGenerated[ci] = false; // unreadable, not proven never-generated
        }
    }

    /** Whether chunk column {@code ci = colZ * 4 + colX} of the cube settled unreadable. */
    public boolean columnUnreadable(int ci) {
        return ci >= 0 && ci < COLUMNS * COLUMNS && unreadable[ci];
    }

    /** Number of chunk columns of the cube that settled unreadable. */
    public int unreadableCount() {
        int n = 0;
        for (boolean u : unreadable) if (u) n++;
        return n;
    }

    public int cx() { return cx; }
    public int cy() { return cy; }
    public int cz() { return cz; }
    public String[] targets() { return targets.clone(); }
    public int targetCount() { return targets.length; }

    /** The 8 mask words for target {@code t} (a copy). */
    public long[] maskWords(int t) {
        long[] out = new long[WORDS];
        if (t < 0 || t >= targets.length) return out;
        System.arraycopy(masks, t * WORDS, out, 0, WORDS);
        return out;
    }

    /** Whether the coarse cell {@code cell} of target {@code t} has its bit set. */
    public boolean hasBit(int t, int cell) {
        if (t < 0 || t >= targets.length || cell < 0 || cell >= CELLS) return false;
        return (masks[t * WORDS + (cell >>> 6)] & (1L << (cell & 63))) != 0L;
    }

    /** Number of coarse cells set for target {@code t}. */
    public int hitCells(int t) {
        int n = 0;
        if (t < 0 || t >= targets.length) return 0;
        for (int i = 0; i < WORDS; i++) n += Long.bitCount(masks[t * WORDS + i]);
        return n;
    }

    /** The cell indices set for target {@code t}, ascending. */
    public int[] hitCellIndices(int t) {
        int n = hitCells(t);
        int[] out = new int[n];
        int k = 0;
        for (int w = 0; w < WORDS; w++) {
            long bits = masks[t * WORDS + w];
            while (bits != 0L) {
                int b = Long.numberOfTrailingZeros(bits);
                out[k++] = (w << 6) | b;
                bits &= bits - 1;
            }
        }
        return out;
    }

    /**
     * Bot sight: whether the 512-bit {@code any} layer has {@code cell} set
     * (the cell holds at least one non-air block). Filled in the same
     * palette walk as the target masks; independent of this cube's targets.
     */
    public boolean presenceBit(int cell) {
        if (cell < 0 || cell >= CELLS) return false;
        return (presence[cell >>> 6] & (1L << (cell & 63))) != 0L;
    }

    /** Bot sight: number of 8³ cells in the cube whose presence bit is set. */
    public int presenceCount() {
        int n = 0;
        for (int i = 0; i < WORDS; i++) n += Long.bitCount(presence[i]);
        return n;
    }

    /** Bot sight: the 8 presence words (a copy). */
    public long[] presenceWords() {
        long[] out = new long[WORDS];
        System.arraycopy(presence, 0, out, 0, WORDS);
        return out;
    }

    /**
     * Bot sight: the coarse cell indices whose presence bit is set, ascending
     * (the sight walk's occupancy enumeration; the walk orders them by
     * lower-bound distance itself).
     */
    public int[] presenceCellIndices() {
        int n = presenceCount();
        int[] out = new int[n];
        int k = 0;
        for (int w = 0; w < WORDS; w++) {
            long bits = presence[w];
            while (bits != 0L) {
                int b = Long.numberOfTrailingZeros(bits);
                out[k++] = (w << 6) | b;
                bits &= bits - 1;
            }
        }
        return out;
    }

    /**
     * Bot sight: the per-block-kind block count tallied over this cube's
     * blocks from the section palette ({@code kind → count}); a read-only
     * view. A kind never seen is absent from the map.
     */
    public java.util.Map<String, Integer> tally() {
        return java.util.Collections.unmodifiableMap(tally);
    }

    /** Bot sight: the tally count for one kind, or 0 when the kind was never seen in the cube. */
    public int tallyCount(String kind) {
        Integer n = tally.get(kind);
        return n == null ? 0 : n;
    }

    /** Coarse cell index to its world-space 8³ origin {@code {x, y, z}}. */
    public int[] cellOrigin(int cell) {
        int lx = (cell >>> 6) & 7;
        int lz = (cell >>> 3) & 7;
        int ly = cell & 7;
        return new int[]{cx * ShellGeometry.CUBE + lx * 8, cy * ShellGeometry.CUBE + ly * 8,
                cz * ShellGeometry.CUBE + lz * 8};
    }

    /**
     * Run 11 B1: whether the 8³ candidate cell lies in a chunk column of this
     * cube that was read LIVE (a loaded chunk). An 8³ cell is inside one
     * chunk column (two cells per 16-block column axis); a cell in an unloaded
     * (or never-fed) column is answered from saved data on the walk's worker.
     */
    public boolean cellLoaded(int cell) {
        int lx = (cell >>> 6) & 7;
        int lz = (cell >>> 3) & 7;
        int ci = (lz >> 1) * COLUMNS + (lx >> 1);
        return loadedLive[ci];
    }

    /** Run 11 B1: whether the chunk column under {@code cell} was fed from saved NBT off the server thread (ghost). */
    public boolean cellGhost(int cell) {
        int lx = (cell >>> 6) & 7;
        int lz = (cell >>> 3) & 7;
        int ci = (lz >> 1) * COLUMNS + (lx >> 1);
        return ghostColumn[ci];
    }

    /**
     * The mask of target {@code t} as the 64-byte big-endian word array
     * (512 bits, 8 longs) — the plain form whose zlib size is the measured
     * 12–41 B per hit cube / 12 B empty cube.
     */
    public byte[] maskBytesPlain(int t) {
        long[] w = maskWords(t);
        byte[] out = new byte[WORDS * 8];
        for (int i = 0; i < WORDS; i++) {
            long v = w[i];
            for (int b = 0; b < 8; b++) {
                out[i * 8 + b] = (byte) (v >>> (56 - 8 * b));
            }
        }
        return out;
    }

    /**
     * Cached per-target zlib sizes (defect 3a of the live-thread send-back):
     * the masks never change after the cube is built, so the whole-cube byte
     * count is computed once and reused by every query and by the index.
     * {@code null} until the first {@link #cachedBytesAll()}; {@code -1} in a
     * slot until that target's size is measured.
     */
    private int[] zlibBytesCache;
    /** Number of zlib size measurements done for this cube (test seam). */
    private static final java.util.concurrent.atomic.AtomicInteger DEFLATES =
            new java.util.concurrent.atomic.AtomicInteger();

    /** Count of zlib size measurements since the last reset (tests: deflates per query). */
    public static int deflateCount() { return DEFLATES.get(); }

    /** Reset the deflate counter (tests). */
    public static void resetDeflateCount() { DEFLATES.set(0); }

    /** Zlib size in bytes of the plain mask of target {@code t}. */
    public int zlibBytes(int t) {
        if (t < 0 || t >= targets.length) return 0;
        if (zlibBytesCache == null) zlibBytesCache = new int[targets.length];
        int cached = zlibBytesCache[t];
        if (cached <= 0) {
            cached = zlibSize(maskBytesPlain(t));
            zlibBytesCache[t] = cached;
        }
        return cached;
    }

    /**
     * The cube's coarse mask bytes over all targets, from the cache primed at
     * build. Deflating here would put a mask measurement on the query path.
     */
    public long zlibBytesAll() {
        long sum = 0;
        if (zlibBytesCache == null) return 0; // not primed: never deflate on the call path
        for (int t = 0; t < targets.length; t++) sum += zlibBytesCache[t];
        return sum;
    }

    /** Cached total mask bytes for the cube; measured once per cube. */
    public long cachedBytesAll() {
        long sum = 0;
        for (int t = 0; t < targets.length; t++) sum += zlibBytes(t);
        return sum;
    }

    /** Raw-deflate (zlib) size of {@code plain}. */
    public static int zlibSize(byte[] plain) {
        DEFLATES.incrementAndGet();
        Deflater d = new Deflater(Deflater.DEFAULT_COMPRESSION, false);
        try {
            d.setInput(plain);
            d.finish();
            ByteArrayOutputStream out = new ByteArrayOutputStream(plain.length);
            byte[] buf = new byte[plain.length + 64];
            while (!d.finished()) {
                int n = d.deflate(buf);
                out.write(buf, 0, n);
            }
            return out.size();
        } finally {
            d.end();
        }
    }

    /** Deflate {@code plain} as a zlib stream (for the wire mask map). */
    public static byte[] zlibCompress(byte[] plain) {
        Deflater d = new Deflater(Deflater.DEFAULT_COMPRESSION, false);
        try {
            d.setInput(plain);
            d.finish();
            ByteArrayOutputStream out = new ByteArrayOutputStream(plain.length);
            byte[] buf = new byte[plain.length + 64];
            while (!d.finished()) {
                int n = d.deflate(buf);
                out.write(buf, 0, n);
            }
            return out.toByteArray();
        } finally {
            d.end();
        }
    }
}

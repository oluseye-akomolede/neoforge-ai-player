package com.sigmastrain.aiplayermod.worldquery;

import net.minecraft.nbt.CompoundTag;
import net.minecraft.nbt.ListTag;
import net.minecraft.nbt.Tag;

import java.util.Arrays;

/**
 * Pure-Java parser for a saved chunk's section {@code block_states} (task 3.2,
 * ghost load). Runs on the worker thread that completed
 * {@code ChunkStorage.read}; never touches a live level, a chunk, or the
 * server thread.
 *
 * <p>The saved-chunk NBT shape (1.21.1, {@code ChunkSerializer.read}): a
 * {@code sections} list of compounds, each a byte {@code Y} (section Y) and,
 * when the section is not all air, a {@code block_states} compound holding a
 * {@code palette} (list of block-state entries) and a {@code data} long array
 * ({@code PalettedContainer.codecRW}, strategy {@code SECTION_STATES}). A
 * one-entry palette carries no {@code data}: all 4096 positions are that
 * entry. The packed longs hold {@code 64 / bits} entries each, least
 * significant bits first, no entry spanning two longs
 * ({@code SimpleBitStorage.unpack}); entry order is {@code (y<<8)|(z<<4)|x}.
 *
 * <p>Only the target block ids are kept: a palette entry that is a target gets
 * a label ({@code SectionData.labels}), every other entry gets {@code ""} (air
 * in the coarse sense), so the parsed section is a {@code SectionData} the
 * cube can be fed directly.
 */
final class SavedSections {

    private SavedSections() {}

    /** One parsed section that holds at least one target block. */
    record ParsedSection(int y, String[] labels, int[] codes) {}

    /**
     * Parse the sections of a saved chunk compound for the given target block
     * ids. Sections that are all air or hold no target are left out.
     */
    static ParsedSection[] parse(CompoundTag chunk, String[] targets) {
        ListTag list = chunk.getList("sections", Tag.TAG_COMPOUND);
        ParsedSection[] out = new ParsedSection[list.size()];
        int n = 0;
        for (int i = 0; i < list.size(); i++) {
            CompoundTag section = list.getCompound(i);
            if (!section.contains("block_states", Tag.TAG_COMPOUND)) continue; // all air
            ParsedSection ps = parseBlockStates(section.getCompound("block_states"), section.getByte("Y"), targets);
            if (ps != null) out[n++] = ps;
        }
        return Arrays.copyOf(out, n);
    }

    /**
     * Parse one section's {@code block_states} into labels (target block ids,
     * others {@code ""}) and a code per position ({@code 0} air, {@code k}
     * target slot k — starting at 1). Returns null when no position holds a
     * target block.
     */
    static ParsedSection parseBlockStates(CompoundTag states, int y, String[] targets) {
        ListTag palette = states.getList("palette", Tag.TAG_COMPOUND);
        int paletteSize = palette.size();
        if (paletteSize == 0) return null;
        // Labels follow the live section feed's convention: slot 0 = air (""),
        // slot k+1 = the k-th palette entry that is a target. A code is the
        // palette index into this label array, so the cube's targetIndex lookup
        // resolves it directly.
        // The code is the label slot (1..k), NOT the palette index: a palette
        // entry that is not a target has no label slot (its positions stay air).
        int[] slot = new int[paletteSize]; // 0 = not a target, else the compact label slot 1..k
        String[] labels = new String[paletteSize + 1];
        labels[0] = "";
        int slots = 0;
        for (int p = 0; p < paletteSize; p++) {
            String name = paletteName(palette.get(p));
            int ti = targetIndex(name, targets);
            if (ti >= 0) {
                slots++;
                slot[p] = slots;
                labels[slots] = targets[ti];
            }
        }
        if (slots == 0) return null;
        String[] compactLabels = Arrays.copyOf(labels, slots + 1);
        int bits = bitsFor(paletteSize);
        int[] codes = new int[4096];
        if (bits == 0) {
            // Single-entry palette: no data; all 4096 positions are palette[0].
            if (slot[0] != 0) Arrays.fill(codes, slot[0]);
        } else {
            if (!states.contains("data", Tag.TAG_LONG_ARRAY)) return null; // malformed
            long[] data = states.getLongArray("data");
            int perLong = 64 / bits;
            long mask = (1L << bits) - 1L;
            for (int i = 0; i < 4096 && (i / perLong) < data.length; i++) {
                int pi = (int) ((data[i / perLong] >>> ((i % perLong) * bits)) & mask);
                if (pi < paletteSize && slot[pi] != 0) codes[i] = slot[pi];
            }
        }
        return new ParsedSection(y, compactLabels, codes);
    }

    /** Bits per palette entry as stored: 0 for a one-entry palette, else max(4, ceillog2(n)). */
    static int bitsFor(int paletteSize) {
        if (paletteSize <= 1) return 0;
        int log = 32 - Integer.numberOfLeadingZeros(paletteSize - 1); // ceil(log2(n))
        return Math.max(4, log);
    }

    private static String paletteName(Tag entry) {
        if (entry instanceof CompoundTag c) return c.getString("Name");
        if (entry instanceof net.minecraft.nbt.StringTag s) return s.getAsString();
        return "";
    }

    private static int targetIndex(String blockId, String[] targets) {
        if (blockId == null || blockId.isEmpty()) return -1;
        for (int t = 0; t < targets.length; t++) if (targets[t].equals(blockId)) return t;
        return -1;
    }
}

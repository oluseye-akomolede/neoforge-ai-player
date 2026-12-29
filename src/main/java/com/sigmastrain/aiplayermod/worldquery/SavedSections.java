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
 * <p>Every palette entry is kept as a label ({@code SectionData.labels}); a
 * position whose palette entry is {@code ""} or an air block is air in the
 * coarse sense. The parsed section is target-agnostic — the column store reads
 * and parses a saved column once and never re-reads a READY column, so the
 * parse must never be narrowed to the first request's target set (run 13c
 * decision 1). The cube's {@code targetIndex} lookup resolves the labels it
 * asks for and ignores the rest.
 */
final class SavedSections {

    private SavedSections() {}

    /** One parsed section that holds at least one target block. */
    record ParsedSection(int y, String[] labels, int[] codes) {}

    /**
     * Parse the sections of a saved chunk compound. Every section that holds
     * any non-air block is kept; an all-air section is left out. The parse is
     * target-agnostic (run 13c decision 1): the column store never re-reads a
     * READY column, so the labels must answer any later query's targets too.
     * {@code targets} is kept in the signature for the {@code SavedParser}
     * seam and is not used to narrow the parse.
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
     * Parse one section's {@code block_states} into labels (every palette
     * block id, slot 0 = air) and a code per position (the label slot, 0 =
     * air). Returns null when every position is air.
     */
    static ParsedSection parseBlockStates(CompoundTag states, int y, String[] targets) {
        ListTag palette = states.getList("palette", Tag.TAG_COMPOUND);
        int paletteSize = palette.size();
        if (paletteSize == 0) return null;
        // Labels follow the live section feed's convention: slot 0 = air (""),
        // slot k+1 = palette entry k. A code is the palette index into this
        // label array, so the cube's targetIndex lookup resolves it directly.
        // Run 13c decision 1: every palette entry gets a label — a palette
        // entry that is not a target of the request that read the column is
        // still kept, because a READY column is never re-read and a later
        // query's targets must be found in the same parsed data.
        String[] labels = new String[paletteSize + 1];
        labels[0] = "";
        boolean anyBlock = false;
        for (int p = 0; p < paletteSize; p++) {
            String name = paletteName(palette.get(p));
            if (isAir(name)) continue; // air in the coarse sense: stays slot 0
            labels[p + 1] = name;
            anyBlock = true;
        }
        if (!anyBlock) return null;
        int bits = bitsFor(paletteSize);
        int[] codes = new int[4096];
        if (bits == 0) {
            // Single-entry palette: no data; all 4096 positions are palette[0].
            int slot = labels.length > 1 ? 1 : 0;
            if (slot != 0) Arrays.fill(codes, slot);
        } else {
            if (!states.contains("data", Tag.TAG_LONG_ARRAY)) return null; // malformed
            long[] data = states.getLongArray("data");
            int perLong = 64 / bits;
            long mask = (1L << bits) - 1L;
            for (int i = 0; i < 4096 && (i / perLong) < data.length; i++) {
                int pi = (int) ((data[i / perLong] >>> ((i % perLong) * bits)) & mask);
                if (pi < paletteSize) codes[i] = pi + 1;
            }
        }
        return new ParsedSection(y, labels, codes);
    }

    /** Air in the coarse sense: the empty name or a vanilla air block variant. */
    static boolean isAir(String name) {
        return name == null || name.isEmpty()
                || "minecraft:air".equals(name) || "minecraft:cave_air".equals(name)
                || "minecraft:void_air".equals(name);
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
}

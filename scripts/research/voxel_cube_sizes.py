#!/usr/bin/env python3
"""Measure world-cube byte sizes under several encodings.

Research harness for docs/world-query/research.md (owner's "compression as
resolution" idea). It reads Anvil region files (*.mca), parses the chunk
sections, and encodes the same 16^3 / 32^3 / 64^3 cubes from our world under:
ceilings
  raw_u16      one uint16 block-state id per voxel (the naive "block info")
  raw_palette  12-bit palette index per voxel, counted as 2 B (what a
               palette chunk looks like before RLE)
  rle          palette indices + run-length encoding (minecraft's own
               section palette, extended with RLE runs), zlib-compressed
  lod8         one level of detail: 8^3 -> 1 cell (block-id histogram per
               8^3, the 3D mipmap), zlib-compressed
  lod8_rle     LOD8 + RLE over the LOD ids, zlib-compressed
  lod4         two LOD levels: 4^3 -> 1 cell, zlib-compressed
All sizes are the serialised byte counts of the actual data arrays + a small
header, NOT estimates. zlib level 6 is used as the "stream compress" baseline.

Usage: python3 voxel_cube_sizes.py <region.mca> [<region.mca> ...]
Prints one JSON object per cube and a summary.
"""
import json
import struct
import sys
import zlib
from collections import Counter

SECTOR = 4096
AIR = {"minecraft:air", "minecraft:cave_air", "minecraft:void_air"}


# ---------------------------------------------------------------- NBT reader
def _varint(buf, i):
    val = 0
    shift = 0
    while True:
        b = buf[i]
        i += 1
        val |= (b & 0x7F) << shift
        shift += 7
        if not (b & 0x80):
            return val, i


def _nbt_payload(buf, i, typ):
    if typ == 1:
        return struct.unpack_from(">b", buf, i)[0], i + 1
    if typ == 2:
        return struct.unpack_from(">h", buf, i)[0], i + 2
    if typ == 3:
        return struct.unpack_from(">i", buf, i)[0], i + 4
    if typ == 4:
        return struct.unpack_from(">q", buf, i)[0], i + 8
    if typ == 5:
        return struct.unpack_from(">f", buf, i)[0], i + 4
    if typ == 6:
        return struct.unpack_from(">d", buf, i)[0], i + 8
    if typ == 7:
        n = struct.unpack_from(">i", buf, i)[0]
        return buf[i + 4:i + 4 + n], i + 4 + n
    if typ == 8:
        n = struct.unpack_from(">H", buf, i)[0]
        return buf[i + 2:i + 2 + n].decode("utf-8", "replace"), i + 2 + n
    if typ == 9:
        et = buf[i]
        n = struct.unpack_from(">i", buf, i + 1)[0]
        i += 5
        out = []
        for _ in range(n):
            v, i = _nbt_payload(buf, i, et)
            out.append(v)
        return out, i
    if typ == 10:
        return _nbt_compound(buf, i)
    if typ == 11:
        n = struct.unpack_from(">i", buf, i)[0]
        return list(struct.unpack_from(">%di" % n, buf, i + 4)), i + 4 + 4 * n
    if typ == 12:
        n = struct.unpack_from(">i", buf, i)[0]
        return list(struct.unpack_from(">%dq" % n, buf, i + 4)), i + 4 + 8 * n
    raise ValueError("bad nbt type %d" % typ)


def _nbt_compound(buf, i):
    out = {}
    while True:
        t = buf[i]
        i += 1
        if t == 0:
            return out, i
        n = struct.unpack_from(">H", buf, i)[0]
        i += 2
        name = buf[i:i + n].decode("utf-8", "replace")
        i += n
        v, i = _nbt_payload(buf, i, t)
        out[name] = v


def read_root(data):
    t = data[0]
    i = 1
    n = struct.unpack_from(">H", data, i)[0]
    i += 2 + n
    return _nbt_payload(data, i, t)[0]


def _long_list_unpack(longs, bits, count):
    """Unpack `count` `bits`-wide palette indices: LSB-first, no entry straddles a long."""
    bits = max(4, bits)
    per = 64 // bits
    mask = (1 << bits) - 1
    out = []
    for w in longs:
        w &= 0xFFFFFFFFFFFFFFFF
        for j in range(per):
            out.append((w >> (j * bits)) & mask)
            if len(out) == count:
                return out
    return out


# -------------------------------------------------------------- region read
def iter_chunks(path):
    with open(path, "rb") as f:
        hdr = f.read(SECTOR)
        for n in range(1024):
            entry = struct.unpack_from(">I", hdr, n * 4)[0]
            off, cnt = entry >> 8, entry & 0xFF
            if off == 0 or cnt == 0:
                continue
            f.seek(off * SECTOR)
            length = struct.unpack(">I", f.read(4))[0]
            comp = f.read(1)[0]
            body = f.read(length - 1)
            if comp == 2:
                data = zlib.decompress(body)
            elif comp == 1:
                import gzip
                data = gzip.decompress(body)
            else:
                continue
            try:
                root = read_root(data)
            except Exception:
                continue
            yield (n & 31, n >> 5), root


def chunk_blocks(root):
    """Return {y: (palette, indices[4096])} for the sections of a chunk."""
    secs = {}
    for s in root.get("sections", []):
        y = s.get("Y")
        bs = s.get("block_states")
        if bs is None:
            continue
        pal = bs.get("palette", [])
        names = [p.get("Name", "") for p in pal]
        longs = bs.get("data", None)
        if longs is None or len(longs) == 0:
            idx = [0] * 4096
        else:
            bits = max(1, (len(pal) - 1).bit_length())
            idx = _long_list_unpack(longs, bits, 4096)
        secs[y] = (names, idx)
    return secs


def cube_ids(chunks, origin, size):
    """Extract a size^3 cube of block-id strings starting at origin (x,y,z),
    reading across chunk borders from the `chunks` map {(cx,cz): sections}."""
    ox, oy, oz = origin
    out = []
    for dx in range(size):
        x = ox + dx
        for dz in range(size):
            z = oz + dz
            secs = chunks.get((x >> 4, z >> 4))
            for dy in range(size):
                y = oy + dy
                if secs is None:
                    out.append("minecraft:air")
                    continue
                ent = secs.get(y >> 4)
                if ent is None:
                    out.append("minecraft:air")
                    continue
                names, idx = ent
                out.append(names[idx[((y & 15) << 8) | ((z & 15) << 4) | (x & 15)]])
    return out


# ------------------------------------------------------------- the encoders
def enc_raw_u16(ids):
    uniq = {v: i for i, v in enumerate(sorted(set(ids)))}
    return 2 * len(ids) + 4 + 4 * len(uniq)


def enc_raw_palette(ids):
    uniq = sorted(set(ids))
    return 2 * len(ids) + 4 * len(uniq)


def rle_encode(ids):
    out = []
    for v in ids:
        if out and out[-1][0] == v:
            out[-1][1] += 1
        else:
            out.append([v, 1])
    return out


def enc_rle(ids):
    """Palette index per voxel + RLE runs (varint), zlib."""
    uniq = {v: i for i, v in enumerate(sorted(set(ids)))}
    runs = rle_encode([uniq[v] for v in ids])
    return len(zlib.compress(bytes(str(runs), "utf-8"), 6)) + 4 * len(uniq)


def lod_apply(ids, size, k):
    """k^3 -> 1 cell: the most common non-air id (or the unified id)."""
    # NOTE: measured as the dominant id per cell (mode), not a histogram.
    cells = size // k
    out = []
    for cx in range(cells):
        for cz in range(cells):
            for cy in range(cells):
                cnt = Counter()
                for dx in range(k):
                    for dz in range(k):
                        for dy in range(k):
                            cnt[ids[((cx * k + dx) * size + cz * k + dz) * size + (cy * k + dy)]] += 1
                cnt.pop("minecraft:air", None)
                out.append(cnt.most_common(1)[0][0] if cnt else "minecraft:air")
    return out


def enc_lod(ids, size, k):
    lod = lod_apply(ids, size, k)
    return len(zlib.compress(bytes(str(lod), "utf-8"), 6))


def enc_lod_rle(ids, size, k):
    lod = lod_apply(ids, size, k)
    runs = rle_encode(lod)
    return len(zlib.compress(bytes(str(runs), "utf-8"), 6))


def measure(ids, size):
    return {
        "size": size,
        "u16_raw": enc_raw_u16(ids),
        "palette_raw": enc_raw_palette(ids),
        "rle": enc_rle(ids),
        "lod8": enc_lod(ids, size, 2) if size >= 32 else None,
        "lod8_rle": enc_lod_rle(ids, size, 2) if size >= 32 else None,
        "lod4": enc_lod(ids, size, 4) if size >= 64 else None,
        "lod4_rle": enc_lod_rle(ids, size, 4) if size >= 64 else None,
        "distinct": len(set(ids)),
        "nonair": sum(1 for x in ids if x not in AIR),
    }


def main(paths):
    results = []
    for p in paths:
        by_chunk = {}
        for (cx, cz), root in iter_chunks(p):
            by_chunk[(cx, cz)] = chunk_blocks(root)
        if not by_chunk:
            continue
        # Four cubes per region, spread over the chunk grid (ground band, y up
        # from 48), so the sample is not one lucky column.
        xs = sorted({c[0] for c in by_chunk})
        zs = sorted({c[1] for c in by_chunk})
        spots = [((xs[0] + 2) * 16, (zs[0] + 2) * 16),
                 ((xs[len(xs) // 3] + 2) * 16, (zs[len(zs) // 3] + 2) * 16),
                 ((xs[2 * len(xs) // 3] + 2) * 16, (zs[2 * len(zs) // 3] + 2) * 16),
                 ((xs[-2] + 2) * 16, (zs[-2] + 2) * 16)]
        for (x0, z0) in spots:
            for size in (16, 32, 64):
                ids = cube_ids(by_chunk, (x0, 48, z0), size)
                r = measure(ids, size)
                r["region"] = p.split("/")[-1]
                r["origin"] = [x0, 48, z0]
                results.append(r)
    for r in results:
        print(json.dumps(r))
    print("---")
    for size in (16, 32, 64):
        rows = [r for r in results if r["size"] == size]
        for key in ("u16_raw", "palette_raw", "rle", "lod8", "lod8_rle", "lod4", "lod4_rle"):
            vals = [r[key] for r in rows if r.get(key) is not None]
            if vals:
                print("size=%d %-12s min=%d median=%d max=%d" % (
                    size, key, min(vals), sorted(vals)[len(vals) // 2], max(vals)))


if __name__ == "__main__":
    main(sys.argv[1:])

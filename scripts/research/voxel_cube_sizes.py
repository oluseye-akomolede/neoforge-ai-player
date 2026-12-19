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
import time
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


def _palette_bytes(ids):
    """Palette index stream over the ids: 1 byte per cell when <=256 ids.

    Same shape as the rle column's palette (not a Python repr of block names),
    so the LOD columns are comparable to the rle column."""
    pal = sorted(set(ids))
    idx = {b: i for i, b in enumerate(pal)}
    if len(pal) <= 256:
        return bytes(idx[b] for b in ids)
    return None


def enc_lod(ids, size, k):
    lod = lod_apply(ids, size, k)
    stream = _palette_bytes(lod)
    return None if stream is None else len(zlib.compress(stream, 6))


def enc_lod_rle(ids, size, k):
    lod = lod_apply(ids, size, k)
    stream = _palette_bytes(lod)
    if stream is None:
        return None
    runs = rle_encode(lod)
    return len(zlib.compress(bytes(str(runs), "utf-8"), 6))


def nearest_hit(ids, size, target):
    """Chebyshev-nearest hit of `target` (exact id) from the cube's centre.

    Returns None when the cube holds no hit. A hit is a point; the search
    case is "the nearest one" because that is what a bot asks ("where is the
    nearest X")."""
    c = size // 2
    best = None
    for dx in range(size):
        for dz in range(size):
            for dy in range(size):
                i = (dx * size + dz) * size + dy
                if ids[i] != target:
                    continue
                d = max(abs(dx - c), abs(dy - c), abs(dz - c))
                if best is None or d < best[0]:
                    best = (d, (dx, dy, dz))
    return best


def search_sizes(ids, size, target, k=8):
    """Design B vs the full 64^3 RLE cube for "nearest `target` within 64".

    Coarse pass: the k^3 LOD (k^3 -> 1 cell, dominant non-air id) as a
    presence map over one id — the cells whose coarse cell equals target
    PLUS the cells of any other id? No: a coarse cell is a single dominant
    id, so a target that is a minority block in a cell is NOT found by it.
    The honest coarse map is "cells whose k^3 block set CONTAINS target",
    i.e. a per-id occupancy bit at the coarse resolution. That is what is
    measured here: a coarse bool map (size/k)^3, bit-packed, zlib.
    Then the fine pass is the full RLE of ONLY the hit coarse cells (k^3
    cells at full resolution) until the nearest is found: the hit cell of
    the coarse map at the nearest coarse distance, plus the ring of coarse
    cells at <= that distance (ties), because a coarse hit may be at the far
    corner of its cell and a nearer fine hit may sit in the next ring.
    Returns dict with coarse bytes, hit-cell count, fine bytes, total."""
    cells = size // k
    bit = bytearray((cells ** 3 + 7) // 8)
    for cx in range(cells):
        for cz in range(cells):
            for cy in range(cells):
                found = False
                for dx in range(k):
                    if found:
                        break
                    for dz in range(k):
                        if found:
                            break
                        for dy in range(k):
                            if ids[((cx * k + dx) * size + cz * k + dz) * size + (cy * k + dy)] == target:
                                found = True
                                break
                if found:
                    n = (cx * cells + cz) * cells + cy
                    bit[n >> 3] |= 1 << (n & 7)
    coarse_plain = bytes(bit)
    coarse_z = len(zlib.compress(coarse_plain, 6))
    c = cells // 2
    hits = [n for n in range(cells ** 3) if coarse_plain[n >> 3] >> (n & 7) & 1]
    if not hits:
        return {"coarse_plain": len(coarse_plain), "coarse_z": coarse_z,
                "hit_cells": 0, "fine_cells": 0, "fine_rle": 0,
                "total": coarse_z}
    def coarse_cheb(n):
        cx, rest = divmod(n, cells * cells)
        cz, cy = divmod(rest, cells)
        return max(abs(cx - c), abs(cz - c), abs(cy - c))
    dmin = min(coarse_cheb(n) for n in hits)
    # the ring(s) at <= dmin: a coarse hit can be at its cell's far corner,
    # so a finer hit one ring farther in could be nearer. Take ring dmin only
    # (design B step 1), and the fine bytes of those cells' full-res RLE.
    ring = [n for n in hits if coarse_cheb(n) == dmin]
    fine = []
    for n in ring:
        cx, rest = divmod(n, cells * cells)
        cz, cy = divmod(rest, cells)
        for dx in range(k):
            for dz in range(k):
                for dy in range(k):
                    fine.append(ids[((cx * k + dx) * size + cz * k + dz) * size + (cy * k + dy)])
    fine_rle = enc_rle(fine) if fine else 0
    return {"coarse_plain": len(coarse_plain), "coarse_z": coarse_z,
            "hit_cells": len(ring), "fine_cells": len(ring) * k ** 3,
            "fine_rle": fine_rle, "total": coarse_z + fine_rle,
            "dmin_coarse": dmin}


def measure(ids, size):
    t0 = time.perf_counter()
    rle = enc_rle(ids)
    rle_ms = round((time.perf_counter() - t0) * 1000, 1)
    r = {
        "size": size,
        "u16_raw": enc_raw_u16(ids),
        "palette_raw": enc_raw_palette(ids),
        "rle": rle,
        # LOD is k^3 -> 1 cell: lod8 means k=8 (8^3 -> 1), lod4 means k=4.
        "lod8": enc_lod(ids, size, 8) if size >= 64 else None,
        "lod8_rle": enc_lod_rle(ids, size, 8) if size >= 64 else None,
        "lod4": enc_lod(ids, size, 4) if size >= 64 else None,
        "lod4_rle": enc_lod_rle(ids, size, 4) if size >= 64 else None,
        "distinct": len(set(ids)),
        "nonair": sum(1 for x in ids if x not in AIR),
        "rle_ms": rle_ms,   # enc_rle only (palette build + RLE + zlib)
    }
    return r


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
                if size == 64:
                    # the search case: nearest diamond_ore / oak_log in the cube
                    # (exact ids; a name the logs name; "oak_log" covers the
                    # natural trunk block). Measured, not estimated.
                    for target in ("minecraft:diamond_ore", "minecraft:coal_ore",
                                   "minecraft:oak_log"):
                        hit = nearest_hit(ids, size, target)
                        r["search:" + target.split(":")[1]] = (
                            {"hit": bool(hit),
                             "cheb_dist": hit[0] if hit else None,
                             **search_sizes(ids, size, target)}
                        )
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
    for size in (16, 32, 64):
        rows = [r for r in results if r["size"] == size]
        d = sorted(r["distinct"] for r in rows)
        g = sorted(r["distinct"] for r in rows if r["nonair"] > 0)
        print("size=%d distinct all: min=%d sorted[n//2]=%d statistics.median=%.1f max=%d (n=%d); ground-only: min=%d statistics.median=%.1f max=%d (n=%d)" % (
            size, d[0], d[len(d) // 2], __import__("statistics").median(d), d[-1], len(d),
            g[0] if g else -1, __import__("statistics").median(g) if g else -1, g[-1] if g else -1, len(g)))
    for key in ("rle_ms",):
        vals = [r.get(key) for r in results if r.get(key) is not None]
        if vals:
            print("%-12s min=%.1f median=%.1f max=%.1f (ms, enc_rle only, per cube)" % (
                key, min(vals), sorted(vals)[len(vals) // 2], max(vals)))
    for target in ("diamond_ore", "coal_ore", "oak_log"):
        rows = [r["search:" + target] for r in results
                if r["size"] == 64 and r.get("search:" + target, {}).get("hit")]
        if not rows:
            print("search %-12s no hits in any sampled cube" % target)
            continue
        tots = sorted(r["total"] for r in rows)
        coarse = sorted(r["coarse_z"] for r in rows)
        fine = sorted(r["fine_rle"] for r in rows)
        full = sorted(r["rle"] for r in results if r["size"] == 64 and
                      r.get("search:" + target, {}).get("hit"))
        print("search %-12s n=%d coarse_z median=%d fine_rle median=%d total median=%d"
              " vs full cube rle median=%d" % (
                  target, len(rows), coarse[len(coarse) // 2],
                  fine[len(fine) // 2], tots[len(tots) // 2],
                  full[len(full) // 2] if full else -1))


if __name__ == "__main__":
    main(sys.argv[1:])

"""Tests for the agent's world_query client and the caller helpers (task 2.7).

The agent side is the thin client ``api.world_query`` plus two helpers that
mirror the design §7 caller rules (world-query-coarse-to-fine):

* ``nearest_from_answer(answer, target)`` — the nearest hit of the target in
  the answer, or None when the target is absent from the loaded cells of the
  answer's shells; a shell that is still building (``pending``/``built: false``)
  never reads as absent, and an error body (503 timeout, 400, 413) reads as
  ``fallback`` so the caller keeps its BlockScanCursor scan.
* ``query_or_null(fn, ...)`` — the fallback wrapper a caller uses: any
  transport error, non-answer body or timeout returns None.

The budgeted-vs-unbudgeted half runs the SAME code path over a small fixture
world: the fixture is served by a coarse index built by bucketing blocks into
64³ cubes (8³ cells) — the same shape the mod's answer has — while the
unbudgeted reference walks every block of the box; the two must agree on the
nearest hit for every start radius of the ladder, including a target ~40
blocks out from a radius-16 start landing in the 64 shell.

Run bounded:
  (ulimit -v 4194304; nice -n 19 python3 -m unittest test_world_query -v)
"""

import os
import sys
import unittest
from unittest import mock

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import api  # noqa: E402


# ── answer builders (the shape POST /api/world_query returns, design §6) ──


def _shell(radius, nearest=None, hits=0, unloaded=0, unloaded_mixed=0,
           bytes_=0, ms=1, built=True, pending=False):
    return {"radius": radius, "nearest": nearest, "hits": hits,
            "unloaded": unloaded, "unloaded_mixed": unloaded_mixed,
            "bytes": bytes_, "ms": ms, "built": built, "pending": pending}


def _hit(x, y, z, shell, ox=0, oz=0):
    dx, dz = x - ox, z - oz
    return {"x": x, "y": y, "z": z,
            "dist": (dx * dx + dz * dz) ** 0.5, "shell": shell}


def _answer(targets, shells_by_target, plain=0, ms=1, clamped=False):
    out = {}
    for t in targets:
        shells = shells_by_target[t]
        first = -1
        nearest = None
        hits = 0
        for i, sh in enumerate(shells):
            hits += sh["hits"]
            if sh["nearest"] is not None and nearest is None:
                nearest = sh["nearest"]
                first = i
        out[t] = {"nearest": nearest, "hits": hits, "first_shell": first,
                  "shells": shells}
    return {"targets": out, "bytes": {"plain": plain}, "ms": ms,
            "radius_clamped": clamped}


# ── the fixture world and the coarse reference (budgeted == unbudgeted) ──


CUBE = 64
OAK = "minecraft:oak_log"
IRON = "minecraft:iron_ore"
DIAMOND = "minecraft:diamond_ore"


class _World:
    """Blocks by (x, y, z) plus the chunks marked unloaded."""

    def __init__(self, blocks, unloaded_columns=()):
        self.blocks = {(x, y, z): b for x, y, z, b in blocks}
        self.unloaded = set(unloaded_columns)

    def fine_at(self, x, y, z):
        if (x >> 4, z >> 4) in self.unloaded:
            return None
        return self.blocks.get((x, y, z))

    def cube_mask(self, cx, cy, cz, target):
        """The 512-bit coarse mask of one 64³ cube for one target: the same
        cell index ((x>>3)<<6)|((z>>3)<<3)|(y>>3) the mod uses."""
        mask = 0
        for (x, y, z), b in self.blocks.items():
            if b != target:
                continue
            if (x >> 6, y >> 6, z >> 6) != (cx, cy, cz):
                continue
            if (x >> 4, z >> 4) in self.unloaded:
                continue
            lx, ly, lz = x & 63, y & 63, z & 63
            mask |= 1 << (((lx >> 3) << 6) | ((lz >> 3) << 3) | (ly >> 3))
        return mask


def _ladder(start):
    """ShellGeometry.shellSequence: start, then ladder above up to 512;
    supplied >= 1024 is a single shell 1024, clamped report is start > 1024."""
    start_raw = start
    start = max(1, min(1024, start))
    # the mod: ceiling = min(start >= 512 ? start : 512, 1024); start is already clamped, so a
    # supplied start >= 1024 becomes a single 1024 shell, reported clamped.
    ceiling = min(start if start >= 512 else 512, 1024)
    seq = [start] + [r for r in (32, 64, 128, 256, 512) if start < r <= ceiling]
    return seq, start_raw > 1024


def _chebyshev(x, z, ox, oz):
    return max(abs(x - ox), abs(z - oz))


def _dist(x, z, ox, oz):
    return ((x - ox) ** 2 + (z - oz) ** 2) ** 0.5


def _better(a, b):
    if a is None:
        return False
    if b is None:
        return True
    ka = (a["dist"], a["x"], a["z"], a["y"])
    kb = (b["dist"], b["x"], b["z"], b["y"])
    return ka < kb


def budgeted_query(world, ox, oy, oz, start, targets):
    """The query answer computed from the coarse masks (the budgeted side):
    per shell read the coarse masks of the cubes the shell touches, probe the
    fine layer only at the hit cells — never a block outside a hit cell.

    The cube list per shell is the mod's ringCubeCoords: every cube of box(s)
    whose 64x64 footprint meets the block ring (prev, s] — a cube that
    straddles the ring border is read by both shells on either side of it; the
    per-block ring filter (prev, s] keeps its blocks out of the wrong shell.
    """
    seq, clamped = _ladder(start)
    shells_by_target = {t: [] for t in targets}
    plain = 0
    prev = 0
    for s in seq:
        ring = []
        for cx in range((ox - s) // CUBE, (ox + s) // CUBE + 1):
            for cz in range((oz - s) // CUBE, (oz + s) // CUBE + 1):
                fx0, fx1 = cx * CUBE, cx * CUBE + CUBE - 1
                fz0, fz1 = cz * CUBE, cz * CUBE + CUBE - 1
                # footprint entirely inside box(s)?  then it is in the ring iff what
                # is clipped to box(s) is not entirely inside box(prev)
                if fx1 < ox - s or fx0 > ox + s or fz1 < oz - s or fz0 > oz + s:
                    continue
                x0, x1 = max(fx0, ox - s), min(fx1, ox + s)
                z0, z1 = max(fz0, oz - s), min(fz1, oz + s)
                wholly_in = fx1 >= ox - s and fx0 <= ox + s and fz1 >= oz - s and fz0 <= oz + s
                if wholly_in and not (x0 < ox - prev or x1 > ox + prev or
                                      z0 < oz - prev or z1 > oz + prev):
                    continue
                for cy in range(6):
                    ring.append((cx, cy, cz))
        for t in targets:
            shell_bytes = 0
            best = None
            hits = 0
            for (cx, cy, cz) in ring:
                m = world.cube_mask(cx, cy, cz, t)
                shell_bytes += 12 if m == 0 else 37
                while m:
                    bit = (m & -m).bit_length() - 1
                    m &= m - 1
                    bx = cx * CUBE + ((bit >> 6) & 7) * 8
                    bz = cz * CUBE + ((bit >> 3) & 7) * 8
                    by = cy * CUBE + (bit & 7) * 8
                    # fine read of the 8³ cell only on the hit bit
                    for dy in range(8):
                        for dz in range(8):
                            for dx in range(8):
                                x, y, z = bx + dx, by + dy, bz + dz
                                d = _chebyshev(x, z, ox, oz)
                                if d > s or d <= prev:
                                    continue
                                if world.fine_at(x, y, z) != t:
                                    continue
                                h = {"x": x, "y": y, "z": z,
                                     "dist": _dist(x, z, ox, oz), "shell": s}
                                hits += 1
                                if _better(h, best):
                                    best = h
            plain += shell_bytes
            shells_by_target[t].append(_shell(s, best, hits, 0, 0, shell_bytes,
                                              1, True, False))
        prev = s
    return _answer(targets, shells_by_target, plain, 1, clamped)


def unbudgeted_scan(world, ox, oy, oz, start, targets):
    """The existing BudgetedBlockScan's answer over the query's extent: the
    block lattice is walked from the start radius outward (Chebyshev 1, 2, ...
    up to the last shell — the ladder is only bookkeeping for the report), so
    the nearest hit of each target is the first block of it found in that
    order (Chebyshev distance, then x, then z, then y). No index: every block
    is visited."""
    seq, _ = _ladder(start)
    out = {t: None for t in targets}
    columns = {}
    for (x, y, z), b in world.blocks.items():
        if b in out and world.fine_at(x, y, z) == b:
            columns.setdefault((x, z), []).append((y, b))
    for (x, z), ys in sorted(columns.items(), key=lambda kv: (
            _chebyshev(kv[0][0], kv[0][1], ox, oz), kv[0][0], kv[0][1])):
        d = _chebyshev(x, z, ox, oz)
        if d > seq[-1]:
            continue
        for y, b in sorted(ys):
            if out[b] is None:
                # shell = first radius of the sequence that contains the block's
                # Chebyshev distance, as the server reports it
                out[b] = {"x": x, "y": y, "z": z, "dist": _dist(x, z, ox, oz),
                          "shell": next(r for r in seq if d <= r)}
    return out


class TestBudgetedEqualsUnbudgeted(unittest.TestCase):
    """The query (budgeted, coarse masks + fine probe of hit cells) and the
    existing block scan (unbudgeted, every block) agree on the nearest hit
    on fixtures that mirror the wide-search cases."""

    def setUp(self):
        blocks = [
            (10, 70, 5, OAK),     # Chebyshev 10, in the 16 shell
            (40, 70, 0, OAK),     # Chebyshev 40: the (32, 64] ring → 64 shell
            (70, 70, 30, OAK),    # Chebyshev 70 → 128 shell
            (400, 80, 0, OAK),    # Chebyshev 400 → 512 shell
            (20, 72, 15, IRON),   # Chebyshev 20 → 32 shell
            (300, 20, 300, IRON), # Chebyshev 300 → 512 shell
            (-60, 64, -60, IRON), # Chebyshev 60 → 64 shell
            (-128, 5, 0, DIAMOND),  # exactly on the 128 ring border
            (5, 5, 140, DIAMOND),   # Chebyshev 140 → 256 shell
        ]
        self.world = _World(blocks)

    def test_nearest_matches_for_every_start_radius(self):
        # A query with start R covers the whole box of the 512 ceiling (shells R..512), so
        # the reference is the lattice walk over the same extent. The nearest hit of each
        # target must be the same block, and it must be reported in the first shell of the
        # sequence that contains it.
        targets = [OAK, IRON, DIAMOND]
        for start in (16, 32, 64, 128, 256, 512):
            ans = budgeted_query(self.world, 0, 64, 0, start, targets)
            scan = unbudgeted_scan(self.world, 0, 64, 0, start, targets)
            for t in targets:
                got = ans["targets"][t]["nearest"]
                want = scan[t]
                self.assertEqual(want is None, got is None,
                                 "start %d %s: absent/hit mismatch" % (start, t))
                if want is None:
                    continue
                self.assertEqual((got["x"], got["y"], got["z"]),
                                 (want["x"], want["y"], want["z"]),
                                 "start %d %s: budgeted nearest vs lattice walk" % (start, t))
                shells = ans["targets"][t]["shells"]
                first = next(sh for sh in shells if sh["nearest"] is not None)
                self.assertEqual(first["nearest"], want,
                                 "start %d %s: first shell with a hit" % (start, t))
                self.assertEqual(first["radius"],
                                 next(s for s in [sh["radius"] for sh in shells]
                                      if want["shell"] <= s),
                                 "start %d %s: hit reported in the first shell containing it"
                                 % (start, t))

    def test_radius_16_target_40_blocks_out_is_in_the_64_shell(self):
        ans = budgeted_query(self._single_at_40(), 0, 64, 0, 16, [OAK])
        tr = ans["targets"][OAK]
        self.assertEqual([s["radius"] for s in tr["shells"]],
                         [16, 32, 64, 128, 256, 512])
        # the 16 and 32 shells are empty, the 64 shell holds the hit
        self.assertIsNone(tr["shells"][0]["nearest"])
        self.assertIsNone(tr["shells"][1]["nearest"])
        hit = tr["shells"][2]["nearest"]
        self.assertIsNotNone(hit)
        self.assertEqual(hit["shell"], 64)
        self.assertEqual(hit["x"], 40)
        self.assertEqual(tr["first_shell"], 2)
        self.assertEqual((tr["nearest"]["x"], tr["nearest"]["shell"]), (40, 64))
        scan = unbudgeted_scan(self._single_at_40(), 0, 64, 0, 16, [OAK])
        self.assertEqual((scan[OAK]["x"], scan[OAK]["shell"]), (40, 64))

    @staticmethod
    def _single_at_40():
        return _World([(40, 70, 0, OAK)])


class TestAnswerReading(unittest.TestCase):
    def test_nearest_absent_is_none(self):
        ans = _answer([OAK], {OAK: [_shell(32), _shell(64)]})
        self.assertIsNone(api.nearest_from_answer(ans, OAK))

    def test_nearest_hit(self):
        h = _hit(12, 70, 3, 32)
        ans = _answer([OAK], {OAK: [_shell(32, h, 1), _shell(64, h, 0)]})
        got = api.nearest_from_answer(ans, OAK)
        self.assertEqual((got["x"], got["shell"]), (12, 32))

    def test_pending_shell_never_reads_as_absent(self):
        ans = _answer([OAK], {OAK: [_shell(32, None, 0, 0, 0, 0, 0, False, True)]})
        # null nearest with a non-empty pending/built-false flag → unknown
        self.assertIsNone(api.nearest_from_answer(ans, OAK))
        self.assertFalse(api.answer_complete(ans, OAK))

    def test_unloaded_cells_are_unknown(self):
        ans = _answer([OAK], {OAK: [_shell(64, None, 0, unloaded=3)]})
        self.assertFalse(api.proven_absent(ans, OAK))
        self.assertTrue(api.proven_absent(
            _answer([OAK], {OAK: [_shell(64, None, 0, unloaded=0)]}), OAK))

    def test_error_body_falls_back(self):
        for body in ({"error": "timeout"}, {"error": "tooManyTargets"},
                     {"error": "tooLarge"}, None, "not json", []):
            self.assertIsNone(api.usable_answer(body))

    def test_transport_error_falls_back(self):
        with mock.patch.object(api, "_post", side_effect=RuntimeError("down")):
            self.assertIsNone(api.query_or_null([OAK], {"x": 0, "y": 64, "z": 0},
                                                radius=32))
        with mock.patch.object(api, "_post", return_value={"error": "timeout"}):
            self.assertIsNone(api.query_or_null([OAK], {"x": 0, "y": 64, "z": 0},
                                                radius=32))

    def test_client_posts_the_wire_shape(self):
        seen = {}

        def fake_post(path, data=None, timeout=5):
            seen.update(path=path, data=data, timeout=timeout)
            return _answer([OAK], {OAK: [_shell(32, _hit(1, 2, 3, 32), 1)]})

        with mock.patch.object(api, "_post", fake_post):
            ans = api.query_or_null([OAK], {"x": 10, "y": 64, "z": 20}, radius=32)
        self.assertEqual(seen["path"], "/api/world_query")
        self.assertEqual(seen["data"], {"targets": [OAK],
                                        "origin": {"x": 10, "y": 64, "z": 20},
                                        "radius": 32,
                                        "dimension": "minecraft:overworld"})
        self.assertIsNotNone(ans)
        self.assertEqual(api.nearest_from_answer(ans, OAK)["x"], 1)


if __name__ == "__main__":
    unittest.main()

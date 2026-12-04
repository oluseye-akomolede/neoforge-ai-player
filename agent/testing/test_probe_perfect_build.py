"""The perfect-build probe's builders, tested against the SAME predicate it probes.

The probe (probe_perfect_build.py) writes RCON setblocks into a live pod then
runs the task's own check. We cannot boot a pod here, so these tests take the
builders' setblock commands, apply them to an in-memory block map shaped
exactly like `eval_world.read_hut_regions` / `read_chests` scan, and run the
real `world_checks` predicate. That proves the BOTH-WAYS contract the lead
required (22:48Z):

  * the FULL hut builder must produce a region `hut_ok` ACCEPTS (perfect PASS),
  * the PARTIAL (two-wall) builder must produce one it REJECTS (partial FAIL),
  * the untouched start state must be REJECTED (do-nothing FAIL),
  * the store_in_chest builder's chest must land in a cell `read_chests`' scan
    covers (so the perfect build is READ, not silently unread), and the
    do-nothing empty map must grade FAIL, not UNREAD.

If a builder here disagrees with the check, the live probe would report a
harness bug. This catches that disagreement in the suite instead.
"""
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import probe_perfect_build as P     # noqa: E402
import world_checks as W            # noqa: E402
import task_suite as TS             # noqa: E402

AIR = "minecraft:air"
PLANK = "minecraft:oak_planks"
R = W.CLEAR_RADIUS
PAD = W.HUT_STANDOFF
WALL_TOP = W.HUT_WALL_TOP


def _empty_region(cx=0, cy=0, cz=0):
    """The block map read_hut_regions would scan, all air initially.

    The scan box half-extent is `PAD + 2*R` (the far wall is that far out),
    matching eval_world.read_hut_regions.
    """
    reach = PAD + 2 * R
    d = {}
    for x in range(cx - reach, cx + reach + 1):
        for z in range(cz - reach, cz + reach + 1):
            for y in range(cy, cy + WALL_TOP + 1):
                d[(x, y, z)] = AIR
    return d


def _apply(region, cmds):
    """Apply setblock commands from a builder onto a region map (outside stays air).

    Builder commands name absolute coords; a cell outside the scanned region is
    genuinely not read, so it stays absent (not air) -- exactly as the live
    reader would not see it. That is the point: a builder that puts its walls
    outside the scan box reads as empty in the check.
    """
    for c in cmds:
        parts = c.split()
        if parts[0] != "setblock":
            continue
        x, y, z = int(parts[1]), int(parts[2]), int(parts[3])
        if (x, y, z) in region:
            region[(x, y, z)] = parts[4]
    return region


def _flatten(spec):
    """A builder returns a flat list OR a list of rounds; flatten to commands."""
    if spec and isinstance(spec[0], list):
        return [c for round_ in spec for c in round_]
    return spec


class TestHutBothWays(unittest.TestCase):
    A = (0, 0, 0)  # anchor at origin; facing +Z is the probe's default

    def _region_after(self, cmds):
        region = _empty_region(*self.A)
        return _apply(region, _flatten(cmds))

    def test_do_nothing_region_fails(self):
        # Untouched world: all air, no ring -> the check must say no.
        region = _empty_region(*self.A)
        ok, _ = W.hut_ok(region)
        self.assertFalse(ok, "an untouched world must not pass build_hut")

    def test_full_bot_hut_passes(self):
        cmds = P._build_hut_botshelter_cmds(*self.A, facing=(0, 1))
        ok, reason = W.hut_ok(self._region_after(cmds))
        self.assertTrue(ok, f"full bot hut must pass its own check: {reason}")

    def test_partial_two_walls_fails(self):
        # The lead's partial: two opposing walls (2 walls of the 4). Its
        # perimeter at any one layer is 10 cells (< WALL_MIN=12) -> FAIL.
        cmds = P._partial_hut_cmds(*self.A, facing=(0, 1))
        ok, reason = W.hut_ok(self._region_after(cmds))
        self.assertFalse(
            ok, f"a two-wall partial must NOT pass (re-anchoring trap): {reason}")

    def test_partial_is_not_trivially_empty(self):
        # Guard the test above: the partial must actually WRITE walls, so its
        # FAIL is 'not enough walls', not 'nothing was written'. Two 5-wide
        # walls over 3 layers = 30 blocks -- more than the full hut has on ONE
        # layer, but they do not form a ring (per-layer perimeter stays 10).
        cmds = _flatten(P._partial_hut_cmds(*self.A, facing=(0, 1)))
        self.assertTrue(any("setblock" in c for c in cmds))
        region = self._region_after(cmds)
        solid = sum(1 for b in region.values() if b not in (AIR, None))
        self.assertGreater(solid, 0, "partial wrote no blocks")
        self.assertEqual(solid, 2 * (2 * R + 1) * (WALL_TOP + 1),
                         "two 5-wide walls over the wall height")


class TestStoreInChestBothWays(unittest.TestCase):
    def test_do_nothing_empty_map_is_fail_not_unread(self):
        # Untouched world: no chest -> read_chests returns {}. The check raises
        # 'no chest contents were read'. For the DO-NOTHING probe that raise is
        # world-truth ("no chest"), so _grade_do_nothing must return FAIL (False),
        # NOT UNREAD (None) -- otherwise a task that trivially passes (the 4.6
        # class) would hide behind an UNREAD and never be caught.
        task = next(t for t in TS.TASKS if t.name == "store_in_chest")
        ok, reason = P._grade_do_nothing(task, {"items_per_chest": {}})
        self.assertIs(ok, False, f"do-nothing must be FAIL, got {ok}: {reason}")

    def test_do_nothing_unreadable_chest_stays_unread(self):
        # Contrast: if a chest EXISTS but its Items are unreadable (a non-empty
        # map can't express that, so model it as the reader raising while the
        # map is None), the do-nothing grade must stay UNREAD, never FAIL.
        task = next(t for t in TS.TASKS if t.name == "store_in_chest")
        ok, _ = P._grade_do_nothing(task, {"items_per_chest": None})
        self.assertIsNone(ok, "unreadable chest on do-nothing must stay UNREAD")

    def test_chest_cell_is_covered_by_the_scan(self):
        # The perfect chest must sit inside read_chests' scan band (x,z +-4,
        # y in cy-1..cy+1) or the perfect build reads as 'no chest' and the
        # check wrongly fails a perfect world (the 4.7 unread bug).
        ax, ay, az = 10, 64, 10
        rounds = P._store_in_chest_cmds(ax, ay, az, bot="Evaluator")
        flat = _flatten(rounds)
        chest = [c for c in flat if c.split()[0] == "setblock"][0].split()
        cx, cy, cz = int(chest[1]), int(chest[2]), int(chest[3])
        self.assertTrue(ax - 4 <= cx <= ax + 4, "chest x outside read band")
        self.assertTrue(az - 4 <= cz <= az + 4, "chest z outside read band")
        self.assertTrue(ay - 1 <= cy <= ay + 1, "chest y outside read band")
        # And it must NOT be the bot's own feet column (a chest cannot be placed
        # where the player stands -- the old builder's silent no-op).
        self.assertNotEqual((cx, cy, cz), (ax, ay, az))

    def test_store_builder_places_then_fills_in_separate_rounds(self):
        # 4.7: the setblock and the item replace must be in DIFFERENT RCON
        # rounds, so the chest's block entity exists before items go in. A
        # single batch makes item replace silently no-op on a fresh chest.
        rounds = P._store_in_chest_cmds(0, 0, 0, bot="Evaluator")
        self.assertTrue(rounds and isinstance(rounds[0], list),
                        "store builder must return rounds (list of lists)")
        setblock_round = next((i for i, r in enumerate(rounds)
                               if any(c.startswith("setblock") for c in r)), None)
        item_round = next((i for i, r in enumerate(rounds)
                           if any(c.startswith("item replace") for c in r)), None)
        self.assertIsNotNone(setblock_round)
        self.assertIsNotNone(item_round)
        self.assertGreater(item_round, setblock_round,
                           "item replace must run in a LATER round than setblock")

    def test_store_builder_moves_the_bot_off_the_anchor(self):
        # A chest cannot be placed in the cell the player occupies, so the
        # builder must teleport the bot away from the anchor before setblock.
        rounds = P._store_in_chest_cmds(5, 70, 5, bot="Evaluator")
        flat = _flatten(rounds)
        self.assertTrue(any(c.startswith("tp Evaluator") for c in flat),
                        "store builder must teleport the bot off the anchor")


class TestPartialAlsoFailsAtEveryLayer(unittest.TestCase):
    def test_best_ring_under_min(self):
        # Direct numeric proof, independent of the region filter: the two
        # opposing walls form a 5-wide run of 5 on each side = 10 perimeter
        # cells per layer, under WALL_MIN (12), for all 3 layers.
        outside = "out"
        cmds = _flatten(P._partial_hut_cmds(0, 0, 0, facing=(0, 1)))
        ox, oz = 2, 2   # origin = anchor + 2*facing
        per_layer = {}
        for c in cmds:
            if not c.startswith("setblock"):
                continue
            _, _x, y, _z, _b = c.split()
            per_layer[int(y)] = per_layer.get(int(y), 0) + 1
        for y, n in per_layer.items():
            self.assertEqual(n, 10, f"layer y={y} wrote {n}, expected 10")
            self.assertLess(n, W.WALL_MIN)


class TestDisplaceForReturn(unittest.TestCase):
    """4.6: the displacement gate must BITE when read-back is still inside."""

    BOX = {"box_x0": -2, "box_y0": 63, "box_z0": -2,
           "box_x1": 2, "box_y1": 66, "box_z1": 2}

    def _run(self, readback):
        import testing.eval_world as E
        sent = {}
        orig_api, orig_pos, orig_sleep, orig_time = (
            E._api_json, E.read_bot_position, E.time.sleep, E.time.time)
        # The readback never matches the target for the refuse cases, so the
        # real wait_for_bot_position would spin the full 30s real deadline.
        # Advance a fake clock per read so the poll expires in one loop, and
        # stub sleep so the poll never waits for real.
        clock = {"t": 0.0}

        def fake_api(world, path, body=None, method="POST"):
            sent["path"] = path
            sent["body"] = body
            return {}

        def fake_pos(world, bot, *a, **k):
            clock["t"] += 1.0
            return readback

        E._api_json, E.read_bot_position = fake_api, fake_pos
        E.time.sleep = lambda *_: None
        E.time.time = lambda: clock["t"]
        try:
            # x,y,z = spawn (0,64,0); box +-2 => displaced to +15 must be OUT.
            rep = E.displace_for_return(
                type("W", (), {"bot_name": "Evaluator"})(),
                x=0, y=64, z=0, box=self.BOX)
        finally:
            E._api_json, E.read_bot_position = orig_api, orig_pos
            E.time.sleep, E.time.time = orig_sleep, orig_time
        return rep, sent

    def test_outside_pass(self):
        rep, sent = self._run({"x": 15.0, "y": 64.0, "z": 0.0})
        self.assertTrue(rep["ok"], rep["failures"])
        self.assertIs(rep["inside_after"], False)
        self.assertIn("teleport", sent["path"])

    def test_still_inside_refuses(self):
        rep, _ = self._run({"x": 1.0, "y": 64.0, "z": 1.0})
        self.assertFalse(rep["ok"], "still-inside must refuse")
        self.assertIs(rep["inside_after"], True)

    def test_unreadable_readback_refuses(self):
        # A position read that fails must NOT pass by default.
        rep, _ = self._run(None)
        self.assertFalse(rep["ok"], "unreadable read-back must refuse")
        self.assertIsNone(rep["inside_after"])

    def test_displace_polls_through_a_stale_read_to_the_target(self):
        """The real live failure (12-03): the teleport applies on the next
        server tick, so an immediate read returns the PRE-move position. A
        reader that answers the spawn N times then the target MUST still
        displace -- this drives the actual displace_for_return path through a
        stale-then-move sequence, so a single-read regression reddens it.

        Patches only read_bot_position; the real wait_for_bot_position loop
        runs. sleep is stubbed so the poll does not actually wait.
        """
        import testing.eval_world as E
        orig_api, orig_pos, orig_sleep = (
            E._api_json, E.read_bot_position, E.time.sleep)
        orig_wait = E.wait_for_bot_position
        pre, target = {"x": 0.0, "y": 64.0, "z": 0.0}, {"x": 15.0, "y": 64.0, "z": 0.0}
        reads = {"n": 0, "bot_position": None}

        def fake_api(world, path, body=None, method="POST"):
            return {"_rc": 0}

        def stale_then_move(world, bot, *a, **k):
            reads["n"] += 1
            # First 3 reads are the untouched spawn; the 4th lands.
            return pre if reads["n"] <= 3 else target

        def capture_wait(*a, **k):
            pos = orig_wait(*a, **k)
            reads["bot_position"] = pos
            return pos

        E._api_json, E.read_bot_position = fake_api, stale_then_move
        E.wait_for_bot_position = capture_wait
        E.time.sleep = lambda *_: None
        try:
            rep = E.displace_for_return(
                type("W", (), {"bot_name": "Evaluator"})(),
                x=0, y=64, z=0, box=self.BOX)
        finally:
            E._api_json, E.read_bot_position = orig_api, orig_pos
            E.wait_for_bot_position, E.time.sleep = orig_wait, orig_sleep
        self.assertGreaterEqual(reads["n"], 4,
                                "the poll must read past the stale answers")
        # The position the helper settled on is the target, not the stale spawn.
        self.assertEqual(reads["bot_position"], target)
        self.assertTrue(rep["ok"], rep["failures"])
        self.assertIs(rep["inside_after"], False)

    def test_the_poll_stops_on_the_tolerance_match_not_the_timeout(self):
        """The test above settles on the target even when the tolerance compare
        is dead, because its last stale-then-move read is already the target
        and the timeout branch returns the LAST read too. So it pins the loop,
        not the match predicate (reviewer, 12-04 04:20Z).

        Here every read is a NEAR-MISS: off by 1.0 on x, inside
        TOLERANCE_HORIZONTAL (1.5) but not equal to the asked-for x. Only the
        match branch can accept it -- a dead predicate keeps polling until the
        deadline and settles on the very same dict, so the read COUNT is what
        separates the two paths. That is the assertion this test exists for.
        """
        import testing.eval_world as E
        orig_pos, orig_sleep = E.read_bot_position, E.time.sleep
        reads = {"n": 0}
        # Within tolerance (1.0 < 1.5), deliberately not the requested x.
        near_miss = {"x": 14.0, "y": 64.0, "z": 0.0}

        def always_near_miss(world, bot, *a, **k):
            reads["n"] += 1
            return dict(near_miss)

        E.read_bot_position = always_near_miss
        E.time.sleep = lambda *_: None
        try:
            got = E.wait_for_bot_position(
                type("W", (), {"bot_name": "Evaluator"})(), "Evaluator",
                x=15.0, y=64.0, z=0.0, timeout_s=30, poll_s=0.5)
        finally:
            E.read_bot_position, E.time.sleep = orig_pos, orig_sleep
        self.assertEqual(got, near_miss)
        # Match path: ONE read. Timeout path: the clock really elapses (the
        # live timeout_s is 30 with poll_s 0.5, i.e. ~60 reads).
        self.assertEqual(
            reads["n"], 1,
            "the tolerance match must accept the near-miss on the first read; "
            f"{reads['n']} reads means the poll fell through to the deadline")

    def test_a_refused_teleport_reports_the_post_outcome(self):
        """_api_json never raises: it returns {"_rc", "_err"} on failure. When
        the teleport POST is refused the failure text MUST carry that, or an
        unmoved bot is indistinguishable from a rejected order. Live case
        2026-12-03: sent (15,118,0), read back the untouched spawn."""
        import testing.eval_world as E
        orig_api, orig_pos, orig_sleep, orig_time = (
            E._api_json, E.read_bot_position, E.time.sleep, E.time.time)
        sent = {}
        clock = {"t": 0.0}

        def refusing_api(world, path, body=None, method="POST"):
            sent["body"] = body
            return {"_rc": 1, "_err": "bot not ready (still spawning)"}

        def unchanged_pos(world, bot, *a, **k):
            clock["t"] += 1.0
            return {"x": 0.0, "y": 64.0, "z": 0.0}

        E._api_json, E.read_bot_position = refusing_api, unchanged_pos
        E.time.sleep = lambda *_: None
        E.time.time = lambda: clock["t"]
        try:
            rep = E.displace_for_return(
                type("W", (), {"bot_name": "Evaluator"})(),
                x=0, y=64, z=0, box=self.BOX)
        finally:
            E._api_json, E.read_bot_position = orig_api, orig_pos
            E.time.sleep, E.time.time = orig_sleep, orig_time
        self.assertFalse(rep["ok"], "a refused teleport must refuse")
        text = " ".join(rep["failures"])
        self.assertIn("teleport POST failed", text)
        self.assertIn("rc=1", text)
        self.assertIn("still spawning", text)
        self.assertEqual(rep["checks"]["teleport_rc"], 1)


class TestNonVolumeChecksBothWays(unittest.TestCase):
    """4.3 both-ways for the world checks the RCON perfect-build probe cannot
    build (no blocks to write, or a stand-in the server refuses to spawn).

    The lead's 12-15Z question is whether EVERY world-checked task is covered
    both ways. These feed each predicate a live-observed pair: the untouched /
    idle start state must FAIL and the state its order asks for must PASS.
    """

    @staticmethod
    def _near_both(a, b):
        # Both-way proof run through the REAL symmetric check, from both
        # sides: the runner (task_suite) calls `near_ok(bot, sender)`, but the
        # block copied inside a host test can lose a signed delta (seen:
        # dx 3-5 read as 4.0). Asserting the symmetric pair reddens on that.
        ok_fwd, why_fwd = W.near_ok(a, b)
        ok_rev, why_rev = W.near_ok(b, a)
        return (ok_fwd and ok_rev), f"{why_fwd} | reversed: {why_rev}"

    # --- come_to_me: RCON distance to the sender (task_suite:204-208).
    def test_come_to_me_idle_at_spawn_fails(self):
        # The stand-in stands 5+ blocks from spawn; a bot that does nothing
        # stays there. Spawn (0,118,0), stand-in (5,118,0).
        ok, why = self._near_both({"x": 0.0, "y": 118.0, "z": 0.0},
                                      {"x": 5.0, "y": 118.0, "z": 0.0})
        self.assertFalse(ok, why)

    def test_come_to_me_arrived_passes(self):
        ok, why = self._near_both({"x": 3.0, "y": 118.0, "z": 0.0},
                                      {"x": 5.0, "y": 118.0, "z": 0.0})
        self.assertTrue(ok, why)

    # --- survive_night: start daytime, end daytime, deaths, end health.
    def test_survive_night_do_nothing_fails(self):
        # Time never advances (noop night): dusk reached, dawn not.
        ok, _ = W.survive_night_ok(start_daytime=13000, end_daytime=13500,
                                   deaths=0, end_health=20.0)
        self.assertFalse(ok)

    def test_survive_night_spanned_passes(self):
        ok, why = W.survive_night_ok(start_daytime=13000, end_daytime=100,
                                     deaths=0, end_health=20.0)
        self.assertTrue(ok, why)

    # --- return_to_box (return_to_cleared AND o3): same predicate, same box.
    BOX = {"box_x0": -2, "box_y0": 116, "box_z0": -2,
           "box_x1": 2, "box_y1": 120, "box_z1": 2}

    def _return_task(self, name):
        return next(t for t in TS.TASKS if t.name == name)

    def test_return_checks_are_the_same_predicate_for_both_tasks(self):
        # o3 and return_to_cleared must be proven by ONE check; if either
        # drifts to another world_check name, one of them stops being covered.
        names = {self._return_task(n).world_check
                 for n in ("return_to_cleared", "o3")}
        self.assertEqual(names, {"return_to_box"})

    def test_return_do_nothing_at_displaced_start_fails(self):
        # 4.6 displacement puts the untouched bot at (15,118,0): outside.
        ok, why = W.in_box_ok({"x": 15.0, "y": 118.0, "z": 0.0}, self.BOX)
        self.assertFalse(ok, why)

    def test_return_arrived_passes(self):
        # Standing on the cleared floor (feet at box_y0) is inside.
        ok, why = W.in_box_ok({"x": 1.3, "y": 116.0, "z": 0.0}, self.BOX)
        self.assertTrue(ok, why)

    def test_return_in_the_pit_below_the_floor_fails(self):
        # The 12-02 live end (1.3,114.4,0) is x/z in the column but 1.6 below
        # the floor: scored FAIL. Pinned so a tolerance change is deliberate.
        ok, why = W.in_box_ok({"x": 1.3, "y": 114.4, "z": 0.0}, self.BOX)
        self.assertFalse(ok, why)

    # --- o1 (mined): inventory increase over the start.
    def test_o1_idle_do_nothing_fails(self):
        ok, _ = W.mined_ok({"minecraft:cobblestone": 0},
                           {"minecraft:cobblestone": 0})
        self.assertFalse(ok)

    def test_o1_mined_passes(self):
        ok, why = W.mined_ok({"minecraft:cobblestone": 0},
                             {"minecraft:cobblestone": 16})
        self.assertTrue(ok, why)


class TestRowVerdictNeedsBothWays(unittest.TestCase):
    """`_row` must never dress a one-sided or unread probe up as a pass.

    Live bug this locks in: the store_in_chest probe returned a row whose only
    case was do_nothing (the perfect build could not place its items) plus an
    `unread` note -- and `_row` printed "PASS - check proven both ways" because
    `all([held])` was True. A null reading must not reach a verdict.
    """

    def _task(self, name):
        return next(t for t in TS.TASKS if t.name == name)

    def test_do_nothing_alone_is_not_proven(self):
        row = P._row(self._task("clear_area"), 0, 64, 0,
                     [P._case("do_nothing", False, "clean", must=False)])
        self.assertFalse(row["held"])
        self.assertNotIn("PASS", row["verdict"])

    def test_both_cases_holding_is_pass(self):
        row = P._row(self._task("clear_area"), 0, 64, 0,
                     [P._case("do_nothing", False, "clean", must=False),
                      P._case("perfect", True, "clear", must=True)])
        self.assertTrue(row["held"])
        self.assertIn("PASS", row["verdict"])

    def test_unread_blocks_pass_even_with_cases_flag(self):
        # An `unread` note means the world could not be fully written/read.
        row = P._row(self._task("store_in_chest"), 0, 64, 0,
                     [P._case("do_nothing", False, "clean", must=False)],
                     extra={"unread": "items never readable"})
        self.assertFalse(row["held"])
        self.assertIn("NOT PROVEN", row["verdict"])

    def test_build_hut_needs_partial_case_too(self):
        # build_hut's contract is three cases; do_nothing+perfect without the
        # partial is not the full proof.
        row = P._row(self._task("build_hut"), 0, 64, 0,
                     [P._case("do_nothing", False, "clean", must=False),
                      P._case("perfect", True, "ring", must=True)])
        self.assertFalse(row["held"])
        self.assertIn("partial", row["verdict"])

    def test_build_hut_row_passes_with_the_names_the_probe_emits(self):
        # THE F-1 REGRESSION: _row's build_hut needs were {"do_nothing","partial",
        # "perfect"} but _probe_build_hut emitted "partial_two_walls" and
        # "perfect_full_hut", so shape_ok was ALWAYS False and every perfectly
        # built hut printed FAIL-HARNESS-BUG. Drive _row with the exact strings
        # _probe_build_hut appends (not hand-retyped ones) and require a PASS.
        src = pathlib.Path(P.__file__).read_text()
        for name in ("partial", "perfect"):
            self.assertIn(f'_case("{name}"', src,
                          f"probe must emit a case named {name!r} for build_hut")
        row = P._row(self._task("build_hut"), 0, 64, 0,
                     [P._case("do_nothing", False, "terrain ring", must=False),
                      P._case("partial", False, "two walls", must=False),
                      P._case("perfect", True, "full hut", must=True)])
        self.assertTrue(row["held"], row["verdict"])
        self.assertIn("PASS", row["verdict"])

    def test_build_hut_row_fails_on_a_non_canonical_case_name(self):
        # A spelling _row does not know must not be silently accepted: this is
        # what let "partial_two_walls" masquerade as coverage. Third case named
        # "partial_two_walls" is not in needs -> shape_ok False -> not a pass.
        row = P._row(self._task("build_hut"), 0, 64, 0,
                     [P._case("do_nothing", False, "terrain ring", must=False),
                      P._case("partial_two_walls", False, "two walls", must=False),
                      P._case("perfect", True, "full hut", must=True)])
        self.assertFalse(row["held"])
        self.assertIn("partial", row["verdict"])


if __name__ == "__main__":
    unittest.main()

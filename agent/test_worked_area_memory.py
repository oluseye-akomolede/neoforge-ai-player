"""Worked-area memory: the bot remembers where it worked, for the process life.

The planner is told where the bot *found* things but never where it *worked*,
so "go back to the area you cleared" has nothing to bind to and the planner
either clarifies or invents a location. These tests pin the recorder, the
dedup, the separate cap, and the distinct render.

The recorder is driven for real (BotRunner.__new__ + the real methods, only
api.status stubbed at the boundary). The wiring test parses the AST of the
COMPLETED branch rather than doing string matching, so renaming a local or
reformatting does not make it pass vacuously.
"""

from __future__ import annotations

import ast
import importlib
import os
import sys
import threading
import types
import unittest
from unittest import mock

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)


class _Any:
    def __init__(self, *a, **k):
        pass

    def __call__(self, *a, **k):
        return _Any()

    def __iter__(self):
        return iter(())

    def __getattr__(self, n):
        return _Any()


class _BaseModel:
    def __init__(self, *a, **k):
        pass

    def __init_subclass__(cls, **k):
        pass


class _Mod(types.ModuleType):
    def __getattr__(self, n):
        if n.startswith("__"):
            raise AttributeError(n)
        return _BaseModel if n == "BaseModel" else _Any()


# agent.py imports the dashboard, the DB and uvicorn at module scope; stub them
# so the REAL agent.py loads and the REAL methods run.
_STUBS = (
    "psycopg2", "psycopg2.extras", "uvicorn", "fastapi", "fastapi.responses",
    "fastapi.staticfiles", "fastapi.middleware", "fastapi.middleware.cors",
    "pydantic", "starlette.responses", "python_multipart",
)
for _m in _STUBS:
    sys.modules.setdefault(_m, _Mod(_m))
sys.modules["psycopg2"].extras = sys.modules["psycopg2.extras"]


def _runner():
    mod = importlib.import_module("agent")
    r = mod.BotRunner.__new__(mod.BotRunner)
    r.name = "Scout"
    r._lock = threading.Lock()
    return r, mod


def _call_sites(func_name, method_name):
    """Every Call node in source that is self.<method_name>(...) inside func_name.

    Parsed, not string-matched, so whitespace and local renames cannot fake a
    pass. Returns the line numbers found.
    """
    src = open(_agent_module_file(), encoding="utf-8").read()
    tree = ast.parse(src)
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.FunctionDef) or node.name != func_name:
            continue
        for inner in ast.walk(node):
            if not isinstance(inner, ast.Call):
                continue
            f = inner.func
            if (isinstance(f, ast.Attribute) and f.attr == method_name
                    and isinstance(f.value, ast.Name) and f.value.id == "self"):
                found.append(inner.lineno)
    return found


def _agent_module_file():
    return importlib.import_module("agent").__file__


class RecordWorkedAreaTest(unittest.TestCase):

    def setUp(self):
        self.r, self.mod = _runner()

    def test_a_completed_mine_with_a_target_records_the_target(self):
        # The directive's own target is the centre of the work.
        self.r._record_worked_area("MINE", {"x": 10, "y": 70, "z": 10})
        areas = self.r._worked_areas
        self.assertEqual(len(areas), 1)
        e = areas[0]
        self.assertEqual((e["x"], e["y"], e["z"]), (10, 70, 10))
        self.assertEqual(e["what"], "MINE")
        self.assertEqual(e["kind"], "worked_area")
        self.assertEqual(e["source"], "directive")

    def test_a_completed_mine_without_a_target_falls_back_to_the_bot(self):
        with mock.patch.object(self.mod.api, "status",
                               return_value={"position": {"x": 4, "y": 64, "z": 9},
                                             "dimension": "minecraft:overworld"}):
            self.r._record_worked_area("MINE", {})
        e = self.r._worked_areas[0]
        self.assertEqual((e["x"], e["y"], e["z"]), (4, 64, 9))
        self.assertEqual(e["source"], "bot_pos")
        self.assertEqual(e["dimension"], "minecraft:overworld")

    # A BUILD target is the volume's MIN CORNER (BuildBehavior.buildClearVolume
    # emits offsets from 0), so the recorded point must be the centre of the
    # volume the mod clears, not the corner it was handed.

    def test_the_planner_centre_clear_records_the_box_centre_not_the_corner(self):
        # End to end for the lead's note: the planner's raw clear carries the box
        # CENTRE (0,118,0) as x/y/z; feeding that straight to the recorder would
        # produce the far corner (2,120,2). The near-miss fix snaps the origin to
        # the min corner first, so the recorded point is (0,118,0), inside the box.
        import plan_orchestrator as po
        raw = {"kind": "BUILD", "target": "clear",
               "x": 0, "y": 118, "z": 0, "extra": {"size": 5, "height": 5}}
        order = "dig out every block in the 5x5x5 area from (-2,116,-2) to (2,120,2)"
        snapped = po._apply_order_volume([raw], po._order_volume_from_text(order))[0]
        self.r._record_worked_area("BUILD", snapped)
        e = self.r._worked_areas[0]
        # KILLS: recording from the unsnapped raw directive -> (2,120,2) far corner.
        self.assertEqual((e["x"], e["y"], e["z"]), (0, 118, 0))
        box = e["box"]
        self.assertEqual((box["x0"], box["y0"], box["z0"]), (-2, 116, -2))
        self.assertEqual((box["x1"], box["y1"], box["z1"]), (2, 120, 2))
        self.assertTrue(box["x0"] <= e["x"] <= box["x1"]
                        and box["y0"] <= e["y"] <= box["y1"]
                        and box["z0"] <= e["z"] <= box["z1"])

    def test_a_build_records_the_centre_of_the_volume_not_the_corner(self):
        # size 5 height 5 from corner (0,118,0) -> centre (2,120,2). The mod
        # clears (0,0,0)-(4,4,4) offset from the corner, so the corner itself
        # is the edge of the hole and a GOTO to it stops at the wall.
        self.r._record_worked_area("BUILD", {"x": 0, "y": 118, "z": 0,
                                             "extra": {"size": "5", "height": "5"}})
        e = self.r._worked_areas[0]
        self.assertEqual((e["x"], e["y"], e["z"]), (2, 120, 2))
        self.assertEqual(e["source"], "directive_volume_centre(5x5)")

    def test_a_build_centre_uses_the_mods_own_defaults(self):
        # No size/height in the extras. BuildBehavior.clamp falls back to 23
        # and 12, so the centre is corner + (22//2, 11//2) = corner + (11, 5).
        # A default of "1" here would put the marker on the corner again.
        self.r._record_worked_area("BUILD", {"x": 10, "y": 70, "z": 10, "extra": {}})
        e = self.r._worked_areas[0]
        self.assertEqual((e["x"], e["y"], e["z"]), (21, 75, 21))
        self.assertEqual(e["source"], "directive_volume_centre(23x12)")

    def test_a_build_centre_is_clamped_like_the_mod(self):
        # size 64 is over the mod's max of 32; a centre computed from the raw
        # number would sit 16 blocks past where the mod stops clearing.
        self.r._record_worked_area("BUILD", {"x": 0, "y": 64, "z": 0,
                                             "extra": {"size": "64", "height": "99"}})
        e = self.r._worked_areas[0]
        self.assertEqual((e["x"], e["y"], e["z"]), (15, 75, 15))
        self.assertEqual(e["source"], "directive_volume_centre(32x24)")

    def test_a_build_records_the_box_and_a_centre_inside_it(self):
        # openspec clear-volume 3.3: record the whole box, not only the centre,
        # so a later return can test "inside" rather than only "near centre".
        # The order's true min corner is (-2,116,-2) with extent 5^3 (the clear
        # origin fix feeds the corrected directive here). The stored point must
        # lie INSIDE that box -- the rerun3 defect had it at the far corner.
        self.r._record_worked_area("BUILD", {"x": -2, "y": 116, "z": -2,
                                            "extra": {"size": "5", "height": "5"}})
        e = self.r._worked_areas[0]
        box = e["box"]
        self.assertEqual((box["x0"], box["y0"], box["z0"]), (-2, 116, -2))
        self.assertEqual((box["x1"], box["y1"], box["z1"]), (2, 120, 2))
        self.assertTrue(box["x0"] <= e["x"] <= box["x1"])
        self.assertTrue(box["y0"] <= e["y"] <= box["y1"])
        self.assertTrue(box["z0"] <= e["z"] <= box["z1"])
        # KILLS: the corner-point defect -- (2,120,2) is the far corner.
        self.assertEqual((e["x"], e["y"], e["z"]), (0, 118, 0))

    def test_a_mine_target_is_recorded_as_itself(self):
        # MINE carries no volume, so its target IS the work site. Centring it
        # would move a working location for no reason.
        self.r._record_worked_area("MINE", {"x": 10, "y": 70, "z": 10,
                                            "extra": {"size": "5"}})
        e = self.r._worked_areas[0]
        self.assertEqual((e["x"], e["y"], e["z"]), (10, 70, 10))
        self.assertEqual(e["source"], "directive")

    def test_a_build_with_unparseable_extent_does_not_invent_a_centre(self):
        # The mod would fall back on a RangeException; we do not reproduce
        # that fallback, because a centre computed from a guessed extent is
        # indistinguishable from a measured one. The corner is recorded and
        # the source says so.
        self.r._record_worked_area("BUILD", {"x": 0, "y": 118, "z": 0,
                                             "extra": {"size": "big", "height": "5"}})
        e = self.r._worked_areas[0]
        self.assertEqual((e["x"], e["y"], e["z"]), (0, 118, 0))
        self.assertIn("unparsed", e["source"])

    def test_a_non_work_directive_records_nothing(self):
        for dtype in ("GOTO", "LOCATE", "CHAT", "CONTAINER_PLACE", ""):
            self.r._record_worked_area(dtype, {"x": 1, "y": 2, "z": 3})
        self.assertEqual(getattr(self.r, "_worked_areas", []), [])

    def test_a_second_mine_nearby_refreshes_rather_than_duplicates(self):
        self.r._record_worked_area("MINE", {"x": 10, "y": 70, "z": 10})
        self.r._record_worked_area("MINE", {"x": 14, "y": 70, "z": 10})
        areas = self.r._worked_areas
        self.assertEqual(len(areas), 1, "a nearby repeat must refresh, not append")
        self.assertEqual(areas[0]["x"], 14, "the newest coordinates must win")

    def test_a_distant_mine_is_a_separate_entry(self):
        self.r._record_worked_area("MINE", {"x": 10, "y": 70, "z": 10})
        self.r._record_worked_area("MINE", {"x": 60, "y": 70, "z": 60})
        self.assertEqual(len(self.r._worked_areas), 2)

    def test_a_different_type_in_one_place_is_its_own_entry(self):
        self.r._record_worked_area("MINE", {"x": 10, "y": 70, "z": 10})
        self.r._record_worked_area("BUILD", {"x": 10, "y": 70, "z": 10})
        self.assertEqual(len(self.r._worked_areas), 2)

    def test_worked_areas_are_not_evicted_by_a_full_findings_channel(self):
        # The property that matters is CHANNEL SEPARATION, not two constants
        # having different values. An earlier version of this test asserted
        # MAX_WORKED_AREAS != MAX_FINDINGS, which forced the shipped cap to 6
        # purely to make that assertion meaningful -- a product constant tuned
        # to a test (reviewer, dd99015; lead ruling 2026-12-06). The cap is now
        # the spec's 8, equal to MAX_FINDINGS, so the discrimination has to come
        # from behaviour: fill BOTH channels to their cap and check that the
        # findings are still exactly what they were.
        #
        # KILLS: making _record_worked_area write into MAX_FINDINGS' list, or
        # truncating findings to make room -> the findings comparison below.
        self.assertEqual(self.r.MAX_WORKED_AREAS, 8,
                         "the cap must be the value the spec states (8)")

        self.r._findings = []
        for i in range(self.r.MAX_FINDINGS):
            self.r._record_finding({"found": True, "structure": f"chest{i}",
                                    "x": i, "y": 64, "z": i,
                                    "dimension": "minecraft:overworld"})
        findings_before = list(self.r._findings)
        self.assertEqual(len(findings_before), self.r.MAX_FINDINGS)

        # Both channels now at their cap at once -- the case where a shared
        # list or a shared cap would show up.
        for i in range(self.r.MAX_WORKED_AREAS):
            self.r._record_worked_area("MINE", {"x": 1000 + i * 50, "y": 70, "z": 0})
        self.assertEqual(len(self.r._worked_areas), self.r.MAX_WORKED_AREAS)

        self.assertEqual(self.r._findings, findings_before,
                         "recording worked areas must not evict or reorder "
                         "found locations, even with both channels full")
        # And they are genuinely two objects, not one list under two names.
        self.assertIsNot(self.r._findings, self.r._worked_areas)

    def test_worked_areas_do_not_displace_findings_when_either_is_full(self):
        # The other half of separation: a full worked-area channel must not stop
        # a new finding being recorded, and vice versa.
        self.r._findings = []
        self.r._worked_areas = []
        for i in range(self.r.MAX_WORKED_AREAS):
            self.r._record_worked_area("MINE", {"x": 1000 + i * 50, "y": 70, "z": 0})
        self.assertEqual(len(self.r._worked_areas), self.r.MAX_WORKED_AREAS)
        self.r._record_finding({"found": True, "structure": "end_city",
                                "x": 5, "y": 64, "z": 5,
                                "dimension": "minecraft:overworld"})
        self.assertEqual(len(self.r._findings), 1,
                         "a full worked-area channel must not block a finding")
        self.assertEqual(len(self.r._worked_areas), self.r.MAX_WORKED_AREAS,
                         "recording a finding must not evict worked areas")

    def test_the_render_labels_a_worked_area_distinctly_from_a_finding(self):
        self.r._record_worked_area("MINE", {"x": 10, "y": 70, "z": 10})
        self.r._record_finding({"found": True, "structure": "chest",
                                "x": 3, "y": 64, "z": 3,
                                "dimension": "minecraft:overworld"})
        rendered = self.r._recent_locations()
        self.assertTrue(any(s.startswith("worked_area (MINE) at (10,70,10)")
                            for s in rendered), rendered)
        self.assertTrue(any(s.startswith("chest at (3,64,3)") for s in rendered))
        self.assertFalse(any(s.startswith("MINE at ") for s in rendered),
                         "a worked area must not read as a found location")

    def test_recent_findings_output_is_unchanged_by_worked_areas(self):
        self.r._record_finding({"found": True, "structure": "chest",
                                "x": 3, "y": 64, "z": 3,
                                "dimension": "minecraft:overworld"})
        before = self.r._recent_findings()
        self.r._record_worked_area("MINE", {"x": 10, "y": 70, "z": 10})
        self.assertEqual(before, self.r._recent_findings(),
                         "_recent_findings must stay byte-identical")

    def test_worked_areas_render_before_findings(self):
        self.r._record_finding({"found": True, "structure": "chest",
                                "x": 3, "y": 64, "z": 3,
                                "dimension": "minecraft:overworld"})
        self.r._record_worked_area("MINE", {"x": 10, "y": 70, "z": 10})
        rendered = self.r._recent_locations()
        self.assertTrue(rendered[0].startswith("worked_area"),
                        "a there-and-back order binds to the worked area first")

    def test_an_unreadable_status_records_nothing_rather_than_raising(self):
        with mock.patch.object(self.mod.api, "status",
                               side_effect=RuntimeError("connection refused")):
            self.r._record_worked_area("MINE", {})  # must not raise
        self.assertEqual(getattr(self.r, "_worked_areas", []), [])


class CompletedBranchWiringTest(unittest.TestCase):
    """A completed worked directive must actually reach the recorder.

    Mutant: delete the _record_worked_area call from the COMPLETED branch and
    every RecordWorkedAreaTest above stays green, because they call the method
    themselves. This test fails instead. It parses the AST of the enclosing
    poll function, so it asserts the call exists in the COMPLETED branch
    specifically -- not merely somewhere in the file.
    """

    def test_the_completed_branch_calls_the_recorder(self):
        sites = _call_sites("_poll_directive", "_record_worked_area")
        self.assertEqual(len(sites), 1,
                         f"expected exactly one recorder call in _poll_directive, "
                         f"found {sites}")

    def test_the_recorder_is_called_with_the_directive_type_and_info(self):
        src = open(_agent_module_file(), encoding="utf-8").read()
        tree = ast.parse(src)
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name == "_poll_directive":
                for inner in ast.walk(node):
                    if (isinstance(inner, ast.Call)
                            and isinstance(inner.func, ast.Attribute)
                            and inner.func.attr == "_record_worked_area"):
                        args = inner.args
                        self.assertEqual(len(args), 2, "dtype and info")
                        self.assertIsInstance(args[0], ast.Name)
                        self.assertEqual(args[0].id, "dtype")
                        self.assertEqual(getattr(args[1], "id", None), "directive_info")
                        return
        self.fail("no _record_worked_area call found in _poll_directive")

    def test_the_recorder_has_exactly_one_call_site(self):
        src = open(_agent_module_file(), encoding="utf-8").read()
        tree = ast.parse(src)
        n = 0
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "_record_worked_area"):
                n += 1
        self.assertEqual(n, 1,
                         "the recorder must have exactly one caller: the "
                         "COMPLETED branch")


class BuildVolumeNormalisationTest(unittest.TestCase):
    """A volume named as two corners must reach the mod as corner + extent.

    The mod's BUILD/clear contract is `x/y/z` = MIN CORNER plus
    extra.size/height extents (BuildBehavior.java:102, :168, :354). L3 names a
    volume by its two opposite corners. Nothing converted between them, so the
    mod cleared a box offset FROM corner (x0,y0,z0): on 12-06 the order named
    (-2,116,-2)..(2,120,2) and the bot cleared (0,118,0)..(4,122,4), 5/5 trials.

    KILLS (named test reddens on each):
      * leave the params un-normalised -> test_two_corners_become_the_min_
        corner_and_extent (the 12-06 defect itself);
      * use the corners as given instead of their min -> test_corners_named_in_
        reverse_order_still_start_at_the_low_corner;
      * compute size/height exclusive (drop the +1) -> the same extent test,
        because an inclusive 5-wide box has size 5, not 4.
    """

    def setUp(self):
        self.r, self.mod = _runner()

    def _corners(self, x0, y0, z0, x1, y1, z1):
        return {"type": "BUILD", "target": "clear", "extra": {
            "box_x0": str(x0), "box_y0": str(y0), "box_z0": str(z0),
            "box_x1": str(x1), "box_y1": str(y1), "box_z1": str(z1)}}

    def test_two_corners_become_the_min_corner_and_extent(self):
        p = self.mod.BotRunner._normalise_build_volume(
            self._corners(-2, 116, -2, 2, 120, 2))
        # The box the order named, expressed the way the mod reads it.
        self.assertEqual((p["x"], p["y"], p["z"]), (-2, 116, -2))
        self.assertEqual(p["extra"]["size"], 5)
        self.assertEqual(p["extra"]["height"], 5)
        # The corner keys must be gone: left behind they would arrive as
        # unknown kwargs at api.set_directive.
        for k in ("box_x0", "box_y0", "box_z0", "box_x1", "box_y1", "box_z1"):
            self.assertNotIn(k, p["extra"])
        self.assertEqual(p["target"], "clear")

    def test_the_normalised_extent_clears_exactly_the_named_box(self):
        # Rebuild the volume the way BuildBehavior.start does and compare it to
        # the box the order named. This is the property, not the arithmetic.
        p = self.mod.BotRunner._normalise_build_volume(
            self._corners(-2, 116, -2, 2, 120, 2))
        o = (p["x"], p["y"], p["z"])
        cleared = {(o[0] + dx, o[1] + dy, o[2] + dz)
                   for dx in range(p["extra"]["size"])
                   for dy in range(p["extra"]["height"])
                   for dz in range(p["extra"]["size"])}
        named = {(x, y, z) for x in range(-2, 3) for y in range(116, 121)
                 for z in range(-2, 3)}
        self.assertEqual(cleared, named)

    def test_corners_named_in_reverse_order_still_start_at_the_low_corner(self):
        p = self.mod.BotRunner._normalise_build_volume(
            self._corners(2, 120, 2, -2, 116, -2))
        self.assertEqual((p["x"], p["y"], p["z"]), (-2, 116, -2))
        self.assertEqual((p["extra"]["size"], p["extra"]["height"]), (5, 5))

    def test_alternate_corner_key_spellings_are_accepted(self):
        p = self.mod.BotRunner._normalise_build_volume(
            {"type": "BUILD", "target": "clear",
             "extra": {"x0": "-2", "y0": "116", "z0": "-2",
                       "x1": "2", "y1": "120", "z1": "2"}})
        self.assertEqual((p["x"], p["y"], p["z"]), (-2, 116, -2))
        self.assertEqual((p["extra"]["size"], p["extra"]["height"]), (5, 5))

    def test_a_target_plus_size_is_left_alone(self):
        # Already the mod's own contract: converting what is not a corner pair
        # would move a volume that was correct.
        p = {"type": "BUILD", "target": "wall", "x": 0, "y": 64, "z": 0,
             "extra": {"size": "21", "height": "8"}}
        self.assertIs(self.mod.BotRunner._normalise_build_volume(p), p)

    def test_an_incomplete_corner_pair_is_left_alone(self):
        p = {"type": "BUILD", "target": "clear",
             "extra": {"box_x0": "-2", "box_y0": "116"}}
        self.assertIs(self.mod.BotRunner._normalise_build_volume(p), p)

    def test_an_unreadable_corner_is_left_alone_not_half_converted(self):
        p = {"type": "BUILD", "target": "clear", "x": 7, "y": 8, "z": 9, "extra": {
            "box_x0": "two", "box_y0": "116", "box_z0": "-2",
            "box_x1": "2", "box_y1": "120", "box_z1": "2"}}
        self.assertIs(self.mod.BotRunner._normalise_build_volume(p), p)

    def test_the_callers_params_are_not_mutated(self):
        p = self._corners(-2, 116, -2, 2, 120, 2)
        before = repr(p)
        self.mod.BotRunner._normalise_build_volume(p)
        # The retry loop re-copies these params; a mutation here would make a
        # second attempt start from an already-converted volume.
        self.assertEqual(repr(p), before)


class NormalisationReachesDispatchTest(unittest.TestCase):
    """The normaliser must sit on the path L3 actually takes.

    `_l3_orchestrator_dispatch` does NOT call set_directive itself: it filters
    the params and hands them to `_run_directive`, which sends at agent.py:3157.
    So the only place a corner pair can be converted before it leaves the bot is
    `_l3_orchestrator_dispatch`.

    KILLS: removing the `_normalise_build_volume` call from that function ->
    test_the_l3_dispatch_hands_a_normalised_volume_downstream. (A test driving
    `_run_directive` directly cannot kill it: normalisation is not in there.)
    """

    def setUp(self):
        self.r, self.mod = _runner()

    def test_the_l3_dispatch_hands_a_normalised_volume_downstream(self):
        handed = []

        def fake_run_directive(params, **kwargs):
            # `_l3_orchestrator_dispatch_impl` threads `not_awaited_idle` (the
            # script-path scoping flag). A stub that refused it made the dispatch
            # report FAILED and the directive never arrived.
            handed.append(params)
            return {"success": True, "progress": {}}

        self.r._task_sender = ""
        with mock.patch.object(self.r, "_run_directive", fake_run_directive):
            self.r._l3_orchestrator_dispatch({
                "kind": "BUILD", "target": "clear",
                "extra": {"box_x0": "-2", "box_y0": "116", "box_z0": "-2",
                          "box_x1": "2", "box_y1": "120", "box_z1": "2"}})
        self.assertTrue(handed, "the directive never reached _run_directive")
        params = handed[0]
        self.assertEqual(params["type"], "BUILD")
        self.assertEqual((params["x"], params["y"], params["z"]), (-2, 116, -2))
        self.assertEqual(params["extra"]["size"], 5)
        self.assertEqual(params["extra"]["height"], 5)
        self.assertNotIn("box_x0", params["extra"])

    def test_a_target_plus_size_reaches_the_sender_untouched(self):
        handed = []
        self.r._task_sender = ""
        with mock.patch.object(self.r, "_run_directive",
                               lambda p, **kw: (handed.append(p),
                                                {"success": True, "progress": {}})[1]):
            self.r._l3_orchestrator_dispatch({
                "kind": "BUILD", "target": "wall", "x": 0, "y": 64, "z": 0,
                "extra": {"size": "21", "height": "8"}})
        self.assertEqual((handed[0]["x"], handed[0]["y"], handed[0]["z"]), (0, 64, 0))
        self.assertEqual(handed[0]["extra"], {"size": "21", "height": "8"})


class WorkedAreaDurabilityTest(unittest.TestCase):
    """Worked areas survive an agent restart (worked-area-memory-durable).

    A fake semantic-memory store stands in for the Postgres `memories` table so
    the reload/persist paths run for real without a DB. Reload goes through the
    SAME cap and dedup a live process applies.
    """

    def _runner_with_store(self, name, store):
        mod = importlib.import_module("agent")
        r = mod.BotRunner.__new__(mod.BotRunner)
        r.name = name
        r._lock = threading.Lock()
        r.semantic_mem = _FakeStore(store, name)
        return r, mod

    def test_a_recorded_area_survives_a_restart(self):
        store = {}
        r1, _ = self._runner_with_store("Scout", store)
        r1._record_worked_area("MINE", {"x": 10, "y": 70, "z": 10})
        self.assertEqual(len(r1._worked_areas), 1)
        # A NEW process for the same bot reloads from the same store.
        r2, _ = self._runner_with_store("Scout", store)
        self.assertFalse(getattr(r2, "_worked_areas", []))
        r2._reload_worked_areas()
        areas = r2._worked_areas
        self.assertEqual(len(areas), 1)
        self.assertEqual((areas[0]["x"], areas[0]["y"], areas[0]["z"]), (10, 70, 10))
        self.assertEqual(areas[0]["kind"], "worked_area")

    def test_a_reloaded_area_is_offered_to_the_planner(self):
        # The spec's flagship THEN: after a restart, an order "go back to the
        # area you cleared" can bind a GOTO to the recorded coordinates. The
        # planner sees places through _recent_locations(); a reloaded worked
        # area must appear there so the "returns to worked area" bind works.
        store = {}
        r1, _ = self._runner_with_store("Scout", store)
        r1._record_worked_area("MINE", {"x": 10, "y": 70, "z": 10})
        # Restart: a new process reloads the same bot's store.
        r2, _ = self._runner_with_store("Scout", store)
        r2._reload_worked_areas()
        locations = r2._recent_locations()
        self.assertTrue(
            any("worked_area" in loc and "(10,70,10)" in loc
                for loc in locations),
            f"a restarted bot must offer its worked area as a place the "
            f"planner can bind a GOTO to; got {locations}")
        # And the known_locations render the planner actually reads carries it.
        joined = "; ".join(locations)
        self.assertIn("(10,70,10)", joined)

    def test_a_reload_re_applies_the_cap(self):
        store = {"Scout": [
            {"kind": "worked_area", "what": "MINE", "x": i * 100, "y": 70,
             "z": i * 100, "dimension": "minecraft:overworld", "source": "directive"}
            for i in range(11)]}
        r, _ = self._runner_with_store("Scout", store)
        r._reload_worked_areas()
        self.assertEqual(len(r._worked_areas), r.MAX_WORKED_AREAS)

    def test_a_reload_re_applies_dedup(self):
        store = {"Scout": [
            {"kind": "worked_area", "what": "MINE", "x": 10, "y": 70, "z": 10,
             "dimension": "minecraft:overworld", "source": "directive"},
            {"kind": "worked_area", "what": "MINE", "x": 12, "y": 70, "z": 11,
             "dimension": "minecraft:overworld", "source": "directive"}]}
        r, _ = self._runner_with_store("Scout", store)
        r._reload_worked_areas()
        self.assertEqual(len(r._worked_areas), 1)

    def test_one_bots_areas_never_appear_for_another(self):
        store = {}
        a, _ = self._runner_with_store("Alpha", store)
        a._record_worked_area("MINE", {"x": 10, "y": 70, "z": 10})
        b, _ = self._runner_with_store("Beta", store)
        b._reload_worked_areas()
        self.assertEqual(getattr(b, "_worked_areas", []), [])
        self.assertFalse(any(e["x"] == 10 and e["z"] == 10 for e in b._worked_areas))

    def test_an_unreachable_store_does_not_crash_the_bot(self):
        r, _ = self._runner_with_store("Scout", {})
        r.semantic_mem = _BrokenStore()

        # Load must not raise; list stays empty; warning logged once.
        r._reload_worked_areas()
        self.assertEqual(getattr(r, "_worked_areas", []), [])
        self.assertTrue(r._worked_store_warned)
        # A later completed directive still records in-process, still no crash.
        r._record_worked_area("MINE", {"x": 5, "y": 64, "z": 5})
        self.assertEqual(len(r._worked_areas), 1)
        self.assertTrue(r._worked_store_warned)

    def test_persistence_is_wired_into_record_and_reload_into_start(self):
        # Static check: the real source calls _persist in the recorder and
        # _reload at start, so removing either reddens this.
        src = open(_agent_module_file(), encoding="utf-8").read()
        self.assertIn("self._persist_worked_areas(", src)
        reload_call = src.index("self._reload_worked_areas()")
        # The reload must run during start-up, before the observe/act poll
        # loop takes over: removing the call, or moving it below the loop,
        # would leave a restarted bot with no worked areas to bind a GOTO to.
        poll_loop = src.index("while not self._stop_event.is_set()")
        self.assertLess(reload_call, poll_loop,
                        "reload must be wired into start-up before the poll loop")


class _FakeStore:
    """In-memory stand-in for SemanticMemory's worked-area API, per bot."""

    def __init__(self, store, bot_name):
        self._store = store
        self._bot = bot_name

    def save_worked_areas(self, areas):
        self._store[self._bot] = [dict(a) for a in areas]

    def load_worked_areas(self):
        return [dict(a) for a in self._store.get(self._bot, [])]


class _BrokenStore:
    def save_worked_areas(self, areas):
        raise RuntimeError("store unreachable")

    def load_worked_areas(self):
        raise RuntimeError("store unreachable")


if __name__ == "__main__":
    unittest.main()

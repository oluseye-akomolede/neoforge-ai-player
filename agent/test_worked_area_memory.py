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

    def test_worked_areas_have_their_own_cap_and_never_evict_findings(self):
        # The two caps must be DIFFERENT VALUES, or this test cannot tell a
        # separate cap from a shared one -- a mutant reusing MAX_FINDINGS here
        # would truncate to the same number and survive. Asserted explicitly.
        self.assertNotEqual(self.r.MAX_WORKED_AREAS, self.r.MAX_FINDINGS,
                            "the caps must differ for the mutant to be visible")

        self.r._findings = []
        for i in range(self.r.MAX_FINDINGS):
            self.r._record_finding({"found": True, "structure": f"chest{i}",
                                    "x": i, "y": 64, "z": i,
                                    "dimension": "minecraft:overworld"})
        findings_before = list(self.r._findings)
        self.assertEqual(len(findings_before), self.r.MAX_FINDINGS)

        # Record MORE than either cap, so both caps are saturating.
        n = self.r.MAX_FINDINGS + 4
        self.assertGreater(n, self.r.MAX_WORKED_AREAS)
        for i in range(n):
            self.r._record_worked_area("MINE", {"x": 1000 + i * 50, "y": 70, "z": 0})

        self.assertEqual(self.r._findings, findings_before,
                         "recording a worked area must not touch findings")
        self.assertEqual(len(self.r._worked_areas), self.r.MAX_WORKED_AREAS,
                         "worked areas must keep MAX_WORKED_AREAS entries, "
                         "not MAX_FINDINGS")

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


if __name__ == "__main__":
    unittest.main()

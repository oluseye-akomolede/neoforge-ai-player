"""The planner's world state carries bot sight (not the sampled near_blocks).

Owner chose bot sight 12-31 16:36Z; openspec/changes/bot-sight,
l3-spec-driven-planning: the world-state summary carries a structured sight
line (per block kind around the bot out to 64 blocks: nearest position,
distance, rough count; up to 8 kinds; <= 600 bytes), built from
POST /api/sight and NOT from the sampled api.blocks scan.

The method is driven on a bare object holding only `name` and the class
constants: it must not need a live agent, or it cannot be tested without one.
"""

import importlib
import os
import sys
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


# agent.py imports psycopg2, fastapi and uvicorn at module scope; none is
# exercised here, but the import must succeed for the REAL method to run. A
# test that skips its way to OK is not evidence.
_STUBS = (
    "psycopg2", "psycopg2.extras", "uvicorn", "fastapi", "fastapi.responses",
    "fastapi.staticfiles", "fastapi.middleware", "fastapi.middleware.cors",
    "pydantic", "starlette.responses", "python_multipart",
)
for _m in _STUBS:
    sys.modules.setdefault(_m, _Mod(_m))
sys.modules["psycopg2"].extras = sys.modules["psycopg2.extras"]

agent_mod = importlib.import_module("agent")


class _Stub:
    """Just enough of an agent to call the summary."""

    name = "Evaluator"
    LOCAL_TERRAIN_RADIUS = agent_mod.BotRunner.LOCAL_TERRAIN_RADIUS
    SIGHT_RADIUS = agent_mod.BotRunner.SIGHT_RADIUS
    SIGHT_TOP = agent_mod.BotRunner.SIGHT_TOP
    SIGHT_LINE_MAX_BYTES = agent_mod.BotRunner.SIGHT_LINE_MAX_BYTES
    SIGHT_LINE_KINDS = agent_mod.BotRunner.SIGHT_LINE_KINDS
    _short_kind = staticmethod(agent_mod.BotRunner._short_kind)

    def __init__(self):
        self._summary = agent_mod.BotRunner._local_terrain_summary
        # _l3_orchestrator_world_state calls the helper by its real name, and an
        # instance attribute does not bind self, so bind it here.
        self._local_terrain_summary = lambda: self._summary(self)


def _sight_answer(kinds, partial=False):
    return {"kinds": kinds, "partial": partial, "radius_clamped": False,
            "ring": {"unloaded": 0}, "ms": 5}


def _summary(sight_result, status=None):
    stub = _Stub()
    with mock.patch.object(agent_mod, "api") as fake_api:
        fake_api.status.return_value = status or {
            "position": {"x": 10, "y": 64, "z": -5}, "dimension": "minecraft:overworld"}
        if isinstance(sight_result, Exception):
            fake_api.sight.side_effect = sight_result
        else:
            fake_api.sight.return_value = sight_result
        out = stub._summary(stub)
    return out, fake_api


class LocalTerrainSummaryTest(unittest.TestCase):
    def test_a_sight_answer_reports_kinds_nearest_and_count(self):
        """KILLS: the sampled near_blocks line. Every kind carries its nearest
        position, distance and rough count."""
        out, fake = _summary(_sight_answer([
            {"kind": "minecraft:stone", "nearest": {"x": 11, "y": 64, "z": -5,
                                                    "dist": 1.0}, "count": 120},
            {"kind": "minecraft:dirt", "nearest": {"x": 10, "y": 62, "z": -5,
                                                   "dist": 2.0}, "count": 35},
        ]))
        self.assertIn("stone x120 @ (11, 64, -5) d=1m", out)
        self.assertIn("dirt x35 @ (10, 62, -5) d=2m", out)
        self.assertNotIn("minecraft:", out, "kind rows are namespaced for the prompt")
        # It is the sight call, with the bot's own position as origin.
        args, kwargs = fake.sight.call_args
        self.assertEqual(args[0], {"x": 10, "y": 64, "z": -5})
        self.assertEqual(kwargs["radius"], 64)
        self.assertEqual(kwargs["top"], 8)
        # And never the sampled blocks scan.
        fake.blocks.assert_not_called()

    def test_the_line_is_capped_at_eight_kinds_and_600_bytes(self):
        kinds = [{"kind": f"minecraft:kind{i}", "nearest": {"x": 100 + i, "y": 64,
                                                           "z": -5, "dist": i},
                  "count": i} for i in range(20)]
        out, _ = _summary(_sight_answer(kinds))
        self.assertLessEqual(len(out.encode("utf-8")), 600)
        self.assertLessEqual(out.count(" @ ("), 8, "more than 8 kinds shown")
        self.assertIn("kind0", out)

    def test_a_partial_answer_is_marked_partial(self):
        out, _ = _summary(_sight_answer(
            [{"kind": "minecraft:stone", "nearest": {"x": 1, "y": 2, "z": 3,
                                                     "dist": 4.0}, "count": 1}],
            partial=True))
        self.assertIn("partial", out)

    def test_a_failed_read_does_not_raise_and_says_unavailable(self):
        """KILLS: a summary that can cost the plan. A read failure must degrade
        to one line, because the plan is the product and the summary is not."""
        out, _ = _summary(RuntimeError("mod down"))
        self.assertIn("sight=unavailable", out)
        self.assertIn("RuntimeError", out)

    def test_a_timeout_read_does_not_raise(self):
        out, _ = _summary(TimeoutError("timed out"))
        self.assertIn("sight=unavailable", out)

    def test_an_unreadable_shape_is_not_an_empty_world(self):
        """KILLS: reporting a shape error as 'nothing around you'. An unreadable
        answer and an empty one are different facts."""
        out, _ = _summary({"unexpected": "object"})
        self.assertIn("sight=unavailable", out)
        self.assertNotIn("=none", out)

    def test_an_empty_kinds_list_says_none_not_unavailable(self):
        out, _ = _summary(_sight_answer([]))
        self.assertIn("sight=none", out)

    def test_the_read_is_not_keyed_on_the_order_text(self):
        """The summary must not consult the order, or its presence would depend
        on wording. The signature takes no task argument, so this pins that a
        future edit cannot smuggle one in."""
        import inspect
        params = list(inspect.signature(
            agent_mod.BotRunner._local_terrain_summary).parameters)
        self.assertEqual(params, ["self"])


class TerrainSummaryIsLoggedTest(unittest.TestCase):
    """The summary is recorded, so a trial can show it reached the planner.

    In r17o* the summary was present (prompt_eval_count 4309 vs r8o1's 4074) but
    no line named it. These pin the line, and pin that it is a RECORD: it must
    not change what the planner gets, and a failure to log must not cost a plan.
    """

    def _world_state(self, sight_result):
        stub = _Stub()
        with mock.patch.object(agent_mod, "api") as fake_api:
            fake_api.status.return_value = {
                "position": {"x": 0, "y": 118, "z": 0}, "dimension": "overworld",
                "health": 20}
            fake_api.effective_inventory.return_value = {"inventory": []}
            fake_api.inventory.return_value = {"inventory": []}
            fake_api.vault.return_value = {"vault": []}
            if isinstance(sight_result, Exception):
                fake_api.sight.side_effect = sight_result
            else:
                fake_api.sight.return_value = sight_result
            for attr in ("_recent_locations", "_squad_context"):
                setattr(stub, attr, lambda: "")
            # agent.py logs with print (it has no module logger): the pod log is
            # stdout, so this is the same surface a trial reads.
            import io
            from contextlib import redirect_stdout
            buf = io.StringIO()
            with redirect_stdout(buf):
                out = agent_mod.BotRunner._l3_orchestrator_world_state(stub)
        return out, buf.getvalue()

    def test_a_plan_call_logs_the_sight_summary(self):
        """KILLS: the summary reaching the planner but leaving no record."""
        out, logged = self._world_state(_sight_answer([
            {"kind": "minecraft:stone", "nearest": {"x": 0, "y": 119, "z": 0,
                                                    "dist": 1.0}, "count": 30}]))
        lines = [ln for ln in logged.splitlines() if "plan terrain summary" in ln]
        self.assertEqual(len(lines), 1, "expected exactly one terrain summary line")
        self.assertIn("sight(", lines[0], "the line does not carry the sight summary")
        self.assertIn("stone", lines[0], "the line does not report what was seen")
        self.assertIn("stone x30 @ (0, 119, 0) d=1m", out,
                      "the plan prompt still has no sight")

    def test_the_line_does_not_change_what_the_planner_gets(self):
        """KILLS: logging that mutates or truncates the summary it records."""
        out, logged = self._world_state(_sight_answer([
            {"kind": "minecraft:stone", "nearest": {"x": 0, "y": 119, "z": 0,
                                                    "dist": 1.0}, "count": 30}]))
        line = [ln for ln in logged.splitlines() if "plan terrain summary" in ln][0]
        self.assertIn("sight(" + out.split("sight(", 1)[1].rstrip(), line,
                      "the logged text is not the text the planner received")

    def test_an_unavailable_read_is_logged_as_unavailable(self):
        """KILLS: a failed read logging nothing, so absence reads as 'not run'."""
        out, logged = self._world_state(RuntimeError("api down"))
        lines = [ln for ln in logged.splitlines() if "plan terrain summary" in ln]
        self.assertEqual(len(lines), 1)
        self.assertIn("unavailable", lines[0])
        self.assertIn("sight=unavailable", out, "the plan still needs its note")

    def test_a_failure_to_log_does_not_fail_the_plan(self):
        """KILLS: a print raising and taking the world state (and plan) with it."""
        stub = _Stub()
        with mock.patch.object(agent_mod, "api") as fake_api:
            fake_api.status.return_value = {
                "position": {"x": 0, "y": 118, "z": 0}, "dimension": "overworld",
                "health": 20}
            fake_api.effective_inventory.return_value = {"inventory": []}
            fake_api.inventory.return_value = {"inventory": []}
            fake_api.vault.return_value = {"vault": []}
            fake_api.sight.return_value = _sight_answer([
                {"kind": "minecraft:stone", "nearest": {"x": 0, "y": 119, "z": 0,
                                                        "dist": 1.0}, "count": 30}])
            for attr in ("_recent_locations", "_squad_context"):
                setattr(stub, attr, lambda: "")
            with mock.patch("builtins.print", side_effect=RuntimeError("log")):
                out = agent_mod.BotRunner._l3_orchestrator_world_state(stub)
        self.assertIn("sight(", out, "a logging failure lost the sight summary")


if __name__ == "__main__":
    unittest.main()

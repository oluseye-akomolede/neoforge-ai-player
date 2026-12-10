"""The planner's world state carries a local terrain summary.

r8o1 planned from `pos`, holdings and inventory alone and declined asking "how
big is the island" (/tmp/eval-trial-logs/r8o1-o1/agent.log:66). The rule tells
the model to read a place it cannot delineate as a bounded area around its own
position, but the input gave it no area to refer to. These tests pin the
referent, and just as importantly pin that the referent can never cost a plan.

The method is driven on a bare object holding only `name` and the class
constant: it must not need a live agent, or it cannot be tested without one.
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

    def __init__(self):
        self._summary = agent_mod.BotRunner._local_terrain_summary
        # _l3_orchestrator_world_state calls the helper by its real name, and an
        # instance attribute does not bind self, so bind it here.
        self._local_terrain_summary = lambda: self._summary(self)


def _summary(blocks_result):
    stub = _Stub()
    with mock.patch.object(agent_mod, "api") as fake_api:
        if isinstance(blocks_result, Exception):
            fake_api.blocks.side_effect = blocks_result
        else:
            fake_api.blocks.return_value = blocks_result
        out = stub._summary(stub)
    return out, fake_api


class LocalTerrainSummaryTest(unittest.TestCase):
    def test_a_radius_summary_reports_kinds_and_counts(self):
        """KILLS: a per-block dump. The prompt grows by a line, not a volume."""
        out, fake = _summary({"blocks": [
            {"block": "minecraft:stone", "position": {"x": 1, "y": 2, "z": 3}},
            {"block": "minecraft:stone", "position": {"x": 2, "y": 2, "z": 3}},
            {"block": "minecraft:dirt", "position": {"x": 3, "y": 2, "z": 3}},
        ]})
        self.assertIn("near_blocks", out)
        self.assertIn("minecraft:stonex2", out)
        self.assertIn("minecraft:dirtx1", out)
        # No individual position reaches the prompt.
        self.assertNotIn("position", out)
        self.assertNotIn("{'x'", out)
        # It is the fixed small radius, not a scan of the world.
        self.assertEqual(fake.blocks.call_args[0], ("Evaluator", 8))

    def test_a_bare_list_answer_is_accepted(self):
        out, _ = _summary([{"id": "minecraft:sand"}, {"id": "minecraft:sand"}])
        self.assertIn("minecraft:sandx2", out)

    def test_a_failed_read_does_not_raise_and_says_unavailable(self):
        """KILLS: a summary that can cost the plan. A read failure must degrade
        to one line, because the plan is the product and the summary is not."""
        out, _ = _summary(RuntimeError("mod down"))
        self.assertIn("near_blocks=unavailable", out)
        self.assertIn("RuntimeError", out)

    def test_a_timeout_read_does_not_raise(self):
        out, _ = _summary(TimeoutError("timed out"))
        self.assertIn("near_blocks=unavailable", out)

    def test_an_unreadable_shape_is_not_an_empty_world(self):
        """KILLS: reporting a shape error as 'no blocks around you'. An
        unreadable answer and an empty one are different facts."""
        out, _ = _summary({"blocks": {"unexpected": "object"}})
        self.assertIn("unavailable", out)
        self.assertNotIn("=none", out)

    def test_an_empty_list_says_none_not_unavailable(self):
        out, _ = _summary({"blocks": []})
        self.assertIn("near_blocks=none", out)

    def test_the_read_is_not_keyed_on_the_order_text(self):
        """The summary must not consult the order, or its presence would depend
        on wording. The signature takes no task argument, so this pins that a
        future edit cannot smuggle one in."""
        import inspect
        params = list(inspect.signature(
            agent_mod.BotRunner._local_terrain_summary).parameters)
        self.assertEqual(params, ["self"])

    def test_the_world_state_includes_the_summary(self):
        """KILLS: a summary that is defined but never reaches the planner."""
        stub = _Stub()
        with mock.patch.object(agent_mod, "api") as fake_api:
            fake_api.status.return_value = {
                "position": {"x": 0, "y": 118, "z": 0}, "dimension": "overworld",
                "health": 20}
            fake_api.effective_inventory.return_value = {"inventory": []}
            fake_api.inventory.return_value = {"inventory": []}
            fake_api.vault.return_value = {"vault": []}
            fake_api.blocks.return_value = {"blocks": [{"block": "minecraft:stone"}]}
            for attr in ("_recent_locations", "_squad_context"):
                setattr(stub, attr, lambda: "")
            out = agent_mod.BotRunner._l3_orchestrator_world_state(stub)
        self.assertIn("near_blocks", out, "the plan prompt still has no terrain")


if __name__ == "__main__":
    unittest.main()

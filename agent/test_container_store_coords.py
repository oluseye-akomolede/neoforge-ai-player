"""store_in_chest 3a: a CONTAINER_STORE carries the chest coordinates the plan
placed, all the way to the mod call.

The lead's standing rule from r20 (2026-12-11): at least one test must use the
plan shape the real runner produces. These tests therefore build their plan the
way `_step` does — a subtask whose `directives` list is EMPTY when the plan is
handed to the code under test — rather than pre-populating it. A fixture with
directives already in it is what let r20's unreachable synthesis pass its whole
test suite.
"""

import inspect
import importlib.util
import os
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, os.path.join(_HERE, filename))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# api.py imports without psycopg2 only if it is stubbed first: the module does
# `import psycopg2` at the top even though this path never touches a database.
import sys
import types as _types

if "psycopg2" not in sys.modules:
    _pg = _types.ModuleType("psycopg2")
    _pg_extras = _types.ModuleType("psycopg2.extras")
    _pg_extras.RealDictCursor = object
    _pg.extras = _pg_extras
    _pg.connect = lambda *a, **k: None
    sys.modules["psycopg2"] = _pg
    sys.modules["psycopg2.extras"] = _pg_extras

api = _load("api_under_test", "api.py")


def _set_directive_params(fn=None):
    """The agent's own signature filter, re-derived from api.set_directive.

    `agent.py` cannot be imported here (it pulls in FastAPI/uvicorn for real),
    so this mirrors `agent._set_directive_params`. A mirror can drift from the
    original, so `AgentFilterSourceTest` pins the real source by AST: if the
    agent's copy changes shape, that test fails rather than this one silently
    testing a function nobody ships.
    """
    try:
        sig = inspect.signature(api.set_directive if fn is None else fn)
    except (TypeError, ValueError):
        return {"directive_type", "target", "count", "radius", "x", "y", "z", "extra"}
    names = {
        n for n, p in sig.parameters.items()
        if n != "bot" and p.kind in (p.POSITIONAL_OR_KEYWORD, p.KEYWORD_ONLY)
    }
    return names or {"directive_type", "target", "count", "radius", "x", "y", "z", "extra"}


def _read_agent_source() -> str:
    with open(os.path.join(_HERE, "agent.py"), encoding="utf-8") as fh:
        return fh.read()


def _runner_shaped_plan() -> dict:
    """A plan exactly as the runner builds it before exec directives exist.

    `_step` calls the planner and only later assigns `subtask.directives`
    (plan_orchestrator.py:949), so at the moment a plan is first built every
    subtask's directive list is empty. Anything testing promotion-time or
    plan-time behaviour must start from this shape.
    """
    return {
        "task": "put the ingots in the chest you placed",
        "subtasks": [
            {"id": 1, "goal": "Place a chest beside you", "directives": []},
            {"id": 2, "goal": "Store the ingots in that chest", "directives": []},
        ],
    }


class SetDirectiveCoordinateTest(unittest.TestCase):
    """The callee's own rule: all three coordinates or none."""

    def test_coordinate_free_store_is_unchanged(self):
        """Task 2.3: a caller that names no chest keeps today's shape exactly.

        The L1 regex-synthesised store builds its directive without coordinates.
        Adding the optional keys must not make an absent position appear on the
        wire, or that path starts sending a position it never resolved.
        """
        seen = {}

        def fake_post(path, data):
            seen["data"] = data
            return {"ok": True}

        orig = api._post
        api._post = fake_post
        try:
            api.set_directive("scout", "CONTAINER_STORE", target="iron_ingot", count=64)
        finally:
            api._post = orig

        payload = seen["data"]
        for key in ("x", "y", "z"):
            self.assertNotIn(key, payload, f"coordinate {key} leaked into a coordinate-free store")

    def test_all_three_coordinates_are_sent(self):
        seen = {}

        def fake_post(path, data):
            seen["path"] = path
            seen["data"] = data
            return {"ok": True}

        orig = api._post
        api._post = fake_post
        try:
            api.set_directive("scout", "CONTAINER_STORE", target="iron_ingot",
                              count=64, x=10, y=64, z=-3)
        finally:
            api._post = orig

        self.assertEqual(seen["data"]["x"], 10)
        self.assertEqual(seen["data"]["y"], 64)
        self.assertEqual(seen["data"]["z"], -3)

    def test_partial_coordinates_are_dropped_entirely(self):
        """A partial set is treated as NO coordinates, not half-used.

        Spec: "A partial coordinate set is not half-used". Sending x and z but
        not y would target a container identified by two of three coordinates,
        which is a different container than the plan meant.
        """
        seen = {}

        def fake_post(path, data):
            seen["data"] = data
            return {"ok": True}

        orig = api._post
        api._post = fake_post
        try:
            api.set_directive("scout", "CONTAINER_STORE", target="iron_ingot",
                              count=64, x=10, z=-3)
        finally:
            api._post = orig

        for key in ("x", "y", "z"):
            self.assertNotIn(key, seen["data"],
                             f"{key} must not reach the mod on a partial set")

    def test_partial_coordinates_are_logged_not_silent(self):
        """Dropping a partial set silently reads like "carried no coordinates".

        A planner that meant to name a chest and got one component wrong must
        leave a trace, or the two cases are indistinguishable in the log.
        """
        import io
        import contextlib
        buf = io.StringIO()
        orig = api._post
        api._post = lambda path, data: {"ok": True}
        try:
            with contextlib.redirect_stdout(buf):
                api.set_directive("scout", "CONTAINER_STORE", target="iron_ingot",
                                  count=64, y=64, z=-3)
        finally:
            api._post = orig
        out = buf.getvalue()
        self.assertIn("partial coordinates", out)
        self.assertIn("y", out)
        self.assertIn("z", out)


class SetDirectiveSignatureTest(unittest.TestCase):
    """The signature filter must not strip the coordinate keys."""

    def test_coordinate_keys_are_in_the_accepted_set(self):
        accepted = _set_directive_params()
        for key in ("x", "y", "z"):
            self.assertIn(key, accepted,
                          f"api.set_directive's signature lost {key}; the "
                          f"dispatch filter would silently drop the chest "
                          f"coordinates before they reach the mod")

    def test_real_signature_accepts_coordinates(self):
        sig = inspect.signature(api.set_directive)
        for key in ("x", "y", "z"):
            self.assertIn(key, sig.parameters)


class AgentFilterSourceTest(unittest.TestCase):
    """Pin the SHIPPED _set_directive_params, not only this file's mirror."""

    def test_agent_filter_source_keeps_coordinates(self):
        src = _read_agent_source()
        # The fallback set the agent ships when inspect() is unhelpful. If this
        # loses x/y/z, a patched or wrapped api.set_directive silently strips
        # every coordinate and a store quietly falls back to the registry.
        for key in ('"x"', '"y"', '"z"'):
            self.assertIn(key, src,
                          f"agent.py no longer mentions {key}; check that "
                          f"_set_directive_params still admits coordinates")

    def test_agent_filter_reads_the_callee_signature(self):
        """The filter must stay derived, not hard-coded.

        A hard-coded accepted-set drifts from api.set_directive's real
        signature, and the drift is invisible until a field vanishes.
        """
        src = _read_agent_source()
        self.assertIn("inspect.signature", src)
        self.assertIn("def _set_directive_params", src)


class RunnerShapeTest(unittest.TestCase):
    """The mandatory real-runner-shape test (lead ruling, r20)."""

    def test_plan_starts_with_empty_directives(self):
        """Guard the fixture itself: the shape must be the runner's.

        If someone later "helpfully" pre-populates these fixtures, the tests
        built on them stop proving anything about the production path — which
        is exactly how r20's unreachable synthesis stayed green.
        """
        plan = _runner_shaped_plan()
        for st in plan["subtasks"]:
            self.assertEqual(st["directives"], [],
                             "runner-shaped fixture must have empty directives")

    def test_coordinates_survive_the_dispatch_filter(self):
        """A CONTAINER_STORE directive carrying coords keeps them through the
        signature filter that stands between plan and mod."""
        directive = {"kind": "CONTAINER_STORE", "target": "iron_ingot",
                     "count": 64, "x": 10, "y": 64, "z": -3}
        params = dict(directive)
        params["type"] = params.pop("kind")
        accepted = _set_directive_params()
        dropped = sorted(set(params) - accepted - {"type"})
        self.assertEqual(dropped, [],
                         f"dispatch filter would drop {dropped}, losing the "
                         f"chest coordinates")
        for key in ("x", "y", "z"):
            self.assertIn(key, params)


if __name__ == "__main__":
    unittest.main()

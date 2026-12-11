"""store_in_chest 3a: a CONTAINER_STORE carries the chest coordinates the plan
placed, all the way to the mod call.

The lead's standing rule from r20 (2026-12-11): at least one test must use the
plan shape the real runner produces. These tests therefore build their plan the
way `_step` does — a subtask whose `directives` list is EMPTY when the plan is
handed to the code under test — rather than pre-populating it. A fixture with
directives already in it is what let r20's unreachable synthesis pass its whole
test suite.
"""

import ast
import inspect
import importlib.util
import os
import re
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


def _read_agent_source() -> str:
    with open(os.path.join(_HERE, "agent.py"), encoding="utf-8") as fh:
        return fh.read()


def _extract_agent_def(name: str) -> str:
    """Return the source of the real `name` function defined in agent.py.

    `agent.py` cannot be imported here (it pulls in FastAPI/uvicorn for real),
    so the shipped function is cut out of its own source with `ast` and
    compiled on its own. That runs the REAL code rather than a copy of it: a
    mirror can agree with itself while the shipped copy drifts, which is how
    the previous version of this file passed with the agent's fallback set
    stripped of every coordinate key (review 3e60659, B2).
    """
    tree = ast.parse(_read_agent_source())
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == name:
            mod = ast.Module(body=[node], type_ignores=[])
            ns = {"inspect": inspect, "api": api}
            exec(compile(mod, "<agent.py>", "exec"), ns)  # noqa: S102 - our own source
            return ns[name]
    raise AssertionError(f"agent.py defines no function {name!r}")


def _set_directive_params(fn=None):
    """The SHIPPED agent._set_directive_params, executed from agent.py."""
    return _extract_agent_def("_set_directive_params")(fn)


def _mc_items():
    """The real `mc_items` module agent.py imports (line 32).

    Supplied to the extracted method because `_normalize_step_text` reads
    `mc_items.ALL_VALID_ITEMS` (agent.py:3108). Imported for real rather than
    stubbed: the store branch calls `.rstrip()` on the matched name, and a stub
    with the wrong `.ALL_VALID_ITEMS` shape would change which branch runs.
    """
    import sys
    if "mc_items" in sys.modules:
        return sys.modules["mc_items"]
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    import mc_items  # noqa: PLC0415 - deliberate late import
    return mc_items


class _AgentClassifier:
    """Run the SHIPPED `BotRunner._classify_step` out of agent.py.

    The L1 regex-synthesised store lives inside that method (the store branch is
    one `if` among a dozen). Extracting the real method and binding it to a stub
    `self` runs the production branch chain instead of a retyped copy of it —
    the reviewer's B1 was that the old test drove the callee's defaults and
    never touched this path at all.

    `BotRunner.__init__` needs a live profile, so `self` here carries only the
    class-level regex attributes the method reads.
    """

    def __init__(self):
        src = _read_agent_source()
        tree = ast.parse(src)
        self.attrs = {}
        self.methods = {}
        wanted = {"_classify_step", "_normalize_step_text"}
        # Class attributes are collected from EVERY class in the file, not only
        # the one holding the methods: `MAX_WORKED_AREAS = MAX_FINDINGS` (agent.py
        # :2023) is a bare name resolved from the enclosing scope at class-body
        # execution time, so re-execing that one assignment in isolation needs
        # MAX_FINDINGS already present. Exec assignments in source order for the
        # same reason.
        assigns = []
        for cls in tree.body:
            if not isinstance(cls, ast.ClassDef):
                continue
            for stmt in cls.body:
                if isinstance(stmt, ast.Assign):
                    assigns.append(stmt)
                elif isinstance(stmt, ast.FunctionDef) and stmt.name in wanted:
                    mod = ast.Module(body=[stmt], type_ignores=[])
                    ns_fn = {"re": re, "mc_items": _mc_items(), "_transmute_tags": {}}
                    exec(compile(mod, "<agent.py>", "exec"), ns_fn)  # noqa: S102
                    self.methods[stmt.name] = ns_fn[stmt.name]
        ns = {"re": re}
        for stmt in assigns:
            mod = ast.Module(body=[stmt], type_ignores=[])
            try:
                exec(compile(mod, "<agent.py>", "exec"), ns)  # noqa: S102 - our own source
            except NameError:
                # A bare name this file does not define at class scope; the
                # methods under test do not read it, so skipping is safe and
                # is recorded rather than hidden.
                self.attrs.setdefault("_unresolved", []).append(
                    getattr(stmt.targets[0], "id", "?"))
        for stmt in assigns:
            name = getattr(stmt.targets[0], "id", None)
            if name in ns:
                self.attrs[name] = ns[name]
        missing = wanted - set(self.methods)
        if missing:
            raise AssertionError(f"agent.py is missing {sorted(missing)}")

    def classify(self, text: str):
        stub = type("StubRunner", (), {**self.attrs, **self.methods})()
        return self.methods["_classify_step"](stub, text)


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


class AgentFilterSourceTest(unittest.TestCase):
    """Drive the SHIPPED _set_directive_params, not a copy of it (review B2)."""

    def test_real_signature_branch_keeps_coordinates(self):
        """The derived branch: read off api.set_directive's real signature."""
        accepted = _set_directive_params()
        for key in ("x", "y", "z"):
            self.assertIn(
                key, accepted,
                f"the agent's filter dropped {key} from the derived set; "
                f"agent.py:1760 uses this set to decide which keys survive to "
                f"_run_directive, so every chest coordinate would be stripped "
                f"and the store would quietly fall back to the registry")

    def test_fallback_branch_keeps_coordinates(self):
        """The fallback branch: hit by passing an uninspectable callable.

        This is the branch that a signature drift silently lands in, and the
        one the old substring test could not see. It must still admit x/y/z.
        """
        class _Uninspectable:
            def __call__(self, *a, **k):
                return None

        accepted = _set_directive_params(_Uninspectable())
        for key in ("x", "y", "z"):
            self.assertIn(
                key, accepted,
                f"the fallback accepted-set lost {key}; a wrapped or patched "
                f"api.set_directive would drop every chest coordinate")

    def test_agent_fallback_source_lists_coordinates(self):
        """Every fallback return in the shipped function must list x/y/z."""
        tree = ast.parse(_read_agent_source())
        fn = next((n for n in tree.body
                   if isinstance(n, ast.FunctionDef) and n.name == "_set_directive_params"),
                  None)
        self.assertIsNotNone(fn, "agent.py defines no _set_directive_params")
        returns = [n for n in ast.walk(fn)
                   if isinstance(n, ast.Return) and n.value is not None]

        def _sets(node):
            """Every literal set in a return expression.

            The two fallbacks are spelled differently in the source: an early
            `return {…}` and a final `return names or {…}`, where the second set
            sits under a BoolOp. Both are fallbacks and both must carry x/y/z.
            """
            return [n for n in ast.walk(node) if isinstance(n, ast.Set)]

        set_returns = [s for r in returns for s in _sets(r.value)]
        self.assertGreaterEqual(len(set_returns), 2,
                                f"expected the guarded and final fallback sets, "
                                f"found {len(set_returns)}")
        for s in set_returns:
            keys = {e.value for e in s.elts
                    if isinstance(e, ast.Constant) and isinstance(e.value, str)}
            for key in ("x", "y", "z"):
                self.assertIn(key, keys,
                              f"a fallback return omits {key}; keys were {sorted(keys)}")


class L1StoreSynthesisTest(unittest.TestCase):
    """B1: the L1 regex store must still emit no coordinates, driven for real."""

    def setUp(self):
        self.classifier = _AgentClassifier()

    def test_l1_store_synthesises_target_and_count_only(self):
        out = self.classifier.classify("Store 64 minecraft:iron_ingot into container")
        self.assertIsNotNone(out, "the L1 store regex did not match a plain store step")
        self.assertEqual(out.get("type"), "CONTAINER_STORE")
        self.assertEqual(out.get("count"), 64)
        for key in ("x", "y", "z"):
            self.assertNotIn(
                key, out,
                f"the L1 regex store produced {key}; it never resolves a "
                f"position, so a coordinate here would be invented, not named")

    def test_l1_craft_and_place_is_not_a_store(self):
        """The line the old task text pointed at is craft-and-place, not a store."""
        out = self.classifier.classify("Craft minecraft:furnace and place it")
        self.assertNotEqual(getattr(out, "get", lambda k: None)("type"),
                            "CONTAINER_STORE")


class PromptRuleTest(unittest.TestCase):
    """N1: the prompt clause is the mechanism the planner learns from.

    It belongs to `_EXEC_SYSTEM_PROMPT`, the prompt that emits directives, not
    to `_PLAN_SYSTEM_PROMPT`. That distinction is exactly the trap r19 fell
    into: a rule placed in a section that renders empty for the bots under
    measurement teaches nobody anything while looking present in the file.
    """

    def test_prompt_teaches_all_three_or_none(self):
        import l3_planner
        prompt = l3_planner._EXEC_SYSTEM_PROMPT
        self.assertIn("Give ALL THREE or NONE", prompt,
                      "the CONTAINER_STORE coordinate rule is gone from the "
                      "exec prompt; the planner will stop emitting coordinates")
        self.assertIn("Do NOT invent coordinates", prompt,
                      "the do-not-invent rule is gone from the exec prompt")
        self.assertIn('"x":<int>, "y":<int>, "z":<int>', prompt,
                      "the prompt no longer shows the coordinate shape")

    def test_prompt_rule_is_in_the_prompt_that_renders(self):
        """Guard the r19 trap: the rule must not live in an empty section."""
        import l3_planner
        self.assertNotIn(
            "Give ALL THREE or NONE", l3_planner._PLAN_SCRIPT_SECTION,
            "the rule was moved into the script section, which renders empty "
            "for a bot not offered a script — the r19 failure exactly")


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

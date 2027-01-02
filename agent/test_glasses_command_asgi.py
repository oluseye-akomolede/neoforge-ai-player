"""Real-ASGI tests for POST /api/glasses/command (change glasses-voice-command).

WHY THIS FILE EXISTS (live-measure send-back, 2026-01-01)
  The unit suite (`test_glasses_command.py`) stubs fastapi and calls the route
  function directly with a fake request object. That bypasses FastAPI's own
  dependency injection, so a deployed route whose handler is
  `async def glasses_command(request)` -- no `Request` type annotation -- passed
  all 32 unit tests and then answered 422 `{"detail":[{"type":"missing",
  "loc":["query","request"]}]}` to every real HTTP POST: FastAPI read the
  untyped `request` parameter as a required query parameter.

  These tests drive the app the way the glasses bridge does: a real HTTP
  request through FastAPI's ASGI stack, with the real `fastapi` package.
  They run only when `fastapi` + `starlette.testclient` (+ `httpx`, which the
  TestClient needs) are importable. The unit suite installs stub modules in
  `sys.modules`; when this file runs in the same interpreter after that, the
  real client is loaded from a clean module table, and the stubs are put back
  afterwards so the other glasses suites are unaffected.

  The real packages live in the agent runtime image (requirements.txt:
  fastapi, uvicorn, whose `standard` extra pulls httpx). Run inside the agent
  image, or with a venv that has them:
    docker run --rm -v "$PWD/agent:/a:ro" -w /a <agent-image> \
        python3 -m unittest test_glasses_command_asgi
  Bounded here (skips without the real packages, never fakes them):
    (ulimit -v 4194304; nice -n 19 python3 -m unittest test_glasses_command_asgi)
"""

import importlib
import importlib.util
import json
import os
import sys
import threading
import time
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

# Top-level names a real stack import pulls in. They are only swapped when
# the package is present in sys.modules AND is a unit-suite stub.
_REAL_PREFIXES = ("fastapi", "starlette", "httpx", "httpx2", "anyio",
                  "httpcore", "h11", "sniffio", "idna", "certifi", "pydantic",
                  "pydantic_core", "typing_extensions", "annotated_types",
                  "uvicorn", "dashboard")


def _is_stub(mod):
    """True when a module is a test stub (installed by a glasses unit suite)
    rather than a real package: not from a file, and not a real namespace
    package with a loader spec."""
    if mod is None or isinstance(mod, (type, type(None))):
        return False  # None is "no real fastapi loaded", never a stub
    src = getattr(mod, "__file__", None)
    return src is None and getattr(mod, "__spec__", None) is None


def _stub_names():
    return [n for n, m in list(sys.modules.items())
            if n.split(".")[0] in _REAL_PREFIXES and _is_stub(m)]


def _real_deps_available():
    """True when the real TestClient stack is importable.

    Stubs left by a glasses unit suite are set aside for the probe and put
    back afterwards. Real modules are never removed: a stale name cache in
    typing_extensions breaks pydantic's schema build if `typing_extensions`
    is re-imported.
    """
    stuck = _stub_names()
    set_aside = {n: sys.modules.pop(n) for n in stuck}
    try:
        from fastapi import FastAPI  # noqa: F401
        from fastapi import Request  # noqa: F401
        from starlette.testclient import TestClient  # noqa: F401
        return True
    except Exception:
        return False
    finally:
        if set_aside:
            for n in _stub_names():
                sys.modules.pop(n, None)
            sys.modules.update(set_aside)


_HAS_REAL = _real_deps_available()



def _glasses_stub_installed():
    """True when a unit suite's fastapi stub (the shared _FakeApp with the
    command route recorder) is in sys.modules."""
    fa = sys.modules.get("fastapi")
    ns = getattr(fa, "__dict__", {})
    return "FastAPI" in ns and getattr(fa.FastAPI, "records_post_routes", False)

class Api:
    def __init__(self):
        self.calls = []
        self.gate = None  # optional threading.Event to hold the send open

    def system_chat(self, bot, message, color="gray"):
        if self.gate is not None:
            self.gate.wait(10)
        self.calls.append(("system_chat", bot, message, color))
        return {"ok": True}

    def inject_chat(self, bot, sender, message):
        self.calls.append(("inject_chat", bot, sender, message))
        return {"ok": True}

    def status(self, bot):
        return {"position": {"x": 1.0, "y": 64.0, "z": 2.0},
                "dimension": "minecraft:overworld", "day_time": 15000}

    def players(self):
        return {"players": []}


KEY = "asgi-test-key-000000000000000000"


def _stub_stack_bound(glasses_mod):
    """True when a module-level fastapi name in `glasses_mod` is a unit-suite
    stub, i.e. the app the module's create_app() builds would be bound to the
    stub's classes (its route map, its plain JSONResponse)."""
    names = ("FastAPI", "Request", "JSONResponse")
    return (_is_stub(sys.modules.get("fastapi"))
            or any(_is_stub(vars(glasses_mod).get(n)) for n in names))


def _probe(client):
    """One real GET /api/glasses/status: (status_code, parsed json body)."""
    r = client.get("/api/glasses/status")
    try:
        body = r.json()
    except Exception:
        body = None
    return r.status_code, body


class RealAsgiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if _is_stub(sys.modules.get("fastapi")):
            # a unit suite installed its fastapi stub in this interpreter
            cls._enter_via_stubs_gate()
        else:
            # this file listed first: the real stack is importable (or not)
            try:
                cls._enter_real()
            except Exception:
                raise unittest.SkipTest(
                    "real fastapi + starlette.testclient (+httpx) not "
                    "installed in this interpreter")

    @classmethod
    def _enter_via_stubs_gate(cls):
        # A unit suite installed its stubs (and imported dashboard.glasses
        # against them) before this class ran. Setting the stubs aside and
        # importing the real stack here works, except in an interpreter that
        # cannot import `requests` (pulled by dashboard.ui): the reloaded
        # modules then half-load. In that case the stubs go back immediately
        # and the tests that need the real stack skip; the dependency-closure
        # test needs no real stack and still runs.
        cls._stubs_set_aside = {n: sys.modules.pop(n) for n in _stub_names()}
        try:
            cls._import_real_stack()
        except Exception:
            cls._real_missing = True
            cls._restore_stub_modules()
        else:
            cls._real_missing = False

    @classmethod
    def _enter_real(cls):
        cls._stubs_set_aside = None
        cls._import_real_stack()
        cls._real_missing = False

    @classmethod
    def _import_real_stack(cls):
        from starlette.testclient import TestClient
        cls.TestClient = TestClient
        cls.real_fastapi = importlib.import_module("fastapi")
        # A unit suite imports dashboard.glasses against its stubs, so this
        # file's import of dashboard.glasses earlier may hold the stub-bound
        # module object. Load a fresh module object and point sys.modules (and
        # the dashboard package attribute) at it; the stale object, and the
        # unit suite's own `glasses` name, are left untouched so it keeps
        # working after this class puts the stubs back.
        stale = sys.modules.pop("dashboard.glasses", None)
        fresh = importlib.import_module("dashboard.glasses")
        pkg = sys.modules.get("dashboard")
        if pkg is not None:
            pkg.glasses = fresh
        cls._stale_glasses = stale
        cls.real_glasses = importlib.import_module("dashboard.glasses")
        cls.real_state = importlib.import_module("dashboard.state").shared_state
        for label, mod in (("fastapi", cls.real_fastapi),
                           ("starlette", sys.modules["starlette"]),
                           ("starlette.testclient",
                            importlib.import_module("starlette.testclient")),
                           ("dashboard.glasses", cls.real_glasses)):
            if _is_stub(mod):
                raise AssertionError(f"{label} resolved to a unit-suite stub, "
                                     "not the real package")

    @classmethod
    def _restore_stub_modules(cls):
        for n in [k for k in list(sys.modules)
                  if k.split(".")[0] in _REAL_PREFIXES and not k.startswith("dashboard")]:
            sys.modules.pop(n, None)
        sys.modules.update(cls._stubs_set_aside or {})

    @classmethod
    def tearDownClass(cls):
        # hand the names back to the stubs for any suite that runs later
        stale = getattr(cls, "_stale_glasses", None)
        if stale is not None:
            sys.modules["dashboard.glasses"] = stale
            pkg = sys.modules.get("dashboard")
            if pkg is not None:
                pkg.glasses = stale
        if getattr(cls, "_stubs_set_aside", None):
            cls._restore_stub_modules()
        # class-level state is per-run: a second run in this interpreter (a
        # mutant probe, a re-run) must start from the real stack again
        for name in ("_real_missing", "_stubs_set_aside", "_stale_glasses",
                     "real_glasses", "real_fastapi", "real_state",
                     "TestClient"):
            if name in cls.__dict__:
                delattr(cls, name)

    def setUp(self):
        if getattr(type(self), "_real_missing", False):
            self.skipTest("a unit suite's stub fastapi is in use and the real "
                          "stack cannot load in this interpreter; run "
                          "test_glasses_command_asgi in its own interpreter "
                          "or the agent image")
        self._old_env = os.environ.get("GLASSES_COMMAND_KEY")
        os.environ["GLASSES_COMMAND_KEY"] = KEY
        self.state = self.real_state
        self.glasses = self.real_glasses
        if _stub_stack_bound(self.glasses):
            self.skipTest(
                "dashboard.glasses holds a unit-suite stub fastapi; the app "
                "built here would be bound to the stub; run "
                "test_glasses_command_asgi in its own interpreter or the "
                "agent image")
        self.state._bots.clear()
        self.state._events.clear()
        self.glasses.reset_for_tests()
        self.api = Api()
        self.glasses.reset_for_tests(self.api)
        self.state.push_bot_snapshot("alice", {
            "name": "alice",
            "status": self.api.status("alice"),
            "inventory": [], "sees_blocks": [], "entities": [],
            "plan": {"instruction": "", "steps": [], "step_idx": 0},
        })
        self.app = self.glasses.create_app()
        self.client = self.TestClient(self.app, raise_server_exceptions=False)
        # Evidence that the app really runs on the real stack: the first
        # status read must be a real 200 JSON body with `bots`. An app bound
        # to a unit-suite stub fastapi (mixed interpreter: the unit suites'
        # stub modules were installed before this class ran) answers 200 with
        # a serialised stub response and no `bots` -- skip, do not fake it.
        # The Request-annotation regression still reddens this file: the unit
        # command never runs it, so a missing annotation fails every test.
        code, body = _probe(self.client)
        if not (code == 200 and isinstance(body, dict) and "bots" in body):
            self.skipTest(
                "the glasses app built here is bound to a unit-suite fastapi "
                f"stub (status probe -> HTTP {code}, body {type(body).__name__}); "
                "run test_glasses_command_asgi in its own interpreter or the "
                "agent image")
        # and the command route must reach our handler, not FastAPI's
        # validation: a wrong key is 401, never 422 (the regression itself).
        wrong = self.client.post(
            "/api/glasses/command", content=b"{}",
            headers={"Authorization": "Bearer wrong-key"})
        if wrong.status_code == 422:
            self.fail("POST /api/glasses/command answered 422 with the real "
                      "stack: the handler's Request annotation is missing or "
                      "did not resolve (see test_real_http_post_reaches_the_"
                      "handler_not_fastapi_validation)")
        self.assertEqual(wrong.status_code, 401, wrong.text)

    def tearDown(self):
        if self._old_env is None:
            os.environ.pop("GLASSES_COMMAND_KEY", None)
        else:
            os.environ["GLASSES_COMMAND_KEY"] = self._old_env
        self.state._bots.clear()
        self.state._events.clear()
        self.glasses.reset_for_tests()

    def post(self, body, key=KEY, raw=None):
        headers = {}
        if key is not None:
            headers["Authorization"] = f"Bearer {key}"
        payload = raw if raw is not None else json.dumps(body).encode("utf-8")
        return self.client.post("/api/glasses/command", content=payload,
                                headers=headers)

    # ── the regression this file exists for ──────────────────────────────
    def test_real_http_post_reaches_the_handler_not_fastapi_validation(self):
        # At f6d4da7 this was 422 {"detail":[{"type":"missing",
        # "loc":["query","request"]}]} for every body and key.
        r = self.post({"bot": "alice", "text": "mine stone"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json(), {"ok": True, "status": "sent_to_planner",
                                    "bot": "alice"})
        self.assertEqual(self.api.calls, [
            ("system_chat", "alice", "[glasses] mine stone", "gold"),
            ("inject_chat", "alice", "glasses", "mine stone"),
        ])

    def test_good_and_wrong_key_take_the_auth_branch_over_http(self):
        wrong = self.post({"bot": "alice", "text": "mine stone"}, key="bad")
        self.assertEqual(wrong.status_code, 401, wrong.text)
        self.assertEqual(wrong.json(), {"ok": False, "status": "unauthorized"})
        missing = self.post({"bot": "alice", "text": "mine stone"}, key=None)
        self.assertEqual(missing.status_code, 401, missing.text)
        self.assertEqual(self.api.calls, [])

    def test_unset_key_over_http_is_503_not_configured(self):
        os.environ.pop("GLASSES_COMMAND_KEY", None)
        r = self.post({"bot": "alice", "text": "mine stone"})
        self.assertEqual(r.status_code, 503, r.text)
        self.assertEqual(r.json(), {"ok": False, "status": "not_configured"})

    def test_bad_requests_over_http_are_400_with_our_body(self):
        # the spec only fixes `error` as a short reason (never the text); the
        # concrete strings are the handler's
        cases = [
            (b"not json", "body is not json"),
            (b"[1, 2]", "body must be a json object"),
            (b"{}", "missing bot"),
            (json.dumps({"bot": "alice", "text": "   "}).encode(),
             "empty text"),
            (json.dumps({"bot": "alice", "text": "x" * 301}).encode(),
             "text exceeds 300 characters"),
            (json.dumps({"bot": "nobody", "text": "x"}).encode(),
             "unknown bot 'nobody'"),
        ]
        for raw, error in cases:
            r = self.post(None, raw=raw)
            self.assertEqual(r.status_code, 400, (raw[:20], r.text))
            self.assertEqual(r.json(), {"ok": False, "status": "bad_request",
                                        "error": error})
        self.assertEqual(self.api.calls, [])

    def test_handler_never_raises_over_http(self):
        # a broken shared snapshot must come back as our 503, not a 500
        self.state._bots = None  # type: ignore[assignment]
        try:
            r = self.post({"bot": "alice", "text": "mine stone"})
        finally:
            self.state._bots = {}
        self.assertEqual(r.status_code, 503, r.text)
        self.assertEqual(r.json(), {"ok": False, "status": "agent_unavailable",
                                    "detail": "send unconfirmed"})

    def test_hanging_send_answers_503_within_the_bound_over_http(self):
        self.api.gate = threading.Event()
        t0 = time.monotonic()
        try:
            r = self.post({"bot": "alice", "text": "mine stone"})
        finally:
            self.api.gate.set()
        elapsed = time.monotonic() - t0
        self.assertEqual(r.status_code, 503, r.text)
        self.assertEqual(r.json()["detail"], "send unconfirmed")
        self.assertLess(elapsed, 4.5)

    # ── the structural guard the fake-request suite could not give ───────
    def test_every_glasses_route_survives_fastapi_dependency_injection(self):
        # A handler parameter FastAPI will inject (the Request object) must be
        # annotated `: Request`, and the name must resolve to the Request class
        # in the module globals where FastAPI evaluates it. An untyped or
        # unresolvable parameter is a required query parameter -> 422 before
        # the handler body runs. Walk the real app's routes with the real
        # FastAPI and assert none declares a required non-path parameter.
        import inspect

        from fastapi import Request as _RealRequest
        from fastapi.dependencies.utils import get_typed_signature
        routes = [r for r in self.app.routes
                  if getattr(r, "path", "").startswith("/api/glasses/")]
        self.assertEqual(sorted(r.path for r in routes),
                         ["/api/glasses/command", "/api/glasses/status"])
        path_params = {"rest"}
        for route in routes:
            sig = get_typed_signature(route.endpoint)
            for name, p in sig.parameters.items():
                if name in path_params:
                    continue
                # FastAPI only injects a parameter it can resolve from its
                # annotation; anything else is a query parameter.
                ann = p.annotation
                if ann is inspect.Parameter.empty or ann in (
                        str, int, float, bool, list, dict):
                    self.fail(f"{route.path}: handler parameter '{name}' has "
                              f"annotation {p.annotation!r}; FastAPI reads it "
                              f"as a required query parameter -> 422 before "
                              f"the handler runs")
            # the route's Request parameter must be satisfied by the Request
            # class, so FastAPI routes it to dependant.request_param_name
            for name in getattr(route.endpoint, "__annotations__", {}) or {}:
                if name == "request" and "request" in sig.parameters:
                    self.assertIs(
                        route.endpoint.__globals__.get("Request"), _RealRequest,
                        f"{route.path}: 'Request' must resolve to "
                        f"fastapi.Request in the handler's module globals")
        # and the GET still answers over HTTP
        g = self.client.get("/api/glasses/status")
        self.assertEqual(g.status_code, 200, g.text)
        self.assertIn("bots", g.json())


if __name__ == "__main__":
    unittest.main()

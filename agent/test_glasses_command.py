"""Tests for the glasses voice-command route (change glasses-voice-command).

Written FIRST, against the spec delta
``openspec/changes/glasses-voice-command/specs/dashboard/spec.md``
(Requirement: Glasses Command Route). Against the pre-change code these fail
because ``POST /api/glasses/command`` does not exist: the catch-all answers
404 for it.

The FastAPI surface is stubbed the same way test_glasses_status.py stubs it:
a tiny ``FastAPI`` stand-in records the routes and lets the test call the
route function directly. The command handler's signature is
``glasses_command(request)`` where ``request`` has ``.headers`` (a dict) and
``.body()`` returning the raw bytes — the smallest FastAPI request surface
the handler needs, so the test calls the real handler with a fake request.

Run bounded:
  (ulimit -v 4194304; nice -n 19 python3 -m unittest test_glasses_command -v)
"""

import asyncio
import importlib
import inspect
import io
import json
import os
import sys
import threading
import time
import types
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)


# ── fastapi stub (same shape as test_glasses_status.py) ──────────────────────
class _FakeResponse:
    def __init__(self, body, status_code=200):
        self.body = body
        self.status_code = status_code


class _FakeApp:
    records_post_routes = True

    def __init__(self, title=""):
        self.title = title
        self.routes = []          # (path, methods, fn)
        self.get_routes = {}
        self.post_routes = {}

    def get(self, path, **kw):
        def deco(fn):
            self.get_routes[path] = fn
            self.routes.append((path, ("GET",), fn))
            return fn
        return deco

    def post(self, path, **kw):
        def deco(fn):
            self.post_routes[path] = fn
            self.routes.append((path, ("POST",), fn))
            return fn
        return deco

    def api_route(self, path, methods=None, **kw):
        def deco(fn):
            self.routes.append((path, tuple(methods or ()), fn))
            return fn
        return deco

    def __getattr__(self, name):
        def deco(*a, **k):
            if a and callable(a[0]) and not k:
                return a[0]
            return lambda fn: fn
        return deco


class _Any:
    def __init__(self, *a, **k):
        pass

    def __getattr__(self, n):
        return _Any()

    def __call__(self, *a, **k):
        return _Any()

    def __init_subclass__(cls, **k):
        pass


class _StubModule(types.ModuleType):
    def __getattr__(self, n):
        if n.startswith("__"):
            raise AttributeError(n)
        return _Any


def _install_stubs():
    fa = _StubModule("fastapi")
    fa.FastAPI = _FakeApp
    fa.Request = _Any
    fresp = _StubModule("fastapi.responses")
    fresp.JSONResponse = _FakeResponse
    fresp.HTMLResponse = _Any
    uvicorn = _StubModule("uvicorn")
    uvicorn.run = lambda *a, **k: None
    for name in ("fastapi.staticfiles", "fastapi.middleware",
                 "fastapi.middleware.cors", "pydantic",
                 "starlette.responses", "python_multipart"):
        sys.modules[name] = _StubModule(name)
    sys.modules["fastapi"] = fa
    sys.modules["fastapi.responses"] = fresp
    sys.modules["uvicorn"] = uvicorn


def _glasses_stub_installed():
    """True when a stub with the glasses route recorder is already loaded.

    The glasses suites can share one interpreter (`unittest discover`, the
    combined command). Whoever imports first installs the stub; a later suite
    must not swap `sys.modules["fastapi"]` for its own class, or the app that
    `glasses.create_app()` builds gets a stub without the route map the earlier
    suite looks up.
    """
    fa = sys.modules.get("fastapi")
    ns = getattr(fa, "__dict__", {})
    return "FastAPI" in ns and getattr(fa.FastAPI, "records_post_routes", False)


if not _glasses_stub_installed():
    _install_stubs()

from dashboard import glasses  # noqa: E402
from dashboard.state import shared_state  # noqa: E402


# ── fakes ────────────────────────────────────────────────────────────────────
class _FakeApi:
    """Records the command path calls in order; can fail or hang them."""

    def __init__(self):
        self.calls = []            # (method, args)
        self._lock = threading.Lock()
        self.fail = set()          # method names that raise
        self.hang = {}             # method name -> seconds to sleep
        self.status_calls = 0

    def _record(self, name, *args):
        with self._lock:
            self.calls.append((name, args))

    def _maybe(self, name):
        if name in self.hang:
            time.sleep(self.hang[name])
        if name in self.fail:
            raise RuntimeError(f"{name} unavailable")

    def system_chat(self, bot, message, color="gray"):
        self._record("system_chat", bot, message, color)
        self._maybe("system_chat")
        return {"ok": True}

    def inject_chat(self, bot, sender, message):
        self._record("inject_chat", bot, sender, message)
        self._maybe("inject_chat")
        return {"ok": True}

    # status reads for the snapshot build (not under test here)
    def status(self, bot):
        self.status_calls += 1
        return {"position": {"x": 1.0, "y": 64.0, "z": 2.0},
                "dimension": "minecraft:overworld", "day_time": 15000}

    def players(self):
        return {"players": ["Alice"]}


class _FakeRequest:
    """Minimal FastAPI Request: headers dict + raw body bytes."""

    def __init__(self, body=b"", headers=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode("utf-8")
        elif isinstance(body, str):
            body = body.encode("utf-8")
        self._body = body
        self.headers = dict(headers or {})

    async def body(self):
        return self._body


# The handler is annotated `request: Request` so FastAPI injects the Request
# object (an unannotated parameter is a required query parameter -> 422 over
# real HTTP; live-measure send-back). Point the stub's `Request` at a real
# class so the annotation resolves to something the fake request satisfies.
_install_request = sys.modules["fastapi"].__dict__.get("Request")
if not isinstance(_install_request, type):
    sys.modules["fastapi"].Request = _FakeRequest


def _call(app, req):
    """Call the POST /api/glasses/command handler (sync or async) directly."""
    fn = app.post_routes.get("/api/glasses/command")
    if fn is None:
        # route not registered: emulate the catch-all answer
        catcher = [f for (p, m, f) in app.routes if p == "/{rest:path}"][0]
        return catcher("api/glasses/command")
    out = fn(req)
    if asyncio.iscoroutine(out):
        out = asyncio.run(out)
    return out


def _seed_bot(name="alice", **extra):
    snap = {
        "name": name,
        "status": {"position": {"x": 1.0, "y": 64.0, "z": 2.0},
                   "dimension": "minecraft:overworld", "day_time": 15000},
        "inventory": [],
        "glasses_inventory": {"inventory": [], "inventory_ok": True,
                              "inventory_ts": time.time()},
        "sees_blocks": [],
        "since": None,
        "entities": [],
        "plan": {"instruction": "", "steps": [], "step_idx": 0},
    }
    snap.update(extra)
    shared_state.push_bot_snapshot(name, snap)


class _Base(unittest.TestCase):
    KEY = "test-key-0000000000000000000000"

    def setUp(self):
        shared_state._bots.clear()
        shared_state._events.clear()
        glasses.reset_for_tests()
        self._old_env = os.environ.get("GLASSES_COMMAND_KEY")
        os.environ["GLASSES_COMMAND_KEY"] = self.KEY
        self.api = _FakeApi()
        glasses.reset_for_tests(self.api)
        _seed_bot()
        self.app = glasses.create_app()

    def tearDown(self):
        if self._old_env is None:
            os.environ.pop("GLASSES_COMMAND_KEY", None)
        else:
            os.environ["GLASSES_COMMAND_KEY"] = self._old_env
        shared_state._bots.clear()
        shared_state._events.clear()
        glasses.reset_for_tests()

    def post(self, body, key=None):
        headers = {}
        if key is not None:
            headers["Authorization"] = f"Bearer {key}"
        return _call(self.app, _FakeRequest(body, headers))

    def calls(self):
        return [(m, a) for (m, a) in self.api.calls]


class RouteAnnotationsTest(_Base):
    """Every glasses route handler parameter must carry a type annotation.

    An unannotated parameter is a required QUERY parameter to FastAPI, so a
    deployed `async def glasses_command(request)` answered 422 to every POST
    while the unit tests (which call the function directly) all passed. This
    needs no real fastapi (the stub registers the handler); the real-ASGI
    suite (`test_glasses_command_asgi`) drives the same routes over HTTP and
    checks the annotation resolves to fastapi.Request.
    """

    def test_glasses_route_surface(self):
        self.assertIn("/api/glasses/command", self.app.post_routes)
        self.assertIn("/api/glasses/status", self.app.get_routes)
        paths = {p for p, _, _ in self.app.routes if p.startswith("/api/glasses/")}
        self.assertEqual(paths, {"/api/glasses/command", "/api/glasses/status"})

    def test_every_glasses_handler_parameter_is_annotated(self):
        # a fresh app: the module-global _app may hold an earlier test's
        # create_app result (a stub app from this suite, or another suite's)
        glasses.reset_for_tests(self.api)
        app = glasses.create_app()
        checked = 0
        for path, _, fn in app.routes:
            if not path.startswith("/api/glasses/"):
                continue
            for name, p in inspect.signature(fn).parameters.items():
                checked += 1
                self.assertNotEqual(
                    p.annotation, inspect.Parameter.empty,
                    f"{path}: handler parameter '{name}' is unannotated; "
                    f"FastAPI reads it as a required query parameter -> 422")
        self.assertEqual(checked, 1, "expected one parameter per glasses route")


# ── route surface ────────────────────────────────────────────────────────────
class RouteSurfaceTest(_Base):
    def test_command_route_is_registered_on_the_glasses_app(self):
        self.assertIn("/api/glasses/command", self.app.post_routes)

    def test_exactly_two_named_routes_plus_catch_all(self):
        named = [(p, m) for (p, m, _fn) in self.app.routes if p != "/{rest:path}"]
        self.assertEqual(sorted(named), [("/api/glasses/command", ("POST",)),
                                         ("/api/glasses/status", ("GET",))])
        catchers = [f for (p, m, f) in self.app.routes if p == "/{rest:path}"]
        self.assertEqual(len(catchers), 1)

    def test_dashboard_routes_still_404_on_the_glasses_app(self):
        catcher = [f for (p, m, f) in self.app.routes if p == "/{rest:path}"][0]
        resp = catcher("api/command")
        self.assertEqual(resp.status_code, 404)

    def test_dashboard_app_has_no_glasses_command_route(self):
        src_path = os.path.join(_HERE, "dashboard", "server.py")
        with open(src_path, encoding="utf-8") as f:
            src = f.read()
        self.assertNotIn("/api/glasses/command", src)

    def test_command_route_not_get(self):
        self.assertNotIn("/api/glasses/command", self.app.get_routes)


# ── auth ─────────────────────────────────────────────────────────────────────
class AuthTest(_Base):
    def test_unset_key_is_503_not_configured_not_401(self):
        os.environ.pop("GLASSES_COMMAND_KEY", None)
        resp = self.post({"bot": "alice", "text": "mine stone"})
        self.assertEqual(resp.status_code, 503)
        self.assertEqual(resp.body, {"ok": False, "status": "not_configured"})
        self.assertEqual(self.api.calls, [])

    def test_empty_key_is_503_not_configured(self):
        os.environ["GLASSES_COMMAND_KEY"] = ""
        resp = self.post({"bot": "alice", "text": "mine stone"},
                         key=self.KEY)
        self.assertEqual(resp.status_code, 503)
        self.assertEqual(resp.body["status"], "not_configured")

    def test_missing_authorization_is_401(self):
        resp = self.post({"bot": "alice", "text": "mine stone"})
        self.assertEqual(resp.status_code, 401)
        self.assertEqual(resp.body, {"ok": False, "status": "unauthorized"})
        self.assertEqual(self.api.calls, [])

    def test_wrong_key_is_401_and_echoes_nothing(self):
        resp = self.post({"bot": "alice", "text": "mine stone"},
                         key="wrong-key-1111111111111111111111")
        self.assertEqual(resp.status_code, 401)
        self.assertEqual(resp.body, {"ok": False, "status": "unauthorized"})
        self.assertNotIn("wrong-key", json.dumps(resp.body))
        self.assertNotIn(self.KEY, json.dumps(resp.body))
        self.assertEqual(self.api.calls, [])

    def test_non_bearer_scheme_is_401(self):
        resp = _call(self.app, _FakeRequest(
            {"bot": "alice", "text": "mine stone"},
            {"Authorization": f"Basic {self.KEY}"}))
        self.assertEqual(resp.status_code, 401)
        self.assertEqual(self.api.calls, [])

    def test_auth_is_checked_before_the_body_is_read(self):
        """A malformed body with no key is 401, not 400."""
        resp = self.post(b"not json at all", key=None)
        self.assertEqual(resp.status_code, 401)
        resp2 = self.post(b"", key=None)
        self.assertEqual(resp2.status_code, 401)
        resp3 = self.post(b"[1,2,3]", key="nope")
        self.assertEqual(resp3.status_code, 401)

    def test_key_never_appears_in_response_or_events(self):
        resp = self.post({"bot": "alice", "text": "mine stone"}, key=self.KEY)
        self.assertEqual(resp.status_code, 200)
        self.assertNotIn(self.KEY, json.dumps(resp.body))
        self.assertNotIn(self.KEY, json.dumps(shared_state.events_since(0)))
        # and a wrong-key 401 response does not mention the configured key
        bad = _call(self.app, _FakeRequest(
            {"bot": "alice", "text": "x"}, {"Authorization": "Bearer nope"}))
        self.assertNotIn(self.KEY, json.dumps(bad.body))


# ── success ──────────────────────────────────────────────────────────────────
class SuccessTest(_Base):
    def test_valid_command_reaches_the_planner_pipeline(self):
        resp = self.post({"bot": "alice", "text": "  mine eight oak logs  "},
                         key=self.KEY)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.body, {"ok": True, "status": "sent_to_planner",
                                     "bot": "alice"})
        self.assertEqual(self.calls(), [
            ("system_chat", ("alice", "[glasses] mine eight oak logs", "gold")),
            ("inject_chat", ("alice", "glasses", "mine eight oak logs")),
        ])

    def test_command_sent_event_is_pushed_with_source_glasses(self):
        self.post({"bot": "alice", "text": "mine eight oak logs"}, key=self.KEY)
        evs = [e for e in shared_state.events_since(0)
               if e.get("type") == "command_sent"]
        self.assertEqual(len(evs), 1)
        e = evs[0]
        self.assertEqual(e["bot"], "alice")
        self.assertEqual(e["message"], "mine eight oak logs")
        self.assertEqual(e["source"], "glasses")

    def test_event_message_capped_at_120(self):
        long_text = "x" * 300
        self.post({"bot": "alice", "text": long_text}, key=self.KEY)
        e = [e for e in shared_state.events_since(0)
             if e.get("type") == "command_sent"][0]
        self.assertEqual(len(e["message"]), 120)

    def test_extra_body_fields_are_ignored(self):
        resp = self.post({"bot": "alice", "text": "mine stone",
                          "extra": "whatever", "id": 42}, key=self.KEY)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self.calls()[0][1][1], "[glasses] mine stone")

    def test_300_char_text_accepted_after_trim(self):
        text = "y" * 300
        resp = self.post({"bot": "alice", "text": f"  {text}  "}, key=self.KEY)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self.calls()[1][1][2], text)

    def _sample(self, name):
        d = os.path.join(_HERE, "..", "openspec", "changes", "archive",
                         "2027-01-02-glasses-voice-command", "samples")
        with open(os.path.join(d, name), encoding="utf-8") as f:
            return json.load(f)

    def test_exact_sample_request_body(self):
        req = self._sample("command-request.json")
        exp = self._sample("command-200.json")
        resp = self.post(req, key=self.KEY)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.body, exp)

    def test_all_five_response_samples_match_the_contract(self):
        """Each response sample in samples/ is what the route returns."""
        # 200
        r = self.post(self._sample("command-request.json"), key=self.KEY)
        self.assertEqual((r.status_code, r.body),
                         (200, self._sample("command-200.json")))
        # 400 — the 400 sample names the unknown bot 'nobody'
        r = self.post({"bot": "nobody", "text": "mine stone"}, key=self.KEY)
        self.assertEqual(r.status_code, 400)
        s = self._sample("command-400.json")
        self.assertEqual(r.body["ok"], s["ok"])
        self.assertEqual(r.body["status"], s["status"])
        self.assertTrue(r.body.get("error"))
        # 401 — no Authorization header
        r = self.post({"bot": "alice", "text": "mine stone"})
        self.assertEqual((r.status_code, r.body),
                         (401, self._sample("command-401.json")))
        # 503 not_configured
        os.environ.pop("GLASSES_COMMAND_KEY", None)
        r = self.post({"bot": "alice", "text": "mine stone"})
        self.assertEqual((r.status_code, r.body),
                         (503, self._sample("command-503-not-configured.json")))
        # 503 agent_unavailable
        os.environ["GLASSES_COMMAND_KEY"] = self.KEY
        glasses.reset_for_tests(None)
        app = glasses.create_app()
        r = _call(app, _FakeRequest(
            {"bot": "alice", "text": "mine stone"},
            {"Authorization": f"Bearer {self.KEY}"}))
        self.assertEqual((r.status_code, r.body),
                         (503, self._sample("command-503-agent-unavailable.json")))


# ── 400 bad request ──────────────────────────────────────────────────────────
class BadRequestTest(_Base):
    def _assert400(self, resp):
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(resp.body["ok"])
        self.assertEqual(resp.body["status"], "bad_request")
        self.assertTrue(resp.body.get("error"))
        self.assertNotIn(self.KEY, json.dumps(resp.body))

    def test_non_object_body(self):
        self._assert400(self.post(b"[1,2,3]", key=self.KEY))
        self._assert400(self.post(b"\"just a string\"", key=self.KEY))
        self._assert400(self.post(b"not json", key=self.KEY))

    def test_missing_bot_or_text(self):
        self._assert400(self.post({"text": "mine stone"}, key=self.KEY))
        self._assert400(self.post({"bot": "alice"}, key=self.KEY))

    def test_unknown_bot(self):
        self._assert400(self.post({"bot": "nobody", "text": "mine stone"},
                                  key=self.KEY))

    def test_blank_text_after_trim(self):
        self._assert400(self.post({"bot": "alice", "text": "   "}, key=self.KEY))
        self._assert400(self.post({"bot": "alice", "text": ""}, key=self.KEY))

    def test_text_over_300_after_trim(self):
        self._assert400(self.post({"bot": "alice", "text": "z" * 301},
                                  key=self.KEY))

    def test_non_string_bot_or_text(self):
        self._assert400(self.post({"bot": 5, "text": "mine stone"}, key=self.KEY))
        self._assert400(self.post({"bot": "alice", "text": ["a"]}, key=self.KEY))

    def test_error_does_not_echo_whole_command_text(self):
        long_text = "secret-command-" + ("q" * 290)
        resp = self.post({"bot": "alice", "text": long_text}, key=self.KEY)
        self.assertEqual(resp.status_code, 400)
        self.assertNotIn("secret-command-", json.dumps(resp.body))

    def test_no_send_on_bad_request(self):
        self.post({"bot": "nobody", "text": "mine stone"}, key=self.KEY)
        self.post({"bot": "alice", "text": "z" * 301}, key=self.KEY)
        self.assertEqual(self.api.calls, [])


# ── 503 agent unavailable / bound ────────────────────────────────────────────
class AgentUnavailableTest(_Base):
    def test_no_api_module_is_503_agent_unavailable(self):
        glasses.reset_for_tests(None)
        app = glasses.create_app()
        resp = _call(app, _FakeRequest(
            {"bot": "alice", "text": "mine stone"},
            {"Authorization": f"Bearer {self.KEY}"}))
        self.assertEqual(resp.status_code, 503)
        self.assertEqual(resp.body, {"ok": False, "status": "agent_unavailable",
                                     "detail": "send unconfirmed"})

    def test_send_raising_is_503_agent_unavailable(self):
        self.api.fail.add("inject_chat")
        resp = self.post({"bot": "alice", "text": "mine stone"}, key=self.KEY)
        self.assertEqual(resp.status_code, 503)
        self.assertEqual(resp.body["status"], "agent_unavailable")

    def test_hanging_send_answers_within_bound(self):
        self.api.hang["system_chat"] = 5.0
        self.assertLessEqual(glasses.COMMAND_BOUND_S, 3.5)
        t0 = time.monotonic()
        resp = self.post({"bot": "alice", "text": "mine stone"}, key=self.KEY)
        elapsed = time.monotonic() - t0
        self.assertEqual(resp.status_code, 503)
        self.assertEqual(resp.body["status"], "agent_unavailable")
        self.assertLess(elapsed, glasses.COMMAND_BOUND_S + 0.5,
                        f"took {elapsed:.2f}s")

    def test_handler_never_raises_into_the_server(self):
        # a broken shared snapshot must not produce a traceback
        shared_state._bots = None  # type: ignore[assignment]
        try:
            resp = self.post({"bot": "alice", "text": "mine stone"}, key=self.KEY)
        except Exception as e:  # pragma: no cover
            self.fail(f"handler raised: {e!r}")
        finally:
            shared_state._bots = {}
        self.assertIn(resp.status_code, (400, 503))


# ── source reading at request time ───────────────────────────────────────────
class KeyReadAtRequestTimeTest(_Base):
    def test_key_picked_up_without_restart(self):
        os.environ.pop("GLASSES_COMMAND_KEY", None)
        self.assertEqual(self.post({"bot": "alice", "text": "a"}).status_code, 503)
        os.environ["GLASSES_COMMAND_KEY"] = "another-key-999999999999999999"
        resp = self.post({"bot": "alice", "text": "a"},
                         key="another-key-999999999999999999")
        self.assertEqual(resp.status_code, 200)


if __name__ == "__main__":
    unittest.main()

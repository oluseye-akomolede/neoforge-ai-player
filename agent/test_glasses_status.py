"""Tests for agent/dashboard/glasses.py — G2 phase 1, glasses status endpoint.

The machine running this suite has no fastapi / uvicorn installed, so the
FastAPI surface is stubbed the same way test_code_time.py stubs it for
agent.py: a tiny ``FastAPI`` stand-in records the routes registered on it and
lets the test call the route function directly. That exercises the REAL
``create_app`` / ``build_payload`` code; the only thing faked is the web
framework.

Run bounded:
  (ulimit -v 4194304; nice -n 19 python3 -m unittest test_glasses_status -v)
"""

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


# ── fastapi stub ─────────────────────────────────────────────────────────────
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
        # Any other decorator the module may use (websocket, etc.) is a no-op
        # registration. Keeps the stub forgiving without hiding real routes.
        def deco(*a, **k):
            if a and callable(a[0]) and not k:
                return a[0]
            return lambda fn: fn
        return deco


class _FakeJSONResponse(_FakeResponse):
    pass


class _Any:
    """Generic attribute object for stubbed framework names we never call."""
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
    fa.WebSocket = _Any
    fa.WebSocketDisconnect = _Any
    fa.Query = _Any
    fa.Request = _Any
    fa.UploadFile = _Any
    fa.File = _Any
    fa.Form = _Any

    fresp = _StubModule("fastapi.responses")
    fresp.JSONResponse = _FakeJSONResponse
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


# ── fake mod api ─────────────────────────────────────────────────────────────
class _FakeApi:
    """Records every call; returns canned data; can hang or fail per call."""

    def __init__(self):
        self.calls = []
        self.fail = set()          # method names that raise
        self.hang = {}             # method name -> seconds to sleep
        self._lock = threading.Lock()
        self._players = ["Alice"]

    def _record(self, name):
        with self._lock:
            self.calls.append(name)

    def _maybe(self, name):
        if name in self.hang:
            time.sleep(self.hang[name])
        if name in self.fail:
            raise RuntimeError(f"{name} unavailable")

    def status(self, bot):
        self._record("status")
        self._maybe("status")
        return {"position": {"x": 1.0, "y": 64.0, "z": 2.0},
                "dimension": "minecraft:overworld", "day_time": 15000}

    def players(self):
        self._record("players")
        self._maybe("players")
        return {"players": list(self._players)}

    def inventory(self, bot):
        self._record("inventory")
        self._maybe("inventory")
        return {"inventory": []}

    def effective_inventory(self, bot):
        self._record("effective_inventory")
        self._maybe("effective_inventory")
        return {"inventory": []}

    def blocks(self, bot, radius=8):
        self._record("blocks")
        self._maybe("blocks")
        return {"blocks": []}

    def entities(self, bot, radius=24.0):
        self._record("entities")
        self._maybe("entities")
        return {"entities": []}

    def count(self, name):
        with self._lock:
            return sum(1 for c in self.calls if c == name)


def _seed_bot(name="Bot", **extra):
    """Push a bot snapshot shaped like agent.py's push."""
    snap = {
        "name": name,
        "model": "m",
        "specializations": [],
        "status": {"position": {"x": 1.0, "y": 64.0, "z": 2.0},
                   "dimension": "minecraft:overworld", "day_time": 15000},
        "inventory": [],
        "glasses_inventory": {
            "inventory": [{"item": "minecraft:cobblestone", "count": 12}],
            "inventory_ok": True,
            "inventory_ts": time.time(),
        },
        "sees_blocks": [
            {"id": "minecraft:stone"}, {"id": "minecraft:stone"},
            {"id": "minecraft:oak_log"},
        ],
        "since": 1000.0,
        "entities": [],
        "plan": {"instruction": "Mine stone", "steps": ["MINE stone"], "step_idx": 0},
        "awaiting_taskboard": False,
        "current_task_id": None,
        "l3_retries": 0,
        "l4_escalations": 0,
    }
    snap.update(extra)
    shared_state.push_bot_snapshot(name, snap)
    return snap


def _clear_state():
    shared_state._bots.clear()
    glasses.reset_for_tests()


class _GlassesTestBase(unittest.TestCase):
    def setUp(self):
        _clear_state()
        glasses.reset_for_tests()

    def tearDown(self):
        _clear_state()
        glasses.reset_for_tests()


# ── 4.1 route surface ────────────────────────────────────────────────────────
class RouteSurfaceTest(_GlassesTestBase):
    def test_glasses_path_only_get_and_other_paths_404(self):
        app = glasses.create_app()
        # exactly one named GET route; the catch-all is a different path
        self.assertIn("/api/glasses/status", app.get_routes)
        status_fn = app.get_routes["/api/glasses/status"]
        # a non-status path hits the catch-all and answers 404
        catcher = [fn for (p, m, fn) in app.routes if p == "/{rest:path}"]
        self.assertEqual(len(catcher), 1)
        resp = catcher[0]("api/bots")
        self.assertEqual(resp.status_code, 404)

    def test_glasses_route_not_on_the_dashboard_app(self):
        """The 5000 app (server.py) must not gain a glasses route."""
        src_path = os.path.join(_HERE, "dashboard", "server.py")
        with open(src_path, encoding="utf-8") as f:
            src = f.read()
        self.assertNotIn("/api/glasses/status", src)


# ── 4.2 no token ─────────────────────────────────────────────────────────────
class NoTokenTest(_GlassesTestBase):
    def test_status_route_returns_200_without_authorization(self):
        api = _FakeApi()
        glasses.reset_for_tests(api)
        _seed_bot()
        app = glasses.create_app()
        fn = app.get_routes["/api/glasses/status"]
        resp = fn()          # no request object, no auth header
        self.assertEqual(resp.status_code, 200)
        self.assertIn("bots", resp.body)


# ── 4.3 bounded wall-clock ───────────────────────────────────────────────────
class BoundedWallClockTest(_GlassesTestBase):
    def test_hanging_mod_answers_under_one_second_with_stale_and_up_false(self):
        api = _FakeApi()
        glasses.reset_for_tests(api)
        _seed_bot()
        # Warm the cache: one good call makes a "last good" value exist.
        glasses._clock = lambda: 1000.0
        first = glasses.build_payload(api, shared_state.snapshot(), 1000.0)
        self.assertTrue(first["server"]["up"])
        # Now the mod hangs; the TTL has expired (31 s later).
        api.hang["status"] = 5.0
        api.hang["players"] = 5.0
        glasses._clock = lambda: 1031.0
        t0 = time.monotonic()
        second = glasses.build_payload(api, shared_state.snapshot(), 1031.0)
        elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 1.0, f"took {elapsed:.2f}s")
        self.assertFalse(second["server"]["up"])
        self.assertIsInstance(second["age_s"], (int, float))

    def test_cold_cache_with_slow_mod_also_under_one_second(self):
        api = _FakeApi()
        glasses.reset_for_tests(api)
        _seed_bot(glasses_inventory={"inventory": [], "inventory_ok": False,
                                     "inventory_ts": None})
        api.hang["status"] = 5.0
        api.hang["players"] = 5.0
        glasses._clock = lambda: 2000.0
        t0 = time.monotonic()
        out = glasses.build_payload(api, shared_state.snapshot(), 2000.0)
        elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 1.0, f"took {elapsed:.2f}s")
        self.assertFalse(out["server"]["up"])
        self.assertIsNone(out["age_s"])   # no read has ever succeeded


# ── 4.4 view_text cap ────────────────────────────────────────────────────────
class ViewTextCappedTest(_GlassesTestBase):
    def test_view_text_at_most_300_and_identical_twice(self):
        api = _FakeApi()
        glasses.reset_for_tests(api)
        long_task = "Walk to the far hill and dig. " + ("x" * 500)
        _seed_bot(plan={"instruction": long_task, "steps": ["a"], "step_idx": 0})
        glasses._clock = lambda: 3000.0
        a = glasses.build_payload(api, shared_state.snapshot(), 3000.0)
        b = glasses.build_payload(api, shared_state.snapshot(), 3000.0)
        va = a["bots"][0]["view_text"]
        vb = b["bots"][0]["view_text"]
        self.assertLessEqual(len(va), 300)
        self.assertEqual(va, vb)
        self.assertTrue(va.startswith("Walk to the far hill and dig."))

    def test_answer_preserved_whole(self):
        bot = {"task": "Mine three stone blocks . Then return home",
               "inventory": [], "sees": {}}
        text = glasses._view_text(bot, "server up, 0 player(s), 1 bot(s)", "")
        self.assertTrue(text.startswith("Mine three stone blocks . Then return home"))


# ── 4.5 state derived ────────────────────────────────────────────────────────
class StateDerivedTest(_GlassesTestBase):
    def test_busy_when_plan_active_idle_otherwise(self):
        api = _FakeApi()
        glasses.reset_for_tests(api)
        glasses._clock = lambda: 4000.0
        _seed_bot("Busy", plan={"instruction": "Mine", "steps": ["MINE"], "step_idx": 0})
        _seed_bot("Idle", plan={"instruction": "", "steps": [], "step_idx": 0})
        out = glasses.build_payload(api, shared_state.snapshot(), 4000.0)
        states = {b["name"]: b["state"] for b in out["bots"]}
        self.assertEqual(states["Busy"], "busy")
        self.assertEqual(states["Idle"], "idle")


# ── 4.6 since survives until restart only ────────────────────────────────────
class SinceTest(_GlassesTestBase):
    def test_since_null_after_restart(self):
        api = _FakeApi()
        glasses.reset_for_tests(api)
        glasses._clock = lambda: 5000.0
        # snapshot written without a since (fresh process)
        _seed_bot(since=None)
        out = glasses.build_payload(api, shared_state.snapshot(), 5000.0)
        self.assertIsNone(out["bots"][0]["since"])

    def test_since_update_stamps_only_on_change(self):
        s, prev = glasses.since_update(None, "", "Mine stone", 100.0)
        self.assertEqual(s, 100.0)
        self.assertEqual(prev, "Mine stone")
        s2, prev2 = glasses.since_update(s, prev, "Mine stone", 200.0)
        self.assertEqual(s2, 100.0)    # unchanged
        s3, _ = glasses.since_update(s2, prev2, "Dig dirt", 300.0)
        self.assertEqual(s3, 300.0)   # changed


# ── 4.7 empty bot list ───────────────────────────────────────────────────────
class EmptyBotsTest(_GlassesTestBase):
    def test_no_bots_returns_200_with_empty_bots(self):
        api = _FakeApi()
        glasses.reset_for_tests(api)
        glasses._clock = lambda: 6000.0
        out = glasses.build_payload(api, shared_state.snapshot(), 6000.0)
        self.assertEqual(out["bots"], [])
        self.assertIn("status_line", out)
        # with no bots, no status read is issued; only players
        self.assertEqual(api.count("status"), 0)


# ── 4.8 mod unreachable ──────────────────────────────────────────────────────
class ModUnreachableTest(_GlassesTestBase):
    def test_unreachable_mod_gives_up_false_not_500(self):
        api = _FakeApi()
        api.fail = {"status", "players"}
        glasses.reset_for_tests(api)
        glasses._clock = lambda: 7000.0
        _seed_bot(glasses_inventory={"inventory": [], "inventory_ok": False,
                                     "inventory_ts": None})
        out = glasses.build_payload(api, shared_state.snapshot(), 7000.0)
        self.assertFalse(out["server"]["up"])
        self.assertIsNone(out["age_s"])


# ── 4.9 cache + inventory ownership ──────────────────────────────────────────
class CacheAndInventoryTest(_GlassesTestBase):
    def test_two_calls_inside_ttl_share_one_status_read(self):
        api = _FakeApi()
        glasses.reset_for_tests(api)
        now = [10000.0]
        glasses._clock = lambda: now[0]
        _seed_bot()
        glasses.build_payload(api, shared_state.snapshot(), now[0])
        self.assertEqual(api.count("status"), 1)
        now[0] += 10.0
        glasses.build_payload(api, shared_state.snapshot(), now[0])
        self.assertEqual(api.count("status"), 1)   # cached

    def test_after_ttl_status_is_read_again(self):
        api = _FakeApi()
        glasses.reset_for_tests(api)
        now = [11000.0]
        glasses._clock = lambda: now[0]
        _seed_bot()
        glasses.build_payload(api, shared_state.snapshot(), now[0])
        now[0] += 31.0
        glasses.build_payload(api, shared_state.snapshot(), now[0])
        self.assertEqual(api.count("status"), 2)

    def test_failure_not_cached_as_value(self):
        api = _FakeApi()
        glasses.reset_for_tests(api)
        now = [12000.0]
        glasses._clock = lambda: now[0]
        _seed_bot()
        glasses.build_payload(api, shared_state.snapshot(), now[0])  # success
        now[0] += 31.0
        api.fail = {"status"}
        out = glasses.build_payload(api, shared_state.snapshot(), now[0])
        self.assertFalse(out["server"]["up"])
        # next call outside TTL retries -> status called again
        now[0] += 1.0
        glasses.build_payload(api, shared_state.snapshot(), now[0])
        self.assertEqual(api.count("status"), 3)

    def test_endpoint_makes_no_inventory_or_blocks_reads(self):
        api = _FakeApi()
        glasses.reset_for_tests(api)
        glasses._clock = lambda: 13000.0
        _seed_bot()
        out = glasses.build_payload(api, shared_state.snapshot(), 13000.0)
        self.assertEqual(api.count("inventory"), 0)
        self.assertEqual(api.count("effective_inventory"), 0)
        self.assertEqual(api.count("blocks"), 0)
        # the pushed snapshot value is served
        inv = out["bots"][0]["inventory"]
        self.assertEqual(inv, [{"item": "minecraft:cobblestone", "count": 12}])
        self.assertTrue(out["bots"][0]["inventory_ok"])

    def test_failed_tick_push_keeps_last_good_list_flag_false(self):
        """Owner A: tick pushes last good list with inventory_ok false."""
        api = _FakeApi()
        glasses.reset_for_tests(api)
        glasses._clock = lambda: 14000.0
        _seed_bot("Bot", glasses_inventory={
            "inventory": [{"item": "minecraft:stone", "count": 5}],
            "inventory_ok": False,
            "inventory_ts": 10000.0,          # last success 4000 s ago
        })
        out = glasses.build_payload(api, shared_state.snapshot(), 14000.0)
        bot = out["bots"][0]
        self.assertEqual(bot["inventory"], [{"item": "minecraft:stone", "count": 5}])
        self.assertFalse(bot["inventory_ok"])
        self.assertFalse(out["inventory_ok"])
        self.assertGreater(out["age_s"], glasses.TTL_S)

    def test_no_success_yet_is_empty_inventory_ok_false_age_null(self):
        api = _FakeApi()
        glasses.reset_for_tests(api)
        glasses._clock = lambda: 15000.0
        _seed_bot("Bot", glasses_inventory={
            "inventory": [], "inventory_ok": False, "inventory_ts": None})
        # server read fails too -> nothing has ever succeeded
        api.fail = {"status", "players"}
        out = glasses.build_payload(api, shared_state.snapshot(), 15000.0)
        bot = out["bots"][0]
        self.assertEqual(bot["inventory"], [])
        self.assertFalse(bot["inventory_ok"])
        self.assertIsNone(out["age_s"])

    def test_inventory_aggregate_false_when_any_bot_false(self):
        api = _FakeApi()
        glasses.reset_for_tests(api)
        glasses._clock = lambda: 16000.0
        _seed_bot("Good")
        _seed_bot("Bad", glasses_inventory={
            "inventory": [{"item": "minecraft:dirt", "count": 1}],
            "inventory_ok": False, "inventory_ts": 15500.0})
        out = glasses.build_payload(api, shared_state.snapshot(), 16000.0)
        self.assertFalse(out["inventory_ok"])
        flags = {b["name"]: b["inventory_ok"] for b in out["bots"]}
        self.assertTrue(flags["Good"])
        self.assertFalse(flags["Bad"])

    def test_strip_inventory_merges_sorts_and_namespaces(self):
        rows = [{"item": "minecraft:dirt", "count": 3, "slot": 1},
                {"item": "minecraft:stone", "count": 2, "slot": 2},
                {"item": "minecraft:dirt", "count": 4, "slot": 3}]
        out = glasses.strip_inventory(rows)
        self.assertEqual(out, [{"item": "minecraft:dirt", "count": 7},
                               {"item": "minecraft:stone", "count": 2}])

    def test_inventory_push_success_and_failure_keep_last_good(self):
        # success: stripped list, ok True, ts now
        lst, ok, ts = glasses.inventory_push(None, None, True,
                                             [{"item": "minecraft:stone", "count": 3}],
                                             1000.0)
        self.assertEqual(lst, [{"item": "minecraft:stone", "count": 3}])
        self.assertTrue(ok)
        self.assertEqual(ts, 1000.0)
        # failure after a success: last good list, ok False, ts unchanged
        lst2, ok2, ts2 = glasses.inventory_push(lst, ts, False, [], 1030.0)
        self.assertEqual(lst2, lst)
        self.assertFalse(ok2)
        self.assertEqual(ts2, 1000.0)
        # failure with no last good: [], ok False, ts None
        lst3, ok3, ts3 = glasses.inventory_push(None, None, False, [], 1060.0)
        self.assertEqual(lst3, [])
        self.assertFalse(ok3)
        self.assertIsNone(ts3)


# ── 4.10 sees.blocks from observe data ──────────────────────────────────────
# ── 6. payload bound ─────────────────────────────────────────────────────────
class PayloadBoundTest(_GlassesTestBase):
    def _crowded_bot(self, i):
        """60+ mobs (50 of one type), 200 retained blocks, 40 players,
        40 carried items, a 1000-char task."""
        entities = [{"type": "zombie", "name": "Zombie"} for _ in range(50)]
        entities += [{"type": "skeleton", "name": "Skeleton"} for _ in range(6)]
        entities += [{"type": t, "name": t.title()} for t in (
            "creeper", "spider", "enderman", "witch", "slime", "drowned",
            "husk", "phantom")]
        blocks = ([{"id": f"minecraft:stone", "block": "Stone"}] * 120
                  + [{"id": f"minecraft:block_{j}", "block": f"Block {j}"}
                     for j in range(80) for _ in range(1)])
        inv = [{"item": f"minecraft:item_{j:02d}", "count": 40 - j}
               for j in range(40)]
        return {"entities": entities, "blocks": blocks,
                "glasses_inventory": {"inventory": inv, "inventory_ok": True,
                                      "inventory_ts": 3000.0},
                "plan": {"instruction": ("Dig a very long tunnel " * 50)[:1000],
                         "steps": ["a"], "step_idx": 0}}

    def test_crowded_snapshot_stays_under_the_size_bound(self):
        import json
        api = _FakeApi()
        api._players = [f"Player{i:02d}" for i in range(40)]
        glasses.reset_for_tests(api)
        for i in range(5):
            bot = self._crowded_bot(i)
            _seed_bot(f"Bot{i}", entities=bot["entities"],
                      sees_blocks=bot["blocks"],
                      glasses_inventory=bot["glasses_inventory"],
                      plan=bot["plan"])
        glasses._clock = lambda: 3000.0
        out = glasses.build_payload(api, shared_state.snapshot(), 3000.0)
        body = json.dumps(out, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        self.assertLessEqual(len(body), 16384)
        self.assertEqual(len(out["bots"]), 5)
        self.assertLessEqual(len(out["server"]["players"]), 5)
        self.assertEqual(out["server"]["players"],
                         sorted(out["server"]["players"]))
        self.assertEqual(out["server"]["players"],
                         [f"Player{i:02d}" for i in range(5)])
        for b in out["bots"]:
            self.assertLessEqual(len(b["sees"]["mobs"]), 5)
            self.assertLessEqual(len(b["sees"]["blocks"]), 5)
            self.assertLessEqual(len(b["sees"]["players"]), 5)
            self.assertEqual(b["sees"]["players"], out["server"]["players"])
            self.assertLessEqual(len(b["inventory"]), 16)
            self.assertLessEqual(len(b["task"]), 200)
            self.assertLessEqual(len(b["view_text"]), 300)
            self.assertTrue(b["task"].startswith("Dig a very long tunnel"))
            # top of the caps: mobs by count then type, blocks by count,
            # inventory by count then item
            self.assertEqual(b["sees"]["mobs"][0], {"type": "zombie", "count": 50})
            self.assertEqual(b["sees"]["mobs"][1], {"type": "skeleton", "count": 6})
            self.assertEqual(len(b["sees"]["mobs"]), 5)
            self.assertEqual(b["sees"]["blocks"][0],
                             {"block": "minecraft:stone", "count": 120})
            self.assertEqual(b["inventory"][0],
                             {"item": "minecraft:item_00", "count": 40})
            self.assertEqual(b["inventory"][-1],
                             {"item": "minecraft:item_15", "count": 25})

    def test_mobs_grouped_by_type_with_count_top_5_sorted(self):
        entities = ([{"type": "zombie", "name": f"Z{i}"} for i in range(50)]
                    + [{"type": "skeleton", "name": "Sk"} for _ in range(3)]
                    + [{"type": "creeper", "name": "Cr"} for _ in range(3)]
                    + [{"type": "spider", "name": "Sp"}, {"type": "witch", "name": "Wi"},
                       {"type": "slime", "name": "Sl"}, {"type": "husk", "name": "Hu"}]
                    + [{"type": "item", "name": "Stick"}, {"type": "player", "name": "Ann"}])
        out = glasses._mobs(entities)
        self.assertEqual(out, [
            {"type": "zombie", "count": 50},
            {"type": "creeper", "count": 3},
            {"type": "skeleton", "count": 3},
            {"type": "husk", "count": 1},
            {"type": "slime", "count": 1},
        ])
        for row in out:
            self.assertEqual(sorted(row), ["count", "type"])
        self.assertEqual(out, glasses._mobs(entities))   # deterministic
        self.assertEqual(glasses._mobs(
            [{"type": "zombie", "name": "Z"} for _ in range(50)]
            + [{"type": "skeleton", "name": "Sk"} for _ in range(3)]), [
            {"type": "zombie", "count": 50}, {"type": "skeleton", "count": 3}])

    def test_unbounded_lists_are_capped_not_truncated_silently(self):
        # 40 distinct mob types, 40 distinct items, 40 players -> top caps,
        # stable order, and the caps are global maxima (nothing lifts them).
        api = _FakeApi()
        api._players = [f"P{i:02d}" for i in range(40)]
        glasses.reset_for_tests(api)
        _seed_bot("Bot", entities=[{"type": f"mob{i:02d}", "name": "x"}
                                   for i in range(40)],
                  glasses_inventory={"inventory": [
                      {"item": f"minecraft:i{j:02d}", "count": 40 - j}
                      for j in range(40)], "inventory_ok": True,
                      "inventory_ts": 3000.0},
                  plan={"instruction": "t" * 500, "steps": ["a"], "step_idx": 0})
        glasses._clock = lambda: 3000.0
        out = glasses.build_payload(api, shared_state.snapshot(), 3000.0)
        self.assertEqual(glasses.MOBS_TOP_N, 5)
        self.assertEqual(glasses.BLOCKS_TOP_N, 5)
        self.assertEqual(glasses.PLAYERS_TOP_N, 5)
        self.assertEqual(glasses.INVENTORY_TOP_N, 16)
        self.assertEqual(glasses.TASK_CAP, 200)
        bot = out["bots"][0]
        self.assertEqual(len(bot["sees"]["mobs"]), 5)
        self.assertEqual([m["type"] for m in bot["sees"]["mobs"]],
                         [f"mob{i:02d}" for i in range(5)])
        self.assertEqual(len(bot["inventory"]), 16)
        self.assertEqual(bot["inventory"][0]["item"], "minecraft:i00")
        self.assertEqual(len(out["server"]["players"]), 5)
        self.assertEqual(len(bot["task"]), 200)
        again = glasses.build_payload(api, shared_state.snapshot(), 3000.0)
        self.assertEqual(json.dumps(out, sort_keys=True),
                         json.dumps(again, sort_keys=True))


class SeesBlocksTest(_GlassesTestBase):
    def test_blocks_come_from_observe_without_a_blocks_call(self):
        api = _FakeApi()
        glasses.reset_for_tests(api)
        glasses._clock = lambda: 17000.0
        _seed_bot()
        out = glasses.build_payload(api, shared_state.snapshot(), 17000.0)
        self.assertEqual(api.count("blocks"), 0)
        blocks = out["bots"][0]["sees"]["blocks"]
        self.assertEqual(blocks[0], {"block": "minecraft:stone", "count": 2})
        self.assertEqual(blocks[1], {"block": "minecraft:oak_log", "count": 1})


# ── 4.11 no benchmark, no actions ────────────────────────────────────────────
class NoForbiddenFieldsTest(_GlassesTestBase):
    def test_no_benchmark_no_actions(self):
        api = _FakeApi()
        glasses.reset_for_tests(api)
        glasses._clock = lambda: 18000.0
        _seed_bot()
        out = glasses.build_payload(api, shared_state.snapshot(), 18000.0)
        body = json.dumps(out)
        self.assertNotIn("benchmark", body)
        self.assertNotIn("actions", body)
        self.assertNotIn("map_png_url", body)
        self.assertNotIn("containers", body)


# ── 4.9 observe-tick push (owner A): drives the real BotRunner._observe ─────
class ObserveTickPushTest(_GlassesTestBase):
    """A failed inventory read pushes inventory_ok False, never [] over last good.

    The glasses suite otherwise tests the helpers; this drives the real
    BotRunner._observe so the tick->push wiring is pinned (reviewer M4)."""

    def _runner(self):
        # agent.py imports psycopg2 at module scope; stub it (same pattern as
        # test_code_time.py) so the real agent module loads on this box.
        for m in ("psycopg2", "psycopg2.extras"):
            if m not in sys.modules:
                sys.modules[m] = _StubModule(m)
        sys.modules["psycopg2"].extras = sys.modules["psycopg2.extras"]
        import agent as agent_mod
        self._agent_mod = agent_mod
        self._saved_api = agent_mod.api
        self._saved_shared = agent_mod.shared_state
        runner = agent_mod.BotRunner({"name": "TickBot", "model": "m", "specializations": []})
        self._runner_obj = runner
        return agent_mod, runner

    def setUp(self):
        super().setUp()
        self._agent_mod = None
        self._saved_api = None
        self._saved_shared = None

    def tearDown(self):
        if self._agent_mod is not None:
            self._agent_mod.api = self._saved_api
            self._agent_mod.shared_state = self._saved_shared
        super().tearDown()

    def _fake_agent_api(self, fail_inventory=None):
        state = {"inv_fail": fail_inventory is not None, "inv_calls": 0}

        class _A:
            @staticmethod
            def status(name):
                return {"position": {"x": 1.0, "y": 64.0, "z": 2.0},
                        "dimension": "minecraft:overworld", "day_time": 15000}

            @staticmethod
            def inventory(name):
                state["inv_calls"] += 1
                if state["inv_fail"]:
                    raise RuntimeError("mod read failed")
                return {"inventory": [
                    {"slot": 1, "item": "minecraft:stone", "count": 3, "display_name": "Stone"},
                    {"slot": 2, "item": "minecraft:cobblestone", "count": 10, "display_name": "Cobblestone"},
                ]}

            @staticmethod
            def entities(name, radius=24.0):
                return {"entities": []}

            @staticmethod
            def blocks(name, radius=8):
                return {"blocks": [{"block": "Oak Log", "id": "minecraft:oak_log",
                                    "position": {"x": 2.0, "y": 64.0, "z": 2.0}}]}

            @staticmethod
            def actions(name):
                return {"current": None}

            @staticmethod
            def surface_scan(name, radius=12):
                return {}
        return _A, state

    def test_failed_inventory_tick_pushes_ok_false_and_keeps_last_good(self):
        agent_mod, runner = self._runner()
        fake, state = self._fake_agent_api(fail_inventory=True)
        agent_mod.api = fake
        # Use the real shared state so snapshot() is the pushed entry.
        runner._observe()
        snap = self._agent_mod.shared_state.snapshot()["bots"]["TickBot"]
        g = snap["glasses_inventory"]
        # first tick: read failed, nothing good yet -> [] ok False ts None
        self.assertFalse(g["inventory_ok"])
        self.assertEqual(g["inventory"], [])
        self.assertIsNone(g["inventory_ts"])

        # second tick: read succeeds -> stripped list, ok True, ts set
        state["inv_fail"] = False
        runner._observe()
        snap = self._agent_mod.shared_state.snapshot()["bots"]["TickBot"]
        g = snap["glasses_inventory"]
        self.assertTrue(g["inventory_ok"])
        self.assertEqual(g["inventory"], [
            {"item": "minecraft:cobblestone", "count": 10},
            {"item": "minecraft:stone", "count": 3},
        ])
        self.assertIsNotNone(g["inventory_ts"])
        good_ts = g["inventory_ts"]

        # third tick: read fails again -> last good list kept, ok False, ts same
        state["inv_fail"] = True
        runner._observe()
        snap = self._agent_mod.shared_state.snapshot()["bots"]["TickBot"]
        g = snap["glasses_inventory"]
        self.assertFalse(g["inventory_ok"])
        self.assertEqual(g["inventory"], [
            {"item": "minecraft:cobblestone", "count": 10},
            {"item": "minecraft:stone", "count": 3},
        ])
        self.assertEqual(g["inventory_ts"], good_ts)

        # the endpoint serves the pushed triple without calling api.inventory
        before = state["inv_calls"]
        out = glasses.build_payload(fake, self._agent_mod.shared_state.snapshot(), time.time())
        b = out["bots"][0]
        self.assertFalse(b["inventory_ok"])
        self.assertEqual(b["inventory"], [
            {"item": "minecraft:cobblestone", "count": 10},
            {"item": "minecraft:stone", "count": 3},
        ])
        self.assertEqual(state["inv_calls"], before)


if __name__ == "__main__":
    unittest.main()


class PlayersSortThenCapTest(_GlassesTestBase):
    """Unsorted player names: the cap keeps the first 5 of the SORTED list.

    Both fixtures above feed pre-sorted names, so dropping sorted() from
    _cap_players survived them (reviewer M6). This fixture is unsorted.
    """

    def test_unsorted_players_are_sorted_before_the_cap(self):
        api = _FakeApi()
        api._players = ["Zed", "Alice", "Mallory", "Bob", "Eve", "Trudy"]
        glasses.reset_for_tests(api)
        _seed_bot("Bot", plan={"instruction": "idle", "steps": ["idle"],
                               "step_idx": 0})
        glasses._clock = lambda: 3000.0
        out = glasses.build_payload(api, shared_state.snapshot(), 3000.0)
        self.assertEqual(out["server"]["players"],
                         ["Alice", "Bob", "Eve", "Mallory", "Trudy"])
        self.assertEqual(out["bots"][0]["sees"]["players"],
                         ["Alice", "Bob", "Eve", "Mallory", "Trudy"])
        self.assertNotIn("Zed", out["server"]["players"])

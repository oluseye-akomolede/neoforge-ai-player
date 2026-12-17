"""container-registry-ids: one physical container holds one immutable positive id.

Covers the Python half of openspec/changes/container-registry-ids:

  * ContainerDB.register takes an explicit id, never returns -1, returns None on
    failure and leaves _cache untouched; the SERIAL default insert is never used.
  * The discovery block in agent.py (extracted from source, not a copy) POSTs
    /containers WITHOUT an id, inserts the returned id explicitly, and logs
    "Discovered ... -> #<id>" only when the insert succeeded.
  * The one-minter restart flow: DB holds id 2 -> sync_to_mod raises the mod's
    nextId to 3 -> the first discovery gets 3 (no collision, no retry turn).
  * A failed insert leaves no _cache entry and no log; the next tick's POST
    returns the same already-minted id and the insert retries under it.
  * A second discovery at an occupied position keeps the first id.
  * A soft-deleted row does not shadow a new container.
  * A DB id held by another position is a failed explicit insert (None).
"""

import ast
import contextlib
import io
import os
import sys
import types
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

try:
    import psycopg2  # noqa: F401
except ImportError:
    # No driver in the unit-test env; container_db only needs the names at import time.
    sys.modules["psycopg2"] = types.ModuleType("psycopg2")
    sys.modules["psycopg2.extras"] = types.ModuleType("psycopg2.extras")

import container_db  # noqa: E402


# ---- fake Postgres (same SQL shapes the real code issues) ------------------

class FakeCursor:
    def __init__(self, db, dict_rows=False):
        self.db = db
        self.dict_rows = dict_rows
        self.rowcount = 0
        self._rows = []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=()):
        q = " ".join(sql.split())
        if q.startswith("CREATE TABLE IF NOT EXISTS container_registry"):
            return
        if q.startswith("INSERT INTO container_registry (id, x, y, z, dimension, placed_by, created_at)"):
            if self.db.fail_insert:
                raise RuntimeError("simulated insert failure")
            if len(params) == 6:
                cid, x, y, z, dim, by = params
                created = int(__import__("time").time())
            else:
                cid, x, y, z, dim, by, created = params
            if cid in self.db.rows:
                self.rowcount = 0
            else:
                self.db.rows[cid] = {"x": x, "y": y, "z": z, "dimension": dim,
                                     "placed_by": by, "created_at": created, "removed": False}
                self.rowcount = 1
        elif q.startswith("INSERT INTO container_registry (x, y, z, dimension, placed_by, created_at)"):
            raise AssertionError("SERIAL-default insert must never run at runtime: " + q)
        elif q.startswith("SELECT x, y, z, dimension, removed FROM container_registry WHERE id = %s"):
            row = self.db.rows.get(int(params[0]))
            self._rows = [(row["x"], row["y"], row["z"], row["dimension"], row["removed"])] if row else []
        elif q.startswith("SELECT id, x, y, z, dimension, placed_by FROM container_registry WHERE NOT removed"):
            self._rows = []
            for cid, r in self.db.rows.items():
                if not r["removed"]:
                    self._rows.append({"id": cid, "x": r["x"], "y": r["y"], "z": r["z"],
                                       "dimension": r["dimension"], "placed_by": r["placed_by"]}
                                      if self.dict_rows else
                                      (cid, r["x"], r["y"], r["z"], r["dimension"], r["placed_by"]))
        elif q.startswith("UPDATE container_registry SET removed = TRUE WHERE id = %s"):
            if int(params[0]) in self.db.rows:
                self.db.rows[int(params[0])]["removed"] = True
                self.rowcount = 1
        else:
            raise AssertionError("unexpected SQL: " + q)

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)


class FakeConn:
    def __init__(self, db):
        self.db = db
        self.closed = 0
        self.autocommit = False

    def cursor(self, cursor_factory=None):
        return FakeCursor(self.db, dict_rows=cursor_factory is not None)


class FakePG:
    def __init__(self):
        self.rows = {}
        self.fail_insert = False
        self.fail_connect = False

    def connect(self, dsn):
        if self.fail_connect:
            raise RuntimeError("connection refused")
        return FakeConn(self)

    def DictCursor(self):
        return object


def make_db(pg, api_obj=None):
    """A real ContainerDB over the fake Postgres (psycopg2 patched at module level)."""
    container_db.psycopg2 = types.SimpleNamespace(
        connect=pg.connect, extras=types.SimpleNamespace(DictCursor=pg.DictCursor()))
    if api_obj is not None:
        # container_db.sync_to_mod posts through the module-level `api` name.
        container_db.api = api_obj
    cdb = container_db.ContainerDB("dsn")
    cdb.connect()
    return cdb


# ---- fake mod registry, mirroring ContainerRegistry.java -------------------

class FakeModRegistry:
    def __init__(self, next_id=1):
        self.entries = {}
        self.next_id = next_id

    def register(self, x, y, z, dim, by="unknown"):
        for cid, e in self.entries.items():
            if e[:4] == (x, y, z, dim):
                return cid
        cid = self.next_id
        self.next_id += 1
        self.entries[cid] = (x, y, z, dim, by)
        return cid

    def register_with_id(self, cid, x, y, z, dim, by="unknown"):
        if cid <= 0:
            return
        for e in self.entries.values():
            if e[:4] == (x, y, z, dim):
                self.next_id = max(self.next_id, cid + 1)
                return
        if cid in self.entries:
            return
        self.entries[cid] = (x, y, z, dim, by)
        self.next_id = max(self.next_id, cid + 1)


class FakeApi:
    def __init__(self, mod):
        self.mod = mod
        self.posts = []
        self.found = []

    def raw_post(self, path, data):
        assert path == "/containers", path
        self.posts.append(dict(data))
        if "id" in data:
            cid = data["id"]
            if cid <= 0:
                return {"error": "id must be a positive integer"}
            self.mod.register_with_id(cid, data["x"], data["y"], data["z"], data["dimension"], data.get("placed_by", "unknown"))
            e = self.mod.entries.get(cid)
            if e is None or e[:4] != (data["x"], data["y"], data["z"], data["dimension"]):
                return {"error": "id already held by another position", "id": cid}
            return {"status": "registered", "id": cid}
        return {"status": "registered", "id": self.mod.register(data["x"], data["y"], data["z"], data["dimension"], data.get("placed_by", "unknown"))}

    def raw_get(self, path):
        assert path == "/containers", path
        return {"containers": [{"id": cid, "x": e[0], "y": e[1], "z": e[2], "dimension": e[3],
                                "placed_by": e[4], "block": "chest"} for cid, e in self.mod.entries.items()]}

    def nearby_containers(self, name, radius=8):
        return {"containers": [{"x": x, "y": y, "z": z, "block": "chest"} for (x, y, z) in self.found],
                "dimension": "minecraft:overworld"}


# ---- the real discovery block, read from agent.py --------------------------

def _discovery_source():
    src = open(os.path.join(HERE, "agent.py"), encoding="utf-8").read()
    tree = ast.parse(src)
    # Find the `if _container_db:` block that calls nearby_containers.
    for node in ast.walk(tree):
        if isinstance(node, ast.If) and isinstance(node.test, ast.Name) and node.test.id == "_container_db":
            seg = ast.get_source_segment(src, node)
            if seg and "nearby_containers" in seg:
                return seg
    raise AssertionError("agent.py: discovery block (_container_db + nearby_containers) not found")


DISCOVERY_SRC = _discovery_source()


def run_discovery_tick(api, cdb, name="bot", found=()):
    """Execute the real discovery block against fakes."""
    api.found = list(found)
    shared = types.SimpleNamespace(events=[], push_event=lambda e: shared.events.append(e))
    terr = types.SimpleNamespace(store_scan=lambda *a, **k: None)
    ns = {
        "api": api, "_container_db": cdb, "shared_state": shared, "_terrain": terr,
        "self": types.SimpleNamespace(name=name),
        "_terrain_tick": 0, "print": print, "isinstance": isinstance, "str": str,
    }
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        exec(compile(DISCOVERY_SRC, "<agent.py discovery block>", "exec"), ns)  # noqa: S102
    return buf.getvalue(), shared.events


# ---- tests -----------------------------------------------------------------

class ContainerDBRegisterTest(unittest.TestCase):
    def setUp(self):
        self.pg = FakePG()
        self.cdb = make_db(self.pg)
        container_db.psycopg2 = types.SimpleNamespace(connect=self.pg.connect,
                                                      extras=types.SimpleNamespace(DictCursor=self.pg.DictCursor()))

    def test_register_uses_the_explicit_id_and_caches_it(self):
        cid = self.cdb.register(0, 117, 12, "minecraft:overworld", "discovered:bot", 4)
        self.assertEqual(4, cid)
        self.assertIn(4, self.pg.rows)
        self.assertIn(4, self.cdb.get_all())
        self.assertTrue(self.cdb.exists_at(0, 117, 12, "minecraft:overworld"))

    def test_register_returns_none_on_a_failed_insert_and_never_minus_one(self):
        self.pg.fail_insert = True
        cid = self.cdb.register(0, 117, 12, "minecraft:overworld", "discovered:bot", 4)
        self.assertIsNone(cid)
        self.assertEqual({}, self.cdb.get_all(), "no _cache entry after a failed insert")
        self.assertNotIn(-1, self.cdb.get_all())

    def test_register_rejects_non_positive_and_non_integer_ids(self):
        for bad in (None, 0, -1, "abc", False):
            self.assertIsNone(self.cdb.register(0, 117, 12, "minecraft:overworld", "x", bad), repr(bad))
        self.assertEqual({}, self.cdb.get_all())
        self.assertEqual({}, self.pg.rows)

    def test_register_conflicting_id_at_another_position_is_none_and_keeps_the_row(self):
        self.pg.rows[4] = {"x": 1, "y": 117, "z": 12, "dimension": "minecraft:overworld",
                           "placed_by": "x", "created_at": 1, "removed": False}
        self.assertIsNone(self.cdb.register(0, 117, 12, "minecraft:overworld", "d", 4))
        self.assertEqual((1, 117, 12), (self.pg.rows[4]["x"], self.pg.rows[4]["y"], self.pg.rows[4]["z"]))
        self.assertEqual({}, self.cdb.get_all())

    def test_register_same_id_same_position_is_idempotent(self):
        self.assertEqual(4, self.cdb.register(0, 117, 12, "minecraft:overworld", "d", 4))
        self.assertEqual(4, self.cdb.register(0, 117, 12, "minecraft:overworld", "d", 4))
        self.assertEqual(1, len(self.pg.rows))

    def test_register_same_id_other_position_is_none(self):
        self.assertEqual(4, self.cdb.register(0, 117, 12, "minecraft:overworld", "d", 4))
        self.assertIsNone(self.cdb.register(0, 117, 14, "minecraft:overworld", "d", 4))

    def test_soft_deleted_row_does_not_shadow_a_new_container(self):
        self.pg.rows[3] = {"x": 0, "y": 117, "z": 12, "dimension": "minecraft:overworld",
                           "placed_by": "old", "created_at": 1, "removed": True}
        self.cdb._load_cache()
        self.assertFalse(self.cdb.exists_at(0, 117, 12, "minecraft:overworld"))
        cid = self.cdb.register(0, 117, 12, "minecraft:overworld", "discovered:bot", 4)
        self.assertEqual(4, cid)
        self.assertTrue(self.cdb.exists_at(0, 117, 12, "minecraft:overworld"))
        self.assertTrue(self.pg.rows[3]["removed"], "the removed row stays removed")


class DiscoveryFlowTest(unittest.TestCase):
    def setUp(self):
        self.pg = FakePG()
        self.mod = FakeModRegistry()
        self.api = FakeApi(self.mod)
        self.cdb = make_db(self.pg, api_obj=self.api)
        container_db.psycopg2 = types.SimpleNamespace(connect=self.pg.connect,
                                                      extras=types.SimpleNamespace(DictCursor=self.pg.DictCursor()))

    def test_discovery_posts_without_an_id_and_inserts_the_mod_minted_id(self):
        self.api.found = []
        out, events = run_discovery_tick(self.api, self.cdb, found=[(0, 117, 12)])
        self.assertEqual("-" in out and "Traceback" in out, False)
        self.assertEqual(1, len(self.api.posts))
        self.assertNotIn("id", self.api.posts[0], "discovery must POST without an id")
        self.assertEqual(1, self.mod.next_id - 1, "the mod minted once")
        self.assertIn(1, self.pg.rows, "the returned id was inserted explicitly")
        self.assertIn("Discovered", out)
        self.assertIn("-> #1", out)
        self.assertEqual(1, len(events))

    def test_one_minter_restart_flow_db_id_2_then_sync_then_discovery_gets_3(self):
        """DB holds id 2 -> startup sync_to_mod raises the mod's nextId to 3 ->
        the first discovery of a new barrel gets 3, no collision."""
        self.pg.rows[2] = {"x": 1, "y": 117, "z": 12, "dimension": "minecraft:overworld",
                           "placed_by": "old", "created_at": 1, "removed": False}
        self.cdb._load_cache()
        self.cdb.sync_to_mod()
        self.assertIn(2, self.mod.entries, "startup sync posted the DB row")
        self.assertEqual(3, self.mod.next_id, "the mod's nextId is above the DB max")
        self.api.found = []
        out, _ = run_discovery_tick(self.api, self.cdb, found=[(0, 117, 12)])
        self.assertIn("-> #3", out)
        self.assertIn(3, self.pg.rows)
        self.assertEqual(2, len(self.pg.rows))

    def test_failed_insert_leaves_no_cache_or_log_and_next_tick_retries_under_the_same_id(self):
        self.pg.fail_insert = True
        out, events = run_discovery_tick(self.api, self.cdb, found=[(0, 117, 12)])
        self.assertNotIn("Discovered", out, "a failed insert must not log a discovery")
        self.assertEqual([], events)
        self.assertEqual({}, self.cdb.get_all())
        self.assertEqual(1, len(self.mod.entries), "the mod minted id 1 once")
        # The row is now healthy; the next tick's id-less POST returns the same id.
        self.pg.fail_insert = False
        out2, events2 = run_discovery_tick(self.api, self.cdb, found=[(0, 117, 12)])
        self.assertIn("-> #1", out2)
        self.assertIn(1, self.pg.rows)
        self.assertNotIn("id", self.api.posts[-1])
        self.assertEqual(1, len(self.mod.entries), "the mod did not mint a second id")

    def test_second_discovery_at_an_occupied_position_keeps_the_first_id(self):
        run_discovery_tick(self.api, self.cdb, found=[(0, 117, 12)])
        out, _ = run_discovery_tick(self.api, self.cdb, found=[(0, 117, 12)])
        self.assertNotIn("Discovered", out, "an occupied position is already in _cache; nothing posted")
        self.assertEqual(1, len(self.mod.entries))
        self.assertEqual(1, len(self.pg.rows))

    def test_two_barrels_share_one_counter_no_conflict(self):
        """Mod mints 4 for the first discovery, 5 for the second: no conflict, both rows."""
        self.mod.next_id = 4
        out, _ = run_discovery_tick(self.api, self.cdb, found=[(0, 117, 12), (0, 117, 14)])
        self.assertIn("-> #4", out)
        self.assertIn("-> #5", out)
        self.assertEqual({4, 5}, set(self.pg.rows))
        self.assertEqual(2, len(self.mod.entries))


class FakeModIsTheRealOneMinter(unittest.TestCase):
    """The fake registry and the Java ContainerRegistry must agree on the rules
    the spec fixes: register keeps an occupied id; registerWithId keeps the first
    id at an occupied position and refuses an id held elsewhere."""

    def test_fake_mod_rules(self):
        m = FakeModRegistry()
        a = m.register(0, 0, 0, "ow")
        self.assertEqual(a, m.register(0, 0, 0, "ow"))
        self.assertEqual(2, m.register(1, 0, 0, "ow"))
        m.register_with_id(9, 2, 0, 0, "ow")
        m.register_with_id(5, 2, 0, 0, "ow")  # occupied position: first id wins
        self.assertEqual((2, 0, 0), m.entries[9][:3])
        self.assertNotIn(5, m.entries)
        m.register_with_id(9, 3, 0, 0, "ow")  # id held elsewhere: unchanged
        self.assertNotIn((3, 0, 0, "ow"), [e[:4] for e in m.entries.values()])


if __name__ == "__main__":
    unittest.main()

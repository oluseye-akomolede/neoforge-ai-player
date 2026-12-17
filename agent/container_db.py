"""
Container registry persistence — syncs bot-placed containers between mod and Postgres.

The mod-side ContainerRegistry is an in-memory ConcurrentHashMap.
This module persists to Postgres so data survives restarts, and syncs
the mod's registry on startup from the durable store.
"""

import threading
import psycopg2
import psycopg2.extras
import api


SCHEMA = """
CREATE TABLE IF NOT EXISTS container_registry (
    id SERIAL PRIMARY KEY,
    x INTEGER NOT NULL,
    y INTEGER NOT NULL,
    z INTEGER NOT NULL,
    dimension TEXT NOT NULL DEFAULT 'minecraft:overworld',
    placed_by TEXT NOT NULL DEFAULT 'unknown',
    created_at BIGINT DEFAULT 0,
    removed BOOLEAN DEFAULT FALSE
);
CREATE INDEX IF NOT EXISTS idx_container_dim ON container_registry(dimension) WHERE NOT removed;
"""


class ContainerDB:
    def __init__(self, pg_dsn):
        self.pg_dsn = pg_dsn
        self._conn = None
        self._lock = threading.Lock()
        self._cache = {}  # id -> {x, y, z, dimension, placed_by}

    def connect(self):
        self._conn = psycopg2.connect(self.pg_dsn)
        self._conn.autocommit = True
        with self._conn.cursor() as cur:
            cur.execute(SCHEMA)
        self._load_cache()

    def _ensure_conn(self):
        if self._conn is None or self._conn.closed:
            self._conn = psycopg2.connect(self.pg_dsn)
            self._conn.autocommit = True

    def _load_cache(self):
        with self._lock:
            try:
                self._ensure_conn()
                with self._conn.cursor(cursor_factory=psycopg2.extras.DictCursor) as cur:
                    cur.execute("SELECT id, x, y, z, dimension, placed_by FROM container_registry WHERE NOT removed")
                    self._cache = {}
                    for row in cur.fetchall():
                        self._cache[row["id"]] = {
                            "x": row["x"], "y": row["y"], "z": row["z"],
                            "dimension": row["dimension"], "placed_by": row["placed_by"],
                        }
            except Exception as e:
                print(f"[container_db] cache load error: {e}")

    def register(self, x, y, z, dimension, placed_by, container_id):
        """Record a container row under the id the mod's `register` (or a
        discovered POST) assigned — an explicit id, never the SERIAL default.

        Returns the id only when Postgres accepted the row; on any failure
        (constraint violation, connection error, anything else) returns None
        and records nothing in `_cache`. The caller must not cache or log on
        None: the id stays minted in the mod, so the next tick's POST without
        an id returns the same id and the insert is retried under it.

        An id is decided once (the mod's `register`): an id already in `_cache`
        is returned as-is without a new insert, and an id already in the DB
        (e.g. a stale-cache row) is not overwritten. A soft-deleted row at the
        same position (removed = TRUE) stays in the table but does not block a
        new row: the new row is inserted under its new id and becomes the one
        `_cache` holds for the position.
        """
        if container_id is None:
            return None
        try:
            container_id = int(container_id)
        except (TypeError, ValueError):
            return None
        if container_id <= 0:
            return None
        with self._lock:
            if container_id in self._cache:
                info = self._cache[container_id]
                if info["x"] == x and info["y"] == y and info["z"] == z and info["dimension"] == dimension:
                    return container_id
                return None
            try:
                self._ensure_conn()
                with self._conn.cursor() as cur:
                    # Explicit id; ON CONFLICT (id) DO NOTHING so an id already
                    # in the table is never overwritten (first id wins). A
                    # soft-deleted row at this position (removed = TRUE) stays
                    # in the table and does not block the new row.
                    cur.execute(
                        "INSERT INTO container_registry (id, x, y, z, dimension, placed_by, created_at) "
                        "VALUES (%s, %s, %s, %s, %s, %s, EXTRACT(EPOCH FROM NOW())::BIGINT) "
                        "ON CONFLICT (id) DO NOTHING",
                        (container_id, x, y, z, dimension, placed_by),
                    )
                    if cur.rowcount == 0:
                        # The id already exists in the DB. Accept it only when it is
                        # the live row at this position (first id wins); otherwise
                        # the insert did not happen — a failure, not an id.
                        cur.execute(
                            "SELECT x, y, z, dimension, removed FROM container_registry WHERE id = %s",
                            (container_id,),
                        )
                        row = cur.fetchone()
                        if not row or row[0] != x or row[1] != y or row[2] != z \
                                or row[3] != dimension or row[4]:
                            print(f"[container_db] register conflict: id {container_id} is not the live row at this position")
                            return None
                self._cache[container_id] = {
                    "x": x, "y": y, "z": z,
                    "dimension": dimension, "placed_by": placed_by,
                }
                return container_id
            except Exception as e:
                print(f"[container_db] register error: {e}")
                return None

    def remove(self, container_id):
        """Soft-delete a container (destroyed in world)."""
        with self._lock:
            try:
                self._ensure_conn()
                with self._conn.cursor() as cur:
                    cur.execute(
                        "UPDATE container_registry SET removed = TRUE WHERE id = %s",
                        (container_id,),
                    )
                self._cache.pop(container_id, None)
            except Exception as e:
                print(f"[container_db] remove error: {e}")

    def exists_at(self, x, y, z, dimension):
        """Check if a container is already registered at this position and dimension."""
        with self._lock:
            for info in self._cache.values():
                if info["x"] == x and info["y"] == y and info["z"] == z and info["dimension"] == dimension:
                    return True
            return False

    def get_all(self):
        """Return all active containers."""
        with self._lock:
            return dict(self._cache)

    def sync_to_mod(self):
        """Push all known containers to the mod's in-memory registry."""
        containers = self.get_all()
        for cid, info in containers.items():
            try:
                api.raw_post("/containers", {
                    "id": cid,
                    "x": info["x"], "y": info["y"], "z": info["z"],
                    "dimension": info["dimension"],
                    "placed_by": info["placed_by"],
                })
            except Exception as e:
                print(f"[container_db] sync_to_mod error for #{cid}: {e}")
        count = len(containers)
        if count > 0:
            print(f"[container_db] Synced {count} containers to mod")

    def sync_from_mod(self):
        """Pull containers from mod and merge into Postgres."""
        try:
            data = api.raw_get("/containers")
            mod_containers = data.get("containers", [])
        except Exception as e:
            print(f"[container_db] sync_from_mod error: {e}")
            return

        with self._lock:
            try:
                self._ensure_conn()
                for c in mod_containers:
                    cid = c.get("id")
                    if not isinstance(cid, int) or isinstance(cid, bool) or cid <= 0:
                        # A container id is a positive integer; never cache or store
                        # a non-positive mod id (the old `-1` sentinel) or a non-id.
                        if isinstance(cid, int) and cid <= 0:
                            print(f"[container_db] sync_from_mod: ignoring non-positive mod id {cid!r}")
                        continue
                    if cid in self._cache:
                        continue
                    dim = c.get("dimension", "minecraft:overworld")
                    pos = (c["x"], c["y"], c["z"], dim)
                    with self._conn.cursor() as cur:
                        cur.execute(
                            "INSERT INTO container_registry (id, x, y, z, dimension, placed_by, created_at) "
                            "VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT (id) DO NOTHING",
                            (cid, c["x"], c["y"], c["z"], dim,
                             c.get("placed_by", "unknown"), c.get("created_at", 0)),
                        )
                        inserted = cur.rowcount > 0
                        if not inserted:
                            # The id already exists in the DB (e.g. a stale cache).
                            # Merge into `_cache` only when that row is this position
                            # and is not soft-deleted; a removed row never comes back.
                            cur.execute(
                                "SELECT x, y, z, dimension, removed FROM container_registry WHERE id = %s",
                                (cid,),
                            )
                            row = cur.fetchone()
                            if not row or (row[0], row[1], row[2], row[3]) != pos or row[4]:
                                print(f"[container_db] sync_from_mod: id {cid} is not the live row at this position; not merged")
                                continue
                    self._cache[cid] = {
                        "x": c["x"], "y": c["y"], "z": c["z"],
                        "dimension": dim,
                        "placed_by": c.get("placed_by", "unknown"),
                    }
            except Exception as e:
                print(f"[container_db] sync_from_mod merge error: {e}")

    def summary_for_prompt(self):
        """Short text summary for LLM context."""
        containers = self.get_all()
        if not containers:
            return ""
        lines = []
        for cid, info in list(containers.items())[:20]:
            lines.append(f"  #{cid} at ({info['x']}, {info['y']}, {info['z']}) [{info['dimension']}] by {info['placed_by']}")
        return f"{len(containers)} containers:\n" + "\n".join(lines)

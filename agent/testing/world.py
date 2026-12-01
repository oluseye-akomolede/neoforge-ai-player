"""Test world lifecycle — create, wait, and tear down ephemeral NeoForge pods."""

import json
import os
import re
import subprocess
import time
import yaml
from pathlib import Path
from dataclasses import dataclass, field

TEMPLATE_PATH = Path(__file__).resolve().parent / "pod-template.yaml"
SERVICE_TEMPLATE_PATH = Path(__file__).resolve().parent / "service-template.yaml"
INGRESS_TEMPLATE_PATH = Path(__file__).resolve().parent / "ingress-template.yaml"
NAMESPACE = "minecraft-test"
DEFAULT_TTL = 1800

PG_HOST = "pgvector.minecraft-test.svc.cluster.local"
PG_PORT = "5432"
# The identity `_psql` runs as: psql is executed INSIDE the pgvector pod
# (`kubectl exec deploy/pgvector -- psql`), so this is a local-socket login and
# the pod's own trust/peer rule decides it. Creation and DROP stay on that
# path; only the eval pod's own connections log in over TCP, as the
# role its secret names.
PG_USER = "aibot"
# The eval role the lead created (minecraft-test/eval-pg, key PGUSER): LOGIN
# only, no superuser, no createdb, verified by TCP login. It owns each eval
# database (CREATE DATABASE ... OWNER), which is what gives it CREATE on
# public for the tables the agent makes itself. The name is not a secret —
# the password is, and it exists only in the pod's PGPASSWORD.
PG_EVAL_ROLE = "aibot_eval"
PG_EVAL_SECRET = "eval-pg"
# Schema-only DDL for `memories`, the one table no agent module creates.
# Dumped from botmemory_test with --schema-only: TEMPLATE botmemory was
# rejected because it would copy real bot memories into an eval.
MEMORIES_SQL = Path(__file__).resolve().parent / "sql" / "memories.sql"

WORLD_TYPE_ENV: dict[str, dict[str, str]] = {
    "flat": {},
    "normal": {
        "LEVEL_TYPE": "minecraft:normal",
        "SPAWN_ANIMALS": "true",
    },
}


@dataclass
class TestWorld:
    name: str
    namespace: str = NAMESPACE
    pod_name: str = ""
    mod_api_url: str = ""
    health_probe_url: str = ""
    agent_api_url: str = ""
    ready: bool = False
    test_db: str = ""
    nodeport: int = 0

    def __post_init__(self):
        # A k8s object name must be an RFC 1123 *label*: lowercase alphanumerics
        # and '-', with a '.' ALSO illegal in a pod name (a dot is legal in a
        # subdomain but pods are labels). An eval task name like
        # "give_and_count" produced a pod the API server rejected ("Invalid
        # value ... give_and_count") after the DB had already been created, and
        # a dotted name would fail the same way. Sanitising HERE keeps every
        # object derived from one name consistent; sanitising only in the
        # runner would leave any other caller of TestWorld with the same
        # failing name.
        safe = re.sub(r"[^a-z0-9-]", "-", self.name.replace("_", "-").lower())
        safe = re.sub(r"-+", "-", safe).strip("-")
        self.pod_name = f"test-world-{safe}"
        # The DB is still an SQL IDENTIFIER, not a k8s object: the harness
        # issues `CREATE DATABASE {db}` unquoted, so '_' stays legal there and
        # a '.' would break it. Only '-', which is illegal in a bare
        # identifier, becomes '_'.
        self.test_db = f"botmemory_test_{safe.replace('-', '_')}"


def _kubectl(*args, capture=True) -> subprocess.CompletedProcess:
    """Run kubectl for this harness.

    PRECONDITION, measured on the openrig VM 2026-11-30: there is NO `kubectl`
    binary here — it exists only on the controlplane host. This function calls
    a bare `kubectl` on purpose, so a caller must have one of these on PATH:

      - a host that has kubectl installed, or
      - a forwarding shim that routes to `ssh controlplane kubectl ...`
        (stdin must be inherited so `apply -f -` and `exec -i` work).

    Without one, create_world dies in create_test_db with
    FileNotFoundError('kubectl') BEFORE any resource is made, so a missing
    shim is loud rather than half-creating a world. Kept as a precondition
    rather than auto-detected: silently switching to ssh would change which
    cluster a run targets.

    stdin is BOUND, not inherited (2026-12-01). Nothing in this harness sends
    stdin through here — no `apply -f -`, no `exec -i`. An inherited stdin is
    a pipe a background run never closes, and ssh forwards it to the remote
    kubectl, which reads it to EOF: the first call of the first trial blocked
    for 9 minutes that way. Same fix as eval_world._kubectl; keep the two
    condition-for-condition.
    """
    cmd = ["kubectl"] + list(args)
    return subprocess.run(cmd, capture_output=capture, stdin=subprocess.DEVNULL,
                          text=True, timeout=30)


def _psql(sql: str, db: str = "botmemory") -> subprocess.CompletedProcess:
    """Run SQL against the pgvector instance via kubectl exec."""
    return subprocess.run(
        ["kubectl", "exec", "-n", NAMESPACE, "deploy/pgvector", "--",
         "psql", "-U", PG_USER, "-d", db, "-c", sql],
        capture_output=True, stdin=subprocess.DEVNULL, text=True, timeout=30,
    )


def _load_template() -> dict:
    with open(TEMPLATE_PATH) as f:
        return yaml.safe_load(f)


def _load_service_template() -> dict:
    with open(SERVICE_TEMPLATE_PATH) as f:
        return yaml.safe_load(f)


def _load_ingress_template() -> dict:
    with open(INGRESS_TEMPLATE_PATH) as f:
        return yaml.safe_load(f)


def _patch_container_env(pod: dict, container_name: str, overrides: dict[str, str]):
    """Override env vars for a named container in-place."""
    for container in pod["spec"]["containers"]:
        if container["name"] == container_name:
            for entry in container.get("env", []):
                name = entry.get("name")
                if name in overrides and "value" in entry:
                    entry["value"] = overrides[name]
            break


def create_test_db(world: "TestWorld"):
    """Create an isolated temporary database for a test world.

    The database is owned by the eval role, which is what grants it CREATE on
    `public` — so the four table sets the agent makes for itself (and the
    `memories` DDL below) actually succeed when the pod connects over TCP as
    that role. Losing the OWNER clause would not fail here; it would fail
    minutes later inside the agent as a permission error, which is exactly the
    class of late, misattributed failure this harness exists to avoid.

    The role name is a parameter (PG_EVAL_OWNER), defaulting to the lead's
    eval role, so a different deployment does not need a code change.
    """
    db = world.test_db
    owner = os.environ.get("PG_EVAL_OWNER", PG_EVAL_ROLE).strip()
    owner_clause = f" OWNER {owner}" if owner else ""
    _psql(f"DROP DATABASE IF EXISTS {db};")
    result = _psql(f"CREATE DATABASE {db}{owner_clause};")
    if result.returncode != 0:
        raise RuntimeError(f"Failed to create test DB {db}: {result.stderr}")
    _psql("CREATE EXTENSION IF NOT EXISTS vector;", db=db)
    _apply_memories_schema(db, owner)
    print(f"[test-world] Created temp database: {db}")


def _apply_memories_schema(db: str, owner: str):
    """Create the `memories` table in a fresh eval DB.

    No agent module creates this table (semantic_memory.py only SELECTs and
    INSERTs), so without this every trial logs 'Semantic memory unavailable'.
    The DDL runs as `SET ROLE <owner>` so every object — table, sequence,
    indexes — belongs to the eval role that will use it. Creating it as the
    psql user and hoping the role can reach it is the failure mode this
    avoids; ownership is what makes the later INSERTs legal.
    """
    ddl = MEMORIES_SQL.read_text()
    if owner:
        ddl = f"SET ROLE {owner};\n" + ddl
    result = _psql(ddl, db=db)
    if result.returncode != 0:
        raise RuntimeError(
            f"Failed to create memories schema in {db}: {result.stderr}")


def drop_test_db(world: "TestWorld"):
    """Drop the temporary test database."""
    db = world.test_db
    _psql(f"SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '{db}';")
    result = _psql(f"DROP DATABASE IF EXISTS {db};")
    if result.returncode == 0:
        print(f"[test-world] Dropped temp database: {db}")
    else:
        print(f"[test-world] Warning: failed to drop {db}: {result.stderr}")


def _test_dsn(world: "TestWorld") -> str:
    """The eval pod's PG_DSN, deliberately WITHOUT a user or a password.

    libpq fills BOTH from the pod's own env: $PGUSER for the role and
    $PGPASSWORD for its password. That is deliberate — the role name belongs
    to the secret the lead creates, so hardcoding it here would be a guess
    that silently drifts from the grant. Nothing in this process holds either
    value, and neither can reach a report or an error message.
    """
    return f"postgresql://{PG_HOST}:{PG_PORT}/{world.test_db}"


def _create_service(world: "TestWorld"):
    svc = _load_service_template()
    svc["metadata"]["name"] = world.pod_name
    svc["spec"]["selector"]["test-world/name"] = world.pod_name
    manifest = yaml.dump(svc)
    proc = subprocess.run(
        ["kubectl", "apply", "-n", world.namespace, "-f", "-"],
        input=manifest, capture_output=True, text=True, timeout=30,
    )
    if proc.returncode != 0:
        print(f"[test-world] Warning: failed to create service: {proc.stderr}")
        return
    nodeports = _kubectl(
        "get", "svc", world.pod_name, "-n", world.namespace,
        "-o", "jsonpath={.spec.ports[?(@.name=='minecraft')].nodePort}",
    )
    mc_port = nodeports.stdout.strip()
    if mc_port:
        world.nodeport = int(mc_port)
        print(f"[test-world] Service {world.pod_name} — Minecraft NodePort: {mc_port}")


def _create_ingress(world: "TestWorld"):
    ingress = _load_ingress_template()
    world_slug = world.name
    ingress["metadata"]["name"] = world.pod_name
    ingress["spec"]["rules"][0]["host"] = f"{world_slug}.mc-test.local"
    for path_entry in ingress["spec"]["rules"][0]["http"]["paths"]:
        path_entry["backend"]["service"]["name"] = world.pod_name
    manifest = yaml.dump(ingress)
    proc = subprocess.run(
        ["kubectl", "apply", "-n", world.namespace, "-f", "-"],
        input=manifest, capture_output=True, text=True, timeout=30,
    )
    if proc.returncode != 0:
        print(f"[test-world] Warning: failed to create ingress: {proc.stderr}")
        return
    print(f"[test-world] Ingress {world.pod_name} — http://{world_slug}.mc-test.local")


def _destroy_service_and_ingress(world: "TestWorld"):
    _kubectl(
        "delete", "svc", world.pod_name, "-n", world.namespace,
        "--ignore-not-found",
    )
    _kubectl(
        "delete", "ingress", world.pod_name, "-n", world.namespace,
        "--ignore-not-found",
    )


def create_world(
    name: str,
    ttl: int = DEFAULT_TTL,
    world_type: str = "flat",
    world_settings: dict[str, str] | None = None,
) -> TestWorld:
    world = TestWorld(name=name)
    pod = _load_template()

    pod["metadata"]["name"] = world.pod_name
    pod["metadata"]["labels"]["test-world/name"] = world.pod_name
    pod["metadata"]["annotations"]["test-world/ttl"] = str(ttl)

    # World type env overrides for mc-server
    env_overrides = WORLD_TYPE_ENV.get(world_type, {}).copy()
    if world_settings:
        for k, v in world_settings.items():
            env_overrides[k.upper()] = str(v)
    if env_overrides:
        _patch_container_env(pod, "mc-server", env_overrides)

    # Isolated database for this test world
    create_test_db(world)
    _patch_container_env(pod, "agent", {"PG_DSN": _test_dsn(world)})

    manifest = yaml.dump(pod)
    proc = subprocess.run(
        ["kubectl", "apply", "-n", world.namespace, "-f", "-"],
        input=manifest, capture_output=True, text=True, timeout=30,
    )
    if proc.returncode != 0:
        drop_test_db(world)
        raise RuntimeError(f"Failed to create pod: {proc.stderr}")

    _create_service(world)
    _create_ingress(world)

    print(f"[test-world] Created pod {world.pod_name} (type={world_type}, db={world.test_db})")
    return world


def wait_ready(world: TestWorld, timeout: int = 300) -> bool:
    print(f"[test-world] Waiting for {world.pod_name} to be ready (timeout={timeout}s)...")
    deadline = time.time() + timeout
    while time.time() < deadline:
        result = _kubectl(
            "get", "pod", world.pod_name, "-n", world.namespace,
            "-o", "jsonpath={.status.containerStatuses[*].ready}",
        )
        statuses = result.stdout.strip().split()
        if len(statuses) >= 2 and all(s == "true" for s in statuses):
            world.ready = True
            world.mod_api_url = f"http://{world.pod_name}.{world.namespace}.svc.cluster.local:3100"
            world.health_probe_url = f"http://{world.pod_name}.{world.namespace}.svc.cluster.local:3101"
            world.agent_api_url = f"http://{world.pod_name}.{world.namespace}.svc.cluster.local:5000"
            print(f"[test-world] {world.pod_name} is ready")
            return True

        result = _kubectl(
            "get", "pod", world.pod_name, "-n", world.namespace,
            "-o", "jsonpath={.status.phase}",
        )
        phase = result.stdout.strip()
        if phase in ("Failed", "Unknown"):
            print(f"[test-world] Pod entered {phase} state")
            return False

        time.sleep(10)

    print(f"[test-world] Timed out waiting for {world.pod_name}")
    return False


def destroy_world(world: TestWorld) -> bool:
    print(f"[test-world] Destroying {world.pod_name}...")
    _destroy_service_and_ingress(world)
    result = _kubectl(
        "delete", "pod", world.pod_name, "-n", world.namespace,
        "--grace-period=10", "--ignore-not-found",
    )
    if world.test_db:
        drop_test_db(world)
    return result.returncode == 0


def get_pod_ip(world: TestWorld) -> str | None:
    result = _kubectl(
        "get", "pod", world.pod_name, "-n", world.namespace,
        "-o", "jsonpath={.status.podIP}",
    )
    ip = result.stdout.strip()
    return ip if ip else None


def get_logs(world: TestWorld, container: str = "agent", tail: int = 100) -> str:
    result = _kubectl(
        "logs", world.pod_name, "-n", world.namespace,
        "-c", container, f"--tail={tail}",
    )
    return result.stdout


def list_worlds() -> list[dict]:
    result = _kubectl(
        "get", "pods", "-n", NAMESPACE, "-l", "test-world=true",
        "-o", "json",
    )
    if result.returncode != 0:
        return []
    data = json.loads(result.stdout)
    worlds = []
    for item in data.get("items", []):
        meta = item["metadata"]
        status = item.get("status", {})
        worlds.append({
            "name": meta["name"],
            "phase": status.get("phase", "Unknown"),
            "created": meta.get("creationTimestamp", ""),
            "ttl": meta.get("annotations", {}).get("test-world/ttl", "1800"),
        })
    return worlds

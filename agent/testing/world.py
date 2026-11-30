"""Test world lifecycle — create, wait, and tear down ephemeral NeoForge pods."""

import base64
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
PG_USER = "aibot"
PG_SECRET_NAME = "pgvector-secret"
PG_SECRET_KEY = "POSTGRES_PASSWORD"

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
    """
    cmd = ["kubectl"] + list(args)
    return subprocess.run(cmd, capture_output=capture, text=True, timeout=30)


def _psql(sql: str, db: str = "botmemory") -> subprocess.CompletedProcess:
    """Run SQL against the pgvector instance via kubectl exec."""
    return subprocess.run(
        ["kubectl", "exec", "-n", NAMESPACE, "deploy/pgvector", "--",
         "psql", "-U", PG_USER, "-d", db, "-c", sql],
        capture_output=True, text=True, timeout=30,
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
    """Create an isolated temporary database for a test world."""
    db = world.test_db
    _psql(f"DROP DATABASE IF EXISTS {db};")
    result = _psql(f"CREATE DATABASE {db} OWNER {PG_USER};")
    if result.returncode != 0:
        raise RuntimeError(f"Failed to create test DB {db}: {result.stderr}")
    _psql("CREATE EXTENSION IF NOT EXISTS vector;", db=db)
    print(f"[test-world] Created temp database: {db}")


def drop_test_db(world: "TestWorld"):
    """Drop the temporary test database."""
    db = world.test_db
    _psql(f"SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '{db}';")
    result = _psql(f"DROP DATABASE IF EXISTS {db};")
    if result.returncode == 0:
        print(f"[test-world] Dropped temp database: {db}")
    else:
        print(f"[test-world] Warning: failed to drop {db}: {result.stderr}")


def _resolve_pg_password() -> str:
    """Resolve the aibot DB password lazily, without ever logging its value.

    Prefers $PG_PASSWORD when set, else reads the POSTGRES_PASSWORD key from the
    pgvector Secret in the cluster. Raises a clear error naming the variable and
    secret when neither is available — the error must never contain the value.
    """
    env_pw = os.environ.get("PG_PASSWORD")
    if env_pw:
        return env_pw

    try:
        proc = subprocess.run(
            [
                "kubectl", "get", "secret", PG_SECRET_NAME,
                "-n", NAMESPACE,
                "-o", f"jsonpath={{.data.{PG_SECRET_KEY}}}",
            ],
            capture_output=True, text=True, timeout=30,
        )
    except FileNotFoundError:
        raise RuntimeError(
            f"PG_PASSWORD is unset and kubectl is not available on PATH, so "
            f"{PG_SECRET_NAME}/{PG_SECRET_KEY} cannot be read from namespace "
            f"{NAMESPACE}. Set PG_PASSWORD or install kubectl."
        ) from None
    if proc.returncode != 0:
        raise RuntimeError(
            f"PG_PASSWORD is unset and reading {PG_SECRET_NAME}/{PG_SECRET_KEY} "
            f"from namespace {NAMESPACE} failed (kubectl rc={proc.returncode}). "
            "Set PG_PASSWORD or ensure cluster access."
        )
    encoded = proc.stdout.strip()
    if not encoded:
        raise RuntimeError(
            f"PG_PASSWORD is unset and {PG_SECRET_NAME}/{PG_SECRET_KEY} in "
            f"namespace {NAMESPACE} is empty."
        )
    try:
        return base64.b64decode(encoded).decode()
    except Exception as exc:
        raise RuntimeError(
            f"PG_PASSWORD is unset and {PG_SECRET_NAME}/{PG_SECRET_KEY} in "
            f"namespace {NAMESPACE} could not be base64-decoded: {type(exc).__name__}."
        ) from None


def _test_dsn(world: "TestWorld") -> str:
    password = _resolve_pg_password()
    return f"postgresql://{PG_USER}:{password}@{PG_HOST}:{PG_PORT}/{world.test_db}"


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

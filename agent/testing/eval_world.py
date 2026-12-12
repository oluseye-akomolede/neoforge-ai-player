"""Eval world lifecycle — ONE long-lived pod per eval run, with per-trial reset.

Why this module exists rather than extending the per-test lifecycle in
`world.py`: the eval needs one arena to survive many trials (task 1.1, N-1).
`world.py` creates and destroys a world per test file, so an N-trial run would
pay N boots and an arena reset would have nowhere to live. The two lifecycles
stay separate so the per-test use keeps its current behaviour.

Every fact this module relies on was read from the checked-in template at
HEAD, not assumed (the first draft of this file assumed four env names that do
not exist — see the ENV notes below):
  * the mod-load initContainer is `mod-sync` and its bucket IS an env entry,
    `MINIO_BUCKET_PATH`, currently pointing at the lightweight subset. That is
    the one line that decides which jars load, so it is patched explicitly and
    a pod is refused if the entry is missing (N-2);
  * `mc-server` DOES declare LEVEL_TYPE / SPAWN_ANIMALS / GENERATE_STRUCTURES,
    which world.py already patches, so those are overridden in place;
  * `SEED` IS now declared by the template, after the name was read from the
    running image's `/image/property-definitions.json` (`"level-seed":
    {"env": "SEED"}`) rather than guessed;
  * `SCRIPT_BOTS` is read by the agent (`planner.py`) but is NOT in the
    template; it is appended. `AIBOT_PLANS_DIR` / `AIBOT_TRAJECTORY_DIR` are
    likewise read (`plan_store.py:27`, `trajectory_log.py:38`) and appended;
  * the template's agent image is `:latest` with `imagePullPolicy: Always`;
    an eval run pins a digest instead, which is what prod does.

Measurements (boot seconds, memory peak) are read from command output and
reported as None with a reason when unreadable — never filled in.
"""

import datetime
import hashlib
import json
import re
import subprocess
import time
import yaml
from dataclasses import dataclass
from pathlib import Path

TEMPLATE_PATH = Path(__file__).resolve().parent / "pod-template.yaml"
NAMESPACE = "minecraft-test"

# The model the eval bot runs on. Local by construction: it is served by the
# in-cluster ollama at OLLAMA_URL, and L4_ENABLED is false, so no call leaves
# the cluster. This is the DEFAULT the trial asks for; it is NOT trusted as
# the answer — `model_tags()` reads `/api/tags` at trial time and the runner
# refuses to start a trial whose model is not in that list. A tag written down
# here is a request; the tags endpoint is the fact.
EVAL_MODEL = "qwen3.8:27b-q4_K_M"
# The ConfigMap the pod template mounts at /opt/aibot-agent/eval-profiles and
# points PROFILES_DIR at (see _write_eval_profile).
EVAL_PROFILE_CM = "eval-bot-profile"
EVAL_PROFILES_MOUNT = "/opt/aibot-agent/eval-profiles"

# The bucket the eval world loads its mods from: the SAME set the test server
# runs, not the lightweight subset the per-test template uses.
EVAL_MOD_BUCKET = "minecraft-mods/test/current-3fa3058"

# A run-length TTL: an eval run is 12 tasks x 5 trials or more, and one boot is
# 10-15 minutes on its own. The per-test 1800s would reap a run mid-suite.
DEFAULT_RUN_TTL = 8 * 3600

# Boot margin for the pod's own deadline: MEASURED, not guessed. Boots on this
# harness have run 152-251 s (t12 152 s, t13 251 s); 600 s is ~2.4x the slowest
# observed boot, which covers a cold mod-sync pull without letting a wedged pod
# sit for the 8 h run TTL.
EVAL_BOOT_MARGIN_S = 600

# How long a tick-rate probe waits on a clock that has not moved one tick
# before calling it stopped. Long enough to ride out one slow RCON round trip,
# short enough that a broken clock is a fast, named setup failure.
_STALLED_CLOCK_GRACE_S = 10.0

# How far from DUSK_TICK a read-back may land and still count as dusk. A live
# server ticks the clock forward between `time set` and the read, so exact
# equality is unachievable there; 200 ticks is 10 s at 20 tps, and the noon
# that breaks a night is 11000 ticks away.
_DUSK_READBACK_TOLERANCE_TICKS = 200

# PLAN_DIRS: per-trial, pod-local, and wiped by `reset_plan_memory`.
PLANS_DIR = "/tmp/eval-plans"
TRAJECTORY_DIR = "/tmp/eval-trajectories"
SCRIPTS_DIR = "/tmp/eval-scripts"

# The seed's env name is MEASURED, not assumed: the running test-server image's
# own /image/property-definitions.json maps `"level-seed": {"env": "SEED"}`, and
# SEED is declared in pod-template.yaml. The harness still refuses to launch if
# that declaration goes missing, because an unseeded "fixed seed" run is
# reproducible-looking and is not reproducible.
SEED_ENV = "SEED"


def _kubectl(*args, capture=True, timeout=30, input_text=None) -> subprocess.CompletedProcess:
    """Bare `kubectl`, matching condition-for-condition with world.py:51.

    NOT verified that a kubectl binary is on PATH wherever this runs: this dev
    VM has none (the cluster is reached as `ssh controlplane "kubectl ..."`),
    while world.py — the harness this one extends — also calls bare `kubectl`
    and works wherever the existing per-test harness is run. TESTING.md covers
    only the Java suite and says nothing about the cluster harness, so the
    runtime host is an assumption inherited from world.py, not a fact either
    file establishes. If the harness is ever run on this VM, BOTH modules need
    the same invocation change; changing only this one would make the two
    disagree.
    """
    # stdin MUST be bound, never inherited. `input=None` makes subprocess
    # inherit the runner's stdin, and a background runner's stdin is a pipe
    # that is never closed. The shim forwards such a stdin over ssh, so the
    # REMOTE kubectl read it to EOF and the very first call — sweep_leftovers —
    # blocked forever on the 2026-12-01 10:10Z come_to_me trial (the same
    # sweep took 1.4 s with stdin bound). Bound to DEVNULL when there is no
    # input; the input_text path (`exec -i` script delivery) still sends the
    # script. subprocess.run raises "stdin and input arguments may not both be
    # used" if both are set — which killed the first 12-01 come_to_me v2 trial
    # before any pod work. So the binding is CONDITIONAL, not additive: DEVNULL
    # only when there is no input_text.
    stdin = subprocess.DEVNULL if input_text is None else None
    return subprocess.run(["kubectl", *args], capture_output=capture,
                          input=input_text, stdin=stdin,
                          text=True, timeout=timeout)


def _kubectl_json(*args, timeout=30) -> dict:
    proc = _kubectl(*args, "-o", "json", timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError(
            f"kubectl {' '.join(args)} failed (rc={proc.returncode}): {proc.stderr.strip()[:400]}")
    return json.loads(proc.stdout)


# Pod logs die with the pod. A stall like mine_stone (plan created, then
# nothing for 15 min) is only diagnosable from the agent's own lines, so the
# tail is copied out BEFORE teardown. 2000 lines each is the cap the review
# asked for: enough to hold a stall's start plus its last heartbeat, small
# enough to keep out of git and to read.
LOG_TAIL_LINES = 2000

# A graceful pod delete has to stop a 10Gi JVM container and wait for the API
# server to confirm, over an ssh round-trip; the 30s _kubectl default was too
# short under load (clear_area smoke5). This is a bounded ceiling, not an
# unlimited wait: if the pod is still terminating at 180s the delete is reported
# as failed, and the already-saved verdict stands.
POD_DELETE_TIMEOUT_S = 180

# Maximum time to wait for the agent's own "Semantic memory:" connect line
# before calling a trial's databases unreachable. The pre-2026-12-01 code read
# the log once, right after the pod reached all-containers-Ready, and refused if
# the line was not there yet -- but the agent's planner/bot startup can lag
# container-Ready by ~200s on a slow-boot pod (mine_iron smoke5: 39 mod-API
# retries ~195s). A bounded wait distinguishes "still booting" from "no DB".
DB_READY_WAIT_S = 300

# How long a trial waits for the bot to close its plan. A plan that is genuinely
# working runs to its own timeout; this ceiling only bounds a bot that goes
# silent. It used to be far larger, because a clarify/refuse was invisible: L3
# declined without closing the plan, so the harness waited out the full ceiling
# for a plan_close that could never come (store_in_chest smoke6: 1580s). The
# agent now closes a declined plan at once (plan_orchestrator close-on-decline),
# and the harness also stops on the decline itself -- see round_trip.wait_for_close.
PLAN_CLOSE_WAIT_S = 900


# ── survive_night: a night-sized window, sized from the bounds it spans ─────
#
# The task is "survive one night", and a pass requires the clock to wrap past
# dawn (world_checks.survive_night_ok). Every other task closes in seconds, so
# the shared 900 s ceiling is right for them and far too short for this one: a
# full night at vanilla speed is most of the window.
#
# The span is DERIVED, not a literal, so it moves with the bounds:
#     (24000 - DUSK_TICK + DAWN_TICK)   ticks from dusk, through midnight, to dawn
# Dividing by the measured tick rate gives seconds. Vanilla is 20 tps, but the
# eval server's config decides and the harness sets no gamerules, so the rate is
# MEASURED in-trial (see measure_tick_rate) rather than assumed. The margin
# covers plan start-up and the final readback.
#
# Lead ruling 10:05Z: the longer deadline applies to survive_night ONLY.
DEFAULT_TICKS_PER_SECOND = 20.0   # vanilla; MEASURED in-trial, see measure_tick_rate
SURVIVE_NIGHT_MARGIN_S = 180      # plan start-up + final readback, stated below

# The slowest tick rate we are willing to run a survive_night trial on. The
# pod's activeDeadlineSeconds is fixed at creation (eval_world.py, where the
# template is submitted) and cannot be raised later -- the API server enforces
# the value it was created with, so mutating world.task_timeout_s afterwards
# moves the Python property but NOT the running pod. Sizing the deadline at
# creation from a FLOOR guarantees the pod outlasts the longest night at the
# worst rate we accept, WITHOUT a measurement that does not exist yet (the tick
# rate can only be measured once the pod is running -- circular otherwise).
# Measured tps still sizes the CLOSE WAIT at the real rate; the floor only
# sizes the pod deadline, and must never exceed any rate we will run at.
TICKS_PER_SECOND_FLOOR = 4.0      # 1/5 vanilla: night 6000 s + margin


def night_span_ticks() -> int:
    """Ticks from dusk, through midnight, to dawn — derived from the bounds."""
    import world_checks as WC
    return 24000 - WC.DUSK_TICK + WC.DAWN_TICK


def survive_night_wait_s(tps: float = DEFAULT_TICKS_PER_SECOND) -> int:
    """The night's real duration plus the margin, at `tps` ticks per second.

    Strictly greater than the night itself, as task 3.3 requires: at vanilla
    20 tps that is 600 s + 180 s = 780 s. A slower server lengthens it rather
    than being silently clamped — a 10 tps server needs 1200 s + margin.
    """
    if tps <= 0:
        raise ValueError(f"tick rate must be positive, got {tps!r}")
    return int(round(night_span_ticks() / tps)) + SURVIVE_NIGHT_MARGIN_S


def survive_night_task_timeout_s(
        tps: float = TICKS_PER_SECOND_FLOOR) -> int:
    """task_timeout_s to create the pod with, so its deadline covers the night.

    pod_deadline_s is EVAL_BOOT_MARGIN_S + 2 * task_timeout_s and is BAKED into
    the pod at creation, so the whole deadline must be right BEFORE the pod
    exists. A night of survive_night_wait_s(tps) can run in the plan phase and
    again while waiting for close, hence 2x -- the same shape as pod_deadline_s.
    Sized at TICKS_PER_SECOND_FLOOR so it holds at the slowest rate we accept;
    a faster measured rate only ever needs less and never rejects the trial.
    """
    if tps <= 0:
        raise ValueError(f"tick rate must be positive, got {tps!r}")
    return 2 * survive_night_wait_s(tps)


SURVIVE_NIGHT_WAIT_S = survive_night_wait_s()

# Where the copies land on the host. Untracked (see .git/info/exclude): these
# are evidence for one run, not source.
TRIAL_LOG_DIR = Path("/tmp/eval-trial-logs")

# The two ways a dead database shows up in the agent's log. The first is libpq
# refusing the password (that is what every pre-2026-11-30 trial logged); the
# second is the agent's own handler after a failed connect (agent.py:619 and
# the equivalent for terrain / container / transmute). Matched against the
# agent log before the trial is scored (assert_db_reachable).
_DB_FAILURE_PATTERN = re.compile(
    r"password authentication failed"
    r"|Semantic memory unavailable"
    r"|(?:terrain|container|transmute)\s+DB\s+unavailable"
    r"|DB unavailable",
    re.IGNORECASE)
# The healthy path always logs this at connect (agent.py:617). Its presence is
# the positive evidence that a database was actually reached.
_DB_HEALTHY_PATTERN = re.compile(r"Semantic memory:\s*\d+\s+memories")


def capture_pod_logs(world, run_name: str, containers=("agent", "mc-server")) -> dict:
    """Copy each container's last LOG_TAIL_LINES into TRIAL_LOG_DIR/<run_name>/.

    Returns {container: {...}} describing EXACTLY what was written, so a caller
    can tell "captured 2000 lines" from "captured 0, because the container
    never started" — those are different facts and must not both read as
    `captured`. A missing log is recorded with its rc and reason, never an
    empty file that looks like a quiet run.
    """
    out_dir = TRIAL_LOG_DIR / run_name
    got: dict = {}
    for container in containers:
        # No -f: `kubectl logs` exits when the buffer is drained. --tail caps
        # the size at the source, so a chatty container cannot fill the disk.
        proc = _kubectl("logs", "-n", world.namespace, world.pod_name,
                        "-c", container, "--tail", str(LOG_TAIL_LINES),
                        timeout=60)
        entry: dict = {"container": container, "tail_lines": LOG_TAIL_LINES}
        if proc.returncode != 0:
            # A container that never started has no log; that is information,
            # not a failure to hide.
            entry["ok"] = False
            entry["rc"] = proc.returncode
            entry["reason"] = (proc.stderr or "").strip()[:300]
            got[container] = entry
            continue
        text = proc.stdout or ""
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / f"{container}.log"
        path.write_text(text)
        entry["ok"] = True
        entry["path"] = str(path)
        entry["lines"] = len(text.splitlines())
        entry["bytes"] = len(text.encode())
        entry["truncated"] = entry["lines"] >= LOG_TAIL_LINES
        got[container] = entry
    return got


def capture_script_sources(world, run_name: str) -> dict:
    """Copy the agent's kept script sources into TRIAL_LOG_DIR/<run_name>/scripts/.

    The agent writes each bound script's full text to `$AIBOT_SCRIPTS_DIR`
    named by its digest (`agent.py:_keep_script_source`); this pulls them out
    before the pod is destroyed, because that directory is pod-local and a
    planner-authored script has no other copy anywhere.

    Returns {digest: {...}} describing EXACTLY what was written, in the same
    spirit as `capture_pod_logs`: "no scripts bound" and "the directory could
    not be read" are different facts and must not both read as an empty map.
    """
    out_dir = TRIAL_LOG_DIR / run_name / "scripts"
    # `sh -c` with the dir interpolated: busybox `find`/`cat`/`sh` are what
    # the agent image has (no curl, no wget), same as round_trip's read-back.
    # The byte length is emitted with the name so the reader can take the body
    # EXACTLY, without guessing at a trailing newline: a line-split+join
    # cannot tell "ends with \n" from "does not", and `wc -c` can.
    script = (
        f"if [ ! -d {SCRIPTS_DIR} ]; then echo NO_DIR; exit 0; fi; "
        f"for f in $(find {SCRIPTS_DIR} -maxdepth 1 -type f | sort); do "
        f'echo "@@FILE $(basename "$f") $(wc -c < "$f")"; '
        f'cat "$f"; echo "@@END"; done')
    proc = _kubectl("exec", "-n", world.namespace, world.pod_name, "-c", "agent",
                    "--", "sh", "-c", script, timeout=60)
    if proc.returncode != 0:
        # No "scripts" key: a caller doing `result.get("scripts")` would
        # otherwise see {} and could not tell "the pod had none" from
        # "I could not read the pod".
        return {"ok": False, "rc": proc.returncode,
                "reason": (proc.stderr or "").strip()[:300]}
    text = proc.stdout or ""
    if text.strip() == "NO_DIR":
        # The directory never appeared: the agent was never given the env var,
        # or no script was ever bound. Both are recorded, neither is hidden.
        return {"ok": True, "dir": SCRIPTS_DIR, "scripts": {},
                "why": "no scripts directory on the pod"}
    scripts: dict = {}
    # Work in BYTES: the shell declared a byte count, and a multi-byte
    # character would make a character offset disagree with it.
    blob = text.encode()
    marker, end_marker = b"@@FILE ", b"@@END"
    pos = 0
    while True:
        hdr = blob.find(marker, pos)
        if hdr < 0:
            break
        nl = blob.find(b"\n", hdr)
        if nl < 0:
            break
        try:
            parts = blob[hdr + len(marker):nl].rstrip(b"\r").decode().split(" ")
        except UnicodeDecodeError:
            return {"ok": False, "rc": 0,
                    "reason": f"non-utf8 record header at byte {hdr}"}
        if len(parts) != 2 or not parts[1].isdigit():
            # A malformed header means the read cannot be trusted; say so
            # rather than writing a file with a guessed body.
            return {"ok": False, "rc": 0,
                    "reason": f"unparseable record header: {parts!r}"}
        name, declared = parts[0], int(parts[1])
        start = nl + 1
        body_bytes = blob[start:start + declared]
        if len(body_bytes) != declared:
            return {"ok": False, "rc": 0,
                    "reason": (f"{name}: declared {declared} bytes, read "
                               f"{len(body_bytes)} (truncated output?)")}
        if not blob[start + declared:].startswith(end_marker):
            return {"ok": False, "rc": 0,
                    "reason": f"{name}: missing @@END after {declared} bytes"}
        pos = start + declared + len(end_marker)
        digest = name[:-3] if name.endswith(".js") else name
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / name
        path.write_bytes(body_bytes)
        scripts[digest] = {"path": str(path),
                           "bytes": len(body_bytes),
                           "sha256_16": hashlib.sha256(
                               body_bytes).hexdigest()[:16]}
    return {"ok": True, "dir": SCRIPTS_DIR, "scripts": scripts}


def _parse_rfc3339(stamp: str) -> float | None:
    for fmt in ("%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S.%fZ"):
        try:
            return datetime.datetime.strptime(stamp, fmt).replace(
                tzinfo=datetime.timezone.utc).timestamp()
        except ValueError:
            continue
    return None


@dataclass
class EvalWorld:
    """One long-lived eval pod plus what the report must record about it."""
    name: str
    namespace: str = NAMESPACE
    ttl: int = DEFAULT_RUN_TTL
    # Seconds the task may take, boot excluded. The pod's activeDeadlineSeconds
    # is boot margin + this, so the API server reaps a pod whose runner died.
    task_timeout_s: int = 1800
    pod_name: str = ""
    seed: int = 20261130
    agent_digest: str = ""
    l3_mechanism: str = ""
    bot_name: str = ""
    # The frontier planner arm, OFF unless a trial opts in (see patch_pod).
    # Both must be set to switch it on; neither is a secret (the key reaches
    # the pod by valueFrom, never through here).
    frontier_model: str = ""
    frontier_url: str = ""

    def __post_init__(self):
        # Same RFC 1123 rule as world.TestWorld (which fixes TestWorld's own
        # objects): a task name like "give_and_count" produced a pod the API
        # server rejected AFTER the database had been created. Sanitising here
        # too is not redundant — the eval pod name comes from THIS class, and
        # `_set_bot_model`/`bot_status` look the pod up by it.
        safe = re.sub(r"[^a-z0-9-]", "-", self.name.replace("_", "-").lower())
        safe = re.sub(r"-+", "-", safe).strip("-")
        self.pod_name = f"eval-{safe}"
        # test_db must stay a bare SQL identifier: world._psql issues an
        # UNQUOTED `CREATE DATABASE {db}`. Only '-' is illegal there.
        self.test_db = f"botmemory_test_eval_{safe.replace('-', '_')}"
        # The deadline ACTUALLY written into the pod, captured when the template
        # is submitted (patch_pod). Initialised to the computed value so it is
        # always present; once the pod is submitted it holds the baked value, so
        # a report quotes what the API server enforces rather than a property
        # recomputed from a field that could later change.
        self.pod_deadline_baked_s = self.pod_deadline_s

    @property
    def pod_deadline_s(self) -> int:
        """activeDeadlineSeconds: boot margin + the longest the task may run.

        A try/finally in the runner cannot destroy the pod when the runner
        itself is SIGKILLed (a foreground `timeout`, an OOM, a Ctrl-C), which
        leaked a 10Gi pod and its database on 2026-11-30. This deadline is
        enforced by the API server, so it holds regardless of the runner.
        Both plan and close can run their own timeout in sequence, hence 2x.
        """
        return EVAL_BOOT_MARGIN_S + 2 * self.task_timeout_s


# ── template patching ───────────────────────────────────────────────────────


def _load_template() -> dict:
    with open(TEMPLATE_PATH) as f:
        return yaml.safe_load(f)


def _find_container(pod: dict, name: str) -> dict:
    for c in pod["spec"].get("initContainers", []) + pod["spec"]["containers"]:
        if c.get("name") == name:
            return c
    raise KeyError(f"template has no container named {name!r}")


def _set_env(container: dict, overrides: dict[str, str], *, append: bool) -> dict[str, str]:
    """Set env on ONE container. Returns the names it could not place.

    The old `_patch_container_env` silently ignored an unknown name, which is
    how the initContainer's bucket stayed hardcoded (N-2). With append=False
    an unknown key is reported instead of dropped, so the caller can refuse to
    launch rather than run with the setting missing.
    """
    env = container.setdefault("env", [])
    by_name = {entry.get("name"): entry for entry in env}
    missing = {}
    for key, value in overrides.items():
        if key in by_name:
            by_name[key]["value"] = value
        elif append:
            env.append({"name": key, "value": value})
        else:
            missing[key] = value
    return missing


def _assert_credential_free(pod: dict) -> None:
    """Fail if the pod would enable mod-API auth.

    HttpApiServer skips auth iff its key is null or empty, so the eval path
    must carry no key in either place:
      - the SERVER must not declare AIPLAYER_API_KEY at all;
      - the AGENT's MOD_API_KEY must be empty (the template sets "").
    Both are checked because either one alone being set turns every
    /telemetry/orders call into a 401 that would read as a failed task.
    """
    problems = []

    mc = _find_container(pod, "mc-server")
    for entry in mc.get("env", []) or []:
        if entry.get("name") == "AIPLAYER_API_KEY":
            src = (entry.get("valueFrom", {}).get("secretKeyRef") or {}).get("name")
            problems.append(
                "mc-server declares AIPLAYER_API_KEY"
                + (f" from secret {src!r}" if src else " inline")
                + " — the eval server must have none so HttpApiServer skips auth")

    for cname in ("agent",):
        try:
            agent = _find_container(pod, cname)
        except KeyError:
            continue
        for entry in agent.get("env", []) or []:
            if entry.get("name") == "MOD_API_KEY" and entry.get("value") not in ("", None):
                problems.append(
                    "agent MOD_API_KEY is non-empty — the eval agent must send "
                    "no key; set it to \"\" in the template")

    if problems:
        raise RuntimeError(
            "eval pod is not credential-free: " + "; ".join(problems))


def patch_pod(pod: dict, world: EvalWorld) -> dict:
    """Turn the per-test template into an eval-world pod, mutating `pod`.

    Raises rather than warns when a setting that decides what is measured
    cannot be applied: a silently unset SCRIPT_BOTS or an unrepointed bucket
    produces a run that measures nothing, and that failure belongs here.

    The frontier arm is OFF unless `world.frontier_model`/`world.frontier_url`
    are both set (the template ships them empty, and `frontier_enabled()` is
    False while either is empty). That default is what keeps an ordinary eval
    byte-for-byte identical to the local arm, so it is applied here as an
    explicit opt-in rather than by editing the template.
    """
    meta = pod["metadata"]
    meta["name"] = world.pod_name
    meta["labels"]["test-world/name"] = world.pod_name
    meta["annotations"]["test-world/ttl"] = str(world.ttl)
    meta["annotations"]["test-world/eval-run"] = world.name
    # Enforced by the kubelet/API server, so it survives the runner's death.
    # Capture the value actually written as a plain attribute: the report must
    # quote the deadline the API server will enforce, not a property recomputed
    # from a field that could later change (the 10-41Z review: a mutated
    # task_timeout_s moved pod_deadline_s while the pod kept the old value, so
    # the report claimed a raise that never reached the running pod).
    world.pod_deadline_baked_s = world.pod_deadline_s
    pod["spec"]["activeDeadlineSeconds"] = world.pod_deadline_baked_s

    # 0 — the eval path must be credential-free. Assert it rather than assume
    # it: if a future template change sets a key on the server, every order
    # becomes a silent 401 and the eval measures nothing. Failing here names
    # the cause; failing at the first order would look like a bot that can't play.
    _assert_credential_free(pod)

    # 1.1 — repoint the mod-load initContainer at the test server's full set.
    mod_sync = _find_container(pod, "mod-sync")
    missing = _set_env(mod_sync, {"MINIO_BUCKET_PATH": EVAL_MOD_BUCKET}, append=False)
    if missing:
        raise RuntimeError(
            "mod-sync has no MINIO_BUCKET_PATH env entry, so the init container "
            f"cannot be repointed at {EVAL_MOD_BUCKET} (N-2). Refusing to launch "
            "a pod that would load the lightweight subset.")

    # 1.1 — normal terrain. These three ARE declared by the template.
    mc = _find_container(pod, "mc-server")
    mc_missing = _set_env(mc, {
        "LEVEL_TYPE": "minecraft:normal",
        "GENERATE_STRUCTURES": "true",
        "SPAWN_ANIMALS": "true",
        "SPAWN_NPCS": "true",
    }, append=False)
    if mc_missing:
        raise RuntimeError(
            f"mc-server lacks env entries {sorted(mc_missing)}; the eval world "
            "would silently run the template's flat, structure-free terrain.")

    # 1.1 — fixed seed. The env name is measured (see SEED_ENV); a missing
    # declaration is still refused, because an unseeded run looks reproducible
    # and is not.
    seed_missing = _set_env(mc, {SEED_ENV: str(world.seed)}, append=False)
    if seed_missing:
        raise RuntimeError(
            f"seed env {SEED_ENV!r} is not declared by pod-template.yaml, so the "
            "eval world cannot be made reproducible by this harness. Declare it "
            "in the template (mapped from `level-seed` in the image's "
            "property-definitions.json). Refusing to run an unseeded eval.")

    # 1.2 — the eval bot reaches L3 the way prod's bots do. MEASURED on the
    # live test agent (2026-11-30, `kubectl -n minecraft-test get deploy
    # aibot-agent-test -o jsonpath`, non-secret values only): its bots reach L3
    # through USE_L3_PLAN_LAYER, and SCRIPT_BOTS is what decides whether the
    # plan prompt carries the script section. So this run sets BOTH, exactly as
    # the live deployment does. An earlier version pinned the flag false and
    # cited "prod does not set it"; that was never measured and was wrong.
    # Parity matters because the eval's job is to measure production's planner
    # on production's prompt, not a reduced one.
    agent = _find_container(pod, "agent")
    world.l3_mechanism = "SCRIPT_BOTS"
    _set_env(agent, {
        "SCRIPT_BOTS": world.bot_name,
        "USE_L3_PLAN_LAYER": "true",
        "AIBOT_PLANS_DIR": PLANS_DIR,
        "AIBOT_TRAJECTORY_DIR": TRAJECTORY_DIR,
        "AIBOT_SCRIPTS_DIR": SCRIPTS_DIR,
        "L4_ENABLED": "false",
    }, append=True)

    # 1.2 — the frontier arm, ONLY when this trial explicitly asked for it.
    # Both vars must be non-empty or `frontier_enabled()` stays False; setting
    # one alone would leave the pod silently on the local arm while the report
    # said otherwise, so an incomplete request is refused rather than half-applied.
    fm, fu = world.frontier_model, world.frontier_url
    if fm or fu:
        if not (fm and fu):
            raise RuntimeError(
                "frontier arm requested with only one of model/url "
                f"(model={fm!r}, url={fu!r}); both are needed or the pod runs "
                "the local arm while the trial claims frontier. Refusing.")
        _set_env(agent, {"L3_FRONTIER_MODEL": fm, "L3_FRONTIER_URL": fu},
                 append=False)

    # 1.2 — agent pinned by digest when given. `latest` + Always is what the
    # template ships, and it is exactly how an eval drifts off the image whose
    # harness was reviewed.
    if world.agent_digest:
        agent["image"] = world.agent_digest
        agent["imagePullPolicy"] = "IfNotPresent"
    return pod


# ── lifecycle ───────────────────────────────────────────────────────────────


EVAL_LABEL_SELECTOR = "test-world=true"
EVAL_DB_PREFIX = "botmemory_test_eval_"


def sweep_leftovers(keep: str = "") -> dict:
    """Delete eval pods and eval databases left by an earlier run.

    Why this exists: the runner's try/finally cannot run when the runner is
    SIGKILLed, so a killed trial leaves a 10Gi pod and its database. On
    2026-11-30 a 15 s foreground probe did exactly that and it stood for 20
    minutes until found by hand. The pod deadline (activeDeadlineSeconds) reaps
    the pod eventually; this sweep is what makes the NEXT run start clean
    immediately, and it is the only thing that reclaims the database, which no
    deadline covers.

    Scope is the eval label only (`test-world=true`): the live test server and
    the prod database carry neither, and a sweep that could reach them is not
    worth the convenience. `keep` spares one pod by name (the caller's own).

    Returns the arithmetic it actually performed, so a "swept" that deleted
    nothing cannot be mistaken for a clean cluster.
    """
    import world as world_mod

    result = {"pods_found": [], "pods_deleted": [], "dbs_found": [],
              "dbs_deleted": [], "errors": [], "kept": keep}

    proc = _kubectl("get", "pods", "-n", NAMESPACE, "-l", EVAL_LABEL_SELECTOR,
                    "-o", "name", timeout=30)
    if proc.returncode != 0:
        result["errors"].append(f"listing eval pods failed: {proc.stderr.strip()[:300]}")
        return result
    # `kubectl -o name` prints `pod/<name>` or a count line on no match.
    names = [ln.split("/", 1)[1].strip() for ln in (proc.stdout or "").splitlines()
             if ln.strip().startswith("pod/")]
    result["pods_found"] = names

    for pod in names:
        if pod == keep:
            continue
        d = _kubectl("delete", "pod", pod, "-n", NAMESPACE,
                     "--grace-period=10", "--ignore-not-found", timeout=120)
        if d.returncode == 0:
            result["pods_deleted"].append(pod)
        else:
            result["errors"].append(f"delete pod {pod}: {d.stderr.strip()[:200]}")

    # Databases: the pod name carries the run name, and the db is derived from
    # the run name with '-' -> '_'. Query for the prefix, never construct a name
    # and hope: an eval db whose pod is already gone still matches here.
    listing = _psql_databases()
    if listing.get("error"):
        result["errors"].append(listing["error"])
        return result
    dbs = [d for d in listing["databases"] if d.startswith(EVAL_DB_PREFIX)]
    result["dbs_found"] = dbs
    for db in dbs:
        sw = _psql_scalar(f'DROP DATABASE IF EXISTS "{db}";')
        if sw.get("error"):
            result["errors"].append(f"drop db {db}: {sw['error']}")
        else:
            result["dbs_deleted"].append(db)
    return result


def _psql_databases() -> dict:
    """Every database name, read with the same UNQUOTED-name convention
    `_psql_scalar` writes with."""
    listing = _psql_scalar("SELECT datname FROM pg_database;")
    if listing.get("error"):
        return listing
    names = [ln.strip() for ln in (listing.get("value") or "").splitlines() if ln.strip()]
    return {"databases": names}


def _psql_scalar(sql: str) -> dict:
    """Run one SQL statement against the cluster's pgvector as aibot.

    Reached with `kubectl exec` into the pgvector pod rather than a local
    psql: this VM has no client and no route. A command failure is returned as
    `error`, never as an empty result — "the query could not run" and "the
    query found nothing" are different facts and the sweep must not merge them.
    """
    proc = _kubectl("exec", "-n", "minecraft-test", "deploy/pgvector", "--",
                    "psql", "-U", "aibot", "-d", "postgres", "-Atc", sql, timeout=60)
    if proc.returncode != 0:
        return {"error": (proc.stderr or proc.stdout or "").strip()[-300:] or "psql failed"}
    return {"value": (proc.stdout or "").strip()}


def create_eval_world(name: str, bot_name: str, seed: int = 20261130,
                      agent_digest: str = "", ttl: int = DEFAULT_RUN_TTL,
                      task_timeout_s: int = 1800,
                      frontier_model: str = "",
                      frontier_url: str = "") -> EvalWorld:
    """Create the run's single pod. Does NOT wait for it to boot.

    The per-run database is created with the SAME helper `world.py` uses, so
    there is one definition of "a test db" and not a second one that can drift.
    """
    import world as world_mod

    w = EvalWorld(name=name, bot_name=bot_name, seed=seed,
                  agent_digest=agent_digest, ttl=ttl,
                  task_timeout_s=task_timeout_s,
                  frontier_model=frontier_model, frontier_url=frontier_url)
    pod = patch_pod(_load_template(), w)

    # One TestWorld, built from the bare run name, is the single source of the
    # db name. Do NOT pass w.test_db back into TestWorld: __post_init__
    # prepends botmemory_test_ again, which produced a real double-prefixed
    # database (botmemory_test_botmemory_test_eval_<name>) while w.test_db
    # reported the single-prefixed one. Create and drop agreed only because
    # both double-wrapped; w.test_db itself was wrong.
    tw = world_mod.TestWorld(name=f"eval-{name}")
    w.test_db = tw.test_db
    world_mod.create_test_db(tw)
    _set_env(_find_container(pod, "agent"),
             {"PG_DSN": world_mod._test_dsn(tw)},
             append=False)

    # The eval bot must EXIST as a profile, or the agent boots only the five
    # image bots and nothing ever acts on the order. There is no zz-eval.json
    # in the repo or the image: `load_profiles()` globs PROFILES_DIR for
    # *.json, and with the image's own profiles that is axiom/forge/mystic/
    # scout/tiller. Measured on run 4: `All 5 bots started`, no Evaluator, so
    # the order sat in the queue and the run measured nothing. `SCRIPT_BOTS`
    # naming a bot is not the same as that bot existing.
    #
    # The mount is a ConfigMap, not the image dir: the image filesystem is
    # not ours to write at boot. It carries ONLY the eval bot, so the run has
    # exactly the one bot a 1x1 trial means — no sibling bot can pick up the
    # order or consume GPU the measurement is for.
    _write_eval_profile(w, pod)

    proc = subprocess.run(["kubectl", "apply", "-n", w.namespace, "-f", "-"],
                          input=yaml.dump(pod), capture_output=True, text=True, timeout=30)
    if proc.returncode != 0:
        raise RuntimeError(f"Failed to create eval pod: {proc.stderr.strip()[:400]}")
    return w


def model_tags(world: EvalWorld, timeout: int = 30) -> dict:
    """The tags the in-cluster ollama actually serves, read at trial time.

    Why inside the pod: this VM has no route to the cluster Service, and the
    agent container already reaches OLLAMA_URL for every completion. Reading
    the LIST rather than trusting EVAL_MODEL is the point — a model named in
    a profile is a request, and a tag that was renamed or removed on the
    server would otherwise show up as a mystery failure mid-plan.

    Returns {"names": [...], "raw_count": N}. Raises HarnessError if the
    endpoint cannot be read: an unreadable tags list is not "no models".
    """
    # order_path does not import eval_world, so this cannot cycle. Both the
    # error type and the in-pod runner are already defined there; a second
    # copy here would drift from the one the order path reports with.
    from order_path import HarnessError, _run_python_in_pod

    source = (
        "import json, os, requests\n"
        "u = (os.getenv('OLLAMA_URL') or '').rstrip('/') + '/api/tags'\n"
        "r = requests.get(u, timeout=20)\n"
        "body = r.json()\n"
        "print(json.dumps({'status': r.status_code, 'models': body}))\n"
    )
    rc, out, err = _run_python_in_pod(world, source, timeout=timeout)
    lines = [ln for ln in (out or "").strip().splitlines() if ln.strip()]
    if rc != 0 or not lines:
        raise HarnessError(
            "could not read /api/tags from the pod, so the trial cannot name "
            f"the model it ran (rc={rc}): {(err or '').strip()[-400:]}")
    reply = json.loads(lines[-1])
    if int(reply.get("status", 0)) != 200:
        raise HarnessError(
            f"/api/tags returned HTTP {reply.get('status')}: "
            f"{str(reply.get('models'))[:300]}")
    models = (reply.get("models") or {}).get("models") or []
    names = [m.get("name") or m.get("model") for m in models if isinstance(m, dict)]
    names = [n for n in names if n]
    if not names:
        raise HarnessError(
            "/api/tags returned no model names — this is reported as a "
            "harness fault, not as 'the model is unavailable'")
    return {"names": names, "raw_count": len(models)}


def _write_eval_profile(world: EvalWorld, pod: dict) -> None:
    """Create the ConfigMap the agent's PROFILES_DIR mounts, holding one bot."""
    profile = {
        "name": world.bot_name,
        "model": EVAL_MODEL,
        "specializations": ["gathering"],
        "personality": (
            f"You are {world.bot_name}, a task-following bot in an evaluation "
            "harness. Carry out the order you are given exactly, using your "
            "tools, then report what you did. Do not delegate to other bots; "
            "you are the only bot."),
        "modes": {
            "self_preservation": True,
            "self_defense": True,
            "hunting": False,
            "item_collecting": True,
            "torch_placing": False,
            "cowardice": False,
            "chatter": False,
        },
        "goals": ["Carry out the order you are given, then report it"],
    }
    cm = {
        "apiVersion": "v1",
        "kind": "ConfigMap",
        "metadata": {"name": EVAL_PROFILE_CM,
                     "labels": {"test-world/name": world.pod_name}},
        "data": {"eval.json": json.dumps(profile, indent=2)},
    }
    proc = subprocess.run(
        ["kubectl", "apply", "-n", world.namespace, "-f", "-"],
        input=yaml.dump(cm), capture_output=True, text=True, timeout=30)
    if proc.returncode != 0:
        raise RuntimeError(
            f"could not create the eval bot profile ConfigMap "
            f"({proc.returncode}): {proc.stderr.strip()[:300]}")
    # append=True because PROFILES_DIR is NOT in the template: it is added
    # here. The returned `missing` is still checked, because append=True also
    # means a typo in the container name would report nothing and mount the
    # profile where nothing reads it.
    missing = _set_env(_find_container(pod, "agent"),
                       {"PROFILES_DIR": "/opt/aibot-agent/eval-profiles"},
                       append=True)
    if missing:
        raise RuntimeError(
            f"could not set {sorted(missing)} on the agent container — the "
            "eval bot's profile would be mounted where nothing reads it")



def read_profiles_in_pod(world: EvalWorld, timeout_s: int = 120,
                         poll_s: int = 5) -> dict:
    """Return ``{bot_name: model}`` as the agent's OWN loader resolves it.

    Why this does not wait on the file: a ConfigMap volume is populated by the
    kubelet's atomic writer AFTER the mount exists, and `eval.json` is a
    symlink through `..data`. Waiting on `cat eval.json` observed the file
    readable while `agent.load_profiles()` — a DIFFERENT process, run a moment
    later — still returned [] and reported model None (runs t6, t8, t9,
    2026-11-30). Two probes for one fact can disagree in the window between
    them, so this reads the SAME call the harness is about to trust, and polls
    it until it resolves non-empty.

    This waits on the loader, not on the pod being Ready: the containers run
    long before anything reads the profile, so "pod is up" does not imply
    "profile took". Returns {} if it never resolves within the timeout.
    """
    source = (
        "import json, sys\n"
        "sys.path.insert(0, '/opt/aibot-agent')\n"
        "import agent\n"
        "print(json.dumps({p.get('name'): p.get('model')\n"
        "                  for p in agent.load_profiles() if p.get('name')}))\n"
    )
    deadline = time.time() + timeout_s
    while True:
        proc = _kubectl("exec", "-i", "-n", world.namespace, world.pod_name,
                        "-c", "agent", "--", "python3", "-B", "-",
                        input_text=source)
        if proc.returncode == 0 and (proc.stdout or "").strip():
            try:
                got = json.loads(proc.stdout.strip().splitlines()[-1])
            except (ValueError, IndexError):
                got = {}
            if got:
                return got
        if time.time() >= deadline:
            return {}
        time.sleep(poll_s)


# Kept as the old name so existing callers/tests keep one definition.
wait_profile_readable = read_profiles_in_pod


# The two switches that decide whether a trial can reach a provider the gateway
# does not route. Both are read from the production `config` module inside the
# pod, not from the env string, so the value asserted is the value the agent's
# own parser produced (config.py:89,98 use a ("true","1","yes") membership
# test; a harness that grepped the string would accept "TRUE " that the agent
# reads as false).
SCORING_FLAGS = ("L4_ENABLED", "SKILL_AUTHOR_ENABLED")


def read_scoring_flags_in_pod(world: EvalWorld, timeout_s: int = 60,
                              poll_s: int = 5) -> dict:
    """Return ``{flag: bool}`` as the agent's own ``config`` resolves it.

    Task 3.2 requires the harness to assert these are false in every arm. The
    assertion belongs here, not in the template, because the template is what we
    MEANT to run and the pod is what we ran: `USE_L3_PLAN_LAYER` sat at "true"
    in the template while `patch_pod` set "false" into the pod, and reading the
    template would have reported the opposite of the truth.

    Returns {} if the values cannot be read; the caller must treat that as a
    harness fault, never as "the flags are false".
    """
    names = ", ".join(repr(n) for n in SCORING_FLAGS)
    source = (
        "import json, sys\n"
        "sys.path.insert(0, '/opt/aibot-agent')\n"
        "import config\n"
        f"names = [{names}]\n"
        "print(json.dumps({n: bool(getattr(config, n, None)) for n in names}))\n"
    )
    deadline = time.time() + timeout_s
    while True:
        proc = _kubectl("exec", "-i", "-n", world.namespace, world.pod_name,
                        "-c", "agent", "--", "python3", "-B", "-",
                        input_text=source)
        if proc.returncode == 0 and (proc.stdout or "").strip():
            try:
                got = json.loads(proc.stdout.strip().splitlines()[-1])
            except (ValueError, IndexError):
                got = {}
            if got:
                return got
        if time.time() >= deadline:
            return {}
        time.sleep(poll_s)


def assert_db_reachable(world: EvalWorld,
                        wait_s: int = DB_READY_WAIT_S,
                        poll_s: int = 5) -> dict:
    """Wait (bounded) for the agent's own log to show its DBs reachable.

    Every trial before 2026-11-30 ran against dead databases and still looked
    like a bot failure: the agent logs `password authentication failed` and
    carries on with no semantic memory and no terrain data, so a stall reads
    as a planner/skill miss. This turns that into a harness error instead.

    WHY A WAIT. The pod reports all-containers-Ready when the agent process is
    up serving, but the agent's planner/bot startup -- which is what prints the
    `Semantic memory: N memories` connect line (agent.py:617) -- can lag
    container-Ready by ~200s on a slow boot (mine_iron smoke5: 39 mod-API
    retries, ~195s, before the line appeared). The old code read the log ONCE at
    container-Ready and refused if the line was not there, so a healthy but
    slow-booting pod was misreported as "databases may be dead". This polls up
    to `wait_s` seconds for the healthy line.

    Distinctions kept precise:
      * a DB-FAILURE line (password auth failed / unavailable) is fatal at
        once -- waiting will not fix a wrong password, so it raises immediately.
      * only a MISSING healthy line after the full bounded wait is the
        "no DB" refusal; it now names the wait time, so a slow boot is visible
        in the row rather than hidden.

    Reads the log only -- no file is written, because this runs before the
    trial's log dir exists.
    """
    deadline = time.time() + max(0, wait_s)
    started = time.time()
    text = ""
    while True:
        proc = _kubectl("logs", "-n", world.namespace, world.pod_name,
                        "-c", "agent", "--tail", "4000", timeout=60)
        if proc.returncode != 0:
            raise RuntimeError(
                f"could not read the agent log to check DB reachability "
                f"(kubectl rc={proc.returncode}): {(proc.stderr or '').strip()[:300]}")
        text = proc.stdout or ""
        # A failure line is decisive immediately: no amount of waiting makes a
        # rejected password succeed.
        bad = [ln for ln in text.splitlines()
               if _DB_FAILURE_PATTERN.search(ln)]
        if bad:
            raise RuntimeError(
                "the eval pod cannot reach its databases — this trial would "
                "measure a bot running without semantic memory or terrain data, "
                f"not the planned behaviour. Lines ({len(bad)}): "
                + " | ".join(ln.strip()[:200] for ln in bad[:4]))
        healthy = [ln for ln in text.splitlines()
                   if _DB_HEALTHY_PATTERN.search(ln)]
        if healthy:
            return {"db_failures": 0, "healthy_lines": len(healthy),
                    "waited_s": round(time.time() - started, 1),
                    "sample": healthy[-1].strip()[:200]}
        if time.time() >= deadline:
            break
        time.sleep(poll_s)
    waited = time.time() - started
    raise RuntimeError(
        "no 'Semantic memory:' connect line in the agent log after waiting "
        f"{round(waited, 1)}s (cap {wait_s}s), so DB reachability was never "
        "demonstrated; refusing to score a trial whose databases may be dead")


def assert_scoring_flags(world: EvalWorld) -> dict:
    """Raise unless both gateway-bypass switches are off in the live pod.

    A trial with either switch on can spend a provider call outside the
    gateway, which would escape the arm's model tag and quietly measure a
    different model than the report names. That is a harness fault, so it
    raises rather than scoring the trial.
    """
    got = read_scoring_flags_in_pod(world)
    if not got:
        raise RuntimeError(
            "could not read L4_ENABLED/SKILL_AUTHOR_ENABLED from the agent "
            "config; cannot prove the trial stayed on the arm's model tag")
    on = {k: v for k, v in got.items() if v}
    if on:
        raise RuntimeError(
            f"gateway-bypass switch(es) enabled in the eval pod: {on}. A "
            "trial with these on can call a provider outside the gateway and "
            "escape the arm's model tag; refusing to score it.")
    return got


def wait_booted(world: EvalWorld, timeout_s: int = 1200, poll_s: int = 10) -> bool:
    """Wait for every container ready. False on timeout or terminal phase.

    Raises nothing: a boot that did not finish is a result the caller records.
    """
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            data = _kubectl_json("get", "pod", world.pod_name, "-n", world.namespace)
        except Exception:
            time.sleep(poll_s)
            continue
        status = data.get("status", {})
        if status.get("phase") in ("Failed", "Unknown"):
            return False
        statuses = status.get("containerStatuses", []) or []
        expected = len(data["spec"]["containers"])
        if len(statuses) >= expected and all(s.get("ready") for s in statuses):
            return True
        time.sleep(poll_s)
    return False


# ── 1.3 — boot time and memory peak, MEASURED ───────────────────────────────


def _init_container_terminations(world: EvalWorld) -> list:
    """Why the pod's init containers stopped, in the order they are declared.

    Each entry: {"name", "state", "reason", "exit_code", "oom_killed",
    "message", "limit_memory", "last_log"} where `state` names which
    termination the values came from — `terminated` (current) or
    `lastState.terminated` (a restart, which is what an OOMKilled init
    container leaves behind before the kubelet gives up).

    NOTHING HERE RAISES. This runs on the boot-failure path, where the pod may
    be half-created or already gone; a probe that raised would replace the
    "boot failed" verdict with a harness error and lose the very evidence it
    was fetched to add. Every unreadable field records why instead.
    """
    try:
        data = _kubectl_json("get", "pod", world.pod_name, "-n", world.namespace)
    except Exception as exc:  # noqa: BLE001 — evidence must never break the verdict
        return [{"name": "*", "state": "unreadable",
                 "reason": f"pod read failed: {type(exc).__name__}: {exc}"}]

    spec = data.get("spec", {}) or {}
    status = data.get("status", {}) or {}
    limits = {}
    for c in (spec.get("initContainers") or []):
        lim = ((c.get("resources") or {}).get("limits") or {}).get("memory")
        if lim:
            limits[c.get("name")] = lim
    statuses = {}
    for cs in (status.get("initContainerStatuses") or []):
        statuses[cs.get("name")] = cs

    if not limits and not statuses:
        return [{"name": "*", "state": "unreadable",
                 "reason": "pod carried neither initContainers nor "
                           "initContainerStatuses (already deleted?)"}]

    out = []
    for name in limits or statuses:
        cs = statuses.get(name)
        if not cs:
            out.append({"name": name, "state": "no status",
                        "limit_memory": limits.get(name)})
            continue
        entry = {"name": name, "limit_memory": limits.get(name)}
        for state_name in ("lastState", "state"):
            term = (cs.get(state_name) or {}).get("terminated")
            if not term:
                continue
            entry.update({
                "state": f"{state_name}.terminated",
                "reason": term.get("reason"),
                "exit_code": term.get("exitCode"),
                "oom_killed": term.get("oomKilled") or term.get("reason") == "OOMKilled",
                "message": (term.get("message") or "")[:400] or None,
            })
            # Only the PREVIOUS attempt's log is still retrievable once a
            # container has restarted; the current attempt's log is what the
            # pod shows normally and is not needed for a post-mortem reason.
            if state_name == "lastState":
                try:
                    logs = _kubectl("logs", "-n", world.namespace, world.pod_name,
                                    "-c", name, "--previous", "--tail=5", timeout=20)
                    entry["last_log"] = (logs.stdout or "").strip()[-400:] or None
                except Exception as exc:  # noqa: BLE001
                    entry["last_log"] = f"unreadable: {type(exc).__name__}"
            break
        out.append(entry)
    return out


def measure_boot(world: EvalWorld, timeout_s: int = 1200) -> dict:
    """Measure boot time and the mc-server memory peak of the live eval pod.

    boot_s: (Ready lastTransitionTime − pod creationTimestamp), both cluster
    timestamps, so a slow kubectl run does not inflate it.
    memory_peak_bytes: the cgroup's own recorded peak, read from inside the
    container. A JVM's RSS is not its commit; the cgroup peak is the number a
    `limits.memory` must clear, and it is what the report must carry.
    Both are {"value","source"} or None with the reason it is None.
    """
    result = {"boot_s": None, "boot_source": "", "memory_peak_bytes": None,
              "memory_peak_source": "", "ready_at": None,
              "memory_anon_bytes": None, "memory_anon_source": "",
              "memory_inactive_file_bytes": None,
              "agent_image": None, "agent_image_source": ""}
    if not wait_booted(world, timeout_s):
        result["boot_source"] = f"pod did not reach all-containers-ready within {timeout_s}s"
        result["agent_image_source"] = ("unreadable: pod never reached Ready, so no "
                                        "running agent container was read")
        # A boot failure's CAUSE belongs in the trial record, not only in a
        # kubectl session somebody ran afterwards. The rerun-2 cause was
        # `mod-sync` OOMKilled (exit 137) against a 128Mi limit, and finding
        # that took hand forensics on one trial; every other failed trial in
        # that run still says only "boot failed". Read the reason here.
        result["init_containers"] = _init_container_terminations(world)
        return result

    data = _kubectl_json("get", "pod", world.pod_name, "-n", world.namespace)
    start = _parse_rfc3339(data.get("metadata", {}).get("creationTimestamp", ""))
    ready_raw = ""
    for cond in data.get("status", {}).get("conditions", []) or []:
        if cond.get("type") == "Ready" and cond.get("status") == "True":
            ready_raw = cond.get("lastTransitionTime", "")
    result["ready_at"] = ready_raw or None
    ready = _parse_rfc3339(ready_raw) if ready_raw else None
    if start is not None and ready is not None:
        result["boot_s"] = round(ready - start, 1)
        result["boot_source"] = ("status.conditions[Ready].lastTransitionTime − "
                                 "metadata.creationTimestamp")
    else:
        result["boot_source"] = (f"unreadable timestamps (creation={data.get('metadata', {}).get('creationTimestamp')!r}, "
                                 f"ready={ready_raw!r})")

    # The image the agent container is ACTUALLY running, read from the live pod
    # once every container is ready. A repo-pinned digest records what was
    # requested, and the tag it came from can drift; this is what ran. Read
    # after readiness on purpose: imageID is set when the container is created,
    # which precedes Ready (and is empty while PodInitializing), so a read any
    # earlier records a non-answer as an answer.
    #
    # Enumerate every container and report the ones present on a miss, rather
    # than filtering by a guessed name -- a filtered miss prints nothing and
    # cannot be told from "the container is absent".
    agent_image = None
    agent_image_source = ""
    statuses = (data.get("status", {}) or {}).get("containerStatuses", []) or []
    present = [c.get("name", "") for c in statuses]
    for cs in statuses:
        if cs.get("name") == "agent":
            image = cs.get("imageID") or ""
            if image and cs.get("ready") is True:
                agent_image = image
                agent_image_source = ("status.containerStatuses[agent].imageID "
                                      "(live pod, container ready)")
            elif not image:
                agent_image_source = ("unreadable: agent imageID empty "
                                      "(container not created yet)")
            else:
                agent_image_source = (f"unreadable: agent imageID present but "
                                      f"container not ready (ready={cs.get('ready')!r})")
    if agent_image is None and not agent_image_source:
        agent_image_source = (f"unreadable: no agent containerStatuses; "
                              f"present={present}")
    result["agent_image"] = agent_image
    result["agent_image_source"] = agent_image_source

    peak = _kubectl("exec", "-n", world.namespace, world.pod_name, "-c", "mc-server", "--",
                    "sh", "-c", "cat /sys/fs/cgroup/memory.peak 2>/dev/null || "
                                "cat /sys/fs/cgroup/memory/memory.max_usage_in_bytes 2>/dev/null || true")
    raw = (peak.stdout or "").strip()
    if raw.isdigit():
        result["memory_peak_bytes"] = int(raw)
        result["memory_peak_source"] = "mc-server cgroup memory.peak (running peak, bytes)"
    else:
        result["memory_peak_source"] = (
            "unreadable: neither memory.peak nor memory.max_usage_in_bytes returned "
            f"a number (rc={peak.returncode})")

    # `anon` is the part a limit must actually clear: page cache is reclaimable,
    # anonymous memory is not. A peak at 100% of the limit is normal when the
    # excess is `inactive_file`; the same peak with `anon` at the limit is an
    # OOM waiting for the next allocation. Peak alone cannot tell those apart,
    # which is why the report carries both.
    stat = _kubectl("exec", "-n", world.namespace, world.pod_name, "-c", "mc-server", "--",
                    "sh", "-c", "cat /sys/fs/cgroup/memory.stat 2>/dev/null || "
                                "cat /sys/fs/cgroup/memory/memory.stat 2>/dev/null || true")
    fields = {}
    for line in (stat.stdout or "").splitlines():
        key, _, val = line.partition(" ")
        if val.strip().isdigit():
            fields[key] = int(val.strip())
    if "anon" in fields:
        result["memory_anon_bytes"] = fields["anon"]
        result["memory_anon_source"] = "mc-server cgroup memory.stat anon (bytes, at read time)"
        # Kept separately so a reader can see WHY the kernel was not forced to
        # kill: reclaimable page cache under the same limit.
        result["memory_inactive_file_bytes"] = fields.get("inactive_file")
    else:
        result["memory_anon_bytes"] = None
        result["memory_anon_source"] = (
            "unreadable: memory.stat carried no `anon` key "
            f"(rc={stat.returncode}, keys={sorted(fields)[:8]})")
    return result


# ── in-pod API helpers ──────────────────────────────────────────────────────


def _render_api_source(path: str, body: dict | None, method: str) -> str:
    """The in-pod program that performs one mod-API call.

    Split out from `_api_json` so a test can execute the REAL generated source
    against a stub `requests` and assert what is sent (see ApiJsonBodyTest).
    """
    return (
        "import json, os, sys, requests\n"
        "h = {'Content-Type': 'application/json'}\n"
        "k = os.getenv('MOD_API_KEY')\n"
        "if k:\n    h['X-API-Key'] = k\n"
        f"r = requests.{method.lower()}('http://localhost:3100{path}',"
        # The body is embedded as its JSON source, evaluated by the remote
        # interpreter. A `json.dumps(json.dumps(...))` round-trip yields the
        # STRING '{"items": []}' rather than a dict, so `requests` posts a
        # string and every endpoint sees no fields at all (measured: the
        # inventory POST answered "restore requires items", never restored).
        + (f" data={json.dumps(body)!r}.encode()," if body is not None else "")
        + " headers=h, timeout=15)\n"
        "print(r.text)\n"
    )


def _api_json(world: EvalWorld, path: str, body: dict | None = None,
              method: str = "GET") -> dict:
    """Call the mod API from INSIDE the agent container via localhost:3100.

    Made with Python + `requests` piped over stdin, NOT curl or wget: the agent
    image has neither (measured — `wget: not found`, no curl on PATH), and a
    shell one-liner would add quoting layers on top of a missing binary.
    """
    source = _render_api_source(path, body, method)
    proc = subprocess.run(
        ["kubectl", "exec", "-i", "-n", world.namespace, world.pod_name,
         "-c", "agent", "--", "python3", "-B", "-"],
        input=source, capture_output=True, text=True, timeout=60)
    text = (proc.stdout or "").strip()
    try:
        return json.loads(text) if text else {"_rc": proc.returncode,
                                              "_err": (proc.stderr or "")[-300:]}
    except json.JSONDecodeError:
        return {"_unparsed": text[:300], "_rc": proc.returncode}


def bot_status(world: EvalWorld) -> dict:
    return _api_json(world, f"/bot/{world.bot_name}/status")


# ── 1.4 — per-trial isolation ───────────────────────────────────────────────


def reset_plan_memory(world: EvalWorld, trial: str) -> dict:
    """Give a trial a plan/trajectory root empty of any previous trial's data.

    Plan memory is FILE-based: `plan_store` rebuilds its index from
    `$AIBOT_PLANS_DIR/archive/*.json`, so deleting DB rows leaves the next trial
    replaying the previous one's template (M-1). This removes both roots and
    reads the file count back — the rm "ran" is not the answer, the readback is.
    """
    script = (
        "set -e; "
        + " ".join(f"rm -rf {r}; mkdir -p {r}/archive;" for r in (PLANS_DIR, TRAJECTORY_DIR))
        + f" n=$(find {PLANS_DIR} {TRAJECTORY_DIR} -type f | wc -l); "
          'if [ "$n" -ne 0 ]; then echo "DIRTY:$n"; exit 3; fi; echo CLEAN'
    )
    proc = _kubectl("exec", "-n", world.namespace, world.pod_name, "-c", "agent", "--",
                    "sh", "-c", script)
    out = (proc.stdout or "").strip()
    return {"clean": proc.returncode == 0 and out.endswith("CLEAN"),
            "output": out or (proc.stderr or "").strip()[:200]}


@dataclass
class ResetReport:
    ok: bool
    checks: dict
    failures: list

    # What "the reset took" means. Named, because the trial report has to quote
    # the number AND its home rather than a literal buried in an expression.
    #
    # These are a HARNESS gate, not a verdict: `criteria_eval` later grades the
    # bot against its own position tolerance (criteria_eval.py:176, horizontal
    # |dx|+|dz| <= 4, vertical dy <= 6). Every one of these numbers must be
    # strictly TIGHTER than the grader's, or the reset would call an arena
    # "restored" that the grader then judges the bot against and misses -- a
    # harness fault wearing a bot failure. Tested: ResetArenaToleranceTest.
    #
    # vertical 2.0 < 6: the teleport lands within a block, and the grader's 6
    # exists because GOTO tolerates a Y adjustment to safe ground.
    # horizontal 1.5 per axis is at most |dx|+|dz| = 3.0 < 4, and in practice 0:
    # a teleport is a write to exact coordinates, not a walk.
    TOLERANCE_HORIZONTAL = 1.5
    TOLERANCE_VERTICAL = 2.0
    TOLERANCE_SOURCE = (
        "eval_world.ResetReport.TOLERANCE_HORIZONTAL/VERTICAL: harness gate "
        "for a teleport read-back, tighter than the grader's "
        "criteria_eval.py:176 (|dx|+|dz|<=4, dy<=6) so a reset never approves "
        "an arena the verdict would then miss")


def reset_arena(world: EvalWorld, *, x: float, y: float, z: float,
                inventory: list[dict] | None = None) -> ResetReport:
    """Restore the bot's inventory and position, and verify both by readback.

    The block/world half of the arena is the CALLER's (task 4.x supplies the
    task-specific restore via the mod's command surface); this function covers
    the two things every task shares. Order matters: the inventory is cleared
    before any give, and the position is written last so it is the last thing
    to move. A reset that "ran" is not a reset that happened: each step is read
    back and a miss is named in `failures`.
    """
    checks: dict = {}
    failures: list = []

    cleared = _api_json(world, f"/bot/{world.bot_name}/inventory", {"items": []}, "POST")
    checks["inventory_cleared"] = cleared.get("status") == "inventory_restored"
    if not checks["inventory_cleared"]:
        failures.append(f"inventory_cleared: {cleared.get('status') or cleared.get('error') or cleared}")

    have = _api_json(world, f"/bot/{world.bot_name}/inventory")
    checks["inventory_readback_empty"] = not (have.get("inventory") or [])

    if inventory:
        gave = _api_json(world, f"/bot/{world.bot_name}/give", {"items": inventory}, "POST")
        checks["inventory_given"] = gave.get("status") == "given"
        if not checks["inventory_given"]:
            failures.append(f"inventory_given: {gave.get('error') or gave}")

    teleport_resp = _api_json(world, f"/bot/{world.bot_name}/teleport",
                              {"x": x, "y": y, "z": z}, "POST")
    # Read the position through the SAME tested reader every other caller uses.
    # `bot_status` is the raw cached map and does not promise x/y/z at the top
    # level; reading it here reported (None,None,None) for a teleport that had
    # actually landed, and the reset then failed a trial for a phantom miss.
    try:
        pos = read_bot_position(world, world.bot_name, timeout_s=30, poll_s=1)
        bx, by, bz = float(pos["x"]), float(pos["y"]), float(pos["z"])
    except (WorldReadingError, KeyError, TypeError, ValueError):
        bx = by = bz = None
    checks["bot_position"] = (bx is not None
                              and abs(bx - x) < ResetReport.TOLERANCE_HORIZONTAL
                              and abs(by - y) < ResetReport.TOLERANCE_VERTICAL
                              and abs(bz - z) < ResetReport.TOLERANCE_HORIZONTAL)
    checks["teleport_rc"] = teleport_resp.get("_rc")
    if not checks["bot_position"]:
        # Carry the POST outcome: _api_json reports refusals as {"_rc","_err"}
        # and never raises, so dropping it here loses the reason the bot never
        # moved (2026-12-03 return_to_cleared, live: sent (15,118,0), read
        # back the untouched spawn (0,118,0)).
        detail = ""
        if teleport_resp.get("_rc") not in (None, 0) or "_err" in teleport_resp:
            detail = (f"; teleport POST failed rc={teleport_resp.get('_rc')} "
                      f"err={(teleport_resp.get('_err') or '')[:200]}")
        elif "_unparsed" in teleport_resp:
            detail = f"; teleport POST unparsed: {teleport_resp['_unparsed'][:200]}"
        failures.append(
            f"bot_position: wanted≈({x:.0f},{y:.0f},{z:.0f}) got ({bx},{by},{bz})"
            + detail)

    return ResetReport(ok=not failures, checks=checks, failures=failures)


RETURN_DISPLACE_MIN = 15   # blocks; box half-extent is CLEAR_RADIUS=2, so 15 is clear


def displace_for_return(world: EvalWorld, *, x: float, y: float, z: float,
                        box: dict, distance: int = RETURN_DISPLACE_MIN) -> dict:
    """Move the bot clearly OUTSIDE `box` before a return-to-cleared order (4.6).

    return_to_box is trivially passable if the bot starts INSIDE the box: a bot
    that does nothing stays there and `in_box_ok` returns True (lead 22:48Z,
    reviewer-confirmed). So before a return_to_cleared / o3 order the bot is
    teleported `distance` blocks away on +X, its position read back through the
    same reader reset_arena uses, and the caller MUST refuse to submit the order
    if it is still inside the box -- a trial that starts inside cannot show the
    bot travelled back.

    Returns {"ok", "from", "to", "distance", "inside_after", "failures"}. `ok` is
    False (never silently True) if the teleport did not move the bot outside.
    """
    checks: dict = {}
    failures: list = []
    # +X keeps it simple; `distance` = 15 is well beyond the box half-extent (2),
    # so the bot lands outside in any axis convention.
    tx, ty, tz = float(x) + distance, float(y), float(z)
    # The POST response MUST be kept: _api_json never raises, it returns
    # {"_rc", "_err"} on failure. Discarding it made a refused teleport
    # indistinguishable from a bot that would not move, and the harness could
    # only report "wanted vs got" (2026-12-03 return_to_cleared, live: sent
    # (15,118,0), read back the untouched spawn (0,118,0)).
    teleport_resp = _api_json(world, f"/bot/{world.bot_name}/teleport",
                              {"x": tx, "y": ty, "z": tz}, "POST")
    try:
        # Poll until it MATCHES the target: the teleport applies on the next
        # server tick, and a single immediate read races that tick and can
        # return the pre-teleport position (12-03 return_to_cleared read back
        # (0,118,0) after asking for (15,118,0) though the POST said
        # "teleported"). Same readback tolerance read_bot_position callers use.
        pos = wait_for_bot_position(world, world.bot_name, tx, ty, tz,
                                    timeout_s=30, poll_s=0.5)
        bx, by, bz = float(pos["x"]), float(pos["y"]), float(pos["z"])
    except (WorldReadingError, KeyError, TypeError, ValueError):
        bx = by = bz = None
    moved = (bx is not None
             and abs(bx - tx) < ResetReport.TOLERANCE_HORIZONTAL * 4
             and abs(bz - tz) < ResetReport.TOLERANCE_HORIZONTAL * 4)
    checks["moved"] = moved
    checks["teleport_rc"] = teleport_resp.get("_rc")
    if not moved:
        detail = ""
        if teleport_resp.get("_rc") not in (None, 0) or "_err" in teleport_resp:
            detail = (f"; teleport POST failed rc={teleport_resp.get('_rc')} "
                      f"err={(teleport_resp.get('_err') or '')[:200]}")
        elif "_unparsed" in teleport_resp:
            detail = f"; teleport POST unparsed: {teleport_resp['_unparsed'][:200]}"
        else:
            detail = f"; teleport POST replied {json.dumps(teleport_resp)[:200]}"
        failures.append(
            f"displace: wanted≈({tx:.0f},{ty:.0f},{tz:.0f}) got ({bx},{by},{bz})"
            + detail)
    # The point of displacing: the bot must NOT be inside the box after.
    inside = None
    if bx is not None:
        inside = (box["box_x0"] <= bx <= box["box_x1"]
                  and box["box_y0"] <= by <= box["box_y1"]
                  and box["box_z0"] <= bz <= box["box_z1"])
    checks["outside_after"] = (inside is False)
    if inside is not False:
        failures.append(
            f"displace: bot still inside the box after teleport "
            f"(pos ({bx},{by},{bz}); box {box})")
    return {"ok": not failures, "from": None, "to": [tx, ty, tz],
            "distance": distance, "inside_after": inside,
            "checks": checks, "failures": failures}


def restart_pod(world: EvalWorld) -> bool:
    """Delete-and-recreate THIS eval pod — the reset of last resort.
    Scoped to the eval pod by name: the test server and aibot-agent-test are
    never touched. Used when a reset failed, so the next trial starts from a
    fresh boot instead of measuring a stale arena.
    """
    proc = _kubectl("delete", "pod", world.pod_name, "-n", world.namespace,
                    "--grace-period=10", "--ignore-not-found")
    if proc.returncode != 0:
        return False
    return wait_booted(world, timeout_s=1200)


def destroy_eval_world(world: EvalWorld) -> bool:
    import world as world_mod
    # A graceful pod delete waits for the kubelet to stop the 10Gi server
    # container (SIGTERM, JVM shutdown, grace-period) and then for the API
    # server to confirm removal -- all over an ssh round-trip to the
    # controlplane. Measured: that exceeded the 30s default in the clear_area
    # smoke5 trial, so `kubectl delete` timed out and raised AFTER the task had
    # already passed, discarding a graded result. The delete now gets its own
    # bounded, longer budget (POD_DELETE_TIMEOUT_S). The verdict is already
    # saved to disk before this runs (see run_round_trip: the report is written
    # in a finally BEFORE destroy), so even a failed delete cannot lose it -- but
    # a delete that fits its budget keeps the next trial from racing a stale pod.
    proc = _kubectl("delete", "pod", world.pod_name, "-n", world.namespace,
                    "--grace-period=10", "--ignore-not-found",
                    timeout=POD_DELETE_TIMEOUT_S)
    # The profile ConfigMap is per-run and carries nothing the next run wants;
    # left behind it accumulates one object per run and a later create of the
    # same name would apply over stale data.
    _kubectl("delete", "configmap", EVAL_PROFILE_CM, "-n", world.namespace,
             "--ignore-not-found")
    try:
        # Same single-source rule as create_eval_world: pass the bare run name
        # and let TestWorld derive the one true db name. Re-wrapping
        # world.test_db would double the prefix and drop nothing.
        world_mod.drop_test_db(world_mod.TestWorld(name=f"eval-{world.name}"))
    except Exception:
        pass  # a dropped pod outlives a missing db; report the pod, not the db
    return proc.returncode == 0


# ── evidence the report must carry ──────────────────────────────────────────


def mod_set_identity(world: EvalWorld) -> dict:
    """The eval pod's loaded jar names + sha256, read from /mods inside it.

    What actually loaded, not what the bucket listing claims.
    """
    proc = _kubectl("exec", "-n", world.namespace, world.pod_name, "-c", "mc-server", "--",
                    "sh", "-c", "cd /mods && sha256sum *.jar 2>/dev/null | sort -k2")
    entries = []
    for ln in (proc.stdout or "").splitlines():
        parts = ln.split(None, 1)
        if len(parts) == 2:
            entries.append({"sha256": parts[0], "name": parts[1].strip()})
    digest = hashlib.sha256(
        "".join(f"{e['name']}:{e['sha256']}\n" for e in entries).encode()).hexdigest() if entries else ""
    return {"count": len(entries), "mod_set_hash": digest, "entries": entries}


def agent_startup_evidence(world: EvalWorld) -> dict:
    """The 'L3 path on' line for the eval bot, read from the agent's log.

    A run whose line is absent cannot name the path it measured, so the caller
    fails on found=False rather than reporting a green run.
    """
    proc = _kubectl("logs", world.pod_name, "-n", world.namespace, "-c", "agent",
                    "--tail=4000")
    marker = f"[{world.bot_name}]"
    saw = ""
    for ln in reversed((proc.stdout or "").splitlines()):
        if marker in ln and "planning path" in ln:
            if "L3 path on" in ln:
                return {"found": True, "line": ln.strip()}
            saw = saw or ln.strip()
    return {"found": False,
            "line": saw or f"(no planning-path line for {world.bot_name!r} in the last 4000 log lines)"}


class WorldReadingError(RuntimeError):
    """A world reading a criterion needs could not be taken.

    Separate from a bot failure: a criterion that cannot be built from the
    real world must stop the trial before an order is submitted, so the trial
    never reports a pass or a miss against a coordinate nobody measured.
    """


def read_inventory_counts(world: EvalWorld) -> dict[str, int]:
    """The eval bot's end-of-trial inventory, as {item_id: count}.

    This is the reading the criteria themselves use (`GET
    /bot/<name>/inventory`), so it answers "how many did the bot actually end
    with" in the same units the grader counted. It is evidence, not a verdict:
    the verdict stays with the task's world check. Reading it beside a world
    check is how a grader disagreement gets diagnosed instead of argued
    (mine_stone, smoke6: the bot's checker accepted `minecraft:stone` while
    the criterion names the drop `cobblestone`).

    An unreadable inventory raises WorldReadingError: "could not read" must
    never be reported as an empty backpack.
    """
    reply = _api_json(world, f"/bot/{world.bot_name}/inventory")
    # Not a dict at all means the in-pod program failed; an unparsed or
    # rc-carrying dict means it failed downstream. Either way the read is void.
    if not isinstance(reply.get("inventory"), list):
        raise WorldReadingError(
            f"could not read the bot inventory: {str(reply)[:300]}")
    counts: dict[str, int] = {}
    for slot in reply.get("inventory") or []:
        if not isinstance(slot, dict):
            continue
        item = str(slot.get("item") or slot.get("id") or "").strip()
        if not item:
            continue
        try:
            n = int(slot.get("count") or 0)
        except (TypeError, ValueError):
            n = 0
        counts[item] = counts.get(item, 0) + n
    return counts


# How long a NotFound on `kubectl exec` is treated as "not the pod's final
# word" before read_bot_position raises. Long enough to ride out a caller's
# own sweep-and-recreate, short enough that a lost pod is not polled for the
# whole join timeout (up to 36 execs at 5s).
GONE_GRACE_S: int = 15


def read_bot_position(world: EvalWorld, bot_name: str,
                      timeout_s: int = 180, poll_s: int = 5) -> dict:
    """The bot's live position, read through the product's own `api.status`.

    Returns {"x","y","z","dimension"}. Raises WorldReadingError if it never
    reports a position, rather than letting a caller assume a coordinate.

    Polled, not read once: a freshly joined bot reports position late, and a
    single early read returning None is indistinguishable from a bot that
    never joined.
    """
    source = (
        "import json, sys\n"
        "sys.path.insert(0, '/opt/aibot-agent')\n"
        "import api\n"
        f"st = api.status({json.dumps(bot_name)})\n"
        "p = (st or {}).get('position')\n"
        "print(json.dumps({'position': p, 'dimension': (st or {}).get('dimension')}))\n"
    )
    deadline = time.time() + timeout_s
    last = ""
    gone_since: float | None = None
    while time.time() < deadline:
        proc = _kubectl("exec", "-i", "-n", world.namespace, world.pod_name,
                        "-c", "agent", "--", "python3", "-B", "-",
                        input_text=source)
        rc, out, err = proc.returncode, proc.stdout, proc.stderr
        last = (out or err or "").strip()
        # A NotFound from exec means the POD is gone, not that the bot has not
        # joined yet. Keep polling briefly (a caller's own sweep may be
        # recreating it), but once it has been gone GONE_GRACE_S, fail now with
        # the real reason. Without this, r5q1's give_and_count polled a deleted
        # pod for the full 180s x16 execs and graded it "ERROR (teardown)" --
        # a pod-lost event dressed as a teardown error, and 3.6x the 26-72s
        # the task actually takes.
        if rc != 0 and "NotFound" in (last or ""):
            gone_since = gone_since if gone_since is not None else time.time()
            if time.time() - gone_since >= GONE_GRACE_S:
                raise WorldReadingError(
                    f"pod {world.pod_name!r} is gone (NotFound on kubectl exec "
                    f"for {GONE_GRACE_S}s); the bot cannot report a position. "
                    f"Last output: {last[-200:]!r}")
        else:
            gone_since = None
        if rc == 0:
            lines = [ln for ln in (out or "").splitlines() if ln.strip()]
            if lines:
                try:
                    got = json.loads(lines[-1])
                except json.JSONDecodeError:
                    got = {}
                p = got.get("position")
                if isinstance(p, dict) and all(
                        k in p for k in ("x", "y", "z")):
                    return {"x": p["x"], "y": p["y"], "z": p["z"],
                            "dimension": got.get("dimension")}
        time.sleep(poll_s)
    raise WorldReadingError(
        f"bot {bot_name!r} never reported a position within {timeout_s}s; a "
        f"criterion naming a coordinate could not be built. Last output: "
        f"{last[-200:]!r}")


def wait_for_bot_position(world: EvalWorld, bot_name: str,
                          x: float, y: float, z: float, *,
                          timeout_s: float = 30, poll_s: float = 0.5,
                          tolerance_horizontal: float | None = None,
                          tolerance_vertical: float | None = None) -> dict:
    """Poll the bot's live position until it MATCHES (x,y,z), or time out.

    Why this exists: `read_bot_position` returns the FIRST non-null position it
    sees, which is right for "where is the bot now" but wrong right after a
    teleport. The teleport POST is fire-and-forget on the server thread
    (HttpApiServer schedules `bot.teleport` and replies 200 at once), so the move
    applies on the NEXT server tick. A caller that reads once, immediately,
    races that tick and can return the PRE-teleport position — the 12-03
    return_to_cleared displacement read back the untouched spawn (0,118,0) after
    asking for (15,118,0), a fresh bot teleported the same way moved in <0.5s.
    Poll until the position lands, not until any position is reported.

    Returns the last {"x","y","z","dimension"} seen (caller still checks it is
    within tolerance). Never raises for a position that never arrives — the
    caller decides, exactly as it did with a single read_bot_position call.
    """
    th = (ResetReport.TOLERANCE_HORIZONTAL
          if tolerance_horizontal is None else tolerance_horizontal)
    tv = (ResetReport.TOLERANCE_VERTICAL
          if tolerance_vertical is None else tolerance_vertical)
    deadline = time.time() + timeout_s
    last = None
    while True:
        try:
            pos = read_bot_position(world, bot_name,
                                    timeout_s=max(1, int(timeout_s)),
                                    poll_s=1)
        except WorldReadingError:
            if time.time() >= deadline:
                if last is None:
                    raise
                return last
            time.sleep(poll_s)
            continue
        last = pos
        if (abs(pos["x"] - x) < th and abs(pos["y"] - y) < tv
                and abs(pos["z"] - z) < th):
            return pos
        if time.time() >= deadline:
            return pos
        time.sleep(poll_s)


def read_block_at(world: EvalWorld, bot_name: str, x: int, y: int, z: int) -> str:
    """The block id at (x,y,z) as the MOD reports it, e.g. "minecraft:air".

    Used to prove a placed_block target does not ALREADY hold the wanted
    block: (0,64,0) is likely spawn, and a crafting_table there would satisfy
    the check before the bot acted.
    """
    # api.block_at returns the mod's WHOLE map ({block, x, y, z}), not the id.
    # Passing it straight through json.dumps made this reader return a dict
    # where it promises a string, and the two callers in round_trip crashed on
    # .endswith (goto, t13). Extract the id here, at the one place that knows
    # the mod's shape, so callers get what the signature says.
    source = (
        "import json, sys\n"
        "sys.path.insert(0, '/opt/aibot-agent')\n"
        "import api\n"
        f"r = api.block_at({json.dumps(bot_name)}, {x}, {y}, {z})\n"
        "print(json.dumps(r if not isinstance(r, dict) else {'block': r.get('block'), 'error': r.get('error')}))\n"
    )
    proc = _kubectl("exec", "-i", "-n", world.namespace, world.pod_name,
                    "-c", "agent", "--", "python3", "-B", "-",
                    input_text=source)
    rc, out, err = proc.returncode, proc.stdout, proc.stderr
    lines = [ln for ln in (out or "").splitlines() if ln.strip()]
    if rc != 0 or not lines:
        raise WorldReadingError(
            f"could not read the block at ({x},{y},{z}) (rc={rc}): "
            f"{(err or '')[-200:]!r}")
    try:
        got = json.loads(lines[-1])
    except json.JSONDecodeError:
        raise WorldReadingError(
            f"block read at ({x},{y},{z}) was not JSON: {lines[-1]!r}")
    # The handler answers 200 with {"error": ...} when the read throws. That is
    # a failed read, not a block: returning "" would make it indistinguishable
    # from air and let a caller stage a goto or a place into an unknown spot.
    if isinstance(got, dict) and got.get("error"):
        raise WorldReadingError(
            f"block read at ({x},{y},{z}) failed in the mod: {got['error']!r}")
    block = got.get("block") if isinstance(got, dict) else None
    if not isinstance(block, str) or not block:
        raise WorldReadingError(
            f"block read at ({x},{y},{z}) had no block id: {got!r}")
    return block


def read_surface_y(world: EvalWorld, bot_name: str, x: int, y: int, z: int,
                   max_drop: int = 16) -> float:
    """The Y a bot at (x,y,z) would STAND on, read from the world.

    A just-joined bot reports its position before physics settles it: pass-1 of
    the 5x run reported y=118 above a column whose surface is 114.4, and the
    box built from 118 then rejected the bot standing back at exactly 114.4 --
    the trial was graded a miss for the very terrain it started on.

    So walk DOWN from the reported y to the first non-air cell and return the
    cell above it: the feet position the world supports. Air is "minecraft:air",
    "minecraft:cave_air" or "minecraft:void_air"; anything else -- water, lava,
    a slab -- counts as the surface, and that is deliberate (reviewer 04:19Z):
    the check's band is [surface_y - 1, box_y1], so one block of sink is
    tolerated, and a floor-only rule would sink the anchor BELOW a bot standing
    on a slab or water and reject a legitimate return. The stricter rule is the
    riskier error. A column with no non-air cell within reach raises instead of
    guessing a floor.

    Raises rather than guessing when no floor is found within `max_drop`: a
    fabricated surface would silently mis-place the box, which is the bug this
    function exists to remove.
    """
    airs = ("minecraft:air", "minecraft:cave_air", "minecraft:void_air")
    for dy in range(max_drop + 1):
        yy = y - dy
        if yy < -64:
            break
        if read_block_at(world, bot_name, x, yy, z) not in airs:
            return float(yy + 1)
    raise WorldReadingError(
        f"no surface within {max_drop} blocks below ({x},{y},{z}); the bot's "
        "anti-fall position is not a readable floor and a box built on it "
        "would be misplaced")


def read_footprint_min_surface_y(world: EvalWorld, bot_name: str,
                                 cx: int, cy: int, cz: int, radius: int,
                                 max_drop: int = 16) -> float:
    """The LOWEST standing surface over the clear-box footprint, read from the world.

    The 12-03 5x grid read 25 columns over x,z in [-2,2] from y=118 and found a
    spread of 5 blocks (min 114, max 119): a box anchored on ONE column's
    surface (the spawn column) rejected a bot standing at 114.4 on another
    column of the SAME footprint -- the trial was graded a miss for terrain that
    is inside the box. So the check anchors its y band on the MINIMUM footprint
    surface (lead ruling, 12-03): band [min - 1, box_y1]. Clamping the bottom to
    the lowest column a bot can stand on admits every returned position on that
    terrain, while x/z are untouched so a bot displaced away still fails.

    Reads every column in the (2*radius+1)^2 footprint through `read_surface_y`
    and returns the minimum; raises (like `read_surface_y`) if any column has no
    readable floor within `max_drop`, rather than silently mis-anchoring.
    """
    ys = []
    for dx in range(-radius, radius + 1):
        for dz in range(-radius, radius + 1):
            ys.append(read_surface_y(world, bot_name, cx + dx, cy, cz + dz,
                                     max_drop=max_drop))
    return min(ys)


# ── RCON: reading the world for checks criteria_eval cannot grade ───────────
# Lead ruling 2: clear_area / build_hut / store_in_chest / survive_night are
# judged from the LIVE world over RCON. The connection runs INSIDE the agent
# container (127.0.0.1:25575) and reads RCON_PASSWORD from its own env via
# valueFrom — the harness sends commands and gets text back, and never holds or
# prints the password. This is the only new route into the world, and it is
# read-only: every command here is `execute if`/`data get`/`time query`/`data
# get entity`. No setblock, no summon, no time set.
def _rcon_client_source() -> str:
    """The body of `rcon_client.py`, ready to run as a stdin script.

    The stdin script executes at module scope, so the client's top-level
    `def connect` / `def command` land in the script's globals and the command
    loop calls them directly. Docstrings are kept (harmless); the file has no
    `if __name__` block, so nothing executes on import side-effects.
    """
    path = Path(__file__).with_name("rcon_client.py")
    return path.read_text()


# The RCON round-trip runs as `kubectl exec python3 -` inside the agent
# container. Three separate clocks stack up: the ssh round-trip, container
# exec + interpreter startup, and the in-pod socket work (connect + login +
# the commands). The FIRST live come_to_me trial (12-01) died because the exec
# subprocess deadline was the RCON socket timeout alone, so a healthy exec that
# merely needed a second to start was killed at 10 s before the login packet
# was ever written — reported as a bare TimeoutExpired, which reads like a dead
# server. The exec budget must exceed the socket budget by the startup margin.
RCON_EXEC_MARGIN_S = 30
# A batch of read-only commands runs in ONE exec. After the settle fix a single
# `execute if block` reply ends in ~settle (well under a second), so budget
# generously per command; a 125-cell clear-area scan then needs ~2s live, not
# the 40s a single-command budget allowed before the 12-01 smoke2 stall.
RCON_PER_CMD_BUDGET_S = 3
# The mc-server's RCON port binds during boot, before the world has loaded and
# the RCON handler answers; a connect there opens TCP then times out on the
# login reply. That window is a boot race, not a dead server, so retry the
# whole exec within this bound and only then declare RCON unavailable.
RCON_BOOT_WINDOW_S = 90
RCON_BOOT_RETRY_S = 10
# Per-reply socket budget for the interactive world-state reads (tp, data get
# entity, data get block). The 10 s default that fits a `list` or a bare block
# probe was too tight for `data get entity <name> Pos` on a 311-mod server
# under load: the 12-01 come_to_me re-run connected and logged in, sent the tp,
# then timed out waiting for the entity datum 10 s later
# ('RCON_ERROR: TimeoutError: timed out'), which reads as a failed spawn but is
# a slow reply. Entity queries walk the loaded chunk/entity tables, so give them
# their own budget rather than widening every short command.
RCON_ENTITY_TIMEOUT_S = 45


def rcon_commands(world: EvalWorld, cmds: list[str],
                  timeout: int = 10) -> list[str]:
    """Run read-only RCON commands on the eval server; return their replies.

    The commands and the in-pod source travel as one generated script on
    stdin, so nothing is quoted into a shell. The password stays in the pod's
    env (RCON_PASSWORD via valueFrom) and is never part of any payload the
    harness holds. A connect failure or a per-command error raises
    WorldReadingError (UNREAD), never a block or a zero.

    `timeout` is the in-pod SOCKET budget for the FIRST packet of each command.
    The exec subprocess is sized for the WHOLE batch: each command costs at most
    ~settle (a reply then silence) once answered, so N read-only commands need
    roughly N x RCON_PER_CMD_BUDGET_S, not one command's socket timeout. Sizing
    it for a single command (12-01 smoke2) made a 125-cell clear-area scan —
    one exec, 125 `execute if block` reads — time out at a 40s budget even
    though every read answered in under a second, which read as a dead RCON
    handler. A boot-race timeout is still retried for up to RCON_BOOT_WINDOW_S
    before the reading is declared unavailable.
    """
    import subprocess
    script = (
        # The client module travels WITH the script rather than being imported
        # from the image: the agent container has sockets but shipping
        # rcon_client.py into it would change the image under evaluation, and a
        # bare `import rcon_client` failed in-pod (12-01, ModuleNotFoundError).
        # Embedding the file's own source means the pod runs the exact code the
        # unit tests cover — one source of truth, no vendored copy to drift.
        _rcon_client_source() + "\n"
        "import os, sys, json\n"
        f"cmds = json.loads({json.dumps(json.dumps(cmds))})\n"
        "pw = os.environ.get('RCON_PASSWORD', '')\n"
        "out = []\n"
        "try:\n"
        f"    sock = connect('127.0.0.1', 25575, password=pw, timeout={timeout})\n"
        "except Exception as e:\n"
        "    print(json.dumps({'error': 'connect: ' + type(e).__name__ + ': ' + str(e)}))\n"
        "    sys.exit(0)\n"
        "for c in cmds:\n"
        "    try:\n"
        "        out.append(command(sock, c))\n"
        "    except Exception as e:\n"
        "        out.append('RCON_ERROR: ' + type(e).__name__ + ': ' + str(e))\n"
        "sock.close()\n"
        "print(json.dumps({'results': out}))\n"
    )
    exec_deadline = max(timeout + RCON_EXEC_MARGIN_S,
                        len(cmds) * RCON_PER_CMD_BUDGET_S + RCON_EXEC_MARGIN_S)
    waited = 0
    while True:
        try:
            proc = _kubectl("exec", "-i", "-n", world.namespace, world.pod_name,
                            "-c", "agent", "--", "python3", "-B", "-",
                            input_text=script, timeout=exec_deadline)
            break
        except subprocess.TimeoutExpired:
            # A boot-race connect (or a slow exec start) eats the whole exec
            # budget. Retry within the boot window; if it never answers, say so
            # plainly rather than surfacing an opaque subprocess timeout.
            if waited + RCON_BOOT_RETRY_S > RCON_BOOT_WINDOW_S:
                raise WorldReadingError(
                    f"RCON exec did not answer within {RCON_BOOT_WINDOW_S}s "
                    f"(exec budget {exec_deadline}s/attempt) — the server's "
                    "RCON handler never replied")
            time.sleep(RCON_BOOT_RETRY_S)
            waited += RCON_BOOT_RETRY_S
    out = (proc.stdout or "").strip()
    lines = [ln for ln in out.splitlines() if ln.strip()]
    if not lines:
        raise WorldReadingError(
            f"RCON exec returned nothing (rc={proc.returncode}): "
            f"{(proc.stderr or '')[-200:]!r}")
    try:
        parsed = json.loads(lines[-1])
    except json.JSONDecodeError:
        raise WorldReadingError(f"RCON exec output was not JSON: {lines[-1]!r}")
    if isinstance(parsed, dict) and parsed.get("error"):
        raise WorldReadingError(f"RCON unavailable: {parsed['error']}")
    results = parsed.get("results") if isinstance(parsed, dict) else None
    if not isinstance(results, list) or len(results) != len(cmds):
        raise WorldReadingError(
            f"RCON returned {results!r} for {len(cmds)} command(s)")
    return [str(r) for r in results]


def run_commands(world: EvalWorld, cmds: list[str], timeout: int = 10) -> list[str]:
    """Run RCON commands that CHANGE the world (fill, setblock, give, clear).

    Same transport as `rcon_commands`, named separately on purpose: that one is
    documented read-only, and a probe that quietly wrote through it would make
    "the harness never mutates the world during a trial" unreadable from the
    call site. This is used ONLY by the perfect-build probe (lead 12-01 20:41Z
    decision A), never on the trial path -- the trial's own RCON use must stay
    read-only, or a check would be grading blocks the harness put there.
    """
    return rcon_commands(world, cmds, timeout=timeout)


def _read_cells(world: EvalWorld, cells) -> dict[tuple[int, int, int], str | None]:
    """Air/non-air reading for each absolute cell, over one RCON round-trip."""
    cmds = [f"execute if block {x} {y} {z} minecraft:air" for (x, y, z) in cells]
    replies = rcon_commands(world, cmds)
    return {c: _block_from_if_block(r) for c, r in zip(cells, replies)}


def read_daytime(world: EvalWorld) -> int:
    """The server's daytime tick (0..23999), for survive_night's start mark."""
    import world_checks as WC
    (reply,) = rcon_commands(world, ["time query daytime"])
    val = WC.parse_daytime(reply)
    if val is None:
        raise WorldReadingError(f"could not read daytime: {reply!r}")
    return val


class DuskStartFailure(Exception):
    """The world was not put at dusk. A SETUP fault, not a survival verdict.

    Kept a distinct type so a caller books "setup failed" rather than "the bot
    did not survive": a world that never reached dusk says nothing about the
    bot, and grading the order against it would measure the bot on a
    precondition it was never given.
    """


def set_dusk(world: EvalWorld) -> int:
    """Put the eval world's clock at dusk and verify it by readback.

    Returns the daytime read back (which the caller uses as `start_daytime`).
    Raises DuskStartFailure naming the value actually read when the clock is
    not at dusk afterwards. The set uses the same RCON route the rest of the
    harness uses (rcon_commands); `probe_world_checks` already drives
    `time set` through it, so this is not a second mechanism.
    """
    import world_checks as WC
    reply = rcon_commands(world, [f"time set {WC.DUSK_TICK}"])
    got = read_daytime(world)
    # Read it back rather than trusting the set: an RCON reply of "0" is not
    # proof the clock moved, and a trial that starts at noon cannot span a
    # night however well the bot plays.
    # Within a stone's throw of dusk, not exactly on the tick: a running server
    # advances the clock between the set and the read-back, so an equality
    # check fails against a live world. The band is small (a few seconds of
    # ticks) and still far from the noon that makes a night unspannable.
    if abs(got - WC.DUSK_TICK) > _DUSK_READBACK_TOLERANCE_TICKS:
        raise DuskStartFailure(
            f"dusk start did not take: set daytime to {WC.DUSK_TICK}, read "
            f"back {got} (reply {reply!r})")
    return got


def measure_tick_rate(world: EvalWorld, *, probe_ticks: int = 100,
                      timeout_s: float = 60.0) -> float:
    """Measure the server's real tick rate from the world clock.

    Waits for the daytime to advance `probe_ticks` and divides by the elapsed
    wall time. The harness sets no gamerules, so the server's own config decides
    the rate and 20 tps is an assumption; this makes the night window follow the
    real value instead. Raises WorldReadingError if the clock never advances or
    moves backwards, rather than returning a fabricated number.
    """
    import time as _time
    start_tick = read_daytime(world)
    t0 = _time.monotonic()
    while True:
        now = read_daytime(world)
        # daytime wraps at 24000; measure modulo the day so a wrap mid-probe
        # does not read as a backwards clock.
        advanced = (now - start_tick) % 24000
        elapsed = _time.monotonic() - t0
        if advanced >= probe_ticks:
            if elapsed <= 0:
                raise WorldReadingError(
                    f"tick-rate probe elapsed {elapsed!r}s for {advanced} ticks")
            return advanced / elapsed
        # Fail fast on a clock that has not moved AT ALL: a stopped or
        # unreadable clock is a setup fault, and waiting the full window for it
        # hides that fault behind a 60 s stall. A clock that moves too slowly is
        # still waited on (it may be a genuinely loaded server).
        if advanced == 0 and elapsed > _STALLED_CLOCK_GRACE_S:
            raise WorldReadingError(
                f"tick-rate probe: daytime never advanced in "
                f"{elapsed:.1f}s — the clock is stopped or unreadable")
        if elapsed > timeout_s:
            raise WorldReadingError(
                f"tick-rate probe: daytime advanced {advanced} of "
                f"{probe_ticks} ticks in {elapsed:.1f}s — the clock is stopped "
                "or unreadable")
        # Read cadence: a daytime tick is a server tick, so 200 ms of wall time
        # moves several of them at any plausible rate without hammering RCON.
        _time.sleep(0.2)


# ── stand-in player for come_to_me (lead ruling 2026-11-30, 22:43Z) ─────────
#
# "come to me" resolves to the ORDER'S SENDER, not a mark: the planner prompt
# says `use their exact name "{sender}"` (planner.py:511) and the "come to me"
# rule is `Follow <sender_name>` / `goto_player` (planner.py:606,621).
# `goto_player` looks the name up with api.entities(bot, 64.0) (agent.py:4920)
# and falls back to follow. A spawned bot is a BotServerPlayer extends
# ServerPlayer (BotServerPlayer.java:10), so a SECOND spawned bot is a real
# player entity the agent bot can travel to — no mark, no fake-player mod. The
# harness sends the order with sender=that bot's name and grades by the
# distance between the two live entities over RCON.

def spawn_standin(world: EvalWorld, name: str) -> dict:
    """Spawn a second, agent-less bot to be the 'me' in come_to_me.

    Agent-less: `BotManager.spawn(name)` (BotManager.java:34) creates the
    BotServerPlayer and nothing tells it to act, so it stands where it spawned.
    The endpoint is `POST /bots {"name": ...}` (HttpApiServer.java:346).
    """
    out = _api_json(world, "/bots", body={"name": name}, method="POST")
    if not (out.get("status") == "spawned" or out.get("name") == name):
        raise WorldReadingError(
            f"could not spawn stand-in {name!r}: {out}")
    return out


def despawn_standin(world: EvalWorld, name: str) -> dict:
    """Remove the stand-in so it cannot leak into a later trial or check."""
    return _api_json(world, "/bots", body={"name": name}, method="DELETE")


def move_entity(world: EvalWorld, name: str, x: float, y: float, z: float) -> dict:
    """Teleport a spawned entity so it is NOT at the bot's own position.

    Placing the stand-in a few blocks off spawn matters: if it stood where the
    bot already was, "come to me" would be satisfied before the bot moved, and
    near_ok would pass a bot that never travelled. RCON `tp` moves the real
    entity; we read the result back and refuse if it did not land.
    """
    rcon_commands(world, [f"tp {name} {x} {y} {z}"],
                  timeout=RCON_ENTITY_TIMEOUT_S)
    after = read_entity_pos(world, name)
    # Read the position back and require it to be the one we asked for. A
    # silently-refused `tp` (no such entity, bad coords) would otherwise leave
    # the stand-in at spawn, where the "come to me" distance check is beside
    # the bot rather than off from it — a check that measures the wrong place.
    if (round(after["x"]), round(after["y"]), round(after["z"])) != (
            round(x), round(y), round(z)):
        raise WorldReadingError(
            f"stand-in {name!r} is at {after} after tp to ({x}, {y}, {z})")
    return after


def read_entity_pos(world: EvalWorld, name: str) -> dict:
    """A live entity's position via RCON, for grading come_to_me.

    `data get entity <name> Pos` returns something like
    "Evaluator has the following entity data: [12.5d, 64.0d, -3.2d]".
    Parsing to three floats is world_checks.parse_entity_pos's job; here we
    only issue the command and refuse if the target has no such entity (a
    stand-in that failed to spawn must not read as position 0,0,0).
    """
    import world_checks as WC
    (reply,) = rcon_commands(world, [f"data get entity {name} Pos"],
                             timeout=RCON_ENTITY_TIMEOUT_S)
    # A socket timeout here means the command was sent but the reply did not
    # arrive in budget — the server is slow, NOT that the entity is missing.
    # Keep the two apart so a slow read is never reported as a failed spawn.
    if reply.startswith("RCON_ERROR:"):
        raise WorldReadingError(
            f"entity position read for {name!r} got no reply in "
            f"{RCON_ENTITY_TIMEOUT_S}s: {reply!r}")
    parsed = WC.parse_entity_pos(reply)
    if parsed is None:
        raise WorldReadingError(
            f"no position for entity {name!r} (is it spawned?): {reply!r}")
    return parsed


def read_clear_area_volume(world: EvalWorld, cx: int, cy: int, cz: int) -> dict:
    """The 5x5x5 volume around the anchor, for clear_area."""
    import world_checks as WC
    cells = [(x, y, z)
             for x in range(cx - WC.CLEAR_RADIUS, cx + WC.CLEAR_RADIUS + 1)
             for z in range(cz - WC.CLEAR_RADIUS, cz + WC.CLEAR_RADIUS + 1)
             for y in range(cy - WC.CLEAR_HEIGHT, cy + WC.CLEAR_HEIGHT + 1)]
    return {"volume": _read_cells(world, cells)}


def read_hut_regions(world: EvalWorld, cx: int, cy: int, cz: int) -> dict:
    """The block region a hut can occupy, for build_hut.

    `buildShelter` (`BuildBehavior.java:106`) builds from an origin **2 blocks
    in front of the bot** (`origin = player.blockPosition().relative(facing, 2)`)
    and fills `x,z in [0,4]` from that origin. So relative to the bot's stand
    column the hut spans, along the FACING axis, `+2..+6` (origin +2, then 4
    further) and `-2..+2` across it. The harness does not know which way the bot
    faced, so it reads ONE box large enough to contain the hut in ANY of the four
    facings. That box must reach `+6` on every axis (the far wall is `PAD + 2*R`
    blocks out), and `-6` too (the opposite facing). A box that only reached
    `+-(R+PAD)=+-4` -- the previous version -- cut off the hut's far wall
    (z 5..6 with facing +Z) and so rejected the bot's own hut: the #4 bug.
    So the half-extent is `PAD + 2*R`, not `R + PAD`.

    `hut_ok` accepts a 5-wide wall ring found ANYWHERE in this box at the wall
    height. Reading a superset and matching inside it is what makes the check
    read where the build actually is, without trusting a facing the log may not
    carry.
    """
    import world_checks as WC
    r = WC.CLEAR_RADIUS
    pad = WC.HUT_STANDOFF
    reach = pad + 2 * r          # far wall = origin(+pad) + span(2r); see docstring
    cells = [(x, y, z)
             for x in range(cx - reach, cx + reach + 1)
             for z in range(cz - reach, cz + reach + 1)
             for y in range(cy, cy + WC.HUT_WALL_TOP + 1)]
    return {"region": _read_cells(world, cells)}


def read_chests(world: EvalWorld, cx: int, cy: int, cz: int,
                search_radius: int = 4) -> dict:
    """Summed item counts for chests near the anchor, for store_in_chest.

    A chest whose Items could not be read is OMITTED (unread), not counted as
    0 — chest_stored_ok treats only read chests.
    """
    cells = [(x, y, z)
             for x in range(cx - search_radius, cx + search_radius + 1)
             for z in range(cz - search_radius, cz + search_radius + 1)
             for y in range(cy - 1, cy + 2)]
    # First find which cells are chests (one probe per cell), then read Items on
    # only those. `execute if block <pos> minecraft:chest`.
    probes = [f"execute if block {x} {y} {z} minecraft:chest" for (x, y, z) in cells]
    is_chest = [("test passed" in r.lower()) for r in rcon_commands(world, probes)]
    chest_cells = [c for c, yes in zip(cells, is_chest) if yes]
    import world_checks as WC
    items: dict[tuple[int, int, int], int] = {}
    if chest_cells:
        gets = [f"data get block {x} {y} {z} Items" for (x, y, z) in chest_cells]
        for cell, reply in zip(chest_cells, rcon_commands(world, gets)):
            n = WC.parse_chest_items(reply)
            if n is not None:
                items[cell] = n
    # chests_found lets the verdict tell "the bot never placed a chest" (a bot
    # failure) from "a chest exists but its Items could not be read" (a harness
    # fault). The live 16-task smoke hit the first: the bot failed to place a
    # chest, the near-anchor scan found none, and the empty map was mistakenly
    # raised as a harness error instead of scored as a miss.
    return {"items_per_chest": items, "chests_found": len(chest_cells)}


def read_chests_scoped(world: EvalWorld, cx: int, cy: int, cz: int,
                       search_radius: int = 4,
                       extra_half_height: int = 0) -> dict:
    """`read_chests`, never raising, plus WHERE each chest actually was.

    Built for the 12-02 store_in_chest chase (lead call (4)(b)): the bot's own
    CONTAINER_PLACE self-check read a chest at (0,118,0) six lines before its
    duplicate-id placement failed, while the near-anchor scan found none. A
    raise there tells us nothing about whether the chest exists OUTSIDE the
    scan box, so this variant:

      * reports the scan scope (centre, the cell list's min/max) with the result;
      * on any RCON failure records `unreadable`: None, never raises, so the
        runner can book a harness error AND still print the evidence;
      * optionally widens the y range (`extra_half_height`) so a chest at a
        different level is found and its coordinate reported, not guessed.

    `chests_found` keeps `read_chests`' meaning ("chest BLOCKS seen"); the
    spelled-out `chest_cells` are the evidence the verdict omits. `unreadable`
    is a full-read failure (the scan itself could not run), which is the
    harness-fault case; a per-cell Items read that returns nothing stays
    "unread chest" as in `read_chests`. `unparsed` carries the first 500 chars
    of an unparsed Items reply for diagnosis.
    """
    scope = {
        "centre": [cx, cy, cz], "radius": search_radius,
        "y_range": [cy - 1 - extra_half_height, cy + 1 + extra_half_height],
    }
    out = {"items_per_chest": {}, "unparsed": {}, "chests_found": None,
           "chest_cells": [], "scope": scope, "unreadable": None}
    try:
        cells = [(x, y, z)
                 for x in range(cx - search_radius, cx + search_radius + 1)
                 for z in range(cz - search_radius, cz + search_radius + 1)
                 for y in range(cy - 1 - extra_half_height,
                                cy + 2 + extra_half_height)]
        probes = [f"execute if block {x} {y} {z} minecraft:chest"
                  for (x, y, z) in cells]
        is_chest = [("test passed" in r.lower())
                    for r in rcon_commands(world, probes)]
        chest_cells = [list(c) for c, yes in zip(cells, is_chest) if yes]
        out["chest_cells"] = chest_cells
        out["chests_found"] = len(chest_cells)
        import world_checks as WC
        items: dict[tuple[int, int, int], int] = {}
        if chest_cells:
            gets = [f"data get block {x} {y} {z} Items"
                    for (x, y, z) in chest_cells]
            for cell, reply in zip(chest_cells, rcon_commands(world, gets)):
                n = WC.parse_chest_items(reply)
                if n is not None:
                    items[tuple(cell)] = n
                else:
                    out["unparsed"][tuple(cell)] = reply[:500]
        out["items_per_chest"] = items
    except WorldReadingError as exc:
        out["unreadable"] = str(exc)
    return out


# How often the dawn tail samples the clock. The morning window is DAWN_TICK
# ticks wide; at the fastest rate the harness accepts that is ~50 s, and at the
# slowest (TICKS_PER_SECOND_FLOOR = 4) over 4 minutes, so a 3 s poll cannot in
# practice step over it. Kept small because each sample is one RCON round trip
# and the tail is the only part of the trial that spends it.
TAIL_POLL_S = 3.0


def read_night_readings(world: EvalWorld, bot_name: str,
                        start_daytime: int, *,
                        tail_until: float | None = None,
                        tail_ticks_until_wrap: int | None = None,
                        tps: float | None = None,
                        tail_poll_s: float = TAIL_POLL_S,
                        clock=time.time,
                        sleep=time.sleep) -> dict:
    """Daytime + death count for survive_night.

    `deaths` is read from the bot's `DeathTime`-independent proof: the mod's
    `/status` exposes health; a health of 0 (or a missing bot) is a death. We
    count a death if the bot's Health field reads 0. Time comes from RCON.

    THE TAIL. `survive_night_ok` grades on the harness clock, where dawn is
    daytime in [0, DAWN_TICK). A bot that ends its plan when the game's own
    `is_night` first reads false has stopped before the wrap — reasonably, but
    early — so grading at that instant measures a sunrise against a dawn
    predicate and fails a bot that did nothing wrong (r15s1: close at 23015).

    When `tail_until` (a `time.time()` deadline) is given and the first read is
    not yet in the morning window, keep sampling until the clock enters
    [0, DAWN_TICK), the bot dies, or the deadline passes. Then take the end
    readings as today. The tail sends the bot no orders and relaxes no bound.

    ANCHORED TO THE WRAP, NOT ONLY TO THE CLOSE WAIT. `tail_until` alone is the
    survive_night wait measured from the night's start, and a close that TIMES
    OUT returns at that same instant (round_trip sizes the close wait to
    `max(close_timeout, night_wait_s)`), so the tail would expire on its first
    check without sampling and grade the pre-dawn daytime — the r15s1 misgrade
    by the other route. When `tail_ticks_until_wrap` and `tps` are given the
    deadline is extended by the time the clock still needs to reach the wrap
    plus the window, at the MEASURED rate. That keeps the tail inside the night
    already being watched; it does not invent a new bound, and `survive_night_ok`
    is unchanged.

    Misses. Samples are taken every `tail_poll_s`, far under the window's
    duration (~50 s at 20 tps), so in practice one lands inside it. If every
    sample steps over [0, DAWN_TICK) the harness missed the window, which is a
    harness fault and never a bot failure: we raise `WorldReadingError`, which
    the caller books as a harness error. A deadline that expires first is NOT a
    miss — it is graded as today (a fail).

    `clock` and `sleep` are injected so a test drives the wait without a pod.
    """
    import world_checks as WC
    (time_reply,) = rcon_commands(world, ["time query daytime"])
    end_daytime = WC.parse_daytime(time_reply)
    if end_daytime is None:
        raise WorldReadingError(f"could not read daytime: {time_reply!r}")
    close_daytime = end_daytime
    samples = [end_daytime]
    waited = False
    tail_sample_count = 0
    if (tail_until is not None and not _in_morning_window(close_daytime)
            and _is_past_wrap(close_daytime)):
        waited = True
        # Size the deadline to the stretch of night still ahead, so a close
        # that times out at the close wait does not leave a tail that cannot
        # sample. Uses the measured rate; never shortens an existing deadline.
        if tail_ticks_until_wrap is not None and tps:
            tail_until = max(
                tail_until,
                clock() + tail_ticks_until_wrap / tps + TAIL_POLL_S)
        while not _in_morning_window(samples[-1]):
            if clock() >= tail_until:
                break            # graded with survive_night_ok, as today: fail
            sleep(tail_poll_s)
            (tail_reply,) = rcon_commands(world, ["time query daytime"])
            tail_daytime = WC.parse_daytime(tail_reply)
            if tail_daytime is None:
                raise WorldReadingError(
                    "could not read daytime during the dawn tail: "
                    f"{tail_reply!r}")
            samples.append(tail_daytime)
            tail_sample_count += 1
            print(f"    [night] tail sample {len(samples) - 1}: "
                  f"day_time={tail_daytime}", flush=True)
            if _in_morning_window(tail_daytime):
                break
            if _stepped_over_morning_window(samples):
                raise WorldReadingError(
                    "survive_night dawn tail stepped over [0, DAWN_TICK) "
                    f"without a sample inside it (samples {samples}); the "
                    "harness missed the window, so this is a harness error, "
                    "not a bot failure")
            # A death in the tail ends it: the order is to survive, and the
            # harness must not keep watching for a dawn this bot will not see.
            if _bot_is_dead(world):
                break
    end_daytime = samples[-1]
    st = bot_status(world)
    # A dead bot reports health 0; a killed-and-respawned bot is treated as a
    # death for this check (the order is "survive", not "respawn"). If health
    # cannot be READ, we must not default deaths to 0 — that turns "I could not
    # tell whether it died" into "it survived". Raise instead.
    health = _bot_health(st)
    if health is None:
        raise WorldReadingError(
            f"survive_night: bot health not readable from status {st!r}; "
            "refusing to infer 'survived' from a missing reading")
    deaths = 1 if health <= 0 else 0
    return {"start_daytime": start_daytime, "end_daytime": end_daytime,
            "deaths": deaths, "end_health": health,
            # The bot's plan closed at `close_daytime`; when that was before
            # the morning window the harness kept watching, and the report can
            # then say the bot stopped at sunrise.
            "close_daytime": close_daytime,
            "waited": waited,
            # `waited` says the tail was ENTERED; this says it actually
            # sampled, so "watched to dawn" cannot be read from a tail that
            # expired before its first poll.
            "tail_sample_count": tail_sample_count if waited else 0,
            "tail_samples": samples if waited else []}


def ticks_to_wrap(daytime: int) -> int:
    """Ticks from `daytime` forward until the clock passes 24000.

    The dawn the harness grades (survive_night_ok) sits AFTER the wrap, but the
    bot stops on the game's own `is_night` flip, which comes before it. This is
    the distance still to travel before the clock can reach [0, DAWN_TICK).
    """
    return max(0, 24000 - daytime)


def _in_morning_window(daytime: int) -> bool:
    """Is `daytime` inside the dawn window survive_night_ok accepts?"""
    import world_checks as WC
    return 0 <= daytime < WC.DAWN_TICK


def _is_past_wrap(daytime: int) -> bool:
    """Is this close already on the far side of the last 24000 wrap?

    The tail exists to carry a close that happens DURING the night over the
    coming dawn. A close at daytime 6068 is in the middle of the day: the next
    morning window is a full day away, and the night it would be waiting
    through is not the night the goal was about. Waiting for it would let a
    bot that never survived anything be graded on the FOLLOWING day's dawn
    (r16s3 closed at 6068 and was watched to 17098).

    So the tail only runs for a close at or after dusk, where the next wrap
    is the dawn that ends this night.
    """
    import world_checks as WC
    return daytime >= WC.DUSK_TICK


def _stepped_over_morning_window(samples: list[int]) -> bool:
    """Did two consecutive samples jump from night to past dawn, unwatched?

    True when the clock crossed the 24000 wrap and moved beyond DAWN_TICK
    without any sample landing in [0, DAWN_TICK). Two consecutive samples that
    both sit after the wrap and straddle DAWN_TICK prove the window was passed
    between them.
    """
    import world_checks as WC
    for prev, cur in zip(samples, samples[1:]):
        if prev > cur and cur >= WC.DAWN_TICK:
            return True
    return False


def _bot_is_dead(world: EvalWorld) -> bool:
    """A bot whose health reads <= 0 is dead; an unreadable health is not."""
    try:
        health = _bot_health(bot_status(world))
    except Exception:
        return False
    return health is not None and health <= 0


def _bot_health(status: dict):
    for k in ("health", "Health", "hp"):
        v = status.get(k) if isinstance(status, dict) else None
        if isinstance(v, (int, float)):
            return float(v)
    return None


def _block_from_if_block(reply: str) -> str | None:
    """Map an `execute if block`-style reply to a cell reading.

    We ask "is it air": a passed test is air; a failed test is "not air" and we
    do NOT know which block, so we return the sentinel "<not-air>". Both are
    enough for clear_area (anything not air fails the clear). Returning None for
    an ERROR reply keeps an unread cell distinct from a non-air one.
    """
    low = reply.strip().lower()
    if "test passed" in low or low == "true" or "has the following block data" in low:
        return "minecraft:air"
    if "test failed" in low or low == "false":
        return "<not-air>"
    if reply.startswith("RCON_ERROR"):
        return None
    return None

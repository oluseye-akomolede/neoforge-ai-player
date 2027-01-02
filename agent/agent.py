#!/usr/bin/env python3
"""
AI Player Agent — connects ollama to the NeoForge AI Player Mod.
Supports multiple bots from a single process, each with its own
observe → think → act loop running in a separate thread.
"""

import inspect
import json
import os
import re
import threading
import time
import sys
import api
import telemetry
import brain
import memory as mem_module
import prompts
import semantic_memory as sem
import planner
import sessions
import taskboard
import transmute_db
import container_db
import openai_brain
import waypoints
from result_delivery import ResultSlot
from script_say_guard import ScriptSayGuard
from code_time import CodeTimeMeter
from script_report import ReportSender
import mc_items
import terrain_db
import skill_author

# L3 spec-driven planning (shadow-persistence). Plans are written alongside
# the existing decompose flow so the dashboard can surface them. Full Phase 1
# / Phase 2 orchestration is opt-in via plan_orchestrator.execute_task — not
# wired into the think loop yet.
try:
    import plan_store as _plan_store
    import trajectory_log as _trajectory_log
    from plan_schema import Plan as _Plan, Subtask as _Subtask
    _PLAN_PERSIST_OK = True
except Exception as _plan_import_err:
    print(f"[plan-layer] disabled: {_plan_import_err}")
    _PLAN_PERSIST_OK = False
from config import (
    TICK_DELAY, BUSY_POLL_DELAY,
    OBSERVE_ENTITY_RADIUS, OBSERVE_BLOCK_RADIUS,
    MAX_CHAT_HISTORY, MAX_CONVERSATION, OLLAMA_URL, PG_DSN,
    DASHBOARD_ENABLED, DASHBOARD_PORT,
    GLASSES_ENABLED, GLASSES_PORT,
    USE_L3_PLAN_LAYER,
)
import logging as _logging
_logging.basicConfig(
    level=_logging.INFO,
    format="[%(name)s] %(message)s",
)
_logging.getLogger("urllib3").setLevel(_logging.WARNING)
_logging.getLogger("httpx").setLevel(_logging.WARNING)

from dashboard import start_dashboard
from dashboard.state import shared_state
import chat_filter

# Chat command patterns (regex, processed before planner)
# Cap on how much of a planner-written script is echoed to the log at bind
# time. A script may be 64 KiB (runner MAX_SOURCE_BYTES); a log line must stay
# readable, so the source is clipped and SAYS it was clipped -- a silent cut
# would make a truncated script look like a short one.
SCRIPT_LOG_CAP = 4096

# How many times one goal may be re-submitted to the planner after its script
# yielded on an all-refused tick (spec, "A Yielded Goal Returns To The
# Planner"). Without a bound, a goal whose planner keeps answering with a
# script that cannot dispatch would re-plan forever, one worker thread per
# pass -- the spin the requirement names. The value is deliberately small: a
# re-plan is a recovery from one bad script, not a retry loop, and a goal that
# has failed this many times is better left to the taskboard than to a thread
# that never ends. Unmeasured against live trials; sized from the shape of the
# failure (trial 4.1 produced 1 script and 0 plans in six minutes, so any
# bound above 1 would have changed nothing there).
SCRIPT_REPLAN_MAX = 3

# How long a goal may hold the running script before the script resumes on its
# own (spec, "A Script Bot Obeys A Player Order, Then Resumes Its Routine" --
# "A stuck goal cannot hold the script forever"). The hold normally ends when
# the goal is terminal (done, failed, crashed, planner disabled). This is the
# backstop for a goal that never becomes terminal: 10 minutes is longer than
# any normal order and short enough that the owner's routine does not stay
# paused; the orchestrator thread keeps running and its late release is a
# no-op because the hold is already gone.
SCRIPT_HOLD_MAX_S = 600

# Nav shortcut phrases, module-level so the "is this a STOP?" question can be
# asked and tested without driving the whole message loop. The distinction is
# load-bearing: a stop supersedes the goal generation, while follow and goto
# replace the work and must NOT -- advancing on a goto would refuse the bind
# for the new instruction it is about to start.
NAV_FOLLOW_PHRASES = ["follow me", "follow us", "keep following", "come with me",
                      "with me", "escort me", "stick with me", "on me", "form up"]
NAV_GOTO_PHRASES = ["come to me", "come here", "get over here", "come over here",
                    "get to me", "walk to me", "run to me", "tp to me",
                    "to my location", "to me", "come to my"]
NAV_STOP_PHRASES = ["stop following", "go idle", "stand still", "stay here",
                    "stay put", "halt", "wait here", "stop what you"]
NAV_STOP_EXACT = ["stop"]


def is_stop_instruction(text) -> bool:
    """True if `text` is a player's stop.

    `NAV_STOP_EXACT` is exact-match only: "stop" ends the work, while a
    sentence merely containing it does not. `NAV_STOP_PHRASES` are substring
    matches, as they always were.
    """
    low = (text or "").lower().strip()
    return (any(p in low for p in NAV_STOP_PHRASES)
            or any(low == p for p in NAV_STOP_EXACT))

# How many times in a row the SAME action may COMPLETE before the script is
# treated as spinning and the goal is yielded (spec, "A Repeatedly Completed
# Identical Action Yields The Goal"). The signal is the identical action
# completing again, not a diff of world state: position, ages and mob health
# move between ticks for reasons unrelated to whether the action worked, so a
# state-equality test would fire on a slow action or stay silent on a spin.
# An identical completed action is the thing that is wrong -- the script asked
# for work it has already been told is done, so its own completion check is not
# firing. Trial 4.3 (2026-11-22, bot Axiom) re-sent one GOTO 10+ times, each
# COMPLETED, until a human restarted the agent. Sized at 5: above the
# "re-issue once or twice while the world catches up" that a correct script
# sometimes does, and small enough that a broken check yields within seconds.
# Unmeasured against live trials.
SCRIPT_REPEAT_MAX = 5

# Consecutive ticks a bound script may dispatch NOTHING while its goal is
# unfinished before the goal is handed back to the planner. Trial 4.2 retry
# (2026-11-22, TEST, bot Forge) idled until a human restarted the agent: the
# script's wait condition could never become true, so it dispatched nothing on
# every tick and the goal sat unfinished behind it. This is the complement of
# SCRIPT_REPEAT_MAX -- that bounds a script that acts too much, this one a
# script that acts not at all. Sized at 5 for the same reason: a script
# legitimately waits a tick or two for an action it just sent to be reflected,
# but a wait that outlives five consecutive ticks is not going to end.
SCRIPT_IDLE_MAX = 5

# Consecutive ticks one directive may stay ACTIVE before the goal behind it is
# yielded. The in-progress gate above is what stops SCRIPT_IDLE_MAX tearing
# down a legitimate walk, but it is also a hole: a behaviour that never returns
# terminal keeps its status ACTIVE forever, so the idle bound can never fire
# and the goal is held indefinitely.
#
# Reachable, not measured: FOLLOW returns RUNNING by design for every PRESENT
# target -- aboard, within followDistance, and teleport-approach at
# FollowBehavior.java:94/:99/:107 -- and its only terminal exit
# (OFFLINE_GIVEUP_TICKS, :31/:66) needs the target ABSENT. So a script issuing
# FOLLOW <present player>, which action_binding.py allows, keeps the directive
# ACTIVE for as long as the player stays. That is ten lines of control flow
# read from the Java; it is NOT a measured tick count. An earlier version of
# this comment claimed 5000 "driven" ticks, which came from a harness that
# raised TypeError on entry and never entered the method (reviewer correction,
# 2026-11-22 05:06Z) -- so no run established any such figure. The package has
# 38 behavior/ files, of which 36 implement Behavior, one is the interface
# itself and one is BehaviorFactory; Behavior is an interface, so nothing
# inherits a bound.
# Behaviours do not share a unit, so "self-bounded" does not imply "short".
# Reading only tick constants: FollowBehavior.OFFLINE_GIVEUP_TICKS 400 (a
# VANISHED target only -- a present one never reaches it), BrewBehavior
# MAX_WAIT_TICKS 500, GotoBehavior MAX_TICKS 600, WideSearchBehavior
# NAV_TIMEOUT 600, RequisitionBehavior MAX_WAIT 300. Others bound by DURATION
# instead: CombatBehavior DEFAULT_DURATION is 6000 ticks (and getCount()*20
# above that), CultivateBehavior MAX_SECONDS is 86400. A flat 3000 therefore
# cut a working COMBAT in half -- which is why this is a per-type table and
# not one number.
#
# No figure here is a measurement. Tick values are read from the behaviours'
# own constants; minutes are arithmetic from TICK_DELAY (config.py:103, 2.0 s),
# stated so a reader can redo it rather than take it on trust.
#
# This bounds the WAIT, not the work: the directive is not cancelled, only
# unbound from the goal, so re-planning can re-issue it and it stops counting.
#
# FOLLOW is the one behaviour meant to run indefinitely, and a duration bound
# is the wrong instrument for it long-term -- it should be bounded by target
# STALENESS instead (no movement, no proximity change). That needs a mod-side
# signal the agent does not have; this bound is the backstop until then, and
# NC-1 records it (qitem-20261122045802-740b42e3250d56f9).
#
# One number cannot serve both: COMBAT defaults to 6000 ticks
# (CombatBehavior.DEFAULT_DURATION, and getCount()*20 above that), so a flat 3000
# would yield a working fight halfway through -- the false positive the idle
# guard exists to avoid. So each type gets a bound just above its own longest
# legitimate run, and anything unlisted gets the largest. A type missing from the
# table is therefore bounded LOOSELY, never not at all.
SCRIPT_DIRECTIVE_MAX_TICKS = 9000
# The one directive type that is not work in flight. IDLE means the bot is doing
# nothing and waiting, so it must not take a tick from the script that describes
# the same wait more precisely (spec: "An IDLE order in flight does not take the
# pass from its script"). It is deliberately absent from the table below too: it
# has no completion condition of its own, so it is bounded only by the goal's
# per-task deadline, never by a shorter timer invented for it.
_IDLE_TYPE = "IDLE"
SCRIPT_DIRECTIVE_MAX_BY_TYPE = {
    # no self-bound, meant to run while the target is present
    "FOLLOW": 3000,
    # DEFAULT_DURATION 6000, extendable by count*20
    "COMBAT": 9000,
}


def _directive_max_ticks(directive_type: str) -> int:
    """The ACTIVE-tick bound for one directive type."""
    return SCRIPT_DIRECTIVE_MAX_BY_TYPE.get(directive_type, SCRIPT_DIRECTIVE_MAX_TICKS)


def _is_idle_kind(directive: dict) -> bool:
    """True if a bound action asks the bot to stand idle.

    Script actions carry `kind`; directives use `type`. Both are checked so the
    spin-counter exemption cannot be missed by one spelling.
    """
    return str(directive.get("kind") or directive.get("type") or "").upper() == _IDLE_TYPE


def _script_action_key(directive: dict) -> str:
    """A stable identity for one bound action, for the spin counter.

    The bound directive is `{"kind": KIND, ...args}`. `seq` is not inside it
    (it rides beside, in `_last_action_seqs`), so the dict is already free of
    the per-dispatch counter. Sorted keys make the key independent of argument
    order, and json makes nested values (a target list) compare by value, so
    the same GOTO is the same key on every tick and a different one is not.
    """
    import json
    return json.dumps(directive, sort_keys=True, default=str)


def _reported_a_wait(result) -> bool:
    """True when the script reported it is still working, not failing.

    A script says "I am waiting" by returning `{done: false, reason: ...}`
    through `api.result`. That is the script doing its job -- the wait IS the
    goal -- and it is what an idle bound must never treat as a hang, and what
    the result slot must never deliver as an error.

    Distinguishes a REPORTED wait from a SILENT tick: `done: true` is a
    finished goal (not a wait), a throw carries `error: True` (a real failure,
    not a wait), and a plain-text result carries no verdict at all (silent).
    Only an explicit boolean `done` of False qualifies.

    Reads the same `last_result` the result slot reads, so the idle bound and
    the delivery path cannot disagree about whether a wait was reported.
    """
    if not isinstance(result, dict) or result.get("error"):
        return False
    # `st.last_result` is the RAW slot {"text", "truncated"}, not the tick's
    # verdict dict -- it has no `ok` key. Reading `result.get("ok")` here
    # returned None for every call and the exemption never fired, so the idle
    # bound still discarded waiting scripts while the test above stayed green
    # (it asserted a branch the fixture never reached). Delegate to the same
    # parser the delivery path uses, so the two cannot disagree.
    from script_tick import result_verdict
    return result_verdict(result.get("text")) is False


def _script_digest(source: str) -> str:
    """First 16 hex of the source's sha256 -- the same value _revision_of
    derives (script_tick.py:233) and the bind line prints, so a logged source
    can be matched to a file's own sha256 prefix without trusting the line."""
    import hashlib
    return hashlib.sha256(source.encode("utf-8")).hexdigest()[:16]


def _keep_script_source(source: str) -> dict:
    """Write a bound script's full text to `$AIBOT_SCRIPTS_DIR/<digest>.js`.

    The trial keeps this file, so a trial can be explained after the pod is
    gone. It matters most for a PLANNER-AUTHORED script: that text exists only
    in memory, has no path on the pod, and the log's dump of it is clipped by
    design (`_script_excerpt`), so before this a bound planner script left
    nothing behind that could be read back. r16s3 is the case that found this:
    its script could not be named, and the one line that set the branch it
    hung in was above the clip.

    Never raises. A trial must not fail because a diagnostic file could not be
    written, so every failure is RETURNED as a record the caller logs. The
    return value distinguishes "wrote it" from "did not write it" and, for a
    script that was empty, says so rather than reporting an absent file --
    those are different facts and the record must not merge them.
    """
    import os
    digest = _script_digest(source)
    root = os.getenv("AIBOT_SCRIPTS_DIR", "").strip()
    if not root:
        return {"kept": False, "digest": digest,
                "why": "AIBOT_SCRIPTS_DIR is unset, so there is nowhere to keep it"}
    try:
        os.makedirs(root, exist_ok=True)
        path = os.path.join(root, f"{digest}.js")
        with open(path, "w", encoding="utf-8") as f:
            f.write(source or "")
        return {"kept": True, "digest": digest, "path": path,
                "bytes": len((source or "").encode("utf-8"))}
    except OSError as e:
        return {"kept": False, "digest": digest,
                "why": f"could not write it: {e}"}


def _script_excerpt(source: str, cap: int = SCRIPT_LOG_CAP) -> str:
    """The source, clipped to `cap` BYTES on a character boundary, with a
    marker naming how much was dropped."""
    raw = source.encode("utf-8", "replace")
    if len(raw) <= cap:
        return source
    head = raw[:cap].decode("utf-8", "ignore")
    return f"{head}\n... [script truncated at bind: {len(raw) - cap} of {len(raw)} bytes omitted]"


_CMD_REMEMBER = re.compile(
    r"@(all|\w+)\s+remember:\s*(.+)", re.IGNORECASE | re.DOTALL
)
_CMD_AREA = re.compile(
    r"@(all|\w+)\s+area:\s*(.+)", re.IGNORECASE | re.DOTALL
)
_CMD_FORGET = re.compile(
    r"@(all|\w+)\s+forget:\s*(.+)", re.IGNORECASE | re.DOTALL
)

# ── L2 translation layer (l2-mcp) — fail-open helpers ──────────────────────
# Persona render runs on the CPU model (Phase B); error humanization is a
# deterministic table (Phase A). Both degrade to identity/raw on any failure.

_L2_MCP_URL = os.getenv("L2_MCP_URL", "").rstrip("/")

# Chat-voice archetypes (surface form only — facts are preserved by l2-mcp's
# prompt constraints). Distinct from l3_planner.BOT_PERSONAS, which describe
# planning style.
_BOT_VOICES = {
    "axiom": "a precise, logical android",
    "forge": "a terse, no-nonsense dwarven smith",
    "mystic": "an eloquent arcane scholar",
    "scout": "an eager, upbeat explorer",
    "tiller": "a calm, homely farmer",
}


def _l2_persona(text: str, persona: str) -> str:
    """Persona-voice a chat line via l2-mcp. Identity on any failure."""
    if not (_L2_MCP_URL and persona):
        return text
    try:
        import requests as _rq
        r = _rq.post(f"{_L2_MCP_URL}/render/persona",
                     json={"text": text, "persona": persona}, timeout=8)
        r.raise_for_status()
        rendered = r.json().get("rendered", {})
        out = rendered.get("text")
        if out and not rendered.get("fallback"):
            return out
    except Exception:
        pass
    return text


def _l2_humanize_error(raw: str) -> str:
    """Plain-cause error line via l2-mcp's table. Raw text on any failure."""
    if not _L2_MCP_URL:
        return raw
    try:
        import requests as _rq
        r = _rq.post(f"{_L2_MCP_URL}/render/error",
                     json={"error": raw}, timeout=3)
        r.raise_for_status()
        msg = r.json().get("rendered", {}).get("message")
        if msg:
            return msg
    except Exception:
        pass
    return raw


# Shared state across all bot runners (set in run())
_task_board = None
_transmute = None  # TransmuteDB instance
_transmute_tags = {}  # normalized_alias -> registry_id (built at startup)
_container_db = None  # ContainerDB instance
_all_runners = {}  # name -> BotRunner
_terrain = None  # TerrainDB instance
_orchestration_lock = threading.Lock()


# A refused script's source preview: head and tail, because a failure is
# usually at one end (a bad API call near the top, a missing close at the
# bottom) and the middle is the least informative part of a long program.
_SOURCE_HEAD_CHARS = 500
_SOURCE_TAIL_CHARS = 300


def _l3_path_enabled(bot_name):
    """Whether `bot_name` routes through the L3 plan layer. ONE predicate.

    The three call sites (chat gate, L3 acceptance, order lane) must never
    disagree: a bot whose chat is accepted onto L3 but whose order lane still
    reports "disabled" has been handed a goal it cannot order. Delegating to
    `planner.l3_path_enabled` is what keeps them in step -- the alternative,
    three copies of the same condition, is how they drift.

    `USE_L3_PLAN_LAYER` is imported at module scope, so it is read from config
    once at startup; the per-bot half is read at call time.

    The answer is NOT tuple-unpacked here. Several tests patch the whole
    `planner` module to fake `decompose`, which makes this call return a Mock;
    `on, _ = ...` would then raise "not enough values to unpack" and turn a
    fixture into a crash in production code. Anything that is not a 2-tuple is
    treated as "no per-bot answer", which falls back to the flag -- the
    deployment-wide behaviour that existed before this feature.
    """
    answer = planner.l3_path_enabled(bot_name, use_l3_plan_layer=USE_L3_PLAN_LAYER)
    if isinstance(answer, tuple) and len(answer) == 2:
        return bool(answer[0])
    return bool(USE_L3_PLAN_LAYER)


def _is_script_bot(bot_name):
    """Whether `bot_name` is named in `SCRIPT_BOTS` (read at call time).

    This is the spec's definition of "a script bot" -- a bot named in
    `SCRIPT_BOTS`, with a script bound. It is a NAME check only, matching
    `planner.l3_path_enabled`'s own trim/lowercase rule: whether a script is
    actually bound is `_get_script_tick`'s question and is not asked here.
    Used to keep the order acknowledgement a script-bot behaviour: a
    deployment with `USE_L3_PLAN_LAYER=true` routes every bot through L3, and
    "non-script bots are unchanged" means their chat gains no ack line.
    """
    names = os.environ.get("SCRIPT_BOTS", "")
    return (bot_name or "").strip().lower() in {
        n.strip().lower() for n in (names or "").split(",") if n.strip()
    }


def _source_preview(source):
    """Head + tail of a script, newline-escaped, for ONE agent log line.

    This is model output, so it is bounded and flattened: a script containing
    newlines must not forge extra log records, and a large source must not
    flood the pod log. Never call this for anything that reaches
    `response_raw` -- the DPO trainer reads that field.
    """
    if not source:
        return "<empty>"

    def flat(s):
        return s.replace("\r", "\\r").replace("\n", "\\n")

    if len(source) <= _SOURCE_HEAD_CHARS + _SOURCE_TAIL_CHARS:
        return flat(source)
    omitted = len(source) - _SOURCE_HEAD_CHARS - _SOURCE_TAIL_CHARS
    return (flat(source[:_SOURCE_HEAD_CHARS])
            + f" ... [+{omitted} chars omitted] ... "
            + flat(source[-_SOURCE_TAIL_CHARS:]))


class _ScriptHeld(float):
    """The third outcome of `_run_script_tick`: the script is held for a goal.

    The spec ("A held tick MUST be expressible as its own outcome") requires
    this to be distinct from both `True` ("the script handled this tick") and
    `False` ("the script did not run, so the planner may"). Neither is true
    here: the script DID run, it is paused, and the planner owns the goal --
    but not because the script declined. Encoding it as `False` is forbidden
    because that is the fallback path, which would wipe the remembered blob.

    It subclasses float so it is falsy (bool(0.0) is False): the loop's
    `if self._run_script_tick():` still falls through and lets the goal proceed,
    while `result is SCRIPT_HELD` distinguishes the case for callers and tests.
    A single module-level instance is the identity.
    """

    __slots__ = ()

    def __new__(cls):
        return super().__new__(cls, 0.0)

    def __repr__(self):
        return "SCRIPT_HELD"


SCRIPT_HELD = _ScriptHeld()

_orchestrated_messages = {}  # message_text -> coordinator bot name
_ALL_BOTS_RE = re.compile(r"\b(all\s+bots?|every\s*one|every\s+bot|everybody)\b", re.IGNORECASE)
_COUNT_IN_STEP_RE = re.compile(r"(\d+)\s*x\s+|\((\d+)\)|\s(\d+)$")

CHAT_POLL_INTERVAL = 0.25


def reset_all():
    """Reset all bot runners and clear the task board. Called by dashboard."""
    for runner in _all_runners.values():
        runner.reset()
    if _task_board:
        try:
            _task_board.clear_all()
        except Exception:
            pass
    return list(_all_runners.keys())


# The directive params api.set_directive accepts (everything but the positional
# `bot`). Computed once from the REAL function object, at import, and not from
# whatever `api.set_directive` is bound to at call time: a patched or wrapped
# callee reports *args/**kwargs as its signature, which would make the filter
# drop every key. Computed at import so the cost is paid once, not per
# directive.
def _set_directive_params(fn=None):
    """Names api.set_directive accepts as keywords, excluding `bot`."""
    try:
        sig = inspect.signature(api.set_directive if fn is None else fn)
    except (TypeError, ValueError):
        # Unintuitable callee (C function, patched Mock). Fall back to the
        # documented contract rather than returning an empty set, which would
        # silently strip every field. Must be the CALLEE's names: api.py:428
        # takes `directive_type`, not `type`. A fallback carrying `type` would
        # agree with neither the callee nor the caller (reviewer, 2026-11-12).
        return {"directive_type", "target", "count", "radius", "x", "y", "z", "extra"}
    names = {
        n for n, p in sig.parameters.items()
        if n != "bot" and p.kind in (p.POSITIONAL_OR_KEYWORD, p.KEYWORD_ONLY)
    }
    return names or {"directive_type", "target", "count", "radius", "x", "y", "z", "extra"}


class BotRunner:
    """Runs the observe/think/act loop for a single bot in its own thread."""

    def __init__(self, profile):
        self.profile = profile
        self.name = profile["name"]
        self.model = profile.get("model", "qwen3-coder:30b")
        self.specializations = profile.get("specializations", ["general"])
        # Squad binding: a drone carries the name of its officer; an officer
        # carries the names of its drones. Synced from the hive mod's `squads`
        # map by _drone_adoption_worker (source of truth is mod-side).
        self.squad = profile.get("squad", "")            # officer name, or ""
        self.squad_members = list(profile.get("squad_members", []))
        self.chat_history = []
        self.conversation_history = []
        self.memory_entries = []
        self.system_prompt = ""
        self.semantic_mem = None
        self._last_action_results = []
        self._new_messages = []
        self._thread = None
        self._chat_thread = None
        self._stop_event = threading.Event()
        self._chat_event = threading.Event()
        # M2 script mode. `_script_tick` stays None unless the profile names a
        # script AND it loads; every consumer treats None as "no script" and
        # runs the planner exactly as before (task 7.2). Built lazily rather
        # than in __init__ so a broken script file cannot stop a bot booting.
        self._script_tick = None
        self._script_loaded = False
        # Code-time metering (change: coded-agents, task 5.1). One meter per
        # bot, fed ONLY at the script-tick send point (:3731, below the hold
        # check) so a held/paused/deleted/fallen-back script -- none of which
        # sends a tick -- accrues nothing. A tick the runner refuses or times
        # out on DOES count one period (reviewer F-1); billability is 5.4's
        # call. Process-lifetime; the day
        # boundary and restart persistence are undefined in the spec and are
        # reported, not invented (see code_time.py).
        self.code_time = CodeTimeMeter()
        # The report channel's sender (coded-agents 5.6). Built HERE, beside the
        # meter it reports, because a reporter attached only by a test is not a
        # reporter: the wired-in-production requirement says so, and the live
        # test deploy of 2026-11-26 13:30Z showed exactly that failure -- 19
        # green tests, every live bot reporting `none`. NOT conditional: an
        # optional attach is indistinguishable from a missing feature.
        self.script_reporter = ReportSender(api.post_script_report)
        # A script the planner authored, carried as SOURCE TEXT in the process
        # and never written to disk (spec, "A Planner-Authored Script Lives In
        # Memory, Not On Disk"). It is the only form available: the agent has
        # no write path for script source, so a file-backed planner script
        # cannot exist here. Cleared to None on restart by construction --
        # there is nothing to reload it from, which is the spec's stated cost.
        self._planner_script = None
        # A player's "stop" halted the bound script. Not a hold: a hold is
        # owned by a goal and releases when it ends, while this ends the work,
        # so it clears where a NEW goal begins. Keeps a hand-written binding
        # (the player's deployment) without letting it dispatch while stopped.
        self._script_halted_for_stop = False
        # The generation that stop and reset supersede (change:
        # script-lookups-and-results). `_cancel_orchestrator` only signals the
        # run executing NOW; a re-plan started after a stop is a NEW run that
        # never sees an event set before it began, so it bound a script to a
        # goal the player had just stopped (live 2026-11-22 07:01:40Z). A stop
        # and a reset each advance this; a plan run captures it at start and
        # refuses to bind or set a plan once it is stale. Process-lifetime.
        self._goal_generation = 0
        # Result delivery (change: script-lookups-and-results, task 3.8).
        # Per bot, process-lifetime: `reset()` deliberately does NOT clear it.
        # A reset ends a plan and releases a script hold, but it is not an
        # amnesty for the planner-call budget -- see result_delivery.py.
        self._result_slot = ResultSlot()
        # Script say/send content dedupe (change: script-say-dedupe, task 2.1).
        # Per bot, process-lifetime, for the same reason as the result slot:
        # `reset()` ends a plan, not the bot's chat presence, so a reset must
        # not make the bot repeat a line it just said. See script_say_guard.py.
        self._script_say_guard = ScriptSayGuard()
        self._plan_steps = []
        self._plan_step_idx = 0
        self._plan_instruction = ""
        # Glasses status (G2 phase 1): the observe tick owns the last-good
        # carried inventory, its flag and time stamp, the retained observe
        # block list, and when the task last changed. In memory only; a
        # process restart clears them (spec: "Since survives until restart
        # only"). No new runner bookkeeping beyond these four fields.
        self._glasses_inventory = None
        self._glasses_inventory_ok = True
        self._glasses_inventory_ts = None
        self._glasses_blocks = []
        self._glasses_since = None
        self._glasses_prev_instruction = ""
        self._l1_failed_steps = set()
        self._all_failed_steps = set()
        self._l3_retries = 0
        self._l4_escalations = 0
        self._last_failure_context = ""
        self._awaiting_taskboard = False
        self._current_task_id = None
        self._following_player = None
        self._orch_cancel = None  # threading.Event for the live orch:<name> run
        # Set when a stop/reset lands before the orch thread has published its
        # cancel Event (the window between thread spawn and _orch_cancel=...).
        # Without it, _cancel_orchestrator finds None and the stop is lost.
        self._orch_stop_pending = False
        # M3-1g task 9.8: a player goal holds the running script so the planner
        # and the script never act on one intent at once. NOT a reuse of
        # _orch_stop_pending -- that latch has three callers and no cause, so it
        # cannot say WHICH goal holds or release the right one (spec, "The hold
        # MUST carry cause and identity"). The hold is its own state, keyed by
        # the goal that owns it, and the resume consults THAT goal's outcome.
        self._script_hold = None
        # Monotonic per-goal id suffix. A truncated text prefix is NOT an
        # identity: two goals sharing 40 chars would collapse, and a finished
        # goal would then release a still-running goal's hold (the double-issue
        # 9.8 exists to prevent). The counter makes every accepted goal id
        # distinct; the readable prefix stays for logs.
        self._script_hold_seq = 0
        # When the current hold was taken (time.time()), for the
        # SCRIPT_HOLD_MAX_S backstop in _run_script_tick.
        self._script_hold_ts = 0.0
        # Task 2a.15: how many times the CURRENT goal has been re-submitted to
        # the planner after an all-refused script yield. Keyed by goal_id, so a
        # new goal starts from zero rather than inheriting a spent budget. The
        # bound itself is SCRIPT_REPLAN_MAX.
        self._replan_goal_id = ""
        self._replan_attempts = 0
        # Task 2a.15: the goal the current orchestrator worker is driving. Set
        # by _run_orchestrator, because the bind releases the script hold and
        # the hold can no longer name the goal by the time a script yields.
        self._active_goal_id = ""
        self._active_goal_text = ""
        self._cached_inventory = []  # updated on each observe tick
        # The spin counter: the identity key of the one action completed on the
        # last tick, and how many ticks in a row it has completed. Reset by any
        # different action. Bound is SCRIPT_REPEAT_MAX.
        self._script_repeat_key = None
        self._script_repeat_count = 0
        # Consecutive ticks the bound script dispatched nothing. Reset by any
        # dispatch. Bound is SCRIPT_IDLE_MAX.
        self._script_idle_run = 0
        # Consecutive ticks ONE directive has been ACTIVE. Bound is
        # SCRIPT_DIRECTIVE_MAX_TICKS; reset whenever no directive is in flight.
        self._script_active_run = 0
        self._terrain_tick = 0
        self._lock = threading.Lock()
        self._memory_file = os.path.join(
            os.path.dirname(__file__), f"memory_{self.name.lower()}.json"
        )

    def start(self):
        # One line per bot stating whether the planner may write scripts and
        # why. This is the only way a deployment can confirm the per-bot
        # switch took effect from its logs, without reading its manifests
        # back; the three "off" reasons are worded apart on purpose.
        _offered, _why = planner.script_mode(self.name)
        print(f"[{self.name}] {_why}")
        # Routing is a separate decision from offering, so it gets its own line.
        # Without it a deployment sees "script mode off: no runner" and cannot
        # tell whether the bot still reached L3 or fell back to decompose --
        # and with the flag unset in prod, "reached L3 at all" is the new fact.
        _on_l3, _why_l3 = planner.l3_path_enabled(
            self.name, use_l3_plan_layer=USE_L3_PLAN_LAYER)
        print(f"[{self.name}] planning path: {_why_l3}")
        api.spawn(self.name)
        time.sleep(0.5)
        try:
            api.stop(self.name)
        except Exception:
            pass
        self.memory_entries = mem_module.load_from(self._memory_file)

        try:
            if self.profile.get("ephemeral"):
                raise RuntimeError("ephemeral unit — semantic memory skipped")
            self.semantic_mem = sem.SemanticMemory(self.name, OLLAMA_URL, PG_DSN)
            self.semantic_mem.connect()
            stats = self.semantic_mem.stats()
            print(f"[{self.name}] Semantic memory: {stats['total']} memories ({stats['cached']} cached)")
        except Exception as e:
            print(f"[{self.name}] Semantic memory unavailable: {e}")
            self.semantic_mem = None

        self._reload_worked_areas()

        self.system_prompt = prompts.build_system_prompt(self.profile, self.memory_entries)
        self._stop_event.clear()
        self._chat_event.clear()
        self._thread = threading.Thread(target=self._loop, name=f"bot-{self.name}", daemon=True)
        self._chat_thread = threading.Thread(target=self._chat_poll_loop, name=f"chat-{self.name}", daemon=True)
        self._thread.start()
        self._chat_thread.start()
        print(f"[{self.name}] Started (model={self.model})")

    def stop(self):
        self._stop_event.set()
        self._chat_event.set()
        try:
            api.stop(self.name)
            api.despawn(self.name)
        except Exception:
            pass
        if self._thread:
            self._thread.join(timeout=10)
        if self._chat_thread:
            self._chat_thread.join(timeout=5)
        if self.semantic_mem:
            self.semantic_mem.close()
        print(f"[{self.name}] Stopped")

    def _chat_poll_loop(self):
        """Fast-polling thread that watches for incoming chat and signals the main loop."""
        while not self._stop_event.is_set():
            try:
                inbox = api.chat_inbox(self.name)
                msgs = inbox.get("messages", [])
                if msgs:
                    with self._lock:
                        for msg in msgs:
                            entry = f"{msg['sender']}: {msg['message']}"
                            self.chat_history.append(entry)
                            if len(self.chat_history) > MAX_CHAT_HISTORY:
                                self.chat_history.pop(0)
                            self._new_messages.append(entry)
                    self._chat_event.set()
            except Exception:
                pass
            self._stop_event.wait(CHAT_POLL_INTERVAL)

    def reset(self):
        """Clear all planning state, cancel directives, and stop actions."""
        print(f"[{self.name}/reset] Clearing all state")
        # Abort any in-flight orchestrator before clearing local state.
        self._cancel_orchestrator(reason="reset")
        # A reset is terminal like a stop, so it supersedes in-flight runs for
        # the same reason: a re-plan started before this never sees the cancel.
        self._supersede_goal(reason="reset")
        # If there was an active plan, mark it failed on disk before clearing
        if self._plan_steps:
            self._shadow_plan_finalize(success=False)
        self._plan_steps = []
        self._plan_step_idx = 0
        self._plan_instruction = ""
        self._l1_failed_steps = set()
        self._all_failed_steps = set()
        self._current_task_id = None
        self._awaiting_taskboard = False
        self._following_player = None
        # M3-1g task 9.8: a reset is terminal, so it drops any script hold
        # unconditionally -- unlike a goal's terminal state, which releases its
        # own hold only. Without this a reset during a held goal would leave the
        # script paused forever (the "every path must terminate" finding).
        self._clear_script_hold()
        # A reset is terminal exactly as a stop is, and it is the one terminal
        # path that still left the planner's script running: clearing the hold
        # above RELEASES a held script, so a bound planner script then resumed
        # ticking with no plan and no goal to serve (reviewer F-1 on 1e2a789).
        # Same two outcomes as the stop path, for the same reasons: a planner
        # script is unbound outright, a hand-written one is halted and stays
        # bound so the player's deployment is not erased.
        if self._unbind_planner_script():
            print(f"[{self.name}/reset] unbound the planner's script")
        else:
            self._halt_script_for_stop()
        self.conversation_history.clear()
        with _orchestration_lock:
            _orchestrated_messages.clear()
        try:
            api.cancel_directive(self.name)
            api.stop(self.name)
        except Exception:
            pass

    def _handle_chat_commands(self, new_messages):
        """Process special chat commands (remember, area, forget) before the planner.

        Returns a filtered list of messages with consumed commands removed.
        """
        if not new_messages:
            return new_messages
        remaining = []
        for msg in new_messages:
            parts = msg.split(": ", 1)
            if len(parts) < 2:
                remaining.append(msg)
                continue
            sender, text = parts
            if sender == self.name or sender in _all_runners:
                remaining.append(msg)
                continue

            consumed = False

            # @all remember: <knowledge> or @BotName remember: <knowledge>
            m = _CMD_REMEMBER.match(text)
            if m:
                target, content = m.group(1), m.group(2).strip()
                if target.lower() == "all" or target.lower() == self.name.lower():
                    self._inject_knowledge(content, sender)
                    consumed = True

            # @all area: <description> or @BotName area: <x1,y1,z1 to x2,y2,z2>
            if not consumed:
                m = _CMD_AREA.match(text)
                if m:
                    target, content = m.group(1), m.group(2).strip()
                    if target.lower() == "all" or target.lower() == self.name.lower():
                        self._set_work_area(content, sender)
                        consumed = True

            # @all forget: <query> or @BotName forget: <query>
            if not consumed:
                m = _CMD_FORGET.match(text)
                if m:
                    target, content = m.group(1), m.group(2).strip()
                    if target.lower() == "all" or target.lower() == self.name.lower():
                        self._forget_knowledge(content, sender)
                        consumed = True

            if not consumed:
                remaining.append(msg)

        return remaining

    def _inject_knowledge(self, content, sender):
        """Store player-provided knowledge in semantic memory."""
        category = "knowledge"
        if any(w in content.lower() for w in ["at ", "near ", "location", "coords"]):
            category = "location"
        elif any(w in content.lower() for w in ["always ", "never ", "rule", "instruction"]):
            category = "instruction"

        self.memory_entries = mem_module.add_to(
            self.memory_entries, content, self._memory_file
        )
        if self.semantic_mem:
            try:
                mid = self.semantic_mem.store(content, category=category)
                self.semantic_mem.store_shared(
                    f"(from player {sender}) {content}", category=category
                )
                print(f"[{self.name}/knowledge] Stored [{category}]: {content[:80]} (id={mid})")
            except Exception as e:
                print(f"[{self.name}/knowledge] Store error: {e}")
        api.chat(self.name, f"Got it, I'll remember that.")

    def _set_work_area(self, content, sender):
        """Parse and store a work area designation."""
        area_text = f"[instruction] My designated work area: {content}"
        self.memory_entries = mem_module.add_to(
            self.memory_entries, area_text, self._memory_file
        )
        if self.semantic_mem:
            try:
                mid = self.semantic_mem.store(area_text, category="instruction")
                print(f"[{self.name}/area] Set work area: {content[:80]} (id={mid})")
            except Exception as e:
                print(f"[{self.name}/area] Store error: {e}")
        self.system_prompt = prompts.build_system_prompt(self.profile, self.memory_entries)
        api.chat(self.name, f"Work area set: {content[:60]}")

    def _forget_knowledge(self, query, sender):
        """Remove matching knowledge from memory."""
        removed = 0
        self.memory_entries = [
            m for m in self.memory_entries
            if query.lower() not in m.lower()
        ]
        mem_module.save_to(self.memory_entries, self._memory_file)
        if self.semantic_mem:
            try:
                results = self.semantic_mem.recall(query, limit=3)
                for r in results:
                    if r.get("similarity", 0) > 0.7:
                        self.semantic_mem.delete(r["id"])
                        removed += 1
            except Exception as e:
                print(f"[{self.name}/forget] Error: {e}")
        print(f"[{self.name}/forget] Removed {removed} memories matching: {query[:60]}")
        api.chat(self.name, f"Forgot {removed} thing(s) about '{query[:40]}'.")

    def _consume_message(self, msg):
        """Remove a processed message from chat_history so the LLM doesn't replay it."""
        with self._lock:
            try:
                self.chat_history.remove(msg)
            except ValueError:
                pass

    def _maybe_plan(self, new_messages):
        """If new messages contain a player instruction, run the planner."""
        if not new_messages:
            return

        _follow_phrases = NAV_FOLLOW_PHRASES
        _goto_phrases = NAV_GOTO_PHRASES
        _stop_phrases = NAV_STOP_PHRASES
        _stop_exact = NAV_STOP_EXACT

        # ── Pre-scan: find the newest nav shortcut in the batch ──
        # Must run BEFORE any non-shortcut processing, because non-shortcut
        # paths call cancel_directive/stop which queue async server tasks
        # that race with set_directive and wipe the new FOLLOW.
        for msg in reversed(new_messages):
            parts = msg.split(": ", 1)
            if len(parts) < 2:
                continue
            sender, text = parts
            if sender == self.name:
                continue
            from_bot = sender in _all_runners
            if from_bot:
                continue
            text_lower = text.lower().strip()
            is_follow = any(p in text_lower for p in _follow_phrases)
            is_goto = any(p in text_lower for p in _goto_phrases)
            is_stop = is_stop_instruction(text_lower)
            if is_follow or is_goto or is_stop:
                # Abort any in-flight orchestrator first: clearing _plan_steps
                # here only touches THIS thread, while the plan runs on the
                # orch:<name> daemon thread and would otherwise replay for
                # minutes after a "stop".
                self._cancel_orchestrator(reason=f"nav shortcut: {text_lower[:30]}")
                # Only a STOP supersedes the goal generation. This branch also
                # serves follow and goto, which replace the work rather than
                # ending it; advancing there would refuse the bind for the new
                # instruction they are about to start.
                if is_stop:
                    self._note_stop_supersedes(text_lower)
                self._plan_steps = []
                self._plan_step_idx = 0
                self._plan_instruction = ""
                self._l1_failed_steps = set()
                self._all_failed_steps = set()
                if self._current_task_id and _task_board:
                    try:
                        _task_board.release(self._current_task_id)
                    except Exception:
                        pass
                    self._current_task_id = None
                self._awaiting_taskboard = False
                self._consume_message(msg)
                if is_follow or is_goto:
                    # Default: follow the commander. "follow <name>" (not me/us)
                    # targets that unit/player instead — and, being handled here,
                    # runs solo and supersedes any previous follow (Method 1).
                    follow_target = sender
                    mt = __import__("re").search(
                        r"\bfollow(?:ing)?\s+(?:the\s+)?([A-Za-z0-9_]{2,20})", text_lower)
                    if mt:
                        who = mt.group(1)
                        if who not in ("me", "us", "here", "the", "a", "an"):
                            follow_target = who
                    api.set_directive(self.name, "FOLLOW", target=follow_target,
                                     extra={"distance": "3.0"})
                    self._following_player = follow_target
                    api.chat(self.name, f"On my way, {sender}!")
                    print(f"[{self.name}/nav] FOLLOW directive for {follow_target} (shortcut)")
                else:
                    self._following_player = None
                    api.stop(self.name)
                    try:
                        api.cancel_directive(self.name)
                    except Exception:
                        pass
                    # A player's "stop" must stop a script that MINEs or walks,
                    # not only the planner that wrote it. api.stop above halts
                    # the directive server-side; this stops the SCRIPT ticking,
                    # which is what kept running (lead's live TEST log, 11-22
                    # 05:59Z: "stop" logged "plan finalized: cancelled" and the
                    # script kept delivering "suppressed 1 repeat(s)").
                    #
                    # Two outcomes, because the two kinds of script differ:
                    # a planner script is unbound outright (its goal is over),
                    # a hand-written one is HALTED -- `_unbind_planner_script`
                    # cannot reach it, and erasing the player's deployment on a
                    # "stop" would undo a deliberate choice the planner is not
                    # allowed to overwrite (task 2.7).
                    if self._unbind_planner_script():
                        print(f"[{self.name}/nav] stop unbound the planner's script")
                    else:
                        self._halt_script_for_stop()
                    api.chat(self.name, "Stopping. Standing by.")
                    print(f"[{self.name}/nav] Direct stop (shortcut)")
                return

        # ── Normal message processing (no shortcut in this batch) ──
        for msg in reversed(new_messages):
            parts = msg.split(": ", 1)
            if len(parts) < 2:
                continue
            sender, text = parts
            if sender == self.name:
                continue
            text_lower = text.lower().strip()
            # No raw length gate: short real instructions ("go", "dig", "mine")
            # are legitimate. is_pure_pleasantry already drops empty/blank/ack
            # noise ("k", "ok") — a length test here only lost real short chat.
            # Skip only messages that are *entirely* a pleasantry/ack — not any
            # message that merely STARTS with one. The old prefix test dropped
            # "Hi Mystic! Who are you?" (startswith "hi "), silently and with no
            # log line, so a real question to the bot got no reply (P4, 2026-09-30).
            if chat_filter.is_pure_pleasantry(text, self.name):
                print(f"[{self.name}/chat] ignored (pleasantry): {text!r}")
                continue

            from_bot = sender in _all_runners

            # Player commands always override current work — but not an
            # active follow.  Only explicit shortcuts (follow/goto/stop,
            # handled in the pre-scan above) should break out of follow mode.
            if not from_bot and not self._following_player:
                self._plan_steps = []
                self._plan_step_idx = 0
                self._plan_instruction = ""
                self._l1_failed_steps = set()
                self._all_failed_steps = set()
                if self._current_task_id and _task_board:
                    try:
                        _task_board.release(self._current_task_id)
                    except Exception:
                        pass
                    self._current_task_id = None
                self._awaiting_taskboard = False
                try:
                    api.cancel_directive(self.name)
                except Exception:
                    pass

            # If a bot sent us a task board notification, claim the task and
            # use pre-planned steps if available (skips re-decomposition).
            if from_bot and "Task #" in text and "for you:" in text:
                try:
                    task_id_str = text.split("Task #")[1].split()[0].rstrip(":")
                    tb_task_id = int(task_id_str)
                    if _task_board:
                        task_data = _task_board.get(tb_task_id)
                        if task_data and task_data.get("status") in ("done", "in_progress", "failed"):
                            self._consume_message(msg)
                            continue
                        _task_board.start(tb_task_id)
                        self._current_task_id = tb_task_id
                        if task_data and task_data.get("plan_steps"):
                            self._plan_steps = task_data["plan_steps"]
                            self._plan_step_idx = 0
                            self._plan_instruction = task_data.get("description", text)
                            self.conversation_history.clear()
                            step_list = "\n".join(f"  {i+1}. {s}" for i, s in enumerate(self._plan_steps))
                            print(f"[{self.name}/taskboard] Claimed task #{tb_task_id} with pre-planned steps:\n{step_list}")
                            api.system_chat(self.name, f"Task #{tb_task_id}: {len(self._plan_steps)} steps", "yellow")
                            self._consume_message(msg)
                            return
                except (ValueError, IndexError):
                    pass
                text = text.split("for you:", 1)[1].strip()

            # Recall relevant memories to give the planner context
            memory_context = ""
            if self.semantic_mem:
                try:
                    memory_context = self.semantic_mem.recall_for_prompt(text, limit=6)
                except Exception as e:
                    print(f"[{self.name}/planner] memory recall error: {e}")

            # L3 spec-driven planning bypass: when the flag is on, every addressed
            # bot independently spawns its own plan_orchestrator worker. No central
            # coordinator picking — the priority queue in llm-gateway serializes GPU
            # access, and per-bot plan files isolate execution state. Players can
            # tell "all bots do X" and every bot runs its own plan in parallel; or
            # "@Forge build Y" and only Forge proceeds.
            if _l3_path_enabled(self.name) and not from_bot and not self._following_player:
                text_lower = text.lower()
                addressed_by_name = self.name.lower() in text_lower
                applies_to_all = bool(_ALL_BOTS_RE.search(text))
                # If no specific bot is named AND no all-bots pattern, only the bot
                # the chat was directly aimed at responds. Single-bot direct
                # addressing is handled by Minecraft's chat target system, so if
                # we're seeing this message at all and no other bot is named, we
                # assume it's for us.
                other_bot_named = any(
                    n.lower() in text_lower and n != self.name
                    for n in _all_runners
                )
                if applies_to_all or addressed_by_name or (not other_bot_named):
                    # Talk/Order split (fix: bots must be able to just talk).
                    # "Mystic, tell me about yourself" is addressed to the bot,
                    # but it is conversation, not an instruction — planning it
                    # produced a 1-step IDLE plan and no reply. One cheap L3
                    # classification decides; only "task" starts a plan.
                    if self._is_chat_message(text):
                        print(f"[{self.name}/chat] L3 plan layer: conversation, replying in character")
                        self._reply_in_character(text)
                        self._consume_message(msg)
                        return
                    print(f"[{self.name}/orchestrator] L3 plan layer accepting: {text[:80]}")
                    self._plan_instruction = text
                    # Task 9.8: hold the script BEFORE the planner thread starts,
                    # so _run_script_tick cannot dispatch a script action into a
                    # goal the planner already owns. The SAME goal_id is handed
                    # to the run, so the run releases exactly this hold on exit.
                    _goal_id = self._new_goal_id(sender, text)
                    self._begin_script_hold(_goal_id, text)
                    self._ack_player_order(sender, text)
                    shared_state.push_event({"bot": self.name, "type": "l3_plan_dispatched", "instruction": text[:100]})
                    t = threading.Thread(
                        target=self._run_orchestrator,
                        args=(text, sender),
                        kwargs={"goal_id": _goal_id},
                        name=f"orch:{self.name}",
                        daemon=True,
                    )
                    t.start()
                else:
                    print(f"[{self.name}/orchestrator] L3 plan layer: {text[:60]} — not addressed to me, skipping")
                self._consume_message(msg)
                return

            # Bot-to-bot messages: NEVER orchestrate (prevents delegation loops).
            # Only use orchestrator for real player instructions when multiple bots available.
            # Skip orchestration entirely if following — the follow shortcut already
            # handled the nav command; entering orchestration here would call api.stop()
            # on non-coordinator bots and race-cancel the FOLLOW directive.
            if not from_bot and not self._following_player and len(_all_runners) > 1 and _task_board:
                # Only ONE bot orchestrates per player message — the rest wait for task board.
                # If the message addresses a bot by name, that bot MUST be coordinator.
                msg_key = text.strip().lower()[:100]
                addressed_bot = None
                for name in _all_runners:
                    if name.lower() in msg_key:
                        addressed_bot = name
                        break

                with _orchestration_lock:
                    coordinator = _orchestrated_messages.get(msg_key)
                    if coordinator is None:
                        if addressed_bot and addressed_bot != self.name:
                            # Another bot is addressed — defer to them
                            _orchestrated_messages[msg_key] = addressed_bot
                            is_coordinator = False
                            coordinator = addressed_bot
                        else:
                            _orchestrated_messages[msg_key] = self.name
                            is_coordinator = True
                        if len(_orchestrated_messages) > 50:
                            oldest = list(_orchestrated_messages.keys())[:25]
                            for k in oldest:
                                _orchestrated_messages.pop(k, None)
                    else:
                        is_coordinator = (coordinator == self.name)

                if not is_coordinator:
                    print(f"[{self.name}/orchestrator] Skipping — {coordinator} is coordinating this task")
                    try:
                        api.stop(self.name)
                        api.system_chat(self.name, f"Waiting for tasks from {coordinator}...", "gray")
                    except Exception:
                        pass
                    self._plan_steps = []
                    self._plan_step_idx = 0
                    self._plan_instruction = ""
                    self._awaiting_taskboard = True
                    self._consume_message(msg)
                    self.conversation_history.clear()
                    return

                print(f"[{self.name}/orchestrator] Coordinating: {text[:80]}")
                api.system_chat(self.name, f"Orchestrating: {text[:60]}...", "gold")
                shared_state.push_event({"bot": self.name, "type": "orchestrate", "message": text[:120]})
                profiles = [r.profile for r in _all_runners.values()]
                tc = _transmute.get_context_string() if _transmute else ""
                inv_context = self._gather_all_inventories()
                orch_steps = planner.orchestrate(self.model, text, profiles, memory_context, tc, inv_context, sender=sender)

                # If the user addressed this bot by name, keep all "any" steps
                text_lower = text.lower()
                user_addressed_me = self.name.lower() in text_lower

                # "All bots" enforcement: if the user wants every bot to do the SAME task,
                # ensure every bot gets a step with evenly-split counts.
                # Skip if the LLM already assigned diverse roles to many bots (role-based instruction).
                all_bot_names = list(_all_runners.keys())
                num_bots = len(all_bot_names)
                specific_assigns = {s.get("assign") for s in orch_steps if s.get("assign", "any") != "any" and s.get("assign") in _all_runners}
                unique_steps = {re.sub(r'\d+', '', s.get("step", "")).strip().lower() for s in orch_steps}
                is_role_based = len(specific_assigns) >= 3 and len(unique_steps) >= 3
                if _ALL_BOTS_RE.search(text) and num_bots > 1 and not is_role_based:

                    # Extract total count from the user instruction (e.g. "50" from "channel 50 ...")
                    instr_count_match = re.search(r"\b(\d+)\s*x?\s+", text)
                    total_from_instruction = int(instr_count_match.group(1)) if instr_count_match else None

                    # Use a template step from the LLM output
                    template_step = orch_steps[0] if orch_steps else {"step": text, "specialization": "any"}
                    step_text = template_step["step"]

                    # Calculate per-bot share
                    per_bot = total_from_instruction // num_bots if total_from_instruction else None
                    remainder = total_from_instruction % num_bots if total_from_instruction else 0

                    # Inject count into step text — find where to put "Nx " or replace existing count
                    def _inject_count(step, count):
                        if count is None:
                            return step
                        existing = _COUNT_IN_STEP_RE.search(step)
                        if existing:
                            g = existing.group(1) or existing.group(2) or existing.group(3)
                            return step[:existing.start()] + step[existing.start():existing.end()].replace(g, str(count), 1) + step[existing.end():]
                        # No count in step — insert "Nx " after the action verb
                        verb_match = re.match(r"(\w+\s+)", step)
                        if verb_match:
                            return step[:verb_match.end()] + f"{count}x " + step[verb_match.end():]
                        return f"{count}x {step}"

                    new_steps = []
                    for i, bot_name in enumerate(all_bot_names):
                        bot_count = per_bot + (1 if i < remainder else 0) if per_bot else None
                        new_steps.append({
                            "step": _inject_count(step_text, bot_count),
                            "assign": bot_name,
                            "specialization": template_step.get("specialization", "any"),
                        })
                    orch_steps = new_steps
                    print(f"[{self.name}/orchestrator] All-bots redistribution: {num_bots} bots, {per_bot}/ea" +
                          (f" (+1 for first {remainder})" if remainder else "") +
                          f": {[(s['assign'], s['step'][:50]) for s in orch_steps]}")

                # Inject grid-slicing info for coordinated WIDE_SEARCH steps
                ws_count = sum(1 for s in orch_steps if re.search(r"wide\s+search", s["step"], re.IGNORECASE))
                if ws_count > 1:
                    ws_idx = 0
                    for s in orch_steps:
                        if re.search(r"wide\s+search", s["step"], re.IGNORECASE):
                            s["step"] = f"{s['step']} [grid {ws_idx}/{ws_count}]"
                            ws_idx += 1
                    print(f"[{self.name}/orchestrator] Injected grid slicing for {ws_count} WIDE_SEARCH steps")

                my_steps = []
                # Group steps by assigned bot for batch delegation
                bot_steps = {}  # bot_name -> [(step_desc, spec), ...]
                for s in orch_steps:
                    assigned = s.get("assign", "any")
                    step_desc = s["step"]
                    spec = s.get("specialization", "any")

                    keep = (assigned == self.name
                            or assigned not in _all_runners
                            or (assigned == "any" and user_addressed_me))
                    if keep:
                        my_steps.append(step_desc)
                    else:
                        bot_steps.setdefault(assigned, []).append((step_desc, spec))

                # Post one task per bot with pre-planned steps (skips decompose)
                delegated = []
                for assigned, steps_specs in bot_steps.items():
                    step_descs = [s[0] for s in steps_specs]
                    spec = steps_specs[0][1]  # use first step's specialization
                    summary = f"{text[:60]} ({len(step_descs)} steps)"
                    task_id = _task_board.post(
                        description=summary,
                        created_by=self.name,
                        specialization=spec,
                        assigned_to=assigned if assigned != "any" else None,
                        plan_steps=step_descs,
                    )
                    BotRunner.send_bot_message(
                        self.name, assigned,
                        f"Task #{task_id} for you: {summary}"
                    )
                    delegated.append((assigned, summary))
                    step_list = ", ".join(s[:40] for s in step_descs)
                    print(f"[{self.name}/orchestrator] Delegated to {assigned} (task #{task_id}, {len(step_descs)} steps): {step_list}")
                    shared_state.push_event({"bot": self.name, "type": "delegated", "to": assigned, "task_id": task_id, "steps": step_descs[:5]})

                # Broadcast orchestration summary to chat
                for assigned, desc in delegated:
                    api.system_chat(self.name, f"{assigned} -> {desc[:50]}", "aqua")
                if my_steps:
                    self._plan_steps = my_steps
                    self._plan_step_idx = 0
                    self._plan_instruction = text
                    self._l4_escalations = 0
                    self.conversation_history.clear()
                    step_list = "\n".join(f"  {i+1}. {s}" for i, s in enumerate(my_steps))
                    print(f"[{self.name}/orchestrator] My steps ({len(my_steps)}):\n{step_list}")
                    for i, s in enumerate(my_steps):
                        api.system_chat(self.name, f"#{i+1}: {s[:50]}", "dark_aqua")
                else:
                    print(f"[{self.name}/orchestrator] All steps delegated to other bots")
                self._consume_message(msg)
            else:
                # L3 spec-driven planning path (per bot: USE_L3_PLAN_LAYER for
                # the whole deployment, or this bot named in SCRIPT_BOTS).
                # Spawns a worker thread that drives plan_orchestrator.execute_task
                # to completion using this bot's mod API for dispatch.
                if _l3_path_enabled(self.name):
                    if self._is_chat_message(text):
                        print(f"[{self.name}/chat] L3 plan layer: conversation, replying in character")
                        self._reply_in_character(text)
                        self._consume_message(msg)
                        return
                    print(f"[{self.name}/orchestrator] dispatching to L3 plan layer: {text[:80]}")
                    self._plan_instruction = text
                    # Task 9.8: hold the script BEFORE the planner thread starts;
                    # the same goal_id rides along so the run releases this hold.
                    _goal_id = self._new_goal_id(sender, text)
                    self._begin_script_hold(_goal_id, text)
                    self._ack_player_order(sender, text)
                    shared_state.push_event({"bot": self.name, "type": "l3_plan_dispatched", "instruction": text[:100]})
                    t = threading.Thread(
                        target=self._run_orchestrator,
                        args=(text, sender),
                        kwargs={"goal_id": _goal_id},
                        name=f"orch:{self.name}",
                        daemon=True,
                    )
                    t.start()
                    self._consume_message(msg)
                    return

                print(f"[{self.name}/planner] Decomposing: {text[:80]}")
                if memory_context and memory_context != "No relevant memories.":
                    print(f"[{self.name}/planner] Using {memory_context.count(chr(10))+1} memories as context")
                tc = _transmute.get_context_string() if _transmute else ""
                inv_context = self._get_my_inventory_summary()
                steps = planner.decompose(self.model, text, memory_context, tc, inv_context, sender=sender, bot_name=self.name)
                # M3-2 step (a): the planner may answer with a program instead
                # of steps. Bind it in memory and let the script path run; do
                # not fall through to plan execution, which would drive an
                # empty step list and quietly do nothing.
                planner_script = getattr(steps, "script", None)
                if planner_script:
                    if self._bind_planner_script(planner_script):
                        self._consume_message(msg)
                        return
                    # Not bound (a hand-written script wins, or it failed its
                    # dry tick). Fall through with whatever steps accompanied
                    # it -- normally none, so the planner keeps running.
                self._plan_steps = steps
                self._plan_step_idx = 0
                self._plan_instruction = text
                self._l4_escalations = 0
                self.conversation_history.clear()
                step_list = "\n".join(f"  {i+1}. {s}" for i, s in enumerate(steps))
                print(f"[{self.name}/planner] Plan ({len(steps)} steps):\n{step_list}")
                shared_state.push_event({"bot": self.name, "type": "plan_created", "instruction": text[:100], "steps": [s[:80] for s in steps]})
                self._shadow_plan_write()
                self._consume_message(msg)
            return

    def _run_planner_for_pass(self, new_msgs):
        """The loop's planner entries for one pass (task 3.6).

        A player message wins the pass: `_maybe_plan` has already had it, so
        the result-triggered entry is skipped whenever this pass carried new
        messages -- a fresh instruction must not be pre-empted by a stale
        result. With no message, a pending result gets the pass to itself.
        """
        self._maybe_plan(new_msgs)
        if not new_msgs:
            self._maybe_plan_on_result()

    def _maybe_plan_on_result(self):
        """Start one planner call when a script result is pending (task 3.4).

        Evaluated every pass. It acts ONLY when the slot holds a result for
        the goal the bot is currently running, and the caps allow a call, so
        it is not a per-tick planner call -- with nothing pending it returns
        without touching the planner.

        A result arriving while the planner is already running is queued, not
        injected: it stays in the slot and this entry returns, because
        starting a second call while one is live would run two planners
        against one bot. The slot deliverys it on a later pass, under the caps.
        """
        slot = self._result_slot
        if not slot.has_pending():
            # Silent until 2026-12-10: r12s1 logged 0 result-consumer lines
            # for a whole trial, so "nothing was ever held" and "held and
            # consumed" were indistinguishable. Read-only.
            print(f"[{self.name}/result] idle: slot empty")
            return
        if self._plan_steps:
            # Already planning a goal: queue into the one slot, do not call.
            print(f"[{self.name}/result] held: planner already running")
            return
        goal_id = self._current_result_goal_id()
        pending_goal, value, trigger = slot.peek()
        if pending_goal != goal_id:
            # The goal the result belonged to is gone; discard it so it
            # cannot leak into a later goal. Checked before the caps: this is
            # identity, not rate, and a result for a dead goal must neither
            # close nor steer the current one.
            print(f"[{self.name}/result] dropped: goal changed")
            slot.clear()
            return
        # One line per consumed result naming the goal it was matched to. The
        # `done` path below and the delivery line at the end each name a goal,
        # but a result that reaches here and is then refused by the caps, or
        # whose trigger is not `done`, used to pass through without saying
        # WHICH goal it belonged to -- so "held under a stale goal id" and
        # "held under the right one" read the same. r12s1 asked exactly that
        # question of a dawn result and the log could not answer it.
        print(f"[{self.name}/result] consumed {trigger} result for goal "
              f"{goal_id!r}")
        if trigger == "done":
            # A done result CLOSES its goal. Handing it to the orchestrator
            # made the planner decompose the text "Script result (done): ..."
            # as a new task and then decline with a clarify question, asking
            # the player whether there was a new task (test, 03:22Z). The
            # player asked for one thing and got a question back.
            #
            # Deliberately BEFORE the planner-call caps: closing makes no
            # planner call, so it must not consume that budget, and holding a
            # finished goal until a 15-minute cooldown expires would leave it
            # open long after the work is over.
            slot.clear()
            self._close_result_goal(goal_id, value)
            return
        allowed, reason = slot.may_call(goal_id=goal_id)
        if not allowed:
            # No rate cap or cooldown remains (owner A2); the only refusal left
            # here is a result whose goal is gone, handled above, so this is a
            # belt-and-braces branch rather than a live path.
            print(f"[{self.name}/result] refused by caps: {reason}")
            return
        goal_id_used, value, trigger = slot.peek()
        slot.record_call()
        print(f"[{self.name}/result] delivering {trigger} result for goal "
              f"{goal_id_used!r}: {str(value)[:120]}")
        self._plan_with_result(value, trigger, goal_id_used)

    def _current_result_goal_id(self):
        """The goal a pending result belongs to, as the bot currently sees it.

        `_script_hold` is NOT it: the bind releases the hold (2a.6), so by the
        time a script reports it is already None. Reading the hold here made
        every result look like it belonged to goal "", which both mislabelled
        the result and defeated the goal-changed discard -- "" never differs
        from the empty id a result was stored under.
        """
        hold = getattr(self, "_script_hold", None) or {}
        return (getattr(self, "_active_goal_id", "")
                or hold.get("goal_id", ""))

    def _close_result_goal(self, goal_id, value):
        """Close a goal whose script reported `done`, and report it to the player.

        Closing is the whole action: no orchestrator run, no planner call. The
        report goes through the same chat the plan-complete path uses, so the
        player sees one answer rather than silence or a question.
        """
        print(f"[{self.name}/result] goal {goal_id!r} done; closing "
              f"without re-planning: {str(value)[:120]}")
        text = value.get("text") if isinstance(value, dict) else value
        if text:
            try:
                api.system_chat(self.name, str(text)[:200], "green")
            except Exception:
                pass
        try:
            shared_state.push_event({"bot": self.name, "type": "goal_done_by_script",
                                     "goal_id": goal_id})
        except Exception:
            pass
        if getattr(self, "_current_task_id", None):
            try:
                self._complete_task_board_task()
            except Exception as e:
                print(f"[{self.name}/result] could not close task board entry: {e}")
        # The goal is terminal, so nothing of it may outlive the close: the
        # script binding goes and the remembered goal id is dropped, so a
        # later result is not compared against a goal that no longer exists.
        #
        # Record the plan close BEFORE unbinding/clearing: this is the ONLY
        # place a script goal reaches "complete" (plan_orchestrator.py no
        # longer closes at the bind -- a bind is not completion). Without
        # this record, round_trip.py:91/:290 grade a SUCCEEDING script trial
        # as "no plan_close observed", and output_evals/extract.py:310 drops
        # it to no_label. "complete" is the existing vocabulary
        # (plan_close_status matches complete/failed/cancelled), so no new
        # status word is invented.
        self._record_script_goal_complete(goal_id)
        self._unbind_planner_script()
        self._plan_steps = []
        self._plan_step_idx = 0
        self._plan_instruction = ""
        self._active_goal_id = ""
        self._active_goal_text = ""
        # The slot is already empty: record_call() in the caller consumed the
        # result before we got here.

    def _record_script_goal_complete(self, goal_id):
        """Write, archive and log the plan as "complete" for a script goal.

        The script reported done:true, so the goal's plan really did finish;
        this is how a script-driven goal reaches the same record a step-list
        goal produces. Called from `_close_result_goal` before the state is
        cleared. Never raises: a recording problem must not stop the goal
        closing or the player being told.
        """
        if not _PLAN_PERSIST_OK:
            return
        try:
            plan = _plan_store.read(self.name)
            if plan is None:
                return
            was = plan.status
            plan.status = "complete"
            _plan_store.write(plan)
            _plan_store.archive(plan)
            _trajectory_log.log_plan_close(
                bot=self.name, plan_ref=plan.created_at, status=plan.status,
                task=plan.task,
                subtasks_total=len(plan.subtasks),
                subtasks_complete=sum(1 for s in plan.subtasks
                                      if s.status == "complete"),
            )
            print(f"[{self.name}/result] plan {plan.created_at} closed "
                  f"complete (was {was!r}) by the script's done:true")
        except Exception as e:
            print(f"[{self.name}/result] could not record the plan close for "
                  f"goal {goal_id!r}: {e}")

    def _plan_with_result(self, value, trigger, goal_id):
        """The call the result triggers (task 3.5): one call, result in prompt.

        No extra LLM call is made for the result: the value renders into the
        ordinary planner prompt as its own observation section.
        """
        text = (f"Script result ({trigger}): {json.dumps(value)[:2000]}"
                if not isinstance(value, str) else f"Script result ({trigger}): {value[:2000]}")
        self._plan_instruction = text
        # The script reported it could not do the job and the planner is
        # choosing another approach, so this script is not the thing to keep
        # running: held at (cooldown) forever it pays a runner call every tick
        # and can suppress its own `say` indefinitely (lead's live TEST log,
        # 11-22 05:55Z: 34 holds in ~5 min). Unbinding is
        # `_unbind_planner_script` itself, which refuses a hand-written script
        # structurally, so calling it here cannot erase a deployment.
        #
        # NOT wrapped with a goal-less guard: the goal is open by construction
        # -- only the `done` close unbinds, and this is the failure path.
        if self._unbind_planner_script():
            print(f"[{self.name}/result] unbound the planner's script as its "
                  f"result is handed back ({trigger})")
        try:
            t = threading.Thread(
                target=self._run_orchestrator,
                args=(text, "script"),
                kwargs={"goal_id": goal_id},
                name=f"orch:{self.name}",
                daemon=True,
            )
            t.start()
        except Exception as e:
            print(f"[{self.name}/result] failed to start planner: {e}")

    def _plan_context(self):
        """Build the plan section for the observation prompt."""
        if not self._plan_steps:
            return ""
        lines = []
        total = len(self._plan_steps)
        idx = self._plan_step_idx
        lines.append(f"## Active plan (from: \"{self._plan_instruction[:60]}\")")
        for i, step in enumerate(self._plan_steps):
            if i < idx:
                marker = "[DONE]"
            elif i == idx:
                marker = "[CURRENT <-- FOCUS ON THIS]"
            else:
                marker = "[TODO]"
            lines.append(f"  {i+1}. {marker} {step}")
        lines.append(f"\nYou are on step {idx+1} of {total}. Complete ONLY the current step.")
        lines.append('When the current step is COMPLETE, include "step_done": true in your response to advance to the next step.')
        return "\n".join(lines)

    def _advance_plan(self, response, tick_results=None):
        """Check if the LLM signaled step completion."""
        if not self._plan_steps:
            return
        if response.get("step_done"):
            # Block advancement if all actions failed or no actions were taken
            if tick_results is not None:
                ok_count = sum(1 for r in tick_results if r.startswith("OK "))
                fail_count = sum(1 for r in tick_results if r.startswith(("FAILED ", "ERROR ", "SKIPPED ")))
                if ok_count == 0 and fail_count > 0:
                    step = self._plan_steps[self._plan_step_idx]
                    print(f"[{self.name}/planner] Blocked step_done — all actions failed (step: \"{step}\")")
                    try:
                        api.system_chat(self.name, f"Step blocked: actions failed", "red")
                    except Exception:
                        pass
                    return
                actions = response.get("actions", [])
                if not actions and not tick_results:
                    step = self._plan_steps[self._plan_step_idx]
                    print(f"[{self.name}/planner] Blocked step_done — no actions taken (step: \"{step}\")")
                    return
            old_step = self._plan_steps[self._plan_step_idx]
            self._plan_step_idx += 1
            if self._plan_step_idx >= len(self._plan_steps):
                print(f"[{self.name}/planner] Plan COMPLETE! All {len(self._plan_steps)} steps done.")
                try:
                    api.system_chat(self.name, f"Plan complete! ({len(self._plan_steps)} steps done)", "green")
                except Exception:
                    pass
                shared_state.push_event({"bot": self.name, "type": "plan_complete", "steps": len(self._plan_steps)})
                self._shadow_plan_finalize(success=True)
                if self._current_task_id:
                    self._complete_task_board_task()
                else:
                    try:
                        api.xp_give(self.name, levels=2)
                    except Exception:
                        pass
                self._plan_steps = []
                self._plan_step_idx = 0
                self._plan_instruction = ""
            else:
                new_step = self._plan_steps[self._plan_step_idx]
                print(f"[{self.name}/planner] Step done: \"{old_step}\" -> now: \"{new_step}\" ({self._plan_step_idx+1}/{len(self._plan_steps)})")
                shared_state.push_event({"bot": self.name, "type": "step_done", "completed": old_step[:80], "next": new_step[:80], "progress": f"{self._plan_step_idx}/{len(self._plan_steps)}"})
                try:
                    api.system_chat(self.name, f"Step {self._plan_step_idx}/{len(self._plan_steps)}: {new_step[:50]}", "dark_aqua")
                except Exception:
                    pass
                self._shadow_plan_write()
                self.conversation_history.clear()

    # ── L3 spec-driven planning: orchestrator entry point + adapters ──────

    def _l3_orchestrator_dispatch(self, directive: dict, from_script=False):
        """Log-and-forward wrapper: every FAILED result is recorded with the
        directive kind, so a failed dispatch is not invisible in the trial
        log. 2026-12 smelt_iron r4q5/r3q3: subtask 2 returned a FAILED string
        with no log line at all, and there was no way to tell what it was.
        No secrets: only the kind and the (already textual) result.

        `from_script` is True only when a BOUND SCRIPT dispatched this
        directive (agent.py:4460). The L3 planner reaches this through
        `dispatch_fn` (agent.py:2636) and leaves it False, so a planner-issued
        IDLE is still polled.
        """
        result = self._l3_orchestrator_dispatch_impl(
            directive, from_script=from_script)
        try:
            if isinstance(result, str) and result.startswith("FAILED"):
                kind = (directive.get("kind") if isinstance(directive, dict)
                        else None)
                # Same shape as the other agent.py lines ([name] ...), so it
                # lands in the trial log beside the planner's own output.
                print(f"[{self.name}] L3 dispatch FAILED kind={kind} -> "
                      f"{result[:200]}", flush=True)
        except Exception:
            pass  # logging must never change dispatch behaviour
        return result

    def _l3_orchestrator_dispatch_impl(self, directive: dict, from_script=False):
        """dispatch_fn for plan_orchestrator: send a directive via api, wait
        for completion, return a result string. Directive shape from L3:
        {"kind": "MINE", "target": "iron_ore", "count": 16, ...}.
        Maps "kind" → "type" for _run_directive, which expects the existing
        BotRunner directive contract.
        """
        if not isinstance(directive, dict) or "kind" not in directive:
            return f"FAILED bad_directive {directive}"
        kind = str(directive.get("kind", "")).upper()
        # EQUIP/EQUIP_ALL are not mod directives — they map to the mod's
        # synchronous equip_all action (scans inventory, fills armor +
        # offhand slots with best candidates). War-test finding: L3 kept
        # inventing "EQUIP" because tasks say "equip"; now it's vocabulary.
        # ASK_PLAYER: L3 stops and asks L4. The dispatch result carries the
        # ruling back, so the next EXEC call plans WITH the player's answer.
        import escalation as _esc
        _esc.record_directive(self.name, directive)
        if kind == "PROVISION_TERMINAL":
            # Chat-planned provisioning picks a player network at random (the
            # design ruling); explicit selection is the Cmd tab's dropdown.
            try:
                r = api.raw_post(f"/bot/{self.name}/provision_terminal", {"network": ""})
                if r.get("ok"):
                    return f"COMPLETED PROVISION_TERMINAL terminal online on {r.get('network')}"
                return f"FAILED PROVISION_TERMINAL {r.get('error', 'unknown')}"
            except Exception as e:
                return f"FAILED PROVISION_TERMINAL {str(e)[:100]}"
        if kind == "ASK_PLAYER":
            question = str(directive.get("target")
                           or (directive.get("extra") or {}).get("question")
                           or "").strip()
            if not question:
                return "FAILED ASK_PLAYER no question given"
            import escalation
            r = escalation.ask(self.name, "ask_player", question, timeout=180)
            if r.get("answered") and r.get("action") in ("answer", "choose"):
                return f"COMPLETED ASK_PLAYER player says: {r.get('text', '')}"
            if r.get("answered") and r.get("action") == "cancel":
                return "FAILED ASK_PLAYER player dismissed the question"
            return "FAILED ASK_PLAYER no answer within 180s — proceed with best judgment"
        if kind in ("EQUIP", "EQUIP_ALL"):
            try:
                resp = api.equip_all(self.name)
                desc = resp.get("description", "") if isinstance(resp, dict) else ""
                return f"COMPLETED EQUIP_ALL {desc}"
            except Exception as e:
                return f"FAILED EQUIP_ALL {e}"
        # DROP is an L1 action, not a mod directive — resolve the item to
        # slots here and shed it. Lets L3 clear a war-loot-stuffed inventory
        # (stronghold finding C1) without a new mod-side behavior.
        # Vault directives: unbounded per-bot storage. STORE with no target
        # flushes everything evictable; WITHDRAW pulls material back to hand.
        if kind in ("VAULT_STORE", "STORE"):
            target = str(directive.get("target", "")).strip() or None
            count = directive.get("count")
            try:
                resp = api.vault_store(self.name, target, count)
                if "error" in resp:
                    return f"FAILED VAULT_STORE {resp['error']}"
                if "stored_stacks" in resp:
                    return f"COMPLETED VAULT_STORE flushed {resp['stored_stacks']} stack(s) to vault"
                return f"COMPLETED VAULT_STORE {resp.get('stored', 0)}x {resp.get('item','')}"
            except Exception as e:
                return f"FAILED VAULT_STORE {e}"
        if kind in ("VAULT_WITHDRAW", "WITHDRAW"):
            target = str(directive.get("target", "")).strip()
            count = int(directive.get("count") or 1)
            if not target:
                return "FAILED VAULT_WITHDRAW requires target item id"
            try:
                resp = api.vault_withdraw(self.name, target, count)
                return f"COMPLETED VAULT_WITHDRAW {resp.get('withdrawn', 0)}x {target}"
            except Exception as e:
                return f"FAILED VAULT_WITHDRAW {e}"
        if kind in ("DROP", "DISCARD"):
            want = str(directive.get("target", "")).strip().lower()
            want_count = int(directive.get("count", 0) or 0) or 10 ** 6
            if not want:
                return "FAILED DROP requires target item id"
            try:
                inv = api.inventory(self.name) or {}
                dropped = 0
                for slot in inv.get("inventory", []):
                    item_id = str(slot.get("item", "")).lower()
                    if want not in item_id:
                        continue
                    n = min(int(slot.get("count", 0)), want_count - dropped)
                    if n <= 0:
                        break
                    api.drop(self.name, int(slot.get("slot", 0)), n)
                    dropped += n
                if dropped == 0:
                    return f"FAILED DROP no {want} in inventory"
                return f"COMPLETED DROP {dropped}x {want}"
            except Exception as e:
                return f"FAILED DROP {e}"
        params = dict(directive)
        params["type"] = params.pop("kind")
        if params["type"] == "BUILD":
            # Before the signature filter below, so any corner keys this
            # removed do not read as "unknown keys the planner meant to send".
            params = self._normalise_build_volume(params)
        # Only keys api.set_directive actually accepts may reach it: the call
        # below splats this dict, so any extra L3 key is a TypeError that kills
        # the directive before dispatch (run 1, 2026-11-12: L3 emitted
        # kind=SEARCH_AND_STORE carrying a stray `container` key, l2-mcp flagged
        # it unknown_kind and passed it through fail-open, and every attempt
        # died with "set_directive() got an unexpected keyword argument
        # 'container'"). The accepted set is read from the real signature by
        # _set_directive_params rather than hard-coded here, so a signature
        # change cannot silently re-open this.
        _accepted = _set_directive_params()
        # api.set_directive names its second parameter `directive_type`
        # (api.py:428), but this function and _run_directive both call the kind
        # `type`, and _run_directive pops it to pass positionally. So `type` is
        # a legitimate key here: admit it explicitly rather than letting the
        # filter see it as "not in the signature" and drop the field that names
        # the directive. The rename to the callee's spelling happens in
        # _run_directive, at the splat, on a copy.
        _dropped = sorted(set(params) - _accepted - {"type"})
        if _dropped:
            # Name them, never drop them silently: a field the planner meant to
            # send vanishing without a trace is how this class of bug hides.
            print(f"[{self.name}/L1] dropping non-directive key(s) "
                  f"{_dropped} for {params.get('type')}: not in "
                  f"api.set_directive's signature")
            for _k in _dropped:
                params.pop(_k)
        # A located structure is only half an answer — the player still has to
        # get there. Default the waypoint recipient to whoever gave the order
        # so "find me an end city" ends with a pin in their TemPad. L3 can
        # override by setting share_with explicitly (including "" to opt out).
        if params.get("directive_type", params.get("type")) == "LOCATE":
            extra = params.get("extra")
            extra = dict(extra) if isinstance(extra, dict) else {}
            if "share_with" not in extra and getattr(self, "_task_sender", ""):
                extra["share_with"] = self._task_sender
            if extra:
                params["extra"] = extra
        try:
            res = self._run_directive(params, not_awaited_idle=from_script)
        except Exception as e:
            return f"FAILED dispatch_error {e}"
        if res.get("success"):
            prog = res.get("progress") or {}
            counters = prog.get("counters", {})
            # Structured findings (LOCATE's coordinates) ride back to L3 here.
            # Counters are ints only, so a position would vanish without this —
            # and a structure you can't name the coordinates of is not located.
            result = prog.get("result") or {}
            self._record_finding(result)
            suffix = f" result={result}" if result else ""
            if res.get("idle"):
                # Sent but never awaited: report a word that is neither COMPLETED
                # nor FAILED, so a caller can tell "the bot went idle" from "work
                # finished". Exactly one result line per dispatch.
                out = f"SENT {params['type']} idle (not awaited)"
                telemetry.push(self.name, "directive", out)
                return out
            out = f"COMPLETED {params['type']} {counters}{suffix}"
            telemetry.push(self.name, "directive", out)
            return out
        out = f"FAILED {params['type']} {res.get('reason', 'unknown')}"
        telemetry.push(self.name, "directive", out)
        return out

    def _l3_orchestrator_world_state(self) -> str:
        """world_state_fn for plan_orchestrator: short observable summary."""
        parts = []
        try:
            st = api.status(self.name)
            pos = st.get("position", {})
            parts.append(f"pos=({int(pos.get('x',0))},{int(pos.get('y',0))},{int(pos.get('z',0))})")
            parts.append(f"dim={st.get('dimension','?')}")
            parts.append(f"hp={st.get('health','?')}/20")
        except Exception:
            pass
        try:
            # Holdings summary: inventory orders can't classify what they
            # can't see (live bug: "store non-essentials" planned a teleport
            # to the spatial-storage DIMENSION with zero holdings context).
            eff = api.effective_inventory(self.name).get("inventory", [])
            rows = sorted(eff, key=lambda r: -(int(r.get("carried", 0)) + int(r.get("vault", 0))))[:15]
            if rows:
                parts.append("holdings: " + ", ".join(
                    f"{r.get('item','?')}x{int(r.get('carried',0))+int(r.get('vault',0))}"
                    + ("(carried)" if int(r.get("carried", 0)) > 0 else "(vault)")
                    for r in rows))
        except Exception:
            pass
        try:
            inv = api.inventory(self.name) or {}
            # Real schema: {"inventory": [{"slot","item","count",...}]} — the old
            # "items"/"id" read returned nothing, so L3 never saw inventories at
            # all (stronghold finding C1: nobody knew they were full of war loot).
            items = inv.get("inventory", inv.get("items", []))
            used_slots = sum(1 for i in items if i.get("count", 0) > 0)
            top = sorted([(i.get("count", 0), i.get("item", i.get("id", "")))
                          for i in items if i.get("count", 0) > 0], reverse=True)[:6]
            # Carried is only the working set — overflow pages to the vault
            # automatically, so a full pack is no longer a failure condition.
            parts.append(f"inv_slots={used_slots}/36")
            if top:
                parts.append("carried=[" + ", ".join(f"{n}x{i}" for n, i in top) + "]")
            try:
                v = api.vault(self.name) or {}
                rows = sorted(((int(r.get("count", 0)), r.get("item", ""))
                               for r in v.get("vault", [])), reverse=True)[:6]
                if rows:
                    parts.append("vault=[" + ", ".join(f"{n}x{i}" for n, i in rows) + "]")
            except Exception:
                pass
        except Exception:
            pass
        # Places this bot has found. Without this the coordinates LOCATE
        # returns die at the subtask boundary: last_result feeds criteria
        # evaluation only, and every directive in a subtask is written by one
        # EXEC call BEFORE any of them run — so a GOTO can never reference a
        # LOCATE that has not happened yet. Surfacing findings in world state
        # is what makes "find it, then go there" expressible at all.
        # Worked areas join findings here. _recent_findings() itself is
        # untouched, so the found-location render stays byte-identical and
        # nothing downstream of it changes.
        places = self._recent_locations()
        if places:
            parts.append("known_locations=[" + "; ".join(places) + "]")
        squad = self._squad_context()
        if squad:
            parts.append(squad.replace("\n", " "))
        # Neural-compressor L3 summary: the background worker's distilled
        # situational sentence ("boxed in", "player far away") — the compressor's
        # payoff for the planner. Best-effort: absent when the service is down.
        try:
            import nn_compressor
            situ = nn_compressor.latest_summary(self.name)
            if situ:
                parts.append("situation: " + situ)
        except Exception:
            pass
        terrain = self._local_terrain_summary()
        # Recorded so a trial shows from the log alone whether the terrain summary
        # reached the planner: in r17o* it was present (prompt_eval_count 4309 vs
        # r8o1's 4074) but no line named it, so its effect had to be inferred from
        # a token count. One line per world-state assembly, i.e. per plan call.
        # A record only -- the string sent to the planner is unchanged, and a
        # failure to log cannot fail the plan.
        try:
            print(f"[{self.name}] plan terrain summary: {terrain}")
        except Exception:  # noqa: BLE001
            # A record must never cost a plan: a closed stdout must not take the
            # world state (and with it every planning call) down.
            pass
        parts.append(terrain)
        return "  ".join(parts) or "(no state)"

    # Fixed small radius for the planner's local terrain summary. The read is a
    # single bounded call at api's own 5 s timeout; it is a SUMMARY (kinds and
    # counts), never a per-block dump, so the prompt grows by a line and not by
    # a volume.
    LOCAL_TERRAIN_RADIUS = 8
    # Bot sight (owner chose 1, 12-31 16:36Z; openspec/changes/bot-sight,
    # l3-spec-driven-planning): the planner's per-turn "what's around me" is a
    # structured sight read out to 64 blocks, at most 8 kinds, the whole line
    # capped at 600 bytes. It REPLACES the sampled near_blocks(r=8) line.
    SIGHT_RADIUS = 64
    SIGHT_TOP = 8
    SIGHT_LINE_MAX_BYTES = 600
    SIGHT_LINE_KINDS = 8

    @staticmethod
    def _short_kind(kind) -> str:
        return str(kind).split(":", 1)[1] if ":" in str(kind) else str(kind)

    def _local_terrain_summary(self) -> str:
        """The planner's one-line "what's around me": bot sight.

        Built from the structured POST /api/sight answer (per-kind nearest
        position + distance + rough count) and never from the sampled
        api.blocks scan (openspec/changes/bot-sight, l3 delta: "MUST NOT be
        derived from api.blocks"). Each kind is shown as
        `kind xcount @ (x, y, z) d=Nm`, up to 8 kinds, the whole line capped
        at 600 bytes.

        Deliberately unconditional: it does not look at the order text, so its
        presence cannot depend on how a task was worded. It is also unable to
        block or fail a plan — a failed read, a timeout or an unusable answer
        yields the one-line "unavailable" note and nothing else, because a plan
        must never be lost to a diagnostic.
        """
        try:
            st = api.status(self.name) or {}
            pos = st.get("position") or {}
            origin = {"x": int(pos.get("x", 0)), "y": int(pos.get("y", 0)),
                      "z": int(pos.get("z", 0))}
            dim = st.get("dimension")
        except Exception as e:  # noqa: BLE001
            return f"sight=unavailable ({type(e).__name__})"
        try:
            raw = api.sight(origin, radius=self.SIGHT_RADIUS,
                            top=self.SIGHT_TOP, dimension=dim)
        except Exception as e:  # noqa: BLE001
            return f"sight=unavailable ({type(e).__name__})"
        answer = raw if isinstance(raw, dict) and isinstance(raw.get("kinds"), list) else None
        if answer is None:
            return "sight=unavailable (unreadable shape)"
        kinds = answer.get("kinds") or []
        rows = []
        for k in kinds:
            if not isinstance(k, dict):
                continue
            kind = k.get("kind")
            near = k.get("nearest") or {}
            if not kind or not isinstance(near, dict):
                continue
            try:
                x, y, z = int(near.get("x")), int(near.get("y")), int(near.get("z"))
                dist = int(round(float(near.get("dist", 0))))
            except Exception:  # noqa: BLE001
                continue
            count = int(k.get("count", 0))
            # A kind row never names the namespace prefix; the prompt is compact.
            rows.append(f"{self._short_kind(kind)} x{count} @ ({x}, {y}, {z}) d={dist}m")
        if not rows:
            return f"sight=none within {self.SIGHT_RADIUS}"
        partial = bool(answer.get("partial"))
        head = f"sight(r={self.SIGHT_RADIUS}{',partial' if partial else ''})="
        # Up to 8 kinds, then fit the whole line into 600 bytes by dropping
        # trailing kind rows (never truncating a row mid-word).
        rows = rows[:self.SIGHT_LINE_KINDS]
        line = head
        for i, row in enumerate(rows):
            sep = "" if i == 0 else ", "
            if len((line + sep + row).encode("utf-8")) > self.SIGHT_LINE_MAX_BYTES:
                break
            line += sep + row
        return line

    def _squad_context(self) -> str:
        """The officer's situational awareness of its squad: which drones serve
        under it and each drone's live state, so the officer can REASON about
        them (dispatch, regroup, check on a lagging unit) instead of only
        routing orders to them blindly. A drone gets the reverse: its officer.
        Reads the latest per-bot snapshots — no extra API calls."""
        if not self.squad_members and not self.squad:
            return ""
        snap = shared_state.snapshot().get("bots", {})
        if self.squad_members:
            lines = [f"## Squad — you command {len(self.squad_members)} drone(s)"]
            for d in self.squad_members:
                b = snap.get(d, {}) or {}
                st = b.get("status", {}) or {}
                pos = st.get("position", {}) or {}
                dim = st.get("dimension", "?")
                hp = st.get("health", "?")
                xp = st.get("xp_level", "?")
                plan = b.get("plan", {}) or {}
                instr = plan.get("instruction", "") or ""
                if b.get("awaiting_taskboard"):
                    state = "awaiting orders"
                elif instr:
                    state = f"doing: {instr}"
                else:
                    state = "idle"
                lines.append(
                    f"  {d}: hp={hp} xp={xp} "
                    f"at ({int(pos.get('x', 0))},{int(pos.get('y', 0))},{int(pos.get('z', 0))}) "
                    f"[{dim}] {state}".rstrip())
            return "\n".join(lines)
        return f"## Squad — you serve officer {self.squad}"

    MAX_FINDINGS = 8

    def _record_finding(self, result: dict):
        """Remember a located place so later subtasks can act on it."""
        if not isinstance(result, dict) or not result.get("found"):
            return
        entry = {
            "what": result.get("structure", "?"),
            "x": result.get("x"), "y": result.get("y"), "z": result.get("z"),
            "dimension": result.get("dimension", ""),
        }
        if entry["x"] is None or entry["z"] is None:
            return
        with self._lock:
            self._findings = [f for f in getattr(self, "_findings", [])
                              if not (f["what"] == entry["what"]
                                      and f["dimension"] == entry["dimension"])]
            self._findings.append(entry)
            self._findings = self._findings[-self.MAX_FINDINGS:]

    def _recent_findings(self) -> list:
        with self._lock:
            items = list(getattr(self, "_findings", []))
        return [f"{f['what']} at ({f['x']},{f['y']},{f['z']}) in {f['dimension']}"
                for f in items]

    # Worked areas have their OWN set and cap (lead ruling, Row A). Sharing
    # MAX_FINDINGS' list would let a long mining run evict the places this bot
    # found.
    #
    # This is a product constant, so it is set to what the spec says it should
    # be (8), not to a value chosen to make a mutant die. An earlier version
    # shipped 6 for exactly that reason, and the reviewer was right to reject
    # it: tuning shipped behaviour to a test is backwards, and it left the code
    # contradicting a spec that states 8. The discrimination now lives in the
    # test (see test_worked_areas_are_not_evicted_by_a_full_findings_channel,
    # which fills BOTH channels to their cap and asserts the finding survives),
    # so this constant can track the spec without weakening coverage.
    MAX_WORKED_AREAS = MAX_FINDINGS
    WORKED_AREA_DEDUP_BLOCKS = 16
    _WORKED_AREA_TYPES = ("MINE", "BUILD")

    # A BUILD directive's target is the MIN CORNER of the volume it works, not
    # its centre: BuildBehavior.buildClearVolume emits offsets x,z in
    # [0,size-1] and y in [0,height-1] and applies them as origin.offset(...)
    # (BuildBehavior.java:354, :168). Recording the raw target would put the
    # planner's "go back to where you cleared" marker on a corner of the hole.
    # The centre is target + (extent-1)/2 per axis.
    #
    # `_normalise_build_volume` below guarantees the target handed to the mod
    # IS that min corner, whatever corners L3 named.
    #
    # These mirror the mod's OWN interpretation of the extras, defaults
    # included: size = clamp(extra.size, 3, 32, 23), height =
    # clamp(extra.height, 3, 24, 12) (BuildBehavior.java:90, :275). A different
    # default here would place the centre somewhere the mod never worked,
    # silently.
    _BUILD_DEFAULT_SIZE = 23
    _BUILD_DEFAULT_HEIGHT = 12
    _BUILD_MIN_SIZE, _BUILD_MAX_SIZE = 3, 32
    _BUILD_MIN_HEIGHT, _BUILD_MAX_HEIGHT = 3, 24

    # L3 asks for a volume by naming its two opposite CORNERS ("from (x0,y0,z0)
    # to (x1,y1,z1)"). The mod's BUILD/clear contract is different: `x/y/z` is
    # the MIN CORNER and `extra.size`/`extra.height` are extents. Nothing on the
    # path converted between the two, so a corner-to-corner order reached the
    # mod as a target plus a size, and the mod cleared a box offset from corner
    # (x0,y0,z0) instead of the box the order named. Measured on the 12-06
    # rerun: the order named (-2,116,-2)..(2,120,2) and the bot cleared
    # (0,118,0)..(4,122,4) - five of five trials.
    #
    # The conversion belongs HERE, not in the prompt: prompt wording would make
    # it a thing the model has to remember, while this is arithmetic that can
    # be checked. L3 may name the volume either way:
    #   * corners in `extra` (box_x0..box_z1, or x0..z1 / from/to pairs), or
    #   * a bare x/y/z target plus a size/height, which is already the mod's
    #     own contract and is passed through untouched.
    # The minimum of the two corners is taken, so a planner that names its
    # corners in either order still gets a volume starting at the low corner the
    # mod requires. Returns the params unchanged when no corners are named.
    _VOLUME_CORNER_KEYS = (
        ("box_x0", "x0", "from_x"), ("box_y0", "y0", "from_y"), ("box_z0", "z0", "from_z"),
        ("box_x1", "x1", "to_x"), ("box_y1", "y1", "to_y"), ("box_z1", "z1", "to_z"),
    )

    @classmethod
    def _normalise_build_volume(cls, params):
        """Turn a two-corner BUILD/clear volume into the mod's corner+extent.

        Returns a NEW dict; the caller's params are not mutated. If the extras
        do not carry a complete pair of corners the params come back unchanged,
        so a directive that already speaks the mod's language (target + size)
        keeps doing so.
        """
        extra = params.get("extra")
        if not isinstance(extra, dict):
            return params

        def corner(i, high=False):
            # Axis i of the low corner is keys[i]; the high corner's axis i is
            # keys[i + 3]. Passing the axis alone would read the low corner
            # twice and collapse every box to 1x1.
            for key in cls._VOLUME_CORNER_KEYS[i + (3 if high else 0)]:
                v = extra.get(key)
                if v is None:
                    continue
                try:
                    return int(str(v).strip())
                except (TypeError, ValueError):
                    # A corner we cannot read is not a corner: leave the
                    # directive alone rather than half-converting it.
                    return None
            return None

        lows = [corner(i) for i in range(3)]
        highs = [corner(i, high=True) for i in range(3)]
        if any(v is None for v in lows) or any(v is None for v in highs):
            return params

        out = dict(params)
        out_extra = dict(extra)
        lo = [min(a, b) for a, b in zip(lows, highs)]
        hi = [max(a, b) for a, b in zip(lows, highs)]
        out["x"], out["y"], out["z"] = lo
        # Inclusive corners, so an N-wide box from x0..x1 is size = x1-x0+1.
        # The mod clamps to [3,32] / [3,24] on its own; writing the true extent
        # lets it, instead of us pre-clamping into a shape nobody asked for.
        out_extra["size"] = max(hi[0] - lo[0], hi[2] - lo[2]) + 1
        out_extra["height"] = hi[1] - lo[1] + 1
        for keys in cls._VOLUME_CORNER_KEYS:
            for k in keys:
                out_extra.pop(k, None)
        out["extra"] = out_extra
        return out

    @staticmethod
    def _build_extent(info):
        """The (size, height) the mod will use for this BUILD directive.

        Read from `extra` exactly as BuildBehavior.start does, INCLUDING its
        defaults and clamps, so a directive carrying no size still gets the
        same volume the mod will clear. Returns None if the extras name
        something that is not an integer -- the mod would fall back there, but
        silently guessing the same fallback is how a centre lands off the
        work, so the caller skips the centre instead.
        """
        extra = (info.get("extra") or {}) if isinstance(info, dict) else {}

        def parse(*keys):
            for k in keys:
                v = extra.get(k)
                if v is None:
                    continue
                try:
                    return int(str(v).strip())
                except (TypeError, ValueError):
                    return None
            return 0

        size = parse("size", "length", "width")
        height = parse("height")
        if size is None or height is None:
            return None

        def clamp(v, lo, hi, fallback):
            # BuildBehavior.clamp: v <= 0 means "not given", so the fallback
            # wins; anything else is bounded.
            return fallback if v <= 0 else max(lo, min(hi, v))

        return (clamp(size, BotRunner._BUILD_MIN_SIZE, BotRunner._BUILD_MAX_SIZE,
                      BotRunner._BUILD_DEFAULT_SIZE),
                clamp(height, BotRunner._BUILD_MIN_HEIGHT, BotRunner._BUILD_MAX_HEIGHT,
                      BotRunner._BUILD_DEFAULT_HEIGHT))

    def _record_worked_area(self, dtype, info):
        """Remember where this bot worked, so a later order can go back to it.

        Called only from the COMPLETED branch of _poll_directive. The recorded
        point is the CENTRE OF THE WORK, never a point that happens to be in
        the directive:

          * BUILD carries a target that is the volume's MIN CORNER, so the
            centre is target + (extent-1)/2 on each axis, with the extent read
            from extra.size/height the way the mod reads it (`_build_extent`).
            `source` = "directive_volume_centre(<size>x<height>)".
          * Any other directive type has no volume to centre, so its own
            target is used as given: `source` = "directive".
          * With no usable target at all, the bot's measured position is used
            and `source` = "bot_pos".

        `source` records which was used so the choice is visible rather than
        implied, and so a reader can tell a real centre from a fallback.

        No-op for a type that is not a work site, and for a result with no
        usable coordinates at all -- a worked area with null x/z would let a
        later GOTO plan travel to nowhere.
        """
        if dtype not in self._WORKED_AREA_TYPES:
            return
        info = info if isinstance(info, dict) else {}
        source = "directive"
        x, y, z = info.get("x"), info.get("y"), info.get("z")
        dimension = info.get("dimension") or (info.get("extra") or {}).get("dimension", "")
        if dtype == "BUILD" and x is not None and z is not None:
            # The BUILD target is a corner; record the centre of the volume the
            # mod will actually work (see _build_extent's note). If the extent
            # cannot be read the target stays a corner, so say so rather than
            # silently recording a centre we did not compute.
            extent = self._build_extent(info)
            if extent is None:
                source = "directive_corner_unparsed_extent"
            else:
                size, height = extent
                x = x + (size - 1) // 2
                z = z + (size - 1) // 2
                if y is not None:
                    y = y + (height - 1) // 2
                source = f"directive_volume_centre({size}x{height})"
        if x is None or z is None:
            pos = self._bot_position()
            if not pos:
                return
            x, y, z, dimension = pos
            source = "bot_pos"
        entry = {
            "kind": "worked_area", "what": str(dtype),
            "x": int(x), "y": int(y) if y is not None else None, "z": int(z),
            "dimension": dimension,
            "source": source,
        }
        # Record the whole BOX, not only the centre point, so a later return can
        # test "inside" rather than only "near the centre" (openspec
        # clear-volume-and-remembered-area-targeting 3.3). The box is the volume
        # the directive asked the mod to work, in world coordinates: min corner
        # plus extent on each axis. Only BUILD directives carry an extent; other
        # work-site types keep their point and omit the box.
        if dtype == "BUILD" and info.get("x") is not None and info.get("z") is not None:
            extent = self._build_extent(info)
            if extent is not None:
                size, height = extent
                bx = int(info["x"])
                bz = int(info["z"])
                by = int(info["y"]) if info.get("y") is not None else None
                entry["box"] = {
                    "x0": bx, "z0": bz,
                    "x1": bx + size - 1, "z1": bz + size - 1,
                    "y0": by, "y1": (by + height - 1) if by is not None else None,
                }
        with self._lock:
            kept = []
            for w in getattr(self, "_worked_areas", []):
                same_type = w["what"] == entry["what"]
                near = (abs(w["x"] - entry["x"]) <= self.WORKED_AREA_DEDUP_BLOCKS
                        and abs(w["z"] - entry["z"]) <= self.WORKED_AREA_DEDUP_BLOCKS)
                # A near-duplicate REFRESHES: its newest coordinates win and it
                # moves to the front. Keeping the stale entry would leave the
                # planner travelling to where the work started, not where it
                # ended.
                if same_type and near:
                    continue
                kept.append(w)
            kept.append(entry)
            self._worked_areas = kept[-self.MAX_WORKED_AREAS:]
            snapshot = list(self._worked_areas)
        self._persist_worked_areas(snapshot)

    def _reload_worked_areas(self):
        """Load this bot's worked areas from the store on agent start.

        Rebuilt entries are put through the SAME cap and dedup a live process
        applies, so a store that somehow carries more than MAX_WORKED_AREAS or
        near duplicates still yields the bounded, deduplicated list a live
        process would hold. Best-effort: a store fault leaves the list empty
        and logs once; it must never stop the agent.
        """
        self._worked_store_warned = False
        if not getattr(self, "semantic_mem", None):
            return
        try:
            entries = self.semantic_mem.load_worked_areas()
        except Exception as e:
            self._warn_worked_store_once(f"load failed: {e}")
            return
        # Re-apply the cap and the same-type 16-block dedup, oldest first so
        # the newest surviving entry wins, exactly as recording refresh does.
        kept = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            try:
                ex, ez = entry["x"], entry["z"]
                if ex is None or ez is None:
                    continue
            except KeyError:
                continue
            kept2 = []
            for w in kept:
                dup = (w.get("what") == entry.get("what")
                       and abs(w["x"] - ex) <= self.WORKED_AREA_DEDUP_BLOCKS
                       and abs(w["z"] - ez) <= self.WORKED_AREA_DEDUP_BLOCKS)
                if not dup:
                    kept2.append(w)
            kept2.append(entry)
            kept = kept2[-self.MAX_WORKED_AREAS:]
        with self._lock:
            self._worked_areas = kept

    def _persist_worked_areas(self, areas):
        """Persist the current worked-area list for this bot. Best-effort.

        Wrapped so no store error reaches the COMPLETED path and turns a
        finished directive into a harness fault (same rule as _bot_position).
        A store fault is logged once.
        """
        if not getattr(self, "semantic_mem", None):
            return
        try:
            self.semantic_mem.save_worked_areas(areas)
        except Exception as e:
            self._warn_worked_store_once(f"save failed: {e}")

    def _warn_worked_store_once(self, detail):
        if getattr(self, "_worked_store_warned", False):
            return
        self._worked_store_warned = True
        try:
            print(f"[{self.name}] worked-area store unavailable ({detail}); "
                  f"keeping worked areas in-process only")
        except Exception:
            pass

    def _bot_position(self):
        """The bot's (x, y, z, dimension), or None when it cannot be read.

        Best-effort: called from the COMPLETED path, where a failed status read
        must not raise into the poll loop and turn a finished directive into a
        harness fault. None simply means "no fallback coordinate available".
        """
        try:
            st = api.status(self.name) or {}
            pos = st.get("position") or {}
            x, z = pos.get("x"), pos.get("z")
            if x is None or z is None:
                return None
            y = pos.get("y")
            return (int(x), int(y) if y is not None else None, int(z),
                    st.get("dimension", ""))
        except Exception:
            return None

    def _recent_worked_areas(self) -> list:
        with self._lock:
            items = list(getattr(self, "_worked_areas", []))
        return [f"worked_area ({w['what']}) at ({w['x']},{w['y']},{w['z']})"
                f" in {w['dimension']}"
                for w in items]

    def _recent_locations(self) -> list:
        """Everything the planner knows as a place: worked areas, then findings.

        Worked areas come first because they are the ones a "go back to where
        you worked" order binds to. _recent_findings() is untouched, so the
        found-location render stays byte-identical.
        """
        return self._recent_worked_areas() + self._recent_findings()

    def _note_stop_supersedes(self, text_lower: str) -> int:
        """Record that the player's stop superseded work already in flight.

        Called from the nav-shortcut branch ONLY when the text is a stop --
        follow and goto replace the work rather than ending it, so they must
        not advance the generation (that would refuse the bind for the new
        instruction they are about to start).

        A method rather than an inline call so the advance has one testable
        body: the guard it feeds is only useful if the stop path actually
        reaches it, and an inline two-liner there was killed by no test.
        """
        return self._supersede_goal(reason=f"stop: {text_lower[:30]}")

    def _supersede_goal(self, reason: str) -> int:
        """Advance the goal generation, cancelling work that outlives a run.

        Called by a stop and a reset, and by nothing else. `_cancel_orchestrator`
        cannot do this job: it signals the run executing now, and a re-plan
        spawned afterwards is a new run that never observes an event set before
        it started -- which is how a script bound to a stopped goal on
        2026-11-22 at 07:01:40Z.

        Returns the new generation, so a caller can log the id it superseded.
        """
        with self._lock:
            self._goal_generation = getattr(self, "_goal_generation", 0) + 1
            gen = self._goal_generation
        print(f"[{self.name}/cancel] goal generation {gen} ({reason})")
        return gen

    def _goal_generation_is_stale(self, generation) -> bool:
        """True if a stop or reset superseded `generation`.

        A caller that captured no generation (None) is not treated as stale:
        that is the pre-change path, and refusing it would unbind every script
        the moment this shipped. The counter only ever increases, so reading it
        without the lock cannot see a torn value.
        """
        if not isinstance(generation, int):
            return False
        return generation != getattr(self, "_goal_generation", 0)

    def _cancel_orchestrator(self, reason: str = "") -> bool:
        """Signal the running orchestrator thread to abort. Returns True if one
        was running. The plan itself is finalized as 'cancelled' by
        execute_task once it observes the flag."""
        ev = getattr(self, "_orch_cancel", None)
        if ev is None:
            # No orchestrator has published its cancel Event yet. It may be in
            # the window between thread spawn and _orch_cancel=... — record a
            # pending stop so that thread aborts the moment it publishes.
            self._orch_stop_pending = True
            print(f"[{self.name}/cancel] stop pending (no live orchestrator yet): {reason}")
            return False
        if ev.is_set():
            return True
        print(f"[{self.name}/cancel] aborting orchestrator ({reason})")
        ev.set()
        return True

    # ── M3-1g task 9.8: a player goal holds the running script ──────────────

    def _new_goal_id(self, sender: str, text: str) -> str:
        """Mint a unique id for one accepted chat goal.

        The readable part (`chat:<sender>:<first 40 chars>`) is for logs only.
        The monotonic suffix is the identity: without it, two goals sharing a
        40-char prefix collide, and a finished goal's release would match and
        cancel a still-running goal's hold -- resuming the script into a
        planner-owned goal, the exact double-issue 9.8 forbids. Single writer
        (the agent loop thread), so the increment needs no lock.
        """
        seq = getattr(self, "_script_hold_seq", 0) + 1
        self._script_hold_seq = seq
        return f"chat:{sender}:{text[:40]}#{seq}"

    def _begin_script_hold(self, goal_id: str, goal_text: str = "") -> None:
        """Hold the running script for `goal_id` (spec: "A Player Goal Yields A
        Running Script").

        Called as an accepted chat goal starts its plan. ONE job: record the
        hold, naming the owning goal, so `_run_script_tick` stops dispatching
        until this goal is terminal. The resume consults THIS goal's outcome,
        not a bare flag and not a counter -- the spec's "carry cause and
        identity" clause. A later goal replaces the owner (last accepted owns
        the hold).

        The hold MUST NOT cancel anything. It does not call
        `_cancel_orchestrator`: the planner this goal spawns IS the run that
        should proceed, and with no live `_orch_cancel` published yet a cancel
        latches `_orch_stop_pending`, which that same planner then honours at
        start -- cancelling the player's own goal within a tick (lead's TEST
        17:38Z: "the hold cancels the goal it holds for"). The earlier read that
        a hold must "abort the already-started planner" confused the planner
        this goal owns with a prior run; there is no prior run to abort here.

        The remembered memory is NOT touched: a hold is a pause, and the spec's
        "Memory MUST survive the hold" clause makes wiping it the 9.7 bug again.
        """
        prev = getattr(self, "_script_hold", None)
        self._script_hold = {
            "goal_id": goal_id,
            "goal_text": (goal_text or "")[:120],
        }
        self._script_hold_ts = time.time()
        # A new goal ends the stop period: a "stop" halts a hand-written script
        # only until the bot is given work again, which is the spec's scenario
        # ("the next goal the bot accepts MUST let it dispatch again"). Cleared
        # here because this is the one place an accepted goal starts its plan,
        # so the halt cannot outlive the stop by being cleared somewhere a goal
        # can arrive without.
        if getattr(self, "_script_halted_for_stop", False):
            with self._lock:
                self._script_halted_for_stop = False
            print(f"[{self.name}/hold] halt from a stop is lifted by goal "
                  f"{goal_id!r}; the bound script may dispatch again")
        print(f"[{self.name}/hold] script held by goal {goal_id!r}"
              + (f" (replacing {prev.get('goal_id')!r})" if prev else ""))
        # Deliberately NOT calling _cancel_orchestrator here: see the docstring.
        # The goal's own planner is the run that must proceed; a cancel latches
        # _orch_stop_pending before that planner publishes its Event, and the
        # planner honours it at start, killing the player's goal.

    def _ack_player_order(self, sender: str, text: str) -> None:
        """Say in chat that the player's order was taken (spec, "A Script Bot
        Obeys A Player Order, Then Resumes Its Routine" -- "Accepting an order
        is acknowledged in chat").

        One line, before the planner run starts, so a glasses user hears the
        order was received. Never raises: an ack is a courtesy, not part of
        the goal; a failing chat call must not stop the order from running.

        Only a bot named in `SCRIPT_BOTS` acknowledges (`_is_script_bot`):
        under a deployment-wide `USE_L3_PLAN_LAYER` every bot reaches the L3
        acceptance site, and a non-script bot's chat must gain no ack line.
        """
        who = sender if sender and sender not in _all_runners else ""
        if not _is_script_bot(self.name):
            # Only a script bot acknowledges: under USE_L3_PLAN_LAYER every bot
            # reaches this acceptance site, and "non-script bots are unchanged"
            # means their chat gains no ack line (spec, "A non-script bot is
            # unchanged"). Skipped before any chat call, so the guard is cheap.
            return
        try:
            api.chat(self.name, "Got it, on it." if not who else f"Got it, {who}, on it.")
        except Exception as e:
            print(f"[{self.name}/hold] order ack failed: {e}")

    def _end_script_hold(self, goal_id: str) -> bool:
        """Release the hold, if `goal_id` names the owner. Returns True if it did.

        The goal_id guard is the behaviour the spec pins under "One goal owns
        the hold": a stale outcome from an earlier goal must not resume a script
        that a newer goal now holds, and a run that owns no goal (the
        spec-driven and order-worker spawn paths pass goal_id="") must not
        release a chat goal's hold at all. An empty goal_id therefore releases
        nothing -- the unconditional release is `_clear_script_hold`, used only
        by reset, which is terminal.
        """
        if not goal_id:
            return False
        hold = getattr(self, "_script_hold", None)
        if not hold:
            return False
        if hold.get("goal_id") != goal_id:
            return False
        self._script_hold = None
        self._script_hold_ts = 0.0
        print(f"[{self.name}/hold] released {hold.get('goal_id')!r}; the script resumes")
        return True

    def _clear_script_hold(self) -> None:
        """Drop the hold unconditionally. For reset(), which is terminal."""
        hold = getattr(self, "_script_hold", None)
        if hold:
            self._script_hold = None
            self._script_hold_ts = 0.0
            print(f"[{self.name}/hold] cleared {hold.get('goal_id')!r} on reset")

    def _is_chat_message(self, text: str) -> bool:
        """True when an addressed message is conversation, not an instruction.

        Fails to False (i.e. "treat as task") on any error — a misread order
        is visible and correctable, a misread chat silently drops an order."""
        try:
            import l3_planner
            return l3_planner.classify_message(self.model, self.name, text) == "chat"
        except Exception as e:
            print(f"[{self.name}/chat] classify error: {e} — treating as task")
            return False

    def _reply_in_character(self, text: str) -> None:
        """Answer a conversational message in the bot's persona via api.chat.

        Uses the same l3_planner.converse path the dashboard Talk overlay
        already drives; no plan, no orchestrator run."""
        try:
            import l3_planner
            persona = l3_planner.BOT_PERSONAS.get(self.name.lower(), "a helpful bot")
            world_state = ""
            try:
                world_state = self._l3_orchestrator_world_state()
            except Exception:
                pass
            directive_line = ""
            try:
                st = api.status(self.name)
                if isinstance(st, dict):
                    directive_line = str(st.get("directive") or "")
            except Exception:
                pass
            history = [{"who": self.name, "text": m} for m in self.conversation_history[-10:]]
            reply = l3_planner.converse(
                self.model, self.name, persona, text,
                world_state=world_state,
                directive_line=directive_line,
                history=history,
            )
            if reply:
                api.chat(self.name, reply[:400])
                self.conversation_history.append(reply)
                shared_state.push_event({
                    "bot": self.name, "type": "chat_reply", "text": reply[:200],
                })
            else:
                print(f"[{self.name}/chat] converse returned empty — no reply sent")
        except Exception as e:
            print(f"[{self.name}/chat] reply failed: {e}")
            try:
                api.chat(self.name, "I didn't catch that — say again?")
            except Exception:
                pass

    def _run_orchestrator(self, task_text: str, sender: str = "", order_id: str = "", order_kind: str = "", goal_id: str = ""):
        """Worker target: drives plan_orchestrator.execute_task for a single task.
        Runs in its own daemon thread so the existing tick loop is unaffected.
        Chat callbacks announce each phase to the player so the bot isn't silent.
        When driving an overlay order (order_id set), progress is reported back
        to the mod's order store so the Command tab can answer "did it land".
        """
        def _order_status(status, detail=""):
            if not order_id:
                return
            try:
                api.raw_post("/telemetry/orders", {
                    "id": order_id, "bot": self.name, "kind": order_kind,
                    "status": status, "detail": detail[:200]})
            except Exception:
                pass
        try:
            import plan_orchestrator
        except ImportError as e:
            print(f"[{self.name}/orchestrator] disabled (import failed): {e}")
            # Task 9.8: this run may be the one a hold is waiting on for its
            # terminal state. A silent return here leaves the script held
            # forever (the "every generation-consuming path must terminate"
            # finding). Report FAILED and release the hold so the script
            # resumes, exactly as the "L3 plan layer disabled" template does.
            _order_status("FAILED", f"orchestrator disabled (import failed): {str(e)[:80]}")
            self._end_script_hold(goal_id or None)
            return
        # Who asked. Reconnaissance results go back to this player's TemPad,
        # so the bot answers the person who sent it rather than relying on L3
        # to remember a name across a multi-subtask plan.
        self._task_sender = sender if sender and sender not in _all_runners else ""
        # Task 2a.15: remember which goal this worker is driving. The script
        # bind RELEASES the goal's hold (2a.6), so by the time a script yields
        # `_script_hold` is already None and cannot name the goal. This is the
        # surviving record, and the per-goal re-plan bound keys off it.
        if goal_id:
            self._active_goal_id = goal_id
        # The generation this run belongs to. A stop or reset after this point
        # makes every bind and plan from this run void -- checked at the bind
        # and at the re-submit, the two places a superseded run can still act.
        self._active_goal_generation = getattr(self, "_goal_generation", 0)
        self._active_goal_text = task_text
        # A goal-less bot's idle run must not be inherited by this one: the
        # run that reaches the bound must belong to the goal it yields.
        self._script_idle_run = 0
        self._script_active_run = 0
        print(f"[{self.name}/orchestrator] starting plan for: {task_text[:80]}")

        def on_plan_created(plan):
            try:
                # Header
                api.system_chat(self.name, f"Plan: {plan.task[:50]}", "gold")
                # Subtask list
                for s in plan.subtasks:
                    marker = "[1]" if s.id == plan.current_subtask_id else f"[{s.id}]"
                    api.system_chat(self.name, f"  {marker} {s.description[:60]}", "gray")
                shared_state.push_event({
                    "bot": self.name, "type": "l3_plan_created",
                    "task": plan.task[:120],
                    "subtasks": [{"id": s.id, "description": s.description[:80], "criteria": s.criteria[:80]} for s in plan.subtasks],
                })
            except Exception as e:
                print(f"[{self.name}/orchestrator] plan-created chat error: {e}")

        def on_subtask_start(plan, subtask):
            try:
                tag = f"step {subtask.id}/{len(plan.subtasks)}"
                api.system_chat(self.name, f"{tag}: {subtask.description[:60]}", "dark_aqua")
                shared_state.push_event({
                    "bot": self.name, "type": "l3_subtask_start",
                    "subtask_id": subtask.id, "description": subtask.description[:120],
                })
            except Exception as e:
                print(f"[{self.name}/orchestrator] subtask-start chat error: {e}")

        def on_subtask_done(plan, subtask, ok):
            try:
                color = "green" if ok else "red"
                status = "done" if ok else "failed"
                err_part = ""
                if subtask.error and not ok:
                    # L2 Phase A render: known failure codes → plain cause line
                    err_part = f" — {_l2_humanize_error(subtask.error)[:80]}"
                api.system_chat(
                    self.name,
                    f"step {subtask.id}/{len(plan.subtasks)} {status}{err_part}",
                    color,
                )
                shared_state.push_event({
                    "bot": self.name, "type": "l3_subtask_done",
                    "subtask_id": subtask.id, "ok": ok,
                    "error": subtask.error if not ok else None,
                })
            except Exception as e:
                print(f"[{self.name}/orchestrator] subtask-done chat error: {e}")

        def on_finalized(plan):
            done = sum(1 for s2 in plan.subtasks if s2.status == "complete")
            declined = plan.meta.get("declined")
            if declined:
                # L3 refused or asked a clarifying question — say its reason,
                # which IS the whole answer. No step counts to report.
                _order_status("FAILED", f"declined ({declined}): {plan.meta.get('reason','')[:120]}")
                try:
                    api.chat(self.name, str(plan.meta.get("reason") or "")[:300])
                    shared_state.push_event({
                        "bot": self.name, "type": "l3_plan_declined",
                        "kind": declined, "reason": plan.meta.get("reason", "")[:200],
                    })
                except Exception as e:
                    print(f"[{self.name}/orchestrator] decline chat error: {e}")
                return
            _order_status("COMPLETED" if plan.status == "complete" else "FAILED",
                          f"{done}/{len(plan.subtasks)} steps")
            try:
                ok = (plan.status == "complete")
                done_count = sum(1 for s in plan.subtasks if s.status == "complete")
                cancelled = (plan.status == "cancelled")
                if cancelled:
                    summary = f"Stopped — {done_count}/{len(plan.subtasks)} steps done."
                else:
                    summary = f"Plan {plan.status}: {done_count}/{len(plan.subtasks)} steps"
                    if not ok:
                        # Say what didn't work, not just that something didn't.
                        failed_ids = [str(s.id) for s in plan.subtasks if s.status != "complete"]
                        if failed_ids:
                            summary += f" (steps {', '.join(failed_ids)} unfinished)"
                if ok:
                    # L2 Phase B render: same facts, this bot's voice. Identity
                    # fallback if the CPU model is slow/down — never blocks facts.
                    summary = _l2_persona(summary, _BOT_VOICES.get(self.name.lower(), ""))
                api.system_chat(self.name, summary, "green" if ok else "red")
                shared_state.push_event({
                    "bot": self.name, "type": "l3_plan_finalized",
                    "status": plan.status, "subtask_count": len(plan.subtasks),
                })
            except Exception as e:
                print(f"[{self.name}/orchestrator] finalize chat error: {e}")

        _order_status("RUNNING", task_text[:120])
        # A fresh cancel flag per run, published on the bot so the stop
        # shortcut and reset() (which run on OTHER threads) can abort this
        # orchestrator between subtasks and between attempts.
        cancel_event = threading.Event()
        self._orch_cancel = cancel_event
        # A stop/reset that landed before we published the Event set this flag;
        # honor it now so the plan is born already-cancelled rather than running
        # one more subtask (the pre-publication race in P7).
        if getattr(self, "_orch_stop_pending", False):
            self._orch_stop_pending = False
            cancel_event.set()
            print(f"[{self.name}/cancel] honoring pending stop at orchestrator start")
        def on_script(plan, source):
            """Hand the goal to the planner's own script (a2).

            Return True only if the script is now what this bot runs, in which
            case the orchestrator must not execute the plan's steps. Binding
            REPLACES any earlier in-memory script (it does not resume it), and
            releasing this goal's hold is safe precisely because of that
            replacement: there is no longer a rival script to hand the bot to.

            The release is part of the bind, not a separate step, so there is
            no window where the script is bound and still held.

            A REFUSED bind deliberately KEEPS the hold (lead ruling 15:42Z).
            A refused bind means the bot already has a script -- normally the
            hand-written binding, which is exactly why the bind was refused.
            The hold is not blocking "this goal's script"; this goal has none.
            It is blocking that pre-existing script, and holding it while the
            planner's steps run is M3-1g (the owner's option 1: a chat goal
            beats a running script). Releasing it here would let the
            hand-written script resume and issue directives while the steps
            also drive the bot -- two drivers, which the "Exactly One Driver
            Per Goal" requirement forbids.

            The hold still cannot outlive the goal: _end_script_hold runs on
            every terminal path (:1608 here, :1469 on import failure), so the
            script resumes when the goal ends.
            """
            if not self._bind_planner_script(source):
                print(f"[{self.name}/script] goal {goal_id or '-'} bind refused; "
                      f"running the planner's steps, script stays held")
                # With no steps to run, the orchestrator fails the goal (see
                # plan_orchestrator's refused-bind branch). Tell the player
                # here rather than leaving a silent success: the whole bug was
                # that the goal finalized "complete" and nobody spoke.
                if not plan.subtasks:
                    try:
                        api.system_chat(
                            self.name,
                            "I couldn't start the script for this one. "
                            "Try asking again in a moment.", "red")
                    except Exception as e:
                        print(f"[{self.name}/script] bind-refusal chat failed: {e}")
                return False
            print(f"[{self.name}/script] goal {goal_id or '-'} handed to the "
                  f"planner's script; releasing its hold")
            self._end_script_hold(goal_id or None)
            return True

        try:
            plan_orchestrator.execute_task(
                bot_name=self.name,
                model=self.model,
                task=task_text,
                dispatch_fn=self._l3_orchestrator_dispatch,
                world_state_fn=self._l3_orchestrator_world_state,
                on_plan_created=on_plan_created,
                on_subtask_start=on_subtask_start,
                on_subtask_done=on_subtask_done,
                on_finalized=on_finalized,
                on_script=on_script,
                cancel_event=cancel_event,
            )
        except Exception as e:
            print(f"[{self.name}/orchestrator] crashed: {e}")
            _order_status("FAILED", f"orchestrator crashed: {str(e)[:120]}")
            try:
                api.system_chat(self.name, f"Orchestrator crashed: {str(e)[:60]}", "red")
            except Exception:
                pass
            shared_state.push_event({"bot": self.name, "type": "l3_plan_error", "error": str(e)[:200]})
        finally:
            if self._orch_cancel is cancel_event:
                self._orch_cancel = None
            # Task 9.8: this run is ending -- terminal from the hold's point of
            # view. Release the hold IF this run owns it (goal_id match), so a
            # newer goal's hold is not released by this run's exit.
            self._end_script_hold(goal_id or None)

    # ── shadow-plan persistence (L3 spec-driven planning visibility) ───────

    def _shadow_plan_write(self):
        """Mirror the current _plan_* state to a Plan file on disk so the
        dashboard /api/plans endpoint surfaces it. No behavior change — this
        is read-only from the agent's perspective."""
        if not _PLAN_PERSIST_OK or not self._plan_steps:
            return
        try:
            import datetime
            subtasks = []
            for i, step in enumerate(self._plan_steps):
                if i < self._plan_step_idx:
                    status = "complete"
                elif i == self._plan_step_idx:
                    status = "executing"
                else:
                    status = "pending"
                subtasks.append(_Subtask(
                    id=i + 1,
                    description=str(step),
                    criteria="",
                    status=status,
                ))
            plan = _Plan(
                task=self._plan_instruction,
                bot=self.name,
                created_at=datetime.datetime.utcnow().isoformat(),
                status="executing",
                subtasks=subtasks,
                current_subtask_id=min(self._plan_step_idx + 1, max(len(subtasks), 1)),
            )
            _plan_store.write(plan)
        except Exception as e:
            print(f"[{self.name}/plan-shadow] write failed: {e}")

    def _shadow_plan_finalize(self, success: bool):
        """Mark the current plan complete/failed and archive it."""
        if not _PLAN_PERSIST_OK:
            return
        try:
            plan = _plan_store.read(self.name)
            if plan is None:
                return
            plan.status = "complete" if success else "failed"
            for s in plan.subtasks:
                if s.status == "executing":
                    s.status = "complete" if success else "failed"
            _plan_store.archive(plan)
        except Exception as e:
            print(f"[{self.name}/plan-shadow] finalize failed: {e}")

    def _check_task_board(self):
        """If idle (no plan), check the shared task board for pending tasks."""
        if self._plan_steps or not _task_board or self._following_player:
            return
        if self.squad:
            # Bound drone: subordinated to its officer. It does not compete on
            # the global board — it idles until its officer dispatches squad work.
            return
        try:
            task = _task_board.claim(self.name, self.specializations + ["any"])
            if task:
                self._current_task_id = task["id"]
                self._awaiting_taskboard = False
                desc = task["description"]
                _task_board.start(task["id"])
                print(f"[{self.name}/taskboard] Claimed task #{task['id']}: {desc[:60]}")
                shared_state.push_event({"bot": self.name, "type": "task_claimed", "task_id": task["id"], "description": desc[:80]})
                try:
                    api.system_chat(self.name, f"Claimed task: {desc[:50]}", "yellow")
                except Exception:
                    pass

                if task.get("plan_steps"):
                    self._plan_steps = task["plan_steps"]
                    self._plan_step_idx = 0
                    self._plan_instruction = desc
                    self._l4_escalations = 0
                    self.conversation_history.clear()
                    step_list = "\n".join(f"  {i+1}. {s}" for i, s in enumerate(self._plan_steps))
                    print(f"[{self.name}/taskboard] Pre-planned ({len(self._plan_steps)} steps):\n{step_list}")
                else:
                    memory_context = ""
                    if self.semantic_mem:
                        try:
                            memory_context = self.semantic_mem.recall_all_for_prompt(desc, limit=6)
                        except Exception:
                            pass
                    print(f"[{self.name}/planner] Decomposing task board task: {desc[:80]}")
                    tc = _transmute.get_context_string() if _transmute else ""
                    inv_context = self._get_my_inventory_summary()
                    steps = planner.decompose(self.model, desc, memory_context, tc, inv_context, bot_name=self.name)
                    # M3-2 step (a): a task-board goal may also come back as a
                    # program. Without this the empty step list reads as "Plan
                    # (0 steps)" and the bot quietly does nothing, which is the
                    # dead-bot outcome the script path exists to avoid.
                    planner_script = getattr(steps, "script", None)
                    if planner_script and self._bind_planner_script(planner_script):
                        return
                    self._plan_steps = steps
                    self._plan_step_idx = 0
                    self._plan_instruction = desc
                    self._l4_escalations = 0
                    self.conversation_history.clear()
                    step_list = "\n".join(f"  {i+1}. {s}" for i, s in enumerate(steps))
                    print(f"[{self.name}/planner] Plan ({len(steps)} steps):\n{step_list}")
        except Exception as e:
            print(f"[{self.name}/taskboard] Error checking board: {e}")

    def _complete_task_board_task(self):
        """Mark the current task board task as done and reward XP."""
        if self._current_task_id and _task_board:
            try:
                _task_board.complete(self._current_task_id, "Plan completed successfully")
                print(f"[{self.name}/taskboard] Task #{self._current_task_id} completed")
                # Reward XP for completing a task
                try:
                    api.xp_give(self.name, levels=5)
                    print(f"[{self.name}] +5 XP levels (task completion reward)")
                except Exception:
                    pass
            except Exception as e:
                print(f"[{self.name}/taskboard] Error completing task: {e}")
            self._current_task_id = None

    def _fail_task_board_task(self, reason=""):
        """Mark the current task board task as failed."""
        if self._current_task_id and _task_board:
            try:
                _task_board.fail(self._current_task_id, reason)
                print(f"[{self.name}/taskboard] Task #{self._current_task_id} failed: {reason}")
            except Exception as e:
                print(f"[{self.name}/taskboard] Error failing task: {e}")
            self._current_task_id = None

    @staticmethod
    def send_bot_message(from_bot, to_bot, message):
        """Send a message from one bot to another via inject_chat."""
        if to_bot in _all_runners:
            target = _all_runners[to_bot]
            with target._lock:
                entry = f"{from_bot}: {message}"
                target.chat_history.append(entry)
                if len(target.chat_history) > MAX_CHAT_HISTORY:
                    target.chat_history.pop(0)
                target._new_messages.append(entry)
            target._chat_event.set()
            print(f"[{from_bot} -> {to_bot}] {message}")
            return True
        return False

    def _share_discovery(self, content, category):
        """Auto-share location and knowledge discoveries to shared memory."""
        if not self.semantic_mem:
            return
        shareable = category in ("location", "knowledge")
        if not shareable:
            return
        try:
            shared_content = f"[{category}] (from {self.name}) {content}"
            self.semantic_mem.store_shared(shared_content, category=category)
        except Exception:
            pass

    # ── Step classifier: maps plan step text → L1 directive or None (LLM path) ──

    _MINE_PATTERNS = re.compile(
        r"(?:find\s+(?:and\s+)?)?mine\s+(?:(?:nearby|some|more)\s+)?"
        r"(?:(\d+)x?\s+)?(?:minecraft:)?(\S+?)(?:\s+(?:\(.*?(\d+).*?\)|x\s*(\d+)|at\s+least\s+(\d+)))?(?:\s+\(.*\))?$",
        re.IGNORECASE,
    )
    _CRAFT_PATTERNS = re.compile(
        r"craft\s+(?:(?:and\s+\w+\s+)?)?(?:(\d+)x?\s+)?(?:minecraft:)?(\S+?)(?:\s+x\s*(\d+)|\s*\((\d+)\))?\s*$",
        re.IGNORECASE,
    )
    _SMELT_PATTERNS = re.compile(
        r"smelt\s+(?:(\d+)x?\s+)?(?:minecraft:)?(\S+?)(?:\s+(?:into|to)\s+.+)?(?:\s+x\s*(\d+)|\s*\((\d+)\))?\s*$",
        re.IGNORECASE,
    )
    _GOTO_PATTERNS = re.compile(
        r"(?:go\s+to|goto|travel\s+to|walk\s+to|navigate\s+to)\s+(.+)",
        re.IGNORECASE,
    )
    _TELEPORT_PATTERNS = re.compile(
        r"(?:teleport|tp|warp|dimension.?travel)\s+(?:to\s+)?(?:(?:the\s+)?(nether|end|overworld)|(\S+))"
        r"(?:\s+(?:at\s+)?(-?\d+)[,\s]+(-?\d+)[,\s]+(-?\d+))?",
        re.IGNORECASE,
    )
    _DIMENSION_ALIASES = {
        "nether": "minecraft:the_nether",
        "the_nether": "minecraft:the_nether",
        "the nether": "minecraft:the_nether",
        "end": "minecraft:the_end",
        "the_end": "minecraft:the_end",
        "the end": "minecraft:the_end",
        "overworld": "minecraft:overworld",
    }
    _ENCHANT_PATTERNS = re.compile(
        r"enchant\s+(?:(?:the|my|a)\s+)?(?:minecraft:)?(\S+?)(?:\s+(?:with|using|at|option)\s+.*)?$",
        re.IGNORECASE,
    )
    _BREW_PATTERNS = re.compile(
        r"(?:brew|make|create)\s+(?:(?:a\s+|some\s+)?(?:potion\s+of\s+|potions?\s+of\s+)?)?"
        r"(?:minecraft:)?(\S+?)(?:\s+(?:potion|potions))?(?:\s+x\s*(\d+))?$",
        re.IGNORECASE,
    )
    _CHANNEL_PATTERNS = re.compile(
        r"(?:channel|conjure|summon|transmute)\s+(?:(\d+)x?\s+)?(.+?)(?:\s+x\s*(\d+)|\s*\((\d+)\))?\s*$",
        re.IGNORECASE,
    )
    _SEND_ITEM_PATTERNS = re.compile(
        r"send(?:_item)?\s+(?:(\d+)x?\s+)?(\S+?)\s+(?:to\s+)?(\w+)(?:\s+x\s*(\d+))?\s*$",
        re.IGNORECASE,
    )
    _SEND_ITEM_ARROW = re.compile(
        r"SEND_ITEM\s+(?:(\d+)x?\s+)?(\S+?)>(\w+)\s*$",
        re.IGNORECASE,
    )
    _BUILD_PATTERNS = re.compile(
        r"(?:build|construct|create|make)\s+(?:a\s+)?(\w+)(?:\s+(?:with|using|from)\s+(?:minecraft:)?(\S+))?",
        re.IGNORECASE,
    )
    _VALID_BLUEPRINTS = {"shelter", "wall", "tower", "platform"}
    _FARM_PATTERNS = re.compile(
        r"(?:farm|plant|grow)\s+(?:a\s+)?(?:minecraft:)?(\w+)(?:\s+farm)?(?:\s+(?:with|using|from)\s+(?:minecraft:)?(\S+))?\s*$",
        re.IGNORECASE,
    )
    _VALID_CROPS = {"wheat", "carrot", "potato", "beetroot", "carrots", "potatoes", "wheat_seeds", "beetroot_seeds"}
    _CONTAINER_PLACE_PATTERNS = re.compile(
        r"(?:place|put|create|conjure|set\s*up)\s+(?:a\s+)?(?:container|chest|storage|box)",
        re.IGNORECASE,
    )
    _CONTAINER_SEARCH_PATTERNS = re.compile(
        r"(?:search|check|inspect|look\s+(?:in|through)|scan)\s+(?:(?:the\s+)?containers?|chests?|storage)|CONTAINER_SEARCH\s+\S+",
        re.IGNORECASE,
    )
    _CONTAINER_STORE_PATTERNS = re.compile(
        r"(?:store|deposit|stash|put)\s+(?:(\d+)x?\s+)?(?:minecraft:)?(\S+)\s+(?:in|into)\s+(?:a\s+)?(?:container|chest|storage)|CONTAINER_STORE\s+(?:(\d+)x?\s+)?(?:minecraft:)?(\S+)",
        re.IGNORECASE,
    )
    _CONTAINER_WITHDRAW_PATTERNS = re.compile(
        r"(?:withdraw|retrieve|take|grab|get)\s+(?:(\d+)x?\s+)?(?:minecraft:)?(\S+?)\s+(?:from\s+)?(?:container|chest|storage)|CONTAINER_WITHDRAW\s+(?:(\d+)x?\s+)?(?:minecraft:)?(\S+)",
        re.IGNORECASE,
    )
    _STORE_ALL_PATTERNS = re.compile(
        r"(?:store|dump|deposit|stash)\s+(?:all|everything|inventory)|STORE_ALL",
        re.IGNORECASE,
    )
    _ME_STORE_PATTERNS = re.compile(
        r"(?:me|ae2?)\s+(?:store|insert|deposit)\s+(?:(\d+)x?\s+)?(?:minecraft:)?(\S+)|ME_STORE\s+(?:(\d+)x?\s+)?(?:minecraft:)?(\S+)",
        re.IGNORECASE,
    )
    _ME_WITHDRAW_PATTERNS = re.compile(
        r"(?:me|ae2?)\s+(?:withdraw|retrieve|extract|get)\s+(?:(\d+)x?\s+)?(?:minecraft:)?(\S+)|ME_WITHDRAW\s+(?:(\d+)x?\s+)?(?:minecraft:)?(\S+)",
        re.IGNORECASE,
    )

    DIRECTIVE_POLL_INTERVAL = 2.0
    # Hard ceiling per directive. Long jobs (200-kill sweeps, big excavations)
    # legitimately run several minutes; nothing legitimately runs 15.
    DIRECTIVE_MAX_SECONDS = 900

    @staticmethod
    def _resolve_transmute_target(raw):
        """Resolve a natural-language item name to a transmute registry ID.
        Uses the tag index (display names + generated aliases) for fuzzy matching."""
        if not _transmute:
            return None
        if _transmute.is_known(raw):
            return raw
        normalized = raw.lower().replace(" ", "_").rstrip("s")
        if _transmute_tags:
            if normalized in _transmute_tags:
                return _transmute_tags[normalized]
            raw_lower = raw.lower().replace(" ", "_")
            if raw_lower in _transmute_tags:
                return _transmute_tags[raw_lower]
            raw_nospace = raw.lower()
            if raw_nospace in _transmute_tags:
                return _transmute_tags[raw_nospace]
        all_items = _transmute.get_all()
        input_bare = normalized.split(":", 1)[-1] if ":" in normalized else normalized
        for prefix in ("create:", "minecraft:", "mekanism:", "thermal:", "ae2:"):
            candidate = prefix + input_bare
            if candidate in all_items:
                return candidate
        for key in all_items:
            bare = key.split(":", 1)[-1] if ":" in key else key
            if bare == input_bare or bare == normalized or bare == raw.lower().replace(" ", "_"):
                return key
        return None

    _FILLER_WORDS = re.compile(
        r"\b(harvested|mined|smelted|gathered|collected|obtained|crafted|some|the|a)\s+",
        re.IGNORECASE,
    )
    _TRAILING_COUNT = re.compile(r"(\S)\s+(\d+)\s*$")
    _CRAFT_AND_PLACE_SUFFIX = re.compile(
        r"(craft\s+)(?:(?:and\s+\w+\s+)?)((?:minecraft:)?\S+)\s+and\s+place\s+(?:it)?",
        re.IGNORECASE,
    )

    def _normalize_step_text(self, text):
        """Normalize planner output into a format L1 regexes can parse."""
        # "Craft minecraft:furnace and place it" → "Craft and place minecraft:furnace"
        m = self._CRAFT_AND_PLACE_SUFFIX.search(text)
        if m:
            text = f"{m.group(1)}and place {m.group(2)}"

        # Strip filler adjectives: "harvested wheat" → "wheat"
        text = self._FILLER_WORDS.sub("", text)

        # Normalize multi-word item names to underscores using known items
        words = text.split()
        i = 0
        while i < len(words) - 1:
            pair = f"{words[i]} {words[i+1]}".lower()
            underscore = pair.replace(" ", "_")
            is_known = (
                underscore in mc_items.ALL_VALID_ITEMS
                or (_transmute_tags and pair in _transmute_tags)
                or (_transmute_tags and underscore in _transmute_tags)
            )
            if is_known:
                words[i] = words[i] + "_" + words[i+1]
                words.pop(i + 1)
            else:
                i += 1
        text = " ".join(words)

        # Trailing bare count: "Channel item 10" → "Channel item (10)"
        m = self._TRAILING_COUNT.search(text)
        if m and m.group(1) not in ("x", ")"):
            text = text[:m.end(1)] + " (" + m.group(2) + ")"

        return text.strip()

    def _classify_step(self, step_text):
        """Try to map a plan step to an L1 directive dict. Returns None if LLM path needed."""
        text = self._normalize_step_text(step_text.strip())

        # Mine
        m = self._MINE_PATTERNS.search(text)
        if m:
            count_pre = int(m.group(1)) if m.group(1) else None
            target = m.group(2).rstrip(",.")
            count_post = None
            for g in (m.group(3), m.group(4), m.group(5)):
                if g:
                    count_post = int(g)
                    break
            count = count_pre or count_post or 10
            return {"type": "MINE", "target": target, "count": count, "radius": 128}

        # Craft (including "craft and place")
        m = self._CRAFT_PATTERNS.search(text)
        if m:
            count_pre = int(m.group(1)) if m.group(1) else None
            target = m.group(2).rstrip(",.")
            if not target.startswith("minecraft:"):
                target = "minecraft:" + target
            count_post = int(m.group(3)) if m.group(3) else (int(m.group(4)) if m.group(4) else None)
            count = count_pre or count_post or 1
            return {"type": "CRAFT", "target": target, "count": count}

        # Smelt
        m = self._SMELT_PATTERNS.search(text)
        if m:
            count_pre = int(m.group(1)) if m.group(1) else None
            target = m.group(2).rstrip(",.")
            if not target.startswith("minecraft:"):
                target = "minecraft:" + target
            count_post = int(m.group(3)) if m.group(3) else (int(m.group(4)) if m.group(4) else None)
            count = count_pre or count_post or 1
            return {"type": "SMELT", "target": target, "count": count}

        # Enchant
        m = self._ENCHANT_PATTERNS.search(text)
        if m:
            target = m.group(1).rstrip(",.")
            if not target.startswith("minecraft:"):
                target = "minecraft:" + target
            extra = {}
            # Check for option level in text
            opt_match = re.search(r"option\s*(\d)", text)
            if opt_match:
                extra["option"] = opt_match.group(1)
            elif "best" in text.lower() or "max" in text.lower():
                extra["option"] = "2"
            elif "cheap" in text.lower() or "basic" in text.lower():
                extra["option"] = "0"
            else:
                extra["option"] = "2"
            return {"type": "ENCHANT", "target": target, "extra": extra}

        # Brew
        m = self._BREW_PATTERNS.search(text)
        if m:
            target = m.group(1).rstrip(",.")
            count = int(m.group(2)) if m.group(2) else 3
            return {"type": "BREW", "target": target, "count": count}

        # Channel from transmute registry (modded/discovered items)
        m = self._CHANNEL_PATTERNS.search(text)
        if m:
            count_pre = int(m.group(1)) if m.group(1) else None
            raw_target = m.group(2).rstrip(",. ")
            count_post = int(m.group(3)) if m.group(3) else (int(m.group(4)) if m.group(4) else None)
            count = count_pre or count_post or 1
            target = self._resolve_transmute_target(raw_target)
            if target:
                return {"type": "CHANNEL", "target": target, "count": count}

        # Send item to another bot (natural language: "send 10 iron_ingot to Forge")
        m = self._SEND_ITEM_PATTERNS.search(text)
        if not m:
            m = self._SEND_ITEM_ARROW.search(text)
        if m:
            count_pre = int(m.group(1)) if m.group(1) else None
            item = m.group(2).rstrip(",.")
            target_bot = m.group(3)
            count_post = int(m.group(4)) if m.lastindex >= 4 and m.group(4) else None
            count = count_pre or count_post or 1
            if not item.startswith("minecraft:") and ":" not in item:
                item = "minecraft:" + item
            return {"type": "SEND_ITEM", "target": f"{item}>{target_bot}", "count": count}

        # Build a structure
        m = self._BUILD_PATTERNS.search(text)
        if m:
            blueprint = m.group(1).lower()
            if blueprint in self._VALID_BLUEPRINTS:
                material = m.group(2) if m.group(2) else None
                extra = {}
                if material:
                    if ":" not in material:
                        material = "minecraft:" + material
                    extra["material"] = material
                return {"type": "BUILD", "target": blueprint, "extra": extra}

        # Farm crops
        m = self._FARM_PATTERNS.search(text)
        if m:
            crop = m.group(1).lower()
            if crop in self._VALID_CROPS or crop == "farm":
                if crop == "farm":
                    crop = "wheat"
                material = m.group(2) if m.group(2) else None
                extra = {}
                if material:
                    if ":" not in material:
                        material = "minecraft:" + material
                    extra["material"] = material
                return {"type": "FARM", "target": crop, "extra": extra}

        # Also catch "build farm" -> FARM directive (not BUILD)
        if m is None:
            m = self._BUILD_PATTERNS.search(text)
            if m and m.group(1).lower() == "farm":
                material = m.group(2) if m.group(2) else None
                extra = {}
                if material:
                    if ":" not in material:
                        material = "minecraft:" + material
                    extra["material"] = material
                return {"type": "FARM", "target": "wheat", "extra": extra}

        # Container place
        if self._CONTAINER_PLACE_PATTERNS.search(text):
            return {"type": "CONTAINER_PLACE"}

        # Container search
        m = self._CONTAINER_SEARCH_PATTERNS.search(text)
        if m:
            item_match = re.search(r"(?:for|find)\s+(?:(\d+)x?\s+)?(?:minecraft:)?(\S+)", text, re.IGNORECASE)
            if not item_match:
                item_match = re.search(r"CONTAINER_SEARCH\s+(?:(\d+)x?\s+)?(?:minecraft:)?(\S+)", text, re.IGNORECASE)
            params = {"type": "CONTAINER_SEARCH", "count": 5}
            if item_match:
                item = item_match.group(2).rstrip(",.")
                if ":" not in item:
                    item = "minecraft:" + item
                params["target"] = item
            return params

        # Container store
        m = self._CONTAINER_STORE_PATTERNS.search(text)
        if m:
            count_str = m.group(1) or m.group(3)
            item_str = m.group(2) or m.group(4)
            if item_str:
                item_str = item_str.rstrip(",.")
                if ":" not in item_str:
                    item_str = "minecraft:" + item_str
                count = int(count_str) if count_str else 64
                return {"type": "CONTAINER_STORE", "target": item_str, "count": count}

        # Container withdraw
        m = self._CONTAINER_WITHDRAW_PATTERNS.search(text)
        if m:
            count_str = m.group(1) or m.group(3)
            item_str = m.group(2) or m.group(4)
            if item_str:
                item_str = item_str.rstrip(",.")
                if ":" not in item_str:
                    item_str = "minecraft:" + item_str
                count = int(count_str) if count_str else 64
                return {"type": "CONTAINER_WITHDRAW", "target": item_str, "count": count}

        # Store all (dump entire inventory)
        if self._STORE_ALL_PATTERNS.search(text):
            return {"type": "STORE_ALL"}

        # ME store (AE2 network)
        m = self._ME_STORE_PATTERNS.search(text)
        if m:
            count_str = m.group(1) or m.group(3)
            item_str = m.group(2) or m.group(4)
            if item_str:
                item_str = item_str.rstrip(",.")
                if item_str.lower() != "all" and ":" not in item_str:
                    item_str = "minecraft:" + item_str
                count = int(count_str) if count_str else 64
                return {"type": "ME_STORE", "target": item_str, "count": count}

        # ME withdraw (AE2 network)
        m = self._ME_WITHDRAW_PATTERNS.search(text)
        if m:
            count_str = m.group(1) or m.group(3)
            item_str = m.group(2) or m.group(4)
            if item_str:
                item_str = item_str.rstrip(",.")
                if ":" not in item_str:
                    item_str = "minecraft:" + item_str
                count = int(count_str) if count_str else 64
                return {"type": "ME_WITHDRAW", "target": item_str, "count": count}

        # Combat mode
        combat_match = re.search(
            r"(?:engage|enter|start|activate)\s+combat\s+(?:mode)?(?:\s+(\d+)s)?",
            text, re.IGNORECASE)
        if combat_match or re.search(r"combat\s+mode", text, re.IGNORECASE):
            duration = int(combat_match.group(1)) if combat_match and combat_match.group(1) else 300
            return {"type": "COMBAT", "count": duration, "radius": 128}

        # Attack specific target
        attack_match = re.search(
            r"(?:attack|fight|kill|hunt)\s+(?:all\s+)?(?:nearby\s+)?(?:minecraft:)?(\S+?)(?:\s+(\d+)s)?$",
            text, re.IGNORECASE)
        if attack_match:
            target = attack_match.group(1).rstrip(",.")
            duration = int(attack_match.group(2)) if attack_match.group(2) else 300
            return {"type": "COMBAT", "target": target, "count": duration, "radius": 128}

        # Follow player
        follow_match = re.search(
            r"(?:follow|come\s+to|goto_player|go\s+to\s+player)\s+(\S+)",
            text, re.IGNORECASE)
        if follow_match:
            target = follow_match.group(1).rstrip(",.")
            _INVALID_FOLLOW = {"dashboard", "menu", "screen", "ui", "map", "panel", "console", "log"}
            if target.lower() not in _INVALID_FOLLOW:
                return {"type": "FOLLOW", "target": target}

        # Teleport to dimension / coordinates
        m = self._TELEPORT_PATTERNS.search(text)
        if m:
            dim_name = (m.group(1) or m.group(2) or "").lower().strip()
            dimension = self._DIMENSION_ALIASES.get(dim_name, dim_name if ":" in dim_name else None)
            x = float(m.group(3)) if m.group(3) else 0.0
            y = float(m.group(4)) if m.group(4) else 70.0
            z = float(m.group(5)) if m.group(5) else 0.0
            if dimension:
                return {
                    "type": "TELEPORT", "x": x, "y": y, "z": z,
                    "extra": {"dimension": dimension},
                }

        # Wide search
        ws_match = re.search(
            r"wide\s+search\s+(?:for\s+)?(?:minecraft:)?(\S+?)(?:\s+\(entity\))?(?:\s+\[grid\s+(\d+)/(\d+)\])?$",
            text, re.IGNORECASE)
        if ws_match:
            target = ws_match.group(1).rstrip(",.")
            search_type = "entity" if "(entity)" in text.lower() else "block"
            extra = {"search_type": search_type, "radius": "512"}
            if ws_match.group(2) is not None:
                extra["bot_index"] = ws_match.group(2)
                extra["bot_count"] = ws_match.group(3)
            return {
                "type": "WIDE_SEARCH",
                "target": target,
                "extra": extra,
            }

        # Goto coordinates (x, y, z pattern)
        coord_match = re.search(r"(-?\d+)[,\s]+(-?\d+)[,\s]+(-?\d+)", text)
        if coord_match and any(w in text.lower() for w in ("go to", "goto", "travel", "navigate", "walk")):
            return {
                "type": "GOTO",
                "x": float(coord_match.group(1)),
                "y": float(coord_match.group(2)),
                "z": float(coord_match.group(3)),
            }

        return None

    def _get_my_inventory_summary(self):
        """Format this bot's cached inventory for the planner."""
        items = self._cached_inventory
        if not items:
            return ""
        lines = []
        for it in items:
            if it.get("item"):
                lines.append(f"{it['item']} x{it['count']}")
        if not lines:
            return ""
        return f"{self.name}: {', '.join(lines[:20])}"

    def _gather_all_inventories(self):
        """Gather inventory summaries from all bot runners (uses cached snapshots)."""
        summaries = []
        for name, runner in _all_runners.items():
            items = runner._cached_inventory
            if not items:
                summaries.append(f"- {name}: empty")
                continue
            lines = []
            for it in items[:15]:
                if it.get("item"):
                    lines.append(f"{it['item']} x{it['count']}")
            if lines:
                summaries.append(f"- {name}: {', '.join(lines)}")
            else:
                summaries.append(f"- {name}: empty")
        return "\n".join(summaries) if summaries else ""

    L2_MAX_RETRIES = 3

    def _idle_is_active(self) -> bool:
        """True if the bot's current directive is an IDLE that is still running.

        Read from the mod rather than cached here: the mod owns directive
        lifetime, and a cache would go stale the moment a work directive
        replaced the idle or the idle ended. Any failure to read is False, so an
        unreadable status falls back to sending (the old behaviour) rather than
        silently refusing to idle a bot that needs to.
        """
        try:
            directive = (api.get_brain(self.name) or {}).get("directive")
        except Exception:
            return False
        if not isinstance(directive, dict):
            return False
        if str(directive.get("type") or "").upper() != _IDLE_TYPE:
            return False
        return str(directive.get("status") or "").upper() == "ACTIVE"

    def _run_directive(self, directive_params, not_awaited_idle=False):
        """L2 layer: send directive to L1 brain, poll, retry with adjustments on failure.

        `not_awaited_idle` says the caller is the SCRIPT dispatch path, whose
        IDLE means "stand by until I say otherwise" and must be sent without
        being awaited. It defaults to False, so every other caller (the L3
        planner at agent.py:1724, the L1 step path at agent.py:5068) keeps the
        historic behaviour: an IDLE they send is polled like any other
        directive. Keying this on the IDLE type alone was wrong -- it silently
        changed planner/L1 IDLE, which this change is not scoped to.
        """
        original_params = dict(directive_params)
        retries = 0

        # Every caller lands here, so the volume is normalised once, before the
        # first attempt, and every retry carries the same corrected target.
        if directive_params.get("type", directive_params.get("directive_type")) == "BUILD":
            directive_params = self._normalise_build_volume(directive_params)

        while retries <= self.L2_MAX_RETRIES and not self._stop_event.is_set():
            params = dict(directive_params)
            # Callers name the kind `type` (the L3 path renames kind->type, the
            # L1 parser builds 'type'); api.set_directive names its parameter
            # `directive_type`. Accept either spelling so a caller may hand over
            # the callee-shaped dict unchanged.
            dtype = params.pop("type", None)
            if dtype is None:
                dtype = params.pop("directive_type", None)
            else:
                # The dict said `type`; the callee's keyword is
                # `directive_type`. dtype is passed POSITIONALLY, so the splat
                # must simply not still carry either name.
                params.pop("directive_type", None)

            # Send-once: while an IDLE is already the active directive, sending
            # another is a no-op the mod would accept, and re-issuing it every
            # pass would spam directive_started events. Checked before the send
            # so nothing goes out. Script-path only: a planner/L1 IDLE keeps the
            # historic always-send behaviour.
            if (not_awaited_idle and str(dtype or "").upper() == _IDLE_TYPE
                    and self._idle_is_active()):
                print(f"[{self.name}/L1] IDLE already active; not re-sending")
                return {"success": True, "reason": "idle_already_active",
                        "idle": True, "progress": {"counters": {}}}

            try:
                resp = api.set_directive(self.name, dtype, **params)
                status_msg = resp.get('status', 'unknown')
                directive_id = (resp.get('directive') or {}).get('id')
                print(f"[{self.name}/L1] Directive sent: {dtype} {params} -> {status_msg} (id={directive_id})")
                shared_state.push_event({"bot": self.name, "type": "directive_started", "directive": dtype, "target": params.get("target", ""), "count": params.get("count", ""), "retry": retries})
                if retries == 0:
                    api.system_chat(self.name, f"L1: {dtype} {params.get('target', '')}", "dark_aqua")
            except Exception as e:
                print(f"[{self.name}/L1] Failed to send directive: {e}")
                return {"success": False, "reason": str(e)}

            # A SCRIPT's IDLE is sent so the bot really stands idle, but it is
            # never polled: an IdleBehavior has no completion condition, so
            # waiting on it blocks the caller until DIRECTIVE_MAX_SECONDS and
            # nothing after this line ever runs (r10s1: the script's one IDLE
            # dispatch never returned, and the trial died at 860.3s inside the
            # poll). Report it accepted and let the caller carry on. A later
            # work directive replaces the idle and is polled normally.
            #
            # This is scoped by `not_awaited_idle` to the script path only. The
            # planner and L1 also dispatch IDLE (plan_orchestrator.py:932-967
            # guards the common shapes, but a mid-list IDLE is deliberately
            # dispatched), and those keep the historic polled behaviour.
            if not_awaited_idle and str(dtype or "").upper() == _IDLE_TYPE:
                # SENT, not COMPLETED: nothing was awaited and nothing is claimed
                # to have finished. The dispatch layer adds the single result
                # line for this dispatch (see `_l3_orchestrator_dispatch_impl`),
                # so no telemetry is pushed here.
                return {"success": True, "reason": "idle_sent", "idle": True,
                        "progress": {"counters": {}}}

            result = self._poll_directive(dtype=dtype, directive_id=directive_id)
            if result.get("reason") == "interrupted_by_chat":
                return result
            if result["success"]:
                # Store location memory on success
                self._store_success_memory(dtype, params, result.get("progress", {}))
                return result

            # L1 failed — L2 analyzes and retries
            reason = result.get("reason", "unknown")
            retries += 1
            if retries > self.L2_MAX_RETRIES:
                break

            adjusted = self._l2_adjust(dtype, params, reason)
            if adjusted is None:
                print(f"[{self.name}/L2] No adjustment possible for: {reason}")
                break

            directive_params = adjusted
            print(f"[{self.name}/L2] Retry {retries}/{self.L2_MAX_RETRIES}: {adjusted}")
            telemetry.push(self.name, "l2",
                           f"L2 retry {retries}/{self.L2_MAX_RETRIES}: {reason[:100]}")
            shared_state.push_event({"bot": self.name, "type": "l2_retry", "retry": retries, "reason": reason[:80]})
            api.system_chat(self.name, f"L2 retry {retries}: {reason[:30]}", "yellow")

        return {"success": False, "reason": result.get("reason", "unknown")}

    def _poll_directive(self, dtype="", directive_id=None):
        """Poll the brain until directive completes, fails, or is interrupted.

        directive_id (from the set_directive response) pins polling to THE
        directive we set — a stale read of the previous directive's terminal
        status gave phantom instant completions (finding D3).

        A wall-clock deadline bounds every directive: a wedged L1 behavior
        (Forge's CraftBehavior spun for HOURS re-channeling into a full
        inventory) otherwise hangs the orchestrator forever — attempts never
        increment, criteria never evaluate, the plan never fails. Timing out
        converts an infinite hang into an honest failure the plan layer can
        retry or replan."""
        deadline = time.time() + self.DIRECTIVE_MAX_SECONDS
        self._directive_missing_count = 0
        _last_poll_error_time = 0
        _ever_saw_directive = False
        _seen_events = set()
        _extended_once = False
        while not self._stop_event.is_set():
            if time.time() > deadline:
                mins = int(self.DIRECTIVE_MAX_SECONDS / 60)
                # L4 trigger: a wedged behavior used to be cancelled silently.
                # Surface it once; the player may grant one extension (a slow
                # dig is not a hang). Timeout or no answer = cancel, the old
                # behavior — and a second expiry cancels unconditionally.
                if not _extended_once:
                    import escalation
                    ruling = escalation.ask(
                        self.name, "directive_timeout",
                        f"{dtype} has run {mins}m without finishing — cancel as stuck?",
                        options=["cancel", "wait 5 more minutes"], timeout=60)
                    if ruling.get("answered") and ruling.get("text") == "wait 5 more minutes":
                        deadline = time.time() + 300
                        _extended_once = True
                        print(f"[{self.name}/L1] L4 granted {dtype} 5 more minutes")
                        continue
                print(f"[{self.name}/L1] Directive {dtype} exceeded {mins}m — cancelling as stuck")
                shared_state.push_event({"bot": self.name, "type": "directive_done",
                                         "status": "timeout", "directive": dtype})
                try:
                    api.cancel_directive(self.name, directive_id)
                except Exception:
                    pass
                return {"success": False,
                        "reason": f"directive_timeout after {mins}m (L1 behavior stuck)"}
            with self._lock:
                if self._new_messages:
                    reset_msgs = [m for m in self._new_messages if "RESET:" in m]
                    if reset_msgs:
                        print(f"[{self.name}/L1] Reset signal received, aborting directive")
                        return {"success": False, "reason": "reset"}
                    new_player_msgs = [
                        m for m in self._new_messages
                        if ": " in m and m.split(": ", 1)[0] not in _all_runners
                    ]
                    if new_player_msgs:
                        print(f"[{self.name}/L1] Interrupted by chat, cancelling directive")
                        try:
                            api.cancel_directive(self.name, directive_id)
                        except Exception:
                            pass
                        return {"success": False, "reason": "interrupted_by_chat"}

            try:
                brain_state = api.get_brain(self.name)
            except Exception as e:
                print(f"[{self.name}/L1] Poll error: {e}")
                _last_poll_error_time = time.time()
                self._stop_event.wait(self.DIRECTIVE_POLL_INTERVAL)
                continue

            directive_info = brain_state.get("directive")
            # A directive with a different id is not ours: either the
            # predecessor's terminal state (not started yet — treat as
            # missing) or a successor (we've been superseded).
            if directive_info and directive_id is not None:
                seen_id = directive_info.get("id")
                if seen_id is not None and seen_id != directive_id:
                    if seen_id > directive_id:
                        print(f"[{self.name}/L1] Superseded by directive id={seen_id}, abandoning poll")
                        return {"success": False, "reason": "superseded"}
                    directive_info = None
            if not directive_info:
                self._directive_missing_count += 1
                recently_had_errors = (time.time() - _last_poll_error_time) < 30
                if recently_had_errors:
                    if self._directive_missing_count >= 3:
                        self._directive_missing_count = 0
                        print(f"[{self.name}/L1] Directive lost after connection errors (server restart?)")
                        shared_state.push_event({"bot": self.name, "type": "directive_lost", "reason": "server_restart"})
                        return {"success": False, "reason": "directive_lost_server_restart"}
                    self._stop_event.wait(1.0)
                    continue
                if not _ever_saw_directive:
                    if self._directive_missing_count >= 5:
                        self._directive_missing_count = 0
                        # Fast directives (teleport already at target) can
                        # complete BETWEEN polls — the mod retains the last
                        # completed directive, so check before declaring death.
                        try:
                            last = api.get_directive(self.name).get("directive", {})
                            if directive_id is not None and last.get("id") == directive_id \
                                    and str(last.get("status", "")).upper() == "COMPLETED":
                                print(f"[{self.name}/L1] Directive id={directive_id} completed between polls")
                                return {"success": True, "reason": "completed_fast"}
                        except Exception:
                            pass
                        print(f"[{self.name}/L1] Directive never appeared (rejected or instant-cleared)")
                        return {"success": False, "reason": "directive_never_started"}
                    self._stop_event.wait(1.0)
                    continue
                if self._directive_missing_count >= 3:
                    self._directive_missing_count = 0
                    print(f"[{self.name}/L1] Directive cleared (assumed completed)")
                    return {"success": True, "progress": brain_state.get("progress", {})}
                self._stop_event.wait(1.0)
                continue
            else:
                self._directive_missing_count = 0
                _ever_saw_directive = True

            status = directive_info.get("status", "")
            if status == "COMPLETED":
                progress = brain_state.get("progress", {})
                # Remember WHERE this work happened, so a later order in this
                # same process ("go back to the area you cleared") can bind to
                # it instead of clarifying or inventing a location. Only work
                # sites record; the directive's own target is preferred over
                # the bot's position (see _record_worked_area).
                try:
                    self._record_worked_area(dtype, directive_info)
                except Exception as exc:
                    # Recording is additive: never let it turn a COMPLETED
                    # directive into a failure.
                    print(f"[{self.name}/L1] worked_area not recorded: {exc}")
                print(f"[{self.name}/L1] Directive COMPLETED: {progress.get('counters', {})}")
                shared_state.push_event({"bot": self.name, "type": "directive_done", "status": "completed", "counters": progress.get("counters", {})})
                # Deliberately NO cancel_directive here. The directive is already
                # terminal and BotBrain.activeDirective is null, so a cancel had
                # nothing to cancel -- but it DID clear lastDirective/lastProgress
                # (BotBrain.cancelDirective, BotBrain.java:62-64), destroying the
                # record a script reads. A script polling look.task() for
                # status == COMPLETED therefore never saw it and hung (trial 4.2
                # retry on TEST, 2026-11-22 04:28Z). The mod retains the terminal
                # directive on purpose; leave it for the scripts.
                return {"success": True, "progress": progress}
            elif status in ("FAILED", "CANCELLED"):
                reason = directive_info.get("failure_reason", status.lower())
                print(f"[{self.name}/L1] Directive {status}: {reason}")
                shared_state.push_event({"bot": self.name, "type": "directive_done", "status": status.lower(), "reason": reason[:100]})
                # No cancel here either -- same reason as COMPLETED above: the
                # terminal record is what makes look.task() able to report this
                # outcome to a script.
                return {"success": False, "reason": reason}

            progress = brain_state.get("progress", {})
            phase = progress.get("phase", "unknown")
            counters = progress.get("counters", {})
            state_desc = brain_state.get("state", "")
            print(f"[{self.name}/L1] {state_desc} (phase={phase}, counters={counters})")

            recent = progress.get("recent_events", [])
            for evt_text in recent:
                if evt_text not in _seen_events:
                    _seen_events.add(evt_text)
                    shared_state.push_event({
                        "bot": self.name,
                        "type": "l1_progress",
                        "directive": dtype,
                        "message": evt_text[:120],
                    })

            self._stop_event.wait(self.DIRECTIVE_POLL_INTERVAL)

        return {"success": False, "reason": "agent_stopped"}

    def _l2_adjust(self, dtype, params, reason):
        """L2 error analysis: adjust directive parameters based on failure reason."""
        reason_lower = reason.lower()

        # Mining: expand radius or try alternative block names
        if dtype == "MINE":
            if "could not find" in reason_lower:
                target = params.get("target", "")
                # Try alternative names
                alternatives = {
                    "log": ["oak_log", "birch_log", "spruce_log", "dark_oak_log"],
                    "oak_log": ["birch_log", "spruce_log", "jungle_log"],
                    "iron_ore": ["deepslate_iron_ore"],
                    "gold_ore": ["deepslate_gold_ore"],
                    "diamond_ore": ["deepslate_diamond_ore"],
                    "copper_ore": ["deepslate_copper_ore"],
                    "coal_ore": ["deepslate_coal_ore"],
                }
                if target in alternatives:
                    alt = alternatives[target]
                    # Pick next alternative we haven't tried
                    new_target = alt[0] if alt else None
                    if new_target:
                        return {"type": "MINE", "target": new_target,
                                "count": params.get("count", 1), "radius": 1024}
                # Just increase radius on retry
                current_radius = params.get("radius", 128)
                if current_radius < 1024:
                    return {"type": "MINE", "target": target,
                            "count": params.get("count", 1), "radius": 1024}

        # Crafting: most failures will be handled by L1 channeling now
        # But if recipe truly doesn't exist, no point retrying
        if dtype == "CRAFT":
            if "invalid item" in reason_lower or "no recipe" in reason_lower:
                return None  # Unrecoverable

        # Smelting: if no recipe exists for the requested target, fall back to
        # CHANNEL (transmute the desired output directly). Per user principle:
        # directives should never fail at L1 unless completely impossible.
        if dtype == "SMELT":
            if "no smelting recipe" in reason_lower or "no recipe" in reason_lower:
                target = params.get("target", "")
                count = params.get("count", 1)
                if target:
                    print(f"[{self.name}/L2] SMELT {target} has no recipe — falling back to CHANNEL")
                    return {"type": "CHANNEL", "target": target, "count": count}
            return None

        # Enchanting: L1 handles lapis channeling + meditation.
        # If table not found after full escalation, unrecoverable.
        if dtype == "ENCHANT":
            if "no enchantable item" in reason_lower:
                return None  # Nothing to enchant
            return None

        # Brewing: L1 handles ingredient channeling.
        # Unknown potion is unrecoverable.
        if dtype == "BREW":
            if "unknown potion" in reason_lower:
                return None
            return None

        # Channel: item not in registry is unrecoverable at L2.
        if dtype == "CHANNEL":
            if "not in transmute registry" in reason_lower:
                return None
            if "unknown item" in reason_lower:
                return None
            return None

        # Send item: if bot not found or item missing, unrecoverable.
        if dtype == "SEND_ITEM":
            return None

        # Build: out of materials might be recoverable if we mine more,
        # but that's a plan-level concern, not L2.
        if dtype == "BUILD":
            return None

        # Farm: crop/build failures are unrecoverable at L2.
        if dtype == "FARM":
            return None

        # Container ops: failures are unrecoverable at L2.
        if dtype in ("CONTAINER_PLACE", "CONTAINER_SEARCH", "CONTAINER_STORE", "CONTAINER_WITHDRAW"):
            return None

        return None

    def _store_success_memory(self, dtype, params, progress):
        """Store a brief memory on L1 success (location/event)."""
        if not self.semantic_mem:
            return
        try:
            if dtype == "MINE":
                target = params.get("target", "unknown")
                count = progress.get("counters", {}).get("blocks_mined", 0)
                if count > 0:
                    # Get bot position for location context
                    status = api.status(self.name)
                    pos = status.get("position", {})
                    text = f"Mined {count}x {target} near ({pos.get('x',0):.0f}, {pos.get('y',0):.0f}, {pos.get('z',0):.0f})"
                    self.semantic_mem.store(text, category="location")
            elif dtype == "CRAFT":
                target = params.get("target", "unknown")
                self.semantic_mem.store(f"Successfully crafted {target}", category="event")
        except Exception as e:
            print(f"[{self.name}/mem] store error after success: {e}")

        # Sync container registry changes to Postgres
        if dtype in ("CONTAINER_PLACE", "CONTAINER_SEARCH", "CONTAINER_STORE", "CONTAINER_WITHDRAW") and _container_db:
            try:
                _container_db.sync_from_mod()
            except Exception as e:
                print(f"[{self.name}/containers] sync error: {e}")

    # Known vanilla Minecraft items for primitive validation
    _VALID_MINE_TARGETS = {
        "oak_log", "birch_log", "spruce_log", "jungle_log", "acacia_log", "dark_oak_log",
        "cherry_log", "mangrove_log", "stone", "cobblestone", "deepslate", "cobbled_deepslate",
        "iron_ore", "deepslate_iron_ore", "gold_ore", "deepslate_gold_ore",
        "diamond_ore", "deepslate_diamond_ore", "coal_ore", "deepslate_coal_ore",
        "copper_ore", "deepslate_copper_ore", "lapis_ore", "deepslate_lapis_ore",
        "redstone_ore", "deepslate_redstone_ore", "emerald_ore", "deepslate_emerald_ore",
        "sand", "gravel", "dirt", "clay", "obsidian", "netherrack", "quartz_ore",
        "ancient_debris", "log", "logs", "ore",
    }

    def _validate_primitives(self, steps):
        """Filter out nonsensical L3 output — invalid items, bad coordinates, etc."""
        valid = []
        for step in steps:
            step_lower = step.lower()
            # Reject modded items
            if "mysticalagriculture" in step_lower or "essence" in step_lower:
                print(f"[{self.name}/L3-val] Rejected modded item: {step[:60]}")
                continue
            # Reject nonsense GOTO to origin/negative-y
            if "go to" in step_lower and "coordinates" in step_lower:
                import re
                coords = re.findall(r'[-\d.]+', step)
                if len(coords) >= 3:
                    x, y, z = float(coords[0]), float(coords[1]), float(coords[2])
                    if abs(x) + abs(y) + abs(z) < 5:
                        print(f"[{self.name}/L3-val] Rejected near-origin GOTO: {step[:60]}")
                        continue
                    if y < -64:
                        print(f"[{self.name}/L3-val] Rejected below-void GOTO: {step[:60]}")
                        continue
            # Reject items that don't exist (cobblestone_pickaxe etc.)
            if "craft" in step_lower:
                item = step_lower.split("craft")[-1].strip().replace("minecraft:", "")
                _NONEXISTENT = {"cobblestone_pickaxe", "cobblestone_sword", "cobblestone_axe",
                                "cobblestone_shovel", "cobblestone_hoe"}
                if any(bad in item for bad in _NONEXISTENT):
                    print(f"[{self.name}/L3-val] Rejected nonexistent item: {step[:60]}")
                    continue
            # Reject SEND_ITEM to non-existent bots
            if "send_item" in step_lower or ("send" in step_lower and ">" in step):
                known_bots = set(_all_runners.keys()) if _all_runners else set()
                bot_found = any(bn.lower() in step_lower for bn in known_bots)
                if not bot_found and known_bots:
                    print(f"[{self.name}/L3-val] Rejected SEND_ITEM to unknown bot: {step[:60]}")
                    continue
            valid.append(step)
        return valid if valid else None

    def _build_l3_prompt(self, failed_step, inv, failure_context=""):
        bot_names = ", ".join(sorted(_all_runners.keys())) if _all_runners else "none"
        failure_section = ""
        if failure_context:
            failure_section = f"""
FAILURE CONTEXT: {failure_context}
IMPORTANT: Use the failure context above to understand WHY the step failed. If the step was a CHANNEL/conjure action, output a CHANNEL primitive — do NOT replace it with MINE steps unless channeling is truly impossible. If parsing failed, reformat the same action as a valid primitive."""
        return f"""A Minecraft bot's plan step failed. Break it into smaller primitives.

PRIMITIVES you can use:
- {{"type": "MINE", "target": "<block>", "count": <n>}} — mine blocks
- {{"type": "CRAFT", "target": "minecraft:<item>", "count": <n>}} — craft items
- {{"type": "SMELT", "target": "<item>", "count": <n>}} — smelt in furnace
- {{"type": "GOTO", "x": <x>, "y": <y>, "z": <z>}} — walk to coordinates
- {{"type": "SEND_ITEM", "target": "<item_id>><bot_name>", "count": <n>}} — send items to another bot (ONLY use these bot names: {bot_names})
- {{"type": "BUILD", "target": "<blueprint>"}} — build a structure (shelter/wall/tower/platform)
- {{"type": "FARM", "target": "<crop>"}} — build and harvest a crop farm (wheat/carrot/potato/beetroot)
- {{"type": "CHANNEL", "target": "<modid:item>", "count": <n>}} — conjure/duplicate a discovered item using XP (for modded items that can't be crafted normally)
- {{"type": "CONTAINER_STORE", "target": "<item>", "count": <n>}} — store items from inventory into a container (auto-finds or conjures one)
- {{"type": "CONTAINER_WITHDRAW", "target": "<item>", "count": <n>}} — withdraw items from containers into inventory (auto-searches all containers)
- {{"type": "TELEPORT", "x": <x>, "y": <y>, "z": <z>, "extra": {{"dimension": "<dim>"}}}} — teleport to another dimension (minecraft:the_nether, minecraft:the_end, minecraft:overworld)

VALID MINE targets: cobblestone, stone, oak_log, birch_log, spruce_log, iron_ore, coal_ore, copper_ore, gold_ore, diamond_ore, lapis_ore, redstone_ore, emerald_ore, deepslate_iron_ore, deepslate_gold_ore, deepslate_diamond_ore, deepslate_lapis_ore, deepslate_redstone_ore, deepslate_emerald_ore, deepslate_coal_ore, deepslate_copper_ore, sand, gravel, clay, dirt, obsidian, netherrack, ancient_debris, quartz_ore, sugar_cane, bamboo, kelp, cactus
VALID CRAFT targets: stick, oak_planks, crafting_table, furnace, chest, wooden_pickaxe, wooden_axe, wooden_sword, wooden_shovel, stone_pickaxe, stone_axe, stone_sword, stone_shovel, iron_pickaxe, iron_axe, iron_sword, iron_shovel, diamond_pickaxe, diamond_sword, bucket, torch, ladder, iron_ingot, gold_ingot, copper_ingot, bread, bowl, paper, book, shears, bow, arrow, shield, bed, iron_helmet, iron_chestplate, iron_leggings, iron_boots, diamond_helmet, diamond_chestplate, diamond_leggings, diamond_boots, blast_furnace, smoker, anvil, brewing_stand, enchanting_table, bookshelf, rail, powered_rail, hopper, piston, golden_apple, golden_carrot
VALID SMELT targets: raw_iron, raw_gold, raw_copper, iron_ore, gold_ore, copper_ore, cobblestone, sand, clay_ball, oak_log, ancient_debris, potato, beef, raw_beef, porkchop, raw_porkchop, chicken, raw_chicken, mutton, raw_mutton, rabbit, raw_rabbit, cod, raw_cod, salmon, raw_salmon

FAILED STEP: "{failed_step}"
CURRENT INVENTORY: [{inv}]{failure_section}

Think about what sub-steps are needed. For example:
- To craft a stone_pickaxe: mine cobblestone, mine oak_log, then craft
- To smelt iron: mine iron_ore, craft a furnace, then smelt
- To mine underground: go to a cave entrance (y=40-60), then mine
- To channel/conjure a modded item: use CHANNEL with the exact modid:item_name

Respond with ONLY a JSON array. Example:
[{{"type": "MINE", "target": "cobblestone", "count": 8}}, {{"type": "MINE", "target": "oak_log", "count": 2}}, {{"type": "CRAFT", "target": "minecraft:furnace", "count": 1}}]"""

    def _l3_regenerate(self, failed_step, observation):
        """L3: Ask LLM to generate replacement L1 primitives for a failed step."""
        inv = ""
        try:
            inv_data = api.inventory(self.name)
            items = inv_data.get("inventory", [])
            inv = ", ".join(f"{it['item']} x{it['count']}" for it in items if it.get("item")) if items else "empty"
        except Exception:
            inv = "unknown"

        failure_ctx = getattr(self, '_last_failure_context', '')
        prompt = self._build_l3_prompt(failed_step, inv, failure_context=failure_ctx)

        try:
            response = brain.raw_generate(self.model, prompt)
            text = response.strip()
            start = text.find("[")
            end = text.rfind("]") + 1
            if start >= 0 and end > start:
                primitives = json.loads(text[start:end])
                if isinstance(primitives, list) and len(primitives) > 0:
                    valid, rejected = mc_items.validate_primitives(primitives)
                    if rejected:
                        reasons = ", ".join(r for _, r in rejected[:3])
                        print(f"[{self.name}/L3] Rejected {len(rejected)} primitives: {reasons}")
                    if not valid:
                        print(f"[{self.name}/L3] All primitives rejected")
                        return None
                    print(f"[{self.name}/L3] Got {len(valid)} valid primitives")
                    steps = []
                    known_bots = set(_all_runners.keys()) if _all_runners else set()
                    for p in valid:
                        ptype = p.get("type", "").upper()
                        target = p.get("target", "")
                        count = p.get("count", 1)
                        if ptype == "SEND_ITEM" and known_bots:
                            bot_in_target = any(bn in target for bn in known_bots)
                            if not bot_in_target:
                                print(f"[{self.name}/L3] Skipping SEND_ITEM to unknown bot: {target}")
                                continue
                        if ptype == "MINE":
                            steps.append(f"Find and mine {target} (at least {count})")
                        elif ptype == "CRAFT":
                            count_str = f"{count}x " if count > 1 else ""
                            steps.append(f"Craft {count_str}{target}")
                        elif ptype == "SMELT":
                            count_str = f"{count}x " if count > 1 else ""
                            steps.append(f"Smelt {count_str}{target} into ingots")
                        elif ptype == "CHANNEL":
                            count_str = f"{count}x " if count > 1 else ""
                            steps.append(f"Channel {count_str}{target}")
                        elif ptype == "CONTAINER_STORE":
                            steps.append(f"Store {count}x {target} into container")
                        elif ptype == "CONTAINER_WITHDRAW":
                            steps.append(f"Withdraw {count}x {target} from container")
                        elif ptype == "GOTO":
                            steps.append(f"Go to coordinates ({p.get('x',0)}, {p.get('y',0)}, {p.get('z',0)})")
                        elif ptype == "TELEPORT":
                            dim = p.get("extra", {}).get("dimension", "minecraft:overworld")
                            steps.append(f"Teleport to {dim} at ({p.get('x',0)}, {p.get('y',0)}, {p.get('z',0)})")
                        else:
                            steps.append(f"{ptype} {target}")
                    return steps if steps else None
            print(f"[{self.name}/L3] Could not parse response: {text[:100]}")
            return None
        except Exception as e:
            print(f"[{self.name}/L3] LLM call failed: {e}")
            return None

    def _l4_regenerate(self, failed_step, observation):
        """L4: Escalate to OpenAI API for primitive generation."""
        if not openai_brain.is_available():
            return None

        inv = ""
        try:
            inv_data = api.inventory(self.name)
            items = inv_data.get("inventory", [])
            inv = ", ".join(f"{it['item']} x{it['count']}" for it in items if it.get("item")) if items else "empty"
        except Exception:
            inv = "unknown"

        failure_ctx = getattr(self, '_last_failure_context', '')
        all_failed = getattr(self, '_all_failed_steps', set())
        all_failed.add(failed_step)
        if all_failed:
            tried_str = "; ".join(list(all_failed)[-8:])
            failure_ctx = f"{failure_ctx}\nALREADY TRIED (these approaches failed, do NOT repeat them): {tried_str}"
        prompt = self._build_l3_prompt(failed_step, inv, failure_context=failure_ctx)

        try:
            response = openai_brain.generate_primitives(prompt)
            if not response:
                return None
            text = response.strip()
            start = text.find("[")
            end = text.rfind("]") + 1
            if start >= 0 and end > start:
                primitives = json.loads(text[start:end])
                if isinstance(primitives, list) and len(primitives) > 0:
                    valid, rejected = mc_items.validate_primitives(primitives)
                    if rejected:
                        reasons = ", ".join(r for _, r in rejected[:3])
                        print(f"[{self.name}/L4] Rejected {len(rejected)} primitives: {reasons}")
                    if not valid:
                        print(f"[{self.name}/L4] All primitives rejected")
                        return None
                    print(f"[{self.name}/L4] Got {len(valid)} valid primitives")
                    steps = []
                    known_bots = set(_all_runners.keys()) if _all_runners else set()
                    for p in valid:
                        ptype = p.get("type", "").upper()
                        target = p.get("target", "")
                        count = p.get("count", 1)
                        if ptype == "SEND_ITEM" and known_bots:
                            bot_in_target = any(bn in target for bn in known_bots)
                            if not bot_in_target:
                                print(f"[{self.name}/L4] Skipping SEND_ITEM to unknown bot: {target}")
                                continue
                        if ptype == "MINE":
                            steps.append(f"Find and mine {target} (at least {count})")
                        elif ptype == "CRAFT":
                            count_str = f"{count}x " if count > 1 else ""
                            steps.append(f"Craft {count_str}{target}")
                        elif ptype == "SMELT":
                            count_str = f"{count}x " if count > 1 else ""
                            steps.append(f"Smelt {count_str}{target} into ingots")
                        elif ptype == "CHANNEL":
                            count_str = f"{count}x " if count > 1 else ""
                            steps.append(f"Channel {count_str}{target}")
                        elif ptype == "CONTAINER_STORE":
                            steps.append(f"Store {count}x {target} into container")
                        elif ptype == "CONTAINER_WITHDRAW":
                            steps.append(f"Withdraw {count}x {target} from container")
                        elif ptype == "GOTO":
                            steps.append(f"Go to coordinates ({p.get('x',0)}, {p.get('y',0)}, {p.get('z',0)})")
                        elif ptype == "TELEPORT":
                            dim = p.get("extra", {}).get("dimension", "minecraft:overworld")
                            steps.append(f"Teleport to {dim} at ({p.get('x',0)}, {p.get('y',0)}, {p.get('z',0)})")
                        else:
                            steps.append(f"{ptype} {target}")
                    return steps if steps else None
            print(f"[{self.name}/L4] Could not parse response: {text[:100]}")
            return None
        except Exception as e:
            print(f"[{self.name}/L4] OpenAI call failed: {e}")
            return None

    # Display caps for the script log relay (M3-1c). These are FLOOD GUARDS,
    # not correctness bounds: the runner already caps at 100 lines/min and
    # 1024 bytes/line (`agent-script-runner src/binding.js:38,41`) and reports
    # its own drops in `logs_dropped`. Printing an unbounded number of lines
    # from a looping script would let one bot bury every other line in the pod
    # log. When either cap bites the fact is printed, because a silent
    # truncation reads exactly like a script that logged less than it did.
    SCRIPT_LOG_MAX_LINES = 5
    SCRIPT_LOG_MAX_CHARS = 200
    SCRIPT_IDLE_LOG_INTERVAL_S = 60.0

    def _print_script_logs(self, st):
        """Relay the runner's `logs` for this tick into the agent log.

        Each entry is an OBJECT (`{level, line}`), not a bare string: the runner
        pushes what `api.log` received (agent-script-runner src/binding.js).
        Printing the whole entry with `%s` produced
        `log: {'level': 'info', 'line': '...'}` on TEST 2026-11-19 -- readable,
        but noisy enough to obscure the one field being read, and it buried the
        actual message inside a Python dict repr. Unwrap `line`, and keep
        `level` visible when it is not "info" so a warning is not silently
        promoted to a routine line. A non-object entry still prints, because a
        dropped log line is worse than an oddly formatted one.
        """
        logs = list(getattr(st, "last_logs", None) or [])
        dropped = getattr(st, "last_logs_dropped", 0) or 0
        shown = logs[:self.SCRIPT_LOG_MAX_LINES]
        for entry in shown:
            if isinstance(entry, dict):
                text = entry.get("line")
                if not isinstance(text, str):
                    text = repr(entry)
                level = entry.get("level")
                if isinstance(level, str) and level.lower() not in ("", "info"):
                    text = f"[{level}] {text}"
            else:
                text = entry if isinstance(entry, str) else repr(entry)
            if len(text) > self.SCRIPT_LOG_MAX_CHARS:
                text = text[:self.SCRIPT_LOG_MAX_CHARS] + "…"
            print(f"[{self.name}/script] log: {text}")
        hidden = len(logs) - len(shown)
        if hidden:
            print(f"[{self.name}/script] log: (+{hidden} more lines this tick, "
                  f"display cap {self.SCRIPT_LOG_MAX_LINES})")
        if dropped:
            # The runner's cap, not ours. Named separately so a reader can tell
            # the script was suppressed from logging from us not showing it.
            print(f"[{self.name}/script] log: runner dropped {dropped} line(s)")

    def _deliver_script_deliveries(self, deliveries):
        """Send the script's `say`/`send` calls through the existing paths.

        A `say` goes through `api.chat`, the same function the planner's chat
        uses, so the script's chat is rate-limited, shaped and logged exactly
        like the bot's own. A `send` goes through `BotRunner.send_bot_message`,
        the existing inter-bot path -- no new channel, and no second way for
        two bots to talk that a later reader would have to know about.

        Nothing here rate-limits: the runner already did (contract §8:
        `api.say` 30/min, `api.send` 20/min per bot, enforced in binding.js
        before the record is queued), so a second limiter here would be a
        second bound to keep in step and would drop what the runner allowed.

        It DOES dedupe content (change: script-say-dedupe). A script that runs
        every tick naturally repeats "No diamond ore within 5-block radius.",
        and a bot re-reading the same line every ten seconds reads as broken.
        So a line this bot already delivered through this path within the last
        60 seconds is suppressed. That is not a second limiter and does not
        contradict the paragraph above: it bounds how often the SAME line
        reaches chat, not how many DISTINCT lines a script may say per minute
        -- twelve different lines in a minute are all delivered, and the
        runner's caps are still the only rate bound.

        Returns `(delivered, suppressed)` for the caller's log. An individual
        delivery failing is caught and logged, never raised: a script must not
        kill the tick loop, and one unsendable `say` must not stop the `do`
        beside it from having already happened.
        """
        delivered = 0
        suppressed = 0
        # Not `getattr(..., None)`: an absent guard would silently disable
        # dedupe, which is exactly the failure mode where the feature looks
        # present and does nothing. Same reasoning as `_hold_script_result`.
        guard = self._script_say_guard
        for d in deliveries or []:
            call = d.get("call")
            text = d.get("text") or ""
            to = d.get("to") or ""
            # Checked before delivery, recorded only AFTER a successful send:
            # a `send` to a bot that is not running did not happen, and must
            # not open a window that would suppress a later real one.
            if call in ("say", "send"):
                should_deliver, first_suppression = guard.check(call, text, to)
                if not should_deliver:
                    suppressed += 1
                    if first_suppression:
                        # One line per key per window, not one per tick: a
                        # script repeating itself every tick would otherwise
                        # bury the log in its own suppression notices.
                        print(f"[{self.name}/script] suppressed a repeat "
                              f"{call} {text[:40]!r} (already said within "
                              f"{guard._window:g}s)")
                    continue
            try:
                if call == "say":
                    success = api.chat(self.name, d.get("text") or "")
                elif call == "send":
                    success = BotRunner.send_bot_message(
                        self.name, d.get("to") or "", d.get("text") or "")
                else:
                    # validated_deliveries refuses unknown kinds, so this is
                    # unreachable from ScriptTick; named rather than silent so
                    # a future caller passing its own list cannot slip one by.
                    print(f"[{self.name}/script] cannot deliver {call!r}")
                    continue
            except Exception as e:  # noqa: BLE001 — one line must not kill the tick
                print(f"[{self.name}/script] delivery of {call} failed: {e}")
                continue
            # `send_bot_message` returns False for a bot it does not know. That
            # is a real non-delivery and must not be counted: a script that
            # talks to a bot that is offline should be visible as such.
            if call == "send" and success is False:
                print(f"[{self.name}/script] send seq={d.get('seq')} "
                      f"not delivered: {d.get('to')!r} is not a running bot")
                continue
            if call in ("say", "send"):
                guard.deliver(call, text, to)
            delivered += 1
        if delivered or suppressed:
            print(f"[{self.name}/script] delivered {delivered} say/send call(s)"
                  f"{f', suppressed {suppressed} repeat(s)' if suppressed else ''}")
        return delivered, suppressed

    def _hold_script_result(self, result):
        """Park a script's `api.result(v)` for the next trigger (task 3.4).

        The call site is `getattr`-guarded so an older ScriptTick still works,
        which is exactly why this method must EXIST: with it missing, the
        guarded call returned None and every report was silently dropped while
        the suite stayed green. The report is held, never acted on here -- a
        result raises no trigger of its own (task 3.7); `_maybe_plan_on_result`
        is what turns it into a call, under the per-bot caps.

        The result carries the goal whose script produced it. `_script_hold` is
        NOT that goal: the bind releases the hold (2a.6), so by the time a
        script reports it is already None. Storing the hold's id here stored ""
        every time (observed on test 03:22Z: "delivering done result for goal
        ''" for a script bound while running `chat:dashboard:...#1`). The
        surviving record is the active goal, read the same way the 2a.15
        re-plan reads it, with the hold as fallback for a goal that never
        reached the orchestrator.
        """
        if not result:
            return
        text = result.get("text") if isinstance(result, dict) else None
        if not text:
            return
        value = {"text": text, "truncated": bool(result.get("truncated"))}
        hold = getattr(self, "_script_hold", None) or {}
        goal_id = (getattr(self, "_active_goal_id", "")
                   or hold.get("goal_id", ""))
        # Three outcomes, not two. The script's `done` flag says whether the
        # GOAL is met; it does not say whether the tick threw. A script
        # waiting for night returns `{done: false, reason: "waiting..."}`
        # every tick until dawn -- that is the script working, and delivering
        # it as an error unbound it and lost the goal (TEST 2026-11-22 12:28Z:
        # "delivering error result ... unbound the planner's script as its
        # result is handed back (error)", then a clarify question).
        #
        #   }`done: true`              -> deliver "done" (close the goal)
        #   }`done: false`             -> deliver NOTHING; keep the binding
        #   }runtime error / throw     -> deliver "error", bounded by the caps
        #   }no verdict (plain text)   -> keep the old "done" trigger
        #
        # `error` is set only where the runtime observed a failure
        # (script_tick._use_tick_result), never from a reported status.
        verdict = result.get("ok")
        if result.get("error"):
            trigger = "error"
        elif verdict is False:
            # Still working: no delivery at all. Returning here keeps
            # `_script_hold` and the goal intact for the next tick.
            return
        else:
            trigger = "done"
        self._result_slot.store(goal_id, value, trigger)

    def _note_script_idle(self):
        """Say, at most once per interval, that the script proposed nothing.

        Rate-limited rather than per-tick: a bot held by the gate can stay idle
        for minutes, and one line per tick would make the log unreadable in the
        opposite direction. The interval is wall-clock, so it survives a slow
        tick loop without drifting.
        """
        import time
        now = time.monotonic()
        last = getattr(self, "_script_idle_logged_at", None)
        if last is not None and (now - last) < self.SCRIPT_IDLE_LOG_INTERVAL_S:
            return
        self._script_idle_logged_at = now
        ticks = getattr(self, "_script_idle_ticks", 0) + 1
        self._script_idle_ticks = ticks
        print(f"[{self.name}/script] idle: no actions ({ticks} idle log point(s))")

    def _note_script_idle_tick(self) -> bool:
        """Count CONSECUTIVE ticks with no action; True at SCRIPT_IDLE_MAX.

        Trial 4.2 retry (TEST, 2026-11-22 04:28Z): Forge's script waited on a
        completion that had already happened but was unreadable, so it
        dispatched nothing, every tick, until a human restarted the agent. The
        goal was unfinished the whole time. A wait that can never end must not
        be able to hold a bot.

        Counted per TICK, unlike `_note_script_idle`'s log points, so the bound
        is a real duration rather than a side effect of the log rate limit. Any
        dispatch resets the run, so a script that acts intermittently -- the
        normal shape for one polling a long walk -- is never idle for long
        enough to trip it. Returns True when the bound is reached; the caller
        yields the goal through the same path as the repeat guard.
        """
        ticks = getattr(self, "_script_idle_run", 0) + 1
        self._script_idle_run = ticks
        return ticks >= SCRIPT_IDLE_MAX

    def _record_code_time_tick(self):
        """Count one sent tick against this bot's code time (task 5.1).

        The single call site is `_run_script_tick`, just after `st.tick()` and
        below the hold early-return. Kept as a method, not an inline attribute
        read, for two reasons: the test suite builds runners with `__new__` so
        `__init__` never runs and `self.code_time` would be absent (this
        creates it lazily, matching how a metered tick is the only thing that
        ever needs it), and it gives 5.5 one seam to drive without a sandbox.
        """
        meter = getattr(self, "code_time", None)
        if meter is None:
            meter = self.code_time = CodeTimeMeter()
        meter.record_tick()

    @staticmethod
    def _report_observed_at():
        """UTC now in the `%Y-%m-%dT%H:%M:%SZ` shape the design's example uses.

        Seconds resolution and a trailing `Z`, not `isoformat()`: the mod parses
        this to date staleness from the SENDER's clock, so the format is part of
        the contract rather than a convenience.
        """
        import datetime
        return datetime.datetime.now(datetime.timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ")

    def _report_script_state(self, st):
        """Send this bot's state to the mod if the report channel says it is due.

        Task 5.6. Called once per SENT tick from `_run_script_tick`, beside the
        metering call and for the same reason: the report says what the tick
        that was actually sent did. Wrapped so a reporter failure -- a dead mod,
        a slow socket, a bug in this channel -- can never break a tick that has
        already done real work.
        """
        try:
            sender = getattr(self, "script_reporter", None)
            if sender is None:
                return
            state = getattr(st, "last_state", None)
            if state is None:
                # No tick reached the runner (no script, no runner, no token),
                # so there is no runner state to report. `report()` would raise
                # on it -- `None` is deliberately not in the state vocabulary --
                # and the except below would swallow that as though it were a
                # transport failure, losing a report without counting it. Skip
                # explicitly: the next tick that reaches the runner reports.
                return
            meter = getattr(self, "code_time", None)
            hours = meter.usage_hours() if meter is not None else None
            ticks = meter.tick_count() if meter is not None else None
            sender.report(
                self.name,
                state,
                hours,
                ticks,
                self._report_observed_at(),
                getattr(st, "_revision", None),
            )
        except Exception:
            # One dropped report, superseded by the next interval. See
            # script_report.py: nothing is queued or retried here either.
            pass

    def _run_script_tick(self):
        """Run one script-mode tick. Return True if the script handled it.

        True means this tick is DONE and the caller should skip the planner.
        False covers every other outcome: no script configured, the script file
        unreadable, the runner refusing/silent/erroring, the script proposing
        nothing, or every proposed action being refused. All of those must let
        the L1/L3 path run exactly as it did before, so this never raises and
        never returns True without having actually executed something.

        SCRIPT_HELD is the third outcome (M3-1g task 9.8): a player goal is
        holding the script. It is falsy, so the loop still falls through and the
        planner proceeds with the goal, but it is not False -- the "did not run,
        planner may" case the memory clause forbids conflating with a hold.

        The one asymmetry worth stating: a script that deliberately returns []
        (it chose not to act) falls through to the planner too. Suppressing the
        planner on an intentional no-op would turn a quiet script into a dead
        bot, which is the failure mode task 7.2 exists to prevent.
        """
        try:
            st = self._get_script_tick()
            if st is None:
                return False
            # M3-1g task 9.8: a player goal holds the script. _maybe_plan ran
            # BEFORE this (:3074 vs :3082) and already spawned the planner for
            # the goal, so dispatching script actions here would put two actors
            # on one intent -- the exact double-issue this task exists to stop.
            # Return SCRIPT_HELD, the THIRD outcome: not True ("handled") and
            # not False ("did not run, planner may" -- the forbidden fallback
            # that wipes memory). It is falsy, so the loop still falls through
            # and the goal proceeds; identity tells callers it was a hold.
            hold = getattr(self, "_script_hold", None)
            if hold:
                # Backstop (spec, "A Script Bot Obeys A Player Order, Then
                # Resumes Its Routine"): a goal that never becomes terminal
                # must not hold the script forever. Normal ends release the
                # hold through _end_script_hold; past SCRIPT_HOLD_MAX_S the
                # routine wins and the script resumes here. The owning goal's
                # late release is then a goal-id no-op, and its orchestrator
                # thread is left to finish on its own.
                # A missing, zero or negative timestamp means "no timestamp
                # recorded" -> the hold is not aged (it was just taken, or a
                # test set the dict directly): never let an absent timestamp
                # read as an ancient hold and release it. A timestamp in the
                # future is treated the same way (age clamps at 0).
                ts = getattr(self, "_script_hold_ts", 0.0) or 0.0
                if ts <= 0.0:
                    age = 0.0
                else:
                    age = max(0.0, time.time() - ts)
                # Strictly longer than the bound (spec wording), not at it.
                if age > SCRIPT_HOLD_MAX_S:
                    print(f"[{self.name}/hold] goal {hold.get('goal_id')!r} held the "
                          f"script {age:.0f}s (bound {SCRIPT_HOLD_MAX_S}s); releasing "
                          f"the hold so the routine resumes")
                    self._end_script_hold(hold.get("goal_id"))
                    # Fall through to the tick: the script resumes this pass.
                else:
                    print(f"[{self.name}/script] held by goal {hold.get('goal_id')!r}, not dispatching")
                    return SCRIPT_HELD
            handled, actions, refusals, detail = st.tick()
            # Code-time metering (task 5.1): count THIS sent tick, one period.
            # Placed exactly here -- AFTER the hold early-return above, and at
            # the only non-dry tick site -- so it counts a tick the game really
            # sent and nothing else. A held script returns before this line;
            # the dry/rehearsal path (:4009) is a different call and never
            # reaches this one, which is why metering is NOT a ScriptTick
            # method. The unit is the tick period, not CPU or a wall clock
            # between ticks (spec, "Code Time Is Metered Per Bot").
            self._record_code_time_tick()
            # Task 5.6: report this bot's state to the mod, if due. Same seam as
            # the meter and for the same reason -- both describe the tick that
            # was actually sent. A no-op unless `script_reporter` is attached,
            # so every existing caller is unaffected.
            self._report_script_state(st)
            # `say`/`send` are delivered HERE, through the same functions the
            # planner uses, not through the directive dispatch below: they are
            # runner actions with no `kind` (contract §4.1; agent-script-runner
            # src/binding.js:259/271), so the dispatch set is untouched.
            #
            # Delivered BEFORE the `ran == 0` fallback so a say-only tick is
            # not read as "nothing happened" -- that reading is exactly the
            # 2026-11-20 22:21Z failure, where a script calling api.say every
            # minute never spoke. A dry tick carries no deliveries at all
            # (ScriptTick clears them), so a rehearsal cannot become visible.
            #
            # Suppressed repeats are NOT a refusal: the script did produce
            # output and did not fail, so the tick is handled either way. The
            # counts are logged by the delivery loop itself; kept here so a
            # suppressed-only tick reads as handled rather than as nothing.
            _delivered, _suppressed = self._deliver_script_deliveries(
                getattr(st, "last_deliveries", []))
            # The script's report, if it made one. Stored into the ONE slot for
            # this bot; a later report replaces it (task 3.4). Placed here so a
            # report is held whichever branch the tick takes next -- a script
            # that reports and then proposes nothing still has its report
            # waiting, which is the ordinary "I finished, here is what I found"
            # shape. A dry tick never reaches this line.
            self._hold_script_result(getattr(st, "last_result", None))
            # The script's OWN log lines, whatever the outcome. Before M3-1c
            # this happened not at all: `script_client` did not read the
            # runner's `logs` field, so `api.log()` -- including the action
            # gate's line that M3-1b added to end the silence -- was produced
            # in the sandbox and discarded at the wire. Printed here rather
            # than after the handled check because a script that logs and then
            # declines is exactly the case that could not be diagnosed.
            self._print_script_logs(st)
            for r in refusals:
                print(f"[{self.name}/script] refused action: {r}")
            if not handled:
                # detail is the reason; it is logged only when a script was
                # expected, so a bot with no script stays quiet.
                if detail and detail != "no script":
                    print(f"[{self.name}/script] falling back to planner: {detail}")
                return False
            if not actions:
                # The script ran, handled the tick, and proposed nothing. This
                # used to return in silence, which made "bound and gated",
                # "bound and never called" and "never bound" identical from the
                # outside. Rate-limited so a bot that stays idle does not fill
                # the log: one line on entry, then at most one per minute.
                # A suppressed repeat is not "nothing to say": the script DID
                # produce output and it was handled. Without this, a script
                # repeating one line every tick reads as idle on every tick
                # after the first -- the 2026-11-20 22:21Z "nothing happened"
                # fallback in a new costume.
                if _suppressed:
                    return True
                if self._directive_in_progress(st):
                    # Not idle in the SCRIPT_IDLE_MAX sense: the script
                    # dispatched nothing because the bot is walking a GOTO.
                    # Reset that run rather than hold it, so a walk never
                    # contributes to the bound that yields the goal.
                    self._script_idle_run = 0
                    # But an ACTIVE directive can itself be the wait that never
                    # ends: a behaviour with no terminal exit holds the goal
                    # forever, and resetting above is what makes it invisible.
                    # Count that run separately and bound it.
                    if not self._has_active_goal():
                        self._script_active_run = 0
                        return False
                    self._script_active_run = getattr(
                        self, "_script_active_run", 0) + 1
                    _active_max = _directive_max_ticks(
                        (self._directive_type_in_progress(st) or "").upper())
                    if self._script_active_run >= _active_max:
                        self._script_active_run = 0
                        self._yield_script_to_planner(
                            f"directive ACTIVE for {_active_max} "
                            "consecutive ticks (no terminal result) while its "
                            "goal was unfinished -- re-planning so the wait "
                            "cannot outlive the bound")
                    return False
                # No directive in flight: whatever ACTIVE run was counted is
                # over, so this bound is on CONSECUTIVE ticks, not a total.
                self._script_active_run = 0
                # A REPORTED wait is not idleness. A script that returns
                # `{done: false, reason: "waiting for night"}` dispatched
                # nothing because it is doing its job -- the wait IS the goal.
                # Counting it toward the bound would discard the script right
                # before its condition arrives, converting the one case the
                # framework exists for into trial 4.2's failure. The bound is
                # for a script that is SILENT: nothing dispatched, nothing
                # reported. `_reported_a_wait` reads the same tick result the
                # result slot does, so the two cannot disagree.
                if _reported_a_wait(getattr(st, "last_result", None)):
                    self._script_idle_run = 0
                    self._note_script_idle()
                    return False
                self._note_script_idle()
                # A wait that can never end must not hold the goal forever. The
                # planner gets the tick either way (this returns False), but on
                # its own that leaves the SAME bound script polling the same
                # impossible condition next tick -- which is trial 4.2 retry.
                # At the bound, yield the goal so it is unbound and re-planned
                # instead of respinning the identical wait.
                #
                # A bot with NO goal is not counted at all. Counting it would
                # climb to the bound, reset, and climb again -- a "not yielding"
                # line every SCRIPT_IDLE_MAX ticks forever, which is the same
                # unbounded repeat this guard exists to end, only quieter. The
                # idle log line above is already the right output for it.
                if not self._has_active_goal():
                    return False
                if self._note_script_idle_tick():
                    self._yield_script_to_planner(
                        f"idle: dispatched nothing for {SCRIPT_IDLE_MAX} "
                        "consecutive ticks while its goal was unfinished")
                return False
            # `actions` are BOUND actions: `{"kind": KIND, ...allowed args}`
            # (action_binding.py:82) -- not `{"directive": {...}}`. An earlier
            # version read `act["directive"]`, got None for every action, and
            # `continue`d: the log above counted actions that then ran nothing.
            # A run would have looked like it applied work while executing none
            # of it.
            #
            # Dispatch goes through _l3_orchestrator_dispatch, NOT _run_directive
            # directly. BINDABLE_KINDS is the mod's 35 plus the agent's 10, and
            # the agent-side ones are not mod directives: EQUIP maps to
            # api.equip_all, DROP resolves an item to inventory slots, VAULT_*,
            # PROVISION_TERMINAL and ASK_PLAYER are all special-cased in the
            # orchestrator (agent.py:901). Posting those as mod directives fails
            # - and since a refusal here used to still return True, the failure
            # consumed the tick and the planner never ran. The orchestrator
            # handles both vocabularies and reports COMPLETED/FAILED without
            # raising, so it is also the honest place to learn whether anything
            # actually ran.
            print(f"[{self.name}/script] {len(actions)} action(s) this tick")
            # A tick whose ONLY actions are not-awaited script IDLEs is the
            # bot standing still -- it dispatched nothing the mod acts on. If
            # that tick also REPORTS a wait, it is a reported wait exactly as
            # the silent case above, and the exemption above is inside `if not
            # actions:`, so a script that waits AND idles never reached it.
            # Such a pass would accrue toward SCRIPT_IDLE_MAX and be yielded
            # after five waiting ticks -- ending a script that is correctly
            # waiting for night long before dawn. (r12s1 does NOT exhibit this:
            # its script dispatched a single IDLE and was yielded by the SPIN
            # bound at :178. The shape is reachable whenever a waiting script
            # idles on consecutive ticks, which no trial has yet recorded.)
            _only_unawaited_idle = all(
                isinstance(a, dict) and _is_idle_kind(a) for a in actions)
            if _only_unawaited_idle and _reported_a_wait(
                    getattr(st, "last_result", None)):
                # The wait IS the goal. This is the silent reported-wait
                # branch's shape -- reset the idle run, count once, return.
                # The RESET carries the exemption: reset-then-count leaves
                # `_script_idle_run` at 1, never at the bound, so no count of
                # such passes can trip it. The return is NOT what exempts; the
                # fall-through path below also sets `_script_idle_run = 0`, so
                # deleting this return alone leaves the counter at 0 as well.
                # The return skips the rest of the dispatch body: the
                # per-action trace and the dispatch loop, which would send
                # this pass's IDLE to the mod as work.
                # The silent branch at :4411 has the same three statements and
                # the same reason for lacking a reachable bound.
                #
                # Accruing here would keep SCRIPT_IDLE_MAX reachable for a
                # script that reports, every tick, that it is waiting: five
                # waiting ticks would yield it long before dawn. A reported
                # wait is bounded by the goal's per-task deadline, not by
                # SCRIPT_IDLE_MAX.
                self._script_idle_run = 0
                self._script_active_run = 0
                self._note_script_idle()
                return False
            # Dispatching anything resets the idle run: the bound is consecutive
            # idle ticks, and a script that acts at all is not the hung wait it
            # exists to catch.
            self._script_idle_run = 0
            # A dispatched action is new work, so any directive still ACTIVE
            # from here is a NEW wait, not the continuation of the one being
            # bounded. Without this, a script issuing a directive every tick
            # would accrue to the bound while making progress.
            self._script_active_run = 0
            # The runner's seq for each bound action, in the same order. It is
            # NOT inside the action dict: bind_action refuses unknown keys and
            # _l3_orchestrator_dispatch strips anything outside the mod call's
            # signature. It exists so the log can be matched to the script's
            # own call, which is M2 §8.2's evidence requirement.
            seqs = list(getattr(st, "_last_action_seqs", []) or [])
            ran = 0
            # The action(s) that actually ran this tick, in dispatch order, as
            # their identity keys. Used after the loop for the spin check: a
            # tick that dispatched a non-empty set but ran nothing is the
            # all-refused case and is handled below, so this is only reached
            # when something completed.
            ran_keys = []
            for i, act in enumerate(actions):
                if not isinstance(act, dict) or not act.get("kind"):
                    continue
                kind = act["kind"]
                directive = dict(act)
                seq = seqs[i] if i < len(seqs) else None
                print(f"[{self.name}/script] dispatch: {kind} seq={seq} {directive}")
                result = self._l3_orchestrator_dispatch(directive,
                                                        from_script=True)
                if isinstance(result, str) and result.startswith("FAILED"):
                    # Refused or unroutable: this action did not happen. Leave
                    # `ran` alone so the tick falls through to the planner
                    # rather than consuming it on work that never occurred.
                    print(f"[{self.name}/script] not executed: {result}")
                    continue
                ran += 1
                # An IDLE that was sent but not awaited is the bot standing
                # still, not the script completing work. Counting it would make
                # five consecutive idle ticks indistinguishable from a script
                # spinning on one action whose completion check never fires, and
                # would yield a goal that is working correctly. See "An IDLE
                # order in flight does not take the pass from its script".
                if not _is_idle_kind(directive):
                    ran_keys.append(_script_action_key(directive))
                if "interrupted_by_chat" in str(result):
                    return True
            if ran == 0:
                # Every action was refused. Nothing happened, so the planner
                # gets the tick: a script that asks for impossible work must
                # not silently become a dead bot.
                print(f"[{self.name}/script] no action executed, falling back")
                # Option 1 (task 2a.14): an all-refused tick is a script that
                # CANNOT dispatch, not one to wait out. Unbind it so the next
                # tick does not rebuild and re-propose the same impossible
                # actions, and drop the stale step list so `call_plan` is asked
                # again rather than the identical refused script repeating
                # forever -- trial 4.1 measured 69 refusals and 0 new plans in
                # six minutes. `refusals` non-empty is the all-refused test:
                # `actions` was non-empty here (a script that proposed nothing
                # returned above) and none of them ran.
                if refusals:
                    # Task 2a.15: capture the goal BEFORE clearing the plan.
                    # Unbinding removes the script as driver; it does not by
                    # itself put the goal back in front of `call_plan`, because
                    # execute_task already returned on its own thread. So the
                    # goal is re-submitted explicitly here, under the spin
                    # bound. The ACTIVE goal is read, not `_script_hold`: the
                    # bind released that hold (2a.6), so it is already None.
                    self._yield_script_to_planner(
                        f"option 1: all {len(refusals)} action(s) refused")
                return False
            # The script dispatched work that COMPLETED. If it keeps completing
            # the IDENTICAL action, its own completion check is not firing and
            # re-issuing cannot fix that -- trial 4.3 re-sent one GOTO 10+ times
            # until a human restarted the agent. Counted per identical action,
            # reset by any different one, and yielded through the same path as
            # an all-refused tick so the re-plan is bounded too.
            if ran_keys and self._note_script_repeat(ran_keys):
                self._yield_script_to_planner(
                    f"spin: the same action completed {SCRIPT_REPEAT_MAX} times in a row")
            return True
        except Exception as e:  # noqa: BLE001 — a script must never kill the loop
            print(f"[{self.name}/script] tick error, using planner: {e}")
            return False

    def _dry_tick(self, source):
        """Run `source` once against the bot's snapshot, dispatching nothing.

        M3-2 step (a). A planner-authored script must survive its first real
        tick before it is bound. Parsing proves it is code; only running it
        proves it does not throw, blow the 8-host-call budget, or loop past the
        CPU budget on tick one.

        Three things this must not do, each of which fails silently:

          - DISPATCH. The queued actions are dropped. `api.do` only pushes onto
            the runner's per-tick `state.actions` (agent-script-runner
            src/binding.js:244-251), so a tick whose return value is ignored
            already reaches nothing.

          - SPEND THE RATE BUDGET. The tick is sent with the runner's dry
            flag, so the runner evaluates it against a throwaway `botState` of
            its own and neither reads nor writes the live window
            (agent-script-runner worker.js dryEvaluate). The agent cannot
            achieve this locally and never could: `ScriptTick` does not
            evaluate JS in-process, it POSTs to the runner
            (script_tick.py:359), and the `botState` lives inside that
            service -- one long-lived object per cached worker. An earlier
            revision of this docstring said the cost was unavoidable and left
            it as an open decision; the runner gained dry mode (live on test
            2026-11-20 as the m32a image) and `script_tick.ScriptTick` now
            carries `dry` on the wire, so the cost is zero and this is the
            mechanism that makes it zero.

          - CARRY MEMORY. `api.remember` writes per-tick `state.memoryOut`
            (binding.js:314), which the sandbox discards -- but script_tick.py
            :387 adopts `result.memory` into `self._memory`. That adoption
            is downstream of the sandbox, so ignoring the returned memory here
            is the whole guard.

        Returns True iff the tick reported `ok`. Every other outcome -- threw,
        host_calls_exceeded, cpu_exceeded, no script support -- is False, and
        the caller falls back to the plain planner while keeping any previously
        bound script in force.

        `ok` is NOT `handled`. Those two came apart on the `all actions
        refused` path (script_tick.py:386-391): a script that runs cleanly and
        emits only actions the binding layer will not take returns
        `handled=False` with detail "all actions refused". That is a real
        script doing a real thing, and a dry tick that read `handled` would
        refuse to bind it -- so a planner-authored `api.say` script, whose
        every action is undispatchable by design, could never be bound at all.
        A dry tick's question is "can this script run against this bot", not
        "did it queue a dispatchable action"; the answer to the second is no
        for the whole say/send/log family and that is not a failure.
        """
        if not source:
            return False
        # A test injects a stub here so the gate's decisions can be exercised
        # without a sandbox. Production leaves this absent.
        factory = getattr(self, "_dry_script_factory", None)
        # Imported here rather than inside the branch below: the refusal carve-
        # out after the tick compares against a constant from this module, so
        # the name must be bound on the stub path too.
        import script_tick
        try:
            if factory is not None:
                st = factory(source)
            else:
                st = script_tick.ScriptTick(api, self.name, source, dry=True)
            handled, actions, refusals, detail = st.tick()
        except Exception as e:  # noqa: BLE001
            print(f"[{self.name}/script] dry tick unavailable: {e}")
            return False
        # A post-run binding refusal is NOT a dry-tick failure: the script ran.
        # Read the refusal apart from a genuine non-run so an `api.say` script,
        # all of whose actions are deliberately undispatchable, still binds.
        if not handled and detail != script_tick.DETAIL_ALL_ACTIONS_REFUSED:
            # The source is logged here and NOWHERE ELSE. It is model output —
            # the same characters in `response_raw`, which the DPO trainer reads
            # (build_dpo_dataset.py) — so putting it there would train on a
            # script the gate just refused. The agent log is write-only to the
            # trainer, which is why this is the one safe place for it.
            print(f"[{self.name}/script] dry tick failed ({detail}); "
                  f"not binding the written script")
            print(f"[{self.name}/script] refused source "
                  f"({len(source)} chars): {_source_preview(source)}")
            return False
        if not handled:
            print(f"[{self.name}/script] dry tick ok (ran; "
                  f"{len(refusals)} action(s) refused at binding, none dispatched)")
            return True
        # Deliberately NOT adopted: `st` owns its own memory and it dies here.
        # Nothing is assigned to self._script_memory.
        print(f"[{self.name}/script] dry tick ok "
              f"({len(actions)} action(s) dropped, none dispatched)")
        return True

    def _bound_script_path(self):
        """The script file bound to this bot, or None.

        Reads `<scripts dir>/bindings.json`, a map of bot name -> script
        filename. Everything about this is deliberately dull: one small JSON
        file, read once, no state. The interesting part is only where it lives
        (a ConfigMap, so it survives pod restarts) and what its absence means
        (this bot runs the planner, unchanged).

        Every failure returns None with a log line rather than raising: a bad
        bindings file must not stop the other four bots from running, and a bot
        that silently loses its script is the failure this whole step exists to
        make visible.
        """
        import os as _os
        # No baked-in fallback. SCRIPTS_DIR must be set by the deployment
        # because the bindings live in a ConfigMap, and the image's own
        # scripts/bindings.json is a build-time artefact that would bind the
        # WRONG file -- silently -- in exactly the configuration that looks
        # safest: mount failed AND env unset. Measured on TEST 2026-11-11: with
        # the env unset, Scout bound the image's copy and every log line read
        # normal.
        scripts_dir = (_os.getenv("SCRIPTS_DIR") or "").strip()
        if not scripts_dir:
            print(f"[{self.name}/script] SCRIPTS_DIR is not set; script mode "
                  f"disabled rather than falling back to the image's copy")
            return None
        bindings_path = _os.path.join(scripts_dir, "bindings.json")
        try:
            with open(bindings_path, encoding="utf-8") as f:
                bindings = json.load(f)
        except FileNotFoundError:
            # Genuinely absent: no ConfigMap mounted here. That is a deployment
            # fault, not a bot without a script, so say which one it is.
            print(f"[{self.name}/script] no bindings at {bindings_path}; "
                  f"this bot runs the planner")
            return None
        except (OSError, ValueError) as e:
            print(f"[{self.name}/script] cannot read {bindings_path}: {e}")
            return None
        if not isinstance(bindings, dict):
            print(f"[{self.name}/script] {bindings_path} is not an object; ignoring")
            return None
        name = bindings.get(self.name)
        if not name:
            return None
        if not isinstance(name, str) or "/" in name or name.startswith("."):
            # A binding names a file inside the scripts dir, not a path. This
            # keeps a malformed bindings file from reading something arbitrary.
            print(f"[{self.name}/script] bad binding {name!r}; ignoring")
            return None
        return _os.path.join(scripts_dir, name)

    def _bind_planner_script(self, source):
        """Adopt a planner-authored script as this bot's in-memory script.

        Returns True iff the script was dry-ticked successfully and is now what
        this bot runs. A False return leaves the bot exactly as it was: any
        previously bound script stays in force, and a bot with none keeps
        running the planner.

        Three orderings are load-bearing, and each is a test:

          - The hand-written check comes FIRST. `bindings.json` decides what is
            hand-written (the spec's rule), so a bot named there is running a
            human's script and the planner must not take it over. Dry-ticking
            first would spend real CPU to reach a decision already made.

          - The dry tick comes BEFORE the assignment. A program that throws on
            tick one must never replace a working bot; binding then testing
            would leave the broken script live between the two.

          - The assignment comes before the latch reset only in the sense that
            both are needed: setting the source without clearing `_script_loaded`
            would leave the cached tick from the OLD source running for ever,
            because the latch is what `_get_script_tick` consults first.
        """
        if not source or not source.strip():
            return False
        if self._goal_generation_is_stale(
                getattr(self, "_active_goal_generation", None)):
            # A stop or reset landed while this plan was in flight. Binding now
            # would put a script live for work the player ended; the log line
            # names the goal so "nothing happened" stays distinguishable from
            # "something was correctly refused".
            print(f"[{self.name}/script] refusing to bind: goal "
                  f"{getattr(self, '_active_goal_id', '')!r} was superseded by "
                  f"a stop or reset")
            return False
        if (self._bound_script_path() or "").strip():
            # A hand-written binding is deployed for this bot. It wins; this is
            # the spec's condition 2 made structural rather than remembered.
            print(f"[{self.name}/script] planner script offered but a "
                  f"hand-written binding is deployed; keeping it")
            return False
        if not self._dry_tick(source):
            print(f"[{self.name}/script] planner script failed its dry tick; "
                  f"not bound")
            return False
        # Atomic against the bot's own tick: these three fields are what
        # _get_script_tick consults to decide what to run, and the bind happens
        # on the orchestrator's thread while the tick loop runs. Interleaved,
        # a tick could see the new source with the old cached ScriptTick. Hold
        # the lock for the whole swap so a tick observes all three or none.
        with self._lock:
            self._planner_script = source
            # Reset the one-shot latch so the next tick rebuilds from this
            # source. This is the single writer the spec requires: nothing else
            # may clear it, or the cached tick and the source drift apart.
            self._script_tick = None
            self._script_loaded = False
        # NOT the "bound" line. `_get_script_tick` prints exactly one of those,
        # on the build that succeeds, and it is the line that dates when the
        # script became live (M3-1c). Printing "bound" here too would put two
        # bind lines in the log for one bind and make the digest un-datable.
        print(f"[{self.name}/script] adopting planner script; rebuilt next tick")
        # Log the source once, here, because this is the only moment the agent
        # knows what it is about to run. Trial 4.1 could not be diagnosed --
        # a script reported "no shears" while the bot held shears -- because
        # nothing recorded which field the script had read. Only planner
        # scripts reach this method; a hand-written binding returns above, so
        # a human's file is never echoed here.
        print(f"[{self.name}/script] planner script source "
              f"sha256={_script_digest(source)} "
              f"bytes={len(source.encode('utf-8', 'replace'))}\n"
              f"{_script_excerpt(source)}")
        return True

    def _halt_script_for_stop(self) -> bool:
        """Stop a hand-written script dispatching until the bot next has a goal.

        The counterpart to `_unbind_planner_script` on the stop path. A
        hand-written script cannot be unbound -- `bindings.json` is the
        player's deployment -- but a player's "stop" must still stop it, so it
        is halted instead: dispatch stops now, the binding survives, and the
        next goal the bot accepts clears the halt.

        Deliberately NOT `_script_hold`. A hold is a pause owned by a goal and
        releases when THAT goal ends; a stop ends the work, so a hold here
        would wait for a release that never comes and the script would stay
        halted forever. The halt is its own flag, cleared where a goal begins
        (`_begin_script_hold`'s callers already mark a new goal), and it is
        logged so the two states cannot be confused in a log read.

        Returns True if a halt was actually set, False if no script is bound.
        """
        if not ((self._bound_script_path() or "").strip()
                or (getattr(self, "_planner_script", None) or "").strip()):
            return False
        with self._lock:
            self._script_halted_for_stop = True
        print(f"[{self.name}/nav] stop halted the bound script until the next "
              f"goal; the binding is kept")
        return True

    def _unbind_planner_script(self):
        """Drop a PLANNER-AUTHORED script so the planner is consulted again.

        Task 2a.14 option 1. The mirror of `_bind_planner_script`'s swap: the
        same three fields under the same lock, so a tick observes either the
        bound script or none, never a half-cleared pair.

        Returns True only if an in-memory planner script was actually dropped.
        A hand-written script comes from `bindings.json`, is NOT carried in
        `_planner_script`, and must survive -- unbinding a human's deployment
        because one tick refused everything would undo a deliberate choice the
        planner is not allowed to overwrite (task 2.7).
        """
        with self._lock:
            if not (getattr(self, "_planner_script", None) or "").strip():
                return False
            self._planner_script = None
            # Rebuild from the (now absent) in-memory source next tick, so the
            # cached ScriptTick cannot outlive the script it was built from.
            self._script_tick = None
            self._script_loaded = False
        return True

    def _has_active_goal(self) -> bool:
        """True if a goal is in flight, so a yield has something to hand back.

        ONE definition, used by both the idle guard's log line and the yield
        itself: the two disagreeing is how a bot with no goal gets told its
        goal was unfinished.
        """
        hold = self._script_hold or {}
        goal_id = (getattr(self, "_active_goal_id", "")
                   or hold.get("goal_id", ""))
        goal_text = (getattr(self, "_active_goal_text", "")
                     or hold.get("goal_text", "")
                     or self._plan_instruction)
        return bool(goal_id or (goal_text or "").strip())

    def _directive_in_progress(self, st) -> bool:
        """True if the bot is running a directive that is REAL WORK right now.

        A tick that dispatches nothing while a 30-block GOTO is walking is the
        NORMAL shape for a script polling for completion, not idleness: counting
        it would yield the goal mid-walk. `st.last_task` is the envelope's task
        -- the mod's GET /directive body (snapshot.py) -- whose
        `directive.status` is DirectiveStatus.ACTIVE while the behaviour runs
        and a terminal value once it stops (Directive.java:22/:50-57). Only
        ACTIVE is in progress: a COMPLETED directive is a result to read, not
        work in flight.

        An ACTIVE `IDLE` is NOT work in flight. IDLE means the bot is doing
        nothing and waiting, which is precisely the state a script's own
        `{done: false}` describes. It has no completion condition of its own to
        wait for, so it cannot own the pass. Every other type still does.

        (An earlier reading of r9s1 blamed a 9000-tick default bound here. That
        was wrong: the script's `IDLE` never reached this predicate, because the
        dispatch of it blocked first. See `_run_directive`.)
        """
        return self._directive_type_in_progress(st) not in (None, _IDLE_TYPE)

    def _directive_type_in_progress(self, st):
        """The directive type the bot is running, or None when nothing is.

        The ACTIVE bound is per-type (SCRIPT_DIRECTIVE_MAX_BY_TYPE) because a
        COMBAT's legitimate 6000 ticks and a FOLLOW's unbounded run cannot share
        one number. Reads the same body as _directive_in_progress.

        The caller upper-cases this before the table lookup. That is
        unreachable defence for any mod-sent type -- Directive.toMap emits
        type.name(), already upper-case for all 36 members -- but it is not
        dead: a lower-case type from another producer would otherwise miss
        every entry and silently fall through to the 9000 default, turning a
        short bound into a long one without any symptom.
        """
        task = getattr(st, "last_task", None) or {}
        directive = task.get("directive") or {}
        if directive.get("status") != "ACTIVE":
            return None
        return directive.get("type")

    def _yield_script_to_planner(self, why: str) -> None:
        """Unbind the script and put the goal back in front of the planner.

        One implementation for both yields: the all-refused tick (task 2a.14)
        and the spin (spec, "A Repeatedly Completed Identical Action Yields The
        Goal"). Two copies of this sequence would be two rules that agree only
        until one is edited -- the exact defect the look module's ONE
        IMPLEMENTATION comment exists to prevent.

        `why` is the logged cause; it says which bound yielded.

        A bot with NO goal has nothing to yield. Guarded here rather than at
        each caller because there are three, and every one of them has to agree
        (reviewer F-1, 2026-11-22 04:48Z): a script bound from bindings.json
        survives `_unbind_planner_script` by design and `_script_hold` only
        clears when the goal ends, so a hand-written script running with no
        goal is reachable, and an idle yield there unbinds nothing, clears a
        live plan, and resubmits an empty goal -- every SCRIPT_IDLE_MAX ticks,
        forever, while logging that "its goal was unfinished" when it had none.
        """
        # Capture the goal BEFORE clearing the plan. The ACTIVE goal is read
        # first, then `_script_hold`, which the bind released (2a.6) but which
        # can outlive `_active_goal_id`.
        hold = self._script_hold or {}
        hold_goal_id = (getattr(self, "_active_goal_id", "")
                        or hold.get("goal_id", ""))
        goal_text = (getattr(self, "_active_goal_text", "")
                     or hold.get("goal_text", "")
                     or self._plan_instruction)
        if not self._has_active_goal():
            print(f"[{self.name}/script] not yielding ({why}): no active goal")
            self._script_idle_run = 0
            return
        yielded = self._unbind_planner_script()
        self._plan_steps = []
        self._plan_step_idx = 0
        self._plan_instruction = ""
        self._script_repeat_key = None
        self._script_repeat_count = 0
        self._script_idle_run = 0
        print(
            f"[{self.name}/script] yielding goal ({why}); "
            + ("script unbound" if yielded else "no planner script to unbind"))
        resubmitted = self._resubmit_yielded_goal(hold_goal_id, goal_text)
        if not resubmitted:
            print(
                f"[{self.name}/script] no re-plan: "
                + ("no goal text to re-submit" if not goal_text.strip()
                   else f"re-plan bound reached ({SCRIPT_REPLAN_MAX})"))

    def _note_script_repeat(self, ran_keys) -> bool:
        """Count identical completed actions; True when the bound is reached.

        `ran_keys` are this tick's completed actions, in order. The run is
        counted only when the tick's completed set is exactly one repeated
        action: a tick that ran a DIFFERENT action resets the run, so a script
        alternating between useful steps is never a spin. A tick that ran more
        than one distinct action also resets -- the same action among others is
        progress, not a loop.
        """
        if len(ran_keys) != 1:
            self._script_repeat_key = None
            self._script_repeat_count = 0
            return False
        key = ran_keys[0]
        # getattr, not attribute access: tests build BotRunner with __new__ and
        # skip __init__, exactly as the rest of this class already allows for.
        if key != getattr(self, "_script_repeat_key", None):
            self._script_repeat_key = key
            self._script_repeat_count = 1
            return False
        count = getattr(self, "_script_repeat_count", 1) + 1
        self._script_repeat_count = count
        return count >= SCRIPT_REPEAT_MAX

    def _resubmit_yielded_goal(self, goal_id: str, goal_text: str) -> bool:
        """Put a yielded goal back in front of the planner. Task 2a.15.

        Unbinding a script removes it as the driver, but `plan_orchestrator.
        execute_task` runs once per goal on a worker thread and has already
        returned by the time the script yields -- so nothing would otherwise
        consult `call_plan` again and the bot sits idle with the goal dropped.
        Trial 4.1 confirmed that live: after the yield line there was no
        `L3 PLAN` call. This re-submits the goal explicitly, on the same kind
        of thread the inbound dispatch uses (`_run_orchestrator`), so the goal
        is planned again rather than merely abandoned.

        Bounded by SCRIPT_REPLAN_MAX and counted per goal: a goal whose planner
        keeps answering with a script that cannot dispatch must not re-plan
        forever. A new goal_id resets the count, so an old goal's spent budget
        never blocks a fresh instruction.

        Returns True if a re-plan was started.
        """
        if not (goal_text or "").strip():
            return False
        if self._goal_generation_is_stale(
                getattr(self, "_active_goal_generation", None)):
            # The player stopped or reset after this goal yielded. Re-planning
            # it now would bind a script to work the player ended -- the exact
            # 2026-11-22 07:01:40Z failure. Refused here, on the path that
            # creates the re-plan, so a run finishing late cannot create it.
            print(f"[{self.name}/script] no re-plan: goal {goal_id!r} was "
                  f"superseded by a stop or reset")
            return False
        if goal_id != self._replan_goal_id:
            self._replan_goal_id = goal_id
            self._replan_attempts = 0
        if self._replan_attempts >= SCRIPT_REPLAN_MAX:
            return False
        self._replan_attempts += 1
        # The yield already ended the hold on the script side; the re-plan's
        # own run takes a fresh hold, exactly as an inbound goal does, so the
        # original script is not resumed while the planner works.
        try:
            t = threading.Thread(
                target=self._run_orchestrator,
                args=(goal_text, "script-yield"),
                kwargs={"goal_id": goal_id},
                name=f"orch:{self.name}:replan",
                daemon=True,
            )
            t.start()
        except Exception as e:  # noqa: BLE001 — a failed re-plan must not kill the loop
            print(f"[{self.name}/script] re-plan failed to start: {e}")
            return False
        print(
            f"[{self.name}/script] re-planning yielded goal {goal_id!r} "
            f"(attempt {self._replan_attempts}/{SCRIPT_REPLAN_MAX})")
        return True

    def _get_script_tick(self):
        """Build the ScriptTick once, or None if this bot has no usable script.
        The bot-to-script map lives in the scripts ConfigMap (`bindings.json`),
        NOT in the bot's profile. A profile key was tried first and abandoned:
        the profiles directory is an emptyDir reseeded from the image on every
        pod start, so a profile edit survived only until the next restart and
        the plan's rollback story ("restore the saved file") was false. A
        ConfigMap binding survives restarts, and the rollback is deleting the
        entry rather than editing a file on a running pod.

        A bot absent from `bindings` has no script and runs the planner exactly
        as before -- the safe default, and the reason four of the five test
        bots are unaffected when one is bound.
        """
        # Read the latch, the cached tick and the source under one lock. A bind
        # on the orchestrator's thread swaps all three together (_bind_planner_script);
        # reading them one at a time here could pair the NEW source with the OLD
        # cached ScriptTick, or a cleared latch with the stale source.
        with self._lock:
            # A player's "stop" halted this script until the next goal. Gated
            # HERE rather than in _run_script_tick because this is the only
            # place a ScriptTick is materialised: returning None means the tick
            # never reaches the runner at all, which is the behaviour the lead
            # measured as missing (a halted script must not pay a runner call
            # every tick). The binding is untouched, so the next goal resumes
            # the player's deployment rather than erasing it.
            if getattr(self, "_script_halted_for_stop", False):
                return None
            if self._script_loaded:
                return self._script_tick
            self._script_loaded = True
            source = None
            # A planner-authored script is already source text; it has no path
            # and never touched the filesystem. Checked before the binding so
            # the in-memory script is the one built, not a stale file.
            if (getattr(self, "_planner_script", None) or "").strip():
                source = self._planner_script
                path = "(planner, in memory)"
            else:
                path = None
        if path is None:
            path = (self._bound_script_path() or "").strip()
        if source is None and path:
            try:
                with open(path, encoding="utf-8") as f:
                    source = f.read()
            except OSError as e:
                print(f"[{self.name}/script] cannot read {path}: {e}")
        if not source:
            return None
        try:
            import script_tick
            self._script_tick = script_tick.ScriptTick(api, self.name, source)
        except Exception as e:  # noqa: BLE001
            print(f"[{self.name}/script] script mode unavailable: {e}")
            self._script_tick = None
            return None
        # Printed ONCE, on the bind that succeeds, and never on the cache hit
        # above (`:2804`), so the line dates the moment the script became live
        # rather than repeating every tick. Until M3-1c a successful bind was
        # silent, which left "bound", "unbound" and "bound and never called"
        # looking identical in the log. The digest is of the SOURCE BYTES, the
        # same value `_revision_of` derives (script_tick.py:233), so it can be
        # matched to the file's own sha256 prefix without trusting this line.
        digest = _script_digest(source)
        print(f"[{self.name}/script] bound {path} ({digest})")
        # Keep the text itself, next to the line that names its digest, so the
        # trial can be explained after the pod is gone. Logged here rather
        # than left silent: "kept" and "not kept" must be distinguishable in
        # the record, and a keeper that quietly did nothing is the failure
        # mode this whole line exists to make visible.
        kept = _keep_script_source(source)
        if kept.get("kept"):
            print(f"[{self.name}/script] kept source {kept['digest']} "
                  f"({kept['bytes']} bytes) at {kept['path']}")
        else:
            print(f"[{self.name}/script] source NOT kept ({kept['digest']}): "
                  f"{kept['why']}")
        return self._script_tick

    def _loop(self):
        while not self._stop_event.is_set():
            try:
                self._wait_for_idle_or_chat(timeout=10)
                obs, new_msgs = self._observe()

                new_msgs = self._handle_chat_commands(new_msgs)

                # Check for system reset signal
                if any("RESET: All tasks cleared" in m for m in new_msgs):
                    self.reset()
                    new_msgs = [m for m in new_msgs if "RESET:" not in m]
                    continue

                self._run_planner_for_pass(new_msgs)

                # ── M2 script path: runs ONLY if a script answered ──
                # Placed before plan execution and after _maybe_plan, so a new
                # instruction still reaches the planner first. `handled=False`
                # on every failure path, so the L1 directive path below runs
                # untouched -- that is the task 7.2 guarantee, and it is why
                # this returns rather than `continue`s on an empty action list.
                if self._run_script_tick():
                    self._stop_event.wait(TICK_DELAY)
                    continue

                if not self._plan_steps:
                    self._check_task_board()

                if self._awaiting_taskboard and not self._plan_steps:
                    self._stop_event.wait(TICK_DELAY)
                    continue

                # ── L1 directive path: try to classify current step ──
                l1_handled = False
                if self._plan_steps and self._plan_step_idx < len(self._plan_steps):
                    current_step = self._plan_steps[self._plan_step_idx]
                    # Skip L1 if this step already failed L1 (avoid infinite retry)
                    if current_step not in getattr(self, '_l1_failed_steps', set()):
                        directive = self._classify_step(current_step)
                        if directive is None:
                            self._last_failure_context = f"L1 could not parse this step into a known directive type. The step text did not match any recognized pattern (MINE, CRAFT, SMELT, CHANNEL, FOLLOW, BUILD, FARM, COMBAT, SEND_ITEM, CONTAINER_STORE, CONTAINER_WITHDRAW, GOTO, TELEPORT). Rephrase as a valid primitive."
                        if directive is not None:
                            print(f"[{self.name}/L1] Step \"{current_step}\" -> directive {directive['type']}")
                            api.system_chat(self.name, f"L1 step: {current_step[:50]}", "dark_aqua")
                            shared_state.push_event({"bot": self.name, "type": "l1_directive", "directive": directive["type"], "step": current_step[:80]})
                            result = self._run_directive(directive)

                            if result.get("reason") == "interrupted_by_chat":
                                continue

                            if result["success"]:
                                l1_handled = True
                                old_step = self._plan_steps[self._plan_step_idx]
                                self._plan_step_idx += 1
                                # Clear failed steps set on success (new step context)
                                if hasattr(self, '_l1_failed_steps'):
                                    self._l1_failed_steps.discard(old_step)
                                self._l3_retries = 0
                                self._last_failure_context = ""
                                if self._plan_step_idx >= len(self._plan_steps):
                                    print(f"[{self.name}/planner] Plan COMPLETE! All {len(self._plan_steps)} steps done.")
                                    api.system_chat(self.name, f"Plan complete! ({len(self._plan_steps)} steps done)", "green")
                                    if self._current_task_id:
                                        self._complete_task_board_task()
                                    else:
                                        try:
                                            api.xp_give(self.name, levels=2)
                                        except Exception:
                                            pass
                                    self._plan_steps = []
                                    self._plan_step_idx = 0
                                    self._plan_instruction = ""
                                    self._l1_failed_steps = set()
                                    self._all_failed_steps = set()
                                else:
                                    new_step = self._plan_steps[self._plan_step_idx]
                                    print(f"[{self.name}/planner] L1 step done: \"{old_step}\" -> now: \"{new_step}\" ({self._plan_step_idx+1}/{len(self._plan_steps)})")
                                    api.system_chat(self.name, f"Step {self._plan_step_idx}/{len(self._plan_steps)}: {new_step[:50]}", "dark_aqua")
                                    self.conversation_history.clear()
                            else:
                                reason = result.get("reason", "unknown")
                                print(f"[{self.name}/L1] Directive failed: {reason} — falling back to LLM for this step")
                                api.system_chat(self.name, f"L1 failed: {reason[:40]}, using LLM", "yellow")
                                self._last_failure_context = f"L1 directive {directive['type']} failed with reason: {reason}. The bot tried to execute this as a {directive['type']} directive but the game-side behavior failed. Consider an alternative approach or fix the parameters."
                                # Mark step as L1-failed so we don't retry it
                                if not hasattr(self, '_l1_failed_steps'):
                                    self._l1_failed_steps = set()
                                self._l1_failed_steps.add(current_step)

                if l1_handled:
                    continue

                # ── If no plan, don't burn LLM cycles — just wait for work ──
                if not self._plan_steps:
                    self._stop_event.wait(TICK_DELAY)
                    continue

                # ── L3: LLM primitive regeneration (only when L1+L2 both failed) ──
                MAX_L3_RETRIES = 3

                current_step = self._plan_steps[self._plan_step_idx]

                if self._l3_retries >= MAX_L3_RETRIES:
                    # L4 escalation: try OpenAI before giving up
                    if not hasattr(self, '_l4_escalations'):
                        self._l4_escalations = 0
                    MAX_L4_ESCALATIONS = 2
                    l4_resolved = False
                    if openai_brain.is_available() and self._l4_escalations < MAX_L4_ESCALATIONS:
                        self._l4_escalations += 1
                        print(f"[{self.name}/L4] Escalating to OpenAI ({self._l4_escalations}/{MAX_L4_ESCALATIONS}): \"{current_step[:60]}\"")
                        api.system_chat(self.name, f"L4 escalation: {current_step[:40]}", "light_purple")
                        l4_prims = self._l4_regenerate(current_step, obs)
                        if l4_prims:
                            l4_prims = self._validate_primitives(l4_prims)
                        if l4_prims:
                            remaining = self._plan_steps[self._plan_step_idx + 1:]
                            self._plan_steps = (l4_prims + remaining)[:12]
                            self._plan_step_idx = 0
                            self._l3_retries = 0
                            self._last_failure_context = ""
                            api.system_chat(self.name, f"L4: {len(l4_prims)} new steps", "light_purple")
                            l4_resolved = True
                    if not l4_resolved:
                        print(f"[{self.name}] All tiers exhausted, skipping: \"{current_step[:60]}\"")
                        api.system_chat(self.name, f"Giving up on: {current_step[:40]}", "red")
                        self._plan_step_idx += 1
                        self._l3_retries = 0
                        self._l1_failed_steps = set()
                        self._last_failure_context = ""
                        if self._plan_step_idx >= len(self._plan_steps):
                            self._fail_task_board_task(f"All tiers exhausted on: {current_step[:80]}")
                            self._plan_steps = []
                            self._plan_step_idx = 0
                            self._plan_instruction = ""
                            self._all_failed_steps = set()
                    self._stop_event.wait(TICK_DELAY)
                    continue

                self._l3_retries += 1
                print(f"[{self.name}/L3] Attempt {self._l3_retries}/{MAX_L3_RETRIES} for: \"{current_step[:60]}\"")
                api.system_chat(self.name, f"L3 ({self._l3_retries}/{MAX_L3_RETRIES}): {current_step[:40]}", "gold")

                new_primitives = self._l3_regenerate(current_step, obs)

                if new_primitives:
                    # Validate primitives before accepting
                    new_primitives = self._validate_primitives(new_primitives)

                if new_primitives:
                    print(f"[{self.name}/L3] Got {len(new_primitives)} valid primitives")
                    remaining = self._plan_steps[self._plan_step_idx + 1:]
                    self._plan_steps = (new_primitives + remaining)[:12]
                    self._plan_step_idx = 0
                    self._l1_failed_steps = set()
                    self._last_failure_context = ""
                    api.system_chat(self.name, f"L3: {len(new_primitives)} new steps", "gold")
                else:
                    print(f"[{self.name}/L3] No valid primitives, skipping step")
                    api.system_chat(self.name, f"Skipping failed step: {current_step[:40]}", "red")
                    self._plan_step_idx += 1
                    self._l3_retries = 0
                    self._l1_failed_steps = set()
                    self._last_failure_context = ""
                    if self._plan_step_idx >= len(self._plan_steps):
                        self._fail_task_board_task(f"L3 failed on: {current_step[:80]}")
                        self._plan_steps = []
                        self._plan_step_idx = 0
                        self._all_failed_steps = set()
                        self._plan_instruction = ""

                self._stop_event.wait(TICK_DELAY)

            except Exception as e:
                print(f"[{self.name}/error] {e}")
                self._stop_event.wait(TICK_DELAY * 2)

    def _wait_for_idle_or_chat(self, timeout=10):
        """Wait for actions to finish, but interrupt immediately if chat arrives."""
        start = time.time()
        while time.time() - start < timeout:
            if self._stop_event.is_set():
                return
            if self._chat_event.is_set():
                self._chat_event.clear()
                return
            state = api.actions(self.name)
            is_idle = state.get("queued", 0) == 0 and state.get("current", "idle") == "idle"
            if is_idle:
                return
            self._stop_event.wait(BUSY_POLL_DELAY)

    def _observe(self):
        status = api.status(self.name)
        # The tick reads inventory one way, and an unreadable read is a state:
        # a failure is not cached as a value, the next tick reads again.
        inv_ok = True
        inv = {}
        try:
            inv = api.inventory(self.name)
        except Exception as e:
            inv_ok = False
            print(f"[{self.name}/glasses] inventory read failed: {e}")
        ents = api.entities(self.name, OBSERVE_ENTITY_RADIUS)
        blks = api.blocks(self.name, OBSERVE_BLOCK_RADIUS)
        action_state = api.actions(self.name)

        self._cached_inventory = inv.get("inventory", [])

        with self._lock:
            chat_snapshot = list(self.chat_history)
            new_messages = list(self._new_messages[-5:])
            self._new_messages.clear()
            action_results = list(self._last_action_results)
            self._last_action_results = []

        obs = prompts.build_observation(
            status, inv, ents, blks, action_state, chat_snapshot, new_messages, action_results
        )

        # ── Glasses status (G2 phase 1) ─────────────────────────────────
        # The observe tick owns the last-good carried inventory, its flag and
        # its time stamp, the retained observe block list, and when the task
        # last changed. The push carries the whole new triple as one value so
        # the endpoint sees the whole old state or the whole new one.
        from dashboard import glasses as _glasses
        now = time.time()
        instruction = self._plan_instruction or (f"Following {self._following_player}" if self._following_player else "")
        self._glasses_since, self._glasses_prev_instruction = _glasses.since_update(
            self._glasses_since, self._glasses_prev_instruction, instruction, now)
        inv_list, inv_ok_pushed, inv_ts = _glasses.inventory_push(
            self._glasses_inventory, self._glasses_inventory_ts,
            inv_ok, inv.get("inventory", []), now)
        self._glasses_inventory = inv_list
        self._glasses_inventory_ok = inv_ok_pushed
        self._glasses_inventory_ts = inv_ts
        self._glasses_blocks = list(blks.get("blocks", []) or [])

        shared_state.push_bot_snapshot(self.name, {
            "name": self.name,
            "model": self.model,
            "specializations": self.specializations,
            "status": status,
            "inventory": inv.get("inventory", []),
            "glasses_inventory": {
                "inventory": list(self._glasses_inventory or []),
                "inventory_ok": self._glasses_inventory_ok,
                "inventory_ts": self._glasses_inventory_ts,
            },
            "sees_blocks": self._glasses_blocks,
            "since": self._glasses_since,
            "entities": ents.get("entities", []),
            "plan": {
                "instruction": instruction,
                "steps": list(self._plan_steps),
                "step_idx": self._plan_step_idx,
            },
            "awaiting_taskboard": self._awaiting_taskboard,
            "current_task_id": self._current_task_id,
            "l3_retries": self._l3_retries,
            "l4_escalations": self._l4_escalations,
        })

        self._terrain_tick += 1
        if _terrain and self._terrain_tick >= 15:
            self._terrain_tick = 0
            try:
                scan = api.surface_scan(self.name, radius=12)
                blocks = scan.get("blocks", [])
                dim = scan.get("dimension", "minecraft:overworld")
                if blocks:
                    _terrain.store_scan(blocks, dim)
            except Exception:
                pass

            if _container_db:
                try:
                    result = api.nearby_containers(self.name, radius=8)
                    found = result.get("containers", [])
                    dim = result.get("dimension", "minecraft:overworld")
                    for c in found:
                        x, y, z = c["x"], c["y"], c["z"]
                        if not _container_db.exists_at(x, y, z, dim):
                            # One runtime minter: the mod's register mints the id (or
                            # returns the existing id at an occupied position) for a
                            # POST without an id; the DB row is then inserted under it.
                            placed_by = f"discovered:{self.name}"
                            resp = api.raw_post("/containers", {"x": x, "y": y, "z": z, "dimension": dim, "placed_by": placed_by})
                            cid = resp.get("id") if isinstance(resp, dict) else None
                            if not isinstance(cid, int) or isinstance(cid, bool) or cid <= 0:
                                print(f"[{self.name}/containers] discovery of {x},{y},{z} [{dim}] got no positive id from the mod ({resp!r}); retrying next tick")
                                continue
                            # Explicit-id insert. None means the insert failed: no _cache
                            # entry, no log; the id stays minted in the mod, so the next
                            # tick's POST without an id returns the same id and retries.
                            stored = _container_db.register(x, y, z, dim, placed_by, cid)
                            if stored is None:
                                continue
                            print(f"[{self.name}/containers] Discovered {c.get('block', 'chest')} at {x},{y},{z} [{dim}] -> #{stored}")
                            shared_state.push_event({"bot": self.name, "type": "container_found", "block": c.get("block", "chest"), "x": x, "y": y, "z": z, "dimension": dim})
                except Exception:
                    pass

        if _transmute and self._terrain_tick == 7 and self.name == list(_all_runners.keys())[0]:
            try:
                global _transmute_tags
                synced = _transmute.sync_from_mod()
                if synced > 0:
                    _transmute_tags = _build_transmute_tags()
                    print(f"[agent] Transmute registry refreshed: {synced} new items, {len(_transmute_tags)} aliases")
            except Exception:
                pass

        squad = self._squad_context()
        if squad:
            obs = obs + "\n\n" + squad
        return obs, new_messages

    def _execute_actions(self, actions):
        results = []
        for act in actions:
            if not isinstance(act, dict):
                print(f"  [{self.name}] -> skipping malformed action: {act!r}")
                results.append(f"SKIPPED malformed action (expected dict, got {type(act).__name__})")
                continue
            name = act.get("action", "")
            if not name:
                print(f"  [{self.name}] -> skipping empty action name")
                results.append("SKIPPED empty action name")
                continue
            params = act.get("params") or {}
            if not isinstance(params, dict):
                print(f"  [{self.name}] -> skipping action {name}: params is not a dict")
                results.append(f"SKIPPED {name}: params must be a dict")
                continue

            if name in ("open_container", "take", "deposit"):
                session_results = self._run_container_session(params)
                results.extend(session_results)
                continue

            if name == "craft_session":
                session_results = self._run_craft_session(params)
                results.extend(session_results)
                continue

            try:
                resp = self._execute_one(name, params)
                error = None
                if isinstance(resp, dict):
                    error = resp.get("error")
                if error:
                    results.append(f"FAILED {name}({params}): {error}")
                    print(f"  [{self.name}] -> {name}: FAILED {error}")
                    self._learn_from_error(name, params, error)
                else:
                    # For query actions, include response data so the bot can see it
                    if name in ("xp_status", "find_blocks", "find_entities", "shop_list", "list_waypoints") and isinstance(resp, dict):
                        import json
                        data_str = json.dumps(resp, default=str)
                        if len(data_str) > 500:
                            data_str = data_str[:500] + "..."
                        results.append(f"OK {name}: {data_str}")
                    else:
                        results.append(f"OK {name}")
                    print(f"  [{self.name}] -> {name}: ok")
            except Exception as e:
                error_msg = str(e)
                results.append(f"ERROR {name}({params}): {error_msg}")
                print(f"  [{self.name}] -> {name}: ERROR {error_msg}")
                self._learn_from_error(name, params, error_msg)

        with self._lock:
            self._last_action_results = results

    def _find_nonempty_container(self):
        container_types = ["chest", "barrel", "trapped_chest", "shulker_box"]
        for ctype in container_types:
            found = api.find_blocks(self.name, ctype, 16, 5)
            for blk in found.get("blocks", []):
                pos = blk["position"]
                bx, by, bz = int(pos["x"]), int(pos["y"]), int(pos["z"])
                contents = api.container(self.name, bx, by, bz)
                if contents.get("items"):
                    return bx, by, bz, len(contents["items"])
        return None

    def _run_container_session(self, params):
        x, y, z = params.get("x", 0), params.get("y", 0), params.get("z", 0)

        needs_search = (x == 0 and y == 0 and z == 0)
        if not needs_search:
            contents = api.container(self.name, x, y, z)
            if not contents.get("items"):
                print(f"  [{self.name}] Container at ({x}, {y}, {z}) is empty, searching for non-empty one")
                needs_search = True

        if needs_search:
            best = self._find_nonempty_container()
            if best:
                x, y, z = best[0], best[1], best[2]
                print(f"  [{self.name}] Auto-detected non-empty container at ({x}, {y}, {z}) with {best[3]} items")
            else:
                print(f"  [{self.name}] No non-empty container found nearby")
                return ["FAILED open_container: no non-empty container found nearby"]
        with self._lock:
            recent_chat = [m for m in self.chat_history if not m.startswith(f"{self.name}:")]
            instruction = recent_chat[-1] if recent_chat else ""
        print(f"  [{self.name}] Entering container session at ({x}, {y}, {z})")
        session = sessions.ContainerSession(self.name, self.model, x, y, z, instruction=instruction)
        try:
            results = session.run()
        except Exception as e:
            results = [f"ERROR container session: {e}"]
            print(f"  [{self.name}] Container session error: {e}")
        print(f"  [{self.name}] Container session ended: {len(results)} result(s)")
        return results

    def _run_craft_session(self, params):
        goal = params.get("goal", "")
        print(f"  [{self.name}] Entering craft session: {goal}")
        session = sessions.CraftSession(self.name, self.model, goal)
        try:
            results = session.run()
        except Exception as e:
            results = [f"ERROR craft session: {e}"]
            print(f"  [{self.name}] Craft session error: {e}")
        print(f"  [{self.name}] Craft session ended: {len(results)} result(s)")
        return results

    def _goto_player(self, p):
        target = p.get("target", "")
        if not target:
            return {"error": "goto_player requires a target param (player name)"}
        ents = api.entities(self.name, 64.0)
        for ent in ents.get("entities", []):
            if ent.get("name", "").lower() == target.lower():
                pos = ent.get("position", {})
                x, y, z = pos.get("x", 0), pos.get("y", 0), pos.get("z", 0)
                print(f"  [{self.name}] goto_player: found {target} at ({x}, {y}, {z})")
                return api.goto(self.name, x, y, z, p.get("distance", 2.0), p.get("sprint", True))
        return api.follow(self.name, target, p.get("distance", 3.0), 64.0)

    def _learn_from_error(self, action, params, error):
        """Store action errors in semantic memory so the bot doesn't repeat mistakes."""
        if not self.semantic_mem:
            return
        try:
            lesson = f"Action '{action}' with params {params} failed: {error}"
            self.semantic_mem.store(lesson, category="knowledge",
                                   metadata={"type": "error", "action": action})
            print(f"  [{self.name}/sem] learned from error")
        except Exception:
            pass

    def _execute_one(self, name, p):
        bot = self.name
        match name:
            case "goto" if "target" in p:
                return self._goto_player(p)
            case "goto":
                return api.goto(bot, p["x"], p["y"], p["z"], p.get("distance", 2.0), p.get("sprint", True))
            case "goto_player":
                return self._goto_player(p)
            case "fly_to":
                return api.fly_to(bot, p["x"], p["y"], p["z"], p.get("distance", 2.0), p.get("speed", 0.5))
            case "look":
                return api.look(bot, p["x"], p["y"], p["z"])
            case "teleport":
                return api.teleport(bot, p["x"], p["y"], p["z"], p.get("dimension"))
            case "follow":
                return api.follow(bot, p["target"], p.get("distance", 3.0), p.get("radius", 32.0))
            case "attack":
                return api.attack(bot, p["target"], p.get("radius", 16.0))
            case "combat_mode":
                return api.combat_mode(bot, p.get("radius", 24.0), p.get("hostile_only", True), p.get("target"))
            case "mine":
                return api.mine(bot, p["x"], p["y"], p["z"])
            case "place":
                return api.place(bot, p["x"], p["y"], p["z"])
            case "craft":
                return api.craft(bot, p["item"], p.get("count", 1))
            case "equip":
                return api.equip(bot, p["slot"])
            case "use":
                return api.use_item(bot)
            case "drop":
                return api.drop(bot, p["slot"], p.get("count", 64))
            case "collect":
                return api.collect(bot, p.get("radius", 16.0))
            case "swap":
                return api.swap(bot, p["from"], p["to"])
            case "find_blocks":
                return api.find_blocks(bot, p["block"], p.get("radius", 32), p.get("max", 10))
            case "find_entities":
                return api.find_entities(bot, p["target"], p.get("radius", 32.0))
            case "wide_search":
                target = p.get("target", "")
                if not target:
                    return {"error": "wide_search requires a target"}
                pos = api.status(bot).get("position", {})
                sx = p.get("x", pos.get("x", 0))
                sy = p.get("y", pos.get("y", 64))
                sz = p.get("z", pos.get("z", 0))
                # radius is the STARTING radius (not a cap): the search covers
                # it first, then escalates up the ladder to the 512 ceiling.
                # Omitting it starts at 512, which is a single 512 shell.
                extra = {
                    "search_type": p.get("search_type", "block"),
                    "bot_index": str(p.get("bot_index", 0)),
                    "bot_count": str(p.get("bot_count", 1)),
                    "radius": str(p.get("radius", 512)),
                }
                return api.set_directive(bot, "WIDE_SEARCH", target=target, x=sx, y=sy, z=sz, extra=extra)
            case "locate":
                target = p.get("target", "")
                if not target:
                    return {"error": "locate requires a target structure"}
                return api.locate(bot, target, p.get("chunk_radius", 100))
            case "server_structures":
                return api.server_structures(p.get("namespace"), p.get("query"))
            case "tempad_share":
                if not p.get("player"):
                    return {"error": "tempad_share requires a player"}
                return api.tempad_share(bot, p["player"], p.get("name", "Waypoint"),
                                        p.get("x"), p.get("y"), p.get("z"),
                                        p.get("dimension"), p.get("color"))
            case "tempad_locations":
                return api.tempad_locations(p.get("player", ""))
            case "tempad_remove":
                if not p.get("player") or not p.get("id"):
                    return {"error": "tempad_remove requires player and id"}
                return api.tempad_remove(bot, p["player"], p["id"])
            case "container":
                return api.container(bot, p["x"], p["y"], p["z"])
            case "container_insert":
                return api.container_insert(bot, p["x"], p["y"], p["z"], p["slot"], p.get("count", 64))
            case "container_extract":
                return api.container_extract(bot, p["x"], p["y"], p["z"], slot=p.get("slot"), item=p.get("item"), count=p.get("count", 64))
            case "list_recipes":
                return api.list_recipes(bot, p.get("filter", ""), p.get("craftable_only", False))
            case "craft_chain":
                return api.craft_chain(bot, p["item"], p.get("count", 1))
            case "chat":
                msg = p["message"]
                with self._lock:
                    self.chat_history.append(f"{bot}: {msg}")
                    if len(self.chat_history) > MAX_CHAT_HISTORY:
                        self.chat_history.pop(0)
                return api.chat(bot, msg)
            case "stop":
                return api.stop(bot)
            case "bot_message":
                to_bot = p.get("target", "")
                msg = p.get("message", "")
                if not to_bot or not msg:
                    return {"error": "bot_message requires target and message"}
                ok = BotRunner.send_bot_message(self.name, to_bot, msg)
                return {"status": "sent"} if ok else {"error": f"Bot '{to_bot}' not found"}
            case "delegate":
                desc = p.get("task", "")
                spec = p.get("specialization", "any")
                target_bot = p.get("target")
                if not desc:
                    return {"error": "delegate requires a task description"}
                if not _task_board:
                    return {"error": "Task board not available"}
                # Prevent re-delegation loops: if bot is working on a task board task, don't delegate
                if self._current_task_id:
                    return {"error": "You are working on a delegated task — complete it yourself, do not re-delegate"}
                steps = None
                if target_bot and target_bot in _all_runners:
                    spec = None
                task_id = _task_board.post(
                    description=desc,
                    created_by=self.name,
                    specialization=spec if not target_bot else None,
                    priority=1,
                )
                if target_bot and target_bot in _all_runners:
                    BotRunner.send_bot_message(
                        self.name, target_bot,
                        f"I've posted task #{task_id} for you: {desc}"
                    )
                print(f"[{self.name}/delegate] Posted task #{task_id}: {desc[:60]} (spec={spec}, target={target_bot})")
                return {"status": "delegated", "task_id": task_id}
            case "anvil":
                return api.anvil(bot, p["input_slot"], p.get("material_slot", -1), p.get("name"))
            case "smithing":
                return api.smithing(bot, p["template_slot"], p["base_slot"], p["addition_slot"])
            case "brew":
                return api.brew(bot, p["ingredient_slot"], p["bottle_slots"], p.get("fuel_slot", -1))
            case "enchant":
                return api.enchant(bot, p["item_slot"], p["lapis_slot"], p.get("option", 2))
            case "xp_status":
                return api.xp_status(bot)
            case "meditate":
                return api.meditate(bot, p.get("levels", 10))
            case "conjure":
                return api.conjure(bot, p["item"], p.get("count", 1))
            case "repair":
                return api.repair(bot, p["slot"])
            case "smelt":
                return api.smelt(bot, p["input_slot"], p["fuel_slot"], p.get("count", 1))
            case "trade":
                return api.trade(bot, p.get("trade_index", -1), p.get("times", 1))
            case "shop_list":
                return api.shop_list(bot)
            case "shop_buy":
                return api.shop_buy(bot, p["item"], p.get("count", 1))
            case "send_item":
                return api.send_item(bot, p["slot"], p["target"], p.get("count", 64))
            case "set_waypoint":
                wp_name = p["name"]
                # Get bot's current position from status
                st = api.status(bot)
                pos = st.get("position", {})
                dim = st.get("dimension")
                waypoints.set_waypoint(wp_name, pos.get("x", 0), pos.get("y", 0), pos.get("z", 0), dim, bot)
                return {"status": "waypoint_set", "name": wp_name}
            case "delete_waypoint":
                ok = waypoints.delete_waypoint(p["name"])
                return {"status": "deleted" if ok else "not_found"}
            case "list_waypoints":
                return {"waypoints": waypoints.list_waypoints()}
            case "goto_waypoint":
                wp = waypoints.get_waypoint(p["name"])
                if not wp:
                    return {"error": f"Waypoint '{p['name']}' not found. Use list_waypoints to see available waypoints."}
                if wp.get("dimension"):
                    api.teleport(bot, wp["x"], wp["y"], wp["z"], wp["dimension"])
                else:
                    api.goto(bot, wp["x"], wp["y"], wp["z"], p.get("distance", 2.0), p.get("sprint", True))
                return {"status": "navigating", "waypoint": wp["name"], "target": {"x": wp["x"], "y": wp["y"], "z": wp["z"]}}
            case _:
                return {"error": f"Unknown action: {name}"}


def _parse_memory_category(text):
    """Extract category from '[category] content' format."""
    text = text.strip()
    if text.startswith("["):
        end = text.find("]")
        if end > 0:
            cat = text[1:end].lower().strip()
            if cat in ("location", "instruction", "knowledge", "event"):
                return cat
    return "knowledge"


def _strip_category_prefix(text):
    """Remove '[category] ' prefix if present."""
    text = text.strip()
    if text.startswith("["):
        end = text.find("]")
        if end > 0:
            return text[end + 1:].strip()
    return text


def load_profiles():
    """Load all profile JSON files from the profiles directory.

    `PROFILES_DIR` overrides the directory; unset means the image's own
    `profiles/`, i.e. today's behaviour exactly. This exists because the
    Deployment mounts the `agent-data` PVC at `/opt/aibot-agent/data`, which is
    NOT where this function reads: a profile edited on the PVC was invisible to
    the loader, so a run that "enabled" script mode from there would have proved
    nothing. Prod sets nothing and is unaffected.
    """
    profiles_dir = os.getenv("PROFILES_DIR") or os.path.join(
        os.path.dirname(__file__), "profiles")
    profiles = []
    for fname in sorted(os.listdir(profiles_dir)):
        if fname.endswith(".json"):
            with open(os.path.join(profiles_dir, fname)) as f:
                profiles.append(json.load(f))
    return profiles


def _build_transmute_tags():
    """Build a reverse index: normalized alias -> registry_id.
    Sources: mod display names (ground truth) + generated aliases from registry IDs."""
    tags = {}
    if not _transmute:
        return tags
    all_items = _transmute.get_all()

    # Source 1: display names from the mod API
    try:
        resp = api.transmute_names()
        names = resp.get("names", {})
        for reg_id, display_name in names.items():
            dn = display_name.lower().strip()
            tags[dn] = reg_id
            tags[dn.replace(" ", "_")] = reg_id
            tags[dn.rstrip("s")] = reg_id
            tags[dn.replace(" ", "_").rstrip("s")] = reg_id
    except Exception as e:
        print(f"[agent] Could not fetch display names from mod: {e}")

    # Source 2: auto-generated aliases from registry IDs
    for reg_id in all_items:
        bare = reg_id.split(":", 1)[-1] if ":" in reg_id else reg_id
        human = bare.replace("_", " ")
        for alias in (bare, human, bare.rstrip("s"), human.rstrip("s")):
            a = alias.lower()
            if a not in tags:
                tags[a] = reg_id
    return tags



def _run_direct_order(runner, oid, kind, params, player=""):
    import json as _json
    bot = runner.name
    def report(status, detail=""):
        try:
            api.raw_post("/telemetry/orders", {
                "id": oid, "bot": bot, "kind": kind,
                "status": status, "detail": detail[:200]})
        except Exception:
            pass
    try:
        p = _json.loads(params) if isinstance(params, str) else (params or {})
    except Exception:
        p = {}
    if not isinstance(p, dict):
        p = {}
    extra = {k: v for k, v in p.items()
             if k not in ("target", "count", "radius", "x", "y", "z")}
    if kind == "PROVISION_TERMINAL":
        try:
            r = api.raw_post(f"/bot/{bot}/provision_terminal",
                             {"network": str(p.get("network") or "")})
            if r.get("ok"):
                report("COMPLETED", f"terminal online on {r.get('network', 'network')}")
            else:
                report("FAILED", str(r.get("error", r))[:150])
        except Exception as e:
            report("FAILED", f"provision error: {str(e)[:120]}")
        return
    if kind in ("SPAWN_GOLEM", "DISMISS_GOLEM"):
        try:
            r = api.raw_post("/hive/units", {
                "action": "dismiss_golem" if kind == "DISMISS_GOLEM" else "forge_golem",
                "count": int(p.get("count") or 1),
                "blueprint": str(p.get("design") or ""),
                "player": player or "",
            })
            made = r.get("units", [])
            if r.get("ok") and made:
                report("COMPLETED", f"{len(made)} officer(s) "
                       + ("dismissed" if kind == "DISMISS_GOLEM" else "forged"))
            else:
                report("FAILED", str(r.get("refusal") or r.get("error") or r)[:150])
        except Exception as e:
            report("FAILED", f"hive error: {str(e)[:120]}")
        return
    if kind in ("SPAWN_DRONES", "DESPAWN_DRONES"):
        # Hive gestation is an action on the PLAYER's board and reservoir,
        # not a bot behavior — the hive route does the work; the addressed
        # bot is irrelevant (any fleet member can relay the order).
        try:
            r = api.raw_post("/hive/units", {
                "action": "despawn" if kind == "DESPAWN_DRONES" else "spawn",
                "count": int(p.get("count") or 1),
                "blueprint": str(p.get("blueprint") or ""),
                "player": player or "",
            })
            units = r.get("units", [])
            if r.get("ok") and units:
                verb = "dissolved" if kind == "DESPAWN_DRONES" else "gestated"
                report("COMPLETED", f"{verb}: {', '.join(units)}"
                       + (f" — then refused: {r['refusal']}" if r.get("refusal") else ""))
            elif r.get("ok"):
                report("COMPLETED", "nothing to do")
            else:
                report("FAILED", str(r.get("refusal") or r.get("error") or r)[:150])
        except Exception as e:
            report("FAILED", f"hive error: {str(e)[:120]}")
        return
    if kind in ("ANCHOR_ON", "ANCHOR_OFF"):
        try:
            r = api.raw_post(f"/bot/{bot}/{kind.lower()}", {})
            if r.get("ok"):
                report("COMPLETED", "anchored — costs "
                       + str(r.get("xp_per_hour", "?")) + " XP levels/hour"
                       if kind == "ANCHOR_ON" else "anchor released")
            else:
                report("FAILED", str(r.get("error", r))[:150])
        except Exception as e:
            report("FAILED", f"anchor error: {str(e)[:120]}")
        return
    if kind == "SHARE_LOCATION":
        # Not an L1 directive at all: one API call writes the bot's CURRENT
        # position into the orderer's TemPad (player feedback: "no directive
        # to just drop a teleport from where the bot stands").
        try:
            st = api.status(bot)
            pos = st.get("position", {})
            dim = st.get("dimension", "minecraft:overworld")
            r = api.tempad_share(bot, player or "SigmaStrain1",
                                 name=str(p.get("name") or f"{bot} location"),
                                 dimension=dim)
            if r.get("ok", True) and not r.get("error"):
                report("COMPLETED", f"waypoint at {pos.get('x', '?'):.0f},"
                       f"{pos.get('y', '?'):.0f},{pos.get('z', '?'):.0f} ({dim})")
            else:
                report("FAILED", str(r.get("error", r))[:150])
        except Exception as e:
            report("FAILED", f"tempad error: {str(e)[:120]}")
        return
    report("RUNNING", f"{kind} dispatched")
    try:
        resp = api.set_directive(
            bot, kind,
            target=p.get("target"), count=p.get("count"), radius=p.get("radius"),
            x=p.get("x"), y=p.get("y"), z=p.get("z"),
            extra=extra or None)
        directive_id = (resp.get("directive") or {}).get("id")
        if resp.get("status") != "accepted":
            report("FAILED", f"mod rejected: {str(resp)[:120]}")
            return
        result = runner._poll_directive(dtype=kind, directive_id=directive_id)
        if result.get("success"):
            report("COMPLETED", str(result.get("result", ""))[:150] or "done")
        else:
            report("FAILED", str(result.get("reason", "unknown"))[:150])
    except Exception as e:
        report("FAILED", f"dispatch error: {str(e)[:120]}")



def _standing_worker():
    """The hive's homeostasis: evaluate standing-order conditions against
    the observable world and fire the configured action through the SAME
    order lane as everything else. The mod owns the definitions; this loop
    owns the judgment. Backoff on repeated failures lands ONE inbox item,
    not a nag storm."""
    import json as _json
    fail_streak = {}
    cooldown_until = {}
    last_fired = {}   # sid -> kind fired last round (to attribute a FAILED directive)
    # No-progress watchdog: a standing order can fire SUCCESSFULLY forever yet
    # never converge (e.g. MEDITATE raises xp_level, but xp is spent just as
    # fast, so the reading never crosses the threshold). fail_streak never arms
    # because nothing FAILS. Track the reading at first breach + a fire count so
    # we can spot "spinning with no net progress" and escalate/park it.
    first_seen_reading = {}
    first_seen_time = {}
    fire_count = {}
    STALE_FIRES = 3       # min successful fires before we judge
    STALE_SECS = 900      # ...and at least 15 min elapsed
    STALE_CLOSED = 0.10   # ...having closed <10% of the initial distance to threshold
    COOLDOWN_S = 120
    while True:
        time.sleep(30)
        try:
            rows = api.raw_get("/telemetry/standing").get("standing", [])
        except Exception:
            continue
        now = time.time()
        for st in rows:
            sid = str(st.get("id"))
            bot = str(st.get("bot"))
            if not st.get("enabled") or bot not in _all_runners:
                continue
            item = str(st.get("item", ""))
            try:
                # observe
                wt = st.get("watchType")
                if wt == "me_count":
                    reading = int(api.raw_post(f"/bot/{bot}/me_search",
                                               {"query": item}).get("results", {}).get(item, 0))
                elif wt == "vault_count":
                    reading = 0
                    for r in api.effective_inventory(bot).get("inventory", []):
                        if r.get("item") == item:
                            reading = int(r.get("carried", 0)) + int(r.get("vault", 0))
                            break
                elif wt == "xp_level":
                    reading = int(api.status(bot).get("xp_level", 0))
                else:
                    continue
                threshold = int(st.get("threshold", 0))
                breached = reading < threshold if st.get("comparator", "gte") == "gte" \
                    else reading > threshold
                api.raw_post("/telemetry/standing", {"id": sid, "reading": reading})
                if not breached:
                    fail_streak.pop(sid, None)
                    first_seen_reading.pop(sid, None)
                    first_seen_time.pop(sid, None)
                    fire_count.pop(sid, None)
                    continue
                # breached: open (or continue) the no-progress observation window
                if sid not in first_seen_time:
                    first_seen_reading[sid] = reading
                    first_seen_time[sid] = now
                    fire_count[sid] = 0
                if now < cooldown_until.get(sid, 0):
                    continue
                # only fire on an idle bot — standing orders yield to live work
                full = api.get_directive(bot) or {}
                d = full.get("directive", {})
                if str(d.get("status", "")).upper() == "ACTIVE":
                    continue
                # CRAFT_REQUEST discipline: one job per bot stands
                kind = str(st.get("actionKind", ""))
                # A fired directive that FAILED counts toward the backoff streak.
                # Previously only a refused SUBMISSION did, so a directive that
                # can never succeed (e.g. CRAFT_REQUEST on a bot with no linked
                # terminal) re-fired every COOLDOWN_S forever — a 2-minute nag.
                if (last_fired.get(sid) == kind and str(d.get("type", "")) == kind
                        and str(d.get("status", "")).upper() == "FAILED"):
                    reason = (d.get("failure_reason") or d.get("reason")
                              or (full.get("progress") or {}).get("failure_reason") or "failed")
                    streak = fail_streak.get(sid, 0) + 1
                    fail_streak[sid] = streak
                    cooldown_until[sid] = now + COOLDOWN_S * (2 ** min(streak, 4))
                    last_fired.pop(sid, None)
                    api.raw_post("/telemetry/standing", {
                        "id": sid, "reading": reading, "fired_at": int(now * 1000),
                        "result": f"last fire FAILED ({str(reason)[:60]}); backing off x{2 ** min(streak, 4)}"})
                    print(f"[{bot}/standing] {sid}: fired {kind} FAILED ({reason}) -> backoff streak {streak}")
                    continue
                r = api.raw_post("/telemetry/orders", {
                    "bot": bot, "kind": kind, "player": f"standing:{sid}",
                    "params": _json.loads(st.get("actionParams") or "{}")})
                fired_ok = bool(r.get("ok"))
                if fired_ok:
                    last_fired[sid] = kind
                    fire_count[sid] = fire_count.get(sid, 0) + 1
                    _cmp = st.get("comparator", "gte")
                    _dist = (lambda rv: (threshold - rv) if _cmp == "gte" else (rv - threshold))
                    d0 = _dist(first_seen_reading.get(sid, reading))
                    d1 = _dist(reading)
                    closed = ((d0 - d1) / d0) if d0 > 0 else 1.0
                    elapsed = now - first_seen_time.get(sid, now)
                    if fire_count[sid] >= STALE_FIRES and elapsed >= STALE_SECS and closed < STALE_CLOSED:
                        mins = int(elapsed / 60)
                        print(f"[{bot}/standing] {sid}: STALE — fired {fire_count[sid]}x over {mins}m, "
                              f"reading stuck ~{reading}/{threshold} (closed {closed:.0%}); parking + escalating")
                        try:
                            api.raw_post("/telemetry/event", {
                                "bot": bot, "type": "standing_stale",
                                "text": f"standing {sid} ({item} {'>=' if _cmp == 'gte' else '<'} {threshold}) "
                                        f"spun {fire_count[sid]}x/{mins}m with no net progress"})
                        except Exception:
                            pass
                        import escalation as _esc
                        threading.Thread(
                            target=_esc.ask,
                            args=(bot, "standing_stale",
                                  f"Standing order {sid} ({item}) fired {fire_count[sid]} times over {mins} min "
                                  f"with no net progress — reading stuck at {reading} vs threshold {threshold}. "
                                  f"It may never converge (e.g. the resource is consumed as fast as it is produced).",
                                  ["disable it", "keep trying"]),
                            daemon=True).start()
                        # park for an hour so it stops nagging; re-arm the window fresh
                        cooldown_until[sid] = now + 3600
                        first_seen_reading[sid] = reading
                        first_seen_time[sid] = now
                        fire_count[sid] = 0
                        api.raw_post("/telemetry/standing", {
                            "id": sid, "reading": reading, "fired_at": int(now * 1000),
                            "result": f"parked: no progress after {STALE_FIRES}+ fires / {mins}m (reading {reading}/{threshold})"})
                        continue
                streak = fail_streak.get(sid, 0) if fired_ok else fail_streak.get(sid, 0) + 1
                fail_streak[sid] = 0 if fired_ok else streak
                backoff = COOLDOWN_S * (2 ** min(streak, 4))
                cooldown_until[sid] = now + backoff
                api.raw_post("/telemetry/standing", {
                    "id": sid, "reading": reading,
                    "fired_at": int(now * 1000),
                    "result": f"fired {kind} (at {reading}/{threshold})" if fired_ok
                              else f"fire refused: {str(r)[:80]}"})
                print(f"[{bot}/standing] {sid}: {reading}/{threshold} -> {kind}"
                      f" ({'ok' if fired_ok else 'refused'})")
                if streak == 3:
                    import escalation
                    threading.Thread(
                        target=escalation.ask,
                        args=(bot, "standing_failing",
                              f"Standing order {sid} ({item} >= {threshold}) has "
                              f"failed {streak} times: {str(r)[:100]}",
                              ["keep trying", "disable it"]),
                        daemon=True).start()
            except Exception as e:
                print(f"[{bot}/standing] {sid} evaluate error: {e}")


DRONE_RE = __import__("re").compile(r"(Drone|Officer)\d+")


def _drone_adoption_worker():
    """Hive units — drones AND officers — are spawned MOD-SIDE, so the agent
    discovers them after the fact: poll the roster, wrap unknown Drone<N> /
    Officer<N> bots in a full BotRunner (chat, orders, L3 — every hive unit
    is an AI-controlled fleet member by design ruling), and reap runners
    whose unit is gone. Officers persist server-side (re-raised on login), so
    they keep semantic memory like the five originals; drones stay ephemeral
    (no semantic memory, no profile file)."""
    base_model = next(iter(_all_runners.values())).model if _all_runners else "qwen3-coder:30b"
    while True:
        time.sleep(20)
        try:
            names = {b.get("name")
                     for b in (api.list_bots() or {}).get("bots", [])}
            # Squad bindings live mod-side (cycleSquad UI / army auto-assign);
            # the agent mirrors them so an officer knows its drones and a drone
            # knows its officer. Fail-open: no hive-mod → no squads.
            squads = {}
            try:
                squads = (api.hive_units() or {}).get("squads", {}) or {}
            except Exception:
                pass
            for n in sorted(names):
                if n and DRONE_RE.fullmatch(n) and n not in _all_runners:
                    officer = n.startswith("Officer")
                    runner = BotRunner({
                        "name": n, "model": base_model,
                        "specializations": ["officer" if officer else "drone"],
                        "ephemeral": not officer,   # officers persist; drones don't
                        "squad": "" if officer else str(squads.get(n, "")),
                        "squad_members": [] if not officer else [
                            d for d, o in squads.items()
                            if o == n and d in names],
                        "persona": ("a hive officer — composed, tactical, speaks for its squad"
                                    if officer
                                    else "a silent, efficient hive drone — terse and obedient"),
                    })
                    _all_runners[n] = runner
                    runner.start()
                    print(f"[agent] adopted hive unit {n}")
            # Re-bind live runners each poll so cycleSquad / auto-assign take
            # effect without a restart (squad membership is cheap, mutable state).
            for n, runner in _all_runners.items():
                if not DRONE_RE.fullmatch(n):
                    continue
                if n.startswith("Officer"):
                    members = [d for d, o in squads.items() if o == n and d in names]
                    if runner.squad_members != members:
                        runner.squad_members = members
                        print(f"[agent] squad {n} -> {members}")
                else:
                    officer = str(squads.get(n, ""))
                    if runner.squad != officer:
                        runner.squad = officer
                        print(f"[agent] squad {n} under {officer or 'none'}")
            for n in list(_all_runners):
                if DRONE_RE.fullmatch(n) and n not in names:
                    runner = _all_runners.pop(n)
                    try:
                        runner.stop()
                    except Exception:
                        pass
                    print(f"[agent] released dissolved unit {n}")
            # Named fleet bots are agent-spawned; a server restart despawns
            # them and nothing re-raises them (hive-mod only re-raises
            # drones/officers). Re-spawn any profile bot whose entity is gone
            # so the fleet survives a server restart without an agent restart.
            for n, runner in _all_runners.items():
                if DRONE_RE.fullmatch(n):
                    continue
                if n not in names:
                    try:
                        api.spawn(n)
                        print(f"[agent] re-spawned missing fleet bot {n}")
                    except Exception as e:
                        print(f"[agent] re-spawn {n} failed: {e}")
        except Exception as e:
            print(f"[agent/drones] adoption error: {e}")


def bound_script_path(bot_name):
    """The script bound to `bot_name` for the deployment's current config, or None.

    A module-level door onto `BotRunner._bound_script_path`. The run plan needs
    to answer "does this bot bind a script right now?" in one line, inside the
    pod, at the moment the answer separates an inert deployment from one that
    is quietly running the wrong file. Calling the method directly from a
    one-liner is not possible (`self`), and constructing a real BotRunner for
    the question would open sockets and start threads for a lookup that reads
    one small JSON file -- so this builds an uninitialised instance instead,
    which is exactly what the tests do.

    The resolution itself is *not* reimplemented here. This delegates, so the
    plan's one-liner and the working tick can never disagree about what binds.
    """
    runner = BotRunner.__new__(BotRunner)
    runner.name = bot_name
    return runner._bound_script_path()


def _squad_cohesion_worker():
    """Physical cohesion: a bound drone escorts its officer, so the squad moves
    as one unit. Whenever a drone has no live work (no ACTIVE directive, not
    already FOLLOWing its officer) it is re-pointed at the officer via a
    persistent FOLLOW directive — FollowBehavior walks it in, teleports it if it
    falls >32 blocks (or cross-dimension) behind. A task dispatched to the drone
    interrupts FOLLOW naturally; this loop re-binds it on the next idle tick.
    Follow distances stagger by drone number so the column doesn't stack."""
    import re as _re
    while True:
        time.sleep(8)
        try:
            for name, runner in list(_all_runners.items()):
                if not DRONE_RE.fullmatch(name) or name.startswith("Officer"):
                    continue
                officer = runner.squad
                if not officer or officer not in _all_runners:
                    continue
                if runner._plan_steps:
                    continue                       # mid-plan: don't disturb
                try:
                    d = (api.get_directive(name) or {}).get("directive", {}) or {}
                except Exception:
                    d = {}
                dtype = str(d.get("type", "")).upper()
                status = str(d.get("status", "")).upper()
                tgt = str(d.get("target", ""))
                if dtype == "FOLLOW" and tgt == officer:
                    continue                       # already escorting
                if status == "ACTIVE":
                    continue                       # busy with real work
                m = _re.search(r"(\d+)$", name)
                dist = str(3 + (int(m.group(1)) % 4)) if m else "3"
                try:
                    api.set_directive(name, "FOLLOW", target=officer,
                                      extra={"distance": dist})
                    print(f"[cohesion] {name} -> following {officer} (d={dist})")
                except Exception as e:
                    print(f"[cohesion] {name} follow {officer} failed: {e}")
        except Exception as e:
            print(f"[agent/cohesion] error: {e}")


def _partition_to_orders(bots, model, text, player, group_id, label):
    """Partition `text` across `bots` via one L3 call (citing each bot's persona
    + holdings) and re-inject one TEXT order per bot sharing `group_id`.
    Partition failure falls back to verbatim fan-out — degraded beats dead."""
    assignments = {}
    try:
        import l3_planner
        infos = []
        for b in bots:
            persona = _BOT_VOICES.get(b.lower(), "generalist")
            holding = ""
            try:
                eff = api.effective_inventory(b).get("inventory", [])
                rows = sorted(eff, key=lambda r: -(int(r.get("carried", 0))
                              + int(r.get("vault", 0))))[:6]
                holding = ", ".join(f"{r.get('item','?')}" for r in rows)
            except Exception:
                pass
            infos.append(f"- {b}: {persona[:80]}" + (f" | holds: {holding}" if holding else ""))
        assignments = l3_planner.partition_fleet(model, text, "\n".join(infos), bots)
    except Exception as e:
        print(f"[{label}] partition failed ({e}) — verbatim fan-out")

    for b in bots:
        task = str(assignments.get(b, "") or text).strip()
        if task.lower() in ("skip", "none", "-"):
            continue
        try:
            api.raw_post("/telemetry/orders", {
                "bot": b, "kind": "TEXT", "player": player,
                "fleet": group_id, "params": {"text": task}})
        except Exception as e:
            print(f"[{label}] submit for {b} failed: {e}")
    print(f"[{label}] partitioned '{text[:60]}' across {len(bots)} bots")


def _resolve_marked_area(text):
    """Replace 'marked area' / 'marked_area' / 'marked block' / 'the mark'
    with the marked block's coordinates (from the mod's /server/mark buffer)
    so a location-taking directive or skill sees a concrete position instead of
    a phrase the planner cannot resolve. No mark / no phrase -> unchanged."""
    if not text:
        return text
    if not re.search(r"\bmarked[\s_]*(?:area|block|point|location)?\b|\bthe\s+mark\b",
                     text, re.IGNORECASE):
        return text
    try:
        m = api.raw_get("/server/mark")
    except Exception:
        return text
    if not m or not m.get("marked"):
        return text
    coords = f"{m.get('x')} {m.get('y')} {m.get('z')}"
    return re.sub(r"\bmarked[\s_]*(?:area|block|point|location)?\b|\bthe\s+mark\b",
                  coords, text, flags=re.IGNORECASE)


def _run_fleet_partition(oid, params, player, fleet_id, kind):
    """One natural-language order for the whole fleet: a single L3 call
    splits it into per-bot assignments. Orders that move items out of vaults
    gate on ONE inbox confirm."""
    import json as _json

    def _status(status, detail=""):
        try:
            api.raw_post("/telemetry/orders", {
                "id": oid, "bot": "fleet", "kind": kind,
                "status": status, "detail": detail[:200]})
        except Exception:
            pass

    try:
        p = _json.loads(params) if isinstance(params, str) else (params or {})
    except Exception:
        p = {}
    if not isinstance(p, dict):
        p = {}
    text = _resolve_marked_area(str(p.get("text", "")).strip())
    if not text:
        _status("FAILED", "empty order")
        return
    bots = list(_all_runners.keys())
    if not bots:
        _status("FAILED", "no bots online")
        return

    # destructive-at-scale gate: one confirm, not five
    lowered = text.lower()
    if any(w in lowered for w in ("store", "clean", "move", "dump", "clear out")):
        import escalation
        ruling = escalation.ask(
            "fleet", "fleet_confirm",
            f"Fleet-wide order touches inventories: '{text[:120]}' — dispatch to "
            f"{len(bots)} bots?", ["dispatch", "cancel"], timeout=60)
        if ruling.get("answered") and ruling.get("text") == "cancel":
            _status("FAILED", "cancelled at fleet confirm")
            return
        # timeout or dispatch → proceed (the per-bot L4 triggers still stand)

    _status("RUNNING", f"partitioning across {len(bots)} bots")
    _partition_to_orders(bots, _all_runners[bots[0]].model, text, player,
                         fleet_id, "fleet")
    _status("COMPLETED", f"partitioned across {len(bots)} bots")


def _run_squad_partition(officer, oid, params, player, kind):
    """One order to an officer fans out across its bound squad (officer +
    assigned drones). TEXT orders get one L3 partition scoped to the squad;
    typed orders fan out verbatim. The officer's model drives the partition."""
    import json as _json

    def _status(status, detail=""):
        try:
            api.raw_post("/telemetry/orders", {
                "id": oid, "bot": officer, "kind": kind,
                "status": status, "detail": detail[:200]})
        except Exception:
            pass

    runner = _all_runners.get(officer)
    if not runner:
        _status("FAILED", "no such officer")
        return
    members = [officer] + [d for d in runner.squad_members if d in _all_runners]

    # Method 1: a follow order is the officer's alone — never disseminated to its
    # drones (they stay on their own tasks / squad cohesion keeps them near).
    if _is_follow_order(kind, params):
        members = [officer]

    # Typed order → verbatim fan-out to every squad member (same as fleet).
    if kind != "TEXT":
        _status("RUNNING", f"fanning out '{kind}' to {len(members)} units")
        for b in members:
            try:
                api.raw_post("/telemetry/orders", {
                    "bot": b, "kind": kind, "player": player,
                    "fleet": f"squad:{officer}", "params": params})
            except Exception as e:
                print(f"[squad] submit for {b} failed: {e}")
        print(f"[squad] {oid}: fanned out typed '{kind}' to {len(members)} units")
        _status("COMPLETED", f"fanned '{kind}' to {len(members)} units")
        return

    try:
        p = _json.loads(params) if isinstance(params, str) else (params or {})
    except Exception:
        p = {}
    if not isinstance(p, dict):
        p = {}
    text = _resolve_marked_area(str(p.get("text", "")).strip())
    if not text:
        _status("FAILED", "empty order")
        return

    # Deterministic anchor intent: chunk anchoring is single-bot, so an
    # "anchor" clause targets the officer alone, not the squad. Extract it
    # before partition — the partitioner drops it, leaving "engage your
    # anchor" a silent no-op (player report).
    _low = text.lower()
    if "anchor" in _low:
        _off = bool(re.search(r"\b(release|drop|lower|anchor\s+down|anchor\s+off)\b", _low))
        verb = "released" if _off else "engaged"
        try:
            r = api.raw_post(f"/bot/{officer}/{'anchor_off' if _off else 'anchor_on'}", {})
            print(f"[squad:{officer}] anchor {verb}"
                  + ("" if r.get("ok") else f" — refused: {r.get('error', r)}"))
        except Exception as e:
            print(f"[squad:{officer}] anchor failed: {e}")
        # Strip the anchor clause so the rest partitions cleanly. The period
        # strip only bites on "engage your anchor." — a bare "engage your
        # anchor" survives it, so drop whatever still mentions anchor: it's
        # already handled above, not a task for the squad.
        text = re.sub(r"[^.]*\banchor\b[^.]*\.\s*", "", text, flags=re.IGNORECASE).strip()
        if "anchor" in text.lower():
            text = ""
        if not text:
            _status("COMPLETED", "anchor " + verb)
            return

    # Deterministic skill shard (Feature 1): a skill-matched squad order fans
    # the SAME SKILL to every member, sharding the search area via
    # bot_index/bot_count so N units split the cells instead of one L3 call
    # producing heterogeneous work. goto_and_scan is the only shardable seed
    # (WIDE_SEARCH is the only leaf that reads bot_index/bot_count); other
    # matches fall through to the L3 partition below.
    try:
        import skill_matcher
        matched = skill_matcher.match(text)
    except Exception:
        matched = None
    # A matched skill fans out to the whole squad. goto_and_scan and
    # search_and_loot shard their area via bot_index/bot_count (WIDE_SEARCH and
    # AREA_LOOT read them); the hive's cultivate fans out verbatim — one SKILL
    # per member, no sharding. Other matched skills and non-matched text fall
    # through to the L3 partition (heterogeneous per-bot assignment).
    if matched and str(matched.get("target", "")) in ("goto_and_scan", "cultivate", "search_and_loot", "summon_vehicle"):
        skill_id = str(matched.get("target", ""))
        base_extra = dict(matched.get("extra") or {})
        n = len(members)
        shard = skill_id in ("goto_and_scan", "search_and_loot")
        # A squad is a crew: the officer summons and drives; drones board the
        # same vehicle as gunners (armed seats first). One vehicle per order.
        crew = skill_id == "summon_vehicle"
        for i, b in enumerate(members):
            d_extra = dict(base_extra)
            sid = skill_id
            if shard:
                d_extra["bot_index"] = str(i)
                d_extra["bot_count"] = str(n)
            if crew and i > 0:
                sid = "crew_vehicle"
                d_extra = {}
            try:
                api.set_directive(b, "SKILL", target=sid, extra=d_extra)
                telemetry.push(b, "squad",
                               f"squad:{officer} SKILL {sid} [bot {i}/{n}]")
            except Exception as e:
                print(f"[squad:{officer}] SKILL fan-out to {b} failed: {e}")
        print(f"[squad:{officer}] {oid}: fanned SKILL {skill_id} to {n} units"
              + (f" (bot_index 0..{n - 1})" if shard else "")
              + (" (officer summons+drives, drones crew)" if crew else ""))
        _status("COMPLETED", f"fanned SKILL {skill_id} to {n} units")
        return

    _status("RUNNING", f"partitioning across {len(members)} units")
    _partition_to_orders(members, runner.model, text, player,
                         f"squad:{officer}", f"squad:{officer}")
    _status("COMPLETED", f"partitioned across {len(members)} units")


def _order_text(kind, params):
    """Render a typed builder order as an unambiguous task line for L3."""
    import json as _json
    try:
        p = _json.loads(params) if isinstance(params, str) else (params or {})
    except Exception:
        p = {}
    if not isinstance(p, dict):
        p = {}
    if kind == "TEXT":
        return str(p.get("text", "")).strip()
    parts = []
    for k in ("target", "count", "radius", "x", "y", "z"):
        if k in p and p[k] not in (None, ""):
            parts.append(f"{k}={p[k]}")
    extra = {k: v for k, v in p.items()
             if k not in ("target", "count", "radius", "x", "y", "z")}
    if extra:
        parts.append("extra=" + _json.dumps(extra))
    return f"Execute exactly this directive: {kind} " + " ".join(parts)


_FOLLOW_ORDER_WORDS = ("follow", "come with", "come to me", "come here", "escort",
                       "stick with", "on me", "form up", "keep following", "with me")


def _is_follow_order(kind, params):
    """A follow-intent order (typed FOLLOW, or a TEXT order whose words mean
    'follow'). Officer follow orders run SOLO — never disseminated to drones."""
    if str(kind).upper() == "FOLLOW":
        return True
    if str(kind).upper() != "TEXT":
        return False
    import json as _json
    try:
        p = _json.loads(params) if isinstance(params, str) else (params or {})
    except Exception:
        p = {}
    txt = (p if isinstance(p, str) else str(p.get("text", ""))).lower()
    return any(w in txt for w in _FOLLOW_ORDER_WORDS)


def _order_worker():
    """Drain overlay orders and drive each through the plan orchestrator."""
    while True:
        time.sleep(2)
        try:
            pending = api.raw_get("/telemetry/orders").get("pending", [])
        except Exception:
            time.sleep(10)
            continue
        for order in pending:
            bot = str(order.get("bot", ""))
            oid = str(order.get("id", ""))
            kind = str(order.get("kind", ""))
            if bot == "fleet":
                threading.Thread(
                    target=_run_fleet_partition,
                    args=(oid, order.get("params"), str(order.get("player", "")),
                          str(order.get("fleet", "")), kind),
                    name=f"fleet:{oid}", daemon=True).start()
                continue
            # Explicit squad address: order the whole bound squad at once.
            if bot.startswith("squad:"):
                officer = bot[len("squad:"):]
                orunner = _all_runners.get(officer)
                if orunner and orunner.squad_members:
                    threading.Thread(
                        target=_run_squad_partition,
                        args=(officer, oid, order.get("params"),
                              str(order.get("player", "")), kind),
                        name=f"squad:{oid}", daemon=True).start()
                else:
                    try:
                        api.raw_post("/telemetry/orders", {
                            "id": oid, "bot": bot, "kind": kind, "status": "FAILED",
                            "detail": "no such squad"})
                    except Exception:
                        pass
                continue
            runner = _all_runners.get(bot)
            # A fresh order to an officer commands its bound squad (fan-out).
            # The `fleet` field marks re-injected sub-orders from a fleet/squad
            # partition, so the officer's own share runs solo — never re-partition.
            # Method 1: a FOLLOW to an officer is NEVER disseminated to its drones
            # and never routed through the LLM squad partition (which used to let
            # the officer pick a drone as its follow target); it runs solo on the
            # officer so the new follow cleanly supersedes the previous one.
            if (runner and runner.squad_members and not order.get("fleet")
                    and not _is_follow_order(kind, order.get("params"))):
                threading.Thread(
                    target=_run_squad_partition,
                    args=(bot, oid, order.get("params"),
                          str(order.get("player", "")), kind),
                    name=f"squad:{oid}", daemon=True).start()
                continue
            text = _order_text(kind, order.get("params"))
            if kind == "TEXT":
                text = _resolve_marked_area(text)
            if not runner or not text:
                try:
                    api.raw_post("/telemetry/orders", {
                        "id": oid, "bot": bot, "kind": kind, "status": "FAILED",
                        "detail": "no such bot" if not runner else "empty order"})
                except Exception:
                    pass
                continue
            if kind != "TEXT":
                # A builder order IS the directive — typed kind, typed params.
                # It goes straight to L1 with no L3 in the loop: planning a
                # precise order invites "interpretation" (live bug: CHANNEL
                # wireless_terminal was rewritten into a quartz block because
                # the terminal isn't conjure-learned). Free-text orders (v8)
                # are the ones that need a planner.
                print(f"[{bot}/orders] {oid}: direct dispatch {kind}")
                threading.Thread(
                    target=_run_direct_order,
                    args=(runner, oid, kind, order.get("params"), str(order.get("player", ""))),
                    name=f"order:{bot}:{oid}",
                    daemon=True,
                ).start()
                continue
            if not _l3_path_enabled(bot):
                try:
                    api.raw_post("/telemetry/orders", {
                        "id": oid, "bot": bot, "kind": kind, "status": "FAILED",
                        "detail": ("L3 plan layer disabled for this bot "
                                   "(USE_L3_PLAN_LAYER unset and not in SCRIPT_BOTS)")})
                except Exception:
                    pass
                continue
            print(f"[{bot}/orders] {oid}: {text[:80]}")
            threading.Thread(
                target=runner._run_orchestrator,
                args=(text, str(order.get("player", ""))),
                kwargs={"order_id": oid, "order_kind": kind},
                name=f"order:{bot}:{oid}",
                daemon=True,
            ).start()


def _push_schemas():
    """Keep the mod supplied with the directive catalog. The mod's SchemaStore
    is in-memory: it is empty at boot AND empties again on every server
    restart — and a modded boot takes 10-15 minutes. So this is a keeper, not
    a one-shot: whenever the mod reports version 0, push again."""
    from dashboard.schemas import DIRECTIVE_CATALOG
    import copy
    pushed_this_run = False
    while True:
        try:
            v = api.raw_get("/telemetry/schemas").get("version", -1)
            # Push when the mod has nothing OR this agent build hasn't pushed
            # yet — catalog changes ship with agent restarts, and the old
            # "only when empty" rule stranded new directives until the next
            # server reboot.
            if v == 0 or (v >= 0 and not pushed_this_run):
                catalog = copy.deepcopy(DIRECTIVE_CATALOG)
                # The conjure catalog makes the CHANNEL dropdown real: names
                # the bots have actually learned, not a blank text box.
                try:
                    names = api.raw_get("/transmute/names").get("names", [])
                    if names:
                        for d in catalog:
                            if d.get("type") == "CHANNEL":
                                for prm in d.get("params", []):
                                    if prm.get("name") == "target":
                                        prm["options"] = sorted(names)
                except Exception:
                    pass
                try:
                    crafts = api.raw_post("/bot/Scout/me_craftables", {}).get("craftables", [])
                    if crafts:
                        for d in catalog:
                            if d.get("type") == "CRAFT_REQUEST":
                                for prm in d.get("params", []):
                                    if prm.get("name") == "target":
                                        prm["options"] = crafts
                except Exception:
                    pass
                try:
                    bp = api.raw_post("/hive/units", {"action": "list"})
                    if bp.get("ok"):
                        for d in catalog:
                            if d.get("type") == "SPAWN_DRONES":
                                for prm in d.get("params", []):
                                    if prm.get("name") == "blueprint":
                                        prm["options"] = bp.get("units", [])
                            if d.get("type") == "SPAWN_GOLEM":
                                for prm in d.get("params", []):
                                    if prm.get("name") == "design":
                                        prm["options"] = bp.get("golem_designs", [])
                except Exception:
                    pass
                try:
                    nets = api.raw_get("/server/me_networks").get("networks", [])
                    opts = [f"{n['dimension']}@{n['x']},{n['y']},{n['z']}" for n in nets]
                    for d in catalog:
                        if d.get("type") == "PROVISION_TERMINAL":
                            for prm in d.get("params", []):
                                if prm.get("name") == "network":
                                    prm["options"] = opts
                except Exception:
                    pass
                r = api.raw_post("/telemetry/schemas", {"directives": catalog})
                if r.get("ok"):
                    pushed_this_run = True
                    print(f"[schemas] pushed {len(DIRECTIVE_CATALOG)} directive kinds "
                          f"(version {r.get('version')})")
        except Exception:
            pass
        time.sleep(30)


def _talk_worker():
    """Answer overlay Talk messages with one conversational L3 call each."""
    import l3_planner
    while True:
        time.sleep(2)
        try:
            pending = api.raw_get("/telemetry/talk").get("pending", [])
        except Exception:
            time.sleep(10)
            continue
        for msg in pending:
            bot = str(msg.get("bot", ""))
            text = str(msg.get("text", ""))
            runner = _all_runners.get(bot)
            if not runner or not text:
                continue
            try:
                world_state = runner._l3_orchestrator_world_state()
            except Exception:
                world_state = ""
            directive_line = ""
            try:
                directive_line = str((api.get_brain(bot) or {}).get("state", ""))
            except Exception:
                pass
            history = []
            try:
                history = api.raw_get(f"/telemetry/talk?bot={bot}").get("history", [])
                # the pending message is already the newest transcript line —
                # drop it so it isn't doubled in context
                if history and history[-1].get("text") == text:
                    history = history[:-1]
            except Exception:
                pass
            try:
                reply = l3_planner.converse(
                    runner.model, bot,
                    _BOT_VOICES.get(bot.lower(), "a helpful bot"),
                    text, world_state, "", directive_line, history=history)
                if not reply:
                    reply = "…"
            except Exception as e:
                reply = f"(I can't think right now: {str(e)[:80]})"
            try:
                api.raw_post("/telemetry/talk/reply", {"bot": bot, "text": reply})
            except Exception:
                pass
            telemetry.push(bot, "talk",
                           f"{msg.get('player','player')}: {text[:60]} → {reply[:80]}")


def run():
    print(f"[agent] Checking ollama at {OLLAMA_URL}...")
    ok, models = brain.check_ollama(OLLAMA_URL)
    if ok:
        print(f"[agent] Ollama models: {', '.join(models)}")
    else:
        print(f"[error] Cannot reach ollama: {models}")

    print(f"[agent] Connecting to mod API...")
    # Each attempt costs up to config.HEALTH_TIMEOUT (default 10 s) plus the 5 s
    # sleep below, so 90 attempts is ~1350 s worst case — comfortably beyond the
    # mod's 900 s "starting" window. At 60 the loop could give up (~600 s) while a
    # cold server was still legitimately starting, and exit 1 on a healthy boot.
    # Raising that timeout lengthens this budget proportionally: tune it in
    # config.py, where the call site actually reads it.
    max_retries = 90
    for attempt in range(1, max_retries + 1):
        try:
            h = api.health()
            # A 503 "stalled" body and a 200 "starting" body both mean the API
            # answers but the server is not ready. Require "ok" (api.health_is_ready).
            if not api.health_is_ready(h):
                raise RuntimeError(f"mod API not ready: {h!r}")
            print(f"[agent] Mod API: {h}")
            break
        except Exception as e:
            if attempt == max_retries:
                print(f"[error] Cannot reach mod API after {max_retries} attempts: {e}")
                sys.exit(1)
            print(f"[agent] Mod API not ready (attempt {attempt}/{max_retries}), retrying in 5s...")
            time.sleep(5)

    # Despawn any stale NAMED bots from a previous agent run (so they re-spawn
    # fresh with profile/memory), but leave hive units (Drone<N>/Officer<N>)
    # alone — those are owned by hive-mod and re-raised on its own schedule.
    try:
        existing = api.list_bots().get("bots", [])
        stale = [b.get("name") for b in existing
                 if isinstance(b, dict) and b.get("name") and not DRONE_RE.fullmatch(b["name"])]
        if stale:
            print(f"[agent] Cleaning up {len(stale)} stale bot(s): {stale}")
            for name in stale:
                api.despawn(name)
    except Exception:
        pass

    # Initialize shared task board
    global _task_board, _all_runners
    try:
        _task_board = taskboard.TaskBoard(PG_DSN)
        _task_board.connect()
        _task_board.clear_all()
        print(f"[agent] Task board: connected (cleared on restart)")
    except Exception as e:
        print(f"[agent] Task board unavailable: {e}")
        _task_board = None

    # Initialize transmute registry
    global _transmute, _transmute_tags
    try:
        _transmute = transmute_db.TransmuteDB(PG_DSN)
        _transmute.connect()
        synced = _transmute.sync_from_mod()
        print(f"[agent] Transmute registry: {len(_transmute.get_all())} items ({synced} new from mod)")
        _transmute_tags = _build_transmute_tags()
        print(f"[agent] Transmute tag index: {len(_transmute_tags)} aliases")
    except Exception as e:
        print(f"[agent] Transmute DB unavailable: {e}")
        _transmute = None

    # Initialize container registry
    global _container_db
    try:
        _container_db = container_db.ContainerDB(PG_DSN)
        _container_db.connect()
        _container_db.sync_to_mod()
        containers = _container_db.get_all()
        print(f"[agent] Container registry: {len(containers)} containers loaded")
    except Exception as e:
        print(f"[agent] Container DB unavailable: {e}")
        _container_db = None

    # Initialize L4 (OpenAI) escalation layer
    try:
        openai_brain.init()
        if openai_brain.is_available():
            print(f"[agent] L4 (OpenAI) available: model={os.getenv('OPENAI_MODEL', 'gpt-4o-mini')}")
        else:
            print("[agent] L4 (OpenAI) disabled or no API key")
    except Exception as e:
        print(f"[agent] L4 (OpenAI) init failed: {e}")

    waypoints.load()
    wp_count = len(waypoints.list_waypoints())
    if wp_count:
        print(f"[agent] Waypoints: {wp_count} loaded for this server")

    global _terrain
    try:
        _terrain = terrain_db.TerrainDB(PG_DSN)
        _terrain.connect()
        stats = _terrain.stats()
        total = sum(stats.values())
        print(f"[agent] Terrain DB: {total} blocks mapped ({', '.join(f'{k}: {v}' for k, v in stats.items()) or 'empty'})")
    except Exception as e:
        print(f"[agent] Terrain DB unavailable: {e}")
        _terrain = None

    if DASHBOARD_ENABLED:
        start_dashboard(
            DASHBOARD_PORT, api, sys.modules[__name__],
            _task_board, _transmute, _container_db, waypoints, _terrain,
        )
        # G2 phase 1: the glasses listener is a second app in the same
        # process on its own port; it shares only shared_state.
        if GLASSES_ENABLED:
            from dashboard.glasses import start_glasses
            start_glasses(GLASSES_PORT, api)

    profiles = load_profiles()
    print(f"[agent] Found {len(profiles)} bot profile(s): {[p['name'] for p in profiles]}")

    runners = []
    SPAWN_STAGGER_DELAY = 5.0
    for i, profile in enumerate(profiles):
        runner = BotRunner(profile)
        _all_runners[runner.name] = runner
        runner.start()
        runners.append(runner)
        if i < len(profiles) - 1:
            print(f"[agent] Staggering next bot spawn ({SPAWN_STAGGER_DELAY}s)...")
            time.sleep(SPAWN_STAGGER_DELAY)

    print(f"[agent] All {len(runners)} bots started (tick={TICK_DELAY}s)")

    # Talk worker: the conversation lane. Polls the mod's talk queue and
    # answers with a single conversational L3 call — persona, world state,
    # current directive as context. No plan is ever created here; that is
    # the entire point of the Talk/Order split.
    threading.Thread(target=_talk_worker, name="talk-worker", daemon=True).start()

    # Overlay command surface: directive schemas up, orders down. Orders ride
    # plan_orchestrator.execute_task — the same lane as chat tasks — so every
    # L4 escalation trigger covers them with zero extra wiring.
    threading.Thread(target=_push_schemas, name="schema-push", daemon=True).start()
    # State compression (neural, off the hot path). A daemon thread compresses
    # each live bot's status+voxel via the nn-compressor service and stashes the
    # L3 summary. Disabled/no-op unless NN_COMPRESSOR_URL is set; any failure is
    # a no-op, so the agent never depends on it.
    def _compressor_fetch_state(name):
        st = api.raw_get(f"/bot/{name}/status") or {}
        vx = api.raw_get(f"/bot/{name}/voxel") or {}
        state = {}
        pos = st.get("position")
        if pos: state["position"] = pos
        if st.get("dimension"): state["dimension"] = st["dimension"]
        # The raw voxel grid is a token-heavy binary blob the LLM codec predicts
        # poorly and slowly — so we send its DENSITY scalar (computed here), not
        # the grid. The grid stays available raw via /bot/<n>/voxel for L1's
        # real-time local use. This keeps compressor payloads small + fast.
        grid = vx.get("grid")
        if grid:
            cells = [c for layer in grid for row in layer for c in row]
            if cells:
                state["density"] = round(sum(cells) / len(cells), 3)
        # Nearby entities (type + distance for the closest few). The service turns
        # these into "Nearest entity: husk at 10 blocks." — threat/awareness the
        # planner otherwise never saw. Capped small to keep the payload tiny.
        try:
            ents = (api.raw_get(f"/bot/{name}/entities") or {}).get("entities", [])
            parsed = []
            for e in ents:
                try:
                    d = float(e.get("distance", e.get("d", 1e9)))
                except (TypeError, ValueError):
                    continue
                parsed.append({"t": e.get("type") or e.get("t") or "?", "d": round(d, 1)})
            parsed.sort(key=lambda r: r["d"])
            if parsed:
                state["entities"] = parsed[:8]
        except Exception:
            pass
        # Vehicle status only when actually aboard one (mounted combat/travel).
        try:
            v = api.raw_get(f"/bot/{name}/vehicle") or {}
            if v.get("aboard"):
                state["vehicle"] = {
                    "type": v.get("type") or v.get("vehicle") or "vehicle",
                    "energy": int(v.get("energy", 0) or 0),
                    "hp": v.get("hp", v.get("health", 0.0)) or 0.0,
                    "seat": int(v.get("seat", 0) or 0),
                    "moving": bool(v.get("moving", False)),
                }
        except Exception:
            pass
        # Distance to the nearest logged-in player. Absent when nobody is online
        # (the hive's normal state) — correctly yielding no "player nearby/far"
        # sentence rather than a misleading one.
        try:
            if pos:
                players = (api.raw_get("/server/players") or {}).get("players", [])
                dists = []
                for pl in players:
                    pp = pl.get("position") or pl
                    if isinstance(pp, dict) and pp.get("x") is not None:
                        dx = pp["x"] - pos["x"]
                        dy = pp.get("y", pos["y"]) - pos["y"]
                        dz = pp["z"] - pos["z"]
                        dists.append((dx * dx + dy * dy + dz * dz) ** 0.5)
                if dists:
                    state["player_dist"] = round(min(dists), 1)
        except Exception:
            pass
        return state or None

    import nn_compressor as _nnc
    if _nnc.enabled():
        threading.Thread(
            target=_nnc.run_worker,
            args=(lambda: list(_all_runners.keys()), _compressor_fetch_state),
            name="state-compression", daemon=True).start()

    threading.Thread(target=_order_worker, name="order-worker", daemon=True).start()
    threading.Thread(target=_standing_worker, name="standing-worker", daemon=True).start()
    threading.Thread(target=_drone_adoption_worker, name="drone-adoption", daemon=True).start()
    threading.Thread(target=_squad_cohesion_worker, name="squad-cohesion", daemon=True).start()

    # Off-loop skill author (DeepSeek) — separated from L3's live loop. Spawns
    # its own thread only when enabled + keyed (gating lives in skill_author).
    skill_author.start_worker()

    print("=" * 50)

    transmute_sync_counter = 0
    stale_cleanup_counter = 0
    try:
        while True:
            time.sleep(1)
            transmute_sync_counter += 1
            stale_cleanup_counter += 1
            if _transmute and transmute_sync_counter >= 60:
                transmute_sync_counter = 0
                _transmute.sync_from_mod()
            if _task_board and stale_cleanup_counter >= 60:
                stale_cleanup_counter = 0
                try:
                    cleaned = _task_board.cleanup_stale(max_age_seconds=300)
                    if cleaned:
                        print(f"[taskboard] Cleaned {cleaned} stale task(s)")
                except Exception:
                    pass
    except KeyboardInterrupt:
        print("\n[agent] Shutting down all bots...")
        for runner in runners:
            runner.stop()
        if _task_board:
            _task_board.close()


if __name__ == "__main__":
    run()

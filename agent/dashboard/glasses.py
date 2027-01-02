"""
Glasses status endpoint (G2 phase 1): a second FastAPI app on its own listener.

Serves exactly one route, ``GET /api/glasses/status``, without a token, on port
5001. Every other path on that listener is 404. The dashboard app on port 5000
is not touched: the two apps share only the process and ``shared_state``.

Budget: the handler serves the last pushed snapshot and never blocks on a live
refresh. Its own live reads (mod status, players) run concurrently in worker
threads, each bounded to 0.8 s, and are cached 30 s. Inventory and blocks are
not read here at all: they are the observe tick's carried stock and retained
block list, pushed into the snapshot each tick.

Payload bound: every variable-length list or string is capped (sees.mobs
grouped by type [{type,count}] top 5, sees.blocks top 5, players top 5 names
sorted, inventory top 16 items, task 200 chars, view_text 300 chars), so the
compact JSON body stays under 24,576 bytes for 5 bots (the plan block adds
`step` 300 chars and up to 3 event texts of 300 chars).
"""

from __future__ import annotations

import asyncio
import importlib
import os
import sys
import threading
import time

GLASSES_PORT = 5001
TTL_S = 30.0           # live-read cache TTL (status, players)
CALL_BOUND_S = 0.8     # per mod-call bound
VIEW_CAP = 300         # view_text character cap
BLOCKS_TOP_N = 5       # top few blocks by count in sees.blocks
MOBS_TOP_N = 5         # top few mob types by count in sees.mobs
PLAYERS_TOP_N = 5      # server.players / sees.players name cap
INVENTORY_TOP_N = 16   # inventory item cap
TASK_CAP = 200         # task character cap

COMMAND_BOUND_S = 3.0  # bounded wait on the planner send (< 5 s client timeout)
COMMAND_TEXT_CAP = 300  # trimmed text max chars
COMMAND_ENV_KEY = "GLASSES_COMMAND_KEY"

# Plan detail block on a bot's status entry.
PLAN_ACTIVE_S = 900.0   # a plan event keeps the plan block for 15 min
PLAN_EVENTS_N = 3       # most recent plan events shown
PLAN_TEXT_CAP = 300     # cap for every plan text (glasses screen width)
PAYLOAD_MAX_BYTES = 24576  # compact UTF-8 body bound for 5 bots

# Resolved against the real fastapi at every call, never captured at import
# or create_app time. The handler's `request: Request` annotation is
# evaluated by FastAPI in this module's globals; a unit-suite stub fastapi
# leaves `None` (or a stub) in place, and the real app falls back to starlette.
def _fastapi_attr(name):
    try:
        fa = importlib.import_module("fastapi")
    except Exception:
        return None
    cls = getattr(fa, name, None)
    return cls if isinstance(cls, type) else None


def _response_cls():
    """The response class of whichever fastapi is loaded now: the real
    class's `JSONResponse` (starlette's) when running for real, or the
    unit-suite stub's `fastapi.responses.JSONResponse`."""
    try:
        resp = importlib.import_module("fastapi.responses")
    except Exception:
        resp = None
    cls = getattr(resp, "JSONResponse", None)
    if isinstance(cls, type):
        return cls
    cls = getattr(sys.modules.get("starlette.responses"), "JSONResponse", None)
    return cls if isinstance(cls, type) else None


_app = None           # create_app() result (the glasses FastAPI app)
_api_module = None     # the agent's `api` module
_clock = time.time     # injectable for tests
_monotonic = time.monotonic  # real-time deadline for the call bound
_started = False

_lock = threading.Lock()
_cache = {"status": None, "players": None}      # last good value per live read
_cache_at = {"status": 0.0, "players": 0.0}     # time of that good value


def reset_for_tests(api_mod=None):
    """Drop all per-process state (caches, bound api, app). Tests only."""
    global _app, _api_module, _started
    _api_module = api_mod
    with _lock:
        _cache.clear()
        _cache_at.clear()
    _started = False
    _app = None


# ── payload assembly ─────────────────────────────────────────────────────────

def _strip_inventory(rows):
    """Carried stack rows -> [{item, count}] merged per item, sorted.

    item is the namespaced id the mod reports; counts sum across stacks of
    the same item; sorted count descending then item ascending.
    Capped at INVENTORY_TOP_N items (count descending then item ascending).
    """
    merged = {}
    for r in rows or []:
        if not isinstance(r, dict):
            continue
        item = r.get("item")
        try:
            count = int(r.get("count", 0))
        except (TypeError, ValueError):
            continue
        if not item or count <= 0:
            continue
        merged[item] = merged.get(item, 0) + count
    out = [{"item": k, "count": v} for k, v in merged.items()]
    out.sort(key=lambda r: (-r["count"], r["item"]))
    return out[:INVENTORY_TOP_N]


# Public name for the observe tick (agent.py) to build the pushed glasses list.
strip_inventory = _strip_inventory


def _top_blocks(blocks):
    """Retained observe blocks -> top few by count.

    Blocks come from the mod as {id, block, position} rows; the retained list
    is the observe tick's full list. Counts by id (the namespaced block id),
    sorted count descending then id ascending.
    """
    counts = {}
    for b in blocks or []:
        if not isinstance(b, dict):
            continue
        name = b.get("id") or b.get("block")
        if not name:
            continue
        counts[name] = counts.get(name, 0) + 1
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:BLOCKS_TOP_N]
    return [{"block": k, "count": v} for k, v in ranked]


def _mobs(entities):
    """Mob entities from the observe entity list, grouped by type with a count.

    The mod reports {type, name, position, distance, health}; type is the
    short id (e.g. "zombie"). Only living-type entities are counted as mobs;
    items, orbs, arrows and players are not. Returns [{type, count}], at most
    MOBS_TOP_N entries, sorted count descending then type ascending; the
    per-entity name is dropped (payload bound).
    """
    counts = {}
    for e in entities or []:
        if not isinstance(e, dict):
            continue
        t = str(e.get("type", ""))
        if not t or t in ("item", "experience_orb", "arrow", "player"):
            continue
        counts[t] = counts.get(t, 0) + 1
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:MOBS_TOP_N]
    return [{"type": k, "count": v} for k, v in ranked]


def _cap_players(players):
    """At most PLAYERS_TOP_N player names: sort, then take the first few."""
    if not players:
        return []
    return sorted(str(p) for p in players)[:PLAYERS_TOP_N]


def _cap_task(text):
    """The plan instruction, capped at TASK_CAP characters."""
    return str(text or "")[:TASK_CAP]


def _pos(status, snapshot_pos=None):
    p = (status or {}).get("position") or snapshot_pos or {}
    dim = (status or {}).get("dimension", "")
    return {"x": p.get("x"), "y": p.get("y"), "z": p.get("z"), "dim": dim}


def _answer(bot, fallback=""):
    """The bot's current task text: the answer view_text leads with.

    The whole instruction (not just its first sentence) is the answer; the
    300-char cap truncates deterministically after it.
    """
    text = (bot.get("task") or "").strip()
    if not text:
        text = (fallback or "").strip()
    return text


def _view_text(bot, status_line, players_line):
    """Deterministic view text: answer first, capped at VIEW_CAP chars."""
    answer = _answer(bot, status_line)
    rest = []
    if status_line:
        rest.append(status_line)
    if players_line:
        rest.append(players_line)
    inv = bot.get("inventory") or []
    if inv:
        rest.append("carrying " + ", ".join(
            f"{r['item'].split(':')[-1]} x{r['count']}" for r in inv[:4]))
    blocks = (bot.get("sees") or {}).get("blocks") or []
    if blocks:
        rest.append("sees " + ", ".join(
            f"{b['block'].split(':')[-1]} x{b['count']}" for b in blocks[:3]))
    if len(answer) >= VIEW_CAP:
        return answer[:VIEW_CAP]
    tail = " ".join(x for x in rest if x and x != answer)
    if not tail:
        return answer
    room = VIEW_CAP - len(answer) - 1
    if room <= 0:
        return answer
    if len(tail) > room:
        tail = tail[:room].rstrip()
    return answer + " " + tail


def _status_line(server_up, players, bots):
    srv = "server up" if server_up else "server down"
    p = f"{len(players)} player(s)" if players is not None else "players unknown"
    return f"{srv}, {p}, {len(bots)} bot(s)"


def _players_from(v):
    if isinstance(v, dict):
        v = v.get("players")
    if isinstance(v, list):
        return v
    return None


# ── plan detail helpers ──────────────────────────────────────────────────────

# agent event type -> (glasses type or None when not listed)
_PLAN_EVENT_KINDS = {
    "l3_plan_dispatched", "l3_plan_created", "plan_created",
    "l3_subtask_done", "step_done", "l3_plan_declined", "l3_plan_error",
    "l3_plan_finalized", "plan_complete", "goal_done_by_script",
}


def _cut(text, cap=PLAN_TEXT_CAP):
    """Cap text at `cap` chars, cutting on a word boundary, ellipsis inside.

    Returns the text unchanged when it fits. Otherwise the last whole word
    that fits in cap - 1 chars plus "…", so the whole string is at most cap.
    Deterministic: same input, same output.
    """
    text = text or ""
    if len(text) <= cap:
        return text
    room = cap - 1
    head = text[:room]
    # prefer the last space within the room so no word is cut mid-way
    cut = head.rfind(" ")
    if cut > 0:
        head = head[:cut]
    return head.rstrip() + "…"


def _plan_event_for(e, done=0, total=0, has_created=False):
    """One ring event -> {"type","text","ts"} or None when not a plan event.

    done/total are the block's own numbers (l3_plan_finalized names them);
    has_created says whether an l3_plan_created for this bot is in the ring,
    which suppresses a redundant l3_plan_dispatched.
    """
    if not isinstance(e, dict):
        return None
    et = e.get("type")
    if et not in _PLAN_EVENT_KINDS:
        return None
    txt = None
    if et == "l3_plan_created":
        task = e.get("task") or ""
        n = len(e.get("subtasks") or [])
        typ, txt = "started", f"Plan: {task} ({n} steps)"
    elif et == "l3_plan_dispatched":
        if has_created:
            return None
        typ, txt = "started", f"Started: {e.get('instruction') or ''}"
    elif et == "plan_created":
        instr = e.get("instruction") or ""
        n = len(e.get("steps") or [])
        typ, txt = "started", f"Plan: {instr} ({n} steps)"
    elif et == "l3_subtask_done":
        sid = e.get("subtask_id")
        if e.get("ok"):
            typ, txt = "step_done", f"Step {sid} done"
        else:
            typ, txt = "failed", f"Step {sid} failed: {e.get('error') or ''}"
    elif et == "step_done":
        typ, txt = "step_done", \
            f"Step {e.get('progress') or ''} done: {e.get('completed') or ''}"
    elif et == "l3_plan_declined":
        typ, txt = "failed", \
            f"Declined ({e.get('kind') or ''}): {e.get('reason') or ''}"
    elif et == "l3_plan_error":
        typ, txt = "failed", f"Error: {e.get('error') or ''}"
    elif et == "l3_plan_finalized":
        status = e.get("status") or ""
        ok = status in ("complete", "cancelled")
        typ = "finished" if ok else "failed"
        txt = (f"Finished: {status} ({done}/{total} steps done)" if ok
               else f"Failed: {status} ({done}/{total} steps done)")
    elif et == "plan_complete":
        typ, txt = "finished", \
            f"Finished: complete ({e.get('steps')} steps done)"
    elif et == "goal_done_by_script":
        typ, txt = "finished", "Finished by script"
    else:
        return None
    return {"type": typ, "text": _cut(txt, PLAN_TEXT_CAP), "ts": e.get("ts")}


def _plan_events_for(name, events, now, done=0, total=0, has_created=False):
    """This bot's plan events, newest first, within PLAN_ACTIVE_S."""
    out = []
    for e in reversed(list(events)):
        if e.get("bot") != name:
            continue
        ts = e.get("ts")
        if not isinstance(ts, (int, float)) or now - ts >= PLAN_ACTIVE_S:
            continue
        pe = _plan_event_for(e, done=done, total=total,
                             has_created=has_created)
        if pe is None:
            continue
        out.append(pe)
    return out


def _l3_state(name, events, now):
    """Derive (step, done, total) for a bot's latest L3 plan from the ring.

    Done and total count from the latest l3_plan_created; step is the
    description of the subtask most recently started by an l3_subtask_start
    since that event ("" before any).
    """
    events = [e for e in events if e.get("bot") == name]
    # slice from the latest l3_plan_created for this bot in the ring
    slice_ = []
    for e in reversed(events):
        slice_.append(e)
        if e.get("type") == "l3_plan_created":
            break
    created = None
    step = ""
    done = 0
    for e in reversed(slice_):
        et = e.get("type")
        if et == "l3_plan_created":
            created = e
            continue
        if et == "l3_subtask_start":
            step = e.get("description") or ""
        elif et == "l3_subtask_done" and e.get("ok"):
            done += 1
    total = len((created or {}).get("subtasks") or [])
    return step, done, total


def _bot_plan_block(bot_snap, events, now):
    """Build the optional plan block for one bot, or None.

    Present only when the bot is `busy` (active plan in the snapshot) or its
    latest plan event (terminal or not) is younger than PLAN_ACTIVE_S.
    """
    snap = bot_snap or {}
    name = snap.get("name")
    plan = snap.get("plan") or {}
    instr = plan.get("instruction") or ""
    steps = plan.get("steps") or []
    step_idx = plan.get("step_idx") or 0
    busy = bool(instr or steps)
    has_created = any(
        e.get("bot") == name and e.get("type") == "l3_plan_created"
        for e in events)
    if isinstance(steps, list) and steps:
        # classic planner: index into the snapshot's step list
        total = len(steps)
        done = step_idx if isinstance(step_idx, int) else 0
        step_text = _cut(str(steps[done]), PLAN_TEXT_CAP) if 0 <= done < total \
            else ""
    else:
        # L3: derive from the ring since the latest l3_plan_created
        step_text, done, total = _l3_state(name, events, now)
        step_text = _cut(step_text, PLAN_TEXT_CAP)
    pevs = _plan_events_for(name, events, now, done=done, total=total,
                            has_created=has_created)
    if not busy and not pevs:
        return None
    return {"step": step_text, "done": done, "total": total,
            "events": pevs[:PLAN_EVENTS_N]}


def build_payload(api_mod, snap, now):
    """Assemble the glasses status body from a pushed snapshot + live reads.

    Never raises on mod failure: a failed live read yields server.up false and
    the previous good players list. The two live reads run concurrently and
    each is bounded to CALL_BOUND_S, so the assembly stays under 1 s.
    """
    bots_snap = (snap or {}).get("bots") or {}
    names = sorted(bots_snap)
    from .state import shared_state
    results = {}

    reads = []   # (key, fn)

    def _make_status(n):
        def _status():
            v = api_mod.status(n)
            results["status:" + n] = v
            return v
        return _status

    for name in names:
        reads.append(("status:" + name, _make_status(name)))

    def _players():
        v = api_mod.players()
        results["players"] = v
        return v
    reads.append(("players", _players))

    # one bounded call per read, all started at once so the bounds overlap
    threads = []
    for key, fn in reads:
        now_t = _clock()
        with _lock:
            at = _cache_at.get(key, 0.0)
            val = _cache.get(key)
            fresh = val is not None and (now_t - at) < TTL_S
        if fresh:
            results[key] = val
            results[key + "_ok"] = True
            results[key + "_at"] = at
            continue
        box = {"ok": False}

        def _make(fn_=fn, box_=box):
            def _run():
                try:
                    box_["value"] = fn_()
                    box_["ok"] = True
                except Exception:
                    box_["ok"] = False
            return _run

        t = threading.Thread(target=_make(), name="glasses-read", daemon=True)
        t.start()
        threads.append((key, t, box, now_t))

    deadline = _monotonic() + CALL_BOUND_S
    for key, t, box, started in threads:
        t.join(max(0.0, deadline - _monotonic()))
        if t.is_alive() or not box.get("ok"):
            with _lock:
                results[key] = _cache.get(key)
                results[key + "_ok"] = False
                results[key + "_at"] = _cache_at.get(key)
            continue
        with _lock:
            _cache[key] = box.get("value")
            _cache_at[key] = started
        results[key] = box.get("value")
        results[key + "_ok"] = True
        results[key + "_at"] = started

    # The server is up when any bot's status read in this cache window
    # succeeded (a healthy mod answers every call in the window).
    status_ok = any(results.get("status:" + n + "_ok") for n in names)
    server_up = bool(status_ok) if names else False
    players = _cap_players(_players_from(results.get("players")))
    server = {"up": server_up, "players": players}

    bots_out = []
    inventory_ts = []
    inventory_ok_all = True
    for name in names:
        b = bots_snap.get(name) or {}
        st = results.get("status:" + name) if server_up and results.get("status:" + name) else (b.get("status") or {})
        plan = b.get("plan") or {}
        instr = _cap_task(plan.get("instruction"))
        steps = plan.get("steps") or []
        state = "busy" if (instr or steps) else "idle"
        # The tick pushes the glasses inventory as one triple under
        # "glasses_inventory" (inventory, inventory_ok, inventory_ts); the
        # dashboard's full "inventory" rows stay untouched.
        gi = b.get("glasses_inventory") or {}
        inv = gi.get("inventory")
        if not isinstance(inv, list):
            inv = []
        inv_ok = gi.get("inventory_ok") is not False
        inv_ts = gi.get("inventory_ts")
        if not inv_ok:
            inventory_ok_all = False
        if inv_ts is not None:
            inventory_ts.append(inv_ts)
        entry = {
            "name": name,
            "state": state,
            "task": instr,
            "since": b.get("since"),
            "pos": _pos(st, b.get("position")),
            "time_of_day": st.get("day_time"),
            "sees": {
                "blocks": _top_blocks(b.get("sees_blocks") or b.get("blocks")),
                "mobs": _mobs(b.get("entities") or []),
                "players": list(players),
            },
            "inventory": _strip_inventory(inv),
            "inventory_ok": inv_ok,
            "inventory_ts": inv_ts,
            "view_text": "",
        }
        # Optional plan block: present only when a plan is active or its
        # latest event is younger than PLAN_ACTIVE_S (never for an idle bot).
        plan_block = _bot_plan_block(
            b, shared_state.recent_events(name, 0.0), now)
        if plan_block is not None:
            entry["plan"] = plan_block
        bots_out.append(entry)

    # age_s = call time - the older of the glance read time (status.at) and
    # the last successful inventory read time (the oldest bot inventory_ts).
    # With no bots: call time - the newer of the players and status read
    # times. null when no read has ever succeeded.
    age_s = None
    if names:
        read_times = []
        status_ats = [results.get("status:" + n + "_at") for n in names]
        status_ats = [t for t in status_ats if t]
        if status_ats:
            read_times.append(min(status_ats))
        if inventory_ts:
            read_times.append(min(inventory_ts))
        if read_times:
            age_s = max(0.0, now - min(read_times))
    else:
        # no bots: the server/players read time is the glance age
        t = results.get("players_at")
        if t:
            age_s = max(0.0, now - t)

    status_line = _status_line(server_up, players, bots_out)
    players_line = ""
    if players:
        players_line = "players: " + ", ".join(players)
    for bot in bots_out:
        bot["view_text"] = _view_text(bot, status_line, players_line)

    return {
        "status_line": status_line,
        "server": server,
        "bots": bots_out,
        "alerts": [],
        "age_s": age_s,
        "inventory_ok": inventory_ok_all,
    }


# ── the listener app ─────────────────────────────────────────────────────────

def create_app():
    """Build the glasses FastAPI app: GET /api/glasses/status and the
    authenticated POST /api/glasses/command (the voice command)."""
    # All routing objects are imported in THIS frame: a unit-suite stub
    # fastapi in sys.modules binds the closures to the stub's classes.
    # Callers that need the real app take the return value, never _app.
    import hmac
    import json as _json
    from fastapi import FastAPI
    from .state import shared_state

    # The handler's annotation is resolved by the real FastAPI in the MODULE
    # globals (get_typed_signature), so `Request` must be a module-level name
    # there: the real class once the real fastapi is the one that is loaded
    # (a unit-suite stub fastapi has no Request class -> leave None).
    globals()["Request"] = _fastapi_attr("Request")

    app = FastAPI(title="AI Bot Glasses Status")

    @app.get("/api/glasses/status")
    def glasses_status():
        snap = shared_state.snapshot()
        try:
            payload = build_payload(_api_module, snap, _clock())
        except Exception:
            payload = {
                "status_line": "status unavailable",
                "server": {"up": False, "players": []},
                "bots": [],
                "alerts": [],
                "age_s": None,
                "inventory_ok": False,
            }
        return _response_cls()(payload)

    def _deny(status_code, body):
        return _response_cls()(body, status_code=status_code)

    def _send(bot, text):
        """Run system_chat then inject_chat in a worker thread, bounded."""
        import threading as _th
        box = {"ok": False}

        def _run():
            try:
                api = _api_module
                api.system_chat(bot, f"[glasses] {text}", "gold")
                api.inject_chat(bot, "glasses", text)
                box["ok"] = True
            except Exception:
                box["ok"] = False

        t = _th.Thread(target=_run, name="glasses-command", daemon=True)
        t.start()
        t.join(max(0.0, COMMAND_BOUND_S))
        return box["ok"] and not t.is_alive()

    @app.post("/api/glasses/command")
    async def glasses_command(request: Request):
        # The annotation must resolve, in the *module* globals where the real
        # FastAPI evaluates it (get_typed_signature), to starlette's Request
        # class -- an unresolved string is read as a required query parameter
        # and every POST answers 422 before this body runs (live-measure
        # send-back, 2026-01-01). Every create_app() therefore re-resolves the
        # module-level `Request` from whatever real fastapi is loaded then.
        try:
            # 1. config: an unset key fails closed, never an auth loop
            key = os.environ.get(COMMAND_ENV_KEY) or ""
            if not key:
                return _deny(503, {"ok": False, "status": "not_configured"})
            # 2. auth BEFORE the body is read (constant-time compare)
            hdr = ""
            try:
                hdr = request.headers.get("Authorization") or \
                    request.headers.get("authorization") or ""
            except Exception:
                hdr = ""
            token = ""
            if hdr[:7].lower() == "bearer ":
                token = hdr[7:].strip()
            if not token or not hmac.compare_digest(
                    token.encode("utf-8"), key.encode("utf-8")):
                return _deny(401, {"ok": False, "status": "unauthorized"})
            # 3. body: an object with a string bot and text
            try:
                raw = await request.body()
            except Exception:
                return _deny(400, {"ok": False, "status": "bad_request",
                                   "error": "unreadable body"})
            try:
                data = _json.loads(raw)
            except Exception:
                return _deny(400, {"ok": False, "status": "bad_request",
                                   "error": "body is not json"})
            if not isinstance(data, dict):
                return _deny(400, {"ok": False, "status": "bad_request",
                                   "error": "body must be a json object"})
            bot = data.get("bot")
            text = data.get("text")
            if not isinstance(bot, str) or not bot:
                return _deny(400, {"ok": False, "status": "bad_request",
                                   "error": "missing bot"})
            if not isinstance(text, str):
                return _deny(400, {"ok": False, "status": "bad_request",
                                   "error": "missing text"})
            text = text.strip()
            if not text:
                return _deny(400, {"ok": False, "status": "bad_request",
                                   "error": "empty text"})
            if len(text) > COMMAND_TEXT_CAP:
                return _deny(400, {"ok": False, "status": "bad_request",
                                   "error": f"text exceeds "
                                            f"{COMMAND_TEXT_CAP} characters"})
            snap = shared_state.snapshot()
            bots = (snap or {}).get("bots") or {}
            if bot not in bots:
                return _deny(400, {"ok": False, "status": "bad_request",
                                   "error": f"unknown bot '{bot}'"})
            # 4. the agent's api module must be connected
            if _api_module is None:
                return _deny(503, {"ok": False, "status": "agent_unavailable",
                                   "detail": "send unconfirmed"})
            if not await asyncio.to_thread(_send, bot, text):
                return _deny(503, {"ok": False, "status": "agent_unavailable",
                                   "detail": "send unconfirmed"})
            shared_state.push_event({
                "type": "command_sent",
                "bot": bot,
                "message": text[:120],
                "source": "glasses",
            })
            return _response_cls()({"ok": True, "status": "sent_to_planner",
                                    "bot": bot})
        except Exception:
            # never raise into the server
            return _deny(503, {"ok": False, "status": "agent_unavailable",
                               "detail": "send unconfirmed"})

    @app.api_route("/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    def not_found(rest: str):
        return _response_cls()({"detail": "Not Found"}, status_code=404)

    return app


def start_glasses(port, api_mod, agent_mod=None):
    """Start the glasses listener in a daemon thread (port 5001)."""
    global _started, _api_module
    _api_module = api_mod
    if _started:
        return None
    _started = True
    import uvicorn

    global _app
    app = _app or create_app()
    _app = app  # reused by a second start_glasses call

    def _run():
        uvicorn.run(app, host="0.0.0.0", port=port, log_level="warning")

    t = threading.Thread(target=_run, name="glasses", daemon=True)
    t.start()
    print(f"[glasses] Started on port {port}")
    return t


# ── producer-side helpers used by the observe tick ───────────────────────────

def inventory_push(last_good, last_good_ts, read_ok, inv_raw, now):
    """Return (inventory, inventory_ok, inventory_ts) for a tick push.

    The observe tick owns the last-good stripped list and the timestamp:
    - success: the new stripped list, ok True, ts = now
    - failure: the last good list or [] when none, ok False, ts unchanged
    """
    if read_ok:
        return _strip_inventory(inv_raw), True, now
    return (last_good if last_good is not None else []), False, last_good_ts


def since_update(since, prev_instruction, instruction, now):
    """Track when plan.instruction last changed (in memory only).

    Returns (since, prev_instruction). An instruction that is the same as last
    push keeps its timestamp; a change (including first non-empty) stamps now.
    """
    if instruction != prev_instruction:
        return (now if instruction else None), instruction
    return since, prev_instruction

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
compact JSON body stays under 16,384 bytes for 5 bots.
"""

from __future__ import annotations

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

_app = None            # create_app() result (the glasses FastAPI app)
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


def build_payload(api_mod, snap, now):
    """Assemble the glasses status body from a pushed snapshot + live reads.

    Never raises on mod failure: a failed live read yields server.up false and
    the previous good players list. The two live reads run concurrently and
    each is bounded to CALL_BOUND_S, so the assembly stays under 1 s.
    """
    bots_snap = (snap or {}).get("bots") or {}
    names = sorted(bots_snap)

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
        bots_out.append({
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
        })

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
    """Build the glasses FastAPI app: GET /api/glasses/status only."""
    global _app
    from fastapi import FastAPI
    from fastapi.responses import JSONResponse
    from .state import shared_state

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
        return JSONResponse(payload)

    @app.api_route("/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    def not_found(rest: str):
        return JSONResponse({"detail": "Not Found"}, status_code=404)

    _app = app
    return app


def start_glasses(port, api_mod, agent_mod=None):
    """Start the glasses listener in a daemon thread (port 5001)."""
    global _started, _api_module
    _api_module = api_mod
    if _started:
        return None
    _started = True
    import uvicorn

    app = _app or create_app()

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

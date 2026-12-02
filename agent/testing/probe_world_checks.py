#!/usr/bin/env python3
"""Live BOTH-WAYS proof of the world checks that have no block volume to build.

Lead's 4.3 ruling (12-02 12:47Z): 4.3 tests the CHECK, not the planner. For a
task that cannot be built by the RCON perfect-build probe (probe_perfect_build.py
builds clear_area/build_hut/store_in_chest), prove the check both ways on ONE
pod, one task at a time:

  DO-NOTHING  = a fresh pod, no order (or the bot displaced, for return_to_box),
                run the task's OWN world check. Must FAIL.
  PERFECT     = set the end state by RCON, then run the SAME check. Must PASS.

  store_in_chest : place a chest near the bot and put items in it.
  survive_night  : set the time past dusk, then to dawn, bot alive.
  return_to_box  : displace the bot, then teleport it onto the surface in the box.
  o1 (mined)     : read the inventory, then give the bot mining drops.

Nothing here is a bot action: the point is that the check reads the WORLD, so
building the world directly is a valid perfect end state. come_to_me is dropped
from v1, so it is not probed.

This is a diagnostic, not a scored trial: it never submits an order. Every step
is bounded and the pod is destroyed in a finally, as run_round_trip does.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import eval_world as EW  # noqa: E402
import task_suite as TS  # noqa: E402
import world_checks as WC  # noqa: E402

# A chest this far from the bot: inside the scoped read (radius + extra), so a
# placed chest is found; far enough not to be confusable with the terrain.
CHEST_OFFSET = (1, 0, 1)
CHEST_ITEMS = 16


def _anchor(world) -> tuple[int, int, int]:
    pos = EW.read_bot_position(world, world.bot_name)
    return int(pos["x"]), int(pos["y"]), int(pos["z"])


def _box_for(cx: int, cy: int, cz: int) -> dict:
    r, h = WC.CLEAR_RADIUS, WC.CLEAR_HEIGHT
    return {"box_x0": cx - r, "box_y0": cy - h, "box_z0": cz - r,
            "box_x1": cx + r, "box_y1": cy + h, "box_z1": cz + r,
            "surface_y": cy}


def _run_check(task, world, *, box=None, night_start=None,
               inventory_start=None, anchor=None) -> tuple[bool | None, str]:
    """Run the task's own world check over freshly read world state.

    Returns (ok, reason). ok is None when the world could not be read — a
    harness fault, which this diagnostic reports as such rather than a verdict.
    """
    try:
        if task.world_check == "return_to_box":
            readings = {"bot_pos": EW.read_bot_position(world, world.bot_name),
                        "box": box}
        elif task.world_check == "mined":
            readings = {"start_inventory": inventory_start,
                        "end_inventory": EW.read_inventory_counts(world)}
        elif task.world_check == "survive_night":
            readings = EW.read_night_readings(world, world.bot_name,
                                              night_start)
        else:
            x, y, z = anchor
            if task.world_check == "store_in_chest":
                readings = EW.read_chests_scoped(world, x, y, z,
                                                 extra_half_height=1)
            else:
                raise RuntimeError(f"unprobed world_check {task.world_check!r}")
        out = TS.world_state_check(task, readings)
        return bool(out.satisfied), out.reason
    except WC.WorldCheckError as exc:
        return None, f"harness fault, world not read: {exc}"


# --- DO-NOTHING SETUP -------------------------------------------------------
# Returns the readings the DO-NOTHING check needs, taken before any RCON build.

def _donothing_context(task, world):
    if task.world_check == "return_to_box":
        cx, cy, cz = _anchor(world)
        box = _box_for(cx, cy, cz)
        # The bot's REAL y (118.0), not the block-coord cy: a perfect teleport
        # to a block y of 114 would prove nothing about e3870a7's surface
        # anchoring. The run derives its box from the same read.
        # The real run builds the box from the bot's template spawn y (a FLOAT:
        # run_round_trip.py:517 `"surface_y": cy`), so keep the float, not a
        # block coordinate.
        lived_y = float(EW.read_bot_position(world, world.bot_name)["y"])
        box["surface_y"] = lived_y
        disp = EW.displace_for_return(world, x=cx, y=cy, z=cz, box=box)
        # The teleport is applied asynchronously; a single read-back can catch
        # the bot before it moved (return_to_cleared: read (0.5,118,0.5) right
        # after asking for (15,118,0)). Re-issue once if it did not land.
        if not disp.get("ok") and not disp.get("checks", {}).get("moved"):
            disp = EW.displace_for_return(world, x=cx, y=cy, z=cz, box=box)
        return {"box": box}, disp
    if task.world_check == "mined":
        return {"inventory_start": EW.read_inventory_counts(world)}, None
    if task.world_check == "survive_night":
        # Fresh pod starts at morning; a do-nothing night never reaches dusk.
        return {"night_start": EW.read_daytime(world)}, None
    # store_in_chest: fresh pod has no chest near the bot (emptyDir normal
    # terrain, and the bot has not placed one).
    return {"anchor": _anchor(world)}, None


# --- PERFECT SETUP: build the end state by RCON -----------------------------

def _build_perfect(task, world, ctx) -> tuple[dict, list[str]]:
    """Set the world to the perfect end state; return the readings context for
    the second check and the RCON commands used (for the record)."""
    cmds: list[str] = []
    if task.world_check == "store_in_chest":
        x, y, z = ctx["anchor"]
        cx, cy, cz = x + CHEST_OFFSET[0], y + CHEST_OFFSET[1], z + CHEST_OFFSET[2]
        cmds.append(f"setblock {cx} {cy} {cz} minecraft:chest replace")
        cmds.append(f"item replace block {cx} {cy} {cz} container.0 with "
                    f"minecraft:cobblestone {CHEST_ITEMS}")
        EW.rcon_commands(world, cmds)
        return {"anchor": ctx["anchor"]}, cmds
    if task.world_check == "survive_night":
        # read_night_readings takes only the START mark and reads end time and
        # health live, so: set dusk, capture the start mark, then jump to dawn
        # with the bot alive. That is the perfect survivor end state.
        cmds.append("time set 14000")          # past dusk
        EW.rcon_commands(world, cmds[-1:])
        start = EW.read_daytime(world)
        cmds.append("time set 0")              # dawn (wrap target)
        EW.rcon_commands(world, cmds[-1:])
        return {"night_start": start}, cmds
    if task.world_check == "return_to_box":
        box = ctx["box"]
        # Teleport the bot to the EXACT position the real bot was read at when
        # this check failed (lead 12-02 14:39Z), not to a point of our choosing.
        # The figure is the world check's own reading, not invented:
        # /tmp/eval-trial-logs/smoke-c6afad2-return_to_cleared/report.json
        # lines 94/147/249/303 and SMOKE-TABLE-2026-12-02.md:62 --
        # 'bot at (1.3, 114.4, 0.0) is not back in the cleared box x[-2,2]
        #  y[116,120] z[-2,2]'. That is the pre-e3870a7 verdict, so putting the
        # bot back THERE and reading our check both proves e3870a7's surface
        # anchoring and reproduces the real failure.
        #
        # Use the product's own API teleport, NOT RCON `tp <bot>`: an eval bot
        # is a player, and RCON tp by name silently did not move it (o3: both
        # cases read the displaced (15,118,0) after `tp 0.5 118 0.5`).
        cmds.append(f"POST /bot/{world.bot_name}/teleport "
                    f"{{1.3, 114.4, 0.0}}")
        EW._api_json(world, f"/bot/{world.bot_name}/teleport",
                     {"x": 1.3, "y": 114.4, "z": 0.0}, "POST")
        # Record the y the CHECK then READS, never the y we asked for: if the
        # bot cannot hold 114.4 (it falls or snaps to the block it stands on)
        # the record must show that, and it is reported as a failure of the
        # probe rather than papered over.
        pos = EW.read_bot_position(world, world.bot_name, timeout_s=60)
        # The box's surface must be the surface the bot is ACTUALLY standing on
        # (the y we just read), not the spawn y inherited from _donothing_context:
        # a bot spawned at 118 and teleported onto a 114.4 surface was graded
        # against a 117..120 band and failed for the probe's own bookkeeping
        # (rbox3, lead 15:06Z run). The real run sets surface_y from the
        # template spawn, which is this same surface for it.
        box = dict(box, surface_y=float(pos["y"]))
        return {"box": box, "asked_y": 114.4, "read_y": float(pos["y"]),
                "read_pos": pos}, cmds
    if task.world_check == "mined":
        start = ctx["inventory_start"]
        # Give the bot mining drops through the MOD's give API, the same route
        # reset_arena uses and the same units read_inventory_counts reads.
        # rcon_commands is read-only; an RCON `give` is a write and never
        # reached the bot's inventory (o1 read gained: none after 16 given).
        EW._api_json(world, f"/bot/{world.bot_name}/give",
                     {"items": [{"item_id": "minecraft:cobblestone",
                                 "count": WC.MINE_MIN}]}, "POST")
        cmds.append(f"POST /bot/{world.bot_name}/give cobblestone x{WC.MINE_MIN}")
        return {"inventory_start": start}, cmds
    raise RuntimeError(f"unprobed world_check {task.world_check!r}")


def _safe_position(world) -> dict | None:
    try:
        return EW.read_bot_position(world, world.bot_name, timeout_s=30)
    except Exception as exc:
        return {"read_error": f"{type(exc).__name__}: {exc}"}


def _safe_inventory(world) -> dict | None:
    try:
        return EW.read_inventory_counts(world)
    except Exception as exc:
        return {"read_error": f"{type(exc).__name__}: {exc}"}


def probe_one(task, *, seed: int, agent_digest: str) -> dict:
    name = f"probe-wc-{task.name}-{int(time.time())}"
    rec: dict = {"task": task.name, "world_check": task.world_check,
                 "pod": None, "cases": [], "error": None}
    world = EW.create_eval_world(name, "Evaluator", seed=seed,
                                 agent_digest=agent_digest)
    rec["pod"] = world.pod_name
    try:
        # Wait for every container ready before reading: a fresh pod's agent
        # API on :3100 is not listening until boot completes, so an early
        # read_bot_position fails with "connection refused". run_round_trip
        # gets this via measure_boot; the probe must wait explicitly.
        rec["booted"] = EW.wait_booted(world, timeout_s=900)
        if not rec["booted"]:
            rec["error"] = "pod did not reach all-containers-ready within 900s"
            return rec
        # Containers-ready is NOT bot-spawned: the eval bot registers a little
        # later, and a bot-reading task (survive_night, o1) that reads too early
        # gets "Bot not found". Gate on the bot answering read_bot_position
        # (which polls) before touching any check, so "late" waits and "absent"
        # fails as an explicit harness fault instead of mid-check.
        try:
            EW.read_bot_position(world, world.bot_name, timeout_s=240)
        except EW.WorldReadingError as exc:
            rec["error"] = f"bot never became readable: {exc}"
            return rec
        ctx, disp = _donothing_context(task, world)
        if disp is not None:
            rec["displacement"] = disp
            ctx["displacement"] = disp
            if not disp.get("ok"):
                rec["cases"].append({"case": "do_nothing", "ok": None,
                                     "reason": "bot could not be moved outside "
                                               "the box before the check"})
                return rec
        ok, reason = _run_check(task, world, box=ctx.get("box"),
                                night_start=ctx.get("night_start"),
                                inventory_start=ctx.get("inventory_start"),
                                anchor=ctx.get("anchor"))
        rec["do_nothing_position"] = _safe_position(world)
        rec["do_nothing_inventory"] = _safe_inventory(world)
        rec["cases"].append({"case": "do_nothing", "ok": ok, "reason": reason,
                             "must": False})

        ctx2, cmds = _build_perfect(task, world, ctx)
        rec["perfect_commands"] = cmds
        ok2, reason2 = _run_check(task, world, box=ctx2.get("box"),
                                  night_start=ctx2.get("night_start"),
                                  inventory_start=ctx2.get("inventory_start"),
                                  anchor=ctx2.get("anchor"))
        # End state, kept so a check fix can be re-graded host-side from this
        # record without re-running the pod (lead 14:32Z condition 3).
        rec["perfect_position"] = _safe_position(world)
        rec["perfect_inventory"] = _safe_inventory(world)
        rec["perfect_box"] = ctx2.get("box")
        if ctx2.get("read_y") is not None:
            rec["perfect_asked_y"] = ctx2.get("asked_y")
            rec["perfect_read_y"] = ctx2.get("read_y")
            rec["perfect_read_pos"] = ctx2.get("read_pos")
        rec["cases"].append({"case": "perfect", "ok": ok2, "reason": reason2,
                             "must": True})
    except Exception as exc:  # a broken probe is reported, not swallowed
        rec["error"] = f"{type(exc).__name__}: {exc}"
        rec["traceback"] = traceback.format_exc()[-1500:]
    finally:
        try:
            EW.destroy_eval_world(world)
        except Exception as exc:  # teardown must not hide the result
            rec["teardown_error"] = f"{type(exc).__name__}: {exc}"
    return rec


def _verdict(rec: dict) -> str:
    if rec.get("error"):
        return "ERROR"
    dn = next((c for c in rec["cases"] if c["case"] == "do_nothing"), None)
    pf = next((c for c in rec["cases"] if c["case"] == "perfect"), None)
    if not dn or not pf:
        return "INCOMPLETE"
    if dn["ok"] is None or pf["ok"] is None:
        return "UNREAD"        # a check could not read the world: harness fault
    if dn["ok"] is False and pf["ok"] is True:
        return "BOTH-WAYS"
    return "BAD"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--trial", default="probe-wc")
    ap.add_argument("--only", default="",
                    help="comma-separated task names (default: all four)")
    ap.add_argument("--seed", type=int, default=20261130)
    ap.add_argument("--agent-digest", default="",
                    help="pinned agent image digest for the eval pod")
    ap.add_argument("--report-dir", default="")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    import shutil
    if not shutil.which("kubectl"):
        ap.error("kubectl not on PATH; run with PATH=/tmp/evalbin:$PATH")

    names = [t.strip() for t in args.only.split(",") if t.strip()]
    probed = {"store_in_chest", "survive_night", "return_to_box", "mined"}
    tasks = [t for t in TS.TASKS if t.world_check in probed]
    if names:
        by_name = {t.name: t for t in tasks}
        unknown = [n for n in names if n not in by_name]
        if unknown:
            ap.error(f"--only names unprobed task(s) {unknown}; probed: "
                     f"{sorted(by_name)}")
        tasks = [by_name[n] for n in names]

    report_dir = args.report_dir or f"/tmp/{args.trial}"
    os.makedirs(report_dir, exist_ok=True)
    records = []
    # ONE POD AT A TIME (lead's gate): each task gets its own pod, created and
    # destroyed before the next starts.
    for task in tasks:
        print(f"[{task.name}] probing (do-nothing then perfect)...", flush=True)
        rec = probe_one(task, seed=args.seed, agent_digest=args.agent_digest)
        rec["verdict"] = _verdict(rec)
        records.append(rec)
        with open(os.path.join(report_dir, f"{task.name}.json"), "w") as fh:
            json.dump(rec, fh, indent=2)
        print(f"[{task.name}] {rec['verdict']}", flush=True)

    table = [{"task": r["task"], "verdict": r["verdict"],
              "do_nothing": next((c for c in r["cases"] if c["case"] == "do_nothing"), None),
              "perfect": next((c for c in r["cases"] if c["case"] == "perfect"), None),
              "error": r.get("error")} for r in records]
    with open(os.path.join(report_dir, "table.json"), "w") as fh:
        json.dump(table, fh, indent=2)
    if args.json:
        print(json.dumps(table, indent=2))
    bad = [r for r in table if r["verdict"] != "BOTH-WAYS"]
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())

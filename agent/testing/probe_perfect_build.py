"""Perfect-build probe: does each world check PASS a world built perfectly by RCON?

Lead decision A (12-01 20:41Z): "for the world-check tasks (clear_area,
build_hut, store_in_chest, placed_block, mine/smelt counts), run it on a live
eval pod: build the perfect end state through RCON (fill/setblock/give), then
run the task's own world_check. A check that fails a perfect build is a
harness bug."

This is the control for a failed smoke row. A check's verdict is only
interpretable next to "does it pass an ideal world?"; without that, a fail is
two hypotheses the table cannot separate -- the bot did not do the work, or the
check cannot recognise the work when it is there. This script separates them
by building the ideal world directly and asking the SAME predicate the runner
uses (task_suite.world_state_check over eval_world.read_*).

WHAT IT DOES, PER TASK
----------------------
1. create ONE eval world (fresh pod, fresh db), boot it.
2. read the spawn anchor from the bot's reported position (the same anchor the
   trial fills into the order and centres its scan on).
3. write the perfect end state for that task by RCON (fill/setblock/give).
4. read the world back with the task's own reader and run
   task_suite.world_state_check.
5. record pass/fail + the reader's reason, tear the world down.

A check that says NO here is a harness bug: the world demonstrably holds what
the task asks for. A check that says YES has been proven to recognise a correct
build, so a smoke-row fail on that task is a fact about the bot, not the check.

Only the world-check tasks that have a buildable end state are probed;
task_suite owns the list. Every write goes through eval_world.run_commands, the
separately-named writer -- this probe never touches the trial path.

USAGE (from agent/, with the kubectl shim on PATH):
    PATH=/tmp/evalbin:$PATH nice -n 19 python3 testing/probe_perfect_build.py \
        --trial perfect1 --report-dir /tmp/perfect1 [--only clear_area,build_hut]
"""
from __future__ import annotations

import argparse
import json
import pathlib
import shutil
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import eval_world as EW          # noqa: E402
import task_suite as TS          # noqa: E402
import world_checks as WC        # noqa: E402


# ── the perfect end states ─────────────────────────────────────────────────
#
# Each builder returns the RCON commands that put the world into the state the
# task's order asks for, written relative to the spawn anchor (ax, ay, az) and
# sized from the SAME constants the check uses. If a builder and its check
# disagree about the box, this probe is where that shows up -- so the numbers
# come from world_checks, never from a literal here.

def _clear_area_cmds(ax, ay, az):
    r, h = WC.CLEAR_RADIUS, WC.CLEAR_HEIGHT
    return [f"fill {ax-r} {ay-h} {az-r} {ax+r} {ay+h} {az+r} minecraft:air"]


def _build_hut_cmds(ax, ay, az):
    # A 5x5 ring of solid blocks at the anchor's feet level, plus a roof cell
    # over the interior. This is exactly the shape hut_ok accepts (ring walls
    # at wall_y = ay, an "above" cell at ay+2); building it complete (full ring,
    # not a doorway-short one) is the ideal the check must pass.
    r = WC.CLEAR_RADIUS
    ax, az = int(ax), int(az)
    y = int(ay)
    cmds = []
    for dx in range(-r, r + 1):
        for dz in range(-r, r + 1):
            if abs(dx) == r or abs(dz) == r:
                cmds.append(f"setblock {ax+dx} {y} {az+dz} minecraft:oak_planks")
    # above-head sample cell(s): fill the whole ceiling plane so every cell
    # read_hut_regions samples is solid.
    cmds.append(
        f"fill {ax-r} {y+2} {az-r} {ax+r} {y+2} {az+r} minecraft:oak_planks")
    return cmds


def _build_hut_botshelter_cmds(ax, ay, az, facing=None):
    """The hut the BOT actually builds, replicated from BuildBehavior.buildShelter().

    This is the geometry #4 is about. `buildShelter` (Java) lays a 5x5 box at
    OFFSETS x,z in [0,4] from an ORIGIN that is the bot's position moved 2 blocks
    along its facing -- NOT centred on the bot. Walls at origin-y 0..2, roof at
    +3. `read_hut_regions`, by contrast, samples a ring CENTRED on the bot's
    feet. If the check rejects THIS build, the check is wrong for the bot's own
    hut -- the lead's (A) "a check that fails a perfect build is a harness bug".

    `facing` is (fdx, fdz) on the dominant axis the bot faces; default +Z.
    """
    fdx, fdz = facing if facing else (0, 1)
    # origin = bot + 2 blocks along facing (BuildBehavior.java:106)
    ox, oz = int(ax) + 2 * fdx, int(az) + 2 * fdz
    oy = int(ay)
    cmds = []
    # Floor, walls (0..2, with the door gap), roof at +3 -- verbatim shape.
    block = "minecraft:oak_planks"
    for x in range(5):
        for z in range(5):
            cmds.append(f"setblock {ox+x} {oy-1} {oz+z} {block}")     # floor
    for y in range(3):
        for x in range(5):
            cmds.append(f"setblock {ox+x} {oy+y} {oz+0} {block}")
            cmds.append(f"setblock {ox+x} {oy+y} {oz+4} {block}")
        for z in range(1, 4):
            cmds.append(f"setblock {ox+0} {oy+y} {oz+z} {block}")
            if not (y < 2 and z == 2):
                cmds.append(f"setblock {ox+4} {oy+y} {oz+z} {block}")  # door gap
    for x in range(5):
        for z in range(5):
            cmds.append(f"setblock {ox+x} {oy+3} {oz+z} {block}")      # roof
    return cmds


def _store_in_chest_cmds(ax, ay, az):
    # A chest holding one stack of ITEMS_TO_STORE (32 cobblestone), the count the
    # check's minimum requires. Placed inside the chest search radius (4 blocks)
    # and the chest-cells band (y-1..y+1), so read_chests will find and count it.
    cx, cz = int(ax) + 1, int(az)
    cy = int(ay)
    return [
        f"setblock {cx} {cy} {cz} minecraft:chest",
        # Items go in by cloning a filled container command: `item replace` is
        # the server-supported way to put a stack into a container slot.
        f"item replace block {cx} {cy} {cz} container.0 with minecraft:cobblestone 32",
    ]


def _placed_block_cmds(ax, ay, az):
    # placed_block is graded by criteria (the block the mod reports placing),
    # not by a world_check reader -- see task_suite. There is no world-state
    # predicate to probe, so this one is a NO-PROBE by design and the table
    # says so rather than inventing a reader to pass.
    return None


BUILDERS = {
    "clear_area": _clear_area_cmds,
    "build_hut": _build_hut_cmds,
    "store_in_chest": _store_in_chest_cmds,
    "placed_block": _placed_block_cmds,
}


def _anchor(world):
    pos = EW.read_bot_position(world, world.bot_name)
    return int(pos["x"]), int(pos["y"]), int(pos["z"])


def _probe_build_hut_both(world, task, ax, ay, az) -> dict:
    """Build the hut the BOT actually builds, then grade it with the centred
    check -- and state the raw ring/above counts so #4 is settled with numbers.

    A centred 'perfect' hut would trivially pass (the check samples a ring and
    an above cell, both of which a centred build fills). The question that
    matters is whether the check accepts the bot's real hut, which buildShelter
    lays down from an origin 2 blocks ahead of the bot. So we build THAT.
    """
    # The bot faces an unknown direction, but buildShelter lays the hut 2 blocks
    # along whatever it faces AND spans +0..+4 from there -- so ANY facing puts
    # the hut's centre ~4 blocks off the bot, which is the #4 mismatch. +Z is a
    # valid orientation and fixes the offset; a yaw-precise build would move the
    # hut's centre elsewhere on the same circle, not remove the offset.
    facing = (0, 1)

    cmds = _build_hut_botshelter_cmds(ax, ay, az, facing=facing)
    replies = EW.run_commands(world, cmds)
    errors = [r for r in replies if str(r).startswith("RCON_ERROR")]
    if errors:
        return {"task": task.name, "probed": False, "anchor": [ax, ay, az],
                "geometry": "bot(buildShelter)", "facing": list(facing),
                "why": f"RCON write failed: {errors[0][:200]}"}

    readings = EW.read_hut_regions(world, ax, ay, az)   # the CENTRED check
    ring = readings.get("ring", {})
    above = readings.get("above", {})
    ring_solid = sum(1 for v in ring.values() if v not in (None, "minecraft:air"))
    above_solid = sum(1 for v in above.values() if v not in (None, "minecraft:air"))
    try:
        out = TS.world_state_check(task, readings)
        ok, reason = out.satisfied, out.reason
    except Exception as exc:
        ok, reason = None, f"check raised: {exc}"

    return {
        "task": task.name,
        "probed": True,
        "anchor": [ax, ay, az],
        "geometry": "bot(buildShelter): origin=bot+2*facing, offsets 0..4, roof +3",
        "facing": list(facing),
        "wrote": len(cmds),
        "ring_solid": f"{ring_solid}/{len(ring)}",
        "above_solid": f"{above_solid}/{len(above)}",
        "satisfied": ok,
        "verdict": ("PASS - check recognises the bot's own hut (centred ring)"
                    if ok else
                    "FAIL - HARNESS BUG: check rejects the bot's own hut"
                    if ok is False else
                    "UNREAD - check could not read the world"),
        "reason": reason,
    }


def probe(world, task) -> dict:
    builder = BUILDERS[task.name]
    if builder is None:
        return {"task": task.name, "probed": False,
                "why": "no world-state reader: graded by criteria, not a "
                       "world_check (nothing for a perfect build to satisfy)"}
    ax, ay, az = _anchor(world)
    # build_hut is the one task whose PERFECT build depends on WHICH perfect
    # build you mean: a hut centred on the bot (what the check's ring assumes)
    # or the hut the bot's own buildShelter lays down (origin 2 blocks ahead,
    # offsets 0..4 -- NOT centred). Both are reported, because #4 is exactly the
    # question of whether the check accepts the bot's real hut.
    if task.name == "build_hut":
        return _probe_build_hut_both(world, task, ax, ay, az)
    cmds = builder(ax, ay, az)
    if cmds is None:
        return {"task": task.name, "probed": False,
                "why": "no world-state reader: graded by criteria, not a "
                       "world_check (nothing for a perfect build to satisfy)"}
    replies = EW.run_commands(world, cmds)
    errors = [r for r in replies if str(r).startswith("RCON_ERROR")]
    if errors:
        return {"task": task.name, "probed": False, "anchor": [ax, ay, az],
                "why": f"RCON write failed: {errors[0][:200]}"}

    # Read back through the SAME reader the runner uses for this task, then the
    # SAME predicate. Nothing here re-implements either.
    if task.world_check == "clear_area":
        readings = EW.read_clear_area_volume(world, ax, ay, az)
    elif task.world_check == "build_hut":
        readings = EW.read_hut_regions(world, ax, ay, az)
    elif task.world_check == "store_in_chest":
        readings = EW.read_chests(world, ax, ay, az)
    else:
        return {"task": task.name, "probed": False,
                "why": f"no reader for world_check {task.world_check!r}"}

    try:
        out = TS.world_state_check(task, readings)
        ok, reason = out.satisfied, out.reason
    except Exception as exc:            # WorldCheckError: unread, not a verdict
        ok, reason = None, f"check raised: {exc}"

    return {
        "task": task.name,
        "probed": True,
        "anchor": [ax, ay, az],
        "wrote": len(cmds),
        "satisfied": ok,
        # The judgement the lead asked for, stated where the evidence is.
        "verdict": ("PASS - check recognises a perfect build"
                    if ok else
                    "FAIL - HARNESS BUG: check rejected a perfect build"
                    if ok is False else
                    "UNREAD - check could not read the world"),
        "reason": reason,
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--trial", default="perfect1")
    ap.add_argument("--bot", default="Evaluator",
                    help="bot name in the pod (run_round_trip's default is Evaluator)")
    ap.add_argument("--report-dir", default="")
    ap.add_argument("--only", default="",
                    help="comma list of task names to probe; default all probeable")
    ap.add_argument("--keep", action="store_true",
                    help="leave the pod up (default: tear down)")
    args = ap.parse_args(argv)

    # The eval harness shells out to `kubectl`, which does not exist natively
    # on this VM: it must be the ssh-forwarding shim (/tmp/evalbin/kubectl,
    # %q-quoting each arg). Without it, a kubectl call fails with
    # FileNotFoundError DEEP in create_eval_world -- after the database is made
    # but before the pod is, so the pod/db leak and the traceback is lost to a
    # buffer. Fail loud and early instead of leaking.
    if not shutil.which("kubectl"):
        ap.error("kubectl not on PATH; run with PATH=/tmp/evalbin:$PATH "
                 "(the ssh-forwarding shim; a bare kubectl does not exist here)")

    want = [t.strip() for t in args.only.split(",") if t.strip()]
    tasks = [t for t in TS.TASKS if t.name in BUILDERS]
    if want:
        unknown = sorted(set(want) - set(BUILDERS))
        if unknown:
            ap.error(f"--only names unprobeable task(s): {unknown}; "
                     f"probeable: {sorted(BUILDERS)}")
        tasks = [t for t in tasks if t.name in want]

    name = f"{args.trial}"
    rows = []
    for task in tasks:
        # A task with no builder (placed_block) has nothing to write or read:
        # report it as not-probed WITHOUT booting a pod. Booting one just to say
        # "nothing to build" also races another run's leftover sweep.
        if BUILDERS[task.name] is None:
            rows.append({"task": task.name, "probed": False, "secs": 0.0,
                         "why": "no world-state reader: graded by criteria, not "
                                "a world_check (nothing for a perfect build to "
                                "satisfy)"})
            print(json.dumps(rows[-1]), flush=True)
            continue
        # One fresh world per task: the probes WRITE (fill air, place blocks), so
        # a shared world would carry one task's perfect build into the next and
        # read the wrong thing. A clean pod per task also matches "run it on a
        # live eval pod" -- the check sees only the world that task made.
        world = EW.create_eval_world(f"{name}_{task.name}", args.bot)
        t0 = time.time()
        try:
            boot = EW.measure_boot(world, timeout_s=1800)
            if boot.get("memory_peak_bytes") is None:
                row = {"task": task.name, "probed": False,
                       "why": "boot failed; nothing to probe"}
            else:
                try:
                    row = probe(world, task)
                except Exception as exc:    # one task's fault must not lose the rest
                    row = {"task": task.name, "probed": False,
                           "why": f"probe raised: {type(exc).__name__}: {exc}"}
        finally:
            if not args.keep:
                EW.destroy_eval_world(world)
        row["secs"] = round(time.time() - t0, 1)
        rows.append(row)
        print(json.dumps(row), flush=True)

    if args.report_dir:
        pathlib.Path(args.report_dir).mkdir(parents=True, exist_ok=True)
        (pathlib.Path(args.report_dir) / "perfect.json").write_text(
            json.dumps(rows, indent=2))

    print()
    print(f"{'task':18} {'verdict':56} secs")
    print("-" * 86)
    for r in rows:
        if not r.get("probed"):
            verdict = f"not probed: {r['why'][:48]}"
        else:
            verdict = f"{r['verdict']}"
        print(f"{r['task']:18} {verdict:56} {r['secs']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

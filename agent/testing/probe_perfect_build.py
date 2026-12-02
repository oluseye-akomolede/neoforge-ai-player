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

WHAT IT DOES, PER TASK (lead 12-01 22:48Z: prove EVERY check BOTH ways)
-----------------------------------------------------------------------
1. create ONE eval world (fresh pod, fresh db), boot it.
2. read the spawn anchor from the bot's reported position (the same anchor the
   trial fills into the order and centres its scan on).
3. DO-NOTHING baseline FIRST, before any write: read the untouched start state
   with the task's own reader and run its check. It MUST FAIL. A check that
   PASSES an untouched world is trivially satisfiable (the 4.6 free-pass class)
   and is a harness bug -- the bot could pass without doing anything.
4. write the perfect end state for that task by RCON (fill/setblock/give), read
   it back and run the SAME check. It MUST PASS. A check that says NO here is a
   harness bug: the world demonstrably holds what the task asks for.
5. build_hut gets a THIRD case: a PARTIAL build (two walls) that MUST FAIL, so
   re-anchoring the read cannot make the check accept "anything ring-shaped".
6. record each case's verdict + the reader's reason, tear the world down.

A task passes the probe only when ALL its cases hold: do-nothing FAILS,
perfect PASSES (and, for build_hut, partial FAILS). Then a smoke-row result on
that task is a fact about the bot, not the check.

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

def _clear_area_cmds(ax, ay, az, bot=None):
    r, h = WC.CLEAR_RADIUS, WC.CLEAR_HEIGHT
    return [f"fill {ax-r} {ay-h} {az-r} {ax+r} {ay+h} {az+r} minecraft:air"]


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


def _store_in_chest_cmds(ax, ay, az, bot=None):
    # A chest holding one stack of ITEMS_TO_STORE (32 cobblestone). Place it
    # CLEARLY inside the search band: read_chests scans x,z in ±4 and y in
    # cy-1..cy+1, so (ax+1, ay, az) is a covered cell and NOT the bot's own feet.
    #
    # (4.7) The old builder put the chest and its contents in ONE batch. Two
    # things stood between a perfect build and a readable chest:
    #   * item-replace-into-a-just-setblocked-chest: the block entity is not
    #     committed within the same tick, so `item replace` no-ops.
    #   * standing on the anchor: a chest cannot be placed in a cell the player
    #     occupies, so any cell under the bot's feet fails setblock silently.
    # Fix both: clear space first, place the chest in a SEPARATE round from the
    # items, and teleport the bot OFF the anchor before the setblock. Returns a
    # list of ROUNDS (each a command list) that the caller runs one at a time,
    # so the setblock lands before the item replace and the teleport.
    bx, by, bz = int(ax), int(ay), int(az)
    cx, cy, cz = bx + 1, by, bz
    place_space = [f"fill {cx-1} {cy} {cz-1} {cx+1} {cy+1} {cz+1} minecraft:air"]
    setblock = [f"setblock {cx} {cy} {cz} minecraft:chest"]
    fill_items = [
        f"item replace block {cx} {cy} {cz} container.0 with "
        f"minecraft:cobblestone {STORE_ITEMS}"]
    # Move the bot off the anchor so the setblock cell is free; +3 z is well
    # inside the ±4 search band's outer edge, so the bot is near but not on it.
    teleport = [f"tp {bot} {bx} {by} {bz+3}"] if bot else []
    return [place_space, setblock, fill_items, teleport]


# One stack; matches world_checks.STORE_MIN so a single stack meets the minimum.
STORE_ITEMS = 32


def _placed_block_cmds(ax, ay, az, bot=None):
    # placed_block is graded by criteria (the block the mod reports placing),
    # not by a world_check reader -- see task_suite. There is no world-state
    # predicate to probe, so this one is a NO-PROBE by design and the table
    # says so rather than inventing a reader to pass.
    return None


BUILDERS = {
    "clear_area": _clear_area_cmds,
    # build_hut is special-handled in probe() (_probe_build_hut, three cases:
    # do-nothing FAIL, partial FAIL, full PASS). This entry is just the
    # presence marker BUILDERS uses to list it as probeable.
    "build_hut": True,
    "store_in_chest": _store_in_chest_cmds,
    "placed_block": _placed_block_cmds,
}


def _anchor(world):
    pos = EW.read_bot_position(world, world.bot_name)
    return int(pos["x"]), int(pos["y"]), int(pos["z"])


def _reader_for(task, world, ax, ay, az):
    """The SAME reader the runner uses for this task. None => no world reader."""
    if task.world_check == "clear_area":
        return EW.read_clear_area_volume(world, ax, ay, az)
    if task.world_check == "build_hut":
        return EW.read_hut_regions(world, ax, ay, az)
    if task.world_check == "store_in_chest":
        return EW.read_chests(world, ax, ay, az)
    return None


def _grade(task, readings):
    """Run the task's own check over a reader's output. Returns (ok, reason).

    ok is True / False / None; None means the check could not read the world
    (WorldCheckError) -- an UNREAD, never a verdict either way.
    """
    try:
        out = TS.world_state_check(task, readings)
        return out.satisfied, out.reason
    except Exception as exc:            # WorldCheckError: unread, not a verdict
        return None, f"check raised: {exc}"


def _grade_do_nothing(task, readings):
    """The DO-NOTHING grade. An untouched world has done nothing, so the task
    must be unsatisfied -- and that is TRUE by construction, not a guess.

    The one case where `world_state_check` raises on an untouched world is
    store_in_chest: `read_chests` finds no chest and `chest_stored_ok` raises
    "no chest contents were read". On a TRIAL that raise is right (a bot whose
    chest could not be read is UNREAD, not a failure). But in the DO-NOTHING
    probe there is no bot and no chest because the start state is untouched --
    "no chest" IS the world truth, so the do-nothing verdict is FAIL (nothing
    stored), not UNREAD. Only a *trial-time* unreadable chest stays UNREAD.
    """
    items = (readings or {}).get("items_per_chest")
    try:
        out = TS.world_state_check(task, readings)
        return out.satisfied, out.reason
    except Exception as exc:
        # No chest read on the start state == nothing stored == correct FAIL.
        if items is not None and not items:
            return False, f"do-nothing: no chest in the start state ({exc})"
        return None, f"check raised: {exc}"


def _case(name, ok, reason, must):
    """One must-pass / must-fail case. `must` is True or False."""
    if ok is None:
        verdict = "UNREAD"
        held = False
    else:
        verdict = "PASS" if ok else "FAIL"
        held = (ok == must)
    return {"case": name, "must": "pass" if must else "fail",
            "observed": verdict, "reason": reason, "held": held}


def _partial_hut_cmds(ax, ay, az, facing=None):
    """Two walls of the bot's hut (not all four): the partial build the lead
    says must FAIL. Same origin/geometry as the full build, but only the
    -X and +X side walls (z fixed at the two rim columns), leaving two open.
    Re-anchoring must not make two walls pass as a hut."""
    fdx, fdz = facing if facing else (0, 1)
    ox, oz = int(ax) + 2 * fdx, int(az) + 2 * fdz
    oy = int(ay)
    block = "minecraft:oak_planks"
    cmds = []
    # Two opposing walls only (the two long sides), 3 blocks high, full span.
    for y in range(3):
        for x in range(5):
            cmds.append(f"setblock {ox+x} {oy+y} {oz+0} {block}")
            cmds.append(f"setblock {ox+x} {oy+y} {oz+4} {block}")
    return cmds


def _run_rounds(world, spec):
    """Run a builder's output, one RCON round per element of a list-of-lists.

    A builder returns either a flat command list (one round, run as authored) or
    a list of rounds (each its own rcon_commands batch, run in order) when the
    write needs a tick to commit between steps -- store_in_chest needs the chest's
    block entity to exist before `item replace` targets it (4.7). Returns the
    first RCON_ERROR string seen, or None.
    """
    rounds = spec if spec and isinstance(spec[0], list) else [spec]
    for cmds in rounds:
        if not cmds:
            continue
        for r in EW.run_commands(world, cmds):
            if str(r).startswith("RCON_ERROR"):
                return str(r)[:200]
    return None


def _probe_build_hut(world, task, ax, ay, az) -> dict:
    """build_hut needs THREE cases (lead 22:48Z), because #4 re-anchored the read:
    do-nothing FAILS, the full bot-faithful hut PASSES, and a two-wall partial
    FAILS (so the fix cannot have loosened the check into "any ring passes").
    """
    # The bot faces an unknown direction, but buildShelter lays the hut 2 blocks
    # along whatever it faces AND spans +0..+4 from there -- so ANY facing puts
    # the hut's centre ~4 blocks off the bot, which is the #4 mismatch. +Z is a
    # valid orientation and fixes the offset; a yaw-precise build would move the
    # hut's centre elsewhere on the same circle, not remove the offset.
    facing = (0, 1)
    cases = []

    # (1) DO-NOTHING: the untouched start state must FAIL.
    ok, reason = _grade_do_nothing(task, _reader_for(task, world, ax, ay, az))
    cases.append(_case("do_nothing", ok, reason, must=False))

    # (2) PARTIAL (two walls) must FAIL. Written first so it never sits over the
    # full hut; the full build overwrites it in case (3).
    err = _run_rounds(world, _partial_hut_cmds(ax, ay, az, facing=facing))
    if err:
        return {"task": task.name, "probed": False, "anchor": [ax, ay, az],
                "geometry": "bot(buildShelter) partial", "facing": list(facing),
                "cases": cases, "why": f"RCON write failed (partial): {err}"}
    ok, reason = _grade(task, _reader_for(task, world, ax, ay, az))
    cases.append(_case("partial_two_walls", ok, reason, must=False))

    # (3) PERFECT (full bot-faithful hut) must PASS.
    err = _run_rounds(world, _build_hut_botshelter_cmds(ax, ay, az, facing=facing))
    if err:
        return {"task": task.name, "probed": False, "anchor": [ax, ay, az],
                "geometry": "bot(buildShelter) full", "facing": list(facing),
                "cases": cases, "why": f"RCON write failed (full): {err}"}
    readings = _reader_for(task, world, ax, ay, az)
    # Diagnose from the SAME region the check reads. `read_hut_regions` returns
    # {"region": {cell: block}}, so the old `ring`/`above` keys no longer exist
    # (they read 0/0 and hid whether the build wrote anything). Report two
    # counts that make a false pass visible: total solid in the whole region,
    # and solid INSIDE the builder's own hut footprint. If the footprint count
    # is high but the check also passes the untouched world, the ring the check
    # found is somewhere else (the far-corner false ring) -- exactly the case
    # this diagnostic must expose.
    region = readings.get("region", {}) or {}
    fdx, fdz = facing
    ox, oz = ax + WC.HUT_STANDOFF * fdx, az + WC.HUT_STANDOFF * fdz
    fp = {(x, y, z)
          for x in range(ox, ox + 2 * WC.CLEAR_RADIUS + 1)
          for z in range(oz, oz + 2 * WC.CLEAR_RADIUS + 1)
          for y in range(ay, ay + WC.HUT_WALL_TOP + 1)}
    solid_all = {c for c, b in region.items() if not WC._is_air(b) if b is not None}
    solid_fp = {c for c in fp if c in region and not WC._is_air(region[c])
                and region[c] is not None}
    ok, reason = _grade(task, readings)
    cases.append(_case("perfect_full_hut", ok, reason, must=True))

    return _row(task, ax, ay, az, cases,
                extra={"geometry": "bot(buildShelter): origin=bot+2*facing, "
                                   "offsets 0..4, roof +3",
                       "facing": list(facing),
                       "region_solid": f"{len(solid_all)}/{len(region)}",
                       "footprint_solid": f"{len(solid_fp)}/{len(fp)}"})


def _row(task, ax, ay, az, cases, extra=None) -> dict:
    # "proven both ways" needs BOTH directions actually exercised: a
    # must-FAIL case and a must-PASS case. A row that ran only the do-nothing
    # (e.g. the perfect build could not be placed) has NOT proven the check --
    # and an `unread`/`why` means it could not be read, which must never be
    # dressed up as a pass. `all([])` is True, so an empty/short case list would
    # otherwise report PASS; guard the shape, not just the booleans.
    kinds = {c["case"] for c in cases}
    needs = {"do_nothing", "perfect"}
    if task.name == "build_hut":
        needs = {"do_nothing", "partial", "perfect"}
    shape_ok = needs <= kinds and all(c["held"] for c in cases)
    extra = dict(extra or {})
    unread = extra.get("unread") or extra.get("why")
    if unread or not shape_ok:
        held = False
        missing = sorted(needs - kinds)
        if unread:
            verdict = f"NOT PROVEN - UNREAD: {unread}"
        else:
            verdict = ("FAIL - HARNESS BUG: a case did not hold ("
                       + "; ".join(c["case"] for c in cases if not c["held"])
                       + (f"; missing {','.join(missing)}" if missing else "")
                       + ")")
    else:
        held = True
        verdict = "PASS - check proven both ways"
    row = {"task": task.name, "probed": True, "anchor": [ax, ay, az],
           "cases": cases, "held": held, "verdict": verdict}
    if extra:
        row.update(extra)
    return row


def _probe_store_in_chest(world, task, ax, ay, az) -> dict:
    """Place a chest with items and PROVE it before grading.

    The one-batch builder (4.7) failed because RCON round-trips do not
    guarantee a server tick between them: `setblock chest` and the
    `item replace` into it can land in the same tick, so the chest's block
    entity does not exist yet and the replace no-ops, leaving an empty chest
    that `read_chests` rightly reports as "no contents". Rather than hope a
    round boundary is a tick, this writes in steps and READS EACH STEP BACK:
    clear space, confirm air; set the chest, confirm the block is a chest;
    fill it, then poll `data get` until the Items appear (bounded). If any
    step cannot be confirmed the row is UNREAD with the reason -- never a
    silent pass.
    """
    cases = []
    ok, reason = _grade_do_nothing(task, _reader_for(task, world, ax, ay, az))
    cases.append(_case("do_nothing", ok, reason, must=False))

    bx, by, bz = int(ax), int(ay), int(az)
    cx, cy, cz = bx + 1, by, bz          # offset from the bot's anchor cell
    # 1. Free the bot from its anchor and clear the chest's 3x2x3 space, then
    #    confirm the chest cell is air (a setblock into a solid/occupied cell
    #    fails silently).
    if world.bot_name:
        EW.run_commands(world, [f"tp {world.bot_name} {bx} {by} {bz + 3}"])
    EW.run_commands(world, [f"fill {cx-1} {cy} {cz-1} {cx+1} {cy+1} {cz+1} "
                            f"minecraft:air"])
    (reply,) = EW.rcon_commands(world, [f"execute if block {cx} {cy} {cz} "
                                        f"minecraft:air"])
    if "test passed" not in reply.lower():
        return _row(task, ax, ay, az, cases,
                    extra={"unread": f"chest cell not cleared: {reply[:120]}"})
    # 2. Place the chest and CONFIRM the block entity exists.
    EW.run_commands(world, [f"setblock {cx} {cy} {cz} minecraft:chest"])
    (reply,) = EW.rcon_commands(world, [f"execute if block {cx} {cy} {cz} "
                                        f"minecraft:chest"])
    if "test passed" not in reply.lower():
        return _row(task, ax, ay, az, cases,
                    extra={"unread": f"chest not placed: {reply[:120]}"})
    # 3. Fill it, then poll `data get` until the items are readable. This is the
    #    tick the old builder raced: the block entity may take a tick to be
    #    queryable, so verify rather than assume.
    # 3. Fill it and VERIFY the items are actually readable before grading.
    #    `item replace ... container.0` proved unreliable here: a freshly
    #    setblocked chest's block entity may not resolve the container slot in
    #    the same tick, so the replace no-ops and the chest reads empty. A
    #    direct NBT `data merge` writes the Items tag itself and does not depend
    #    on slot resolution. Try the merge first, fall back to item replace, and
    #    report the real `data get` reply if neither yields readable items --
    #    never a silent pass.
    fill_cmds = [
        "data merge block {x} {y} {z} {{Items:[{{Slot:0b,id:"
        "\"minecraft:cobblestone\",Count:{n}b}}]}}".format(
            x=cx, y=cy, z=cz, n=STORE_ITEMS),
        f"item replace block {cx} {cy} {cz} container.0 "
        f"with minecraft:cobblestone {STORE_ITEMS}",
    ]
    for fc in fill_cmds:
        EW.run_commands(world, [fc])
        for _ in range(6):
            (reply,) = EW.rcon_commands(world, [f"data get block {cx} {cy} {cz} "
                                                f"Items"])
            n = WC.parse_chest_items(reply)
            if n and n >= STORE_ITEMS:
                break
            time.sleep(1.0)
        else:
            continue
        break
    else:
        return _row(task, ax, ay, az, cases,
                    extra={"unread": f"chest placed but items unreadable; "
                                     f"data get said {reply[:140]!r}"})

    readings = _reader_for(task, world, ax, ay, az)
    ok, reason = _grade(task, readings)
    cases.append(_case("perfect", ok, reason, must=True))
    return _row(task, ax, ay, az, cases, extra={"wrote": 3})


def probe(world, task) -> dict:
    ax, ay, az = _anchor(world)
    if task.name == "store_in_chest":
        return _probe_store_in_chest(world, task, ax, ay, az)
    builder = BUILDERS[task.name]
    if builder is None:
        return {"task": task.name, "probed": False, "held": None,
                "why": "no world-state reader: graded by criteria, not a "
                       "world_check (nothing for a perfect build to satisfy)"}
    if task.name == "build_hut":
        return _probe_build_hut(world, task, ax, ay, az)

    cases = []
    # (1) DO-NOTHING must FAIL: the untouched world must not already satisfy it.
    ok, reason = _grade_do_nothing(task, _reader_for(task, world, ax, ay, az))
    cases.append(_case("do_nothing", ok, reason, must=False))

    # (2) PERFECT must PASS.
    # store_in_chest's builder needs the bot's name (to teleport it off the
    # anchor before placing the chest); the other builders ignore the kwarg.
    cmds = builder(ax, ay, az, bot=world.bot_name)
    if cmds is None:
        return {"task": task.name, "probed": False, "held": None,
                "why": "no world-state reader: graded by criteria, not a "
                       "world_check (nothing for a perfect build to satisfy)"}
    err = _run_rounds(world, cmds)
    if err:
        return {"task": task.name, "probed": False, "anchor": [ax, ay, az],
                "cases": cases,
                "why": f"RCON write failed: {err}"}
    readings = _reader_for(task, world, ax, ay, az)
    if readings is None:
        return {"task": task.name, "probed": False, "anchor": [ax, ay, az],
                "cases": cases,
                "why": f"no reader for world_check {task.world_check!r}"}
    ok, reason = _grade(task, readings)
    cases.append(_case("perfect", ok, reason, must=True))

    n_wrote = (sum(len(r) for r in cmds if isinstance(r, list))
               if any(isinstance(r, list) for r in cmds) else len(cmds))
    return _row(task, ax, ay, az, cases, extra={"wrote": n_wrote})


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
        # Per-case detail so the both-ways proof is visible, not just a verdict.
        for c in r.get("cases", []):
            print(f"    {c['case']:20} must {c['must']:4} "
                  f"-> {c['observed']:6} {'OK' if c['held'] else '**BROKEN**'}"
                  f"  ({c['reason'][:60]})")
    return 0


if __name__ == "__main__":
    sys.exit(main())

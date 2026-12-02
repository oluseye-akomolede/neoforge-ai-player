"""Dump the build_hut read region in the DO-NOTHING start state, raw.

The 10:22Z probe found do-nothing, partial AND full all reporting the SAME
"16 wall block(s) in a 5x5 ring at (-5, 118, -6)". If the start world really
contains a hut-shaped ring, the hut check is scoring NATURAL TERRAIN and the
build_hut smoke verdict can never tell do-nothing from a built hut.

This boots ONE eval pod, waits for the bot, reads the spawn anchor, and dumps
the exact region `hut_ok` scores -- BEFORE writing anything. Output: per
y-layer, every solid cell as an (x,y,z)=block line, plus the ring hut_ok picks.

No bot build, no per-case budget loop: one boot, one read.
"""
import json
import pathlib
import shutil
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import eval_world as EW          # noqa: E402
import world_checks as WC        # noqa: E402


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--trial", default="dump1")
    ap.add_argument("--bot", default="Evaluator")
    ap.add_argument("--out", default="/tmp/hut_dump.json")
    args = ap.parse_args(argv)

    if not shutil.which("kubectl"):
        ap.error("kubectl not on PATH; run with PATH=/tmp/evalbin:$PATH")

    world = EW.create_eval_world(f"{args.trial}_hutdump", args.bot)
    try:
        boot = EW.measure_boot(world, timeout_s=1800)
        if boot.get("memory_peak_bytes") is None:
            print("BOOT FAILED", flush=True)
            return 1
        pos = EW.read_bot_position(world, world.bot_name)
        ax, ay, az = int(pos["x"]), int(pos["y"]), int(pos["z"])
        print(f"anchor (bot feet) = ({ax},{ay},{az})", flush=True)
        readings = EW.read_hut_regions(world, ax, ay, az)
        region = readings.get("region", {}) or {}
        print(f"region cells = {len(region)}, unread(None) = "
              f"{sum(1 for b in region.values() if b is None)}", flush=True)
        # Solid cells, grouped by y, sorted by (x,z), with their block id.
        from collections import defaultdict
        by_y = defaultdict(list)
        for (x, y, z), b in region.items():
            if b is None or WC._is_air(b):
                continue
            by_y[y].append((x, z, b))
        for y in sorted(by_y):
            cells = sorted(by_y[y])
            print(f"\n--- y={y}: {len(cells)} solid cell(s) ---", flush=True)
            for x, z, b in cells:
                print(f"  ({x},{y},{z}) = {b}", flush=True)
        # The verdict hut_ok reaches on the do-nothing world, and where.
        try:
            ok, why = WC.hut_ok(region)
            print(f"\nhut_ok(do-nothing) -> {ok}  reason: {why}", flush=True)
        except WC.WorldCheckError as e:
            print(f"\nhut_ok(do-nothing) raised: {e}", flush=True)
        pathlib.Path(args.out).write_text(json.dumps(
            {"anchor": [ax, ay, az],
             "region": {f"{k[0]},{k[1]},{k[2]}": v for k, v in region.items()}},
            indent=2))
        print(f"\nwrote {args.out}", flush=True)
    finally:
        EW.destroy_eval_world(world)
    return 0


if __name__ == "__main__":
    sys.exit(main())

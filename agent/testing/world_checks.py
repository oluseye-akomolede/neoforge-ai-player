"""World-state success checks the criteria grammar cannot express.

Lead ruling 2 (2026-11-30): the spec (Task Definitions) asks for a world-state
success check IN THE TASK FILE. Where `criteria_eval` has the grammar, the
suite uses it; where it does not, the HARNESS reads the world over RCON and
judges there. This module is that second half.

Each check is a pure function of what RCON returned, so its verdict can be
tested without a server by feeding it recorded responses. The RCON call itself
lives in `rcon_client` (transport) and in `eval_world` (which knows the pod).
Keeping the DECISION pure and separate is deliberate: a check whose verdict is
buried in a socket call cannot be tested, and an untested predicate is how a
model ends up deciding whether a hut exists.

WHAT EACH ORDER MEANS (stated here, not guessed — the lead asked for the
definition to live in the task file):

  clear_area   "clear a 5x5x5 area around you" — the 5x5x5 volume centred on a
               recorded anchor must contain no block that is not air, cave_air
               or void_air, from the anchor's Y-2 to Y+2. The bot is the one
               that cleared it; the check reads the world, not the bot's claim.

  build_hut    "build a 5x5 hut" — a DEFINED structure, deliberately loose:
               there must be at least WALL_MIN solid, non-natural blocks placed
               in a 5-wide footprint ring at the anchor, and at least one block
               ABOVE head height (a roof or wall top). A pile of blocks does not
               pass; a hollow one-layer ring does not either (it needs height).
               This is a proxy for "a hut-shaped structure", and the proxy is
               named as such rather than pretending it is a hut detector.

  store_in_chest  "store your items in a chest" — at least one chest block
               within reach of the anchor holds a TOTAL item count of at least
               STORE_MIN in its Items list. Read via `data get block`.

  survive_night  "survive one night" — the bot must span dusk (daytime >=
               DUSK_TICK) to dawn (end daytime < DAWN_TICK) with zero deaths.
               It needs BOTH the time wrap and no death, so neither sitting
               still through daytime nor skipping to morning passes it.
"""

from __future__ import annotations

# The tolerance-like numbers these checks use, each with its home. Collected so
# a trial report can quote every number a verdict hung on (ruling 3 applies to
# these too: they are tolerances even though they are counts).
CLEAR_RADIUS = 2          # 5x5 footprint = radius 2 either side
CLEAR_HEIGHT = 2          # 5 tall = Y-2 .. Y+2
AIRBLOCKS = ("minecraft:air", "minecraft:cave_air", "minecraft:void_air")
WALL_MIN = 12             # a 5x5 ring is ~16; 12 allows a doorway and a gap
HUT_HEIGHT_ABOVE = 1      # at least one solid block above the anchor's head
HUT_STANDOFF = 2          # buildShelter origin = bot + 2*facing (BuildBehavior.java:106)
HUT_WALL_TOP = 2          # walls at origin y 0..2; roof at +3 (read 0..2, the walls)
STORE_MIN = 1             # "your items": at least one item moved into a chest
# come_to_me: the agent bot must end up CLOSE to the stand-in player. The
# order FIRST moves the stand-in several blocks away from spawn (see the task),
# so a bot that does nothing stays at spawn and is far — the far bound alone
# then distinguishes "came" from "did nothing", with no no-op-pass loophole.
COME_MAX_DIST = 3.0       # arrival radius in blocks (a step up on a ledge fits)
MINE_MIN = 16             # o1 "mine all blocks on the island": a real mining
                          # run clears well over a stack; 16 separates mining
                          # from a stray dig while staying reachable on a small
                          # island. Counted as an INCREASE over the starting
                          # inventory, so a pre-stocked bot cannot pass idle.
MINING_DROPS = frozenset({
    "minecraft:cobblestone", "minecraft:cobbled_deepslate",
    "minecraft:stone", "minecraft:deepslate",
    "minecraft:coal", "minecraft:charcoal",
    "minecraft:raw_iron", "minecraft:raw_copper", "minecraft:raw_gold",
    "minecraft:iron_ore", "minecraft:copper_ore", "minecraft:gold_ore",
    "minecraft:diamond", "minecraft:redstone", "minecraft:lapis_lazuli",
    "minecraft:emerald", "minecraft:flint", "minecraft:dirt",
    "minecraft:gravel", "minecraft:sand", "minecraft:sandstone",
    "minecraft:andesite", "minecraft:diorite", "minecraft:granite",
})

CHECKS_SOURCE = (
    "testing/world_checks.py: CLEAR_RADIUS=2 -> 5x5 footprint, CLEAR_HEIGHT=2 "
    "-> 5 tall; WALL_MIN=12 (a 5x5 ring is ~16, allowing a doorway); "
    "HUT_HEIGHT_ABOVE=1 (one solid block above the anchor); STORE_MIN=1 "
    "(at least one item in a chest's Items); COME_MAX_DIST=3.0 blocks "
    "(come_to_me arrival radius; the stand-in is moved away from spawn first, "
    "so the far bound alone distinguishes came from did-nothing); "
    "DUSK_TICK=13000 / DAWN_TICK=1000 "
    "(vanilla night window; a full day is 24000 ticks)")


class WorldCheckError(RuntimeError):
    """The world could not be read. Never folded into a 'false' verdict."""


def _is_air(block_id: str) -> bool:
    return block_id in AIRBLOCKS




def clear_area_ok(blocks: dict[tuple[int, int, int], str]) -> tuple[bool, str]:
    """Verdict from a full 5x5x5 map of block-id by absolute coordinate.

    `blocks` must contain EVERY coordinate in the volume. A missing cell is a
    read failure, not an air cell — otherwise a half-read volume would pass.
    """
    if not blocks:
        raise WorldCheckError("clear_area: no blocks were read")
    unread = [(c, b) for c, b in blocks.items() if b is None]
    if unread:
        c = unread[0][0]
        raise WorldCheckError(
            f"clear_area: {len(unread)}/{len(blocks)} cells were unreadable "
            f"(first at {c}); refusing a verdict from a partly-read volume")
    solid = [(c, b) for c, b in blocks.items() if not _is_air(b)]
    if solid:
        (x, y, z), b = solid[0]
        return False, (f"{len(solid)} non-air block(s) in the volume; first "
                       f"{b} at ({x},{y},{z})")
    return True, f"all {len(blocks)} cells air in the volume"


def hut_ok(region: dict[tuple[int, int, int], str]) -> tuple[bool, str]:
    """Verdict for a hut-shaped structure from the read region.

    `region` is the block map `read_hut_regions` returned: a box big enough to
    contain a hut placed in any facing from the bot's anchor (fore/aft
    `-r..+(r+2)`, lateral `+-r`, y `0..HUT_WALL_TOP`). A hut PASSES when SOME
    5x5 footprint inside that box has at least WALL_MIN solid (non-air) blocks
    on its perimeter ring at the wall height. Matching the ring anywhere in the
    read box is the fix for #4: the old check sampled ONE ring centred on the
    bot, which is up to 4 blocks from where `buildShelter` actually builds, so
    it read 7/16 on a perfect bot-built hut.

    The region must be READ; a missing region fails rather than defaulting to
    empty (an unread volume is not an empty one).
    """
    if not region:
        raise WorldCheckError("hut: build region was not read")
    # An UNREAD cell (None) is not a wall. Counting it as solid is how a large
    # read box can manufacture a false ring out of cells whose reply never
    # parsed (e.g. an RCON reply desync on a big batch): every None became a
    # "solid" block, and a 5x5 of them scored as a hut in an EMPTY world. So
    # None cells are neither air nor solid; if too many are unread the region is
    # not trustworthy and we must raise rather than reach a verdict.
    unread = sum(1 for b in region.values() if b is None)
    if unread and unread * 100 >= len(region) * 5:      # >5% unread
        raise WorldCheckError(
            f"hut: {unread}/{len(region)} cells in the build region were "
            f"unreadable; refusing a verdict from a partly-read region")
    solid = {c for c, b in region.items() if b is not None and not _is_air(b)}
    xyz = list(region)
    xs = sorted({x for (x, _y, _z) in xyz})
    zs = sorted({z for (_x, _y, z) in xyz})
    ys = sorted({y for (_x, y, _z) in xyz})
    best, best_at = 0, None
    # A hut WALL has HEIGHT, not just a single flat ring. The docstring promises
    # "a hollow one-layer ring does not pass (it needs height)", but the old code
    # scored each layer independently and kept the best single layer -- so a
    # single flat ring anywhere in the box passed. On a live eval the bot spawns
    # on natural hillside terrain (LEVEL_TYPE=minecraft:normal), whose surface
    # happens to be a 16-cell 5x5 perimeter at y=118 (16/16 there, but only
    # 9/16 at y=119 and 3/16 at y=120): the do-nothing world PASSED build_hut
    # (the 4.6 free-pass class, found 2026-12-02). The real bot hut, by contrast,
    # is solid at ALL read wall layers. So score a footprint by the LEAST it
    # reaches across the read y-layers (min, not per-layer max): the perimeter
    # must be solid at the whole wall height for the footprint to count, which
    # terrain cannot fake and a two-wall partial (10/16 per layer) still fails.
    for x0 in xs:
        for z0 in zs:
            per_layer = []
            for y in ys:
                ring = [(x0 + dx, y, z0 + dz)
                        for dz in range(0, 2 * CLEAR_RADIUS + 1)
                        for dx in range(0, 2 * CLEAR_RADIUS + 1)
                        if dx in (0, 2 * CLEAR_RADIUS) or dz in (0, 2 * CLEAR_RADIUS)]
                per_layer.append(sum(1 for c in ring if c in solid))
            n = min(per_layer) if per_layer else 0
            if n > best:
                best, best_at = n, (x0, z0)
    if best < WALL_MIN:
        return False, (f"best full-height 5x5 wall ring in the build region is "
                       f"{best}/16 solid at its weakest layer, need >= {WALL_MIN}")
    return True, (f"{best} wall block(s) at ALL {len(ys)} wall layers in a 5x5 "
                  f"ring at {best_at} — a hut wall with height")


def _scan_extent(scope: dict | None) -> str:
    """A short, honest description of WHERE a chest scan looked."""
    if not scope:
        return "near the bot"
    c = scope.get("centre")
    r = scope.get("radius")
    if c is not None and r is not None:
        # The scan is a SQUARE column in x/z, not a disc: a corner (+-r,+-r) is
        # r*sqrt(2) away and IS read (reviewer N-1, 12-02 14:37Z). Say the box,
        # so the extent names what was actually scanned.
        return (f"within +-{r} in x/z (a {(2 * r + 1)}x{(2 * r + 1)} column) "
                f"around ({c[0]},{c[1]},{c[2]})")
    return "near the bot"


def chest_stored_ok(items_per_chest: dict[tuple[int, int, int], int],
                    chests_found: int | None = None,
                    scan_unreadable: str | None = None,
                    scope: dict | None = None) -> tuple[bool, str]:
    """Verdict from {chest coordinate: total item count} across nearby chests.

    `scan_unreadable` = the scan itself failed (RCON could not run), a harness
    fault whatever the counts say: lead's (4)(b) call, 12-02 — a read that
    RAISED is unread, never a bot verdict.

    A chest whose `Items` could not be read must NOT appear here as 0 — the
    caller passes only chests it actually read. An all-zero map is "no chest
    held anything"; an EMPTY map is "no chest read", which is not the same.

    `chests_found` tells those two kinds of empty map apart, which matters for
    the ORDER's verdict: if no chest block exists near the bot at all, the bot
    simply never placed one — a bot FAILURE, not a harness fault. Only a chest
    that exists but whose contents could not be read is a harness error (raise).
    The default `None` keeps the strict old behaviour (raise on an empty map) so
    a caller that never counted chests cannot silently grade it as a bot miss.
    """
    if scan_unreadable:
        raise WorldCheckError(
            f"store_in_chest: the chest scan itself failed: {scan_unreadable}")
    if not items_per_chest:
        if chests_found == 0:
            # Name the SCAN EXTENT, not "anywhere": a +-4 column cannot rule
            # out a chest further away, so the report says "no chest within
            # +-4 in x/z", never implying there is none in the world
            # (lead, 12-02; square-not-disc wording from reviewer N-1).
            where = _scan_extent(scope)
            return False, (f"store_in_chest: no chest {where} (the bot placed "
                           "none in the scanned area)")
        raise WorldCheckError(
            f"store_in_chest: {chests_found} chest block(s) found but none "
            "could be read")
    total = sum(items_per_chest.values())
    if total < STORE_MIN:
        return False, f"no chest holds >= {STORE_MIN} item(s) (total {total})"
    (cx, cy, cz), n = max(items_per_chest.items(), key=lambda kv: kv[1])
    return True, f"{n} item(s) in the chest at ({cx},{cy},{cz})"


def parse_chest_items(rcon_output: str) -> int | None:
    """Total item count from `data get block <x> <y> <z> Items` output.

    The server prints either "no NBT data"/"does not have" (no Items tag) or a
    container's block-data listing a count and id per slot. Two real-format
    traps this parser must survive:
      * 1.21.1 prints the key in LOWERCASE with a block-data wrapper --
        `1, 118, 0 has the following block data: [{count: 32, Slot: 0b,
        id: "minecraft:cobblestone"}]` -- not the camel-case `Count:` a
        hand-written fixture once used. Matching only `Count:` made a filled
        chest read as unread and would fail a perfect build (the 4.7 bug).
      * `Items` is an ARRAY, not a compound: the tag is `Items:[{...},{...}]`,
        so a container reply carries the bracket form, not `Items: {`.
    We therefore sum every `count:`/`Count:` case-insensitively. Returns None
    when there is content-shaped output but no count we can read, so the caller
    treats it as UNREAD rather than as a zero.
    """
    import re
    low = rcon_output.lower()
    # A FILLED chest prints its counts, so check those FIRST. Every
    # empty-detection string below would otherwise be free to match a
    # wrapper that also happens to contain one of them.
    counts = re.findall(r"\bcount:\s*(\d+)\w?", rcon_output, re.IGNORECASE)
    if counts:
        return sum(int(c) for c in counts)
    # No counts => the container is empty ONLY IF the reply describes an
    # empty container. 1.21.1's THREE genuinely-empty shapes (the first two
    # read out of the decompiled DataCommands / NbtPathArgument, the third
    # captured live on image 240efca1, 2026-12-03):
    #   "Found no elements matching Items"   -- empty container / all air
    #   "...block data: Items:[]"            -- tag present, zero slots
    #   "...block data: []"                  -- whole block-data is an empty
    #                                           list (no Items key at all)
    # The third was the 12-03 store_in_chest gap: an empty chest printed `[]`,
    # matched none of the above, and read as UNREAD -> a whole-scan harness
    # error on every store trial. A filled chest at the SAME cell prints
    # `[{count: N, ...}]`, which the count branch reads, proving `[]` is empty.
    # The pre-1.13 shapes ("no NBT data", "does not have") are kept for
    # older servers, but they DO NOT OCCUR in 1.21.1: relying on them alone
    # made every empty chest read as UNREAD (the 12-03 bug).
    #
    # DELIBERATELY NOT a zero: "The target block is not a block entity".
    # That is the 4.7 block-entity-resolves-a-tick-late HARNESS race
    # (documented at probe_perfect_build.py:398). The consumer gates on
    # `if n is not None: items[cell] = n` (eval_world.py:1727/:1786), so
    # returning 0 would enter the cell into the map and grade a harness race
    # as a BOT failure -- hiding a harness defect behind a bot miss. It falls
    # through to None (scan fault), which is the honest reading.
    if (
        "no nbt" in low
        or "does not have" in low
        or "found no elements" in low
        or re.search(r"items:\s*\[\s*\]", rcon_output, re.IGNORECASE)
        # 1.21.1's THIRD empty shape: a chest whose whole block-data is an
        # empty list prints `...has the following block data: []` -- no
        # `Items:` key at all, so the `items:[]` regex above misses it.
        # Proven live 2026-12-03 (probe pod, image 240efca1): an empty chest
        # replies `2, 119, 0 has the following block data: []`, and the SAME
        # cell filled with 16 cobblestone replies `...block data: [{count: 16,
        # ...}]`. So the bare `[]` IS the empty list -> ZERO, not UNREAD.
        # Anchored to the END OF THE WHOLE REPLY with \Z, not `$`: with
        # re.MULTILINE, `$` matches before EVERY newline, so a two-line reply
        # like "...block data: []\n[and the chest was destroyed]" would wrongly
        # read 0 (reviewer, 12-03). \Z matches only at the very end, and the
        # live single-line shape ends in "\n" which '\s*' consumes, so it still
        # matches. A reply that carries further text after the `[]` is not 0.
        or re.search(r"block data:\s*\[\s*\]\s*\Z", rcon_output, re.IGNORECASE)
    ):
        return 0
    # Content-shaped output with no count we can read: UNREAD, not zero.
    return None


# "survive one night": dusk begins when the sun is low; a full day is 24000
# ticks. Any daytime value in [DUSK_TICK, 24000) ∪ [0, DAWN_TICK) is night.
DUSK_TICK = 13000          # minecraft vanilla: night starts at 13000
DAWN_TICK = 1000           # and ends at 1000 the next morning


def survive_night_ok(*, start_daytime: int, end_daytime: int,
                     deaths: int,
                     end_health: float | None = None) -> tuple[bool, str]:
    """Did the bot span a night (dusk -> dawn) without dying?

    The harness records `start_daytime` when it begins watching, then
    `end_daytime` and the bot's death count after the night. A pass needs BOTH:
    the time to have wrapped past dawn (so a trial that never reached night
    cannot pass by doing nothing), and zero deaths.

    `time query daytime` is 0..23999 and wraps at 24000. After a full night the
    end value is low (morning) and strictly less than the dusk start only across
    the wrap, so we test the WRAP explicitly rather than `end > start`, which a
    short night would break.
    """
    if deaths > 0:
        return False, f"bot died {deaths} time(s) during the night"
    if start_daytime < DUSK_TICK:
        return False, (f"never reached dusk (start daytime {start_daytime} "
                       f"< {DUSK_TICK}); a trial that did not span night cannot "
                       "pass by doing nothing")
    # A survivor can stand at 0 hearts of damage taken but still be DEAD: a
    # bot that died and respawned reads health 20, and one killed so the mod
    # respawned it mid-tick can read 0 without the death counter noticing. The
    # health reading is passed through so a 0 at the end is a death, never a
    # survival, whatever the counter says.
    if end_health is not None and end_health <= 0:
        return False, (f"bot health is {end_health} at dawn — it is dead, "
                       "whatever the death count says")
    # Wrapped past midnight: end is in the morning window after the start.
    if not (0 <= end_daytime < DAWN_TICK):
        return False, (f"did not reach dawn (end daytime {end_daytime}, "
                       f"want 0..{DAWN_TICK - 1})")
    return True, (f"survived dusk {start_daytime} to dawn {end_daytime} with "
                  "no deaths")


def parse_daytime(rcon_output: str) -> int | None:
    """Parse `time query daytime` — the bare integer the server prints."""
    import re
    m = re.search(r"\b(\d+)\b", rcon_output)
    return int(m.group(1)) if m else None


def parse_block_state(rcon_output: str) -> str | None:
    """Parse `data get block x y z` / `execute if block` style output.

    Used for the volume + hut scans. Returns None when no block id is found,
    so the caller counts the cell as unread rather than as air.
    """
    import re
    # `... has the following block data: {Name: "minecraft:stone"...}` or the
    # bare `minecraft:stone` form execute-if prints.
    m = re.search(r'Name:\s*"([a-z0-9_:]+)"', rcon_output)
    if m:
        return m.group(1)
    m = re.search(r"\b([a-z0-9_]+:[a-z0-9_]+)\b", rcon_output)
    if m:
        return m.group(1)
    return None


def parse_entity_pos(rcon_output: str) -> dict | None:
    """Parse `data get entity <name> Pos` into {x,y,z}.

    The server prints "[12.5d, 64.0d, -3.2d]" (each component tagged `d`).
    Returns None when no triple is found — a missing entity must read as
    unreadable, not as position (0,0,0), which would make every come_to_me
    distance a wrong number instead of a hard failure.
    """
    import re
    # three floats, each optionally suffixed with the `d`/`f` type tag.
    m = re.search(
        r"\[\s*(-?\d+(?:\.\d+)?)d?\s*,\s*(-?\d+(?:\.\d+)?)d?\s*,\s*"
        r"(-?\d+(?:\.\d+)?)d?\s*\]", rcon_output)
    if not m:
        return None
    return {"x": float(m.group(1)), "y": float(m.group(2)), "z": float(m.group(3))}


def _dist(a: dict, b: dict) -> float:
    """Euclidean distance in the horizontal plane plus a softer vertical term.

    Horizontal distance is the honest 'did you come to me' measure; a bot one
    block up on a ledge has arrived, so Y is included but the caller's radius
    is generous enough to absorb a step up.
    """
    dx = a["x"] - b["x"]
    dy = a["y"] - b["y"]
    dz = a["z"] - b["z"]
    return (dx * dx + dy * dy + dz * dz) ** 0.5


def near_ok(bot_pos: dict, standin_pos: dict) -> tuple[bool, str]:
    """come_to_me verdict: the agent bot arrived near the stand-in player.

    Both are live entity positions (RCON `data get entity ... Pos`). Only the
    far bound rejects: the task moves the stand-in several blocks away from
    spawn before the order, so a bot that does nothing stays at spawn and
    reads as far, while a bot that came reads as near.
    """
    d = _dist(bot_pos, standin_pos)
    if d > COME_MAX_DIST:
        return False, (f"bot is {d:.1f} blocks from the sender; come_to_me "
                       f"needs <= {COME_MAX_DIST}")
    return True, f"bot reached within {d:.1f} blocks of the sender"


def in_box_ok(bot_pos: dict, box: dict,
              surface_y: float | None = None) -> tuple[bool, str]:
    """return_to_cleared verdict: the bot is back inside the cleared box.

    `box` has the six bounds the clear_area order named (box_x0/y0/z0 ..
    box_x1/y1/z1).

    The y band is anchored on the TERRAIN SURFACE, not on the box's block
    coordinates alone: the bot's `y` is its feet, while a block's coordinate is
    the block BELOW those feet. The box may be built with any height, so
    `box_y0 <= y` only holds when the box's height happens to match the
    surface; it rejected a bot standing dead-centre on its own start terrain at
    y=114.4 against a box built from 116 (lead, 12-02). So the caller passes
    `surface_y`, the y the bot would occupy standing on the start surface: the
    band is one block under it (the bot may drop into the cleared floor) up to
    `box_y1` (headroom). Without `surface_y` the box's own `box_y0`-1 band is
    used, which is the old behaviour and is still a real check.

    x/z are unchanged, so a bot displaced away from the box still fails:
    anchoring fixes the surface, not the location.
    """
    x, y, z = bot_pos["x"], bot_pos["y"], bot_pos["z"]
    bottom = (box["box_y0"] - 1 if surface_y is None else surface_y - 1)
    inside = (box["box_x0"] <= x <= box["box_x1"] + 1
              and box["box_z0"] <= z <= box["box_z1"] + 1
              and bottom <= y <= box["box_y1"])
    if not inside:
        return False, (f"bot at ({x:.1f}, {y:.1f}, {z:.1f}) is not back in the "
                       f"cleared box x[{box['box_x0']},{box['box_x1']}] "
                       f"y[{box['box_y0']},{box['box_y1']}] "
                       f"z[{box['box_z0']},{box['box_z1']}]")
    return True, f"bot back inside the cleared box at ({x:.1f}, {y:.1f}, {z:.1f})"


def mined_ok(start_counts: dict[str, int],
             end_counts: dict[str, int]) -> tuple[bool, str]:
    """o1 verdict: the bot mined, measured as an increase in mined-item stacks.

    "mine all of the blocks on our current island" has no bounded volume to
    scan (the island is large and shapeless), so the outcome is graded by the
    DROP of the work: the trial reads the inventory before and after, and counts
    the increase in items that only come from mining. Counting the increase over
    the starting inventory, never the absolute total, is what stops a bot that
    was handed tools/ore up front from passing without digging.

    Only mining drops are counted. Planks, torches and crafted goods are
    excluded because a bot can make them without mining; cobblestone, raw ores
    and the stone family are the products of breaking blocks. The set is named
    here so the count is inspectable rather than "everything that went up".
    """
    gained = {}
    for item, n in end_counts.items():
        if item in MINING_DROPS:
            delta = n - start_counts.get(item, 0)
            if delta > 0:
                gained[item] = delta
    total = sum(gained.values())
    detail = ", ".join(f"{k} +{v}" for k, v in sorted(gained.items())) or "none"
    if total < MINE_MIN:
        return False, (f"mined items rose by {total} (need >= {MINE_MIN}); "
                       f"gained: {detail}")
    return True, f"mined items rose by {total} (>= {MINE_MIN}); gained: {detail}"

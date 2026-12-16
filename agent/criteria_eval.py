"""Three-strategy criteria evaluator for subtask completion (aiplayer-mod).

Strategy 1: world-state query — bot inventory / position / nearby blocks via mod API
Strategy 2: L1 result heuristic — match the criterion string against the last
            directive's result string
Strategy 3: L3 fallback — yes/no LLM judgment

L2 picks the first conclusive answer.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any

import requests

import api
from brain import ollama_lock
from config import MOD_API_URL, OLLAMA_URL, answer_text, think_field
from plan_schema import Subtask

log = logging.getLogger("aibot.criteria")


_INVENTORY_PATTERN = re.compile(
    r"inventory\s+(?:has|contains)\s+(?:at\s+least\s+)?(\d+)\s+([a-z0-9_:]+)",
    re.IGNORECASE,
)
_POSITION_PATTERN = re.compile(
    r"(?:bot|at)\s*\(?\s*(-?\d+)[,\s]+(-?\d+)[,\s]+(-?\d+)",
    re.IGNORECASE,
)
_BLOCK_PATTERN = re.compile(
    r"block\s+at\s*\(?\s*(-?\d+)[,\s]+(-?\d+)[,\s]+(-?\d+)\)?\s+is\s+([a-z0-9_:]+)",
    re.IGNORECASE,
)
# Spec: "Completion of a mining clear is judged on terrain, not every cell air".
# A terrain-only clear's criterion is one clause naming its box; it is met when
# no natural-terrain block remains in the volume. A built block left standing
# inside the volume does NOT fail it. Fields are the box corners (x0,y0,z0)-(x1,y1,z1).
_TERRAIN_PATTERN = re.compile(
    r"no\s+natural[\s-]*terrain\s+in\s*\(?\s*(-?\d+)[,\s]+(-?\d+)[,\s]+(-?\d+)"
    r"\)?\s*(?:\.\.|-|to)\s*\(?\s*(-?\d+)[,\s]+(-?\d+)[,\s]+(-?\d+)",
    re.IGNORECASE,
)
# Spec: "The criterion is the mod-reported count over the swept cells, not the
# bounding box." A mining clear's terrain criterion is `terrain_left == 0`,
# where terrain_left is the count the mod reports in the clear directive's
# result (the natural-terrain blocks left inside its own per-column sweeps).
# The agent never evaluates the terrain itself and never re-derives a box --
# only the mod knows the per-column surface S(x,z).
_TERRAIN_LEFT_CLAUSE = re.compile(r"^\s*terrain_left\s*==\s*0\s*$", re.IGNORECASE)
# The directive's result dict is rendered into the dispatch result text as a
# Python repr: "COMPLETED BUILD {'items_collected': 5} result={'terrain_left': 0}".
_TERRAIN_LEFT_RESULT = re.compile(r"['\"]terrain_left['\"]\s*:\s*(-?\d+)")

# The natural-terrain boundary for the terrain clause, mirroring BuildBehavior
# .isNaturalTerrain (Java) and the spec's vanilla tag list. The Python evaluator
# has no vanilla tag registry, so the ids the tags hold are listed here. Two
# families are expanded per-ore because the tags are per-ore: x_ores and
# deepslate_x_ores. NEVER a substring/name match: membership is exact id.
_NATURAL_TERRAIN_BARE = frozenset({
    # #minecraft:base_stone_overworld
    "stone", "granite", "diorite", "andesite", "tuff", "deepslate",
    # #minecraft:dirt
    "dirt", "coarse_dirt", "podzol", "rooted_dirt", "grass_block", "moss_block",
    "mud", "muddy_mangrove_roots",
    # #minecraft:sand (and soul_sand, which is in the sand tag in vanilla)
    "sand", "red_sand", "soul_sand", "suspicious_sand",
    # #minecraft:base_stone_nether
    "netherrack", "basalt", "blackstone",
    # eight per-ore tags (overworld ores + their deepslate forms)
    "coal_ore", "deepslate_coal_ore",
    "iron_ore", "deepslate_iron_ore",
    "copper_ore", "deepslate_copper_ore",
    "gold_ore", "deepslate_gold_ore",
    "redstone_ore", "deepslate_redstone_ore",
    "emerald_ore", "deepslate_emerald_ore",
    "lapis_ore", "deepslate_lapis_ore",
    "diamond_ore", "deepslate_diamond_ore",
    # three loose ground blocks with no ground-only vanilla block tag
    "gravel", "soul_soil", "clay",
})


def is_natural_terrain_block(block_id: str) -> bool:
    """True when `block_id` (namespaced or bare) is a natural-terrain block.

    Exact block-id membership against the Python mirror of the vanilla ground
    tags (see _NATURAL_TERRAIN_BARE). Never a substring match: 'stone_bricks'
    is NOT terrain, 'deepslate_bricks' is NOT terrain, a log is NOT terrain.
    """
    b = str(block_id or "").strip().lower()
    if ":" in b:
        ns, _, b = b.partition(":")
        if ns != "minecraft":
            return False
    return b in _NATURAL_TERRAIN_BARE

# Blocks no bot can make air by digging. A clear/excavate criterion demands
# `air` at every cell in its box; where a cell ends up holding one of these,
# no amount of digging can make it air, so the clause can never pass.
# (Not every entry is hardness -1: see is_unbreakable's docstring.)
# Requiring air there is a criteria bug, not a failed build (2026-12 build_hut:
# the clear ran in the Nether and its top layer sat on the y=124 bedrock roof,
# so "block at (0,124,0) is minecraft:bedrock (wanted minecraft:air)" looped
# three times and killed the plan). Such a cell is treated as satisfied-by-
# nature: the bot cannot change it, so the clear is judged on the cells it can.
_UNBREAKABLE_BLOCKS = frozenset({
    "minecraft:bedrock",
    "minecraft:barrier",
    "minecraft:command_block",
    "minecraft:chain_command_block",
    "minecraft:repeating_command_block",
    "minecraft:structure_block",
    "minecraft:structure_void",
    "minecraft:end_portal_frame",
    "minecraft:end_portal",
    "minecraft:nether_portal",
    "minecraft:reinforced_deepslate",
    # Kept in both spellings on purpose; see is_unbreakable's docstring. A mod
    # in this pack (ApothicSpawners) overrides the spawner block, so block_at's
    # registry lookup yields "minecraft:spawner" while the block-entity id and
    # vanilla's registry report "minecraft:mob_spawner".
    "minecraft:spawner",
    "minecraft:mob_spawner",
    "minecraft:jigsaw",
    "minecraft:light",
    "minecraft:moving_piston",
})


def is_unbreakable(block_id: str) -> bool:
    """True if `block_id` cannot be made air by digging (so demanding air at
    that cell is impossible). Namespaced or bare ids are both accepted.

    The rule is "digging cannot make it air", NOT "hardness is -1". Two
    entries here are not hardness -1 at all: `nether_portal` and `light`.
    A portal block is replaced rather than mined, and a light block is only
    removed by placing/lighting rules, so no dig ever yields air there —
    which is the property this guard exists to encode.

    Ids are compared against what `block_at` returns. `BotPlayer.blockAt` is
    `BuiltInRegistries.BLOCK.getKey(state.getBlock()).toString()`, i.e. the
    registry key of the block instance actually placed in the world. That is
    the registry id for almost every block. The spawner is the exception:
    the mod ApothicSpawners (ApothicSpawners-1.21.1-1.3.4.jar, in /data/mods)
    overrides the spawner block, so `getKey` yields `minecraft:spawner` while
    vanilla's own registry and the block-entity's `id` both say
    `minecraft:mob_spawner`. Verified 2026-12-08 on the live test server:
    `setblock 36 77 49 minecraft:spawner`; `data get block 36 77 49` -> id
    "minecraft:mob_spawner"; `block_at(Forge, 36,77,49)` -> "minecraft:spawner".
    Both spellings are therefore carried, since the guard's string depends on
    the pack's block overrides, not on a naming convention.
    """
    b = str(block_id or "").strip().lower()
    if ":" not in b:
        b = f"minecraft:{b}"
    return b in _UNBREAKABLE_BLOCKS


def evaluate(bot_name: str, subtask: Subtask,
             last_result_text: str = "",
             model: str | None = None,
             plan=None) -> tuple[bool, str, str]:
    """
    Return (satisfied, strategy, reason).
      strategy ∈ {"world_state", "result_text", "l3_fallback", "inconclusive"}
    """
    s1 = _strategy_world_state(bot_name, subtask)
    if s1 is not None:
        return s1[0], "world_state", s1[1]

    sk = _strategy_kills(bot_name, subtask, plan)
    if sk is not None:
        return sk[0], "kill_stat", sk[1]

    tl = _strategy_terrain_left(subtask, last_result_text)
    if tl is not None:
        return tl[0], "terrain_left", tl[1]

    s2 = _strategy_result_text(subtask, last_result_text)
    if s2 is not None:
        return s2[0], "result_text", s2[1]

    if model:
        s3 = _strategy_l3_fallback(model, bot_name, subtask, last_result_text)
        if s3 is not None:
            return s3[0], "l3_fallback", s3[1]

    return False, "inconclusive", "no strategy could decide"


# ── Strategy 1: world-state ────────────────────────────────────────────────


_CLAUSE_SPLIT = re.compile(r"\s+(?:AND|and)\s+|\s*&&\s*")

# Fail-open copy of l2-mcp's material synonyms: criteria written with
# invented ids must check the REAL item the (normalized) directives deliver
# (round-8 redemption finding: criterion "quartz_ore" vs delivered
# "nether_quartz_ore" could never match).
ITEM_SYNONYMS = {
    "minecraft:quartz_ore": "minecraft:nether_quartz_ore",
    "minecraft:soul_sand_gravel": "minecraft:soul_sand",
    "minecraft:soul_gravel": "minecraft:soul_sand",
    "minecraft:nether_gravel": "minecraft:gravel",
    "minecraft:nether_stone": "minecraft:netherrack",
    "minecraft:nether_rock": "minecraft:netherrack",
    "minecraft:quartz_stone": "minecraft:quartz_block",
    "minecraft:smooth_quartz_block": "minecraft:smooth_quartz",
    "minecraft:basalt_stone": "minecraft:basalt",
    "minecraft:blackstone_block": "minecraft:blackstone",
}

# Block -> the item it drops, only where the two differ. This is the ONE
# authority for that mapping: plan_orchestrator imports it as _drop_for_block
# (the pre-provision guard) and _eval_clause uses it so a gather criterion for
# a block is satisfied by holdings of that block's drop. Keeping a second copy
# was how the pre-provision guard shipped with 11 of 17 entries.
#
# This MIRRORS MineBehavior.resolveDrop (MineBehavior.java:570-598), which is
# the authority for what a MINE of a block actually yields. It is a PREDICATE,
# not a dict, because Java's resolveDrop is one: it matches families with
# `t.contains(...)` BEFORE the exact-name equality checks.
_CONTAINS_DROPS = (
    # (substring Java tests, the drop) — ORDER MATTERS: these run before the
    # exact-name checks, exactly as in Java. `iron_ore` catches
    # deepslate_iron_ore; `quartz_ore` catches nether_quartz_ore.
    ("iron_ore", "raw_iron"),
    ("gold_ore", "raw_gold"),
    ("copper_ore", "raw_copper"),
    ("coal_ore", "coal"),
    ("diamond_ore", "diamond"),
    ("emerald_ore", "emerald"),
    ("lapis_ore", "lapis_lazuli"),
    ("redstone_ore", "redstone"),
    ("quartz_ore", "quartz"),
    ("ancient_debris", "ancient_debris"),
    ("cobblestone", "cobblestone"),
    ("obsidian", "obsidian"),
)

# Java's log rule is the one `contains` rule whose drop is DERIVED from the
# input: `if (t.contains("log")) return "minecraft:" + bare;`. It sits between
# ancient_debris and cobblestone, so it must be tested at that point.
_LOG_FAMILY = "log"

# Exact-name drops, checked only after every `contains` rule has missed.
_EXACT_DROPS = {
    "stone": "cobblestone",
    "sand": "sand",
    "red_sand": "sand",
    "gravel": "gravel",
    "dirt": "dirt",
    "clay": "clay_ball",
}


def _bare_id(item: str) -> str:
    """`minecraft:stone` -> `stone`; a bare id is returned unchanged."""
    return item.split(":", 1)[1] if ":" in item else item


def _drop_for_block(block: str) -> str:
    """Bare block id -> bare item id it drops, mirroring MineBehavior.resolveDrop.

    Java's ordering is reproduced exactly: `t.contains(family)` rules first,
    then exact-name equality, then a fallback to the block's own id. A block
    Java resolves through that fallback drops under its own name, which is why
    the default is the block itself and not None.
    """
    bare = _bare_id(block).lower()
    for family, drop in _CONTAINS_DROPS:
        if family in bare:
            return drop
    if _LOG_FAMILY in bare:
        return bare
    return _EXACT_DROPS.get(bare, bare)


def _strategy_world_state(bot_name: str, subtask: Subtask) -> tuple[bool, str] | None:
    """Evaluate EVERY checkable clause of the criterion against the mod API
    (war-game findings B2/B3: the old paths 404'd so this never ran, and
    compound AND criteria were judged by their first clause only).

    Any checkable clause failing -> False. All clauses checkable and passing
    -> True. Otherwise (nothing checkable / a passing subset) -> None so the
    remaining strategies can weigh in.
    """
    criterion = subtask.criteria or ""
    clauses = [c.strip() for c in _CLAUSE_SPLIT.split(criterion) if c.strip()]
    if not clauses:
        return None

    results: list[tuple[bool, str]] = []
    unchecked = 0
    for clause in clauses:
        r = _eval_clause(bot_name, clause)
        if r is None:
            unchecked += 1
        else:
            results.append(r)
            if not r[0]:
                return False, r[1]

    if results and unchecked == 0:
        return True, "; ".join(reason for _, reason in results)
    return None


def _eval_clause(bot_name: str, clause: str) -> tuple[bool, str] | None:
    # Terrain clause FIRST: "no natural terrain in (x0,y0,z0) to (x1,y1,z1)".
    # Met when no cell of the box holds a natural-terrain block (spec: a built
    # block left standing does not fail a mining clear). Fails naming the first
    # terrain cell still standing. Runs before the block-at pattern so the
    # clause's corners can never be read as a "block at ... is ..." test.
    mt = _TERRAIN_PATTERN.search(clause)
    if mt:
        x0, y0, z0 = int(mt.group(1)), int(mt.group(2)), int(mt.group(3))
        x1, y1, z1 = int(mt.group(4)), int(mt.group(5)), int(mt.group(6))
        xlo, xhi = min(x0, x1), max(x0, x1)
        ylo, yhi = min(y0, y1), max(y0, y1)
        zlo, zhi = min(z0, z1), max(z0, z1)
        try:
            for bx in range(xlo, xhi + 1):
                for by in range(ylo, yhi + 1):
                    for bz in range(zlo, zhi + 1):
                        got = api.block_at(bot_name, bx, by, bz).get("block", "")
                        if is_natural_terrain_block(got):
                            return (False, f"terrain remains at ({bx},{by},{bz}): {got}")
            return (True, f"no natural terrain in ({xlo},{ylo},{zlo})..({xhi},{yhi},{zhi})")
        except Exception as e:
            log.debug("terrain query failed: %s", e)
            return None

    # Block-at check (before position: "block at (x,y,z)" also matches
    # the position pattern)
    m = _BLOCK_PATTERN.search(clause)
    if m:
        bx, by, bz = int(m.group(1)), int(m.group(2)), int(m.group(3))
        want = m.group(4)
        if ":" not in want:
            want = f"minecraft:{want}"
        try:
            got = api.block_at(bot_name, bx, by, bz).get("block", "")
            # A cell that can never be air is not a failed clear: the bot
            # cannot break it, so requiring air there is a criteria bug. Treat
            # it as satisfied-by-nature so the clear is judged on the cells it
            # can actually change (2026-12 build_hut bedrock roof).
            if want == "minecraft:air" and is_unbreakable(got):
                return (True, f"block at ({bx},{by},{bz}) is {got} "
                              f"(unbreakable; not required to be air)")
            return (got == want, f"block at ({bx},{by},{bz}) is {got} (wanted {want})")
        except Exception as e:
            log.debug("block query failed: %s", e)
            return None

    # Inventory check
    m = _INVENTORY_PATTERN.search(clause)
    if m:
        need = int(m.group(1))
        item_id = m.group(2)
        if ":" not in item_id:
            item_id = f"minecraft:{item_id}"
        item_id = ITEM_SYNONYMS.get(item_id, item_id)
        bare = _bare_id(item_id).lower()
        # A criterion naming a BLOCK is satisfied by that block's drop too:
        # mining stone yields cobblestone, so "holdings 3/3 of minecraft:stone"
        # must accept 3 cobblestone. Without this, removing pre-provisioning
        # makes every stone gather unsatisfiable — the bot mines stone,
        # receives cobblestone, and the count reads zero forever.
        drop_id = f"minecraft:{_drop_for_block(bare)}"
        wanted = {item_id, drop_id}
        try:
            # Effective holdings = carried + vault. The vault is the bot's real
            # storage; checking only the 36 carried slots would fail bots that
            # correctly did the work and paged the results away.
            data = api.effective_inventory(bot_name)
            carried = vaulted = 0
            seen = set()
            for row in data.get("inventory", []):
                if row.get("item") in wanted:
                    n = int(row.get("carried", 0)) + int(row.get("vault", 0))
                    carried += int(row.get("carried", 0))
                    vaulted += int(row.get("vault", 0))
                    if n:
                        seen.add(row.get("item"))
            count = carried + vaulted
            ok = count >= need
            where = f"{carried} carried" + (f" + {vaulted} vault" if vaulted else "")
            # Name the ids that actually contributed. Appending the drop label
            # whenever drop_id != item_id told a bot holding literal stone that
            # it counted cobblestone -- a diagnostic line that lied about the
            # thing a human debugs from.
            if drop_id != item_id and drop_id in seen:
                where += f", via drop {drop_id}"
            elif drop_id != item_id and item_id in seen:
                where += ", as the named item"
            return ok, f"holdings {count}/{need} of {item_id} ({where})"
        except Exception as e:
            log.debug("effective inventory query failed: %s", e)
            return None

    # Position check
    m = _POSITION_PATTERN.search(clause)
    if m and "block at" not in clause.lower():
        tx, ty, tz = int(m.group(1)), int(m.group(2)), int(m.group(3))
        try:
            pos = api.status(bot_name).get("position", {})
            dx = abs(int(pos.get("x", 0)) - tx)
            dy = abs(int(pos.get("y", 0)) - ty)
            dz = abs(int(pos.get("z", 0)) - tz)
            # Horizontal 4 blocks; vertical 6 separately — teleports adjust Y
            # to safe ground, and GOTO stops adjacent. (Live bug: Mystic at
            # (-1,62,-1) vs (0,60,0) failed the old Manhattan<=3 forever.)
            ok = (dx + dz) <= 4 and dy <= 6
            return ok, f"bot at ({pos.get('x'):.0f},{pos.get('y'):.0f},{pos.get('z'):.0f}) vs target ({tx},{ty},{tz})"
        except Exception as e:
            log.debug("position query failed: %s", e)
            return None

    # Dimension check
    m = re.search(r"in\s+dimension\s+([a-z0-9_:]+)", clause, re.IGNORECASE)
    if m:
        want_dim = m.group(1)
        if ":" not in want_dim:
            want_dim = f"minecraft:{want_dim}"
        try:
            got_dim = api.status(bot_name).get("dimension", "")
            return (got_dim == want_dim, f"bot in {got_dim} (wanted {want_dim})")
        except Exception as e:
            log.debug("dimension query failed: %s", e)
            return None

    return None


# ── Strategy 1b: kill-count check ──────────────────────────────────────────
# "slay 200 enemies", "killed 200 enemies", "kills has value 200", "200 kills".
# Checked as a DELTA against plan.meta["kills_at_start"] using the mod's
# lifetime mob_kills stat. War-test finding #1: unverifiable kill criteria
# were passing via lax LLM judgment.

_KILLS_PATTERNS = [
    re.compile(r"(?:kill|slay|slain|defeat|eliminat|dispatch|vanquish|destroy)\w*"
               r"(?:\s+\w+){0,3}?\s+(?:at\s+least\s+)?(\d+)", re.IGNORECASE),
    re.compile(r"kills?\s+(?:has\s+value|reach(?:es)?|count(?:\s+of)?|[:=><]+)\s*(\d+)", re.IGNORECASE),
    re.compile(r"(\d+)\s+(?:combat\s+)?(?:kills|eliminations|enem(?:y|ies)|mobs?|hostiles?|foes)\b",
               re.IGNORECASE),
]


def _strategy_kills(bot_name: str, subtask: Subtask, plan) -> tuple[bool, str] | None:
    criterion = subtask.criteria or ""
    target = None
    for pat in _KILLS_PATTERNS:
        m = pat.search(criterion)
        if m:
            target = int(m.group(1))
            break
    if target is None:
        return None
    baseline = None
    if plan is not None and isinstance(getattr(plan, "meta", None), dict):
        baseline = plan.meta.get("kills_at_start")
    try:
        st = api.status(bot_name)
        current = st.get("mob_kills")
        if not isinstance(current, int) or current < 0:
            return None  # mod without the stat — let other strategies decide
    except Exception as e:
        log.debug("kill-stat query failed: %s", e)
        return None
    if baseline is None:
        # No baseline captured (old plan / API blip at start): can only report
        # progress against lifetime count — too ambiguous to auto-pass. Fail
        # conservatively with the observed number so retries/replans see it.
        return False, f"kill target {target}: no baseline; lifetime mob_kills={current}"
    delta = current - int(baseline)
    ok = delta >= target
    return ok, f"kills this plan: {delta}/{target} (lifetime {current})"


# ── Strategy 2: result text heuristic ──────────────────────────────────────


def _strategy_terrain_left(subtask: Subtask, last_result_text: str) -> tuple[bool, str] | None:
    """Spec: a mining clear's terrain criterion is the mod-reported count
    `terrain_left == 0` from the clear directive's result -- the
    natural-terrain blocks left in the mod's own per-column sweeps. The agent
    never queries blocks and never re-derives the surface box.

    Only a clause that IS `terrain_left == 0` is decided here: a clause
    without it (a plain clear, an order box, a block-at criterion) is left to
    the other strategies. Returns None when the result text carries no
    terrain_left count, so a failed/refused clear falls through to the
    failure-token strategy.
    """
    criterion = subtask.criteria or ""
    clauses = [c.strip() for c in _CLAUSE_SPLIT.split(criterion) if c.strip()]
    tl_clauses = [c for c in clauses if _TERRAIN_LEFT_CLAUSE.match(c)]
    if not tl_clauses:
        return None
    # A failed/refused clear (e.g. "no terrain within cap") cannot satisfy
    # the criterion even if an earlier result line still carries a count.
    # Evaluate the failure-token check FIRST so the generic result-text
    # success token ("COMPLETED") can never decide a terrain_left clause.
    upper = (last_result_text or "").upper()
    if any(tok in upper for tok in _FAILURE_TOKENS):
        return False, "last directive result contained failure token"
    m = None
    for mm in _TERRAIN_LEFT_RESULT.finditer(last_result_text or ""):
        m = mm
    if not m:
        # The clause IS terrain_left == 0: a result text that carries no
        # count (a stale mod, a directive that never reached the clear)
        # does NOT satisfy it. Without any result text, leave it to the L3
        # fallback / inconclusive.
        if last_result_text:
            return False, "terrain_left missing from the clear's result"
        return None
    left = int(m.group(1))
    if left == 0:
        return True, "mod-reported terrain_left == 0"
    return False, f"terrain_left={left}: natural terrain remains in the swept cells"


_FAILURE_TOKENS = ("FAILED", "ERROR", "TIMEOUT", "ABORTED")
_SUCCESS_TOKENS = ("COMPLETED", "DONE", "SUCCESS")


def _strategy_result_text(subtask: Subtask, last_result_text: str) -> tuple[bool, str] | None:
    if not last_result_text:
        return None
    upper = last_result_text.upper()
    if any(tok in upper for tok in _FAILURE_TOKENS):
        return False, f"last directive result contained failure token"
    if any(tok in upper for tok in _SUCCESS_TOKENS):
        return True, f"last directive result contained success token"
    return None


# ── Strategy 3: L3 fallback ────────────────────────────────────────────────


_FALLBACK_PROMPT = """You are an evaluator. Given a subtask's completion criterion and
the most recent execution evidence, judge whether the criterion is satisfied.

Output ONLY JSON: {{"satisfied": true|false, "reason": "<short>"}}
No prose, no fences.

Criterion: {criterion}
Subtask description: {description}
Most recent result: {result}
"""


def _strategy_l3_fallback(model: str, bot_name: str, subtask: Subtask,
                           last_result: str) -> tuple[bool, str] | None:
    prompt = _FALLBACK_PROMPT.format(
        criterion=subtask.criteria,
        description=subtask.description,
        result=last_result[:500],
    )
    try:
        with ollama_lock:
            r = requests.post(
                f"{OLLAMA_URL}/api/chat",
                json={
                    **think_field(),
                    "model": model,
                    "messages": [
                        {"role": "system", "content": prompt},
                        {"role": "user", "content": "Judge."},
                    ],
                    "stream": False,
                    "options": {"temperature": 0.0, "num_predict": 128},
                },
                timeout=60,
            )
        r.raise_for_status()
        raw = answer_text(r.json()).strip()
        if raw.startswith("```"):
            raw = raw.split("\n", 1)[1] if "\n" in raw else raw[3:]
            if raw.rstrip().endswith("```"):
                raw = raw.rstrip()[:-3]
        data = json.loads(raw.strip())
    except Exception as e:
        log.warning("L3 fallback eval failed: %s", e)
        return None
    if not isinstance(data, dict) or "satisfied" not in data:
        return None
    return bool(data["satisfied"]), str(data.get("reason", ""))

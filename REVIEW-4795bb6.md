# Review: 4795bb6 — gather target not pre-provisioned; blocks matched by identity

Reviewer: minecraft-reviewer. Spec rev `59f0203` (parent), code rev `4795bb6`.
Both read from a clean `git archive` extract under `/tmp/rv-gather/clean`,
`__pycache__` cleared, driven with `python3 -m`.

## Verdict: CHANGES NEEDED — one reachable instance of the exact defect this commit fixes

The change is well-built and its central mechanism works. But the guard it installs is
incomplete for the `deepslate_*_ore` family, and a planner targeting deepslate ore — the
common case below y=0 — still hits the original defect: the orchestrator pre-provisions the
material its own criterion is meant to measure.

Not a regression from this commit (the hole predates it) and not a spec gap (the spec's
requirement is general). It is an incomplete fix, reachable, and untested.

## What the change does, and that it works

`_gather_targets` builds the set of item ids a MINE directive will produce, and
`_provision_materials` prepends a gather channel for every material a BUILD or inventory
criterion needs that is NOT in that set. Verified by driving the real functions:

- `MINE stone` + criterion `raw_iron` -> channels `raw_iron` (correct: stone does not drop iron).
- `MINE iron_ore` + criterion `raw_iron` -> no channel (correct: guarded).
- `MINE cobblestone` + criterion `cobblestone` -> no channel (correct: guarded).

So the mechanism distinguishes guarded from unguarded. The positive control above proves the
instrument is not silently returning empty for every input.

## The finding: `deepslate_*_ore` is unguarded

`_BLOCK_TO_DROP` (plan_orchestrator.py) is an **exact-key** table. The Java authority,
`MineBehavior.resolveDrop`, matches with **`t.contains(...)`** and additionally has a
`t.contains("log")` family rule. The two are not the same function:

| input | Java `resolveDrop` | Python `_BLOCK_TO_DROP` | guarded? |
|---|---|---|---|
| `iron_ore` | `raw_iron` (contains) | `raw_iron` | yes |
| `deepslate_iron_ore` | `raw_iron` (contains `iron_ore`) | **absent** | **NO** |
| `deepslate_gold_ore` | `raw_gold` | **absent** | **NO** |
| `deepslate_copper_ore` | `raw_copper` | **absent** | **NO** |
| any `*log*` | itself (family rule) | **absent** | covered only because drop==block id |

Driven end-to-end through `_provision_materials`:

```
MINE deepslate_iron_ore + criterion "inventory has at least 16 raw_iron"
  -> channels raw_iron 16      <-- DEFECT: pre-fills the thing being measured
MINE deepslate_gold_ore  + criterion raw_gold  -> channels raw_gold
MINE deepslate_copper_ore+ criterion raw_copper-> channels raw_copper
MINE iron_ore (control)  + criterion raw_iron  -> no channel (correct)
MINE stone (control)     + criterion raw_iron  -> channels raw_iron (correct)
```

Reachability is not hypothetical: `deepslate_iron_ore` is in the agent's own item vocabulary
(`mc_items.py:87-89`) and in the orchestrator's recognised-ore list
(`plan_orchestrator.py:985-991`). A planner below y=0 names the deepslate variant routinely.

## Why the parity test does not catch it

`test_gather_not_channel.py` cross-checks the Python table against the Java source. It is a
real guard — I mutated the Java (added a `stripped.equals("newblock")` return) and the test
reddened, and a Python-side deletion also reddened. Both drift directions bite **for the
mappings the parser can see**.

The parser captures only the two `return "minecraft:<item>"` literal forms. That structurally
excludes:

1. **the `contains` family matching** — the parser sees 17 keys, and the Java's
   `t.contains("iron_ore")` rule is not one of them; and
2. **the `t.contains("log")` concatenation return** (`return "minecraft:" + ...`), which is not
   a literal at all.

The test's own comment at line 131-132 says "the `contains` form names a family (e.g. iron_ore
matches deepslate_iron_ore)" — so the concern was known — but `deepslate_iron_ore` appears
**only in that comment**, never as a driven input. The check passes because the table and the
parser agree on 17 exact literals, while the runtime Java does something wider.

**The commit's own justification is the defect**: the table's comment says it holds "every
entry that table names *explicitly*". Java does not name `deepslate_iron_ore` explicitly — it
matches it. Enumerating explicit names cannot reproduce a `contains` rule.

## Required change

Guard by the Java rule, not by an exact-key copy of its literals. Either:

- normalise `deepslate_*_ore` -> `*_ore` before the table lookup (one line, mirrors
  `resolveDrop`'s `contains` and is what the Java actually does), or
- add the deepslate variants explicitly and add a test that drives each one.

Either way add a test that drives `MINE deepslate_iron_ore` + a `raw_iron` criterion and
asserts NO channel. The mutant (remove the mapping) must redden it.

## Also checked, no finding

- **`matchesBlock` identity** (Java): exact id, then the ore family gated behind
  `oreBase != null` (so `stone` cannot sweep `stone_bricks` — the original bug), then exact
  log family. Tested, including the negative cases (`stone` != `stone_bricks`,
  `stone` != `cobblestone`). Sound. Its test even uses `deepslate_iron_ore` matching an
  `iron_ore` **search** — the family was in hand on the Java side.
- **`tickMining` empty breaks**: `totalMined`/`blocks_mined` advance before the `gained == 0`
  check, but `EMPTY_BREAKS_BEFORE_FAIL = 3`, and the empty-break check precedes the
  `totalMined >= targetCount` success check. Three consecutive empty breaks always FAIL before
  empty breaks can reach any target >= 3. `target 2, gains [5,0]` succeeds correctly. Safe.
- **Tests**: `test_gather_not_channel` 9 tests OK; spec `openspec validate gather-not-channel
  --strict` rc=0. So this ships green with the defect live — which is why it needs the test,
  not just the mapping.
- The commit message says "17 explicit entries"; I count 18 lines in the literal table region.
  Worth a glance but not material — the point is that an explicit-entry count cannot bound a
  `contains` rule either way.

## Not claimed

I did not run the Java test suite (Gradle, heavy). I read `MineBehaviorTest` and the
`resolveDrop` / `matchesBlock` source and judged the Java by inspection; the Python side and
all the driving above is executed.

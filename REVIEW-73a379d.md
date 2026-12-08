# Review: 73a379d — Unbreakable set: probed spawner id, moving_piston, honest docstring

**Verdict: PASS.** N1 and N2 are closed at the rev, verified by reading the
bytes at 73a379d and by mutants run there — not by accepting the commit
message. Two muted, non-blocking notes at the end (both are about how the
docstring *cites* its evidence, not about the guard's behaviour).

Tree: `minecraft-wt-deepseek`, tip 73a379d on top of 2d998ba. Change under
review: `openspec/changes/slow-task-stalls-close-honestly` only (diff of
`openspec/` 7ff54e2^..73a379d names no other change). Commit touches
`agent/criteria_eval.py` and `agent/test_stall_fixes.py`.

## N1 — the spawner id: FIXED, and the fix is the right shape

The guard is handed whatever `block_at` returns. Traced that string to its
producer rather than the message:

- `agent/api.py:136` `block_at` → HTTP POST `/bot/{bot}/block_at`.
- `src/main/java/.../api/HttpApiServer.java:612-622` → `bot.blockAt(bx,by,bz)`.
- `src/main/java/.../bot/BotPlayer.java:603-614` →
  `BuiltInRegistries.BLOCK.getKey(state.getBlock()).toString()` into `"block"`.

So the id in a `block_at` result is a `ResourceLocation` string, and that is
the only string the criteria ever compare. The code now accepts **both**
`minecraft:spawner` and `minecraft:mob_spawner`, so a real spawner matches
whichever spelling the registry hands back. That is the correct shape: it
does not depend on the probe being right about which spelling `getKey`
yields, because either one is covered. The prior defect class (silently
never matching a real spawner) is gone.

**What I verified, and its bound.** I could not re-run the live probe from
this environment (no running test server here). What I *can* say from the
tree:

- Every `mob_spawner` occurrence in the tree traces back to this one probe —
  there is no independent pin (`grep -rn mob_spawner` hits only
  `criteria_eval.py`, `test_stall_fixes.py`, and the old REVIEW-7ff54e2.md).
- `getKey(...).toString()` is the codebase's umbrella id accessor (items too,
  `TransmuteRegistry.java:102`), and the other set entries follow the
  ResourceLocation rather than Java constant names (e.g.
  `reinforced_deepslate`), so the vanilla fields agree with the docstring —
  spawner/mob_spawner is the lone divergence claimed.

None of this makes the guard wrong; it makes the *docstring's* attribution
unconfirmed-here. Recorded as N1-a below. Not a blocker.

### N1 mutant — the new test is load-bearing

Built four mutants on a scratch copy of the 73a379d tree (`/tmp/rr73`) and
ran `test_stall_fixes` under each, capturing the real rc:

| mutant | removes | rc | result |
|---|---|---|---|
| M1 | `minecraft:spawner` only | 1 | FAILED (failures=2) |
| M2 | `minecraft:mob_spawner` only | 1 | FAILED (failures=2) |
| M3 | `minecraft:moving_piston` | 1 | FAILED (failures=1) |
| M4 | `minecraft:reinforced_deepslate` (control) | 1 | FAILED (failures=1) |

Dropping either spawner spelling reddens (2 fails: the explicit-list loop and
the dedicated `test_both_spawner_spellings_are_unbreakable`). The commit's
"KILLS: dropping either spelling" holds. M4 is a control showing a
non-spawner entry also reddens the list test — the list is bound entry by
entry, not just for the new ones.

### Completeness test size, checked not quoted

Commit says "explicit list of all 16 entries". At the tip the set has
**16** members (`len(criteria_eval._UNBREAKABLE_BLOCKS) == 16`; `moving_piston`
and `mob_spawner` were added but `spawner` was already there and
`moving_piston` takes it to 16 — 15 prior + moving_piston). The explicit-list
loop in `test_stall_fixes.py:69-77` lists all 16 plus `mob_spawner` (a set
member, so consistent). No set member is unlisted. The commit's "16" is the
set size and the test covers it.

## N2 — the docstring: FIXED

`is_unbreakable`'s docstring no longer claims "hardness -1". It states the
rule the guard encodes — "digging cannot make it air" — and names
`nether_portal` and `light` as the two entries that are *not* hardness -1,
with the reason (portal replaced, light obeys place/light rules). Read at
`criteria_eval.py:67-84` at the rev. This is the accurate framing; the old
one was wrong for those two entries.

## Round-2 checks that stayed green

- `test_stall_fixes`: Ran 18, OK, rc=0.
- `test_dispatch_must_start`: ALL PASS, rc=0.
- `openspec validate slow-task-stalls-close-honestly --strict` in the tree
  that holds the rev (deepseek worktree): "Change ... is valid", rc=0.
  (My qwen worktree and an earlier wrong-name attempt both returned
  `Unknown item` — that is worktree/name, not validity; the by-name validate
  in the holding tree is the one that counts.)
- B1/B2/B3 and the (A)/(B) guard changes were verified in REVIEW-2d998ba.md at
  2d998ba; 73a379d does not touch `plan_orchestrator.py`, the spec, or the
  dispatch tests, so those verdicts carry forward unchanged.

## Non-blocking notes

**N1-a (docstring attribution).** The commit body says it placed
`minecraft:spawner`; the docstring says it placed `minecraft:mob_spawner` and
that this read back as `minecraft:spawner`. Those disagree on which spelling
was placed, and I cannot re-run the probe to settle it here. The guard's
behaviour is unaffected (both spellings accepted). If the builder still has
the probe session, worth pinning the exact command so the docstring records
the same act the commit describes. If not, fine to leave — the behaviour is
right either way.

**N1-b (comment polarity).** Inline comment at `criteria_eval.py:60`,
`"minecraft:spawner",  # reads back so; registry id is mob_spawner`, is
correct only if `block_at` genuinely returns the Java block name while
`data get block` returns the registry id. Given the producer code uses the
umbrella `getKey().toString()`, it is plausible but unconfirmed here. Left as
a note because it does not change any result; if the probe is re-pinned,
re-pin this comment too.

## What ships

No behavioural change beyond the set contents and the two new/changed tests.
The guard accepts a superset of real spawner ids, so the only observable
change is fewer false "impossible" verdicts on spawner cells — the intended
direction.

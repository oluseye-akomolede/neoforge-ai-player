# REVIEW — store-in-chest-followups spec at 04c414b

**Verdict: PASS** (spec-only change; no code in this rev)

Rev: `04c414b`, base `6a0d663`, branch `minecraft-wt-deepseek`.
Scope: `openspec/changes/store-in-chest-followups/` only — 4 files, +46/-30.
`openspec validate store-in-chest-followups --strict` → valid, rc=0.

This is the re-review of the five blockers I filed in `REVIEW-6a0d663.md`
(CHANGES NEEDED). Every one is now fixed, verified at the rev's own bytes and
against the real r3a3/r3a5 trial logs rather than taken on the commit message's
word.

## The five blockers, re-verified

### B1 — the r3a3 re-send count — FIXED

The spec now reads "re-sent five times (sends at `agent.log:124, :139, :202,
:215, :228`, ids 4-8, each failing at `:126/:141/:204/:217/:229`), then three
more at `28,132,18` (`:290, :303, :315`) — eight across two positions".

Checked against `/tmp/eval-trial-logs/r3a3-store_in_chest/agent.log`:

- `:124`, `:139`, `:202`, `:215`, `:228` are five `CONTAINER_PLACE` sends at
  `28,133,18`, accepted as ids 4, 5, 6, 7, 8.
- The matching failures are at `:126`, `:141`, `:204`, `:217`, `:229` — each
  "cannot place container at 28, 133, 18: position is not air".
- `:290`, `:303`, `:315` are three sends at `28,132,18`, ids 9, 10, 11; failures
  at `:292`, `:304`, `:317`.

Eight sends across two positions, five at the one named place. The old "seven
times" is gone (`grep -rn seven` over the change → no hits).

### B2 — the prompt-rule cite — FIXED

`grep -rn "l3_planner.py:396"` over the change → no hits. The rule is now cited
at `agent/planner.py:517` and `:681`, and both lines do carry it at this rev:
`:517` is the inventory section header "skip gathering steps for items already
owned", `:681` is "skip gathering for items already owned, use send_item to
share".

### B3 — "ascending id" — FIXED

`grep -rn "ascending id"` over openspec → no hits. The text now says
`getByDimension` (`ContainerRegistry.java:54-60`) iterates `containers.values()`
with no sort — hash-bucket order, not insertion and not id. That is what the
code does at the rev: `:54-60` is `for (ContainerEntry e : containers.values())`
over a `ConcurrentHashMap`, no sort.

### B4 — "most recently registered" vs "placed by" — FIXED

The bind now prefers the container at the coordinates a companion
`CONTAINER_PLACE` in the same plan placed, looked up by position, and says
explicitly NOT by `placedBy` or `createdAt`, naming the lookup-miss register
sites (`ContainerStoreBehavior.planLocated:371`, `ContainerWithdrawBehavior.java:73`)
and that nothing reads `placedBy`. That matches the source at the rev.

### B5 — the barrel destination — FIXED

The requirement no longer asserts the deposit landed in the barrel as a logged
fact; it says the log shows the chest at `1,118,0` placed but empty, a
coordinate-free store that completed `items_stored: 16`, and the barrel at
`-7,117,8` as the only container registered before the store — and that the
destination itself is an inference (empty chest + successful store + registry
order).

Verified in `r3a5-store_in_chest/agent.log` and `report.json`: `:74` barrel at
`-7,117,8` → `#1`; `:144-147` chest placed at `1,118,0`, `containers_placed: 1`;
`:155-156` the store accepted and completed `items_stored: 16`; `chest_scan`
`chests_found: 1`, `items_per_chest: {"1,118,0": 0}`. The log does not name the
destination, and the text no longer claims it does.

### Non-blocking — b2 premise — FIXED

The proposal and the l3-spec-driven-planning requirement no longer assert "the
bot held a chest". The premise is now the craft detour moving the bot out of
reach, with a parenthetical that the log does not record what the bot held when
the craft was proposed. That is the honest reading of r3a5.

## Other checks at the rev

- Timing figures ("~570s each against ~210s for the passes") hold:
  `report.json` `elapsed_s` — r3a3 568.8, r3a4 558.7, r3a1 203.8, r3a2 210.3.
- Remaining cites still resolve at this rev: `agent.py:3541` (the "No adjustment
  possible for" print), `agent.py:3814-3815` (container ops → `None`),
  `l3_planner.py:579` (`_synthesize_skill`), `:616` (the fold point).
- Scope: change-only. `git show --name-only 04c414b` → the four
  `openspec/changes/store-in-chest-followups/` files. No code moved.
- Open tasks stay unticked (1.2, 1.3, etc.); the tasks header still says
  "No task below is implemented in this change" — honest, since this is
  spec-first and each implementation gets its own review.

## Not established

- No code was implemented in this rev, so this PASS covers the spec text only.
  Whether the implementation later follows it is a separate review.
- The r3a3/r3a5 trial logs are the same evidence the previous review used; no
  new trial was run for this rev.

## Scope

Row: `qitem-20261214160410-ce284084a52996cc` (and the duplicate handoff row
4de3962e is blocked on it — closing this unblocks it).

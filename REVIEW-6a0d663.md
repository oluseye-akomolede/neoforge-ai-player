# REVIEW 6a0d663 — store_in_chest follow-ups (spec-first, no code)

**Verdict: CHANGES NEEDED**

Spec-only change: `openspec/changes/store-in-chest-followups/` — `proposal.md`,
`tasks.md`, and two spec deltas (`bot-behaviors`, `l3-spec-driven-planning`).
`tasks.md` line 3 says so explicitly: "Spec-first only at this point. No task
below is implemented in this change; each item's code follows its own review."
No file under `agent/` or `src/` is touched at this rev.

Reviewed at the rev's own bytes in a detached worktree at `6a0d663` (on
`origin/minecraft-wt-deepseek`). Every evidence cite below was opened at this
rev or against the trial log it names. The trial logs are at
`/tmp/eval-trial-logs/<trial>/agent.log`; durations and outcomes come from each
trial's `report.json`.

This is a requirements review. Nothing can be behaviour-tested because there is
no code; the question each blocker answers is whether the requirement rests on
evidence that exists and cites that resolve.

## Blockers

### B1 — "re-sent seven times" is five sends; the cited lines say five

`proposal.md:20-21` says the same `CONTAINER_PLACE` at `28,133,18` "was re-sent
seven times", and `specs/l3-spec-driven-planning/spec.md:21` says "re-sent
seven times (`agent.log:124, :139, :202, :215, :228`)".

The cited lines are **five**, and they are the five sends at `28,133,18`:

    r3a3-store_in_chest/agent.log:124  Directive sent: CONTAINER_PLACE {'target': 'minecraft:chest', 'x': 28, 'y': 133, 'z': 18} -> accepted (id=4)
    r3a3-store_in_chest/agent.log:139  ... -> accepted (id=5)
    r3a3-store_in_chest/agent.log:202  ... -> accepted (id=6)
    r3a3-store_in_chest/agent.log:215  ... -> accepted (id=7)
    r3a3-store_in_chest/agent.log:228  ... -> accepted (id=8)

Each fails three lines later ("position is not air" at `:126`, `:141`, `:204`,
`:217`, `:229`). `grep -c "not air"` on the whole log is 24: those 15 lines plus
nine more at the neighbouring position `28,132,18` (`:292`, `:304`, … — three
sends). So r3a3 is **five sends at `28,133,18`** plus **three at `28,132,18`**,
not seven at one place.

The defect is real and the requirement is right — the same position was sent
five times, refused five times. Only the number is wrong, and it is the number
an implementation test will be written against. Say five at `28,133,18` (and,
if the total matters, eight across the two positions).

### B2 — the `l3_planner.py:396` cite does not resolve to the rule it names

`specs/l3-spec-driven-planning/spec.md:73` says the prompt "already names the
general rule ... ('skip gathering for items already owned',
`agent/l3_planner.py:396`)".

At this rev `agent/l3_planner.py:396` is a comment in the arm-resolve block
("Deriving `requested` from the `arm` PARAMETER instead was wrong ..."). The
quoted text is not there. It is at `agent/planner.py:517` and `:681`:

    agent/planner.py:517  ## Bot's current inventory (skip gathering steps for items already owned)
    agent/planner.py:681  ## Current bot inventories (skip gathering for items already owned, use send_item to share)

Point the cite at `agent/planner.py:517` (or drop it). A reader who opens the
cited line finds unrelated prose about a model-arm bug.

### B3 — "iterates a ConcurrentHashMap by ascending id" is false

`specs/bot-behaviors/spec.md:13-14` says the registry "iterates a
`ConcurrentHashMap` by ascending id (`ContainerRegistry.java:54-60`)".

`ContainerRegistry.java:54-60` is real and is `getByDimension`. It does:

    for (ContainerEntry e : containers.values()) {
        if (e.dimension().equals(dimension)) result.add(e);
    }

`containers` is a `ConcurrentHashMap<Integer, ContainerEntry>` (`:21`). A
`ConcurrentHashMap` iterates in hash-bucket order, not insertion or id order,
and `getByDimension` does not sort. The first candidate `tickFindContainer`
takes is therefore whatever `.values()` yields first — in practice the map's
bucket order, not "the smallest id".

The requirement that follows (prefer the plan-placed container, then the most
recently registered by this bot, then nearest) is implementable: `ContainerEntry`
carries `id`, `placedBy` and `createdAt`, and ids come from a monotonically
increasing counter. But the sentence that justifies it describes an ordering
the code does not have. Delete the "by ascending id" claim and say what the
code does (the map is iterated with no sort, so which entry is first is
arbitrary); the new requirement can then state the explicit preference the
code lacks.

### B4 — "most recently registered by this bot" is not "the container this plan placed"

The requirement says "the container this plan placed" and then defines it as
"the container most recently registered by this bot in this dimension"
(`spec.md:10-12`), and the bind order's step 2 repeats that definition.

`ContainerRegistry.register(pos, dimension, placedBy)` has two kinds of caller:

- **placement** — `ContainerPlaceBehavior.java:118`, `StoreAllBehavior.java:332`,
  `ContainerStoreBehavior.java:285` (the bot wrote the block);
- **lookup miss** — `ContainerStoreBehavior.planLocated:371` and
  `ContainerWithdrawBehavior.java:73`: the bot probes a position, finds a
  container someone else placed, and registers it with `placedBy = bot` and a
  fresh `createdAt` (`System.currentTimeMillis()` at registration).

`placedBy` is set at `ContainerRegistry.java:26` and read nowhere in the tree
(`grep -rn "placedBy()"` is empty). So "most recently registered by this bot"
can select a container the bot only *found*, and that container's `createdAt`
is newer than the chest the plan placed. The requirement's own words ("the
container this plan placed") are the right target; the operational definition
attached to them is not. Bind to the position a companion `CONTAINER_PLACE` in
the same plan placed, and keep `placedBy`/`createdAt` out of it — or make
registration distinguish placement from discovery and filter on that.

### B5 — the r3a5 destination is inferred from registry order, not recorded

`specs/bot-behaviors/spec.md:15-17` says the store "deposited its 16
cobblestone into a barrel at `-7,117,8` ... because that barrel was registered
first".

r3a5 supports: the store was coordinate-free and completed (`agent.log:155-156`,
`{'items_stored': 16}`); the chest this plan placed is at `1,118,0`
(`:144-147`, `containers_placed: 1`); the report's `chest_scan` reports
`chests_found: 1`, `items_per_chest: {'1,118,0': 0}` — the chest is empty. The
log does **not** name the destination container anywhere. The barrel at
`-7,117,8` is discovered at `:74` and given id `#1`; it is the only container
registered before the store. So the barrel is a sound inference from the code
path (`getByDimension().values()` → first entry with space), not a line in the
log.

That is still evidence worth building a requirement on — but write it as what
it is. Say the log records the chest EMPTY and a store that reported success,
name the barrel as the container the registry order points at, and do not
claim the log shows the deposit. An archivist quoting this will quote the
sentence that sounds like a log line.

## Non-blocking

- `ContainerStoreBehavior.java:95` and `:121` resolve and say what the delta
  says they say. The Java path in the prose is `brain/behavior/`, not
  `brain/`; use the real one if a full path is shown.
- The two `agent.py` cites in the b1 requirement are accurate at this rev:
  `:3541` is the "No adjustment possible for" print and `:3814-3815` is the
  `CONTAINER_PLACE`/`CONTAINER_SEARCH`/`CONTAINER_STORE`/`CONTAINER_WITHDRAW`
  early `return None`. The mechanism the requirement describes is real.
- Timing claim holds: r3a3 and r3a4 took 568.8s and 558.7s against 203.8s and
  210.3s for the two passes (r3a1, r3a2), from `report.json`. "two trials that
  failed this way" is exact for r3a.
- b2's log cites are real: `skill-synthesize: ('CRAFT', 'CONTAINER_PLACE')`
  at `:104`, the CRAFT+CONTAINER_PLACE skill at `:106`, the walk to the
  crafting table at `:109`, and the resulting "out of reach" at `:124-128`.
- **b2's premise — "even though the bot held a chest" — is not evidenced by
  the r3a5 log.** The task gives the bot 16 cobblestone, not a chest
  (`task_suite.py:338`, `setup_inventory=({"item_id": "minecraft:cobblestone",
  "count": 16},)`). The only chest record is the report's END state
  (`inventory: {'minecraft:chest': 1}`), taken after the craft-and-place
  sequence, so it cannot show what was held before the `CRAFT` step. The log
  does show the craft step running ("Channeling materials for
  minecraft:chest" `:107`, then the crafting table `:109`). Either find a log
  that records the inventory at that moment or reword the scenario so it does
  not rest on "already held" being a fact of r3a5.

## Not established

- No code at this rev, so nothing is behaviour-tested. The requirements are
  checked for evidence, cite accuracy and implementability, not against a
  running implementation.
- No trial has been run against the follow-up behaviour — by construction,
  since no code exists at this rev.
- I did not run any agent or Java test suite (there is no code change to run).

## Scope

Both queue rows for this change (`qitem-20261214155036-7ff9cf8b1b532c4c` and
`qitem-20261214155040-016f0f8c48dadcc8`) are addressed by this one review.

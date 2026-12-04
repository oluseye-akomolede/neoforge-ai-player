# Tasks — gather-not-channel

Spec first (owner rule). Root cause is established; see `proposal.md`.

## 1. Spec

- [x] 1.1 `bot-behaviors` delta: block identity matching, with `log`/`iron_ore`
      family scenarios kept next to the `stone`/`stone_bricks` scenario
- [x] 1.2 `bot-behaviors` delta: `items_collected` counts mined drops only
- [x] 1.3 `bot-behaviors` delta: incomplete gathering is not SUCCESS
- [x] 1.4 `l3-spec-driven-planning` delta: provisioning never fills a gather
      target
- [x] 1.5 `openspec validate gather-not-channel --strict`

## 2. Code — mod (`MineBehavior.java`)

- [x] 2.1 Replace the `contains`-based match in `matchesBlock` with
      identity/family matching: `stone` matches only stone; `iron_ore` still
      matches `deepslate_iron_ore`; `log` still matches `oak_log` etc.
- [x] 2.2 `tickMining`: count `items_collected` from drops actually delivered,
      not from drops computed
- [x] 2.3 No-tool honesty: a break that yields nothing is not progress; after
      `EMPTY_BREAKS_BEFORE_FAIL` consecutive empty breaks, FAIL with a reason
      naming the missing tool. Craft/obtain routing is not added (see the
      proposal's "Known limit").
- [x] 2.4 Do not add task-name-specific code and do not change any grading or
      world-check predicate

## 3. Code — agent (`plan_orchestrator.py`)

- [x] 3.1 `_provision_materials`: exclude any material a directive in the same
      subtask is itself gathering (MINE/FARM target, and the item it drops)
- [x] 3.2 Keep provisioning for consumers (BUILD/CRAFT inputs) unchanged

## 4. Tests, each shown to redden against a mutant

- [x] 4.1 `MineBlockIdentityTest`: `stone` rejects `stone_bricks`,
      `smooth_stone`, `cobblestone`
- [x] 4.2 `MineBlockIdentityTest`: `log` matches `oak_log`/`birch_log`;
      `iron_ore` matches `deepslate_iron_ore`
- [x] 4.3 `test_gather_not_channel`: `_provision_materials` prepends no CHANNEL
      for a MINE target — mutant: gather exclusion removed → RED
- [x] 4.4 `test_gather_not_channel`: a BUILD material is still channelled —
      mutant: over-exclude everything → RED
- [x] 4.5 `test_gather_not_channel`: the drop id is guarded too, not just the
      block id — mutant: guard only the block id → RED (3 tests)

Mutation record:
Python (`test_gather_not_channel.py`, 7 tests) — M1 drop the guard → RED;
M2 treat every subtask as a gather → RED; M3 guard only the block id → 3 RED;
restored → 7/7 OK.

Java (`MineBlockIdentityTest`, 6 tests) — JM1 restore the shipped
`blockId.contains(search)` → `stone_does_not_match_stone_bricks` RED (1 of 6).
The other 5 stay green under JM1 **by design**: each names a different wrong
implementation, so JM1 is not the mutant it kills. JM2 covers those:

- JM1 `return contains(...)` → RED: `stone_does_not_match_stone_bricks`
- JM2 identity only (family/ore matching removed) → RED:
  `log_still_matches_the_log_family`, `iron_ore_still_matches_its_deepslate_variant`
- restored → 9/9 OK

Every test is killed by at least one mutant, and no test is green under both
mutants in a way that would make it decorative.

## 5. Local runs

- [ ] 5.1 `(ulimit -v 4194304; nice -n 19 ...)` for Python tests
- [ ] 5.2 Gradle: `-Xmx2g`, `--max-workers=2`, `nice -n 19` (never `ulimit -v`)
- [ ] 5.3 Bounded local eval only; one eval pod at a time

## 6. Review and hand-back

- [ ] 6.1 Reviewer PASS against the spec
- [ ] 6.2 Commit on `minecraft-wt-deepseek` and push
- [ ] 6.3 Hand the row back to `minecraft-lead` with the commit and the root
      cause. Do NOT build or push an eval image; the lead does the eval image
      build (`eval-<sha>`, never `agent:latest`)

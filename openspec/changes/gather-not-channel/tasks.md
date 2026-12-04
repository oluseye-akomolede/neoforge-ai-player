# Tasks — gather-not-channel

Spec first (owner rule). Root cause is established; see `proposal.md`.

## 1. Spec

- [ ] 1.1 `bot-behaviors` delta: block identity matching, with `log`/`iron_ore`
      family scenarios kept next to the `stone`/`stone_bricks` scenario
- [ ] 1.2 `bot-behaviors` delta: `items_collected` counts mined drops only
- [ ] 1.3 `bot-behaviors` delta: incomplete gathering is not SUCCESS
- [ ] 1.4 `l3-spec-driven-planning` delta: provisioning never fills a gather
      target
- [x] 1.5 `openspec validate gather-not-channel --strict`

## 2. Code — mod (`MineBehavior.java`)

- [ ] 2.1 Replace the `contains`-based match in `matchesBlock` with
      identity/family matching: `stone` matches only stone; `iron_ore` still
      matches `deepslate_iron_ore`; `log` still matches `oak_log` etc.
- [ ] 2.2 `tickMining`: count `items_collected` from drops actually delivered,
      not from drops computed
- [ ] 2.3 No-tool honesty: if the mined drops are not obtainable (the bot lacks
      a tool that can harvest the block), do not count the break as progress and
      do not return SUCCESS. Take the craft/obtain route if one exists, else
      FAIL with a reason naming what is needed
- [ ] 2.4 Do not add task-name-specific code and do not change any grading or
      world-check predicate

## 3. Code — agent (`plan_orchestrator.py`)

- [ ] 3.1 `_provision_materials`: exclude any material a directive in the same
      subtask is itself gathering (MINE/FARM target, or the item of a gather
      criterion) from the channel list
- [ ] 3.2 Keep provisioning for consumers (BUILD/CRAFT inputs) unchanged

## 4. Tests, each shown to redden against a mutant

- [ ] 4.1 Unit: `stone` search rejects `stone_bricks` (reddens on the old
      `contains` match)
- [ ] 4.2 Unit: `log` search still matches `oak_log`; `iron_ore` still matches
      `deepslate_iron_ore` (reddens if the family rule is over-tightened)
- [ ] 4.3 Unit: `_provision_materials` prepends no CHANNEL for a MINE target
      (reddens against the current code)
- [ ] 4.4 Unit: `_provision_materials` still prepends a CHANNEL for a BUILD
      material (guards against over-excluding)
- [ ] 4.5 Unit: an incomplete gain does not report SUCCESS

Each new test must be shown failing against the pre-fix code (or a reverted
mutant) before it is counted as evidence.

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

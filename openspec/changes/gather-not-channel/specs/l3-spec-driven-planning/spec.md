## ADDED Requirements

### Requirement: Provisioning Never Fills a Gather Target

Material pre-provisioning (`_provision_materials`) exists to give a *consumer*
of material — a BUILD, a CRAFT — stock it cannot produce itself. It MUST NOT
pre-fill a *producer*: any material that a directive within the same subtask is
itself meant to acquire (a MINE or FARM target, or the item of an inventory
criterion that the subtask's own directives gather) MUST NOT be channelled by
pre-provisioning.

Provisioning MUST NOT make a gather subtask's criterion satisfiable out of
channelled stock. A criterion such as "inventory has at least 16
minecraft:cobblestone" must be met by the subtask doing its work, not by L2
handing it the result first.

When a subtask needs a material both as a gather target and as an input to a
consuming directive in that same subtask, provisioning MUST still not channel
it: the gather produces it, and a genuine shortfall is a failure to replan, not
something to conjure past.

#### Scenario: A mine subtask is not pre-funded
- GIVEN a subtask whose directive is `MINE stone 16`
- AND the bot holds no stone
- WHEN L2 prepares the subtask's directives
- THEN no CHANNEL for `stone` is prepended for that subtask

#### Scenario: A build subtask is still provisioned
- GIVEN a subtask whose directive is a BUILD needing 64 `quartz_block`
- AND the bot holds none
- WHEN L2 prepares the subtask's directives
- THEN a CHANNEL for `quartz_block` is still prepended

#### Scenario: A gather criterion is not satisfied by channelled stock
- GIVEN a MINE subtask whose criterion is "inventory has at least 16
  minecraft:cobblestone"
- WHEN the subtask's work yields no cobblestone
- THEN the criterion MUST NOT be satisfied by any material that was channelled
  for that subtask

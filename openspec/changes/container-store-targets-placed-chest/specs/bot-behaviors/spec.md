# Delta for bot-behaviors

## ADDED Requirements

### Requirement: CONTAINER_PLACE honours its named position

A `CONTAINER_PLACE` directive MAY carry coordinates. When all three of `x`, `y`,
`z` are present, those coordinates name the block the chest MUST be conjured
into, and the behaviour MUST place exactly there or fail. It MUST NOT substitute
a different position derived from where the bot happens to stand or which way it
faces.

A place with coordinates whose named block is not placeable — because it is not
air, or because it is out of the bot's reach — MUST fail with a reason naming the
position. It MUST NOT fall back to the block in front of the bot, the block above
it, or the bot's own cell. Reporting success for a chest conjured somewhere else
is the defect this requirement removes: a plan that names a position is not
served by a chest at a different one, however successfully the conjuring itself
completes.

Coordinates are all-or-none, on the same rule as the store. A directive carrying
some but not all of `x`, `y`, `z` MUST be treated as carrying no coordinates at
all, and is logged as such. A partial set is never half-used.

A place with no coordinates keeps today's behaviour: it conjures a chest at the
block the bot faces, falling back to the block above and then its own cell. That
path is what serves an order that asks for a chest without naming a place.

A place that reports success MUST leave a chest at the position it reports. The
behaviour MUST NOT report `containers_placed` for a successful place unless the
world accepted the chest placement at that position. The evidence is the level's
own result for the placement call (`setBlock` returning true), not a read-back of
the block state: the read-back is what made the earlier check unfirable, and a
block entity conjured in the same tick is not reliably visible to a subsequent
read anyway.

#### Scenario: A place with coordinates conjures at exactly that block
- GIVEN a `CONTAINER_PLACE` carrying `x`, `y`, `z` at a block that is air and within reach
- WHEN the behaviour runs
- THEN it conjures the chest into that block, regardless of where the bot stands or faces
- AND `containers_placed` reports it, on the evidence above (not a read-back of
  the block, which this behaviour does not perform)

#### Scenario: A named position that is not placeable fails, it does not fall back
- GIVEN a `CONTAINER_PLACE` carrying coordinates whose named block is not air,
  or is out of the bot's reach
- AND the block in front of the bot is air
- WHEN the behaviour runs
- THEN it does not conjure a chest in front of the bot, above it, or in its own cell
- AND it fails with a reason naming the position it was told to use
- AND it does not report `containers_placed`

#### Scenario: A place never reports success for a chest that is not there (2026-12-12, r3a3)
- GIVEN a `CONTAINER_PLACE` carrying coordinates at a named position
- WHEN the behaviour reports `containers_placed` as complete
- THEN the block at that named position is a chest
- AND a run that reports the place complete while the named block is air is a
  failure of this requirement, not a success

#### Scenario: A place with no coordinates still conjures in front of the bot
- GIVEN a `CONTAINER_PLACE` with `target` and no coordinates
- WHEN the behaviour runs
- THEN it conjures the chest at the block the bot faces, as today
- AND this path is unchanged by this requirement

#### Scenario: A partial coordinate set is not half-used on a place
- GIVEN L3 emits a `CONTAINER_PLACE` carrying some but not all of `x`, `y`, `z`
- WHEN the directive is prepared for dispatch
- THEN it is treated as carrying no coordinates
- AND it follows the coordinate-less path, with a log line recording the partial
  set and which components were present

### Requirement: A skill's failure reason names the failing child's reason

When a skill's child behaviour fails with a failure reason, the skill MUST carry
that reason through to its own progress, so the reason a skill failed is the
reason its child failed. Replacing it with a generic `skill failed` MUST NOT
happen when the child supplied a specific reason.

The reason is what lets an operator tell why a step failed. A wrapper that
discards it leaves the operator with "skill failed" and no way to act, and it
also discards the reason a later reader needs to diagnose the step.

#### Scenario: A child's named failure reaches the eval
- GIVEN a skill whose sequence is `[CONTAINER_PLACE, CONTAINER_STORE]`, both
  carrying the same `x`, `y`, `z`
- AND the place child fails with a reason naming the position
- WHEN the skill fails
- THEN the skill's failure reason is the place child's reason
- AND it is not the generic `skill failed`
- AND the eval log shows that reason

#### Scenario: A child with no reason of its own still reports a failure
- GIVEN a skill child that fails without setting a failure reason
- WHEN the skill fails
- THEN the skill sets a generic reason, so the failure is still legible
- AND it does not report success

### Requirement: A skill ends its child visibly, naming the cause

A skill that fails MUST leave a record that says which of the two ways it ended:
the child failed on its own, the child was stopped while still running, or the
child raised an exception. Today all three collapse into `skill failed`, so an
operator cannot tell them apart and a reader cannot tell a defect from an abort.

Stopping a child that is still `RUNNING` MUST be logged with the reason the
caller stopped it. An exception escaping a child's `tick` MUST be logged with its
message and recorded as the skill's failure reason, so it is not lost. Both are
diagnostic records only: neither changes what the skill does.

Naming the cause matters because "no failure reason" is not evidence of one
cause. A stopped child and a throwing child both leave no reason of their own, so
absence alone cannot distinguish them; only a record made at the moment of ending
can.

#### Scenario: Stopping a running child names the stopper
- GIVEN a skill whose place child is running its channel
- WHEN the skill is stopped and that child was still `RUNNING`
- THEN one line is logged saying the running child was stopped
- AND the line carries the caller's stated reason for stopping
- AND the skill's own behaviour is unchanged by the record

#### Scenario: An exception from a child becomes the stated reason
- GIVEN a skill whose child's `tick` throws
- WHEN the skill observes the exception
- THEN the exception's message is logged
- AND it is recorded as the skill's failure reason
- AND the skill does not report success

### Requirement: CONTAINER_STORE honours its named position

A `CONTAINER_STORE` directive MAY carry coordinates. When it does, those
coordinates name the container the store MUST target, and the behaviour MUST
store into a container at that position or fail.

A store with coordinates MUST NOT fall through to the registry search when the
named position holds no storage block. Depositing into a different container and
reporting success is the defect this requirement removes: the task that asked for
the items to be put in a particular chest is not served by putting them somewhere
else, however successfully the transfer itself completes.

A store with no coordinates keeps today's behaviour: it searches the registry for
a container in the bot's dimension and, finding none, conjures one. A store
against a pre-existing chest is served by that path and needs no coordinates.

When a named position holds no storage block, the failure reason MUST name the
position, so the operator can tell "the chest is not there" from "the bot had
nothing to store".

#### Scenario: A store with coordinates targets that container
- GIVEN a `CONTAINER_STORE` carrying `x`, `y`, `z` at which a chest was placed
- AND the bot holds 16 cobblestone
- WHEN the behaviour runs
- THEN it paths to that position and deposits there
- AND `items_stored` reports what it moved into that chest
- AND reading that position afterwards finds the items

#### Scenario: A named position with no container fails, it does not store elsewhere
- GIVEN a `CONTAINER_STORE` carrying coordinates at which the block is not a
  storage block
- AND another registered container exists in the dimension
- WHEN the behaviour runs
- THEN it does not deposit into the other container
- AND it fails with a reason naming the position it was told to use
- AND it does not report success

#### Scenario: A store with no coordinates still searches the registry
- GIVEN a `CONTAINER_STORE` with `target` and `count` and no coordinates
- WHEN the behaviour runs
- THEN it searches the registry for a container in the bot's dimension, as today
- AND this path is unchanged by this requirement

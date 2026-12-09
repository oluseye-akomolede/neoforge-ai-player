# Delta for bot-behaviors

## ADDED Requirements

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

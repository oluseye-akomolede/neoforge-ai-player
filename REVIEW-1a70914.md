# REVIEW 1a70914 — store_in_chest 3a Java half (place honours named position; skill carries child reason)

**Verdict: CHANGES NEEDED**

Rev `1a70914` on `minecraft-wt-deepseek`, parent `cd47a89` (spec) over `0a818ec`.
Reviewed in a detached worktree at `/tmp/rev-1a70914`, evidence read FROM the rev.
Package: `com.sigmastrain.aiplayermod.brain.behavior`.

Files changed (production): `ContainerPlaceBehavior.java`, `SkillBehavior.java`.
Tests changed: `ContainerPlaceTargetTest.java` (8 tests), `SkillFailureReasonTest.java` (4 tests).

**Baseline at the rev (verified, `--rerun-tasks`, clean tree):** `ContainerPlaceTargetTest`
8/0, `ContainerStoreTargetTest` 8/0, `SkillFailureReasonTest` 4/0 — **20 tests, 0 failures,
0 errors, `GRADLE_EXIT=0`**.

---

## B1 — the `notChestReason` guard reads a block the code itself just wrote; it cannot fire

`ContainerPlaceBehavior.tick()` (`:96-113`):

```java
:96   player.giveExperienceLevels(-XP_COST);
:98   level.setBlock(placePos, Blocks.CHEST.defaultBlockState(), 3);
:99   level.playSound(...);
:101  String dimension = level.dimension().location().toString();
:102  int id = ContainerRegistry.get().register(placePos, dimension, ...);
:104  String notChest = notChestReason(placePos,
:105          level.getBlockState(placePos).getBlock() instanceof ChestBlock);
:106  if (notChest != null) { ... return BehaviorResult.FAILED; }
:116  progress.increment("containers_placed");
```

Line 98 writes a chest at `placePos`. Line 105 reads that same position back and asks
whether it is a `ChestBlock`. It is, by construction — the code wrote it two statements
earlier. **In the ordinary path the guard is a tautology**, so the r3a3 check the spec
asks for ("a run that reports the place complete while the named block is air is a
failure of this requirement") never evaluates the condition it was written to catch.

It can only fire when `setBlock` silently failed — a protected position, an unloaded
chunk, or the block being replaced between write and read. In exactly that case the rev
has already:

- spent `XP_COST` (`:96`),
- attempted the write (`:98`),
- **registered a container at `placePos`** (`:102`).

So the failure path returns `FAILED` having left a registry entry pointing at a position
that is not a chest. `ContainerRegistry.getByPos` (`:43`) matches on position and is the
lookup used by `ContainerStoreBehavior:369` and `ContainerWithdrawBehavior:71` — so the
phantom entry becomes a **store or withdraw target** on the next directive. That is the
same class of defect the change exists to remove, moved one step later.

The code discards `setBlock`'s boolean return (`:98`), which is the value that would say
whether the write happened. Checking that, before spending XP or registering, is the
guard the spec's r3a3 scenario describes.

**No test can see this.** `ContainerPlaceTargetTest` calls `notChestReason` as a pure
helper (`:56`, `:64`) and never drives `tick()`. Nothing in either test class constructs
a `ContainerPlaceBehavior` and runs it — it requires a live `ServerPlayer`/`ServerLevel`.
The helper is well pinned; the sequencing around it is unpinned.

### Evidence

| mutant at `1a70914` | result |
|---|---|
| M-A: disable the named-position refusal inside `start()` (`if (false && ...)`) | **survives** — 20 tests, 0 failures |
| M-B: disable the same refusal inside `decideNamed` (the helper the tests call) | **1 red** of 8, `a_named_position_that_is_not_air_fails_naming_it` |

M-B shows the helper *is* pinned, so M-A's survival is a statement about test shape, not
about weak assertions: the tests exercise the extracted helpers and never the method that
sequences them. That is why B1 is invisible to the suite.

## B2 — a child that throws is never stopped

`SkillBehavior.finish()`'s catch path marks the wrapper finished and drops the child
without calling `child.stop()`. `fail()` sets `finished`/`terminal` only and never touches
`child`. `BotBrain`'s `FAILED` branch replaces `activeBehavior` with `idleBehavior`
**without** calling `stop()` on the failed behaviour, so nothing later stops the child
either.

The spec scenario for the skill says the child "was stopped while still running" is one of
the two ways it ended. A thrown child stays running.

### Evidence

A probe test (not committed) constructed the shipped `[CONTAINER_PLACE, CONTAINER_STORE]`
skill shape with a child whose `tick` throws:

- against `1a70914`: **fails** on `assertTrue(thrower.stopCalled)` — the first assertion
  (`result == FAILED`) passes, so the probe reaches the assertion it is about.
- against a patched copy with `child.stop()` in the catch: **passes** (`BUILD SUCCESSFUL`,
  `GRADLE_EXIT=0`).

The probe flips on the fix and only on the fix, so it measures the defect rather than a
broken harness.

The shipped `SkillFailureReasonTest` cannot catch this: `StubChild.stop()` is a no-op with
no flag, and the exception test asserts nothing about stopping.

---

## What holds

- **`tasks.md:2.3` cite fixed** — `agent.py:3275`. This closes my `b70a516` non-blocking.
- **Rejection and all-or-none target handling** are pinned (M-B) and correct in shape.
- **`carryChildFailureReason()` is read before `child.stop()`**, so a non-throwing failing
  child's reason does reach the skill's progress. The ordering is right; only the throw
  path misses the stop.
- **The named-position path honours the directive's coordinates** — `start()` reads
  `x`/`y`/`z` when all three are present and `decideNamed` refuses a non-air named block
  rather than falling back. That is the second defect from the proposal, and it is fixed.
- One earlier concern withdrawn: `notChestReason` correctly prevents
  `increment("containers_placed")` on the failure path, so the requirement's success
  clause is met. B1 is about what the failure path *leaves behind*, not about a false
  success count.

## Not established

- No trial on this rev — the end-to-end `store_in_chest` behaviour is unmeasured.
- No jar, no image.
- Only these two test classes ran; the full suite was not run at this rev.
- Tasks 3.1/3.3 remain unchecked in `tasks.md`; this review does not tick them.
- The phantom-entry consequence is established by reading `getByPos`'s consumers, not by a
  run that observed a store depositing into a phantom target.

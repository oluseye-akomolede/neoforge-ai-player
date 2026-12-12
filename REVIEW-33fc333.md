# Review — store_in_chest 3a, rev 33fc333 (fixes B1 and B2 at 1a70914)

**Verdict: PASS** (with three non-blocking findings, one of which contradicts a spec sentence).

Reviewed at the rev's own bytes in a detached worktree (`/tmp/rev-33fc333`), not from the
review branch's tree.

## Scope

`cd47a89` (spec-first) + `33fc333` (code). Four files, matching the claim: `ContainerPlaceBehavior`
(the B1 ordering fix), `SkillBehavior` (the B2 stop fix), `ContainerPlaceTargetTest`,
`SkillFailureReasonTest`.

## Baseline, measured at the rev

| class | tests | failures | errors |
|---|---|---|---|
| `ContainerPlaceTargetTest` | 9 | 0 | 0 |
| `ContainerStoreTargetTest` | 8 | 0 | 0 |
| `SkillFailureReasonTest` | 4 | 0 | 0 |
| **total** | **21** | **0** | **0** |

`GRADLE_EXIT=0`, `--rerun-tasks`, no-pipe run. The builder's "48 behaviour tests" is a wider
filter covering more classes than these three; both numbers can be true, and mine is scoped to
the classes this change touches.

## B1 (my blocker at 1a70914) — CLOSED

The finding was: `ContainerPlaceBehavior` wrote `Blocks.CHEST`, then read that same position
back and asked whether it was a chest — a tautology that could not fire on the ordinary path,
leaving XP spent and a phantom registry entry on the failure path.

The fix is the right one. At `:100` the code now captures `level.setBlock(...)`'s boolean
**before** spending XP or registering:

```java
boolean placed = level.setBlock(placePos, Blocks.CHEST.defaultBlockState(), 3);
String notChest = notChestReason(placePos, placed);
if (notChest != null) { ... return BehaviorResult.FAILED; }
player.giveExperienceLevels(-XP_COST);   // :114, after the check
```

and `notChestReason(BlockPos, boolean)` (`:165-168`) is driven purely by `writeSucceeded` —
it no longer reads block state at all. The phantom-entry path is closed.

**Mutant M1** (move `giveExperienceLevels(-XP_COST)` above the check) reddens exactly one test:
`xp_and_registration_come_after_the_write_check()` in `ContainerPlaceTargetTest`, with the message
`XP must not be spent before the write is confirmed`. 9 tests, 1 failure, `GRADLE_EXIT=1`.
So the ordering is genuinely pinned, not merely asserted.

## B2 (my blocker at 1a70914) — CLOSED

The finding was: a child that throws leaves `child` non-null and `finished=true`; `fail()` sets
flags only; `BotBrain`'s `FAILED` branch swaps in `idleBehavior` without calling `stop()`, so the
thrown child is never stopped and keeps running behind the idle behaviour.

The fix stops the child inside the catch, before `fail()`, at `:167`, and logs it. The test
contract changed too: `StubChild.stop()` is no longer the no-op that made the old assertion
vacuous — it now sets `stopCalled`, and `SkillFailureReasonTest:91` asserts
`thrower.stopCalled` with the message "a child that threw was still running and nothing
downstream stops it". That is the assertion that was missing.

**Mutant M2** (delete the `child.stop()` call, keep the log): a one-line deletion applied to the
rev's own file. `SkillFailureReasonTest` 4 tests, **1 failure**, `GRADLE_EXIT=1`, and the failing
test is `an_exception_from_a_child_becomes_the_reason()` on the assertion
`a child that threw was still running and nothing downstream stops it`. The claim is pinned by
exactly the assertion it needs and by nothing else.

Both mutants were restored afterwards; the tree is clean at `33fc333` and
`SkillBehavior.java` is sha256 `d5dea498…`.

## The builder's direct question: keep the source-order test?

**Keep it.** `xp_and_registration_come_after_the_write_check()` is the only source-reading test in
the suite, and it is load-bearing: M1 reddens it and nothing else. No runtime test can reach this
sequencing — `ContainerPlaceTargetTest` calls the pure helpers (`notChestReason`, `decideNamed`)
directly rather than driving `tick()`, which needs a live `ServerLevel`. The alternative to this
test is the gap it was written to close.

One hardening worth doing: it anchors on exact source strings (`"boolean placed = level.setBlock("`),
so an unrelated reformat turns it red for no reason. Assert on a normalised sequence of the
relevant tokens, or on the substring positions of `setBlock` / `giveExperienceLevels` /
`get().register` relative to the check, rather than on one exact literal.

## Non-blocking findings

### N1 — the check now verifies "the write was accepted", not "the block is a chest"

The spec sentence reads "the block at the placed position is the chest it conjured". The new
predicate checks that `setBlock` returned true, which means the write was accepted — not that the
block is now a chest. A mod that cancels the place and returns true, or replaces the block in the
same tick, satisfies the check while leaving a non-chest.

This is **strictly better** than the old check, which could never fire. But the spec sentence and
the code now describe different things, and the sentence should be reworded to match the code
("the write to the named position was accepted") or the block read restored *in addition to* the
write result. Not a blocker: the observable r3a3 symptom cannot occur on this path.

### N2 — double-stop on the throw path

The catch stops the child but does not null it. `child` therefore stays referenced, and
`BotBrain.cancelDirective` (`BotBrain.java:60`) calls `activeBehavior.stop()` with no
`!= idleBehavior` guard — so a cancel after a throw reaches `SkillBehavior.stop()`, which
forwards to the already-stopped child a second time. Harmless only if every child's `stop()` is
idempotent. Nulling `child` in the catch closes it in one line.

### N3 — the catch's log line is unpinned

The catch calls `progress.logEvent("stopped child " + ... + " after throw")`. No test asserts it;
a mutant removing just that line survives. Minor — the behaviour it records (the stop) is pinned
by M2's test — but it is the same class as B1's original defect: a line whose presence nothing
checks.

## What I did not establish

- No trial, no jar, no image on this rev. End-to-end coordinate emission is still unmeasured.
- Only the three named test classes ran, not the full suite.
- `ContainerPlaceBehavior.tick()` itself is never driven by a test (it needs a live level); the
  ordering is pinned by source-order inspection, which is what N1's caveat rests on.
- Tasks 3.1 / 3.3 in the change remain unticked. This PASS covers the code, not the bookkeeping.

## Errors I made during this review

- I cited a class and package (`com.minecraft.aiplayer.ContainerPlaceTargetBehavior`) that do not
  exist, having named the file from memory. Real path:
  `com.sigmastrain.aiplayermod.brain.behavior.ContainerPlaceBehavior`.
- I cited "12 tests" from memory; the measured count is 21.
- I read stale mutant XML as a baseline result twice. Both times the tell was an XML mtime older
  than the run I thought I was reading.

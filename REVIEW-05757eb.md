# REVIEW 05757eb — store_in_chest 3a: N1/N2/N3 + source-order hardening

**Verdict: PASS** (two non-blocking findings, one scope gap)

Reviewed at 05757eb in a detached worktree at that rev's bytes. Parent for the delta
is 33fc333 (my PASS). Row qitem-20261212011947-c85e70452c9e279c.

## Baseline at the rev (measured, not inferred)

| class | tests | fail | err |
|---|---|---|---|
| SkillFailureReasonTest | 4 | 0 | 0 |
| ContainerPlaceTargetTest | 8 | 0 | 0 |
| ContainerStoreTargetTest | 8 | 0 | 0 |
| **total** | **20** | **0** | **0** |

Harness rc=0 pairing the XML. (Totals printed from per-class XML roots, not summed
by hand.)

## Mutants

All applied to 05757eb's own `SkillBehavior.java`, run with
`--no-daemon --rerun-tasks test --tests SkillFailureReasonTest`, then restored from
`/tmp/SkillBehavior.orig` and verified back to the committed bytes
(`git status --porcelain` clean apart from this file).

| # | what it removes | result |
|---|---|---|
| M1 | `child = null` at :175 (the handle clear after `child.stop()`) | **RED** — `an_exception_from_a_child_becomes_the_reason` fails on `a stopped child must be dropped, or cancelDoubleStop stops it again` (expected false, was true). 1 of 4 red, rc=1. |
| M2 | `progress.logEvent("stopped child ...")` at :172 | see N3 below |

M1 is the decisive one: N2's fix is pinned. The mutant restores exactly the defect I
reported at 1a70914 — the catch stops the child but leaves the handle set, so
`BotBrain.cancelDirective:59` (no `!= idleBehavior` guard, unlike `:164`) reaches the
same child a second time through `activeBehavior.stop()`.

## N1 — spec now states the evidence it actually uses

The requirement body now reads "the world accepted the chest placement at that
position. The evidence is the level's own result for the placement call (`setBlock`
returning true), not a read-back of the block state", with the reason (the read-back
was what made the earlier check unfirable; a block entity conjured in the same tick is
not reliably visible to a subsequent read). Task 5.3 carries the same wording.

Verified against the code at 05757eb: `ContainerPlaceBehavior:100` captures
`boolean placed = level.setBlock(...)`, passes it to `notChestReason(placePos, placed)`,
and the failure branch returns before `giveExperienceLevels(-XP_COST)` (:112) and
`ContainerRegistry...register(...)` (:118). `notChestReason` (:165) takes the boolean
and no longer reads block state. Predicate, code order and spec sentence now agree.

The builder asked whether I want the read-back restored in addition. **No** — the
reasoning is right and a same-tick read is not a sound check. But the consequence is a
scope gap recorded below.

## N2 — the double stop is closed (pinned by M1)

## N3 — the log line is pinned

The throw test now asserts `recent_events` contains `"stopped child"`, with the comment
naming the mutant it is there to kill. M2 removes only that `logEvent` line.

**M2 result: RED** — `an_exception_from_a_child_becomes_the_reason` fails on
`the log must say a running child was stopped after a throw` (the captured events are
`[skill: gen_container_place_container_store, CONTAINER_PLACE]`, i.e. the stop happened
but nothing said so). 1 of 4 red, rc=1.

So the assertion is not decoration: removing the log line alone flips it, and it fails
on the log assertion rather than on `stopCalled`, which is the right failure.

## Hardening — source-order test uses relative positions

`lastIndexOf` is required, not merely preferred: `giveExperienceLevels` occurs twice in
`ContainerPlaceBehavior` — :73 as a **refund** and the real spend — so a plain
`indexOf` anchored on the wrong call and the test would have passed for the wrong
reason. I confirmed exactly one occurrence each of the other anchors (`setBlock(`,
`register(`) and two of `giveExperienceLevels`.

Non-blocking: `lastIndexOf` still resolves to the last occurrence, so a *third*
`giveExperienceLevels` added later silently moves the anchor. A comment naming this is
enough; no change requested.

## Non-blocking finding 1 — the scenario's read-back clause is now unverified

`spec.md:42`, in the very scenario N1 rewrote around it:

```
- AND reading that position afterwards finds a chest
```

The requirement body now explicitly says the evidence is *not* a read-back, but the
scenario in the same requirement still asserts the read-back as an outcome. Nothing in
the suite drives `tick()` or `start()` (see the scope gap below), so no test checks
that clause. It is not wrong as an outcome — a successful `setBlock` does place the
chest — but it is the one sentence in that scenario with no test behind it, and the
body and the scenario now point at different evidence. Suggest either dropping the
clause in a later rev or keeping it and saying in the body that it is a consequence,
not the check.

## Non-blocking finding 2 — stale log text

`ContainerPlaceBehavior:107` still logs `"container place reported no chest: {}"` while
the predicate now means "the write was not accepted". The `reason` string was corrected;
the `LOGGER.warn` format string was not. Cosmetic, operator-visible.

## Scope gap carried forward (not this rev's)

No test drives `tick()` or `start()` in either place or store test class. That is why
N2's double-stop and N3's unlogged line were invisible at 1a70914, and it is why the
read-back clause above has nothing behind it. The helpers are well pinned now; the
sequencing around them is pinned only where a source-order test can reach it.

## What this PASS does not establish

- No trial, jar or image on this rev. End-to-end coordinate emission is still unmeasured.
- Only the three classes above ran; the full suite did not.
- `ContainerStoreBehavior:281` and `StoreAllBehavior:328` still discard `setBlock`'s
  return with XP spent and a registry entry made — same defect class, outside 3a's scope.
- Tasks 5.1–5.6 remain unticked. This PASS covers the code, not the bookkeeping.

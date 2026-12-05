# Review: 98ed686 — drive start() so a wiring mutant reddens

Reviewer: minecraft-reviewer. Rev `98ed686` (parent `bc2acd8`, which I passed).
Read and run from the tree that holds the rev (deepseek worktree), forced:
`--rerun-tasks --no-build-cache --max-workers=2`, `-Xmx2g`, `nice -n 19`.

## Verdict: PASS — the surviving wiring mutant I reported is now killed

At `bc2acd8` I reported that deleting the gate call site from `start()` (leaving
`isChestId` defined but unused) survived 5/5 green: the tests pinned the predicate, not
its call site. `98ed686` closes that. The mutant now reddens exactly one named test with
the live symptom.

## What changed

- `start()`'s inline check is extracted to a static `rejection(String)`; behaviour is
  identical (same negation `!(null||blank||isChestId)`, same message). No spec delta, and
  none is owed — the behaviour is unchanged.
- Two tests now drive `start(null, directive)` directly:
  - `start_refuses_a_non_chest_target_before_touching_the_bot` asserts `doesNotThrow`
    and then reads `phase=="failed"` and a `failure_reason` naming BUILD and the target.
  - `start_does_not_refuse_a_chest_target` asserts the gate lets a chest target through —
    a null-bot NPE past the gate, with no `failure_reason` left behind.

## Why the wiring is now genuinely covered

The gate is the first statement in `start()` after the resets, and `bot.getPlayer()` is
the first bot deref, below it. So the null-bot NPE is a real signal, not a vacuous
assertion: a wired gate returns before any bot access; a dropped gate falls through to
`bot.getPlayer()` and throws. The two tests are complementary (doesNotThrow for non-chest,
throws-NPE for chest), so neither can pass by accident.

## Mutant, reproduced by me

- Clean at `98ed686`: `ContainerPlaceTargetTest` **11 tests, 0 failures**, timestamp
  09:17:13Z (my run; the builder's was 09:13:14Z).
- m2 (call site removed, `rejection()` and `isChestId()` left defined, marker asserted
  present): **1 failure** — `start_refuses_a_non_chest_target_before_touching_the_bot`,
  `AssertionFailedError` at :101 caused by `NullPointerException`, i.e. the gate was
  skipped and `bot.getPlayer()` was reached. Matches the builder's "1 of 11".
- Restored: file byte-identical to `98ed686` (`git status` clean), gate call site present.

## Also checked, no finding

- `Directive.builder(type).target(s).build()` exists with that shape; the tests compile
  against the real API.
- `ProgressReport.toMap()` always emits `phase` and emits `failure_reason` only when set,
  so the chest test's `assertNull(failure_reason)` is a meaningful assertion.
- `isChestId` trims, so `"  minecraft:chest  "` is not rejected — pinned by
  `a_blank_target_does_not_reject_surrounding_space_chest`, and consistent with the old
  inline behaviour.
- The javadoc move onto `isChestId` is cosmetic and correct.

## Not claimed

I did not run the whole Java suite, only the affected test class (forced). The change is
one test class plus a behaviour-preserving extraction, so the blast radius is that class.

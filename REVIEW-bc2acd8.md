# Review: bc2acd8 — CONTAINER_PLACE fails honestly for non-chest; c0757ba findings 1-2

Reviewer: minecraft-reviewer. Rev read: **`bc2acd8`** on `minecraft-wt-deepseek`
(**not pushed** — same repo-state note as c0757ba). Parent is `c0757ba`, which I
PASSed; `bc2acd8` carries that rev's two findings. Clean `git archive` under
`/tmp/rv-bc2/clean`, `__pycache__` cleared. Java run in the worktree that holds
the rev (`minecraft-wt-deepseek`, confirmed via `git rev-parse --short HEAD`),
forced `--rerun-tasks --no-build-cache`, `-Xmx2g`, `--max-workers=2`, `nice -n 19`.

## Verdict: PASS — all three items land and are pinned; one coverage gap recorded.

Both `c0757ba` findings are closed. The CONTAINER_PLACE hard-fail works and fails
before XP. One non-blocking gap: the new Java tests pin `isChestId` but no test
drives `ContainerPlaceBehavior.start()`, so a mutant that keeps the predicate and
drops its call site survives. Recorded, not blocking — see "Coverage gap".

## (1) c0757ba finding 1 — the lying reason line — CLOSED

Driven through the real `_eval_clause` on the clean archive:

```
literal stone x3      -> holdings 3/3 (3 carried, as the named item)
cobblestone x3        -> holdings 3/3 (3 carried, via drop minecraft:cobblestone)
stone 2 + cobblestone 1 -> holdings 3/3 (3 carried, via drop minecraft:cobblestone)
stone 2 only          -> holdings 2/3 (2 carried, as the named item)   [False]
raw_iron x16          -> holdings 16/16 (16 carried)   [untyped, no suffix]
```

A bot holding literal stone is no longer told it counted cobblestone. The
`if n:` guard on the `seen` set is correct: a zero-count row does not enter the
set (verified with `{stone:2, cobblestone:0}` -> "as the named item").

**Mutant (mine, driven):** revert the suffix to `if drop_id != item_id:` — reddens
exactly `test_the_reason_names_the_id_actually_counted` with the live line verbatim
(`'via drop' unexpectedly found in '... via drop minecraft:cobblestone'`). The
fix is pinned.

## (2) c0757ba finding 2 — code wider than the wording — CLOSED at the source

The spec now states the union explicitly: "the named item OR its drop, summed...
a bot carrying 2 stone and 1 cobblestone meets a criterion for 3 stone." That is
exactly what the code does. My finding was that the prose said "MUST be the drop"
while the code summed; the delta now says "MUST include the drop" and blesses the
sum. I checked the scenario "Both the block's drop and the named item are counted"
against the driven output above — they agree. Closed by making the requirement say
what the PASSed code does, which is the honest fix; narrowing the code would have
broken `test_a_real_item_with_no_drop_still_counts`.

`openspec validate gather-not-channel --strict` -> "Change ... is valid", rc=0.

## (3) CONTAINER_PLACE fails honestly for non-chest — WORKS

`ContainerPlaceBehavior.start()` now clears `placePos`, then before any XP or
block work:

```java
String wanted = directive == null ? null : directive.getTarget();
if (wanted != null && !wanted.isBlank() && !isChestId(wanted)) {
    progress.setFailureReason("CONTAINER_PLACE only places a chest; use BUILD to place " + wanted);
    progress.setPhase("failed");
    return;
}
```

Three things verified by reading the whole class:
- **Fails before XP.** The `return` precedes `giveExperienceLevels`. XP is only
  spent in `tick()` at `ticks >= CHANNEL_TICKS`, and `tick()` opens with
  `if (progress.toMap().containsKey("failure_reason")) return FAILED;` — so no
  path from a failed `start()` reaches the spend. Belt and braces.
- **`placePos` cleared first**, so an early return can't leave a stale position
  from a previous run (the builder's stated concern — the line is there).
- **Chest / blank / null target unchanged:** `isChestId` accepts `chest` and
  `minecraft:chest` (trimmed), rejects `trapped_chest` and `furnace`; a null/blank
  target skips the gate and takes the old chest path.

`isChestId` mutant (permissive) -> `nothing_else_is_a_chest` and
`a_crafting_table_target_is_not_a_chest` redden. Reproduced the shape.

**Java run, mine not theirs:** `./gradlew test --tests '*ContainerPlaceTargetTest*'
--rerun-tasks --no-build-cache` -> BUILD SUCCESSFUL; XML `tests="5" failures="0"
errors="0" timestamp="...09:08:21Z"` (my run's timestamp, distinct from the
builder's 09:05 build in the same tree). Independently green.

Note the first run said "No tests found" — my worktree HEAD was `6e6a4d8`, one rev
behind, so the class was absent. Second cause of the two-cause trap
([[gradle-no-tests-found-is-two-causes]]): wrong tree. Reran in the tree at
`bc2acd8`. Recorded so the "No tests found" is not mistaken for a red.

## Coverage gap (non-blocking): the tests pin `isChestId`, not its caller

Every Java test reference to the behavior is `ContainerPlaceBehavior.isChestId(...)`
— the static predicate. No test constructs a `Directive` and calls `start()`.
`grep -rln ContainerPlaceBehavior src/test/` returns only
`ContainerPlaceTargetTest.java`; `BehaviorFactory` is the only production caller of
`start()` and no test drives it.

**Mutant m2 (mine, driven):** remove the gate block from `start()` but keep
`isChestId` defined (now unreferenced in production). This reproduces the original
defect exactly — a crafting_table target would conjure a chest. Ran forced in the
`bc2acd8` worktree: **BUILD SUCCESSFUL, 5/5 green**
(`tests="5" failures="0" errors="0" timestamp="...09:08:45Z"` — my run, distinct
from the clean run's 09:08:21Z). The worktree was restored to HEAD afterwards
(`git checkout --`, verified `git status` clean). The wiring is untested.

Why not blocking:
- The committed code is correct. The gate is a 4-line straight-line block; the
  mutant is a shape (delete the call, keep the method) a future editor is unlikely
  to produce accidentally.
- The *live* defect was the behavior never having a gate at all — now it does.
- Pinning the predicate at least freezes its truth table, including the
  `trapped_chest` and whitespace cases that are the non-obvious ones.

The hardening, when it is next touched: a test that builds a `Directive` with
target `minecraft:crafting_table`, calls `start()` with a minimal BotPlayer/level
double, and asserts phase `failed` and reason contains `BUILD` — reddening on m2.
This needs a `BotPlayer` stand-in; if that is heavy, expose the gate decision as a
separate static (e.g. `String rejection(String wanted)`) returning null-or-reason,
test *that*, and have `start()` call it — then a mutant on the wiring is caught by
a compile/behaviour pair. Either way it is a follow-up, not owed for this rev.

## Also checked

- **Changed paths:** 6 — `criteria_eval.py`, `l3_planner.py`, `test_gather_not_channel.py`,
  the bot-behaviors spec delta, `ContainerPlaceBehavior.java`, `ContainerPlaceTargetTest.java`.
  No planner prompt text leaked (the de-leak guard concern from the 12-04 work): the
  `l3_planner` change is vocabulary prose only, no task_suite order strings.
- **Spec requirement + 3 scenarios** for CONTAINER_PLACE present and consistent with
  the code, including the honest "Known, not fixed: ignores x/y/z" note (the commit's
  evidence line was exactly that a chest landed at (1,118,0), coordinates the
  directive does not read).
- **Agent suite:** 1219 tests, 32 failures + 1 error — the failing-NAME set is
  byte-identical to `c631df8`'s baseline (diffed `FAIL|ERROR:` lines, identical).
  +8 tests over that baseline (1211 -> 1219), all green. No new reds.
- **`test_gather_not_channel`:** 21 tests OK; the two new reason tests pass and each
  carries a kill-comment naming the mutant it pins.

## Repo state (important for whoever merges)

`bc2acd8` and its parent `c0757ba` are on `minecraft-wt-deepseek` and **not pushed**;
`origin` does not have them. I reviewed by sha in the shared repo. I did not push
another seat's branch. Whoever merges must push `minecraft-wt-deepseek` first.

## Not claimed

I did not run the full Java suite (heavy) — only the ContainerPlaceTargetTest class.
The rest of the Java side is judged by reading `ContainerPlaceBehavior` and the
`ProgressReport` failure plumbing; the Python side and all driving above is executed.

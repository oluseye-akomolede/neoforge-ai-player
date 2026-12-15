# Tasks — store_in_chest follow-ups

Implemented against the PASSed spec 04c414b; code review PASS at aa2c2ed (review 82ca26f).

## (a) A coordinate-free store binds to the container the plan placed

- [x] 1.1 Spec delta written (`specs/bot-behaviors/spec.md`, requirement "A
      coordinate-free store binds to the container the plan placed").
- [x] 1.2 Implementation: prefer the plan-placed container (by its placement
      position, not `placedBy`/`createdAt`), else nearest by distance; log both
      positions when a substitute is used.
- [x] 1.3 Tests: the r3a5 shape — chest placed at `1,118,0`, an earlier
      container also registered — store deposits into `1,118,0`, not the
      earlier one. Plus a nearest-fallback case and a no-placement case.
- [x] 1.4 Reviewer PASS.

## (b1) A failed named place is not re-issued unchanged

- [x] 2.1 Spec delta written (`specs/l3-spec-driven-planning/spec.md`,
      requirement "A failed named place is not re-issued unchanged").
- [x] 2.2 Implementation: cap repeated attempts at the same named position and
      move-within-reach or re-choose instead of resending.
- [x] 2.3 Tests: r3a3 shape — "not air" at `28,133,18` is not resent unchanged;
      repeats stop at the cap and the subtask fails naming the position.
- [x] 2.4 Reviewer PASS.

## (b2) A container the bot already holds is not crafted

- [x] 3.1 Spec delta written (`specs/l3-spec-driven-planning/spec.md`,
      requirement "A container the bot already holds is not crafted").
- [x] 3.2 Implementation: drop a leading `CRAFT` of a target the bot already
      holds before a `CONTAINER_PLACE` of the same target.
- [x] 3.3 Tests: r3a5 shape — no `CRAFT` when the chest is held; the `CRAFT`
      remains when the chest is absent.
- [x] 3.4 Reviewer PASS.

## Round 2 — a named CONTAINER_PLACE walks into reach before it fails

- [x] 4.1 Spec delta written: **MODIFIED** `CONTAINER_PLACE honours its named
      position` in `specs/bot-behaviors/spec.md` (the 3a requirement, pending
      in `container-store-targets-placed-chest`): not-air immediate fail;
      out-of-reach walks into reach before failing.
- [x] 4.2 Implementation: `ContainerPlaceBehavior` walks the bot to a standable
      spot within `MAX_PLACE_REACH` of the named block using the nav idiom of
      `GotoBehavior` (`player.move(MoverType.SELF, ...)` + `GoToAction.shouldJump`),
      re-checks air, then places; fails naming the position only if no path or
      the new `MAX_WALK_TICKS` budget (sized like `GotoBehavior.MAX_TICKS=600`)
      expires. Not-air stays an immediate fail.
- [x] 4.3 Tests: the four scenarios — in reach (no walk); out of reach +
      reachable (walk then place); out of reach + unreachable (fail naming
      position and "unreachable"); not air (immediate fail, no walk).
- [x] 4.4 Reviewer PASS (review `bc2918d`, REVIEW-9848231.md at `9848231`;
      15 tests 0 fail; mutants M1/M2 bite; validate --strict valid).

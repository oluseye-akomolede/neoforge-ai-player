# Tasks — store_in_chest follow-ups

Spec-first only at this point. No task below is implemented in this change; each
item's code follows its own review.

## (a) A coordinate-free store binds to the container the plan placed

- [x] 1.1 Spec delta written (`specs/bot-behaviors/spec.md`, requirement "A
      coordinate-free store binds to the container the plan placed").
- [ ] 1.2 Implementation: prefer the plan-placed container (by its placement
      position, not `placedBy`/`createdAt`), else nearest by distance; log both
      positions when a substitute is used.
- [ ] 1.3 Tests: the r3a5 shape — chest placed at `1,118,0`, an earlier
      container also registered — store deposits into `1,118,0`, not the
      earlier one. Plus a nearest-fallback case and a no-placement case.
- [ ] 1.4 Reviewer PASS.

## (b1) A failed named place is not re-issued unchanged

- [x] 2.1 Spec delta written (`specs/l3-spec-driven-planning/spec.md`,
      requirement "A failed named place is not re-issued unchanged").
- [ ] 2.2 Implementation: cap repeated attempts at the same named position and
      move-within-reach or re-choose instead of resending.
- [ ] 2.3 Tests: r3a3 shape — "not air" at `28,133,18` is not resent unchanged;
      repeats stop at the cap and the subtask fails naming the position.
- [ ] 2.4 Reviewer PASS.

## (b2) A container the bot already holds is not crafted

- [x] 3.1 Spec delta written (`specs/l3-spec-driven-planning/spec.md`,
      requirement "A container the bot already holds is not crafted").
- [ ] 3.2 Implementation: drop a leading `CRAFT` of a target the bot already
      holds before a `CONTAINER_PLACE` of the same target.
- [ ] 3.3 Tests: r3a5 shape — no `CRAFT` when the chest is held; the `CRAFT`
      remains when the chest is absent.
- [ ] 3.4 Reviewer PASS.

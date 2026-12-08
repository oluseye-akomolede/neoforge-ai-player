# Tasks — forbid unrequested dimension travel

Spec-first. Code started 2026-12-09 after the lead's order (rerun5 reported).
Code: dea6bda.

## 1. Spec (cleared to start now)

- [x] 1.1 Write the proposal with evidence from r4q1/r4q5 (one TELEPORT each,
      into the Nether; no return; subtask 2's clear grounded in the Nether at
      y=124, which is the bedrock roof).
- [x] 1.2 MODIFIED "Directive Normalization" with the no-unrequested-travel
      bullet and its scenario. All five live scenarios carried over.
- [x] 1.3 ADDED "Location-Grounded Steps Stay in Their Dimension" with three
      scenarios.
- [ ] 1.4 Reviewer PASS on the spec delta.

## 2. Source facts (cleared to start now — reported to the lead 13:4xZ)

- [x] 2.1 The agent knows its dimension: `agent/agent.py:2133`, `_bot_position`
      returns the dimension in the position record.
- [x] 2.2 No eval task names the Nether or requires TELEPORT: 14 tasks, all
      overworld (hut, ocean, fishing, mining, tree, animals).
- [x] 2.3 Confirm the `bot_name`/dimension reaches the L2 dispatch site in the
      same process (no cross-process hop drops it). DONE 2026-12-09, read from
      source: `world_state_fn` (`agent/agent.py:2580` ->
      `_l3_orchestrator_world_state`, :1694) already emits `dim=` from
      `api.status(self.name)` (:1700), and the dispatch site
      (`_l3_orchestrator_dispatch_impl`, :1533) runs in the same process and
      holds `self.name`. The world-state string is the per-step grounding
      record: it needs no new mod call and no cross-process hop.

## 3. Code (UNBLOCKED 2026-12-09 — rerun5 reported to the lead)

- [x] 3.1 Planner prompt: general no-unrequested-travel rule. No task names, no
      item names, no `task_suite` wording. Carried by e3532f6 (`l3_planner.py`);
      it was written but NOT committed at dea6bda, which claimed it.
- [x] 3.2 L2: drop/reject a cross-dimension TELEPORT on an order naming no
      dimension; replan rather than rewrite.
- [x] 3.3 Record the grounding dimension on every coordinate-grounded step.
- [x] 3.4 Dispatch/evaluate guard: refuse when current dimension ≠ grounding
      dimension; fail with a reason naming both.
- [x] 3.5 Tests that redden on a mutant (the guard removed must fail; a
      same-dimension step must stay unaffected). Reviewer findings at dea6bda:
      the guard was narrow-only after e3532f6 -- coordinate steps are grounded
      and refused, non-coordinate steps are neither stamped nor checked.
- [x] 3.6 Reviewer PASS on the code: PASS at e3532f6 (review e9cc8f4,
      tip afc2f78). Minor (dead _COORDINATE_KINDS) closed at 277bccb.

## 4. After code lands

- [ ] 4.1 Rerun `build_hut` alone, 5×. Expect: the Nether shape fails fast and
      honestly; the 8-of-10 overworld shape still passes. Report per trial from
      TABLE.txt.

## Open question for the owner/lead (do not guess)

The eval `build_hut` order never names quartz, yet the bot travels for it. The
rule as written forbids the trip, so the fail goes away but the hut may then be
unbuildable in that world. Whether quartz is genuinely available locally is a
world-design question, not a code one. It is recorded here rather than resolved
by assumption.

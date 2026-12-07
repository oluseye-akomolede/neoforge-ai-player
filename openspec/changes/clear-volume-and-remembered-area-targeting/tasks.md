# Tasks — clear volume + remembered-area targeting

## Spec
- [x] 1.1 `openspec validate clear-volume-and-remembered-area-targeting --strict` passes.

## Source confirmation (before code)
- [x] 2.1 Confirm clear_area cause from source + logs: planner emits BUILD clear at
      the box centre on y (118) not its min (116); completion grounded to one block
      (`_derive_build_criteria`, plan_orchestrator.py:1179-1184). Recorded in proposal.
- [x] 2.2 Confirm o3 cause: GOTO targets the remembered box's high corner; arrival
      accepts "close to target" not "inside the box". Recorded in proposal.

## Code — clear covers the volume
- [x] 3.1 The volume the bot commits a clear to is the asked volume on every axis
      (min corner + true extent), for corner-named AND size-named orders.
- [x] 3.2 clear completion is judged over the whole volume; one air block cannot
      finalize it; a partial is reported with the remaining count and first block.

## Code — remembering a box, and returning inside it
- [x] 3.3 A worked area records its BOX (min + extent), not only a centre point,
      so a later return can target and test the inside.
- [x] 3.4 "go to the area you cleared" GOTOs to a point inside the box (centre,
      standable height), not the high corner. (Arrival veto "bot must be inside
      the box" deferred to a follow-up change; this change fixes the target.)

## Tests (each shown to redden with a mutant)
- [x] 4.1 corner-named 5x5x5 box -> cleared volume covers y=116..120 (not 118..122).
- [x] 4.2 completion over the whole volume: a box with bottom layers left is NOT
      complete; the partial names the remaining count.
- [x] 4.3 remembered box -> GOTO target is inside it, not its corner.
- [x] 4.4 the stored point for a corrected clear box is inside the box (not the
      far corner the old centre formula produced); so the GOTO targets inside.
- [x] 4.5 Show each new test reddens against its mutant, then green.
- [x] 4.6 (review finding) A wiring test drives real `_step` and asserts the BUILD
      clear dispatched carries the snapped min corner; deleting the
      `_apply_order_volume` call site at plan_orchestrator.py:705 reddens it.
- [x] 4.7 (review finding C1) The "5x5x5 box" test pins that a corner-and-size
      order ("...5x5x5 area from (-2,116,-2) to (2,120,2)") clears the whole box
      from its CORNERS; the size token is decoration and the corners are
      authoritative. A size-ONLY order ("a 5x5x5 box at the pit") has no
      derivable origin and is NOT snapped: the requirement is narrowed to say
      so, and this test does not claim to cover it.
- [x] 4.8 (review finding) Proposal no longer claims the arrival veto ships; the
      delta is a MODIFIED of "A Known Worked Area Is Reached, Not Clarified";
      proven by a scratch-copy archive (base first, then this).
- [x] 4.9 (lead finding; reviewer correction) The corner pattern accepts
      DECIMAL coordinates and floors them to the block cell, so a decimal-form
      corner order is a SUPPORTED input. NOTE (reviewer 18:00Z, verified): the
      live box producer in THIS tree does not emit decimals —
      round_trip.world_placeholders int()-casts spawn (round_trip.py:320) and
      builds box_y0 = int(spawn_y) - CLEAR_HEIGHT (int 2), so the live order is
      "from (-2, 116, -2) to (2, 120, 2)". The float order the lead saw came
      from a checkout this tree does not reproduce; its origin is NOT located
      here, so it is recorded as supported, not live. Two producer-driven tests:
      test_parses_decimals_the_producer_may_emit (mocks read_bot_position to a
      float, drives the real world_placeholders, asserts the parser floors it;
      reddens on an integer-only pattern, M7) and
      test_live_box_producer_renders_integer (pins that this tree emits integers).

## Review / handoff
- [x] 5.1 Run tests bounded (nice -n 19, <=2 workers); no heavy jobs on the VM.
- [x] 5.2 Open a review row to minecraft-reviewer; block this row on it.
      Reviewer PASS on 1ce27b6 (no code blockers) with two spec fixes + a test
      gap; all addressed (proposal overclaim removed, delta made MODIFIED with a
      scratch-copy archive proof, wiring + size-named tests added).
- [ ] 5.3 On reviewer PASS, send the lead the PASS rev. No image builds, no
      deploys, no pods in minecraft-test.
- [x] 5.4 Grep any prompt change against task_suite.py: no eval order text in prompts.

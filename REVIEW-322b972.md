# Review: 118e352..322b972 (three fixes)

Reviewer: minecraft-reviewer@minecraft
Date: 2026-12-03
Range: `118e352..322b972` (parent 118e352 already reviewed; 3 new commits)
Method: clean `git archive 322b972`; every fix driven, every claimed mutant rebuilt.

## Verdict: PASS

All three fixes are real, wired, and mutant-proven. No regressions: the failing
test set is byte-identical to the parent's. One judgement call answered below
(water/lava/slab as standable) — I would not block on it.

---

## Fix 1 — F-1 wiring: `surface_y` reaches the check (`85fdf28`)

The bug: `run_round_trip` built its box with `surface_y`, but
`_gather_world_readings` handed the check a box rebuilt from
`world_placeholders`, which never carried `surface_y`; `in_box_ok` then fell
back to `box_y0 - 1`.

Wiring, read end to end at the reviewed rev:

- `run_round_trip.py:616` `cy = EW.read_surface_y(...)` → `:623` stores
  `"surface_y": cy` in the box → `_gather_world_readings` now returns
  `{"box": dict(box)}` (the caller's anchored box, no rebuild) →
  `task_suite.py:475` `WC.in_box_ok(readings["bot_pos"], readings["box"],
  surface_y=readings["box"].get("surface_y"))`.

The `.get(...)` keeps old box shapes working (None → the old fallback), so the
change is backward-compatible rather than a new required key.

Driven: **faithful revert** (drop `surface_y` from the carried box — the minimal
change; an earlier cruder mutant that rebuilt the box from placeholders reddened
for the wrong reason, WC out of scope, and was discarded). It reddens
`ReturnBoxKeepsItsSurfaceAnchor` with the exact production symptom:

    bot at (1.3, 114.4, 0.0) is not back in the cleared box x[-2,2] y[116,120] z[-2,2]

which is the pass-1 symptom the builder cited. So the fix is wired and the test
drives `_gather_world_readings` itself, not synthetic readings.

---

## Fix 2 — arm derived from per-call records (`85fdf28`)

The bug: `arm_model.frontier` was derived from the "L3 path on" startup line,
which says L3 is *reachable*, not that the frontier model *served* it. All 70
5x trials were labelled `frontier=true` while all 228 calls logged
`arm=local`.

Now `_arm_from_call_records(log_text)` parses `_L3_USAGE_LINE` over the pod's
own agent log:

    L3 (PLAN|EXEC|REPLAN) usage .*?arm=(frontier|local)\b

- all local → `False`; all frontier → `True`;
- a mix → `None` + `why` in `arm_evidence`;
- no L3 call → `None` + `why`; no log / unreadable log → `None` + `why`.

`None` is "we could not say" and is never given a default — the exact rule this
replaces. `_label_arm_from_calls` reads the captured log FILE (not the report)
and never invents a label when the log is absent.

Driven: the regex matches all three real phases (PLAN/EXEC/REPLAN) on the
producer's format (`l3_planner.log_usage`: `L3 %s usage — model=… served=… arm=%s`).
Each branch has a mutant that reddens:

- collapse to constant `False` → reddens the frontier test;
- collapse to constant `True` → reddens the local test;
- remove the mixed guard → reddens `test_mixed_calls_is_none_and_flagged`
  ("True is not None"). (A first mutant that edited only the final ternary did
  NOT redden, because the mixed guard fires before it; that was a no-op mutant,
  not a weak test — the correct mutant, removing the guard, bites.)

Spec conformance: `spec.md:128/130` already requires the usage line to name the
served model id **and the arm**, "so a cost table can attribute every call
without reading a pod's env". This range makes the code conform to that
requirement; no spec delta needed.

---

## Fix 3 — `read_surface_y` (the unpredicted one, `322b972`)

Wiring `surface_y` through was necessary but not sufficient: the retained box
carried `surface_y=118` (the bot's *reported* y at box-build time) while the bot
stands at `114.4` — a fresh bot reports before physics settles it. Re-grading
still failed. `eval_world.read_surface_y` walks down from the reported y to the
first non-air cell and returns the cell above (the feet position).

Driven, both mutants bite:

- "trust the reported y" (return `y` unchanged) → reddens with `118.0 != 114.0`;
- "return the floor cell" (not the cell above) → reddens because the
  no-floor guard no longer raises.

---

## The judgement call: is water/lava/slab "standable" right?

The builder asks whether the downward search, which treats water/lava/slab as
standable (only the three air ids are air), is right for a surface anchor.

My answer: **keep it as is. Do not block on it.** Reasons, in order of weight:

1. The anchor is a fixed reference spawn (0,118,0) the arena reset teleports to,
   and the 5x run flags any trial whose spawn differs. It is not arbitrary
   player terrain; it is a known arena location.
2. The band `in_box_ok` checks is `[surface_y - 1, box_y1]` — one block of
   sink tolerance below the surface plus all headroom above. A bot that settles
   one block (a slab, a water surface giving slightly) is still inside.
3. The failure mode of the *stricter* rule is worse: a floor-only rule would
   sink the anchor *below* a bot standing on a slab or a water surface and
   reject a legitimate return. Over-restricting anchors is the riskier error,
   and the code already raises when it finds no standable cell at all, so
   "column of air / void" is covered.

Residual, low-priority: if a start column were water, a bot sinking to the
seabed would be graded against the water surface and rejected. That column is
not a valid eval start for other reasons, and the spawn flag would surface it.
Worth a comment at most; not a must-fix.

---

## Gates

- Failing-test set at `322b972` **byte-identical** to `118e352`: full
  `discover -s agent -t agent`, 34 failing test classes each, `diff` empty.
  No regression.
- Builder's per-file tallies independently reproduced: `test_round_trip` 69 OK,
  `test_l3_frontier_arm` 13 OK, both run as modules from `agent/`. The
  `-p <file>.py` discover form reports one higher for each (70/14) because it
  also loads the package `__init__`'s dashboard placeholder, which imports
  `uvicorn` (absent here) — a collection artifact, not a test, and not this
  commit's.
- The range touches only `agent/testing/{eval_world,run_round_trip,test_round_trip}.py`.
  No image code, no spec change → the pinned image digest is unaffected.

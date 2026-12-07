# Clear the asked volume, and return to the inside of a remembered area

## Why

The rerun3 five-pass eval (branch d07bb60, frozen runner fd12ddb) shows two
near-misses that both fail every pass. Both were confirmed from the trial logs,
not inferred:

1. **clear_area fails with 29 blocks left.** The eval asks to dig a 5x5x5 box
   from (-2,116,-2) to (2,120,2). The planner emits a BUILD clear at the box's
   CENTRE on x/z (0,·,0) but the box's CENTRE on y (118) rather than its min
   (116), with size 5, height 5 — so the mod clears y 118..122 and the bottom two
   layers (y 116..117, 29 blocks) stay
   (`/tmp/rerun3/{2,4,5}/r3q*-clear_area.json`: "29 non-air block(s) in the
   volume; first <not-air> at (-2,116,-2)"). Independently, completion is judged
   on ONE block: L2 grounds the criterion to "block at (2,119,2) is
   minecraft:air" (`plan_orchestrator.py:1179-1184`,
   `_derive_build_criteria`), and once that single block is air the plan
   finalizes complete (`/tmp/eval-trial-logs/r3q2-clear_area/agent.log:69,72`)
   even though 29 blocks remain.

2. **o3 fails with the bot just outside the box.** o3 is "go to the area that you
   cleared". The worked-area memory binds (no clarify — it navigates to the
   area), but the planner GOTOs to the box's own high CORNER (2,120,2), and the
   bot stops at (3.4,119.4,1.8) — outside the cleared box x[-2,2] y[116,120]
   z[-2,2] (`/tmp/rerun3/{2,4,5}/r3q*-o3.json`; GOTO in
   `/tmp/eval-trial-logs/r3q2-o3/agent.log:81`). Arrival is judged loosely
   ("vs target (2,120,2)" at line 84) rather than "inside the box".

The owner ordered (2026-12-07) these fixed after Row B (durable worked-area
memory). They are the "near-miss" fixes: the feature works structurally but the
placement of the work and the arrival test are off by the box's extent.

## What changes

- **Clear covers the asked volume.** When an order names a volume (two corners,
  or "5x5x5 from A to B"), the clear the bot dispatches MUST cover that whole
  volume, not a box offset on one axis. The existing `_normalise_build_volume`
  already converts corner-to-corner into the mod's min-corner+extent contract;
  the gap is that a planner may also emit bare `x/y/z`+`size/height` — already
  the mod's form — and pick a corner or centre that does not bound the asked
  box. This change makes the volume the bot commits to be the asked volume on
  every axis (see the spec delta for the exact rule and the honest-partial
  fallback).
- **Clear completion is judged over the whole volume, not one block.** The
  clear's criterion is an honest statement about the asked volume — every block
  air, or an honest partial that names how many remain. A single mid-block check
  MUST NOT finalize a clear complete.
- **Going to a remembered area targets its inside.** When a later order
  references a worked area ("the area you cleared"), the GOTO target MUST be a
  point INSIDE the remembered box (its centre at a standable height), so the bot
  no longer walks to the box's high corner. (The measured defect put the
  remembered point at the far corner (2,120,2); correcting the recorded box and
  its centre moves the target inside.) A hard "bot must be inside the box"
  arrival veto is NOT part of this change; it is deferred to a follow-up.

## What does NOT change

- No schema, manifest, mod-jar or image change: this is agent-side planning and
  criteria logic plus its tests.
- No prompt text may quote an eval order verbatim (the existing prompt-hygiene
  pins at `agent/testing/test_l3_script_path.py:326,380` stay green).
- Row B's durability behaviour is unchanged; this builds on it (the remembered
  box is what o3 targets, and it is already durable).

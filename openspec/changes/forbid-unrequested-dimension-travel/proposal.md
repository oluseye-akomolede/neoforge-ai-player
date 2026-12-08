# Forbid unrequested dimension travel, and guard location-grounded steps

## Why

`build_hut` stalls (836-840s, to the deadline) on some runs and passes on
others. The failing runs are the ones where the bot leaves the overworld for
the Nether and never comes back.

Evidence, r4q1 and r4q5 (the only two `build_hut` failures across 10 trials;
both read from the trial JSON and agent log):

- Both end with the bot in `minecraft:the_nether` at the hut site, carrying
  `quartz_block 100`, `quartz 25`. A quartz hut is built from Nether materials.
- Each log contains exactly one TELEPORT: into the Nether (y=70). There is no
  return TELEPORT afterwards.
- Subtask 1 (gather quartz) passes in the Nether. Subtask 2 is a BUILD `clear`
  at `(0,118,0)` — and with the bot in the Nether, that is a Nether coordinate.
- The clear then requires air at `(0,124,0)`. In the Nether y=124 is the bedrock
  roof, so the criterion can never be satisfied and the step loops to the
  deadline.
- The 8 passing `build_hut` trials never entered the Nether.

The stall fixes already shipped stop the loop and fail fast. They do not stop
the bot from travelling. This change is the cause.

## What Changes

Two requirements, both in `l3-spec-driven-planning`.

- **A (planner rule).** A plan MUST NOT include cross-dimension travel unless
  the order itself asks for another dimension. Materials are gathered in the
  current dimension. If the planner emits such a step anyway, L2 drops or
  rejects it and replans; it MUST NOT silently rewrite it into something else.
- **B (safety net, the real guard).** A location-grounded step (BUILD, clear,
  GOTO at coordinates) MUST NOT dispatch when the bot's current dimension
  differs from the dimension the coordinates were grounded in. The plan fails
  honestly with a reason that names both dimensions. B stands even when A
  works, because A is a prompt-level rule and can be ignored by the model.

## Consequence, stated plainly

On the failing shape, `build_hut` will go from a ~840s timeout to a fast,
honest failure. It is not made to pass by this change: the bot will be told it
cannot build a Nether-grounded box against overworld coordinates, and fail. The
8 runs that never left the overworld are unaffected and should still pass.

Making the bot return instead was the alternative and the lead ruled it out:
forbid, no round trip. A round trip is a larger change with more ways to fail.

## Impact

- Spec: `l3-spec-driven-planning` — MODIFIED "Directive Normalization" (the
  TELEPORT entry point A governs) and ADDED "Location-Grounded Steps Stay in
  Their Dimension" (B).
- Code (after rerun5 is reported, per the lead's order): the planner prompt's
  travel rule, the L2 dispatch guard, and the dimension comparison. No mod
  change is needed: the agent already reads the bot's dimension
  (`agent/agent.py:2133`, `_bot_position`), so `mod_set_hash` is unchanged.
- Prompt hygiene: the rule is written in general terms. No task name, item name
  or `task_suite` wording goes into the prompt.

# Change the default-reading prompt example that shows an explicit height

## Why

The `default_reading` example in the planning prompt
(`agent/l3_planner.py:739-740`) shows `"size": 16, "height": 4`, and the model
copies it verbatim: the o1 x5 trials on a promoted clear-area plan always came
back with `height: 4`. So the default upward height path,
`CLEAR_AREA_DEFAULT_HEIGHT = 3` in `_rewrite_clear_area` (spec'd in
`clear-area-exec-time-rewrite`), was never exercised by a trial.

## What Changes

- Change the prompt example so it omits an explicit `height`, letting a reading
  that names only a `size` fall into the default-3 branch.
- Re-measure o1 x5 and record how many readings omit `height` and hit the
  default path.

## Impact

- Affected code: `agent/l3_planner.py` prompt text only.
- Affected spec: none — the default-height behaviour is already spec'd in
  `l3-spec-driven-planning` ("Clarify or Refuse Instead of Inventing"); this is
  a measurement follow-up moved out of `clear-collects-drops-for-mining-order`
  and `mining-clear-terrain-only-below-feet` task 1.7.
- Backlog: not started; no code, no trial yet.

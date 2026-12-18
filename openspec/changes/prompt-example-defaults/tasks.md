# Tasks — prompt example defaults

Backlog. No spec delta: this changes a prompt example and re-measures. The
default-height behaviour itself is already spec'd in `l3-spec-driven-planning`
("Clarify or Refuse Instead of Inventing", the `CLEAR_AREA_DEFAULT_HEIGHT = 3`
bullet and its scenarios).

- [ ] 1.1 Change the `default_reading` example at `agent/l3_planner.py:739-740`
      so it omits an explicit `height` (the model copies `"height": 4` verbatim).
- [ ] 1.2 Re-measure o1 x5: record how many readings omit `height` and hit the
      `CLEAR_AREA_DEFAULT_HEIGHT = 3` branch (the eval is the measurement; no
      spec'd scenario requires it).
- [ ] 1.3 Check the rendered-prompt test ("The prompt asks for bound_kind as a
      required field") still passes and add an assertion that the example does
      not carry `height: 4` if one is needed.

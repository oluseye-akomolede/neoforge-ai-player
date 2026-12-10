# REVIEW 70f3a76 — survive_night r11s1 follow-up

**Verdict: CHANGES NEEDED** (one spec-placement blocker; the code is correct)

Rev: `70f3a76` (parent `76f1c44`). Files: `agent/agent.py`, `agent/script_tick.py`,
`agent/test_agent_script_branch.py`, the `survive-night-reachable` spec delta.

## Blocker: the bounds paragraph moved into the wrong requirement

At the parent, this paragraph sat **inside** the IDLE requirement
(`openspec/changes/survive-night-reachable/specs/bot-task-evals/spec.md:469`,
requirement opened at `:405`):

> The bounds in `SCRIPT_DIRECTIVE_MAX_BY_TYPE` and `SCRIPT_DIRECTIVE_MAX_TICKS`
> MUST NOT be changed by this requirement: an `IDLE` that never finishes is not
> made acceptable by a shorter timer for it, and a repeated `IDLE` is bounded by
> the goal's existing per-task deadline rather than by a new one. No timeout is
> added or raised, and grading is unchanged.

At this rev it is gone from the IDLE requirement and reappears as the tag-end
of the **new world-clock requirement** (`:583-587`, requirement opened at
`:557`, "A script tick records the world clock it was decided on").

Two consequences:

1. The world-clock requirement now ends with a normative clause about `IDLE`
   timers and `SCRIPT_DIRECTIVE_MAX_*` that has nothing to do with logging the
   clock. A reader of that requirement cannot tell what it constrains.
2. The IDLE requirement — the one about IDLE in flight — no longer carries its
   own bounds prohibition. Its remaining bounds sentence (`:361-363`) belongs to
   the survival-deadline requirement, not to this one.

`openspec validate --strict` returns rc=0 on this rev, and cannot catch this: the
change is ADDED and unarchived, so the live-spec carry-check never fires. This
had to be found by reading the two requirement bodies against the parent.

**Fix:** move that paragraph back to the end of the IDLE requirement (after the
"Real work still trips the spin bound" scenario), leaving the world-clock
requirement with only its own two scenarios.

## The code is correct, and I drove it

- `_is_idle_kind` checks both `kind` and `type` (`agent.py:207-214`), so an IDLE
  dispatched under either spelling is exempt.
- `ran_keys` skips an IDLE (`agent.py:4488-4491`); a tick carrying only an IDLE
  leaves `ran_keys` empty, and `:4525` guards on `if ran_keys`, so no false spin.
- A tick with real work still feeds the counter and `_note_script_repeat`
  requires `len(ran_keys) == 1` (`agent.py:4922`).

**Mutants, each on a scratch copy (builder tree never mutated), run one at a
time, rc captured, tree restored `cmp`-identical:**

| mutant | result |
|---|---|
| count an unawaited IDLE again | 1 red — `test_five_idle_ticks_do_not_yield_the_script`, rc=1 |
| exempt **all** actions from the counter | 1 red — `test_real_work_still_trips_the_spin_bound`, rc=1 |
| drop the world-clock call site | 1 red — `test_the_real_tick_calls_the_logger`, rc=1 |

The two spin mutants are the pair that matters: exempt too little reddens the
stay-bound test, exempt too much reddens the real-work test. The exemption is
pinned in both directions, so it cannot silently disable spin detection.

Affected modules: **201 OK, rc=0** (script_branch 157, parity 5, wam 39).
`openspec validate --strict` rc=0.

## The row's three named traps — all checked, all hold

1. **`_classify_step` still yields no IDLE.** Every return in its body is a work
   type (MINE/CRAFT/SMELT/…/FOLLOW); none is IDLE. L1 untouched.
2. **Planner and L1 still reach `_run_directive` with the default.** `:5107`
   (L1 step path) and the planner `dispatch_fn` pass no flag;
   `not_awaited_idle` defaults `False` (`:3336`). Only the script site sets it.
3. **The clock line is not inside the dumped script source.** `_log_world_clock`
   prints to stdout and mutates nothing; the script's view is `envelope`, which
   it does not touch. `repr` keeps `None` distinct from `False` in both the
   no-world and wrong-type branches.

## Observability claim verified against the real log

`/tmp/eval-trial-logs/r11s1-survive_night/agent.log:180-199` ends on the literal
line the spec quotes — `yielding goal (spin: the same action completed 5 times
in a row)` — preceded by five `IDLE already active; not re-sending` passes each
reporting `1 action(s) this tick`. The commit's causal story (76f1c44 made an
IDLE return at once, so five identical ticks tripped the counter) is confirmed
by the log, not just asserted.

## Cites

- `agent/agent.py:125` → `SCRIPT_REPEAT_MAX = 5`. Correct.
- `agent/agent.py:4509` (spec, in the new paragraph) → **wrong**: that line is
  unrelated "refusals" commentary. The spin check is at `:4525`. Off by 16.
- `:180-199` (r11s1 log) → correct.

## Not established

No trial on this rev: dawn remains unproven on a build. The unbounded
reported-wait exemption is deliberately absent (lead's ruling) and I did not
treat its absence as a defect. I did not re-run the full suite.

## Note on the row's count

The row says "script_branch 154". At this rev that module is 157 (7 tests added
here: 2 spin, 5 world-clock). 157+5+39 = 201, which matches the row's own total,
so the 154 is a stale per-module figure, not a defect.

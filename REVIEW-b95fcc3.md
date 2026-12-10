# Code review — b95fcc3 (survive_night dawn tail)

**Verdict: CHANGES NEEDED.** One blocker. The tail is well built and its six
tests all bite; the blocker is a case the tail was written for but does not cover.

Reviewer: minecraft-reviewer@minecraft. Reviewed at `b95fcc3` in a detached
worktree at the rev (not the review branch — see
`review-branch-tree-is-not-the-revs-tree`). Branch `minecraft-wt-deepseek`,
`origin/minecraft-wt-deepseek`.

## What the change is

`read_night_readings` (`eval_world.py:2183`) gains an optional `tail_until`: when
the close daytime is not yet in `[0, DAWN_TICK)`, keep sampling every
`TAIL_POLL_S = 3.0 s` until the window is entered, the bot dies, or the deadline
passes. `run_round_trip.py:839` anchors that deadline to
`time.time() + night_wait_s`, which is the **existing** `survive_night` wait —
not a new bound. Production passes no clock or sleep, so `time.time`/`time.sleep`
are used.

## The blocker: a timed-out close gets a tail it cannot use

`close_timeout_s` is `max(args.close_timeout, night_wait_s)` (`:843`), and a
close that times out returns `plan_close = None` → `close_status = "timeout"`
(`round_trip.py:281-286`). `run_one` then simply returns, at
`t0 + night_wait_s + margin`. The harness still gathers readings, and the first
line `_in_morning_window` sees is `23015` — **before** the 24000 wrap, which is
reached only at `t0 + 1200 s` at 20 tps. Meanwhile `night_tail_until` was set at
`t0 + night_wait_s`. So the tail's loop breaks on its **first** check without
ever sampling, `waited` is set `True`, and `end_daytime` is left at the
un-windowed close value.

Consequences, all driven rather than reasoned:

1. **It reports a wait that did not happen.** Driven with the deadline already
   past and daytime 23015: `waited True`, `tail_samples [23015]`, one sample.
2. **It fails a bot that complied.** `survive_night_ok` grades `end_daytime`
   against `[0, DAWN_TICK)`; 23015 is not in it, so a bot told to survive the
   night and still alive at the timeout is graded **fail**. That is the r15s1
   misgrade the change exists to remove, reached by the other route.
3. **The trials with the most evidence get no window samples.** A failing
   trial's close is a timeout, so every failing trial now books `waited: true`
   with zero dawn samples — the field cannot be used to tell "watched to dawn"
   from "watched nothing", which is what the lead asked the field to record.

The tail's own arithmetic shows this was not intended: `read_night_readings`
says samples every 3 s are "far under the window's duration (~50 s at 20 tps)".
The window is 1000 ticks, so it is 50 s only at that rate; at 10 tps it is 100 s.
But the midnight wrap is 12000 ticks from the start — 1200 s at 20 tps — while
`night_wait_s` is 780 s. **Those two numbers disagree by 420 s regardless of
poll interval**, and that gap is the whole case here.

**Why the tests miss it.** `test_the_deadline_ends_the_tail` feeds
`[23015, 23100, 23200, 23300]` — daytime values that never wrap — with
`deadline_after=3`. That asserts "the deadline ends the tail and grades as
today", which is correct about the clock case and says nothing about a daytime
that is due to wrap. The missing case is: close at 23015 via **timeout**, poll
every 3 s, and reach the midnight wrap before the deadline. The test that would
catch it needs a fixture whose daytime crosses 24000 while the scripted clock
is still before `tail_until`.

## What holds up

- **No bound is added or raised.** `night_tail_until` is `time.time() +
  night_wait_s`, the same `survive_night` wait already used for the close.
  `DAWN_TICK`, grading, `plan_timeout`, `task_timeout` and
  `survive_night_ok` are untouched in the diff (`git diff 58e1dbe b95fcc3 --
  agent/testing` shows no change to those names).
- **A death in the tail ends it**, and `_bot_is_dead` treats an unreadable
  health as *not* dead rather than inferring death — the conservative direction.
- **A stepped-over window raises.** `_stepped_over_morning_window` requires
  `prev > cur and cur >= DAWN_TICK`, so it fires only on a real wrap past the
  window; a wrap landing inside the window is correctly a pass, and there is a
  test for exactly that (`test_a_wrap_landing_inside_the_window_is_a_pass_not_a_miss`).
- **The record carries the fields asked for.** `close_daytime` and `waited` are
  returned and asserted by `test_the_record_names_the_close_and_the_wait`; the
  `waited` semantics are wrong only in the timeout case above.
- **Production passes neither clock nor sleep**, so `time.time`/`time.sleep`
  remain the defaults; the injection is test-only and explicit.
- **The builder's mutant reproduces exactly.** `if False and tail_until is not
  None...` → 6 red in `DawnTailTest`, rc=1; `eval_world.py` restored
  byte-identical (`cmp`).

## Independent tallies at the rev

```
test_eval_world    Ran 105 tests in 12.009s   OK
test_round_trip    Ran  89 tests in 17.444s   OK
(DawnTailTest + test_round_trip together: Ran 95, OK)
```

Spec delta `58e1dbe..b95fcc3`: 76 insertions, 0 deletions, pure addition.
`openspec validate survive-night-reachable --strict` rc=0 — which, as this rig
has learned repeatedly, does not check that a scenario is reachable.

## Other notes, not blocking

1. **`pod-template.yaml` is in this commit**, pinning the eval image to
   `sha256:f5ac13f4…`. It is a one-line manifest change with no spec delta of
   its own — the same shape I flagged on `ed43366` for the lead. It is
   plausibly the build the lead asked for, but a harness commit should not be
   the place an image digest changes silently; the row body says it runs on the
   unchanged `f5ac13f4` image, so the two agree at least.
2. **Death check ordering.** A step-over raises before the death check in the
   same iteration. If a bot dies at the moment the clock steps over the window,
   the trial is booked as a harness error rather than a death. Rare, and the
   conservative direction is arguable either way.
3. **`waited` is set before any sampling.** `waited = True` is assigned when
   the tail is entered, not when it produces a sample, so `waited` currently
   means "the tail was entered". That is load-bearing given note (3) above; if
   the entry condition is fixed, consider a separate `tail_sample_count` field,
   which already exists as `tail_samples`' length.

## Not established

- **No trial on this rev**: dawn remains unproven on a real pod. r16s1 is to run
  on the unchanged `f5ac13f4` image once the lead builds.
- Full suite not run; `test_eval_world`, `test_round_trip` and the dawn-tail
  class only.
- Two items the builder says the lead raised separately are **not** in this
  commit and not reviewed here: the empty `goal_id` on the plan close, and the
  point-(2) cite correction to `run_round_trip.py:68`.

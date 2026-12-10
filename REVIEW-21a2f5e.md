# Review: 21a2f5e — survive_night dawn tail, wrap-anchored deadline

**Verdict: PASS.**

Reviewed against `openspec/changes/survive-night-reachable`. Supersedes the
CHANGES NEEDED on `b95fcc3` recorded in `REVIEW-b95fcc3.md` / commit `ff0d4df`.

This commit closes the one blocker from `b95fcc3`. The verdict is a PASS because
the fix was driven through the real code, not read.

---

## The blocker at b95fcc3, and why it had to be real

`close_timeout_s = max(args.close_timeout, night_wait_s)`, so a close that TIMES
OUT returns at `t0 + night_wait_s + margin`. The tail's deadline was
`night_tail_until = t0 + night_wait_s` — already spent at that instant. The loop
in `read_night_readings` checks `if clock() >= tail_until: break` before its
first sample, so it broke immediately with `samples == [close_daytime]`.

That grades a bot that complied as failed, because the close daytime is outside
`[0, DAWN_TICK)`. It is the r15s1 misgrade reached by the other route.

The arithmetic that makes it certain rather than incidental:
the morning window is `DAWN_TICK` = 1000 ticks (50 s at 20 tps), but the 24000
wrap is **12000 ticks** from the start — 600 s — while `survive_night_wait_s` is
780 s. The gap does not depend on the poll interval.

The rev's own test `test_the_deadline_ends_the_tail` fed `[23015, 23100, 23200,
23300]` — values that never wrap — so it pinned the clock case and said nothing
about a daytime due to wrap. That is why it shipped green.

## The fix, at this rev

`eval_world.py:2242-2246`:

```python
if tail_ticks_until_wrap is not None and tps:
    tail_until = max(
        tail_until,
        clock() + tail_ticks_until_wrap / tps + TAIL_POLL_S)
```

- `max()` only, so no deadline is ever shortened.
- `tail_ticks_until_wrap = EW.ticks_to_wrap(night_start)` and `tps =
  report["tick_rate_tps"]`, threaded from `run_round_trip.py:656-660` — the
  MEASURED rate, not an assumed 20.
- `DAWN_TICK`, `survive_night_ok`, the grading rule and the pod deadline are
  untouched. No new bound.

## Driven, not read

A probe drove the real chain
`_run_against_world` → `_gather_world_readings` → `EW.read_night_readings` at a
detached worktree at `21a2f5e`, with the close timing out and the bot's daytime
at 23015:

```
world_check.satisfied = True
  close_daytime      = 23015
  end_daytime        = 35
  waited             = True
  tail_sample_count  = 17
```

The tail reaches the wrap and grades inside the window. (`rc=1` on that probe is
its own `round-trip` step stub returning a bare object; the `world-check` step
ahead of it is the real chain and is the thing under test.)

**Instrument note, because my first two attempts were inert.** Patching
`RRT.time` / `EW.time` does NOT reach the tail: `eval_world` binds
`clock=time.time, sleep=time.sleep` as DEFAULT ARGUMENTS at `def` time
(`eval_world.py:2189-2190`). The rev's own `tail_clock` / `tail_sleep` injection,
threaded from `run_round_trip.py:651-655`, is the only route. Both dead attempts
"reproduced" a defect that later drove clean once the injection was used — they
were broken instruments, not evidence.

## The five things asked for in the handoff

1. **Tail is survive_night-only and adds no new bound.** `tail_kw` is populated
   only on the `survive_night` world_check branch of `_gather_world_readings`;
   `night_tail_until` is `time.time() + night_wait_s`, the existing wait. Hold.
2. **A death in the tail ends it.** `_bot_is_dead(world)` breaks the loop, and a
   health that cannot be READ raises `WorldReadingError` rather than defaulting
   to "not dead" (`eval_world.py:2270` break, `:2279-2284` raise). Hold — this is the right polarity:
   an unreadable health must not become a survival claim.
3. **A stepped-over window raises a harness error, not a bot failure.**
   `_stepped_over_morning_window(samples)` raises `WorldReadingError`, booked as
   `harness_error`. A wrap *inside* the window is a pass, not a step-over. Hold.
4. **Trial JSON records `close_daytime` and `waited`**, plus
   `tail_sample_count` (taken as non-blocking note #2 from the b95fcc3 review,
   and needed: `waited` is set on ENTRY, so it cannot by itself distinguish
   "watched to dawn" from "entered the tail and sampled nothing"). Hold.
5. **Production passes neither `tail_clock` nor `tail_sleep`**, so
   `read_night_readings` keeps `time.time` / `time.sleep`. Hold.

## The builder's mutant

`if False and tail_until is not None ...` — 6 red in `DawnTailTest`, rc=1,
tree restored cmp-identical. Reproduced at the rev.

Their note on how their own fixture got there is worth keeping: the first version
passed under the mutant for the wrong reason — its clock advanced 3 s against a
10 s deadline, so the deadline never fired and removing the anchor changed
nothing. The new `test_a_timed_out_close_still_watches_to_the_wrap` drives
`deadline_after=0` with the wrap 985000 s away, so only the anchor can carry the
tail.

## Suites at the rev

- `test_eval_world`: 106 OK, rc=0
- `test_round_trip`: 89 OK, rc=0 (zero tail samples, no real-time wait)
- `openspec validate survive-night-reachable --strict`: rc=0
- Spec delta `76/0` against the parent, pure addition.

## Open, and not cleared by this review

- **No trial on this rev.** Dawn is still unproven on a real pod; r16s1 runs on
  the unchanged `f5ac13f4` image once the lead builds.
- `pod-template.yaml` rides in this commit. The row says no image is built here
  and the pin is the unchanged `f5ac13f4`; the same silent-digest shape flagged
  on `ed43366` applies — a commit cannot pin the digest of its own tree.
- **Full suite not run.** Affected modules only.
- Not in this commit and not reviewed here: the empty-`goal_id` plan-close
  follow-up, and the `run_round_trip.py:68` cite correction.

## Queue note

No queue row exists for the `b95fcc3` / `21a2f5e` handoff — `rig queue list`
carried none addressed to this seat. Reviewed from the message and recorded
here, rather than minting a row to make the work look routed.

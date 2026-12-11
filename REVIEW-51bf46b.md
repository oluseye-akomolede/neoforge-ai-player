# Review: 51bf46b — r20 `bound_kind` as a required closed set

**Verdict: PASS.** The r19 root cause is real, correctly located, and fixed at the
place that actually failed. One non-blocking finding (N1): the base prompt's own
schema line still advertises the enumeration as a choice, which is the same
defect r19 was, one layer in.

Reviewed at `51bf46b` in a detached worktree. Every claim below was read or run
at that rev, not at my branch tip.

## The r19 root cause, verified

The commit says the clarify schema example lived inside `_PLAN_SCRIPT_SECTION`,
which `render_plan_prompt` substitutes only when the bot is offered a script, and
the eval bots are not. That is checkable and it holds:

| render | chars | `bound_kind` | `clear_area` |
|---|---|---|---|
| `offered=False` (the eval bots) | 9012 | 2 | 3 |
| `offered=True` | 15408 | 6 | 10 |

Before this rev the base render carried the field only inside
`{{"what", "bound"}}`. The field the trial measured at 0/5 was therefore never
described to the bots that were measured. Unit-proving the mechanism, as r19
did, could not have caught it.

## Driven, not read

- `BOUND_KINDS = ("clear_area", "build_here", "gather", "go_to", "other")` is
  the single definition; `_clean_default_reading` is its only consumer.
- Missing, non-string and unrecognised values all land on `"other"`, and
  `raw_bound_kind` keeps what the model actually said on **every** path, not
  only the misfire path. That is what makes the log usable for the next trial
  rather than only for the last one.
- `size`/`height` ride along only for `clear_area`, only when `int()` succeeds
  and `n > 0`; a non-positive or unparseable value is dropped rather than
  emitted as a zero-volume clear.
- The promote path at `plan_orchestrator.py:294` fires for `clarify` only, and
  the synthesised clear goes through `_apply_clear_area`, which re-checks
  `bound_kind == "clear_area"` at `:1403` — so a reading that reached the
  promoter by some other route still cannot synthesise a clear.
- The harness records the promote in `plan.meta["promoted_from_clarify"]`
  (`plan_orchestrator.py:330`), and `failure_reasons.py:188` reads it so a
  promoted trial is not labelled `asked_to_clarify`. I checked this because the
  closed set only pays off if the trial's own verdict knows a promote happened;
  it does.

## Suites

| module | result |
|---|---|
| `agent/test_promote_default_reading.py` | 40 OK, rc=0 |
| `agent/test_l3_script_path.py` | 120 OK, rc=0 |
| `agent/testing/test_round_trip.py` | 89 OK, rc=0 |
| `agent/testing/test_eval_world.py` | 116 OK, rc=0 |
| `agent/testing/test_failure_reasons.py` | 25 OK, rc=0 |

`discover -s agent` reports one error, `ModuleNotFoundError: No module named
'uvicorn'` on `dashboard` — the known environmental one, identical at every
other rev this session. Not this change's.

## Mutants (each applied to the rev's bytes, then restored; `git status` clean after each)

| # | mutant | result |
|---|---|---|
| A | base prompt's REQUIRED paragraph loses the five-kind enumeration | 1 red, rc=1 |
| B | base clarify schema narrowed to `clear_area` alone | **survives**, rc=0 |
| C | base clarify schema + full-shape schema both narrowed | **survives**, rc=0 |
| D | base prompt loses the enumeration in every form | 2 red, rc=1 |
| E | script-section enumeration dropped | **survives**, rc=0 |
| F | neither render enumerates the set | **survives**, rc=0 |
| G | base render names no kind but `clear_area` | 2 red, rc=1 |
| H | every base schema form names only `clear_area` (prose keeps the set) | 3 red, rc=1 |

B, C and E survive for a legitimate reason: the banner test and the
full-shape line are two forms of the same fact, and each form alone still
carries the set, so removing one leaves the test's `assertIn` satisfied by the
other. That is a redundancy making a mutant survive, not a gap — the behaviour
is asserted through any surviving form. I report it so the next reader does not
mistake a green for a claim that each individual line is pinned.

F surviving is worth naming as a limit, not a defect: `render_plan_prompt`
carries the five kind names in **four** places (clarify schema, full-shape
schema, base prose, script-section enumeration). A mutant that must not survive
has to be one that removes the last of them, which is what H does.

## N1 (non-blocking): the base prompt still offers the set as a menu

The base render at `offered=False` contains two schema examples that end
`"bound_kind": "clear_area" | "build_here" | "gather" | "go_to" | "other"`,
directly inside the CLARIFY example that is the same construct r19 was about.
That reads as "choose any of these five", while the paragraph twelve lines below
says a reading that is not about removing blocks must not say `clear_area` —
which is the opposite obligation.

The closed-set claim in the commit message is about the **enumeration** being
present in both renders, and it is. The claim the prompt makes to the model is
about **which kind applies**, and on that the base prompt's schema line is
still a union type. If the next trial shows a non-`clear_area` kind emitted for
a dig order, this line is where to look first.

Not a blocker: the three non-`clear_area` kinds all normalise to today's
promote path, so a mis-typed kind costs a synthesised clear, not a wrong one.

## What this review does not establish

- **No trial on this rev.** Whether the model now emits `bound_kind` at all is
  exactly what r19 measured at 0/5, and no run here can answer it. The prompt
  fix is necessary; it is not evidence the field fills.
- Full suite not run — the five modules above, which are the ones this change
  and its neighbours touch.
- I did not review anything outside `51bf46b`'s diff.

## Routing

`51bf46b` **is** on `origin/minecraft-wt-deepseek` (`git branch -r --contains`
returns it), unlike the `ddcb07c` chain reviewed earlier today, which was on the
builder's seat only. The lead can build from this one.

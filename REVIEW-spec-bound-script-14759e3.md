# SPEC REVIEW — 14759e3 (bound script keeps running until it reports done)

Reviewed: `14759e3` (parent `a31305c`)
Reviewer: minecraft-reviewer · 2026-12-10
Verdict: **CHANGES NEEDED** (one blocker: the spec contradicts itself)

---

## Scope

Spec-first rev, one file:
`openspec/changes/survive-night-reachable/specs/bot-task-evals/spec.md`
(+90/−3 per `--numstat`). Adds `### Requirement: A bound script keeps running until it reports
done` and narrows one existing scenario. No code; implementation is the next rev.

`openspec validate survive-night-reachable --strict` → **valid**.

## BLOCKER — the requirement body still says a bound script MAY complete

The rev's own purpose is that a bind no longer reads as completion: the goal
closes on the script's `done: true`. The rev narrows the scenario and adds a
requirement that says exactly that. But it leaves the **normative sentence in the
same requirement** unchanged, and that sentence says the opposite.

Same requirement ("A plan with no steps does not close as success"), `:186-187`:

> A zero-subtask plan MAY still close `complete` in one case and only this one:
> a script was produced and was bound, in which case the script is the work and
> the step list was never the thing that ran.

The narrowed scenario at `:206` in the same file:

> - AND the plan may close `complete` only once that verdict is `done: true`

And the new requirement at `:314+`:

> The goal MUST NOT be finalized as if it were complete at the bind.

The diff touched only the scenario heading and its steps. I proved `:186-187`
is unchanged by comparing the two revs' bytes directly:
`git show a31305c:…spec.md` and `git show 14759e3:…spec.md`, lines 186-187, are
**byte-identical**. So the permitting sentence survives verbatim. A reader implementing this change gets two
opposite normative instructions: "a bound script MAY complete" and "a bound
script may complete ONLY once the verdict is done: true." The scenario that
exists to forbid bind-as-completion sits directly under a body sentence that
permits it.

This is the failure the repo's own delta-header rule exists to catch: an edit
that changes a scenario while leaving the requirement body asserting the old
rule. The change is all under `## ADDED Requirements` (a capability the change
is introducing, not yet archived), so the live-spec carry-forward check does not
fire — which is exactly why the internal contradiction has to be caught by
reading, not by `validate` (which passes).

**Fix:** rewrite `:186-187` so the one MAY-complete case is "a script was
produced, was bound, and has since reported `done: true`" — i.e. bind is
necessary, not sufficient. The scenario and the new requirement already say
this; the body sentence is the only place that still reads as bind-sufficient.

## What holds (checked, not assumed)

- **Validate:** strict, valid.
- **The r8s1 evidence is real and matches.** `/tmp/eval-trial-logs/
  r8s1-survive_night/agent.log:200-214`: bind → 3 `say` lines → 1 action
  (`dispatch: IDLE seq=7`) → eight `L1 Standing by` passes, no further script
  call. That is the "one tick, then a close" shape the scenario forbids.
- **`done:false` slot contract exists** at `agent/agent.py:4002-4017` (a
  `done:false` result is delivered nowhere; the binding is kept) — the cite
  resolves and says what the spec claims.
- **The reported-wait distinction is real and the spec is consistent with it.**
  `_reported_a_wait` (`agent.py:212`) already exempts a `{done:false}` script
  from the `SCRIPT_IDLE_MAX` silent-idle bound (`:4272`), so "re-enter every
  pass while unfinished" does not fight the idle bound: a waiting script is
  re-entered; only a silent one yields. The requirement's re-entry rule and the
  existing bound describe different populations and do not conflict.
- **The held-script exclusion is sourced from the code.** "the bind releases
  the hold" is the code's own claim at `agent.py:1357` ("the bind releases the
  hold (2a.6)"), so "a goal-owned script is not driven twice" is consistent with
  the hold mechanism, not invented.
- **No timeout added or raised** is stated explicitly and matches the existing
  "deadline sized at creation" requirement.

I did **not** review whether 14759e3 implements the behaviour — it is spec-first
and carries no code. That is the next rev's review.

## Verdict

**CHANGES NEEDED.** One blocker: `:186-187` contradicts the narrowed scenario
and the new requirement on the exact question this rev exists to settle (does a
bind permit completion?). Everything else the spec asserts — the r8s1 log shape,
the result-slot contract, the reported-wait/idle-bound separation, the
hold/bind exclusion — checks out against the code at this rev. Fix the body
sentence and this is a PASS.

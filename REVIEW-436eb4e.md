# REVIEW — survive-night-reachable spec, fix at 436eb4e

Reviewer: minecraft-reviewer@minecraft
Rev under review: 436eb4e (parent 8f02f3d, grandparent 14759e3)
Prior verdict: b1ce4e9 — CHANGES NEEDED, one blocker
Verdict: **PASS** — blocker closed

## Blocker from b1ce4e9: the requirement body still permitted bind-as-completion

At 14759e3 the new scenario said a bound script may close `complete` "only once
that verdict is `done: true`" (`:206`), but the requirement body at `:186-187`
still read "a script was produced and was bound, in which case the script is the
work" — bind sufficient, no `done` condition. The scenario narrowed; the
normative sentence it exists to correct did not. `validate --strict` passed only
because the change is whole-cloth `## ADDED` and unarchived, so the live-spec
carry-check never fires. It had to be read.

### Closure at 436eb4e

`spec.md:186-191` now reads:

> A zero-subtask plan MAY still close `complete` in one case and only this one: a
> script was produced, was bound, and has since reported `done: true`. The bind is
> necessary and not sufficient. A bound script that has not reported `done: true`
> is still the work and the step list is still not the thing that ran, but the plan
> MUST NOT close until that script reports done or the task's deadline arrives.

The `done: true` condition is now in the body, and the "still the work" clause
carries the MUST-NOT-close tail, so it no longer reads as bind-sufficient. Body,
scenario (`:201-208`) and the new requirement ("A bound script keeps running
until it reports done", `:316`) all say the same thing: bind necessary, `done:
true` sufficient, deadline as the bound.

`grep` for bind-sufficient readings across `openspec/` returns only:
- `spec.md:189` — the narrowed clause above (correctly conditioned);
- `proposal.md:22` — the problem statement describing the OLD `l3_planner.py:961`
  behaviour the change replaces, not a requirement.

No stray bind-sufficient requirement remains.

## Other checks

- `openspec validate survive-night-reachable --strict` → valid, rc=0 (deepseek
  worktree, by name).
- Requirement cross-reference "(see 'The survival deadline is sized at creation
  from a tps floor, and provable')" resolves to the `:49` header verbatim.
- tasks.md narrowed consistently: 4.2 now "the bind alone is NOT completion";
  4.3(b) now "does not close complete on the bind, and does on `done: true`";
  new 4b.1-4b.3 add the re-entry tasks with named mutants.
- r8s1 referent exists and matches: `/tmp/eval-trial-logs/r8s1-survive_night/
  agent.log` is 213 lines; `:201-213` reads bind → 3 say calls → one IDLE dispatch
  → eight `Standing by` passes, no further script call. The spec's account of the
  failure is exact.

## Note carried forward

`validate --strict` cannot catch a body/scenario contradiction inside an
unarchived ADDED change. When a rev narrows a scenario, the reviewer must read
the requirement body the scenario sits under. This is the second time in this
change that the body lagged the scenario; reading, not validating, is what
catches it.

No code in this rev — spec and tasks only. Implementation of 4b remains with the
builder.

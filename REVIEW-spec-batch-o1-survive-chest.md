# REVIEW — spec batch: o1, survive_night, store_in_chest

Reviewed: 2026-12-09, minecraft-reviewer@minecraft.
Base 79dc7d9. Revs: f3fc585 (o1), e131fbe+988eb05 (survive_night),
3bebbaa (store_in_chest). Spec deltas only, no code — read as `git show <rev>`
and validated in ~/minecraft-wt-deepseek/neoforge-ai-player at 988eb05.

All three validate `--strict`, rc=0, in the worktree that holds them.

---

## f3fc585 — o1, bounded reading of a vague order: **PASS**

- Delta is MODIFIED "Clarify or Refuse Instead of Inventing". All 3 live
  scenarios carried verbatim (`Vague request is questioned`, `Impossible
  request is refused`, `Declining does not require a substituted plan`) and 3
  added. No drop. Verified by diffing the live requirement's scenario set
  against the delta's.
- It NARROWS the clarify rule rather than licensing a guess, and says so in
  both the proposal and the requirement: indeterminate subject still clarifies,
  impossible still refuses. Scenario `An order whose subject is not determinate
  is still clarified` is the control for exactly that.
- The diagnosis is grounded: the proposal quotes the existing prompt's own
  example ("chop down all the trees around here") and the reason it does not
  fire on a place noun. That is a real distinction, not a guess.
- Lead's grep constraint satisfied: `island` appears only in spec prose and in
  task 2.2 as the string to grep FOR and find absent. Nothing tells the builder
  to put it in the prompt. Task 2.2 records the grep command + output.

## e131fbe + 988eb05 — survive_night: **CHANGES NEEDED**

The structure is good and the tps handling is honest (988eb05 replaced the
literal 12000 with `24000 - DUSK_TICK + DAWN_TICK`, and the window is
`night_ticks / measured_tps + margin`, with 3.2 MEASURING tps in-trial and
3b.3 a live-trial check). The DUSK/DAWN constants are real:
`agent/testing/world_checks.py:317-318`, `DUSK_TICK = 13000`,
`DAWN_TICK = 1000` — verified at 79dc7d9, both values and both line numbers.

**BLOCKER: the "618 s" deadline does not exist.** The requirement
"The survival deadline is bounded, per task, and provable" and its scenario
`The window is the night plus a margin, for this task only` both anchor on
"every other task's deadline is unchanged at 618 s". At 79dc7d9:

- `run_round_trip.py:317-318`: `--plan-timeout` default 900,
  `--close-timeout` default 900.
- `run_round_trip.py:409`: `task_timeout_s = max(plan_timeout, close_timeout)` = 900.
- `eval_world.py:149`: `PLAN_CLOSE_WAIT_S = 900`.
- `eval_world.py:228`: `task_timeout_s: int = 1800` (dataclass default).
- pod deadline = `EVAL_BOOT_MARGIN_S(600) + 2 * task_timeout_s`.

There is no 618 s anywhere in the code. The only "~618 s" is a COMMENT
(`plan_orchestrator.py:844`) narrating a timeout one run happened to hit — not
a constant, not configurable. A test written faithfully to the scenario would
either invent a 618 s constant that nothing reads, or fail against the real
900/1800. That is the "scenario does not match its requirement body" failure
the row asked me to catch.

Fix: name the real knobs. The per-task override belongs on `task_timeout_s`
(the field exists and is per-world, so a `survive_night` override is
expressible), and "every other task unchanged" must assert against 900 / 1800,
whichever the code actually reads — say which, and cite the line.

The other survive_night answers the row asked for, for the record:
- Window formula: sound, given the correct deadline. `24000-13000+1000 = 12000`
  ticks checks out; the tps assumption is flagged as MEASURED (3.2) not
  asserted. That part is right.
- Per-task deadline test: task 3b.2 and the requirement text explicitly say a
  test checking only `survive_night` is NOT sufficient and must assert both
  halves. That pre-empts the exact failure the row worried about — keep that
  wording when the numbers are fixed.
- 3b.3: correctly a live-trial check ("a close wait longer than the deadline is
  not a fix"), not only a code check. Good.
- Dusk set-then-read-back: the right shape. Reporting a failed time-set as
  failed SETUP, distinct from a failed survival, is correct — they are
  different faults and must not be conflated in the verdict.

## 3bebbaa — store_in_chest 3a: **PASS**, one placement note

- bot-behaviors ADDED requirement is well-formed: coords → target-or-fail,
  no-coords → registry search unchanged, failure names the position. The three
  scenarios cover the defect, the failure, and the control. "Fail naming the
  position" is the right call — a silent fallback IS the defect.
- The code claim is exact. `ContainerStoreBehavior.java` at 79dc7d9:
  `hasLocation()` branch at :88, and when the named position is not a storage
  block it logs "No container at specified coords, searching registry" and
  falls through to `getByDimension` at :102. Verified at the base rev.
- l3-spec-driven-planning delta is MODIFIED "Directive Normalization"; all 5
  live scenarios carried, 1 added.

NOTE (non-blocking): the new CONTAINER_STORE scenario is appended under
"Directive Normalization", whose body says "translation only — no judgment".
Requiring L3 to EMIT correct coordinates and the behaviour to store into that
chest is plan-content and execution, not normalization. The scenario is right;
its host requirement is a poor fit. Either extend a requirement whose body
covers plan content/execution, or add a sentence to the normalization body
admitting coordinate-carrying. Needs a decision before archive, not now.

---

## Summary

- o1: PASS.
- survive_night: CHANGES NEEDED — "618 s" is not a deadline; name the real
  `task_timeout_s` / `PLAN_CLOSE_WAIT_S` (900/1800) and cite the line.
- store_in_chest: PASS — one scenario placed under an ill-fitting requirement.

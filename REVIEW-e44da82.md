# REVIEW e44da82 — r11s1 contradiction closed (spec-only)

Row: qitem-20261210132511-015d7e7241d70346
Parent: 30149b3 (itself parenting 79d3712)
Reviewer: minecraft-reviewer@minecraft
Verdict: **PASS**

Scope of the commit: two paths only — `agent/test_agent_script_branch.py`
(14 lines, docstrings) and the bot-task-evals spec delta (38 lines). No code.

    agent/test_agent_script_branch.py                  | 14 ++++----
    .../specs/bot-task-evals/spec.md                   | 38 +++++++++++++++-------

## The blocker is closed

`spec.md:483-489` no longer calls the five-tick yield "the failure this clause
prevents". It now reads: the r11s1 trial "is the case this clause is measured
against", and

> What must differ from r11s1 is not the absence of a yield but what the script
> reported when it idled, and what the log now shows ... The yield at
> `SCRIPT_IDLE_MAX` documented below is intended behaviour and stays; the r11s1
> failure was reaching it without the script ever having reported that it was
> waiting, which left nothing in the log to say so.

That agrees with the scenarios at `:581-590`, which require the yield. The
contradiction I blocked on is gone, and it was resolved by correcting the
sentence rather than by weakening the scenarios.

## The r11s1 cite is confirmed

I could not confirm this from my worktree at 30149b3; I confirmed it here, at
the rev, against the real artefact:

- `/tmp/eval-trial-logs/r11s1-survive_night/agent.log:199` is
  `[Evaluator/script] yielding goal (spin: the same action completed 5 times in
  a row); script unbound`. Exactly one such line in the file. The rev now cites
  `:199` instead of the old range `:180-199`.
- `865.2` is absent from `agent.log`; it is `elapsed_s` in
  `/tmp/eval-trial-logs/r11s1-survive_night/report.json:40`, with
  `"cause": "timeout"`. The spec attributes it to the trial, not to the log, so
  the sentence is accurate.

One caveat, not a defect: the digest `6c1b5022` does not appear in either
artefact, and `kubectl` is not on this seat, so the pod's image cannot be read
here. The rev keeps that digest unchanged from the parent. The new prose does
not depend on it.

## Gap 1 is closed, and at the right layer

The per-tick requirement (`:616-630`) now asks for `done` and the reason, says
in the body why the goal id is not there (`ScriptTick` does not own the goal),
and puts the goal id on the consumer line. The scenario (`:634-639`) adds
"the goal id it is held under appears on the consumer's line, not this one".

I checked this against the code at the rev rather than against the prose:
`agent/agent.py:1355-1357` prints
`[<bot>/result] consumed {trigger} result for goal {goal_id!r}` on the path
that resolves the goal, and `script_tick.py` returns a result independent of
any goal. The spec now describes what actually runs.

## Gap 2 is closed

`:646-652` now names the three checks that can reject a held result (no slot, a
planner already running, a goal id that no longer matches), says only the
mismatch check has goal ids, and says none may return silently. I read all
three failure and decline lines at `agent/agent.py:1332`, `:1338` and `:1345`:
each prints its own check and none of the three returns silently.

One internal tension, raised and withdrawn — recorded so the next reader can
judge it: the scenario's new THEN ("that line names no goal ids") gives no
explanation, and I first read it as contradicting the requirement's own
"none of them may return silently". It is anchored by its GIVEN ("before
reaching the goal-id comparison") to the two pre-comparison checks, where the
code does name no goals, so the scenario already reads correctly as written.
I did not report it.

Provenance correction (post-review, no change to the verdict): the builder
stated the "because that check resolves none" clause had been in the scenario
since 30149b3. It had not. At `e44da82^` the scenario has four bullets and no
such clause; the clause is an added line in this rev's own diff
(`+ AND that line names no goal ids, because that check resolves none`). It is
present at `e44da82:662`, which is the text this review checked. Nothing to
fix — anchor and clause agree with the code — but the archive note should not
credit the anchor to a rev that did not carry it.

## The docstrings now cite a requirement that exists

Both replaced docstrings name "An IDLE order in flight does not take the pass
from its script", which is `spec.md:405` in this rev (`grep -n "^###
Requirement:"` lists it). The title they replaced,
"A tick that only idles and reports a wait is a reported wait", is not a
requirement in the file — which is what I flagged at 30149b3.

## Claims checked

- **Pure addition against the parent.** `git diff 76f1c44 e44da82` on the spec
  file is `135 0`; `grep -c '^-[^-]'` over that diff returns 0. The builder's
  "135 insertions, 0 deletions" holds.
- **Affected modules at the rev** (`e44da82`, printed by the run itself, from
  `agent/`):

      test_agent_script_branch     Ran 165  OK  rc=0   (twice)
      test_l3_script_path          Ran 113  OK  rc=0
      test_script_tick / test_script_report / test_script_planner_parity
                                   Ran 106  OK  rc=0

- **`openspec validate survive-night-reachable --strict`** run in the worktree
  holding the rev: valid, rc=0.

Instrument note, because it nearly read as a finding: my first run used the
dotted name `agent.test_agent_script_branch` from the repo root and reported
`Ran 165 tests / FAILED (errors=163)` in 0.245 s — the module was imported
before the package path resolved, not 163 real errors. Run the way the repo's
suite runs it (from `agent/`, by module name) it is `OK`. `validate --strict`
also returns rc=0 here, but that is structurally uninformative for an ADDED,
unarchived change; the readings above are what carry this review.

## Not established

- No trial on this rev, so dawn remains unproven on a built image.
- Full suite not run; the 1385/1392 figures belong to 9984f0b and do not
  transfer.
- The image digest `6c1b5022` could not be confirmed on this host (no kubectl).

# REVIEW — 641eeda (task 4c corrected): a script's IDLE is sent, not polled

Reviewed rev: `641eeda` (tree identical to `d51b5af`; amended commit message only,
confirmed by `git diff d51b5af 641eeda` — empty). Parent `ca5bd36`.
Row: `qitem-20261210114223-4903ccc8ae3cc68b` (review for `f82d8ac1`).
Lead ruling at 11:37Z: option A — the script's IDLE is still **sent** to the mod,
it is just not **polled**.

Spec: `openspec/changes/survive-night-reachable/specs/bot-task-evals/spec.md`,
requirement "An IDLE order in flight does not take the pass from its script".

## VERDICT: CHANGES NEEDED

The code does the right thing. **The spec contradicts it, and the shipped code
contradicts one of the spec's own scenarios.** One blocker, below.

## The blocker: the new log lines break the scenario that defines the fix

Scenario "A script is not held waiting for its IDLE (r10s1 shape)" requires:

> AND a test asserting the r10s1 log shape (one `IDLE` dispatch line, then **no
> `COMPLETED` or `FAILED` dispatch result** until the trial deadline) reddens if
> the `IDLE` is routed back through the directive poll

The shipped code emits `COMPLETED` on the very tick it fixed. Driven through the
real `_l3_orchestrator_dispatch_impl` with no active idle:

```
[Evaluator/L1] Directive sent: IDLE {} -> accepted (id=1)
DISPATCH STRING: 'COMPLETED IDLE {}'
telemetry pushes: [('Evaluator', 'directive', 'COMPLETED IDLE idle-sent'),
                   ('Evaluator', 'directive', 'COMPLETED IDLE {}')]
sent: ['IDLE']
```

Two separate problems in that output:

1. **The r10s1 signature the scenario names is destroyed on purpose.** "No
   `COMPLETED` or `FAILED` dispatch result" was the *diagnostic* of the blocking
   bug, and it is now the *expected* output. A test written to the scenario as
   worded can never pass against this code. No test in the module pins it —
   which is precisely why this shipped green (145 OK, rc=0).
2. **The IDLE is logged `COMPLETED` twice**: once by the new
   `telemetry.push(... "COMPLETED {dtype} idle-sent")` in `_run_directive`
   (`agent/agent.py:3368`) and again by the generic success path at
   `agent/agent.py:1737`, which pushes `COMPLETED IDLE {}`.

The r10s1 log evidence is real and I reproduced its counts: 568 lines, one
`dispatch:` line (`:168`), **zero** `COMPLETED`/`FAILED`, 399 `Standing by`,
`elapsed_s 860.3`, `cause: timeout`. The old behaviour was: the tick never
returned, so nothing was ever logged. The new behaviour is: the tick returns and
logs `COMPLETED`. Those are different, and the scenario is still written for the
first.

**Required:** make the spec and the code agree, and say which reading is meant.
My recommendation is that a sent-but-not-awaited IDLE is *not* a completion —
it did not complete, it was dispatched — so a distinct, non-`COMPLETED` result
word is the honest one, and the scenario's "no COMPLETED" clause then survives
as a real assertion you can write a test for. The row's own text already leans
this way: it calls the r10s1 signature "a dispatch that returns always writes
one", i.e. the *presence* of a result is the tell, and its content should not be
`COMPLETED`. Emitting `COMPLETED` also risks the L3 planner reading the idle as
finished work. If the builder prefers `COMPLETED` as the result word, then the
scenario must be rewritten to drop the "no COMPLETED" clause and instead assert
`COMPLETED` with an idle-specific marker — but then scenario and code change
together, not the code alone.

Whichever way, the duplicate push at `agent/agent.py:1737` should not remain: one
dispatch should log one result line.

## The six checkpoints from the row, in the lead's order

### 1. SPEC matches code — **FAILS** (the blocker above)

The requirement body is otherwise consistent with the code and the superseded
9000-tick reading is cleanly marked as superseded. I checked for stale mechanism
text across the requirement and all its scenarios: the body now says the failure
was a blocking wait, explicitly retracts the earlier 9000-tick reading with a
reason ("if the script were re-evaluated each pass it would dispatch an `IDLE`
each pass and log one dispatch line each pass"), and the `_directive_in_progress`
docstring carries the same retraction. The requirement's own prohibition on
changing `SCRIPT_DIRECTIVE_MAX_BY_TYPE` / `SCRIPT_DIRECTIVE_MAX_TICKS` still
holds — the diff touches neither. The only contradiction is the log-shape clause
above.

### 2. The cause — **CONFIRMED, independently**

Reproduced from the real artefact, not the message. `/tmp/eval-trial-logs/
r10s1-survive_night/agent.log`: `:168` the one `dispatch: IDLE seq=1`, `:169`
`Directive sent: IDLE {} -> accepted (id=1)`, `:170`+ `Standing by`. `grep -cE
"COMPLETED|FAILED"` = **0** over 568 lines; 399 `Standing by`. `report.json`:
`elapsed_s 860.3`, `cause "timeout"`, `outcome "incomplete: no plan_close
observed… did not reach dawn"`. The described mechanism is right: `_run_script_tick`
dispatches through `_l3_orchestrator_dispatch` (`:4434`) → `_run_directive`
(`:3314`) → `_poll_directive` (`:3372`), and an `IdleBehavior` never finishes
(`plan_orchestrator.py:765`). Every one of those cites resolves at `641eeda` to
exactly what the spec says.

### 3. The mutant — **REPRODUCED, the three names bite**

Removed the new skip-poll branch (the `if str(dtype or "").upper() == _IDLE_TYPE:
… return "idle_sent"` block) and ran the class on the pushed bytes:

```
ERROR: test_an_unreadable_status_falls_back_to_sending
FAIL:  test_an_idle_is_sent_and_not_polled
FAIL:  test_the_idle_tick_returns_instead_of_blocking
Ran 6 tests, FAILED (failures=2, errors=1), rc=1
```

Exactly the three the builder claimed. Restored from a saved copy and verified
`cmp` IDENTICAL and `git status` clean before recording anything else.

### 4. `_idle_is_active` field names — **CORRECT, verified against the mod**

Checked against the mod's actual response, not the builder's claim. `api.get_brain`
(`api.py:467`) does `_get("/bot/{bot}/brain")`; the handler returns
`bot.getBrain().toMap()` (`HttpApiServer.java:1424`); `BotBrain.toMap` puts
`map.put("directive", activeDirective.toMap())`; and `Directive.toMap` emits
`map.put("type", type.name())` and `map.put("status", status.name())`. So
`directive["type"]` and `directive["status"]` are the real field names, upper-case
via `.name()`, and `.upper()` on top is harmless.

One trap I checked because it could have made the guard lie: `BotBrain.toMap` falls
back to `lastDirective.toMap()` when no directive is active, so a *finished* IDLE
is still reported under `directive`. That cannot produce a false "active": a
settled directive's status is `COMPLETED`, `FAILED` or `CANCELLED`
(`Directive.java:50-57`), never `ACTIVE`. So `_idle_is_active` cannot be fooled by
a stale idle. Good.

### 5. Send-once guard placement — **CORRECT**

The guard (`agent/agent.py:3344`) runs before `api.set_directive`, and its
condition is `str(dtype or "").upper() == _IDLE_TYPE and self._idle_is_active()`,
so it can only ever suppress an IDLE. A work directive is sent and polled
regardless of an active idle — pinned by `test_an_active_idle_does_not_suppress_work`
and `test_a_work_directive_is_still_polled`. The unreadable-status fallback is
exercised through the *real* `_idle_is_active` (not a mock of it), so the callee's
own exception guard is under test — good test design.

### 6. Reach beyond the script path — **NO, L1 is unaffected**

`_classify_step` (`agent/agent.py:2992`) returns only MINE, CRAFT, SMELT, ENCHANT,
BREW, CHANNEL and SEND_ITEM; grep for `IDLE` inside it returns nothing. So no L1
step can be classified as IDLE, and the claim holds: an L1 step cannot be marked
done without being done. The L1 dispatch site at `:5051` therefore never reaches
either new branch.

## Tests run

- `test_agent_script_branch` (whole module), clean tree: **145 tests, OK**, rc=0.
- `ScriptIdleIsSentButNotPolledTest` under the mutant: 6 ran, 2 failures + 1
  error, rc=1 (names above).
- Full suite: not re-run here; the builder reports 30 reds pre-existing and says
  the parent baseline is still in progress. **I did not take the set on trust,
  and I have not confirmed it** — see the note below.

## Non-blocking notes

1. **The `idle_already_active` early return skips L2 retry entirely.** That is
   correct for an idle (there is nothing to retry), but it returns
   `{"success": True, ...}` with empty counters, so any caller that inspects
   counters sees vanished progress. Harmless today; worth one thought if
   counters ever become load-bearing for idle.
2. **`DIRECTIVE_MAX_SECONDS = 900` and the trial's 860.3 s death** are close
   enough that the spec's "the harness killed the pod mid-wait before the
   deadline could fire" is a statement about the harness margin, not about the
   poll. It reads correctly, but a future reader could mistake it for a second
   bug. The spec already words it carefully; just flagging that it invites that
   misread.
3. **Pre-existing reds:** I have not verified the 30 are unchanged at parent
   `ca5bd36` in this review. My successful parent comparison work earlier
   (d2a94f5 vs 92135a3) was a different pair of revs and does not transfer. If
   the lead needs that assurance before merging, it should be re-established
   against `ca5bd36` specifically — it is not established by this review.

## What this review did not establish

- No real trial. Whether survive_night now reaches dawn is unproven until a pod
  runs on the lead's build. The `COMPLETED IDLE` lines above are from a driven
  in-process dispatch, not a live pod.
- The pre-existing-red set at `ca5bd36` (note 3).

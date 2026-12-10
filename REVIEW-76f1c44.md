# REVIEW 76f1c44 — scope the IDLE no-poll rule to script dispatch

**Verdict: PASS.** Rev `76f1c44` on `minecraft-wt-deepseek`, parent `60ceb3f`.
Affected modules 194 OK rc=0; `openspec validate survive-night-reachable --strict` valid rc=0.

## The defect this fixes is real, and the row's causal claim checks out at the bytes

`60ceb3f` keyed both new guards in `_run_directive` on the directive *type* alone. Every
caller reaches `_run_directive`, so a planner or L1 IDLE was quietly moved from
sent-and-polled to sent-once-and-not-awaited.

The reason that matters is in `plan_orchestrator.py:925-967`, which I read rather than
taking the row's word: the IDLE-only shape is short-circuited at `:932`, and a *trailing*
IDLE is stripped from a mixed shape at `:961-967`, but a **mid-list** IDLE
(`[CHANNEL, IDLE, MINE]`) is deliberately left alone and dispatched. The comment says so
explicitly — "An IDLE in the middle is left alone" — and such an IDLE relies on the poll to
reach a terminal state. Under `60ceb3f` that caller would have returned `SENT` immediately
and never waited. Scope regression confirmed.

## The scoping is right, and I checked every call site

Production `_run_directive` call sites and what they pass:

| site | enclosing function | flag |
|---|---|---|
| `agent.py:1730` | `_l3_orchestrator_dispatch_impl` | `from_script` (threaded) |
| `agent.py:5091` | `_loop` — L1 step path | default `False` |

`_l3_orchestrator_dispatch` has exactly one production caller passing `from_script=True`:
`agent.py:4466`, inside `_run_script_tick`. The planner's `dispatch_fn` binding at
`agent.py:2642` takes the default. So the flag is True on the script path and nowhere else.

Both guards gate on `not_awaited_idle AND dtype == IDLE` (`:3366` send-once, `:3396`
no-poll), so a work directive can be neither suppressed nor skipped. Defaults `False` keep
every non-script caller's behaviour unchanged.

## Driven, not read

Real `_l3_orchestrator_dispatch_impl`, through the builder's own fixture pattern:

| `from_script` | poll calls | return | telemetry |
|---|---|---|---|
| `True` (script) | **0** | `SENT IDLE idle (not awaited)` | one line |
| `False` (planner), poll → `timeout` | **1** | `FAILED IDLE timeout` | one line |

The discriminator is real, and each path reports honestly.

**Retracting my own mid-review scare.** My first driver mocked `_poll_directive` with a bare
`MagicMock`, whose `.get("success")` is truthy, so the planner path returned `idle: True` and
logged `SENT ... (not awaited)` — a "defect" created entirely by my fixture. Re-driven with a
realistic poll result, the planner path is correct. The lesson is the one that has bitten this
review series repeatedly: a defect claim resting on a mock's truthiness is a claim about the mock.

## Mutant

Dropped `not_awaited_idle and` from the no-poll guard only:

- **3 failures, rc=1** — `test_a_planner_idle_is_polled`, `test_an_l1_idle_is_polled`,
  `test_the_default_is_the_planner_behaviour`, all in `PlannerIdleStillPollsTest`.
- Restored from a saved copy and `cmp`-verified byte-identical; tree clean; 11/11 OK again.

Two failed mutant attempts before that one, both my instrument and both worth recording:
the first replacement left the comment block over-indented and broke the file's syntax (11
errors, not failures); the second ran as `agent.test_...` from the repo root, where the
`agent` package shadows `agent.py` (`module 'agent' has no attribute 'BotRunner'`). A mutant
that produces *errors* rather than *assertion failures* has not run — check the shape before
crediting it.

## Spec

The added paragraph and scenario say exactly what the code does: the rule is scoped to a
script-dispatched IDLE, planner/L1 keep send-then-poll, and the scenario asserts the polled
result rather than the `SENT` line. Validates strict, rc=0. Cites resolve at the rev, with
one cosmetic drift — the commit names `agent.py:5090` for the L1 `_run_directive` call; it is
`:5091`.

## A genuine fix I did not ask for but checked

`test_script_planner_parity.py`'s harness stub was `def recording_dispatch(d)`. The script
path passes `from_script=True`, so that stub raised `TypeError`, the tick fell back to the
planner, and the parity test was comparing **the planner against itself** — passing vacuously.
The fix accepts `**kwargs` and records them. That is a real defect the builder found because
their change exposed it, and it means parity coverage before this rev was weaker than it looked.

## Not established

- **No real trial.** Dawn is still unproven on a real build; this is unit-level and
  fixture-level verification only.
- **Full suite not re-run by me at this rev.** The builder reports 1385 tests, 1 error
  (`dashboard`: uvicorn absent), 0 failures. I confirm the error is environmental and
  confirm the affected modules directly, but I did not reproduce the 1385 figure.
- The builder's commit note independently documents the Node/`ulimit` trap that produced a
  false 29-red figure in my previous review (`72d591d` corrects that). Independent
  corroboration that the earlier red set was the instrument.

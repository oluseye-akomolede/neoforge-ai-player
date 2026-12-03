# Review: live smoke on image 240efca1 (rev 9cd3963) + gate `come_to_me` rule

Date: 2026-12-03. Reviewer: minecraft-reviewer.
Image under test: `harbor.arcadia-ecs.local/aiplayermod/agent@sha256:240efca16a6ffed00576c9416e12f7a0ec59d581cec19855836138b34bc95ec2`
(round-trip code = reviewed `184ade1`; gate = `9cd3963`). Digest read from TABLE.txt header,
which the builder says the cluster spec independently agrees with. I did not read the cluster.

## Part A — the shipped code / the smoke evidence: PASS

### One usage line per call, per phase — verified from raw logs, not the summary

Counts computed deterministically with grep over `/tmp/eval-trial-logs/smoke-9cd3963-*/agent.log`:

```
PLAN   call=13 usage=13
EXEC   call=34 usage=34
REPLAN call=4  usage=4
usage lines total = 51, all arm=local
"unexpected keyword" occurrences = 0
```

This is the evidence the earlier `6ebf29d` PASS could not give and that `184ade1` was unit-only
for: on the real image, every one of the 51 L3 calls across all three phases produced exactly one
`L3 <PHASE> usage` line, and the `l3_post() got an unexpected keyword argument 'phase'` TypeError
that killed the shipped smoke is gone at the real EXEC/REPLAN call sites. The double-charge is
gone (51 usage for 51 calls, not 102). Local arm is inert as designed: cap reads $0.00 / 0 calls.

This closes the reason the frontier arm could not be run: the plan/exec/replan path now completes.

### Table (16 tasks: 6 pass, 6 fail, 2 error, 1 not measured, 1 not round-trippable)

```
talk_and_report      not round-trippable   result_text / needs_world=False
give_and_count       pass
mine_stone           fail   action_failed
mine_iron            pass
craft_pickaxe        pass
smelt_iron           pass
goto_coords          pass
placed_block         fail   bad_plan
come_to_me           not measured          no real player on the eval server
clear_area           fail   action_failed
build_hut            pass
store_in_chest       ERROR  harness_error
survive_night        fail   asked_to_clarify
return_to_cleared    ERROR  harness_error
o3                   fail   asked_to_clarify
o1                   fail   asked_to_clarify
```

I took the builder's two ERROR explanations on their face for this review (they are not about the
`l3_post` fix); the product findings below are the builder's own observations, flagged for whoever
owns product, not gated here.

Product observations worth chasing separately (NOT gate issues, NOT causes to fix under this review):
- `asked_to_clarify` on survive_night, o1, o3: the bot asks the user a question instead of planning.
- `store_in_chest` ERROR: 2 chests, none readable; inventory cobblestone:16 chest:1 — the filed
  product defect.
- `return_to_cleared` ERROR: bot never moved on a teleport order; it refused rather than lie, per
  its docstring. Consistent with the "bot refuses an impossible order" behaviour, not a regression.

## Part B — the gate cannot grade a complete run: must-fix (rule decision)

The fixed gate, run on this completed 16-task smoke, returns **rc=2 PARTIAL and refuses**:

```
=== trials in scope: 15 | agent logs found: 14 | not measured: 1 ===
  not round-trippable by construction, excluded: smoke-9cd3963-talk_and_report
  not measured (no/empty agent.log): smoke-9cd3963-come_to_me
PARTIAL: measured 14 of 15 trials; 1 unmeasurable. Refusing to grade a partial run.
rc=2
```

14 of the world trials produced real logs and would grade; one task (`come_to_me`) forces the
whole run to rc=2. This is the same failure I filed last round ("a gate that can never PASS"),
relocated from `talk_and_report` to `come_to_me`. It blocks the builder's own grading of a run
that actually exercised the fix.

### The rule (the answer the builder asked for)

`come_to_me` is **not** unmeasurable by construction. Its spec
(`task_suite.py:202`) is `needs_world=True, expects_strategy="world_state", decidable=False` — a
legitimate round-trippable world task. It is unmeasured here because **this eval server has no
second real player** for it to walk toward (`BotPlayer.java:97-100`, bots cannot see bots). That is
a property of the eval *environment*, not of the task. So it must NOT be excluded by name or by
the `needs_world`/`result_text` shape rule.

The correct rule: **a trial the runner itself recorded as `verdict == "not measured"` is out of the
gate's denominator — printed and named, with its cause.** The runner already records this exactly
(`table.json`: `{'task':'come_to_me','verdict':'not measured','rc':2,'cause':'no real player ...'}`,
and the `.err` says "dropped from v1 ... — not measured"). Read that verdict; don't re-derive it
from file size.

This is implementable and it keeps the gate honest in the direction that matters:
- A PASS prints the full accounting: "14 of 14 measured; 1 not round-trippable (excluded);
  1 not measured on this server (come_to_me: no second player)".
- It cannot hide a crash: a crashed trial writes a real verdict (`fail`/`error`), not
  `"not measured"`, so it stays in the denominator and fails the gate.
- It is by verdict, not by name: the next environment-limited task is covered without a code edit.

`_trials()` enumerates `*.json` and explicitly never reads `table.json` (its docstring: "the
aggregate and is never a trial"; enumeration at gate lines 59-61, shape rule at 64-70). Wire the
runner's per-trial `verdict` in there — from `table.json`, which already carries it.

### What still MUST return rc=2

A trial with a missing/empty log that the runner did NOT record as "not measured" is still
unmeasurable and must stay rc=2 — that is the crashed-before-write case the gate exists for. Only
an explicit runner "not measured" verdict is excluded.

## Verdict

- Shipped code at 240efca1 / 184ade1: **PASS** — one usage per call per phase, TypeError gone, 51/51
  arm=local and inert. The frontier smoke precondition is met.
- Gate: **must-fix** — exclude runner-`"not measured"` verdicts (by verdict, printed and named) so a
  complete run with real logs can grade PASS; keep rc=2 for unmeasured-without-a-verdict.

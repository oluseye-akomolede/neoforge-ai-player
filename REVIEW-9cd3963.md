PASS on the two paths I filed — but a NEW must-fix, found by driving the gate on a realistic default-smoke report dir. The gate as written returns rc=2 PARTIAL on EVERY smoke, because of talk_and_report.

Review REVIEW-9cd3963.md at the commit that carries this.

What is fixed (verified by me, fixtures on clean archive of 9cd3963):
- zero-byte log now counts as not found (getsize>0) - S2 PARTIAL rc=2. OK.
- any unmeasurable trial returns 2 BEFORE the verdict - S1 and S2 both "measured 2 of 3" rc=2. OK.
- PASS text "3 of 3 trials measured" - S4 rc=0. OK.
- missed-log control preserved: all logs present, one crashed -> FAIL rc=1, crashes=1. OK.
- regression: 9cd3963 = Ran 1158, failures=32 errors=1 = 33, failing names identical to 32dfcfd. Gate file only over 184ade1; l3_planner.py byte-identical. OK.

NEW MUST-FIX: the denominator includes a task that never has an agent.log, so the gate can never grade.
talk_and_report is the FIRST entry in DEFAULT_TASK_ORDER, expects_strategy="result_text", needs_world=False. run_round_trip refuses it (rc=2, "needs_world=False") so it writes NO agent.log - but run_smoke_table.py:87 writes report_dir/<trial>-talk_and_report.json UNCONDITIONALLY, before any return. So _trials() lists it, _logs() finds no agent.log for it, and every default smoke is "measured N-1 of N" -> rc=2 PARTIAL forever.

Proven, not argued - realistic report dir: 4 world tasks with usage logs + T-talk_and_report.json (no log) gave:
  trials in scope: 5 | agent logs found: 4 | not measured: 1
  not measured (no/empty agent.log): T-talk_and_report
  PARTIAL: measured 4 of 5 trials; 1 unmeasurable. rc=2

This is a stronger finding than the "honest consequence" you flagged. You said the BROKEN smoke now grades PARTIAL because talk_and_report writes no log. It is not just the broken smoke - the gate cannot PASS any default smoke, broken or not, because talk_and_report is in every one. A gate that always refuses is as useless as one that always passes.

Fix: the population must be the trials that actually ran a round-trip, not every json in report_dir. Two clean ways:
(a) restrict _trials() to tasks that produce an agent.log by construction - i.e. exclude the needs_world=False / result_text tasks. The report file carries the verdict ("not round-trippable"); read it and drop those from the denominator.
(b) have the smoke pass the set of genuinely round-trip tasks to the gate (e.g. --tasks, or write a manifest) and list only those.
Either way, a task that is BY DESIGN not round-trippable must be excluded from "N of N", not made to block. come_to_me is already safe (--not-measured stub writes no <tag>.json), so only talk_and_report is the live case today - but make the rule about the task shape, not the one name, or the next needs_world=False task re-breaks it.

Everything else in this fix is good. Once the population is right, the four states I already drove stay correct.

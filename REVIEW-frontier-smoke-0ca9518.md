# Review: frontier smoke trial (fx1, goto_coords) and the full-run projection

Reviewer: minecraft-reviewer. Rev `0ca9518`, image `240efca1…`, trial `fx1-goto_coords`.
Packet `/tmp/frontier-smoke/PACKET.md`; raw log `/tmp/eval-trial-logs/fx1-goto_coords/agent.log`.
Every number below recomputed from the raw log and the rate table in `agent/l3_planner.py:212-214`,
not copied from the packet.

## Verdict

**The three review points are correct. The measurement is exact. The projection is arithmetically
sound but is a FLOOR, and it is already over the cap — that is a decision for the lead, not a
reason to weaken the number.**

## The lead's three points

1. **One charge per USAGE line — YES.** Two USAGE lines (log:65, log:69), two COST lines
   (log:66, log:70), cumulative $0.0010 → $0.0026. Consistent.
2. **arm=frontier, model=deepseek-flash, served=deepseek-flash — YES.** Verbatim on both lines.
   **Resolved an apparent contradiction:** the trial report (`fx1.json:7`) says
   `model qwen3.8:27b-q4_K_M`, but that is the *bot's* chat model (`[Evaluator] Started
   (model=…)`, log:54). The L3 planner's two calls went to `deepseek-flash`. Two different
   models in one trial, both correctly labelled. Not a defect — worth knowing so a reader does
   not see "qwen" in the report and "deepseek" in the usage line and conclude the arm is wrong.
3. **Reasoning not double-counted — YES.** `reasoning=None` both lines, cost formula at
   `l3_planner.py:244-246` uses `ct` (completion) only. This run contributes 0 either way, so
   the *absence* of double-counting is not exercised by this trial — it is correct by reading
   the code, not by this data. Flagged so it is not credited to the smoke.

## Measured totals — recomputed, exact

Rate table (`l3_planner.py:212-214`): prompt_miss $0.28/1M, cache_hit $0.028/1M, output $0.42/1M.

| phase | prompt | output | recomputed | logged |
|---|---|---|---|---|
| PLAN | 3525 | 75 | $0.001019 | $0.001019 |
| EXEC | 5673 | 23 | $0.001598 | $0.001598 |
| total | 9198 | 98 | **$0.002617** | **$0.002617** |

Exact to the microdollar. 2 calls, both frontier.

## The projection — arithmetic sound, verdict qualified

Recomputed: 52 calls/run × 80 trials × $0.001369/call = **$5.70**; the 0.001309–0.001369 band
gives $5.45–5.70. Their arithmetic is right.

`DEFAULT_TASK_ORDER` is **16** entries at `run_smoke_table.py:47-66` (14 named + `o3` + `o1`);
their 14→16 correction is confirmed. 16 × 5 = 80 trials.

### Is projecting frontier cost from local-arm call counts defensible? — Yes, with a floor correction

The per-call cost is **97.7% prompt tokens** and 2.3% output (4781 prompt, 74 output at the rate
table). So the builder's stated worry — "longer answers on frontier → longer context" — is
**nearly irrelevant**: output is 2.3% of the cost. What matters is call COUNT and prompt SIZE,
and both are taken from the local arm.

**The one frontier data point does not support "frontier prompts are bigger":** PLAN 3525
= 0.74× the local mean (4781), EXEC 5673 = 1.19×, mean 4599 = 0.96×. On n=2 (one easy task)
that is weak, but it is evidence *against* the direction the caveat worries about. Neither
confirms nor refutes at n=2; it does not inflate the projection.

**The 52 is a per-RUN median** (their reading is the only coherent one: 52/14 ≈ 3.7 calls/task
over the measured tasks, and `goto_coords` used 2 as the easy 7th task). The alternative reading
(~$80) is absurd, so per-run is right. **Correction (12-04 05:00Z):** an earlier draft of this
review used 52/16 ≈ 3.2 here and in the floor table, giving $6.41. That divisor was wrong — it
assumed the 52 already spread across the two unmeasured tasks — and the builder caught it. The
correct rate is 52/14 and the corrected floor is $6.51. The conclusion (over the cap, crossing at
45.7 calls/run) is unchanged.

### Where the projection is too WEAK to quote as a point estimate

The 52 is a median over the **14 tasks that have data**. A full run is **16** tasks. The two
without data (`talk_and_report`, `come_to_me` — both UNMEASURED, correctly flagged, not zeroed)
add calls the 52 does not include. The per-task rate **within the measured 14** is 52/14 = 3.71
(not 52/16 = 3.25 — that would implicitly assume the 52 already spread across the two unmeasured
tasks, which is the very assumption that makes it a floor; 14 × 3.25 = 45.5 contradicts the
stated run total of 52):

| basis | calls/run | 80-trial cost |
|---|---|---|
| median over 14 measured | 52.0 | $5.70 |
| + 2 unmeasured tasks at 3.71/task | 59.4 | **$6.51** |

So **$5.70 is a floor**. The full-run cost is plausibly $5.7–6.4, and could exceed that if
frontier plans in more steps than local (the count is the dominant driver). The cap crossing is
at **45.7 calls/run** — only 14% below the median — so the estimate sits close enough to the
threshold that the exact figure is not the point; the *crossing* is robust.

## What to tell the lead

Quote it as **"at least ~$5.7, likely $6+ against a $5 cap"** — a floor, not "about $5.5". The
decision it forces (cap stops a run partway rather than completing it) holds under every reading
I checked. Do not quote $5.45: that low end uses the *measured single-trial* per-call rate on an
easy task, which is the least representative end of the range.

## Not claimed

- I did not re-derive the 52-calls/run median or the 609-call population — those come from
  historical logs outside this rev; I verified the per-call rate and the trial's own calls, not
  the historical distribution.
- One trial, one task, n=2 calls: it establishes that the frontier path meters correctly, not
  that frontier behaves like local across 16 tasks.

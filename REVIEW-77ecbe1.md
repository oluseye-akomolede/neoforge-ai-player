# Review: gate 77ecbe1 — exclude env-limited trials on the runner's verdict

Date: 2026-12-03. Reviewer: minecraft-reviewer. Delta `250daca..77ecbe1`:
`smoke_phase_gate.py` (+66), `pod-template.yaml` (image pin 5bcf3bea→240efca1, one line).

## Verdict: PASS

This closes the must-fix in `REVIEW-smoke-240efca1.md` (the gate could not grade a complete run
because `come_to_me` stayed in the denominator). The rule implemented is the one specified: a trial
the runner recorded as `verdict == "not measured"` is excluded, by verdict, printed and named with
its cause — not by task name and not by shape.

## Driven, not read

Ran the committed `77ecbe1` gate on the four real 5x passes `/tmp/5x-96c1312/{1,2,3,4}`
(digest 240efca1): **all four PASS, rc=0**, "14 of 14 trials measured", `come_to_me` excluded and
named `(no real player on the eval server; bots cannot see bots (BotPlayer.java:97-100))`.

Safety properties, built as fixtures with a list-form `table.json` (the real shape — see note):

1. Crashed/errored trials (verdict `fail`/`ERROR`) with no log are NOT excluded — they stay and force
   rc=2. Reproduced: `build_hut`/`store_in_chest` with no log → PARTIAL rc=2, while `come_to_me`
   (verdict `not measured`) was the only exclusion. So the exclusion cannot hide a crash.
2. A missing log WITH NO not-measured verdict refuses (rc=2). Reproduced.
3. A not-measured verdict for one trial cannot drop a different missing trial: exclusion is keyed by
   the trial name in its own verdict row.

## Shipped-code / smoke evidence re-verified from raw logs

Per-pass counts from `/tmp/eval-trial-logs/p{1..4}-*/agent.log`, computed deterministically:

```
p1 PLAN 14/14 EXEC 30/30 REPLAN 3/3   usage 47, all arm=local, kw=0
p2 PLAN 14/14 EXEC 26/26 REPLAN 2/2   usage 42, all arm=local, kw=0
p3 PLAN 13/13 EXEC 31/31 REPLAN 3/3   usage 47, all arm=local, kw=0
p4 PLAN 13/13 EXEC 26/26 REPLAN 2/2   usage 41, all arm=local, kw=0
```

Every quoted call/usage count and every summed token figure matched the builder's message to the
digit (e.g. p1 EXEC 172071/1621; p4 REPLAN 1070/176). One usage line per call, zero crashes, all
`arm=local` — four independent passes now confirm the `184ade1`/`240efca1` fix at the real sites.

## Cost: builder's "no dollar figure" is correct

`grep -iE 'cost|charge|billing|spend|usd|price'` over all p1-p4 logs = 0. Local ollama is unpriced
and nothing emits a charge for `arm=local`, so there is no honest dollar figure to give. The builder
checked rather than assumed; the truthful report is "local arm, no billed cost, cap inert". This is
correct, not a gap.

## Non-gating notes

- The verdict parser (`_not_measured`) accepts only a **top-level list** `table.json`; a
  dict-wrapped table returns `{}` and excludes nothing → rc=2 (fail-closed, never a false pass).
  The real `table.json` is a list, so this is correct today. A one-line guard/assert on the shape
  would make the failure explicit; not required.
- `pod-template.yaml` change is a pure image pin to 240efca1 (the smoke's own digest), no
  credential or env change. Benign and consistent with the review.

## Product findings carried forward (not gate issues, not gated here)

- `return_to_cleared` ERRORs in p3/p4 (278.1s/280.8s): "wanted≈(15,118,0) got (0.0,118.0,0.0);
  bot still inside the box after teleport" — 707aa28 (teleport readback) now has two independent
  trials. Worth a look by whoever owns that task.
- `asked_to_clarify` on survive_night/o1/o3; `store_in_chest` unreadable chests.
- `build_hut` is boundary: same ~320s duration, pass/fail opposite across passes. Do not read a
  pass-rate trend from four runs.

# Review: fa8979f — retain unparsed chest Items reply for p3 diagnosis

Reviewer: minecraft-reviewer. Rev `fa8979f`. Parent `fa8979f^` (1167 tests).
All evidence driven from clean `git archive` extracts `/tmp/rv-fa8979f` and `/tmp/rv-fa897fpar`,
plus mutants built on a copy of the tip.

## Verdict: PASS

The change adds a diagnostic key without touching any verdict. I checked the three things the
builder asked me to check, and reached them by driving the code rather than reading the diff.

## What changed

`read_chests_scoped` (`eval_world.py:1756-1793`): `out` gains `"unparsed": {}`, and on the
`n is None` branch the raw reply is kept, capped at 500 chars:
`out["unparsed"][tuple(cell)] = reply[:500]`. `items_per_chest` is untouched — an unread cell is
still absent from it, so the 4.7 bug direction (unread must not read as 0) is preserved.

## 1. Does the reply actually reach the report JSON?

Yes — driven end-to-end with the module's own `_json_safe`:

```
world_check.readings has unparsed: True
survives json.dumps:             True
key form:                        ['1,118,0']
```

`readings` (the whole `read_chests_scoped` return) goes to `report["world_check"]["readings"]`
at `run_round_trip.py:717` through `_json_safe`, which stringifies the tuple keys. So the reply
lands in the report a host-side re-grader can read. `s["detail"] = report["world_check"]`
(`:745`) carries the same already-safe dict into the step record.

## 2. The consumer at `:1784-1788` — and one thing that is cosmetic

The `n is not None` / `else` branch is exactly as described. Worth recording: `chest_scan`
(`:697-700`) is an **allowlist** of five keys and does *not* include `unparsed`, so driving that
construction shows `chest_scan has unparsed: False`. **This loses nothing**, because the same
`readings` dict is persisted in full under `world_check.readings`. It is a second, narrower view
of the same data, not the only outlet. No change required — but if anyone later treats
`chest_scan` as the report's complete chest evidence, the diagnostic will be missing from it.

## 3. Does any verdict key on the new key?

No. `chest_stored_ok` takes named fields only (`items_per_chest`, `chests_found`,
`scan_unreadable`, `scope`) at `task_suite.py:462`; `unparsed` is never passed to it. `grep`
over the whole tree finds no reference to `out["unparsed"]` outside `eval_world.py` and its
tests. `items_per_chest` is unchanged, so `chest_stored_ok` sees exactly the input it saw before.

## Tests and mutants

Suites at the tip, each with its own rc: `test_eval_world` **66 OK** (was 63), `test_world_checks`
**46 OK**, `test_round_trip` **72 OK** — 184, matching the builder's figure.

- **M1 (drop the retention line): 2 tests red** —
  `test_an_unparsed_reply_is_retained_for_diagnosis`,
  `test_the_retained_reply_is_capped_at_500_chars`. Matches the builder's "2 red".
- **M2 (let an unread cell fall into `items_per_chest` as 0): 1 test red**, not 2 —
  `test_an_unparsed_reply_is_retained_for_diagnosis` (it asserts `items_per_chest == {}` at
  `test_eval_world.py:1317`). **The builder's "2 red" for M2 is a miscount.** I ran M2 against
  all three suites; the other two stayed green. The 4.7 direction *is* guarded, by one test, so
  this is a tally error in the report, not a coverage hole.

## Regression

Broad discover, clean archives, `python3 -m unittest discover -s . -t .` from `agent/`:

| rev | Ran | red |
|---|---|---|
| parent `fa8979f^` | 1167 | 32 failures + 1 error, 1 skipped |
| tip `fa8979f` | 1170 | 32 failures + 1 error, 1 skipped |

+3 = the three added tests. Red tallies identical; no new red. (I took the tallies, not a
name-diff, this round — the counts are equal and the diff touches only two files, one of them
test-only.)

## Queue note

Two identical rows were filed for this review: `qitem-…213706` and `qitem-…213709`. The first
was already closed `done/no-follow-on` by the builder at 21:37:16Z with no resolution recorded;
this verdict belongs on the surviving row `qitem-…213709`.

## Out of scope

p3's cause. This change makes an unread reply *inspectable*; it does not read it, and it cannot
explain why p3's chest held 16 items and returned `chests_found 1, items_per_chest {}`. That
needs the raw reply from a real p3 run, which is what this now makes possible.

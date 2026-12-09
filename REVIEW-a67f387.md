# Code review REV 2 — a67f387

Scope: `survive_night` (2 tasks) + `o1` (1 task), agent image only, gate
`2f518756` unchanged. Prior rev under review was `6cd42a9` (review `9802e9f`,
CHANGES NEEDED on one blocker); carry-over `22c9db2` / `6cd42a9` / `ecf8422`
unchanged. Branch `minecraft-wt-deepseek`, rev
`a67f387abfeaad7ab9e61ef9bb246d88e6440e50`.

## Verdict: PASS

The blocker is fixed at the source, and the fix's own failure branch — the part
that would otherwise quietly reintroduce the same lie — works when driven.

## BLOCKER (6cd42a9): CLOSED — verified by driving it, not by reading it

At `6cd42a9` the pod-deadline raise was inert: the pod is submitted once in
`create_eval_world`, `activeDeadlineSeconds` is baked there, and the old block
mutated `world.task_timeout_s` afterwards — moving the `pod_deadline_s`
*property* while the running pod kept its creation value.

At `a67f387` the mutation is gone and the deadline is sized before the pod
exists:

- `eval_world.py:195` `TICKS_PER_SECOND_FLOOR = 4.0`; `:212`
  `survive_night_task_timeout_s(tps) = 2 * survive_night_wait_s(tps)`.
- `run_round_trip.py:413-415` passes
  `max(plan_timeout, close_timeout, survive_night_task_timeout_s())` into
  `create_eval_world`.
- `eval_world.py:447-449` captures the value actually written into the spec onto
  `pod_deadline_baked_s`, and `run_round_trip.py:425` reports *that*, not a
  property.

Driven on the rev's own objects (not the tests' fakes):

```
floor 4.0   night span 12000 ticks
wait@floor 3180 s   task_timeout 6360 s
pod activeDeadlineSeconds 13320   baked 13320
```

So the baked deadline is `600 + 2*6360 = 13320 s`, and it covers the night with
wide headroom — the real crossover is **1.94 tps**, not 4. The `setup_failed`
message consequently fires well past the point it names, which is conservative
in the safe direction and is NOT raised as a finding (see note 2).

## The fix's own failure branch — mutant-driven

The guard at `run_round_trip.py:816` (`pod_deadline_baked_s < needed_deadline →
setup_failed`) had no test exercising it in either suite: no test names
`setup_failed` on this path, and `test_round_trip.py`'s fake world already
satisfies it, so no test reaches the red arm. I drove the real
`_run_against_world` with the repo's own stub pattern and a measured rate of
1.0 tps:

- **Control, guard live, 1.00 tps:** `returned rc=1`, `cause='setup_failed'`,
  outcome `pod deadline 4000s cannot cover the night at 1.00 tps (24960s
  needed); server slower than the 4 tps floor`.
- **Mutant, guard disabled (`if False and ...`):** reaches past the guard and
  runs the trial — `cause=None`, `outcome=None`.
- **Control, guard live, 10.00 tps:** reaches past the guard (needed 3360 <
  4000), i.e. the guard does not over-fire on a healthy trial.

The branch is correct and reachable. Its lack of a committed test is a note, not
a blocker (it needs a one-line test off `_run` with a baked deadline below the
night; the branch is dead until a server runs below ~1.94 tps, which is why an
untested arm survived this long).

## Note 1 — WITHDRAWN at 90edb7b. The test is not vacuous; my claim was false.

> **Correction (10-58Z, before 90edb7b was offered).** At the time this review
> was written I reported this test as vacuous and its mutant as surviving. That
> was wrong, and the builder was right to refuse to change the test on it.
>
> The test constructs `_world(900)` and *then* sets `task_timeout_s = 2400`.
> `pod_deadline_s` is a property over `task_timeout_s`, so `__post_init__`
> stores `600 + 2*900 = 2400`, not `600 + 2*2400`. The assertion is `5400`.
> Only a submit-time recapture closes that gap. Deleting the capture line in
> `patch_pod` gives `AssertionError: 2400 != 5400` — the test bites.
>
> My error was an instrument error, not a code finding: I had a run whose real
> output was `Ran 184 tests … FAILED (failures=1)` and I read it as `184 OK`.
> The red was there in my own capture file. I reported a survivor I had not
> actually observed. The mutation also reddens
> `test_the_report_records_the_baked_deadline_not_a_property` (`None != 2400`),
> so the capture is doubly pinned.

What *is* separately true: dropping the `__post_init__` initializer reddens
exactly one test, and `patch_pod` is the only submitter, so the production path
is safe either way. But nothing needed fixing here.

## Note 2 — CONFIRMED as a real defect at 90edb7b, see below.

## Note 2 — the builder was right and I under-called it

`TICKS_PER_SECOND_FLOOR = 4.0` sizes a pod to `600 + 4*wait(tps)`. The
trial-time check demanded only `600 + 2*wait(tps)`, so it crossed over at
1.94 tps. I called that safe on the grounds that more headroom means no false
reaps. **True but incomplete:** the pod is sized `boot + 2*task_timeout` while
the check demanded `boot + task_timeout`, so a pod sized for the 4 tps floor
can survive to ~1.94 tps, and the check refused servers at 2–3.9 tps whose pods
could in fact cover them. That is a false **failure**, not a false reap. My
"safe direction" framing missed the asymmetry between how the pod is sized and
how the demand was computed. The builder's fix makes the demand mirror the pod
sizing function, so the refusal crossover is the named floor.

Verified at 90edb7b (`night_deadline_needed_s` = `boot + 2*task_timeout`):
a pod baked at 13320 s now refuses 2.0 tps and 3.9 tps, and accepts 4.0.
Mutant (demand halved back to `boot + wait`): **4 failures / 89**, rc=1. The
four new tests bite. Clean tree: 188 tests OK, rc=0.

## Spec delta — PASS

`openspec validate survive-night-reachable --strict`: **valid**.

The requirement rewrite is honest about the previous version's defect: it
states that the deadline cannot be raised after creation, gives the 10 tps /
2400-vs-3600 case, and replaces "per-task override" with "sized at creation from
a floor". Every line cite in the delta resolves at this rev:

| cite | resolved text |
|---|---|
| `eval_world.py:68` | `EVAL_BOOT_MARGIN_S = 600` |
| `eval_world.py:307` | `task_timeout_s: int = 1800` |
| `run_round_trip.py:317-318` | `--plan-timeout` / `--close-timeout` `default=900` |
| `run_round_trip.py:413-415` | the `max(..., EW.survive_night_task_timeout_s())` call |

Both new scenarios are grounded in code I drove: "sized at creation" (13320
baked before any measurement) and "a server slower than the floor fails loudly"
(rc=1, `setup_failed`, naming rate and needed seconds).

One wording gap, tied to note 1: the delta says the tests prove "the baked
deadline is captured at submit and does not follow a later field change". Both
halves are in fact proven — the withdrawl above explains why I was wrong —
so the sentence stands as written.

## What I did not re-litigate

Dusk start with a 200-tick tolerance, the zero-subtask guard, and the o1 bounded
reading were PASS at `6cd42a9` and no file carrying them changed in this rev
beyond the deadline work.

## Measurements (this rev, bounded)

At **90edb7b** (the rev offered against note 2), re-run on a synced copy:

| suite | result |
|---|---|
| `testing.test_eval_world` + `testing.test_round_trip` | **188 tests, OK, rc=0** |
| mutant: demand halved to `boot + wait` | **4 failures / 89, rc=1 — bites** |
| crossover (pod baked 13320 s) | refuses 2.0 / 3.9 tps, accepts 4.0 |

At **a67f387** (the rev this review originally passed):

| suite | result |
|---|---|
| `testing.test_eval_world` + `testing.test_round_trip` | 184 tests, OK, rc=0 |
| `openspec validate survive-night-reachable --strict` | valid |
| mutant: submit-time capture deleted | **2 failures / 184 — bites** (note 1 withdrawn) |
| mutant: `__post_init__` capture dropped | 1 failure / 184 — bites |
| probe: guard live, 1.0 tps | rc=1, `setup_failed` |
| probe: guard disabled, 1.0 tps | runs the trial, no `setup_failed` |
| probe: guard live, 10.0 tps | passes through, no false `setup_failed` |

`test_l3_script_path` is not in this rev's blast radius; its 2 failures were
reproduced at the bare base `79dc7d9` in the previous review and remain a
separate owner-visible item.

## Not done, and correctly so

3.2 (measure real tps on a live trial) and 3b.3 (live trial: no pre-dawn kill,
no report claiming a raise the pod did not get) are trial-time tasks and cannot
be closed from a unit run. `pod-template.yaml`'s digest pin is deliberately
uncommitted; the image is the lead's to build after PASS.

## For the lead

The blocker is closed at `a67f387`. The two notes are test-quality and wording,
neither changes runtime behaviour. The image can be built.

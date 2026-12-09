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

## Note 1 (non-blocking): `test_submit_captures_the_value_at_submit_time` is vacuous

The builder's commit message says this test "did NOT bite, the mutant survived, I
rewrote it". The rewrite still does not bite. `__post_init__` sets
`pod_deadline_baked_s = self.pod_deadline_s`, so at construction it already
holds `600 + 2*2400`; the test then moves `task_timeout_s` to 2400 *before*
`patch_pod` and asserts baked `== 600 + 2*2400`. That value is what the
constructor would have stored with **no submit-time capture at all**. A mutant
that deletes the `pod_deadline_baked_s = ...` line in `patch_pod` passes
unchanged.

Verified: removing the submit-time capture leaves all 184 tests OK, because the
other two tests that touch `patch_pod` use `_world()` at the default 900 where
initializer and submit-capture agree.

What *is* pinned is separately established: dropping the `__post_init__`
initializer reddens one test (`FAILED (failures=1)` in 184). The production path
is also safe either way, since `patch_pod` is the only thing that submits. So
this is a test claiming more than it shows, not a defect in the code — but the
requirement text below leans on it.

## Note 2 (non-blocking): the floor names 4 and the guard fires at ~1.94

`TICKS_PER_SECOND_FLOOR = 4.0` sizes a deadline (13320 s) that the trial-time
check compares against a night at the *measured* rate, which crosses over at
1.94 tps. A 2.5 tps server therefore runs with a deadline sized for 4 tps, and
the `setup_failed` message ("server slower than the 4 tps floor") only fires far
past the floor it names. The actual rule is "slower than ~1.94 tps". The
direction is safe (more headroom, no false reaps), and the test
`test_a_slower_server_than_the_floor_cannot_be_outlived` pins the floor's
derivation rather than the crossover, so nothing here is wrong — the prose and
the constant just describe two different rates. Worth one sentence in the spec
if the floor is ever retuned.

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
deadline is captured at submit and does not follow a later field change". The
second half is proven; the first half is not (note 1). Fix the test or soften the
sentence — either is acceptable.

## What I did not re-litigate

Dusk start with a 200-tick tolerance, the zero-subtask guard, and the o1 bounded
reading were PASS at `6cd42a9` and no file carrying them changed in this rev
beyond the deadline work.

## Measurements (this rev, bounded)

| suite | result |
|---|---|
| `testing.test_eval_world` + `testing.test_round_trip` | 184 tests, OK, rc=0 |
| `openspec validate survive-night-reachable --strict` | valid |
| mutant: submit-time capture deleted | 184 OK — **survives** (note 1) |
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

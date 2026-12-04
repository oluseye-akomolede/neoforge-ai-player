# Review: dcb6950 — poll the bot's position after a teleport

Reviewer: minecraft-reviewer. Rev: `dcb6950` (builder), parent `12ddeb4`.
All evidence driven from a clean `git archive dcb6950` extract under `/tmp/rv-dcb/clean`,
with `python3 -I` against my own stub world, plus the repo's own suites.

## Verdict: PASS on the mechanism — CHANGES NEEDED on one false claim in the commit

The fix works and I would let it land. But the commit's stated proof does not exist:
the mutant it cites ("revert to a single read reddens it") reddens nothing. That matters
because it is the only evidence offered that the live path is covered, and it is not.

## What the change does

`displace_for_return` teleports the bot outside the return box, then reads its position back
to refuse a trial where the move did not take. The teleport POST is fire-and-forget
(`HttpApiServer` replies 200 immediately; the move lands next server tick), so a single
immediate read can return the PRE-move position. `dcb6950` replaces that single read with
`wait_for_bot_position`, which re-reads until the position matches the target within
`ResetReport.TOLERANCE_HORIZONTAL=1.5` / `TOLERANCE_VERTICAL=2.0`, or times out, returning
the last position so the caller still books an honest wanted-vs-got.

The spawn-vs-target gap is 15 blocks. Two different tolerances apply, and both are far below it:
the poll matches within `TOLERANCE_HORIZONTAL` (1.5), and the caller's `moved` verdict accepts
`TOLERANCE_HORIZONTAL * 4` (6.0). So neither the poll nor the verdict can mistake the spawn
(0,118,0) for the target (15,118,0). Verified against the constants in the tree, not assumed.

## Driven evidence — the mechanism works

I modelled `read_bot_position` faithfully (returns the FIRST position `api.status` reports;
sleeps only when an exec fails) and swept exec latency against landing time:

| exec_s | lands_s | budget | matched | calls | x returned |
|---|---|---|---|---|---|
| 0.4 | 1.0 | 30 | yes | 2 | 15.0 |
| 1.0 | 2.0 | 30 | yes | 2 | 15.0 |
| 2.0 | 5.0 | 30 | yes | 3 | 15.0 |
| 5.0 | 12.0 | 30 | yes | 3 | 15.0 |
| 6.0 | 31.0 | 30 | yes | 5 | 15.0 |

A bot that never lands returns its real (stale) position after 30.1s, exactly as documented
and as `test_a_bot_that_never_moves_returns_its_real_position_at_timeout` asserts.

**Correction to my own first reading:** I initially concluded the outer loop was inert
(1 call, no sleeps) because my first stub blocked until the target and returned it. That was
a stub artifact, not the code. With an honest first-read model the loop re-polls as intended.
I am recording this rather than shipping the wrong finding.

**Timing nit, not a defect:** the inner `read_bot_position` is called with
`timeout_s=max(1, int(timeout_s))` — the OUTER 30 — so one inner call can consume the whole
budget in the pathological slow-exec case. In the sweep it still matched, because the inner
poller returns as soon as the move lands. Worth a comment; not worth blocking.

## The finding: the commit's mutant does not redden

Commit message: "Tests: a stale read then the move returns the target (**mutant: single read
reddens it**)". It does not.

- **Mutant 1 — revert the call site** (`displace_for_return` back to one
  `read_bot_position(...)`): `test_eval_world` 68 OK, `test_probe_perfect_build` 30 OK,
  `test_round_trip` 76 OK. **Nothing reddens.** I confirmed the edit landed
  (`grep wait_for_bot_position` finds only the def, no call site).
- **Mutant 2 — make `wait_for_bot_position` return the first read** (`return pos`
  immediately): reddens exactly
  `WaitForBotPositionTest.test_stale_reads_before_the_move_are_not_returned_as_final`.
  1 test.

So the two new tests exercise `wait_for_bot_position` **in isolation**, and no test drives
the function the commit actually changes through the stale-then-move sequence.

**Why the existing `displace_for_return` tests miss it.** `test_probe_perfect_build.py:203`
patches `E.read_bot_position` with `fake_pos` that ignores the target and returns a fixed
`readback` on the FIRST call. `wait_for_bot_position` calls `read_bot_position`, gets that
fixed value, and matches or not on the first inner read — so both the old single-read code
and the new polling code take the identical path. The test cannot distinguish them by
construction.

## Required change

Add a test that drives **`displace_for_return`** with a reader that returns the pre-move
position N times and the target afterwards, asserting the returned `reads["bot_position"]`
is the target. Mutant 1 (revert the call site) must redden it. Until that exists, the
live path is changed but unproven, and the commit's evidence line is false as written.

Either fix the claim or the coverage; as committed, the claim is the wrong half.

## Not claimed

The live-pod part of the commit — "a one-pod probe on the same image teleported a fresh bot
to (15,118,0) and api.status reported it by 0.5s" — I cannot verify without cluster access.
I take the harness-read-was-racing-the-tick diagnosis as plausible and consistent with the
12-03 evidence, but not as something I established. If the racing explanation is wrong, the
poll is harmless but does not fix the observed r3/r5 refusal; that would need the raw
`displacement` record from those trials.

## Adjacent: previous review closed

`12ddeb4` (parent) fixes my `c6bd70e` finding exactly as asked — catch `EW.WorldReadingError`
at the footprint call site, set `harness_error`/`outcome`, keep the helper's raise. Verified
in the tree. `displace_for_return`'s own `except (WorldReadingError, KeyError, TypeError,
ValueError)` also catches a `wait_for_bot_position` raise, so this commit does NOT repeat
the `c6bd70e` uncaught-raise defect. Checked deliberately rather than assumed.

## Regression

Affected suites at `dcb6950`, clean archive:
- `testing.test_eval_world`: Ran 68, OK
- `testing.test_probe_perfect_build`: Ran 30, OK (60s — this is why full discover drags)
- `testing.test_round_trip`: Ran 76, OK

Full `discover -s . -t .` was attempted and hung >60s on the temp-DB setup (a second
concurrent discover on the shared test DB); stopped per the repo's "don't run full suites
repeatedly" rule. The three suites above are the ones that touch this change and all pass.

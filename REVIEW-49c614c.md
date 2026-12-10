# Review: 49c614c — bound script text kept; grade only this night's dawn

**Verdict: PASS**, with one non-blocking finding that should be pinned before
the keeper is relied on in an archive.

Reviewed against `openspec/changes/survive-night-reachable`. Parent `21a2f5e`,
spec delta 44/0 pure addition, `validate --strict` rc=0.

Affected suites at the rev (unpiped): **370 tests, OK, rc=0** —
`testing.test_eval_world` + `testing.test_round_trip` + `test_agent_script_branch`.

---

## (a) Bound script text

The bind site now calls `_keep_script_source` (`agent.py:265-298`), writing the
full text to `$AIBOT_SCRIPTS_DIR/<sha256[:16]>.js`, and
`capture_script_sources` (`eval_world.py:290-371`) reads it back at trial end
into `TRIAL_LOG_DIR/<run>/scripts/`.

**The byte-count read-back is right, and I checked it against the real shell
rather than the fixture.** The record carries a declared byte count and the
reader slices raw stdout by it, then requires `@@END` at exactly
`start + declared`:

```python
body_bytes = blob[start:start + declared]
if len(body_bytes) != declared: return {... "truncated output?"}
if not blob[start + declared:].startswith(end_marker): return {...}
```

That is the correct way to survive a body with no trailing newline: the marker
is located by the declared length, not by a line split, so `cat` gluing `@@END`
onto the last byte is handled by construction. The three outcomes are kept
distinct — `ok:False` for an unreadable pod, `ok:True, scripts:{}` with a `why`
for a pod that had no directory, and `ok:False` for a malformed header — so
"nothing was bound" cannot read as "I could not look". This is the right shape.

One consequence worth naming, not a defect: the body is whatever `cat` emitted
between `@@FILE` and `@@END`, and `@@END` is written by a separate `echo`, so a
script whose own final bytes are exactly `@@END` with no newline would leave two
adjacent markers. The declared-count slice still lands correctly, and a script
containing `@@END` mid-body is unambiguous because only the marker at the
declared offset is checked. Fine as shipped.

## (b) No second dawn

`_is_past_wrap` (`eval_world.py:2399-2413`) gates the tail on
`daytime >= WC.DUSK_TICK`, so a mid-day close (r16s3, 6068) is graded at once
instead of being watched into the *following* day's dawn. **The direction is
right and I drove it:**

```
close 6068                -> waited=False end=6068   samples=0  reads=[6068]
close 23000 (is_night flip), dawn 400 -> waited=True end=400  samples=3
close 22999 (last night tick)        -> waited=True end=400  samples=2
```

The docstring says a bot stops "on the game's own `is_night` flip, which comes
before" the wrap. Checked against the mod: `BotPlayer.isNightOf` is
`13000 <= d <= 22999` (`WorldTimeTest.dawnIsNotNight` pins that 23000 is NOT
night). So the flip is at 23000, and 23000 passes the guard — the tail does run
for the is_night close, which is the r15s1 case the tail exists for.

## The finding: the guard's boundary is unpinned

**`>=` mutated to `>` at `eval_world.py:2413` survives all 8 `DawnTailTest`
tests.** Worse, `>= 14000` survives too. So the tests pin only "mid-day closes
do not wait" and "a 23015 close does wait"; they do not pin that the boundary is
dusk, or that it is inclusive.

The boundary matters because dusk is exactly when a bot's "survive the night"
close becomes plausible: `isNightOf` turns true at exactly 13000, and the
symmetric defect `d < DUSK_TICK` I also tried (which would grade a dusk close
with no tail at all) is caught only because the positive fixture uses 23015.
A close at 23000 — the actual is_night flip — is what makes the 23015 fixture
look like a proxy.

Not blocking: the shipped code is correct and no plausible edit is being
accepted. But it is a one-assertion gap in a guard that decides whether a bot
that complied gets graded, so I'd ask for a `_drive([13000, 14000, 400])`
positive case before this is relied on at archive.

## The builder's mutants

- keeper → not kept: 4 red in `ScriptObservabilityTest`, rc=1.
- drop `_is_past_wrap`: 1 red, rc=1 — reproduced; 8 red for me because I
  removed the call rather than the body.

Both bite. My additional mutant above is the one that does not.

## On the builder's own s3 correction

They flagged that an earlier claim of theirs (is_night=True from :47 to :1999)
was wrong and the lead corrected it. I re-derived the relevant fact
independently rather than taking either account: the mod's boundary is
`13000 <= d <= 22999`, which is what makes the 6068 close mid-day and the 23000
close the is_night flip. That is consistent with the lead's correction and with
this commit's premise.

## Open, not cleared by this review

- **The keeper has never run on a pod.** No trial can prove it until the next
  build; `capture_script_sources` is exercised only against a faked `kubectl`.
- `AIBOT_SCRIPTS_DIR` is set in `patch_pod` (`eval_world.py:589`) but the image
  must already contain the code that calls `_keep_script_source` — that is the
  build dependency, not a property of this rev.
- Full suite not run; affected modules only.
- `pod-template.yaml` not in this commit.

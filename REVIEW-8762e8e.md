# Review of 8762e8e — record the agent image a trial actually ran

**Verdict: PASS**

Reviewed at `8762e8e` in a detached worktree. Provenance note as given by the
row: this landed before the ten r17 trials and was unreviewed; the lead has ruled
the ordering and the evidence holds. This review judges the commit on its merits
only and does not re-litigate the ordering.

## What the change does

`measure_boot` (`agent/testing/eval_world.py:1132`) now reads
`status.containerStatuses[agent].imageID` from the live pod after every container
is ready, and records it in `report["boot"].agent_image` with
`agent_image_source`. An unreadable image is recorded with a reason and never as
a digest. The empty/not-ready split is the point: `imageID` is populated at
container creation, before `Ready`, so a read that does not gate on readiness
records a non-answer as an answer.

The gap it closes is real and I checked the mechanism rather than the claim.
`eval_world.py:610-612` sets `agent["image"] = world.agent_digest` **only when a
digest was passed**; otherwise the template's `latest` + `Always` ships. So
before this commit the only image reference in the record was the request, and a
stale template or a drifted tag could pass a digest-gated check while different
bytes ran.

## Evidence I reproduced on the rev's own bytes

- `test_eval_world` + `test_round_trip`: **Ran 205 tests, OK, rc=0**. Matches the
  builder's figure exactly.
- `openspec validate bot-task-evals --strict`: **valid**.
- **Mutant, ready gate dropped** (`if image and cs.get("ready") is True:` → `if
  image:`): `FAIL: test_an_imageid_on_a_not_ready_container_is_not_trusted`,
  `Ran 116 tests`, `FAILED (failures=1)`, **rc=1**. Exactly one red, the named
  test. `eval_world.py` restored and verified by sha256
  (`b26a163eef60f885110e3f330f9b2413187487d3fb8fc30302a7cbb58b35fcdf`) against
  `git show 8762e8e:agent/testing/eval_world.py` — identical.

## The two fixture bugs the builder flagged

They asked me to verify the fixes, not take them. Both shapes are absent from
the shipped tests:

- The `printf '%s\n'` bug does not appear — the tests build `containerStatuses`
  as Python dicts through `_run(container_statuses=[...])`, so there is no shell
  quoting layer to get wrong.
- The `PATH=/tmp/evalbin:$PATH` ordering bug does not appear in the new tests
  either; the only `PATH` manipulation in the module is at `:1402-1413`, an older
  test that deliberately empties `PATH` and restores it in a `finally`.

The remaining question is whether the shipped fixtures still *hold* now that
both crutches are gone, and they do: each of the four new tests supplies the
container list directly and asserts on the recorded value or source, so the
fixture cannot silently fail to reach the code the way the two bugs did.

## The spec scenario

`openspec/changes/bot-task-evals/specs/bot-task-evals/spec.md` +8, a new
scenario "The recorded agent image is the one that ran". Each of its clauses maps
to code:

| scenario clause | code |
|---|---|
| carries the agent's `imageID` read from that live pod | `:1187-1195` |
| a requested digest is NOT sufficient on its own | `:610-612` (pin is the request) |
| unreadable MUST NOT carry a digest | `:1196-1201`, `:1205` |
| empty or not-yet-ready is unreadable, never a value | `:1196-1201` |
| names the containers present when agent is absent | `:1202-1204` |

The scenario's GIVEN ("pod reaches all-containers-ready") matches where the read
sits: after `wait_booted` returns True, which is the same precondition.

## Non-blocking notes

1. **Nothing consumes `agent_image` yet.** I grepped for it: the only hits are
   the producer and its tests. The lead's r17 rule is "any trial not on the built
   digest is VOID", and as of this rev that rule is enforced by a human reading
   `report.json`, not by code. That is fine for the commit — recording the value
   is the prerequisite — but the gap between "the record says so" and "the trial
   is gated on it" should be named to the lead so it is not assumed enforced.
2. **The image read inherits an unscoped `_kubectl_json` raise.** `:1156` calls
   `_kubectl_json` with no `try`, and the function raises on a non-zero rc
   (`:126-128`). A transient API blip therefore aborts the whole `measure_boot`
   call, leaving `agent_image` unset in a record that never gets written. This is
   **pre-existing** — the same unscoped call is at parent `:1156` — and this
   commit adds a field to the same path rather than a new failure mode. Worth
   noting because the field's whole value is being present on a bad trial.

## Not established

- No trial on this rev. The field has never been read from a real pod by this
  reviewer; the ten r17 readings (`2ecef95b`) are the builder's and the lead's.
- The full suite was not run — `test_eval_world` + `test_round_trip` only, which
  is what the row named.

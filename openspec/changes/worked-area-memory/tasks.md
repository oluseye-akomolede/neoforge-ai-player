# Tasks — worked-area-memory

## 1. Spec
- [x] 1.1 Proposal with why, scope, explicit non-durability, entry cap
- [x] 1.2 Spec delta: record on completion, reach-not-clarify, honest-absence
- [x] 1.3 `openspec validate worked-area-memory --strict` passes
- [x] 1.4 Lead review of the design note; changes folded in (target preference,
      dedup-by-refresh, own cap, negative scenario, non-durability, eval delta)

## 2. Record
- [x] 2.1 `_record_worked_area(dtype, info)` in `agent.py`, beside `_record_finding`
- [x] 2.2 Call it from the `status == "COMPLETED"` branch of `_poll_directive`
      for `MINE` and `BUILD` only
- [x] 2.3 Coordinates from the directive's `x`/`y`/`z` when present; bot position
      only when the directive carries no location
- [x] 2.4 Entry carries `kind="worked_area"`, `what=<dtype>`, x/y/z, dimension
- [x] 2.5 Dedup: same type within 16 blocks REFRESHES the entry (newest coords,
      moves to front); the stale entry is not kept
- [x] 2.6 Own cap `MAX_WORKED_AREAS = 8`, separate from `MAX_FINDINGS`

## 3. Surface
- [x] 3.1 `_recent_locations()` renders worked areas labelled distinctly from
      found locations, and leaves `_recent_findings()` output byte-identical
- [x] 3.2 Channel injection at `agent.py:1721` uses the joined form

## 4. Tests (unittest, from `agent/`)
- [x] 4.1 A completed MINE with a target records an entry at the target coords
- [x] 4.2 A completed MINE with no location falls back to the bot position
- [x] 4.3 A completed GOTO records nothing
- [x] 4.4 A second MINE within 16 blocks refreshes: one entry, newest coords,
      first in the set
- [x] 4.5 The rendered channel labels a worked area distinctly from a found one
- [x] 4.6 `_recent_findings()` output is unchanged by the addition
- [x] 4.7 Cap: fill findings to `MAX_FINDINGS`, record a worked area, findings
      are unchanged
- [x] 4.8 Mutant: drop the `_record_worked_area` call -> 4.1 reddens
- [x] 4.9 Mutant: record for all types -> 4.3 reddens
- [x] 4.10 Mutant: append without dedup -> 4.4 reddens
- [x] 4.11 Mutant: share one cap with findings -> 4.7 reddens
- [x] 4.12 Prompt de-leak guard stays green

## 5. Eval harness (separate delta)
- [x] 5.1 `o3` becomes a two-order trial in one pod/one process: clear_area
      first, wait for close, displace, then the o3 order
- [x] 5.2 Trial JSON reports the clear phase's outcome
- [x] 5.3 A clear phase that does not COMPLETE books `cause=setup_clear_failed`,
      shown as its own cause in the table
- [ ] 5.4 State the new frozen rev the next measurement runs on
- [x] 5.5 A failed boot records its cause in the trial JSON: each init
      container's `lastState.terminated` reason/exitCode, OOMKilled flag, the
      limit it was killed against and its previous-attempt log, never raising
      on the failure path
- [x] 5.6 Mutants for 5.5: drop the read -> the cause test reddens; read
      `state` before `lastState` -> the preference test reddens (both states
      populated, the only fixture that distinguishes the orders); let the probe
      raise -> the unreadable-pod test reddens

## 6. Hand-off
- [x] 6.0 Non-durability superseded by `worked-area-memory-durable`: the
      non-durability paragraph and the "A restart loses the record" scenario
      were removed from this change's delta (see 1.2 there). Durability is now
      specified by that follow-up; this change keeps only the
      fresh-bot "honest decline" scenario. Archive order no longer matters.
- [ ] 6.1 Reviewer pass against the scenarios above
- [ ] 6.2 Report rev to the lead (`test/current` size dropped by the lead, 22:28Z: 512Mi already approved)

# Tasks — worked-area-memory

## 1. Spec
- [x] 1.1 Proposal with why, scope, explicit non-durability, entry cap
- [x] 1.2 Spec delta: record on completion, reach-not-clarify, honest-absence
- [x] 1.3 `openspec validate worked-area-memory --strict` passes

## 2. Record
- [ ] 2.1 `_record_worked_area(dtype)` in `agent.py`, beside `_record_finding`
- [ ] 2.2 Call it from the `status == "COMPLETED"` branch of `_poll_directive`
      for `MINE` and `BUILD` only
- [ ] 2.3 Entry carries `kind="worked_area"`, `what=<dtype>`, x/y/z, dimension
- [ ] 2.4 Dedup by type within 16 blocks; cap at `MAX_WORKED_AREAS = 8`

## 3. Surface
- [ ] 3.1 `_recent_locations()` renders worked areas labelled distinctly from
      found locations, and leaves `_recent_findings()` output byte-identical
- [ ] 3.2 Channel injection at `agent.py:1721` uses the joined form

## 4. Tests (unittest, from `agent/`)
- [ ] 4.1 A completed MINE at a position records an entry with those coords
- [ ] 4.2 A completed GOTO records nothing
- [ ] 4.3 The rendered channel labels a worked area distinctly from a found one
- [ ] 4.4 `_recent_findings()` output is unchanged by the addition
- [ ] 4.5 Mutant: drop the `_record_worked_area` call -> 4.1 reddens
- [ ] 4.6 Mutant: record for all types -> 4.2 reddens
- [ ] 4.7 Prompt de-leak guard stays green

## 5. Hand-off
- [ ] 5.1 Reviewer pass against the scenarios above

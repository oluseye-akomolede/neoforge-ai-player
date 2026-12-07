# Tasks — worked-area-memory-durable

## Spec
- [x] 1.1 `openspec validate worked-area-memory-durable --strict` passes.
- [x] 1.2 Supersede the base change's non-durability at the SPEC level, not
      only in prose: the non-durability paragraph and the "A restart loses the
      record" scenario are removed from `worked-area-memory`'s own delta, so
      archiving either order cannot leave the live spec stating both. Recorded
      here and in `worked-area-memory`'s tasks so the archive pipeline cannot
      reintroduce the contradiction. (Reviewer B2.)

## Store choice (from source)
- [x] 2.1 Confirm the store: reuse the existing Postgres `memories` table via
      `SemanticMemory`'s connection (per `bot_name`), under a distinct
      `category` (`worked_area_state`), no schema change. (Proposal documents
      why waypoints.json and a new table were rejected.)
- [x] 2.2 Add a small persist/reload API on the agent's semantic-memory handle
      that stores the worked-area list as JSON for this bot and reads it back —
      WITHOUT the ollama embedding path (this is structured state, not a
      semantic memory to be embedded or similarity-deduped).

## Code
- [x] 3.1 On agent start (after `semantic_mem.connect()`), load the persisted
      list into `self._worked_areas`, re-applying `MAX_WORKED_AREAS` and the
      16-block same-type dedup, so a reload yields the same bounded list.
- [x] 3.2 In `_record_worked_area`, after updating `self._worked_areas`, persist
      the current list for this bot — best-effort, wrapped so no exception
      reaches the poll loop; log a store failure once.
- [x] 3.3 When the store is unavailable, keep the process-only behaviour and log
      once; never crash, never block a directive from completing.

## Tests (each shown to redden with a mutant)
- [x] 4.1 record -> new process reloads -> entry still listed (scenario a).
- [x] 4.2 cap of 8 and dedup still hold across a reload (scenario b).
- [x] 4.3 store unavailable -> bot runs, in-process only, logged once, no crash
      (scenario c).
- [x] 4.4 one bot's areas never appear for another bot (scenario d).
- [x] 4.5 Show each new test reddens against its mutant, then green.

## Review / handoff
- [x] 5.1 Run tests bounded (`nice -n 19`, <=2 workers); no heavy jobs on the VM.
- [x] 5.2 Open a review row to minecraft-reviewer; block this row on it.
      (qitem-20261207165905-2e19029e43dac3ac CHANGES NEEDED at fbfdcb9;
      qitem-20261207173302-4013c525bbeeb1af re-review)
- [x] 5.3 On reviewer PASS, send the lead the PASS rev. Do NOT build, deploy or
      create pods in minecraft-test (the lead builds; proof run planned with the
      lead after the build).
      (PASS at 95988be, re-verified from a clean git archive; agent.py,
      semantic_memory.py and test_worked_area_memory.py are all tracked.)

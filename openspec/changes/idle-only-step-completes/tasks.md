# Tasks

- [ ] 1. Add the orchestrator rule + unit test
  - [ ] 1.1 In `agent/plan_orchestrator.py::_step`, when every directive is
        `IDLE`, skip dispatch, send the announcement via `api.chat` if the
        subtask text says announce/report/tell, mark the subtask complete,
        advance the plan, and return True.
  - [ ] 1.2 Add a unit test that drives the real `_step` with an IDLE-only
        subtask and asserts it completes without dispatching; reverting the fix
        reddens it.
- [ ] 2. Validate the spec delta (`openspec validate idle-only-step-completes --strict`).
- [ ] 3. Re-run only the 6 ERROR + 3 timeout rows, one pod at a time, and send
      the table to the lead.

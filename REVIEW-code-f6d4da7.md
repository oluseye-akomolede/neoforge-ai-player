# Review: glasses-voice-command code at f6d4da7 (B1 re-review)

- **Reviewed rev:** `f6d4da7` (range `da9f689..f6d4da7`, 1 commit, 4 files, +49/−9)
- **Prior:** CHANGES NEEDED at `da9f689` (`REVIEW-code-da9f689.md`, `b2e457b`); spec PASS at `2da3c7f` (`REVIEW-spec-2da3c7f.md`, `edc4fdb`)
- **Verdict:** **PASS** (B1 fixed; the two small production refinements are sound; three non-blocking notes)

## B1 — fixed and verified at f6d4da7

The blocker at `da9f689` was that the combined run `test_glasses_command test_glasses_plan_detail test_glasses_status` went red (28 reds, rc 1) because `test_glasses_plan_detail`'s import of `test_glasses_status` overwrote `sys.modules["fastapi"]` with a stub that had no `post_routes`.

At `f6d4da7`:

- `test_glasses_status._FakeApp` now records POST routes (`test_glasses_status.py:35` `records_post_routes = True`, `:41` `self.post_routes = {}`, `:50-55` `post()` fills it), the same shape as `test_glasses_command._FakeApp` (`:44`, `:50`, `:59-64`).
- Both suites install their fastapi stub only if a glasses stub is not already loaded: `_glasses_stub_installed()` (`test_glasses_status.py:127-138`, `test_glasses_command.py:119-130`) returns true when `sys.modules["fastapi"].FastAPI` carries `records_post_routes`, and the install is guarded at `:141-142` / `:133-134`. Whoever imports first serves all suites.
- Result at `f6d4da7`:
  - `cd agent && (ulimit -v 4194304; nice -n 19 python3 -m unittest test_glasses_command test_glasses_plan_detail test_glasses_status)` → `Ran 78 tests`, `OK`, rc 0
  - reverse order `test_glasses_status test_glasses_command test_glasses_plan_detail` → `Ran 78 tests`, `OK`, rc 0
  - per module: command 32 OK, plan_detail 18 OK, status 28 OK, each rc 0
  - `unittest discover -s agent -p "test_glasses_*.py"` → `Ran 79 tests`, `FAILED (errors=1)` where the one error is the pre-existing `dashboard` package loader failure (`agent/dashboard/__init__.py` → `server.py:16` `import uvicorn`, no stub installed before discover imports the package). All 78 glasses tests pass inside discover. This predates the change and is not part of the row's command.
- Both import orders were exercised by hand: command-first → `FastAPI` is `test_glasses_command`'s stub and the status suite still passes; status-first → `FastAPI` is `test_glasses_status`'s stub and the command suite still passes (its `_call` helper handles the coroutine handler and `status_code`/`.body` exist on the `_FakeJSONResponse`).
- `test_glasses_plan_detail.py` is unchanged in this range (`git diff --stat da9f689 f6d4da7` has no entry for it).

The other dashboard-touching suites at `f6d4da7`: `test_agent_script_branch test_directive_param_filter test_poll_directive_retention test_profiles_dir test_worked_area_memory` → `Ran 221 tests`, `OK`, rc 0.

## Production refinements in the same commit — verified sound

- **Event loop off the send join (`glasses.py:657`).** The handler now does `await asyncio.to_thread(_send, bot, text)`; `_send` (`:579-596`) is unchanged (worker thread, `t.join(max(0.0, COMMAND_BOUND_S))` at `:595`, returns `box["ok"] and not t.is_alive()`). Probed with a 1 s hanging `system_chat`: the handler returned 200 after the send completed in 1.00 s while a 5×50 ms ticker task on the same loop finished in 0.25 s (not blocked). With a 5 s hang, the existing `test_hanging_send_answers_within_bound` still answers 503 `agent_unavailable` within `COMMAND_BOUND_S + 0.5`. `import asyncio` added at `:23`.
- **Strict younger-than boundary (`glasses.py:305`).** `now - ts >= PLAN_ACTIVE_S` now drops, so an event exactly 900 s old is out and the block is present only while the latest plan event is younger than 900 s (the spec wording). `PLAN_ACTIVE_S = 900.0` unchanged at `:44`.
- **Docstring and tasks.** The module docstring bound is updated to 24,576 B (`glasses.py:17`); `tasks.md` 2.7 and 3.6 now name the combined command and the 78-test OK. `openspec validate glasses-voice-command --strict` → "Change 'glasses-voice-command' is valid", rc 0 at `f6d4da7`.

Nothing else changed in the range: 4 files, +49/−9 (`agent/dashboard/glasses.py` +5/−3, `agent/test_glasses_command.py` +18/−1, `agent/test_glasses_status.py` +20/−1, `openspec/changes/glasses-voice-command/tasks.md` +6/−4). All earlier "Verified sound at da9f689" points still hold; the `:666-670` try/except is now `:668-671` after the one-line `to_thread` edit and the added import line shift the handler block by two lines.

## Evidence at f6d4da7

- `git log --oneline da9f689..f6d4da7` → `f6d4da7 Glasses voice-command: shared fastapi stub + event loop off the send join` (one commit, `Co-Authored-By: Claude Code`).
- `git diff --stat da9f689 f6d4da7` → `4 files changed, 49 insertions(+), 9 deletions(-)`; `--numstat` as above.
- Combined run → `Ran 78 tests in 5.065s`, `OK`, rc 0. Reverse order → `Ran 78 tests in 4.915s`, `OK`, rc 0. Per module → 32 / 18 / 28 OK, each rc 0.
- Other suites → `Ran 221 tests in 0.820s`, `OK`, rc 0.
- `openspec validate glasses-voice-command --strict` → valid, rc 0.
- Detached worktree at `f6d4da7` (`/tmp/rev-f6d4da7-glasses`), detached HEAD confirmed `f6d4da742405df142736173e53dc1e45fc39380d`, not the review-branch worktree.

## Non-blocking notes

- **N1 — stub guard is per-module, not shared.** Both modules carry an identical `_glasses_stub_installed()` + `_install_stubs()`. It works and is covered by the combined run, but a future glasses suite that forgets the marker `records_post_routes = True` re-opens the same collision. Minor.
- **N2 — `to_thread` in a test-only interpreter.** `test_glasses_command._call` (`:196-207`) still calls the handler directly (`out = fn(req); if asyncio.iscoroutine(out): asyncio.run(out)`), which is what the repo's test instructions do; the `to_thread` path is exercised by the existing hanging-send test and the 78-test combined run, not by a loop-concurrency test. The probe above confirms the loop is no longer blocked.
- **N3 — design.md still describes the route as sync.** `design.md:12-17` says the route is a plain sync `def glasses_command` (with a parenthetical allowing sync/async both), while the implementation is `async def` with `await asyncio.to_thread(...)`. The spec is the contractual text and permits both (`design.md:1-4` says the spec wins); the design note is stale, not wrong in outcome. `tasks.md` 4.3 (archive) is still open, which is the lead's task.

## Recommendation

PASS at `f6d4da7`. Ship to the lead's build/deploy/measure row (`qitem-20270101054625-aae72184`); rollback remains `git revert da9f689` plus redeploy of the previous image (or, for the full range, `git revert f6d4da7 da9f689`). No blocker remains.

# Review — script-bots-obey-chat-orders, spec + code at 56fb4b6

- **Reviewed rev:** `56fb4b6` (range `028a537..56fb4b6`: `5b1c5f1` feat + `56fb4b6` docs-only fix of the tasks 3.4 count; 6 files, +585/−2). Queue row `qitem-20270102070234-ad58dc56452709b6`.
- **Kind:** spec-first review of the `openspec/changes/script-bots-obey-chat-orders` change (proposal, design, tasks, spec delta) **together with** the code that implements it in the same range.
- **Verdict: CHANGES NEEDED** — one spec blocker (B1), one code blocker (B2), one test blocker (B3). All three are small and local (`agent/agent.py:1118/:1323`, `:2536-2549`, `:4497-4508`, the spec delta).

All lines below are at `56fb4b6` from a detached worktree (`/tmp/rev-56fb4b6-orders`), not the review branch.

---

## Blockers

### B1 — the `SCRIPT_HOLD_MAX_S` backstop: the spec never states what happens to a hold with a missing timestamp, and the code's own rule contradicts its comment

**Spec text** (`openspec/changes/script-bots-obey-chat-orders/specs/bot-coded-agents/spec.md:67-73`):

```
#### Scenario: A stuck goal cannot hold the script forever
- **GIVEN** a script bot whose goal has held the script for longer than
  `SCRIPT_HOLD_MAX_S` (default 600 s)
- **WHEN** the next script tick runs
- **THEN** the hold is released with a log line naming the goal, and the
  script resumes its routine
- **AND** the bound is the backstop, not the normal path
```

**Code** (`agent/agent.py:4494-4507`):

```python
# A missing or zero timestamp means "not aged" (the hold was
# just taken, or a test set the dict directly): never let an
# absent timestamp read as an ancient hold and release it.
ts = getattr(self, "_script_hold_ts", 0.0) or 0.0
age = (time.time() - ts) if ts else 0.0
if age >= SCRIPT_HOLD_MAX_S:
    ...
    self._end_script_hold(hold.get("goal_id"))
else:
    return SCRIPT_HELD
```

The "missing timestamp means not aged" rule exists **only** in the comment and in `tasks.md:3.3` (`tasks.md:38-41`); the spec delta does not say it. A reader of the spec alone is told the bound fires when a goal "has held the script for longer than `SCRIPT_HOLD_MAX_S`" — a hold with no timestamp satisfies neither clause visibly, and the literal reading of `GIVEN ... held for longer than` would be a release. The exact boundary is also unstated: the code uses `>=` ("at least"), the scenario says "longer than" (`>`).

Measured at `56fb4b6` (probes `/tmp/rev-56fb4b6-probe.py`, `-probe5.py`):

| input | `_run_script_tick()` | comment / spec intent |
|---|---|---|
| ts stamped by `_begin_script_hold` (`:2517`), fresh | held (`SCRIPT_HELD`) | held ✓ |
| hold 599 s old | held ✓ | held ✓ |
| hold **exactly 600 s** old | **released**, tick dispatches | "longer than" (`>`), so should stay held |
| hold 605 s old | released, tick dispatches, `[.../hold] goal ... held the script 605s (bound 600s); releasing ...` | released ✓ |
| `_script_hold_ts` attr missing | held ✓ | "not aged" ✓ |
| `_script_hold_ts = 0.0` | held ✓ | "not aged" ✓ |
| `_script_hold_ts = -5` | **released** | "not aged" — a negative ts reads as ancient (see below) |

The negative case is a real inconsistency in the `or 0.0` idea: `0.0` is "not aged", but any negative value passes `if ts` and computes `age = now - (-5)`, releasing immediately. No caller in the tree sets a negative timestamp (the only writer is `_begin_script_hold` at `:2517` and the reset at `:2570`/`:2579`), so this is defensive-code hygiene rather than a live bug — but it shows the rule ("`ts` is now or 0") lives only in a comment.

**Fix:** write the missing-timestamp rule and the boundary operator into the spec delta's scenario (e.g. "a hold with no timestamp or a zero timestamp is never released by the bound; the bound fires when the hold is at least `SCRIPT_HOLD_MAX_S` old"), make the code read the same sentence literally (decide `>=` vs `>` and document it), and add two tests: untimestamped hold never releases, and the exact-boundary case. Today the only bound test is `test_stuck_goal_cannot_hold_the_script_forever` (`test_agent_script_orders.py:174-183`), which sets `ts = now - (SCRIPT_HOLD_MAX_S + 5)` — it cannot tell `>=` from `>` and says nothing about a missing timestamp.

### B2 — the ack is not gated to script bots in code, while the spec, proposal and design all say non-script bots are unchanged

**Spec** (`spec.md:3-7`): the requirement is titled "A Script Bot Obeys A Player Order, Then Resumes Its Routine" and opens "A bot running a fixed script (named in `SCRIPT_BOTS`, with a script bound) MUST obey ...". The ack paragraph (`:27-29`) sits inside that requirement, and the ack scenario (`:61-65`) is "**GIVEN** a script bot and an accepted player order". A separate scenario, "A non-script bot is unchanged" (`:75-79`), says a bot not in `SCRIPT_BOTS` is "planned and run exactly as today, with no hold and no script tick involved".

**Proposal** (`proposal.md:44`): "- No change to non-script bots." **Design** (`design.md:120`): under "What is not changed" — "- Non-script bots."

**Code:** `_ack_player_order(sender, text)` is called at both L3 acceptance sites (`agent/agent.py:1118` and `:1323`) inside blocks gated only by `_l3_path_enabled(self.name)` (`:401-423`), not by script-bot membership. `_l3_path_enabled` delegates to `planner.l3_path_enabled` (`planner.py:316`, body `:342-354`), which is true when **either** `USE_L3_PLAN_LAYER` is set deployment-wide **or** the bot is named in `SCRIPT_BOTS`.

Measured at `56fb4b6` (`/tmp/rev-56fb4b6-probe6.py`): a runner with `_script_tick = None` (a non-script bot) driven through `_maybe_plan` with `_l3_path_enabled` patched True gets `api.chat('Plain', 'Got it, alice, on it.')` — one ack, and a hold is set. With the real `l3_path_enabled` and `SCRIPT_BOTS=Forge`, `USE_L3_PLAN_LAYER` unset (the production shape in `deploy/agent-deployment.prod-step4.yaml`), `l3_path_enabled('Plain')` is **False**, so a non-script bot never reaches the acceptance block and gets no ack — the ack is script-bot-scoped *only because* the deployment does not set the deployment-wide flag. With `USE_L3_PLAN_LAYER=true` (`agent/testing/pod-template.yaml:194` sets it for the test pod), **every** bot reaches L3 and every bot now acks, holds and changes behaviour — contradicting "No change to non-script bots" in three places.

**Fix (pick one and make all four texts and the code agree):**
- (a) narrow the code: gate both `_ack_player_order` calls (and, for symmetry with "no hold", `_begin_script_hold` is already harmless without a script tick) on "this bot is a script bot" — e.g. `self._script_tick is not None`, or a `SCRIPT_BOTS` membership check — and add a test: a non-script bot's accepted order produces **zero** acks. This keeps the three "unchanged" sentences true under `USE_L3_PLAN_LAYER=true`; or
- (b) widen the texts: say the acknowledgement applies to every L3-accepted order (script or not), change `proposal.md:44` and `design.md:120`, add a non-script scenario to the delta, and note the `USE_L3_PLAN_LAYER=true` shape in the design.

(a) matches the owner's intent as written in the proposal ("teach scripted bots to read chat orders"); (b) is a product decision the builder should not make silently. Either way the current state — code acks every L3 bot, docs say non-script bots unchanged — cannot stand.

### B3 — the ack's "never raises" is unpinned: removing the `try` leaves all 357 tests green

**Tasks 3.2** (`tasks.md:32-35`): "`_ack_player_order(sender, text)` at both L3 acceptance sites (main and legacy branch); never raises." The docstring says the same (`agent/agent.py:2542-2543`).

Code (`agent/agent.py:2545-2549`):

```python
who = sender if sender and sender not in _all_runners else ""
try:
    api.chat(self.name, "Got it, on it." if not who else f"Got it, {who}, on it.")
except Exception as e:
    print(f"[{self.name}/hold] order ack failed: {e}")
```

Mutant `ack-no-try` (replace the `try/except` with a direct `api.chat(...)` call) at `56fb4b6`: the six script suites, 357 tests → `OK`, rc 0 (`/tmp/rev-56fb4b6-mut.log`). So the exception guard has no test behind it. It is load-bearing: the ack sits **after** `_begin_script_hold` and **before** `t.start()` (`:1117-1127`), so an escaping exception leaves the script held with no planner thread until the 600 s bound. Probe `probe2.py` shows the current code survives a raising `api.chat` (hold set, 1 thread started, `[Forge/hold] order ack failed: chat down` printed).

**Fix:** add one test that patches `api.chat` to raise, drives `_maybe_plan` through the L3 acceptance path, and asserts (a) no exception escapes and (b) the orchestrator thread was started. Then `ack-no-try` must go red.

---

## Verified sound at 56fb4b6

- **Change shape:** `028a537..56fb4b6` = 2 commits, 6 files, +585/−2. Code: `agent/agent.py` only (+54/−2); `agent/test_agent_script_orders.py` new (+194); the 4 OpenSpec change files. No production file outside `agent/agent.py`; `script_tick.py` untouched; `dashboard/glasses.py` unchanged.
- **`openspec validate script-bots-obey-chat-orders --strict`** → "Change 'script-bots-obey-chat-orders' is valid", rc 0. The delta is `## ADDED Requirements`, one Requirement, 7 scenarios (`spec.md:1-79`). The live `openspec/specs/bot-coded-agents/spec.md` does not yet contain the requirement (correct for an unarchived change; tasks 4.1/4.2 unticked, the lead's live check).
- **Tests at `56fb4b6`** (detached worktree, system python 3.12, `(ulimit -v 4194304; nice -n 19 …)`), logs `/tmp/rev-56fb4b6-{orders,scripts,glasses,base}.log`:
  - `python3 -m unittest test_agent_script_orders` → `Ran 7 tests in 0.180s`, `OK`, rc 0.
  - the new suite + `test_agent_script_branch test_l3_script_path test_script_planner_parity test_script_report test_script_mode_gate` → `Ran 357 tests in 0.575s`, `OK`, rc 0 (matches tasks 3.4).
  - `test_glasses_command test_glasses_plan_detail test_glasses_status test_agent_script_orders` → `Ran 87 tests in 4.947s`, `OK`, rc 0 (matches tasks 3.4 after `56fb4b6`'s count fix).
  - **Failing-first at parent `028a537`** (`agent.py` from `028a537` in `/tmp/rev-56fb4b6-pre`, suite from `56fb4b6`): `Ran 7 tests in 0.347s`, `FAILED (failures=1, errors=2)` — the two errors are `AttributeError: 'BotRunner' object has no attribute '_ack_player_order'` and `AttributeError: module 'agent' has no attribute 'SCRIPT_HOLD_MAX_S'`; the failure is `test_glasses_order_takes_the_same_path_as_typed_chat` (ack count 0, `0 != 1`). The other 4 stay green. Matches the handoff, tasks 2.2 and design's test-strategy paragraph exactly.
- **Mutants** (all six suites, 357 tests, at `56fb4b6`, `/tmp/rev-56fb4b6-mut.py` → `/tmp/rev-56fb4b6-mut.log`):
  - `no-ack` (skip the `api.chat` call) → rc 1, `FAILED (failures=2)`: `test_accepting_an_order_acknowledges_in_chat`, `test_glasses_order_takes_the_same_path_as_typed_chat`.
  - `no-bound` (`if age >= SCRIPT_HOLD_MAX_S:` → `if False:`) → rc 1, `FAILED (failures=1)`: `test_stuck_goal_cannot_hold_the_script_forever`.
  - `no-release` (drop `self._script_hold = None` in `_end_script_hold`) → rc 1, `FAILED`, 8 red across `test_agent_script_orders`, `test_agent_script_branch`, `test_l3_script_path`.
  - `ack-no-try` → rc 0, `OK` — **the B3 survivor.**
- **Order path invariant (spec scenario 1):** in the main loop, `_run_planner_for_pass` (`agent.py:1366`, called `:5334`) runs before `_run_script_tick()` (`:5342`), so a new chat order in the same pass sets the hold and the tick sees it. (The comment at `:4478` still names the older `:3074 vs :3082` call sites; the mechanism is unchanged.) Both acceptance blocks set the hold, ack, and start the thread in that order (`:1116-1127`, `:1321-1332`).
- **Goal-id guard:** `_end_script_hold(goal_id)` releases only when the stored id matches (`:2562-2572`); the orchestrator's `finally` (`:2865`), the import-failure (`:2662`) and the bind path (`:2834`) all call `_end_script_hold(goal_id or None)`. Second-order scenario covered by `test_agent_script_orders.py:122-136`.
- **Glasses path:** `glasses._run_command` runs `api.inject_chat(bot, "glasses", text)` (`dashboard/glasses.py:624`); the order lands as sender `glasses` on the same `_maybe_plan` acceptance and the ack reads `Got it, glasses, on it.` (probe). Glasses suites stay green (87 OK).
- **Non-script bots (hold side):** `_run_script_tick` returns before the hold check when `_script_tick` is None (`:4474-4476`), so a non-script bot never holds; `_begin_script_hold` is a harmless dict set. (The **ack** is B2.)
- **`SCRIPT_BOTS` reachability:** `planner.l3_path_enabled` reads `USE_L3_PLAN_LAYER` and `SCRIPT_BOTS` at call time (`planner.py:342-354`); `_l3_path_enabled` (`agent.py:401-423`) tolerates a Mock return (non-2-tuple → flag fallback). No new gating added.

## Evidence at 56fb4b6

- `git rev-parse HEAD` in `/tmp/rev-56fb4b6-orders` = `56fb4b6baf111e2183d5d2527b71d197389dc929`, clean; `git diff 028a537 56fb4b6 --numstat` = 6 files, +585/−2.
- Runs as listed above; probes `/tmp/rev-56fb4b6-probe.py` (glasses ack text, 600/599/0 boundary, ack raise swallowed), `-probe2.py` (failing ack still holds + starts thread), `-probe5.py` (ts stamped at accept; missing ts held; `-5` released), `-probe6.py` (non-script bot with `_l3_path_enabled` True gets an ack; real `l3_path_enabled` scopes by `SCRIPT_BOTS` unless `USE_L3_PLAN_LAYER` is set).

## Non-blocking notes

- **N1 (design opening is looser than the code):** `design.md:8` says `_maybe_plan` "accepts a non-bot message as a goal"; the fine print (`:57-62`) has the real rule (addressed, not pleasantry, task). No claim rests on the loose sentence.
- **N2 (release wording):** the requirement says the hold releases "when the goal is terminal -- done, failed, crashed or planner disabled" (`spec.md:20-22`); the bind path also releases it *before* terminal (`:2834`), by design (`design.md:25-31`, and the live spec's "A Goal's Own Script Is Not Held By That Goal" for a hand-written script the bind is refused for). Consider "terminal, or the goal's own bound script" when archiving.
- **N3 (ack before classification errors):** `_is_chat_message` treats a classifier error as "task" (`:2585-2592`), so the bot acks an order it then fails to plan. Pre-existing fallback; the ack just makes it visible.
- **N4 (no success log on the ack):** only `order ack failed` is printed (`:2549`); the success path is silent in the log, so the live re-measure can only see the ack in game chat. A one-line `print("[…/hold] acked …")` would make the live check easier. Not a requirement.
- **N5 (`_ack_player_order`'s `text` argument is unused):** harmless, keeps room for echo text.
- **N6 (tasks 3.5 wording):** "remove the acknowledgement (glasses-order test red: ack count 0)" — I measured 2 red (the direct ack test too); "remove the release-on-terminal path (`_end_script_hold` a no-op: 3 tests red)" — I measured 8 red across three files at `56fb4b6`. The mutants bite; the counts in tasks 3.5 understate them.
- **N7 (test fixture shape):** `_accept_order` (`test_agent_script_orders.py:138-150`) drives the real `_maybe_plan` acceptance with `_l3_path_enabled` patched True rather than through `l3_path_enabled`'s own `SCRIPT_BOTS` lookup; it therefore cannot see B2. A non-script-bot acceptance test is the natural home.

## Recommendation

**CHANGES NEEDED.** Fix B1 (state the missing-timestamp rule and the exact boundary in the spec delta, make the code match, add the two tests), B2 (gate the ack to script bots in code, or widen the three "unchanged" texts and the delta to say every L3 bot acks; add the matching test), B3 (add the failing-`api.chat` test so the ack's exception guard is pinned and `ack-no-try` goes red). Everything else checked out at `56fb4b6`: the hold reuse, the goal-id guard, the failing-first suite, the count corrections in `56fb4b6`, the 357/87 runs, the glasses path. Re-review the next rev the same way (spec + code + mutants); the three blockers are small and local.

"""Tests for the M2 script path's integration into Agent._loop (task 3.2).

These do NOT run a bot. They exercise `_run_script_tick` with a stub ScriptTick
and assert the two properties the loop depends on:

  handled=True  -> True  (the loop `continue`s, planner skipped)
  anything else -> False (the loop falls through, planner runs unchanged)

The second is the task 7.2 guarantee, and it is the one that fails silently:
a script path that returns True on an error would suppress the planner and
leave the bot standing still with no error anyone notices.

`Agent` is constructed through `__new__` and given only the attributes this
path touches, because the real constructor opens sockets and threads. That is
deliberate: importing agent.py needs psycopg2/uvicorn absent, so this module is
skipped when those are missing rather than failing the suite in a clean seat.
"""
from __future__ import annotations

import importlib
import json
import os
import shutil
import sys
import tempfile
import threading
import types
import unittest
from unittest import mock

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)


class _Any:
    def __init__(self, *a, **k):
        pass

    def __call__(self, *a, **k):
        return _Any()

    def __iter__(self):
        return iter(())

    def __getattr__(self, n):
        return _Any()


class _BaseModel:
    def __init__(self, *a, **k):
        pass

    def __init_subclass__(cls, **k):
        pass


class _Mod(types.ModuleType):
    def __getattr__(self, n):
        if n.startswith("__"):
            raise AttributeError(n)
        return _BaseModel if n == "BaseModel" else _Any()


# agent.py imports the dashboard (fastapi), the DB (psycopg2) and uvicorn at
# module scope. None of that is exercised by the tick branch, but the import
# must succeed for the branch to be reachable by a test at all. Stubbing the
# modules lets the REAL agent.py load, so the REAL method runs -- unlike the
# first version of this file, which skipped all five tests in a clean seat and
# printed OK. A suite that skips everything is not evidence.
_STUBS = (
    "psycopg2", "psycopg2.extras", "uvicorn", "fastapi", "fastapi.responses",
    "fastapi.staticfiles", "fastapi.middleware", "fastapi.middleware.cors",
    "pydantic", "starlette.responses", "python_multipart",
)
for _m in _STUBS:
    sys.modules.setdefault(_m, _Mod(_m))
sys.modules["psycopg2"].extras = sys.modules["psycopg2.extras"]


def _agent_module():
    return importlib.import_module("agent")


class ScriptTickBranchTest(unittest.TestCase):

    def setUp(self):
        agent_mod = _agent_module()
        self.agent_mod = agent_mod
        # __new__ skips __init__ (which starts threads / opens sockets). We set
        # the exact attributes _run_script_tick reads.
        self.a = agent_mod.BotRunner.__new__(agent_mod.BotRunner)
        # __init__ never ran, so supply the lock the bind/tick path holds.
        # A real lock, not a Mock: the atomicity tests depend on it.
        self.a._lock = threading.Lock()
        self.a.name = "Scout"
        self.a.profile = {}
        self.a._script_tick = None
        # __init__ never ran, so supply the guard it would have created.
        # Real, not a Mock: the dedupe tests depend on its actual window.
        self.a._script_say_guard = agent_mod.ScriptSayGuard()
        self.a._script_loaded = True   # do not go looking for a profile script
        # Script actions go through the orchestrator, not _run_directive: it
        # is the dispatcher that knows the agent-side vocabulary (EQUIP,
        # DROP, VAULT_*, ...) as well as mod directives.
        self.a._l3_orchestrator_dispatch = mock.Mock(
            return_value="COMPLETED STORE_ALL {'stored': 1}")
        self.a._run_directive = mock.Mock(return_value={"success": True})

    def _with_tick(self, tick_result):
        ticks = []

        class Stub:
            def tick(_self):
                ticks.append(1)
                return tick_result

        self.a._script_tick = Stub()
        return ticks

    def test_handled_actions_skip_the_planner(self):
        # The fixture is the shape `bind_actions` ACTUALLY returns --
        # `{"kind": KIND, **allowed_args}` (action_binding.py:82) -- not a
        # `{"directive": {...}}` wrapper. The previous fixture used the wrapper,
        # which no producer emits, so this test passed while the consumer read
        # `act["directive"]` -> None -> `continue`, executing nothing. A fixture
        # that does not match the producer is a test of the fixture.
        self._with_tick((True, [{"kind": "STORE_ALL"}], [], "ok"))
        self.assertTrue(self.a._run_script_tick(),
                        "a handled tick must tell the loop to skip the planner")
        self.a._l3_orchestrator_dispatch.assert_called_once_with(
            {"kind": "STORE_ALL"}, from_script=True)

    def test_bound_arguments_survive_the_hop_to_the_dispatcher(self):
        # A bound action carries its allowed args beside `kind`. All of them must
        # reach the dispatcher, or a script's coordinates/counts are silently
        # dropped between binding and execution.
        self._with_tick((True, [{"kind": "STORE_ALL", "x": "10", "y": "64", "z": "10"}],
                         [], "ok"))
        self.assertTrue(self.a._run_script_tick())
        self.a._l3_orchestrator_dispatch.assert_called_once_with(
            {"kind": "STORE_ALL", "x": "10", "y": "64", "z": "10"},
            from_script=True)

    def test_agent_side_kinds_reach_the_orchestrator(self):
        # EQUIP_ALL is NOT a mod directive -- the mod has no such directive
        # type. Posted as one it fails, and the failure used to consume the
        # tick. The orchestrator maps it to api.equip_all (agent.py:901).
        self._with_tick((True, [{"kind": "EQUIP_ALL"}], [], "ok"))
        self.assertTrue(self.a._run_script_tick())
        self.a._l3_orchestrator_dispatch.assert_called_once_with(
            {"kind": "EQUIP_ALL"}, from_script=True)

    def test_a_refused_action_does_not_consume_the_tick(self):
        # The bot must not go quiet because a script asked for impossible work.
        self.a._l3_orchestrator_dispatch = mock.Mock(
            return_value="FAILED EQUIP_ALL no armor")
        self._with_tick((True, [{"kind": "EQUIP_ALL"}], [], "ok"))
        self.assertFalse(self.a._run_script_tick(),
                         "a refused action consumed the tick - the planner never runs")
        self.a._l3_orchestrator_dispatch.assert_called_once()

    def test_one_refusal_among_successes_still_counts_as_handled(self):
        self.a._l3_orchestrator_dispatch = mock.Mock(
            side_effect=["COMPLETED STORE_ALL ok", "FAILED DROP no dirt"])
        self._with_tick((True, [{"kind": "STORE_ALL"}, {"kind": "DROP", "target": "dirt"}],
                         [], "ok"))
        self.assertTrue(self.a._run_script_tick(),
                        "a real action ran; the planner must be suppressed")

    def test_every_failure_falls_through_to_the_planner(self):
        # Each of these must return False. A True here silences the planner.
        cases = {
            "fallback timeout": (False, [], [], "timeout"),
            "fallback refused": (False, [], [], "refused"),
            "fallback error": (False, [], [], "error"),
            "script chose silence": (True, [], [], "ok"),
            "all actions refused": (True, [], ["refused X"], "ok"),
        }
        for label, result in cases.items():
            with self.subTest(label):
                self.a._l3_orchestrator_dispatch.reset_mock()
                self._with_tick(result)
                self.assertFalse(self.a._run_script_tick(),
                                 f"{label} suppressed the planner")
                self.a._l3_orchestrator_dispatch.assert_not_called()

    def test_no_script_means_no_runner_call(self):
        ticks = self._with_tick((True, [], [], "ok"))
        self.a._script_tick = None
        self.assertFalse(self.a._run_script_tick())
        self.assertEqual(ticks, [], "ran a tick for a bot with no script")

    def test_an_exception_in_the_script_path_never_kills_the_loop(self):
        class Boom:
            def tick(_self):
                raise RuntimeError("runner exploded")

        self.a._script_tick = Boom()
        self.assertFalse(self.a._run_script_tick(),
                         "an exception must fall through, not propagate")

    def test_a_refusal_is_logged_not_swallowed(self):
        self._with_tick((True, [], ["refused DROP"], "ok"))
        with mock.patch("builtins.print") as p:
            self.a._run_script_tick()
        printed = " ".join(str(c.args[0]) for c in p.call_args_list if c.args)
        self.assertIn("refused DROP", printed,
                      "a refused action vanished with no trace")



class AllRefusedYieldsTest(unittest.TestCase):
    """Task 2a.14 option 1: an all-refused tick yields the goal.

    Trial 4.1 measured 69 refusals / 0 new plans in six minutes with the bot
    stuck, because a refused script stayed bound and the stale step list kept
    `_check_task_board` from re-planning. Option 1 has no N and no counter: the
    FIRST all-refused tick unbinds. These tests are the boundary in both
    directions -- all-refused yields, partly-working stays.
    """

    def setUp(self):
        agent_mod = _agent_module()
        self.agent_mod = agent_mod
        self.a = agent_mod.BotRunner.__new__(agent_mod.BotRunner)
        self.a._lock = threading.Lock()
        self.a.name = "Scout"
        self.a.profile = {}
        self.a._script_tick = None
        self.a._script_say_guard = agent_mod.ScriptSayGuard()
        self.a._script_loaded = True
        self.a._l3_orchestrator_dispatch = mock.Mock(
            return_value="COMPLETED STORE_ALL {'stored': 1}")
        self.a._run_directive = mock.Mock(return_value={"success": True})
        # A planner-authored script in force, plus the stale steps that kept
        # the planner from being asked again.
        self.a._planner_script = "while (true) { api.mine(); }"
        self.a._plan_steps = ["mine something"]
        self.a._plan_step_idx = 0
        self.a._plan_instruction = "keep mining"
        # Task 2a.15: the ACTIVE goal, not `_script_hold`. The bind releases
        # the hold (2a.6), and a hold present here would make the tick return
        # SCRIPT_HELD before reaching any dispatch at all -- a fixture that
        # never exercises the code under test.
        self.a._script_hold = None
        self.a._active_goal_id = "g-1"
        self.a._active_goal_text = "keep mining"
        self.a._replan_goal_id = ""
        self.a._replan_attempts = 0
        # The re-plan starts a thread targeting this; a Mock records the call
        # without running a planner. A real thread would race the assertions.
        self.a._run_orchestrator = mock.Mock()

    def _with_tick(self, tick_result, last_task=None):
        class Stub:
            def tick(_self):
                return tick_result
        self.a._script_tick = Stub()
        self.a._script_tick.last_task = last_task

    def _all_refused(self):
        # Re-establish the in-force planner script each pass. The unbind sets
        # `_script_loaded = False`, so without this the next tick rebuilds the
        # tick from disk (`no SCRIPT_RUNNER_URL`) instead of running the stub,
        # and the re-plan bound is never exercised.
        self.a._planner_script = "while (true) { api.mine(); }"
        self.a._script_loaded = True
        self.a._l3_orchestrator_dispatch = mock.Mock(
            return_value="FAILED UNKNOWN_KIND no such kind")
        self._with_tick((True, [{"kind": "UNKNOWN_KIND"}],
                         [{"seq": 1, "error": "unknown kind"}], "ok"))

    def test_a_yielded_goal_produces_exactly_one_new_plan_call(self):
        # Task 2a.15 / "A Yielded Goal Returns To The Planner": the yield must
        # put the goal back in front of call_plan. Unbinding alone does not --
        # execute_task returned on its own thread -- so the re-submit is
        # explicit. Exactly ONE, not zero (the bug) and not many (a spin).
        self._all_refused()
        self.a._run_script_tick()
        self.assertEqual(
            self.a._run_orchestrator.call_count, 1,
            "a yielded goal must be re-submitted exactly once")
        args, kwargs = self.a._run_orchestrator.call_args
        self.assertEqual(args[0], "keep mining",
                         "the re-plan must carry the yielded goal's text")
        self.assertEqual(kwargs.get("goal_id"), "g-1",
                         "the re-plan must carry the goal identity")

    def test_the_spin_bound_stops_a_goal_that_keeps_yielding(self):
        # Removing the bound lets a goal re-plan forever, one thread per pass.
        # Drive the same goal past the limit and assert it stops.
        max_replans = self.agent_mod.SCRIPT_REPLAN_MAX
        for _ in range(max_replans):
            self._all_refused()
            self.a._planner_script = "while (true) { api.mine(); }"
            self.a._run_script_tick()
        self.assertEqual(self.a._run_orchestrator.call_count, max_replans)
        # One more yield must NOT start another re-plan.
        self._all_refused()
        self.a._planner_script = "while (true) { api.mine(); }"
        self.a._run_script_tick()
        self.assertEqual(
            self.a._run_orchestrator.call_count, max_replans,
            "the goal re-planned past SCRIPT_REPLAN_MAX -- an unbounded spin")

    def test_a_new_goal_is_not_blocked_by_an_old_goals_spent_budget(self):
        # The count is per goal. Without the reset, one goal that burned the
        # budget would silence every later instruction on that bot.
        for _ in range(self.agent_mod.SCRIPT_REPLAN_MAX):
            self._all_refused()
            self.a._planner_script = "while (true) { api.mine(); }"
            self.a._run_script_tick()
        before = self.a._run_orchestrator.call_count
        self.a._active_goal_id = "g-2"
        self.a._active_goal_text = "find a flower"
        self._all_refused()
        self.a._planner_script = "while (true) { api.mine(); }"
        self.a._run_script_tick()
        self.assertEqual(
            self.a._run_orchestrator.call_count, before + 1,
            "a fresh goal inherited a spent re-plan budget")

    def test_an_all_refused_tick_unbinds_on_the_first_tick(self):
        # No second tick, no waiting for a streak: option 1 acts immediately.
        self.a._l3_orchestrator_dispatch = mock.Mock(
            return_value="FAILED UNKNOWN_KIND no such kind")
        self._with_tick((True, [{"kind": "UNKNOWN_KIND"}],
                         [{"seq": 1, "error": "unknown kind"}], "ok"))
        self.assertFalse(self.a._run_script_tick(),
                         "an all-refused tick must still let the planner run")
        self.assertIsNone(
            self.a._planner_script,
            "the refused script stayed bound - the next tick rebuilds and "
            "re-proposes the same impossible actions")

    def test_the_stale_step_list_is_dropped_so_the_goal_is_re_planned(self):
        # The real stuck state: `_plan_steps` non-empty gates
        # `_check_task_board` off (agent.py:3588), so the identical tick
        # repeats. Clearing it is what hands the goal back to `call_plan`.
        self.a._l3_orchestrator_dispatch = mock.Mock(
            return_value="FAILED UNKNOWN_KIND no such kind")
        self._with_tick((True, [{"kind": "UNKNOWN_KIND"}],
                         [{"seq": 1, "error": "unknown kind"}], "ok"))
        self.a._run_script_tick()
        self.assertEqual(self.a._plan_steps, [],
                         "stale steps survived - _check_task_board stays gated "
                         "off and the goal is left with no driver")
        self.assertEqual(self.a._plan_step_idx, 0)

    def test_the_yield_is_logged_naming_option_1(self):
        self.a._l3_orchestrator_dispatch = mock.Mock(
            return_value="FAILED UNKNOWN_KIND no such kind")
        self._with_tick((True, [{"kind": "UNKNOWN_KIND"}],
                         [{"seq": 1, "error": "unknown kind"}], "ok"))
        with mock.patch("builtins.print") as p:
            self.a._run_script_tick()
        printed = " ".join(str(c.args[0]) for c in p.call_args_list if c.args)
        self.assertIn("option 1", printed,
                      "the spec requires logging which option fired")

    def test_a_tick_that_refuses_one_kind_but_dispatches_another_stays_bound(self):
        # The boundary that separates option 1's "EVERY" from a naive "any
        # refusal unbinds". A partly-working script must survive: it is
        # dispatching, not unable to.
        self.a._l3_orchestrator_dispatch = mock.Mock(
            side_effect=["COMPLETED STORE_ALL ok", "FAILED DROP no dirt"])
        self._with_tick((True,
                         [{"kind": "STORE_ALL"}, {"kind": "DROP", "target": "dirt"}],
                         [{"seq": 2, "error": "refused DROP"}], "ok"))
        self.assertTrue(self.a._run_script_tick())
        self.assertIsNotNone(
            self.a._planner_script,
            "one refused kind among dispatched ones unbound a working script")
        self.assertEqual(self.a._plan_steps, ["mine something"],
                         "a partly-working tick must not clear the plan")

    def test_an_idle_script_yields_its_goal_at_the_bound(self):
        # Trial 4.2 retry (TEST, 2026-11-22 04:28Z): Forge's script waited on a
        # completion it could never read, dispatched nothing, and the bot idled
        # until a human restarted the agent -- with the goal still unfinished.
        # A bound script that dispatches nothing this many ticks in a row must
        # hand the goal back, not respin the same impossible wait.
        self._idle_tick()
        bound = self.agent_mod.SCRIPT_IDLE_MAX
        for _ in range(bound - 1):
            self.a._run_script_tick()
        self.assertEqual(
            self.a._run_orchestrator.call_count, 0,
            "the goal must not be yielded before the bound")
        self.a._run_script_tick()
        self.assertEqual(
            self.a._run_orchestrator.call_count, 1,
            f"an idle script must yield at SCRIPT_IDLE_MAX={bound} ticks")
        args, kwargs = self.a._run_orchestrator.call_args
        self.assertEqual(args[0], "keep mining",
                         "the re-plan must carry the goal's text")
        self.assertEqual(kwargs.get("goal_id"), "g-1")

    def test_a_script_that_reports_a_wait_is_never_yielded(self):
        # PTC step 4, TEST 12:28Z: a script returning
        # `{"done": false, "reason": "waiting for night"}` dispatched nothing
        # every tick, so the idle bound discarded it exactly when its
        # condition was about to arrive -- converting the one case the
        # framework exists for into trial 4.2's failure.
        #
        # KILLS: counting a REPORTED wait as idleness. The bound is for a
        # script that says nothing at all; a wait that reports is working.
        # The setup must not set `_script_hold`: a player goal holds the
        # script and returns SCRIPT_HELD before the tick runs, so a fixture
        # with a hold never reaches the idle branch and would assert nothing.
        # `_idle_tick` binds the script the way production does.
        self._idle_tick()
        self.a._script_hold = None
        self.a._result_slot = self.agent_mod.ResultSlot()
        self.a._active_goal_id = "g-1"
        self.a._goal_text = "keep mining"

        class WaitStub:
            last_result = {"text": '{"done": false, "reason": "waiting"}',
                           "truncated": False}
            last_task = None

            def tick(_self):
                return (True, [], [], "ok")

        self.a._script_tick = WaitStub()
        for _ in range(self.agent_mod.SCRIPT_IDLE_MAX * 3):
            self.a._run_script_tick()
        self.assertEqual(
            self.a._run_orchestrator.call_count, 0,
            "a script reporting a wait must never be yielded, however long "
            "the wait lasts")

    def test_a_dispatching_tick_resets_the_idle_run(self):
        # The bound counts CONSECUTIVE idle ticks. A script that acts every few
        # ticks -- the normal shape for one polling a long walk -- is not a hung
        # wait, and must never be yielded for it.
        self._idle_tick()
        bound = self.agent_mod.SCRIPT_IDLE_MAX
        for _ in range(bound - 1):
            self.a._run_script_tick()
        # One dispatching tick, then the run starts over.
        self._with_tick((True, [{"kind": "STORE_ALL"}], [{"seq": 1}], "ok"))
        self.a._l3_orchestrator_dispatch = mock.Mock(
            return_value="COMPLETED STORE_ALL {'stored': 1}")
        self.a._run_script_tick()
        self._idle_tick()
        for _ in range(bound - 1):
            self.a._run_script_tick()
        self.assertEqual(
            self.a._run_orchestrator.call_count, 0,
            "a single dispatch must reset the idle run, not accumulate across it")

    def test_a_dispatching_tick_resets_the_directive_run(self):
        # A script issuing a directive every tick is making progress, so an
        # ACTIVE status carried over from the previous tick is a NEW wait, not
        # the continuation of the one being bounded. Without the reset it would
        # accrue to the bound across a productive run and yield a working goal.
        bound = self.agent_mod.SCRIPT_DIRECTIVE_MAX_TICKS
        self.a._script_active_run = bound - 1
        self._with_tick((True, [{"kind": "STORE_ALL"}], [{"seq": 1}], "ok"),
                        last_task=self._task("ACTIVE"))
        self.a._l3_orchestrator_dispatch = mock.Mock(
            return_value="COMPLETED STORE_ALL {'stored': 1}")
        self.a._run_script_tick()
        self.assertEqual(self.a._script_active_run, 0,
                         "a dispatch starts a new wait, it does not resume one")
        self.assertEqual(self.a._run_orchestrator.call_count, 0)

    def test_the_idle_yield_names_the_bound_and_the_goal(self):
        self._idle_tick()
        with mock.patch("builtins.print") as p:
            for _ in range(self.agent_mod.SCRIPT_IDLE_MAX):
                self.a._run_script_tick()
        printed = " ".join(str(c.args[0]) for c in p.call_args_list if c.args)
        self.assertIn("idle", printed)
        self.assertIn(str(self.agent_mod.SCRIPT_IDLE_MAX), printed,
                      "the log must name the bound that fired")

    def _idle_tick(self, last_task=None):
        """A tick where the script ran, handled it, and proposed no actions."""
        self._with_tick((True, [], [], "ok"), last_task=last_task)

    @staticmethod
    def _task(status, directive_type="GOTO"):
        return {"directive": {"id": 7, "type": directive_type, "status": status}}

    def test_the_bound_is_per_type_so_a_combat_is_not_cut_mid_fight(self):
        # COMBAT defaults to 6000 ticks (CombatBehavior.DEFAULT_DURATION), so a
        # flat 3000 bound yielded a working fight halfway through -- the false
        # positive the idle guard exists to avoid. The bound now comes from
        # SCRIPT_DIRECTIVE_MAX_BY_TYPE.
        mod = self.agent_mod
        self.assertGreaterEqual(mod._directive_max_ticks("COMBAT"), 6000,
                                "a default COMBAT must be able to finish")
        self.assertLess(mod._directive_max_ticks("FOLLOW"),
                        mod._directive_max_ticks("COMBAT"),
                        "FOLLOW has no legitimate long run; COMBAT does")
        self.assertEqual(mod._directive_max_ticks("NEVER_HEARD_OF_IT"),
                         mod.SCRIPT_DIRECTIVE_MAX_TICKS,
                         "an unlisted type must be bounded LOOSELY, not unbounded")

    def test_a_combat_running_past_the_follow_bound_is_not_yielded(self):
        # Seeded from a LITERAL, not from _directive_max_ticks("COMBAT"). Seeding
        # from the same symbol the code reads makes the constant cancel, so the
        # test passes whatever the bound is (reviewer, 2026-11-22 04:56Z: their
        # SCRIPT_IDLE_MAX=500 survived on that mistake). 4000 is past a flat
        # FOLLOW-sized 3000 and short of COMBAT's 9000, so only a per-type bound
        # keeps counting here.
        self.a._script_active_run = 4000
        with mock.patch("builtins.print") as printed:
            # _run_script_tick() directly, as the bound test above does:
            # _idle_tick() reroutes through the idle/suppression path and never
            # reaches the in-progress branch, so it would pass vacuously.
            self._with_tick((True, [], [], "ok"), last_task=self._task("ACTIVE", "COMBAT"))
            self.a._run_script_tick()
        self.assertEqual(self.a._plan_steps, ["mine something"], "a long fight keeps its plan")
        self.assertNotIn("not yielding", str(printed.call_args_list))

    def test_a_directive_active_past_its_own_bound_yields_the_goal(self):
        # NC-1 (reviewer, 2026-11-22 04:58Z): a behaviour with no terminal exit
        # keeps status ACTIVE, so the in-progress gate reset the idle run on
        # every tick and the goal was held for the whole duration of that
        # directive. Read from control flow, not measured: the 5000-tick figure
        # originally quoted here came from a harness that raised TypeError on
        # entry (reviewer correction, 2026-11-22 05:06Z).
        # Seeded NONZERO so a reset and a no-op are distinguishable
        # (reviewer, 2026-11-22 04:56Z: my probe could not tell them apart).
        self.a._script_active_run = 2
        self._idle_tick(last_task=self._task("ACTIVE"))
        with mock.patch("builtins.print") as p:
            for _ in range(self.agent_mod.SCRIPT_DIRECTIVE_MAX_TICKS):
                self.a._run_script_tick()
        self.assertEqual(self.a._run_orchestrator.call_count, 1,
                         "a permanently ACTIVE directive must yield the goal")
        self.assertEqual(self.a._plan_steps, [],
                         "yielding drops the stale step list for a re-plan")
        printed = " ".join(str(c.args[0]) for c in p.call_args_list if c.args)
        self.assertIn("no terminal result", printed)
        self.assertIn(str(self.agent_mod.SCRIPT_DIRECTIVE_MAX_TICKS), printed)

    def test_a_directive_below_its_bound_does_not_yield(self):
        # The other direction: the bound must not fire early, or a working walk
        # is torn down on a timer -- the defect the in-progress gate fixed.
        self.a._script_active_run = 0
        self._idle_tick(last_task=self._task("ACTIVE"))
        for _ in range(self.agent_mod.SCRIPT_DIRECTIVE_MAX_TICKS - 1):
            self.a._run_script_tick()
        self.assertEqual(self.a._run_orchestrator.call_count, 0,
                         "one tick short of the bound must not yield")
        self.assertEqual(self.a._plan_steps, ["mine something"])
        self.assertEqual(self.a._script_active_run,
                         self.agent_mod.SCRIPT_DIRECTIVE_MAX_TICKS - 1)

    def test_the_directive_bound_is_consecutive_not_cumulative(self):
        # A COMPLETED tick between ACTIVE runs means the directive finished;
        # the next one is a NEW wait and must start from zero. Otherwise a
        # script issuing many short walks would accrue to the bound and yield
        # a goal it is making progress on.
        self.a._script_active_run = self.agent_mod.SCRIPT_DIRECTIVE_MAX_TICKS - 1
        self._idle_tick(last_task=self._task("COMPLETED"))
        self.a._run_script_tick()
        self.assertEqual(self.a._script_active_run, 0,
                         "a finished directive ends the consecutive run")
        self._idle_tick(last_task=self._task("ACTIVE"))
        self.a._run_script_tick()
        self.assertEqual(self.a._run_orchestrator.call_count, 0,
                         "the run must restart, not resume at the bound")
        self.assertEqual(self.a._script_active_run, 1)

    def test_the_directive_bound_outlasts_a_gotos_own_limit(self):
        # GOTO bounds itself at 600 ticks (GotoBehavior.java:37). If the agent's
        # bound were at or below that, a legitimate long walk would be torn down
        # by the very guard meant to protect it.
        self.assertGreater(self.agent_mod.SCRIPT_DIRECTIVE_MAX_TICKS, 600,
                           "the agent bound must sit above GOTO's own MAX_TICKS")

    def test_a_goal_less_bot_does_not_yield_and_keeps_its_plan(self):
        # Reviewer F-1 (2026-11-22 04:48Z): driven with no goal set, the idle
        # guard yielded every SCRIPT_IDLE_MAX ticks forever, cleared a live
        # plan, and logged "while its goal was unfinished" about a goal that
        # never existed. Reachable: a bindings.json script survives unbinding
        # by design and `_script_hold` only clears when the goal ends.
        self.a._active_goal_id = ""
        self.a._active_goal_text = ""
        self.a._script_hold = None
        self.a._plan_instruction = ""
        self.a._plan_steps = ["mine something"]
        self._idle_tick()
        with mock.patch("builtins.print") as p:
            for _ in range(self.agent_mod.SCRIPT_IDLE_MAX * 4):
                self.a._run_script_tick()
        self.assertEqual(self.a._run_orchestrator.call_count, 0,
                         "a bot with no goal has nothing to yield")
        self.assertEqual(self.a._plan_steps, ["mine something"],
                         "a goal-less idle tick must not clear the live plan")
        self.assertIsNotNone(self.a._planner_script,
                             "a goal-less idle tick must not unbind the script")
        self.assertEqual(
            getattr(self.a, "_script_idle_run", 0), 0,
            "a goal-less tick must not be COUNTED: climbing to the bound and "
            "resetting is an unbounded repeat of its own")
        printed = " ".join(str(c.args[0]) for c in p.call_args_list if c.args)
        self.assertNotIn("while its goal was unfinished", printed,
                         "the log must not name a goal the bot never had")
        self.assertNotIn("not yielding", printed,
                         "a goal-less bot must not reach the yield path at all")

    def test_the_yield_refuses_a_goal_less_bot_at_its_own_seam(self):
        # The idle path returns before the counter, so it never reaches
        # `_yield_script_to_planner`. The SPIN caller does, and can arrive
        # goal-less for the same reasons (a bindings.json script survives
        # unbinding; `_script_hold` outlives the goal). The reviewer drove this
        # at 7c92a43 as their own evidence rather than as coverage; this pins
        # it (reviewer, 2026-11-22 04:56Z).
        self.a._active_goal_id = ""
        self.a._active_goal_text = ""
        self.a._script_hold = None
        self.a._plan_instruction = ""
        self.a._plan_steps = ["mine something"]
        self.a._script_idle_run = 3
        with mock.patch("builtins.print") as p:
            self.a._yield_script_to_planner("spin: repeated completed MINE")
        self.assertEqual(self.a._run_orchestrator.call_count, 0,
                         "a goal-less bot has nothing to hand back")
        self.assertEqual(self.a._plan_steps, ["mine something"],
                         "the refusal must not clear the live plan")
        self.assertEqual(self.a._plan_step_idx, 0)
        self.assertIsNotNone(self.a._planner_script,
                             "the refusal must not unbind the script")
        self.assertEqual(self.a._script_idle_run, 0,
                         "the refusal must reset the idle run")
        printed = " ".join(str(c.args[0]) for c in p.call_args_list if c.args)
        self.assertIn("no active goal", printed)
        self.assertNotIn("unfinished", printed,
                         "a goal-less yield must not claim a goal was unfinished")

    def test_a_running_directive_is_not_idle(self):
        # A script polling a long GOTO dispatches nothing on every tick of the
        # walk. Counting those yields the goal mid-walk -- replacing the wait
        # the script wants with a re-plan it does not.
        self._idle_tick(last_task=self._task("ACTIVE"))
        for _ in range(self.agent_mod.SCRIPT_IDLE_MAX * 4):
            self.a._run_script_tick()
        self.assertEqual(self.a._run_orchestrator.call_count, 0,
                         "a directive in progress must never reach the bound")
        self.assertEqual(self.a._plan_steps, ["mine something"],
                         "a walk in progress must not clear the plan")

    def test_a_completed_directive_is_not_in_progress(self):
        # ACTIVE is work in flight; COMPLETED is a result to read. A script
        # waiting on a finished directive that dispatches nothing IS idle, and
        # must still yield -- the trial 4.2 retry shape.
        self._idle_tick(last_task=self._task("COMPLETED"))
        for _ in range(self.agent_mod.SCRIPT_IDLE_MAX):
            self.a._run_script_tick()
        self.assertEqual(self.a._run_orchestrator.call_count, 1,
                         "a completed-but-unread directive must not suppress the bound")

    def test_a_goal_less_run_is_not_inherited_by_a_new_goal(self):
        self.a._active_goal_id = ""
        self.a._active_goal_text = ""
        self.a._script_hold = None
        self.a._plan_instruction = ""
        self._idle_tick()
        for _ in range(self.agent_mod.SCRIPT_IDLE_MAX * 2):
            self.a._run_script_tick()
        self.assertEqual(
            getattr(self.a, "_script_idle_run", 0), 0,
            "a goal-less bot must not accumulate a run it hands to the next goal")

    def test_a_hand_written_binding_is_never_unbound_by_a_refusal(self):
        # A hand-written script comes from bindings.json, not _planner_script.
        # Unbinding a human's deployment because one tick refused everything
        # would undo a deliberate choice the planner may not overwrite (2.7).
        self.a._planner_script = None
        self.a._l3_orchestrator_dispatch = mock.Mock(
            return_value="FAILED UNKNOWN_KIND no such kind")
        self._with_tick((True, [{"kind": "UNKNOWN_KIND"}],
                         [{"seq": 1, "error": "unknown kind"}], "ok"))
        with mock.patch("builtins.print") as p:
            self.a._run_script_tick()
        printed = " ".join(str(c.args[0]) for c in p.call_args_list if c.args)
        self.assertIn("no planner script to unbind", printed,
                      "the tick did not take the hand-written path at all")


class IdleInFlightDoesNotTakeThePassTest(unittest.TestCase):
    """Task 4c: an ACTIVE IDLE is waiting, not work in flight.

    r9s1 (image c11a9e3) bound its script, dispatched one IDLE, and was then
    never evaluated again. The mechanism turned out to be the dispatch blocking
    on a directive that never completes (the r10s1 finding), not the 9000-tick
    default this class originally named; the predicate these tests pin is still
    right, and still needed: an IDLE that has been sent and is ACTIVE must not
    own the pass.
    """

    def setUp(self):
        agent_mod = _agent_module()
        self.agent_mod = agent_mod
        self.a = agent_mod.BotRunner.__new__(agent_mod.BotRunner)
        self.a._lock = threading.Lock()
        self.a.name = "Scout"
        self.a.profile = {}
        self.a._script_tick = None
        self.a._script_say_guard = agent_mod.ScriptSayGuard()
        self.a._script_loaded = True
        self.a._l3_orchestrator_dispatch = mock.Mock(return_value="IGNORED")
        self.a._run_directive = mock.Mock(return_value={"success": True})
        self.a._planner_script = "while (true) { api.idle(); }"
        self.a._plan_steps = ["survive the night"]
        self.a._plan_step_idx = 0
        self.a._plan_instruction = "survive the night"
        self.a._script_hold = None
        self.a._active_goal_id = "g-1"
        self.a._active_goal_text = "survive the night"
        self.a._replan_goal_id = ""
        self.a._replan_attempts = 0
        self.a._run_orchestrator = mock.Mock()

    @staticmethod
    def _task(status, directive_type="GOTO"):
        return {"directive": {"id": 7, "type": directive_type, "status": status}}

    def _with_tick(self, tick_result, last_task=None):
        class Stub:
            def tick(_self):
                return tick_result
        self.a._script_tick = Stub()
        self.a._script_tick.last_task = last_task

    def test_an_active_idle_is_not_a_directive_in_progress(self):
        # The predicate itself, in both directions. This is the gate every
        # later assertion leans on, so it is asserted directly rather than
        # only through a downstream effect.
        st = self.a._script_tick = type("S", (), {})()
        st.last_task = self._task("ACTIVE", "IDLE")
        self.assertFalse(self.a._directive_in_progress(st),
                         "an ACTIVE IDLE is waiting, not work in flight")
        st.last_task = self._task("ACTIVE", "GOTO")
        self.assertTrue(self.a._directive_in_progress(st),
                        "real work in flight still owns the pass")
        st.last_task = self._task("COMPLETED", "GOTO")
        self.assertFalse(self.a._directive_in_progress(st))

    def test_the_r9s1_shape_does_not_hold_the_goal_for_9000_ticks(self):
        # r9s1: done:false reported in the same tick as an IDLE dispatch, then
        # no further script call until the trial timed out. With IDLE no longer
        # counted as work, the ACTIVE run cannot accrue while only an IDLE
        # stands, so the goal is not yielded under the 9000 default.
        bound = self.agent_mod.SCRIPT_DIRECTIVE_MAX_TICKS
        self.a._script_active_run = bound - 1
        self._with_tick((True, [], [], "ok"),
                        last_task=self._task("ACTIVE", "IDLE"))
        self.a._run_script_tick()
        self.assertEqual(
            self.a._script_active_run, 0,
            "an IDLE in flight must not accrue the active-directive run")
        self.assertEqual(self.a._run_orchestrator.call_count, 0,
                         "the goal must not be yielded while only an IDLE stands")

    def test_a_real_work_directive_still_blocks_the_script(self):
        # The requirement's other half: only IDLE changed. A GOTO in flight
        # still keeps the pass and still accrues its own bound.
        bound = self.agent_mod.SCRIPT_DIRECTIVE_MAX_TICKS
        self.a._script_active_run = 4000
        self._with_tick((True, [], [], "ok"),
                        last_task=self._task("ACTIVE", "GOTO"))
        self.a._run_script_tick()
        self.assertEqual(
            self.a._script_active_run, 4001,
            "a real work directive still owns the pass and its own bound")

    def test_a_repeated_idle_is_bounded_by_the_goal_deadline_not_a_new_timer(self):
        # No IDLE-specific timer was invented: IDLE stays absent from the
        # per-type table, so nothing here has a shorter bound than before.
        self.assertNotIn(
            "IDLE", self.agent_mod.SCRIPT_DIRECTIVE_MAX_BY_TYPE,
            "no IDLE-specific bound may be added to reach the deadline")
        self.assertEqual(
            self.agent_mod._directive_max_ticks("IDLE"),
            self.agent_mod.SCRIPT_DIRECTIVE_MAX_TICKS)


class BindingsTest(unittest.TestCase):
    """The bot-to-script map, tested against a real file on disk.

    Every test here writes an actual bindings.json into a temp SCRIPTS_DIR and
    lets the real `_bound_script_path` read it. That is deliberate: the first
    version of the script path set `_script_tick` directly in setUp, so a mutant
    that bound EVERY bot to scout.js survived the whole suite -- nothing ever
    exercised the lookup. A test that constructs the object under test cannot
    fail on the question of whether the object is found.
    """

    def setUp(self):
        agent_mod = _agent_module()
        self.agent_mod = agent_mod
        self.tmp = tempfile.mkdtemp()
        self.env = mock.patch.dict(os.environ, {"SCRIPTS_DIR": self.tmp})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.addCleanup(shutil.rmtree, self.tmp, True)
        (open(os.path.join(self.tmp, "scout.js"), "w", encoding="utf-8")
         .write("// scout\n"))

    def _runner(self, name):
        a = self.agent_mod.BotRunner.__new__(self.agent_mod.BotRunner)
        # __init__ never ran, so supply the guard it would have created.
        a._script_say_guard = self.agent_mod.ScriptSayGuard()
        a._lock = threading.Lock()
        a.name = name
        a.profile = {}
        a._script_tick = None
        a._script_loaded = False
        return a

    def _bind(self, mapping):
        with open(os.path.join(self.tmp, "bindings.json"), "w",
                  encoding="utf-8") as f:
            json.dump(mapping, f)

    def test_a_bound_bot_gets_its_script(self):
        self._bind({"Scout": "scout.js"})
        path = self._runner("Scout")._bound_script_path()
        self.assertEqual(path, os.path.join(self.tmp, "scout.js"))

    def test_an_unbound_bot_gets_no_script(self):
        # This is the assertion the surviving mutant walked through: with
        # {"Scout": ...} in the map, Miner must still resolve to nothing.
        self._bind({"Scout": "scout.js"})
        self.assertIsNone(self._runner("Miner")._bound_script_path())

    def test_no_bindings_file_means_no_script(self):
        self.assertIsNone(self._runner("Scout")._bound_script_path())

    def test_the_module_level_door_agrees_with_the_method_in_every_state(self):
        """`self.agent_mod.bound_script_path(name)` must answer exactly what the tick asks.

        Review 2026-11-11: the run plan told an operator to run
        `python3 -c 'import agent; print(agent._bound_script_path("Scout"))'`.
        That raises AttributeError -- the resolver is an instance method -- at
        the one point in the run that separates an inert deployment from one
        quietly running the wrong file, so a typo there costs a live judgement
        call about whether the feature or the command broke.

        The risk of adding a module-level door is that it becomes a second
        implementation that drifts from the first. So this asserts agreement
        across the states rather than testing the wrapper in isolation.

        Review 2026-11-11 F: the first version of this claimed four states were
        enough to catch a reimplementation, and that claim was false. A
        faithful copy of the happy path agrees on bound / unbound / no-file /
        C1. The resolver also has four GUARDS -- traversal, a non-dict bindings
        file, a non-str binding, an empty string -- and a reimplementation that
        dropped any of them agreed on all four of those states. Green tests
        asserting a property they cannot test are worse than absent ones: they
        are what stops the next person checking. The guard states below are
        constructed so that dropping a guard diverges here.
        """
        # 1. bound
        self._bind({"Scout": "scout.js"})
        self.assertEqual(self.agent_mod.bound_script_path("Scout"),
                         self._runner("Scout")._bound_script_path())
        self.assertTrue(self.agent_mod.bound_script_path("Scout").endswith("scout.js"))

        # 2. in the file but not in the map
        self.assertEqual(self.agent_mod.bound_script_path("Miner"),
                         self._runner("Miner")._bound_script_path())
        self.assertIsNone(self.agent_mod.bound_script_path("Miner"))

        # 3. no bindings file at all
        os.unlink(os.path.join(self.tmp, "bindings.json"))
        self.assertEqual(self.agent_mod.bound_script_path("Scout"),
                         self._runner("Scout")._bound_script_path())
        self.assertIsNone(self.agent_mod.bound_script_path("Scout"))

        # 4. the C1 refusal: SCRIPTS_DIR unset, a baked map present. Both must
        # refuse rather than read the image's copy.
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("SCRIPTS_DIR", None)
            baked = os.path.join(os.path.dirname(self.agent_mod.__file__), "scripts")
            if os.path.isdir(baked):
                self.assertIsNone(self.agent_mod.bound_script_path("Scout"))
            self.assertEqual(self.agent_mod.bound_script_path("Scout"),
                             self._runner("Scout")._bound_script_path())

    def test_the_door_agrees_on_the_states_the_guards_exist_for(self):
        """The four guard states, which is where a reimplementation diverges.

        Each row here is a value the resolver explicitly refuses. A wrapper
        that reimplemented the happy path without one of these guards would
        return a path where the method returns None -- and would pass every
        state in the test above. This test is the control that makes that
        claim (in the docstring above) true rather than decorative.
        """
        cases = [
            # (label, bindings object, bot name)
            ("traversal", {"Scout": "../../etc/passwd"}, "Scout"),
            ("absolute-ish", {"Scout": "/etc/passwd"}, "Scout"),
            ("dotfile", {"Scout": ".hidden.js"}, "Scout"),
            ("non-str binding", {"Scout": 42}, "Scout"),
            ("empty binding", {"Scout": ""}, "Scout"),
        ]
        for label, bindings, bot in cases:
            with self.subTest(label=label):
                self._bind(bindings)
                door = self.agent_mod.bound_script_path(bot)
                method = self._runner(bot)._bound_script_path()
                self.assertEqual(
                    door, method,
                    f"{label}: door and method disagree ({door!r} vs {method!r})")
                self.assertIsNone(
                    door, f"{label}: both must refuse, got {door!r}")

        # A bindings file that is not an object at all: a JSON array.
        with open(os.path.join(self.tmp, "bindings.json"), "w") as f:
            json.dump(["Scout", "scout.js"], f)
        self.assertEqual(self.agent_mod.bound_script_path("Scout"),
                         self._runner("Scout")._bound_script_path())
        self.assertIsNone(self.agent_mod.bound_script_path("Scout"))

        # And a syntactically invalid file, which takes the ValueError arm.
        with open(os.path.join(self.tmp, "bindings.json"), "w") as f:
            f.write("{not json")
        self.assertEqual(self.agent_mod.bound_script_path("Scout"),
                         self._runner("Scout")._bound_script_path())
        self.assertIsNone(self.agent_mod.bound_script_path("Scout"))

    def test_unset_scripts_dir_does_not_fall_back_to_the_image_copy(self):
        """SCRIPTS_DIR unset must disable script mode, and say so.

        Review 2026-11-11 C1. Before this, the resolver fell back to
        `dirname(__file__)/scripts` -- the copy baked into the image. Measured
        on TEST: with the env unset, Scout bound the image's bindings.json and
        every log line read normal, so a pod whose ConfigMap mount had failed
        ran a stale script that looked healthy. That is the one configuration
        where the failure hides, so it gets its own test rather than a comment.

        The image no longer carries scripts/ (Dockerfile), but the guard is what
        makes the removal durable: a future COPY that reintroduces the file
        fails here instead of at 3am on TEST.
        """
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("SCRIPTS_DIR", None)
            with mock.patch.object(self.agent_mod, "__file__",
                                   os.path.join(self.tmp, "agent.py")):
                # Plant exactly what the image used to bake in.
                baked = os.path.join(self.tmp, "scripts")
                os.makedirs(baked, exist_ok=True)
                with open(os.path.join(baked, "bindings.json"), "w",
                          encoding="utf-8") as f:
                    json.dump({"Scout": "scout.js"}, f)
                with open(os.path.join(baked, "scout.js"), "w",
                          encoding="utf-8") as f:
                    f.write("// stale\n")
                with mock.patch("builtins.print") as p:
                    path = self._runner("Scout")._bound_script_path()
        self.assertIsNone(
            path, "with SCRIPTS_DIR unset the baked-in map must not bind")
        printed = " ".join(str(c.args[0]) for c in p.call_args_list if c.args)
        self.assertIn("SCRIPTS_DIR is not set", printed,
                      "declining the fallback must be loud, not silent")

    def test_a_malformed_bindings_file_is_logged_and_ignored(self):
        with open(os.path.join(self.tmp, "bindings.json"), "w",
                  encoding="utf-8") as f:
            f.write("{not json")
        with mock.patch("builtins.print") as p:
            self.assertIsNone(self._runner("Scout")._bound_script_path())
        printed = " ".join(str(c.args[0]) for c in p.call_args_list if c.args)
        self.assertIn("cannot read", printed,
                      "a broken bindings file must not be silent")

    def test_a_binding_may_not_escape_the_scripts_dir(self):
        self._bind({"Scout": "../../etc/passwd"})
        with mock.patch("builtins.print") as p:
            self.assertIsNone(self._runner("Scout")._bound_script_path())
        printed = " ".join(str(c.args[0]) for c in p.call_args_list if c.args)
        self.assertIn("bad binding", printed)

    def test_the_full_path_reads_the_bound_file(self):
        # End to end through the real loader: binds Scout, then confirms the
        # tick was built with scout.js's text. A break anywhere in lookup ->
        # open -> ScriptTick shows up here.
        self._bind({"Scout": "scout.js"})
        a = self._runner("Scout")
        a.api = mock.Mock()
        tick = a._get_script_tick()
        self.assertIsNotNone(tick)
        self.assertEqual(tick._source, "// scout\n")


class ScriptObservabilityTest(unittest.TestCase):
    """M3-1c: the script's own logs and its idle outcome must reach the log.

    These go through the REAL ScriptTick with a fake transport that returns the
    runner's actual wire shape (`src/main.js:145-156`), not a hand-built tuple.
    The M3-1b lesson was that a fixture which feeds the consumer directly proves
    nothing about the producer; a stub tick returning a bare tuple would have
    passed over the missing `logs` relay because the stub never had logs.
    """

    def setUp(self):
        agent_mod = _agent_module()
        self.agent_mod = agent_mod
        self.a = agent_mod.BotRunner.__new__(agent_mod.BotRunner)
        # __init__ never ran, so supply the lock the bind/tick path holds.
        # A real lock, not a Mock: the atomicity tests depend on it.
        self.a._lock = threading.Lock()
        self.a.name = "Scout"
        self.a.profile = {}
        # __init__ never ran, so supply the guard it would have created.
        # Real, not a Mock: the dedupe tests depend on its actual window.
        self.a._script_say_guard = agent_mod.ScriptSayGuard()
        self.a._l3_orchestrator_dispatch = mock.Mock(
            return_value="COMPLETED STORE_ALL {'stored': 1}")

    def _real_tick(self, payload):
        """One real ScriptTick whose runner answers `payload`."""
        import script_tick

        def _post(path, data=None, **kw):
            return payload

        st = script_tick.ScriptTick(_Any(), "Scout", "api.log('hi')", post=_post)
        self.a._script_tick = st
        self.a._script_loaded = True
        return st

    def _wire(self, **over):
        """The runner's documented tick response shape, from src/main.js."""
        base = {"contract_version": 1, "status": "ok", "script_revision": "r",
                "actions": [], "cpu_ms": 1, "wall_ms": 2, "host_calls": 0,
                "heap_peak_bytes": 0, "memory_out": None, "logs": [],
                "logs_dropped": 0, "cold": False}
        base.update(over)
        return base

    def test_a_script_log_line_reaches_the_agent_log(self):
        self._real_tick(self._wire(logs=["hi from scout"]))
        with mock.patch("builtins.print") as p:
            self.a._run_script_tick()
        out = " ".join(str(c) for c in p.call_args_list)
        self.assertIn("[Scout/script] log: hi from scout", out,
                      "the runner returned a log line and the agent dropped it")

    def test_no_logs_prints_no_log_lines(self):
        # The control: a quiet script must not look like a script whose lines
        # were swallowed. Without this, the test above could pass on any
        # unconditional print.
        self._real_tick(self._wire(logs=[]))
        with mock.patch("builtins.print") as p:
            self.a._run_script_tick()
        out = " ".join(str(c) for c in p.call_args_list)
        self.assertNotIn("log: ", out.replace("idle:", ""))

    def test_runner_drops_are_stated(self):
        self._real_tick(self._wire(logs=["a"], logs_dropped=7))
        with mock.patch("builtins.print") as p:
            self.a._run_script_tick()
        out = " ".join(str(c) for c in p.call_args_list)
        self.assertIn("runner dropped 7 line(s)", out)

    def test_the_display_cap_reports_what_it_hid(self):
        self._real_tick(self._wire(logs=["l%d" % i for i in range(9)]))
        with mock.patch("builtins.print") as p:
            self.a._run_script_tick()
        out = " ".join(str(c) for c in p.call_args_list)
        self.assertIn("(+4 more lines this tick", out,
                      "9 lines returned, cap 5, so 4 must be reported hidden")

    # ── a thrown tick's carried result ──────────────────────────────────
    # The runner sends `result` on its error branch (agent-script-runner
    # src/main.js:250-255) because a script can call api.result(v) and then
    # throw LATER in the same tick. Driven through a REAL status:error payload
    # and the real ScriptTick, not a hand-built `ok` field: the earlier tests
    # for this requirement both seeded `ok` directly, so neither exercised the
    # producer, and the whole carried-result path was dead while they passed.
    #
    # The failure they hid: the throw happens before the script sets `done`,
    # so the carried result has no verdict, `result_verdict` returns None, and
    # the trigger mapper reads None as "done". A script that threw told the
    # player the work was finished and closed the goal (reviewer, 05:26Z).

    def _error_tick_carrying(self, text):
        """A real error tick whose script reported `text` before throwing."""
        import script_client

        payload = {
            "contract_version": 1, "status": "error",
            "error_class": "script_error", "message": "TypeError: boom",
            "script_revision": "r", "cpu_ms": 1, "wall_ms": 2,
            "host_calls": 0, "heap_peak_bytes": 0,
            "result": {"text": text, "truncated": False},
        }
        self._real_tick(payload)
        # Prove the fixture is the shape production sees, rather than
        # whatever the parser happens to accept: the transport branch under
        # test is the one that carries a result on a failed state.
        parsed = script_client.call_runner(
            None, {}, post=lambda _p, _d=None, **_kw: payload)
        self.assertTrue(parsed.failed,
                        "fixture is not a failed tick; the test would prove "
                        "nothing about the error branch")
        self.assertEqual(parsed.result, payload["result"],
                         "the parser dropped the carried result, so the "
                         "error branch never has one to hold")

    def test_a_thrown_ticks_result_does_not_close_the_goal_as_done(self):
        # KILLS: treating a no-verdict result as `done`. The carried report is
        # a partial scan; the tick threw. Closing the goal on it tells the
        # player the work finished, which is the lead's 05:15Z report.
        self._error_tick_carrying("partial scan, 3 blocks")
        self.a._active_goal_id = "goal-A"
        self.a._result_slot = self.agent_mod.ResultSlot()
        with mock.patch("builtins.print"):
            self.a._run_script_tick()
        self.assertTrue(self.a._result_slot.has_pending(),
                        "the thrown tick's carried result was dropped")
        _, _, trigger = self.a._result_slot.peek()
        self.assertEqual(trigger, "error",
                         "a tick that threw must not store a `done` trigger")

    def test_a_thrown_ticks_result_reaches_the_planner_not_the_closer(self):
        # The consequence the trigger exists for: re-plan, do not close.
        self._error_tick_carrying("partial scan, 3 blocks")
        self.a._active_goal_id = "goal-A"
        self.a._result_slot = self.agent_mod.ResultSlot()
        self.a._plan_steps = []
        with mock.patch("builtins.print"):
            self.a._run_script_tick()
        with mock.patch.object(self.a, "_plan_with_result") as pl, \
             mock.patch.object(self.a, "_close_result_goal") as close, \
             mock.patch("api.chat") as chat, \
             mock.patch.object(self.a, "_plan_steps", []):
            self.a._maybe_plan_on_result()
        self.assertEqual(pl.call_count, 1,
                         "a throw-tick's result must reach the planner")
        self.assertEqual(close.call_count, 0,
                         "a throw-tick's result must not close the goal")
        self.assertEqual(chat.call_count, 0,
                         "a throw-tick's result must not tell the player "
                         "it succeeded")
        self.assertEqual(self.a._active_goal_id, "goal-A",
                         "the goal must stay open so it can be re-planned")

    def test_a_carried_result_with_done_true_still_counts_as_failure(self):
        # The status is the verdict on a throwing tick. A script that set
        # `done: true` and THEN threw did not finish: the throw is the last
        # thing that happened, and reading the earlier flag as success is how
        # a crashed script reports "done". The status wins.
        self._error_tick_carrying('{"done": true, "found": 3}')
        self.a._active_goal_id = "goal-A"
        self.a._result_slot = self.agent_mod.ResultSlot()
        with mock.patch("builtins.print"):
            self.a._run_script_tick()
        _, _, trigger = self.a._result_slot.peek()
        self.assertEqual(trigger, "error",
                         "a throw ends the tick, so status:error must beat "
                         "the script's own done:true")

    def test_a_transport_failure_with_no_result_holds_nothing(self):
        # The control for the test above: a refusal or timeout carries no
        # result at all, so there must be no phantom report in the slot. This
        # is what makes "hold the carried result" narrow rather than "hold
        # something whenever the runner was unhappy".
        self._real_tick({
            "contract_version": 1, "status": "error",
            "error_class": "script_error", "message": "TypeError: boom",
            "script_revision": "r",
        })
        self.a._active_goal_id = "goal-A"
        self.a._result_slot = self.agent_mod.ResultSlot()
        with mock.patch("builtins.print"):
            self.a._run_script_tick()
        self.assertFalse(self.a._result_slot.has_pending(),
                         "an error tick that reported nothing must hold "
                         "nothing")

    def test_a_carried_null_report_holds_nothing(self):
        # api.result(null) throws: the runner sends {"text": null}, which
        # binding.js:257-262 says is the SAME case as "not reportable at all",
        # and cap_result reports both as (None, False). The parser gate accepts
        # the payload because the "text" key is present -- so the call site is
        # the only place that can tell them apart, and str()-ing the value
        # first turned it into the four-character string "None": a phantom
        # report the planner would read as the bot's own words. Pinned here
        # because test_script_tick pins the callee's half and neither is a
        # substitute for the other.
        self._error_tick_carrying(None)
        self.a._active_goal_id = "goal-A"
        self.a._result_slot = self.agent_mod.ResultSlot()
        with mock.patch("builtins.print"):
            self.a._run_script_tick()
        self.assertFalse(self.a._result_slot.has_pending(),
                         "a null report reached the slot; str(None) is not a "
                         "report the bot made")

    # ── say/send delivery ────────────────────────────────────────────────
    # Until 2026-11-20 22:21Z a script's api.say was refused at translation,
    # so a bot whose script chatted every minute never spoke. Routing them is
    # only half the repair; these pin that the AGENT actually delivers them,
    # through the planner's own functions rather than a second channel.

    def test_a_say_reaches_the_chat_path_the_planner_uses(self):
        self._real_tick(self._wire(actions=[{"seq": 1, "call": "say", "text": "hi"}]))
        with mock.patch("api.chat", return_value=True) as chat, \
             mock.patch("builtins.print"):
            self.a._run_script_tick()
        chat.assert_called_once_with("Scout", "hi")

    def test_a_send_reaches_the_inter_bot_path(self):
        self._real_tick(self._wire(actions=[
            {"seq": 2, "call": "send", "to": "S1", "msg": "yo"}]))
        with mock.patch.object(self.agent_mod.BotRunner, "send_bot_message",
                               return_value=True) as send, \
             mock.patch("builtins.print"):
            self.a._run_script_tick()
        send.assert_called_once_with("Scout", "S1", "yo")

    def test_a_send_to_a_bot_that_does_not_exist_is_not_counted(self):
        # send_bot_message returns False for an unknown bot. Counting that as
        # delivered would make a script talking to an offline bot look fine.
        self._real_tick(self._wire(actions=[
            {"seq": 3, "call": "send", "to": "ghost", "msg": "yo"}]))
        with mock.patch.object(self.agent_mod.BotRunner, "send_bot_message",
                               return_value=False), \
             mock.patch("builtins.print") as p:
            n, suppressed = self.a._deliver_script_deliveries(
                [{"seq": 3, "call": "send", "to": "ghost", "text": "yo"}])
        self.assertEqual(n, 0)
        self.assertEqual(suppressed, 0, "a send that never happened is not "
                                       "a suppression either")
        self.assertIn("not a running bot", " ".join(str(c) for c in p.call_args_list))

    def test_one_failing_delivery_does_not_stop_the_next(self):
        # A script must not kill the tick loop, and one unsendable say must
        # not swallow the say beside it.
        with mock.patch("api.chat", side_effect=[RuntimeError("network"), True]) as chat, \
             mock.patch("builtins.print") as p:
            n, suppressed = self.a._deliver_script_deliveries(
                [{"seq": 1, "call": "say", "text": "a"},
                 {"seq": 2, "call": "say", "text": "b"}])
        self.assertEqual(n, 1)
        self.assertEqual(suppressed, 0, "two different lines are not deduped")
        self.assertEqual(chat.call_count, 2)
        self.assertIn("delivery of say failed", " ".join(str(c) for c in p.call_args_list))

    def test_the_same_line_twice_is_delivered_once(self):
        # Change: script-say-dedupe, task 2.2. A script that repeats itself
        # must reach chat once, and the repeat must be counted SEPARATELY
        # from a delivery -- a single count cannot tell "said it" from "said
        # it already", which is the whole point of the change.
        # KILLS: consulting the guard but not counting suppressed; not
        # consulting the guard at all.
        with mock.patch("api.chat", return_value=True) as chat, \
             mock.patch("builtins.print"):
            delivered, suppressed = self.a._deliver_script_deliveries([
                {"seq": 1, "call": "say", "text": "all clear"},
                {"seq": 2, "call": "say", "text": "all clear"}])
        self.assertEqual(chat.call_count, 1, "the repeat reached chat")
        self.assertEqual((delivered, suppressed), (1, 1))

    def test_a_send_that_failed_does_not_open_a_window(self):
        # A send to a bot that is not running did not happen. If it recorded a
        # window anyway, the NEXT attempt to the same bot within 60 s would be
        # suppressed as a repeat of something never said.
        # KILLS: calling guard.deliver() before/regardless of the success check.
        with mock.patch.object(self.agent_mod.BotRunner, "send_bot_message",
                               return_value=False), \
             mock.patch("builtins.print"):
            self.a._deliver_script_deliveries(
                [{"seq": 1, "call": "send", "to": "ghost", "text": "yo"}])
        self.assertNotIn(
            ("send", "ghost", "yo"), self.a._script_say_guard._records,
            "a failed send opened a dedupe window for a line never delivered")

    def test_a_suppression_is_logged_once_per_window_not_once_per_tick(self):
        # The spec says at most one suppression line per key per window. A
        # script that repeats itself every tick would otherwise bury the log
        # in its own notices.
        # KILLS: logging on every suppressed call instead of on the first.
        self.a._script_say_guard.deliver("say", "all clear")
        with mock.patch("api.chat", return_value=True), \
             mock.patch("builtins.print") as p:
            for seq in range(1, 6):
                self.a._deliver_script_deliveries(
                    [{"seq": seq, "call": "say", "text": "all clear"}])
        suppression_lines = [c for c in p.call_args_list
                             if "suppressed a repeat" in str(c)]
        self.assertEqual(
            len(suppression_lines), 1,
            f"one window produced {len(suppression_lines)} suppression log "
            f"lines; the spec allows one")

    def test_a_suppressed_only_tick_is_still_handled(self):
        # Task 2.4. The spec says suppression is not a refusal: the script
        # produced output and did not fail. Driven through the REAL tick so
        # the handled flag comes from the production path, not from a value
        # the test set.
        # KILLS: treating "everything was suppressed" as "nothing happened",
        # which is the 2026-11-20 22:21Z fallback in a new costume.
        self.a._script_say_guard.deliver("say", "all clear")
        self._real_tick(self._wire(actions=[
            {"seq": 1, "call": "say", "text": "all clear"}]))
        with mock.patch("api.chat", return_value=True) as chat, \
             mock.patch("builtins.print"):
            result = self.a._run_script_tick()
        chat.assert_not_called()
        self.assertTrue(result, "a suppressed-only tick must count as handled")

    def test_a_real_dry_tick_does_not_touch_the_dedupe_memory(self):
        # Task 2.6, and the reviewer's constraint on it: this drives a REAL
        # dry tick carrying say records, so the records exist and only the
        # dry-tick clear can keep them out of the memory. A flag set by the
        # test would prove nothing about the production path.
        # KILLS: delivering from a dry tick; recording memory before deciding
        # to deliver; any path where a rehearsal opens a dedupe window.
        import script_tick

        def _post(path, data=None, **kw):
            return self._wire(actions=[
                {"seq": 1, "call": "say", "text": "LEAK"}])

        self.assertNotIn(("say", "LEAK"), self.a._script_say_guard._records)
        st = script_tick.ScriptTick(_Any(), "Scout", "x", dry=True, post=_post)
        st.tick()
        with mock.patch("api.chat", return_value=True) as chat, \
             mock.patch("builtins.print"):
            self.a._deliver_script_deliveries(
                getattr(st, "last_deliveries", []))
        chat.assert_not_called()
        self.assertNotIn(
            ("say", "LEAK"), self.a._script_say_guard._records,
            "a dry tick wrote the dedupe memory: a rehearsal changed what "
            "the next live tick is compared against")

    def test_the_guard_survives_reset(self):
        # Task 2.1. A reset ends a plan, not the bot's chat presence; if it
        # cleared the guard the bot would repeat itself after every replan.
        #
        # Asserted against the SOURCE of reset(), not by calling it: this
        # harness builds BotRunner through __new__ with only the attributes
        # the script path reads, and a real reset() needs a dozen more. A
        # full fixture here would test the fixture. What has to hold is that
        # reset() neither rebinds nor clears the guard, which is a property
        # of its text, and `_result_slot` is the precedent it follows.
        # KILLS: clearing or re-creating the guard inside reset().
        import inspect

        reset_src = inspect.getsource(self.agent_mod.BotRunner.reset)
        self.assertNotIn(
            "_script_say_guard", reset_src,
            "reset() touches the dedupe guard: a replan would let the bot "
            "repeat a line it just said")
        self.assertIn(
            "_script_say_guard = ScriptSayGuard()",
            inspect.getsource(self.agent_mod.BotRunner.__init__),
            "the guard is not created in __init__, so a real bot has none")

    def test_a_real_dry_tick_clears_its_deliveries(self):
        # F2 (review 11c71ac): the dry guarantee is load-bearing in the spec,
        # and the ONLY thing enforcing it is the clear in ScriptTick.tick.
        # A mocked ScriptTick cannot hold that line: the record it returns is
        # never routed, so it stays green with the clear deleted. This drives
        # the REAL tick with dry=True and say/send records, so the records DO
        # reach the routing and only the clear can empty the list.
        # KILLS: `if self._dry: self.last_deliveries = []` -> `if False:`.
        import script_tick

        def _post(path, data=None, **kw):
            return self._wire(actions=[
                {"seq": 1, "call": "say", "text": "LEAK"},
                {"seq": 2, "call": "send", "to": "S1", "msg": "LEAK"}])

        st = script_tick.ScriptTick(_Any(), "Scout", "x", dry=True, post=_post)
        handled, _actions, _refusals, _detail = st.tick()
        self.assertEqual(st.last_deliveries, [],
                         "a dry tick routed say/send into last_deliveries: "
                         "a rehearsal would speak in game")
        self.assertTrue(handled, "the record still has to bind; only the "
                                 "delivery is withheld")

    def test_the_same_records_are_delivered_when_not_dry(self):
        # The positive control for the test above. Without it, that test passes
        # on any code that never delivers anything, which is the failure this
        # whole row exists to fix.
        import script_tick

        def _post(path, data=None, **kw):
            return self._wire(actions=[
                {"seq": 1, "call": "say", "text": "hi"},
                {"seq": 2, "call": "send", "to": "S1", "msg": "yo"}])

        st = script_tick.ScriptTick(_Any(), "Scout", "x", post=_post)
        st.tick()
        self.assertEqual([d["seq"] for d in st.last_deliveries], [1, 2])

    def test_a_dry_tick_never_reaches_the_delivery_path(self):
        # A rehearsal must not speak. The guarantee is structural: the dry
        # tick is a SEPARATE method that drops every action and never calls
        # `_deliver_script_deliveries`. Pinned so a later refactor merging the
        # two paths cannot quietly make a rehearsal chat in game.
        # KILLS: sharing one tick path between dry and live.
        with mock.patch("api.chat", return_value=True) as chat, \
             mock.patch.object(self.agent_mod.BotRunner, "_deliver_script_deliveries",
                               autospec=True) as deliver, \
             mock.patch("builtins.print"):
            with mock.patch("script_tick.ScriptTick") as St:
                St.return_value.tick.return_value = (True, [], [], "1 action(s)")
                self.a._dry_tick("api.say('hi')")
        chat.assert_not_called()
        deliver.assert_not_called()

    def test_a_long_line_is_truncated_and_marked(self):
        self._real_tick(self._wire(logs=["x" * 500]))
        with mock.patch("builtins.print") as p:
            self.a._run_script_tick()
        out = " ".join(str(c) for c in p.call_args_list)
        self.assertIn("…", out)
        self.assertNotIn("x" * 500, out)

    def test_an_idle_tick_says_so_instead_of_returning_silently(self):
        # The core M3-1c symptom: script handled the tick, proposed nothing,
        # returned False, printed NOTHING. Eight minutes of that on test
        # produced zero [Scout/script] lines.
        self._real_tick(self._wire(actions=[]))
        with mock.patch("builtins.print") as p:
            handled = self.a._run_script_tick()
        self.assertFalse(handled)
        out = " ".join(str(c) for c in p.call_args_list)
        self.assertIn("[Scout/script] idle: no actions", out)

    def test_the_idle_line_is_rate_limited(self):
        self._real_tick(self._wire(actions=[]))
        import time as _t
        with mock.patch("builtins.print") as p:
            self.a._run_script_tick()
            self.a._run_script_tick()   # same monotonic instant: suppressed
        idle = [c for c in p.call_args_list if "idle: no actions" in str(c)]
        self.assertEqual(1, len(idle),
                         "two idle ticks inside one interval must print once")

    def test_a_stale_log_line_is_not_reprinted_as_this_ticks(self):
        # A tick that falls back must CLEAR last_logs, or the next tick that
        # reports would attribute the previous tick's lines to itself.
        st = self._real_tick(self._wire(logs=["first tick line"]))
        with mock.patch("builtins.print") as p:
            self.a._run_script_tick()
        self.assertIn("first tick line", " ".join(str(c) for c in p.call_args_list))
        # Now make the transport fail: a fallback carries no script logs.
        st._post = lambda *a, **k: {"contract_version": 1, "status": "error"}
        with mock.patch("builtins.print") as p:
            self.a._run_script_tick()
        self.assertNotIn("first tick line",
                         " ".join(str(c) for c in p.call_args_list),
                         "a fallback tick reprinted the previous tick's log line")

    def test_the_bound_source_is_kept_under_its_own_digest(self):
        # (f): the trial must keep the text it graded, named by the digest the
        # bind line prints. r16s3's script was planner-authored, so the pod
        # held no copy and its log dump was clipped -- the trial could not be
        # explained afterwards. The file's own sha256 must agree with its
        # name, so the artefact does not rest on trusting the log.
        import hashlib
        source = "// scout body\nconst s = api.recall() || {};\n"
        d = tempfile.mkdtemp()
        keep = tempfile.mkdtemp()
        try:
            path = os.path.join(d, "scout.js")
            with open(path, "w", encoding="utf-8") as f:
                f.write(source)
            self.a._bound_script_path = lambda: path
            self.a._script_loaded = False
            self.a._script_tick = None
            expect = hashlib.sha256(source.encode("utf-8")).hexdigest()[:16]
            with mock.patch.dict(os.environ, {"AIBOT_SCRIPTS_DIR": keep}):
                self.a._get_script_tick()
            written = os.path.join(keep, f"{expect}.js")
            self.assertTrue(os.path.exists(written),
                            f"the bound source must be kept at {written}")
            with open(written, encoding="utf-8") as f:
                body = f.read()
            self.assertEqual(body, source,
                             "the kept file must be the source verbatim")
            self.assertEqual(
                hashlib.sha256(body.encode("utf-8")).hexdigest()[:16], expect,
                "the file's content must hash to the digest in its name")
        finally:
            shutil.rmtree(d, ignore_errors=True)
            shutil.rmtree(keep, ignore_errors=True)

    def test_a_planner_authored_source_is_kept_with_no_path(self):
        # The r16s3 case exactly: no file on the pod, the text exists only in
        # memory. If only file-backed scripts were kept, this is the one that
        # would vanish.
        import hashlib
        source = "// planner-authored, never on disk\n"
        keep = tempfile.mkdtemp()
        try:
            self.a._bound_script_path = lambda: ""
            self.a._script_loaded = False
            self.a._script_tick = None
            self.a._planner_script = source
            expect = hashlib.sha256(source.encode("utf-8")).hexdigest()[:16]
            with mock.patch.dict(os.environ, {"AIBOT_SCRIPTS_DIR": keep}):
                st = self.a._get_script_tick()
            self.assertIsNotNone(st, "a planner script must still bind")
            written = os.path.join(keep, f"{expect}.js")
            self.assertTrue(os.path.exists(written),
                            "a planner-authored script must be kept like any "
                            "other: it has no other copy anywhere")
            with open(written, encoding="utf-8") as f:
                self.assertEqual(f.read(), source)
        finally:
            shutil.rmtree(keep, ignore_errors=True)

    def test_a_kept_source_that_cannot_be_written_does_not_fail_the_trial(self):
        # A diagnostic must never be able to fail a trial. Point the dir at a
        # path that cannot be created and check the bind still succeeds and
        # SAYS it did not keep it, rather than going quiet.
        with mock.patch.dict(os.environ,
                             {"AIBOT_SCRIPTS_DIR": "/proc/nope/never"}):
            rec = self.agent_mod._keep_script_source("x")
        self.assertFalse(rec["kept"])
        self.assertIn("could not write", rec["why"],
                      f"an unwritable dir must be reported, got {rec!r}")
        self.assertEqual(rec["digest"], self.agent_mod._script_digest("x"),
                         "the digest must be reported even when nothing was "
                         "written, so the record can still name the script")

    def test_an_unset_scripts_dir_is_distinct_from_an_empty_script(self):
        # "no copy was kept" and "the copy was empty" are different facts.
        empty = self.agent_mod._script_digest("")
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AIBOT_SCRIPTS_DIR", None)
            rec = self.agent_mod._keep_script_source("")
        self.assertFalse(rec["kept"])
        self.assertEqual(rec["digest"], empty)
        self.assertIn("unset", rec["why"],
                      "an unset dir must say so, not read as a kept empty file")

    def test_a_successful_bind_is_announced_once_with_the_source_digest(self):
        import hashlib
        source = "// scout body\n"
        d = tempfile.mkdtemp()
        try:
            path = os.path.join(d, "scout.js")
            with open(path, "w", encoding="utf-8") as f:
                f.write(source)
            self.a._bound_script_path = lambda: path
            self.a._script_loaded = False
            self.a._script_tick = None
            with mock.patch("builtins.print") as p:
                first = self.a._get_script_tick()
                self.a._get_script_tick()   # cache hit: must NOT print again
            expect = hashlib.sha256(source.encode("utf-8")).hexdigest()[:16]
            bound = [str(c) for c in p.call_args_list if "bound " in str(c)]
            self.assertEqual(1, len(bound),
                             "the bind line must print once, not on every tick")
            self.assertIn(expect, bound[0],
                          "the announced digest must be the source's own sha16")
            self.assertIsNotNone(first)
        finally:
            shutil.rmtree(d, ignore_errors=True)


class ScriptHoldTest(unittest.TestCase):
    """M3-1g task 9.8: a player goal holds the running script and the script
    resumes, with its remembered value, when that goal reaches a terminal state.

    Spec: "A Player Goal Yields A Running Script" (seven scenarios). The cases
    here are the ones that fail silently in production:

      1. THIRD OUTCOME -- a held tick is neither True ("handled") nor False
         ("did not run, planner may"). Encoding it as False is the forbidden
         fallback that wipes memory (the 9.7 bug one layer down).
      2. NO DISPATCH -- while held, the script runs no action.
      3. ABORT-ALREADY-STARTED -- _maybe_plan spawns the planner BEFORE
         _run_script_tick runs, so the hold must signal that run to abort; a
         hold that merely declines to tick suppresses nothing that mattered.
      4. SAME OBJECT RESUMES -- the resumed ScriptTick is the held one, with
         the same remembered value; a fresh ScriptTick would lose it.
      5. OWNERSHIP -- last accepted goal owns the hold; an earlier goal's
         terminal state does not resume a later goal's hold.
      6. STRANDED RUN -- a run that exits before publishing its cancel event
         (the ImportError return) still terminates its hold.
    """

    def setUp(self):
        agent_mod = _agent_module()
        self.agent_mod = agent_mod
        self.a = agent_mod.BotRunner.__new__(agent_mod.BotRunner)
        # __init__ never ran, so supply the guard it would have created.
        self.a._script_say_guard = agent_mod.ScriptSayGuard()
        # __init__ never ran, so supply the lock the bind/tick path holds.
        # A real lock, not a Mock: the atomicity tests depend on it.
        self.a._lock = threading.Lock()
        self.a.name = "Scout"
        self.a.profile = {}
        self.a._script_tick = None
        self.a._script_loaded = True
        self.a._plan_steps = []
        self.a._plan_step_idx = 0
        self.a._plan_instruction = ""
        self.a._following_player = None
        self.a._orch_cancel = None
        self.a._orch_stop_pending = False
        self.a._l1_failed_steps = set()
        self.a._all_failed_steps = set()
        self.a._current_task_id = None
        self.a._awaiting_taskboard = False
        self.a.conversation_history = mock.Mock()
        # The hold's own state, at the default __init__ gives it (None), so a
        # test cannot pass merely because the attribute is absent.
        self.a._script_hold = None
        self.a._script_hold_seq = 0
        self.a._l3_orchestrator_dispatch = mock.Mock(
            return_value="COMPLETED STORE_ALL {'stored': 1}")
        self.a._run_directive = mock.Mock(return_value={"success": True})

    def _with_tick(self, tick_result, memory=None):
        """A script object that records calls and replays tick_result."""
        calls = []

        class Stub:
            def tick(_self):
                calls.append(1)
                return tick_result

        if memory is not None:
            Stub._memory = memory
        self.a._script_tick = Stub()
        return calls

    # ── 1. third outcome ─────────────────────────────────────────────────

    def test_a_held_tick_is_its_own_outcome_not_false(self):
        """The held outcome must be distinguishable from both True and False.

        The spec forbids encoding a hold as False, because False is the
        fallback path ("did not run, planner may") that the memory clause
        already forbids as the resume route. Identity, not truthiness, is the
        distinguishing test.
        """
        held = self.agent_mod.SCRIPT_HELD
        self._with_tick((True, [{"kind": "STORE_ALL"}], [], "ok"))
        self.a._begin_script_hold("goal-A", "dig the hill")
        result = self.a._run_script_tick()
        self.assertIs(result, held, "a held tick was not SCRIPT_HELD")
        self.assertIsNot(result, False, "a hold was encoded as the forbidden fallback")
        self.assertIsNot(result, True, "a hold was encoded as 'handled'")

    def test_the_held_outcome_is_falsy_so_the_loop_falls_through(self):
        """The loop does `if self._run_script_tick(): continue`. A hold must be
        falsy there, so the planner-owned goal proceeds rather than being
        skipped by the `continue`."""
        self._with_tick((True, [{"kind": "STORE_ALL"}], [], "ok"))
        self.a._begin_script_hold("goal-A", "dig the hill")
        self.assertFalse(bool(self.a._run_script_tick()),
                         "a held tick is truthy; the loop would skip the goal")

    # ── 2. no dispatch while held ────────────────────────────────────────

    def test_a_held_script_dispatches_nothing(self):
        self._with_tick((True, [{"kind": "STORE_ALL"}], [], "ok"))
        self.a._begin_script_hold("goal-A", "dig the hill")
        self.a._run_script_tick()
        self.a._l3_orchestrator_dispatch.assert_not_called()

    # ── 3. abort an already-started planner run ─────────────────────────

    def test_beginning_a_hold_does_not_cancel_anything(self):
        """The hold must NOT signal a run to abort. The planner this goal
        spawns IS the run that should proceed; cancelling it kills the player's
        own goal (lead's TEST 17:38Z: "the hold cancels the goal it holds for").
        Both a live event and the spawn window are checked: neither may be
        touched."""
        import threading
        live = threading.Event()
        self.a._orch_cancel = live
        self.a._begin_script_hold("goal-A", "dig the hill")
        self.assertFalse(live.is_set(),
                         "the hold aborted a live run -- it would kill its own goal")
        # And the spawn-window path: with no published Event, a hold must not
        # latch a pending stop, or the goal's own planner honours it at start.
        self.a._orch_cancel = None
        self.a._begin_script_hold("goal-B", "chop")
        self.assertFalse(self.a._orch_stop_pending,
                         "the hold latched _orch_stop_pending; its own planner will self-cancel")

    def test_a_held_goal_runs_its_real_orchestrator_to_completion(self):
        """REAL orchestrator start with a hold active (the offline suite missed
        this, per the lead). Drive `_run_orchestrator` for the held goal through
        the real start path -- including the honour-pending-stop block -- and
        assert the run's own cancel_event is NOT set at start, so the goal is
        not born cancelled. `execute_task` is stubbed to capture the event."""
        import plan_orchestrator
        # _run_orchestrator reads these before execute_task; the __new__ fixture
        # has no __init__, so supply the minimum it touches on the way in.
        self.a.model = "test-model"
        self.a.squad = None
        self.a.squad_members = []
        self.a._findings = []
        self.a._begin_script_hold("goal-A", "dig the hill")
        captured = {}

        def fake_execute_task(**kw):
            captured["event"] = kw["cancel_event"]
            captured["set_at_start"] = kw["cancel_event"].is_set()
            captured["stop_pending"] = getattr(self.a, "_orch_stop_pending", None)
            return None

        with mock.patch.object(plan_orchestrator, "execute_task",
                               side_effect=fake_execute_task):
            self.a._run_orchestrator("dig the hill", sender="alice", goal_id="goal-A")

        self.assertIn("event", captured, "execute_task was never reached")
        self.assertFalse(captured["set_at_start"],
                         "the held goal's own plan was born cancelled -- TEST failure reproduced")
        self.assertFalse(captured["stop_pending"],
                         "a pending stop survived into the orchestrator start")
        self.assertIsNone(self.a._script_hold,
                          "the run finished but the hold it owned was not released")

    # ── 4. the same object resumes, with its memory ─────────────────────

    def test_the_same_script_object_resumes_after_the_hold(self):
        """Identity, not equality: a fresh ScriptTick would lose the blob the
        way 9.7 did. Capture the object, hold, release, and assert it is the
        one that ticks again."""
        self._with_tick((True, [{"kind": "STORE_ALL"}], [], "ok"))
        held_obj = self.a._script_tick
        self.a._begin_script_hold("goal-A", "dig the hill")
        self.a._run_script_tick()          # held: no dispatch
        self.a._end_script_hold("goal-A")  # goal terminal
        self.a._run_script_tick()          # resumes
        self.assertIs(self.a._script_tick, held_obj,
                      "a new ScriptTick was built; the remembered blob is gone")
        self.a._l3_orchestrator_dispatch.assert_called_once()

    def test_the_hold_does_not_touch_the_remembered_blob(self):
        blob = {"kind": "script-memory", "blob": "remembered-42"}
        self._with_tick((True, [], [], "ok"), memory=blob)
        self.a._begin_script_hold("goal-A", "dig the hill")
        self.a._run_script_tick()
        self.assertIs(blob, self.a._script_tick._memory,
                      "the hold cleared the script's remembered value")

    # ── 5. ownership ────────────────────────────────────────────────────

    def test_only_the_owning_goal_releases_the_hold(self):
        self.a._begin_script_hold("goal-A", "dig")
        self.a._begin_script_hold("goal-B", "chop")   # last accepted owns
        self.assertFalse(self.a._end_script_hold("goal-A"),
                         "a superseded goal released the live hold")
        self.assertIsNotNone(self.a._script_hold)
        self.assertTrue(self.a._end_script_hold("goal-B"),
                        "the owning goal could not release its own hold")
        self.assertIsNone(self.a._script_hold)

    def test_two_goals_sharing_a_prefix_get_distinct_ids(self):
        """F2: build ids through the PRODUCTION expression, not hand-passed
        literals. A truncated-prefix id collapsed these two into one string,
        so a finished goal released a still-running goal's hold -- the exact
        double-issue 9.8 exists to prevent. This is the test that reddens if
        the identity goes back to text[:40]."""
        a = self.a._new_goal_id("Steve", "mine ten oak logs and then craft a table now")
        b = self.a._new_goal_id("Steve", "mine ten oak logs and then craft a table first")
        self.assertNotEqual(a, b, "two distinct goals collapsed to one id")
        self.assertIn("chat:Steve:", a, "the readable prefix is lost from the id")
        self.assertIn("chat:Steve:", b, "the readable prefix is lost from the id")

    def test_a_finished_goal_does_not_release_a_running_goal_with_the_same_prefix(self):
        """The reviewer's F1 sequence, driven through real ids: A accepted and
        owns; B accepted and replaces A; A finishes FIRST -- its release must
        not cancel B's live hold."""
        a_id = self.a._new_goal_id("Steve", "mine ten oak logs and then craft a table now")
        self.a._begin_script_hold(a_id, "mine ten oak logs and then craft a table now")
        b_id = self.a._new_goal_id("Steve", "mine ten oak logs and then craft a table first")
        self.a._begin_script_hold(b_id, "mine ten oak logs and then craft a table first")
        self.assertFalse(self.a._end_script_hold(a_id),
                         "a finished goal released the running goal's hold")
        self.assertIsNotNone(self.a._script_hold, "the running goal's hold was dropped")
        self.assertEqual(self.a._script_hold["goal_id"], b_id)
        self.assertTrue(self.a._end_script_hold(b_id),
                        "the owning goal could not release its own hold")

    def test_a_run_with_no_goal_does_not_release_a_chat_hold(self):
        """The spec-driven and order-worker spawn paths pass goal_id=""; their
        exit must not resume a chat goal's hold.

        The empty-string guard is what makes this true even if a hold ever had
        an empty goal_id; assert it directly (a matching non-empty id must
        release) so removing the guard is caught rather than incidentally
        masked by the `!= ` comparison against a non-empty hold id.
        """
        self.a._begin_script_hold("goal-A", "dig")
        self.assertFalse(self.a._end_script_hold(""))
        self.assertIsNotNone(self.a._script_hold,
                             "a goal-less run released a chat goal's hold")
        # The guard's positive side: a hold truly owned by "" would be released
        # by a "" run ONLY if the guard is absent. Pin that it is not.
        self.a._script_hold = {"goal_id": "", "goal_text": "x"}
        self.assertFalse(self.a._end_script_hold(""),
                         "an empty goal_id released a hold; the no-goal guard is gone")
        self.assertIsNotNone(self.a._script_hold)

    def test_reset_clears_the_hold(self):
        self.a._begin_script_hold("goal-A", "dig")
        self.a.reset()
        self.assertIsNone(self.a._script_hold, "reset left the script held forever")

    # ── 6. a run that exits early still terminates its hold ─────────────

    def test_a_run_that_exits_before_publishing_releases_its_hold(self):
        """`import plan_orchestrator` fails (the :1305 return). The run owns a
        goal's hold and exits before publishing its cancel event; without a
        terminal path the hold never clears."""
        self.a._begin_script_hold("goal-A", "dig the hill")
        self.a._orch_cancel = None   # nothing published yet

        real_import = __import__

        def deny(name, *a, **k):
            if name == "plan_orchestrator":
                raise ImportError("disabled for test")
            return real_import(name, *a, **k)

        with mock.patch("builtins.__import__", side_effect=deny):
            self.a._run_orchestrator("dig the hill", sender="alice", goal_id="goal-A")

        self.assertIsNone(self.a._script_hold,
                          "the run exited without releasing the hold it owned")


class DryTickTest(unittest.TestCase):
    """M3-2 step (a): a planner-authored script is dry-ticked before binding.

    Four properties, each of which fails silently if it is not tested:

      1. A dry tick dispatches nothing (the world is unchanged).
      2. A dry tick does not spend the bot's rate budget.
      3. A dry tick does not carry memory forward.
      4. A failed dry tick binds nothing and does not reset the latch.

    The vacuity traps, which is why the stub is built the way it is:
      - A dry tick tested against a None memory passes without exercising the
        adoption guard (`if result.memory is not None`), so `_dry_tick` here
        RETURNS a non-None memory. A None-returning stub would prove nothing.
      - A rate-budget test on a script that queues no actions passes without
        spending anything, so the stub queues a real action.
    """

    def setUp(self):
        agent_mod = _agent_module()
        self.agent_mod = agent_mod
        self.a = agent_mod.BotRunner.__new__(agent_mod.BotRunner)
        # __init__ never ran, so supply the guard it would have created.
        self.a._script_say_guard = agent_mod.ScriptSayGuard()
        # __init__ never ran, so supply the lock the bind/tick path holds.
        # A real lock, not a Mock: the atomicity tests depend on it.
        self.a._lock = threading.Lock()
        self.a.name = "Scout"
        self.a.profile = {}
        self.a._script_tick = None
        self.a._script_loaded = True
        self.a._script_hold = None
        self.a._script_hold_seq = 0
        self.a._script_provenance = set()

    def _script_tick_stub(self, *, outcome="ok", actions=None, memory=None,
                          refusals=None):
        """Build a ScriptTick stand-in that looks like the real one.

        Returns `(handled, actions, refusals, detail)` exactly as
        script_tick.py:283 does, and exposes `.memory` the way the caller
        reads it after a tick.

        `outcome="all actions refused"` reproduces the real runner verdict for
        a script that ran cleanly but emitted nothing dispatchable: handled is
        False and refusals is non-empty (script_tick.py:386-391).
        """
        calls = []
        actions = [{"call": "do", "args": {}}] if actions is None else actions
        refusals = [] if refusals is None else refusals
        ran = outcome in ("ok", "all actions refused")

        class Stub:
            def __init__(_self):
                _self.last_logs = []
                _self.last_logs_dropped = 0
                _self._memory = memory

            def tick(_self):
                calls.append(1)
                return (outcome == "ok"), (actions if ran else []), refusals, outcome

        stub = Stub()
        self.a._dry_script_factory = lambda *a, **k: stub
        return stub, calls

    def test_ok_dry_tick_binds_the_written_script(self):
        stub, calls = self._script_tick_stub(outcome="ok")
        ok = self.a._dry_tick("api.do('x')")
        self.assertIs(ok, True)
        self.assertEqual(len(calls), 1)

    def test_failing_dry_tick_does_not_bind(self):
        stub, calls = self._script_tick_stub(outcome="threw")
        ok = self.a._dry_tick("api.do('x')")
        self.assertIs(ok, False)
        self.assertEqual(len(calls), 1)

    def test_dry_tick_does_not_adopt_the_scripts_memory(self):
        """A dry tick whose script remembers must leave no trace of it.

        The stub returns a NON-None memory deliberately: a None here would let
        the `if result.memory is not None` guard at script_tick.py:387 pass
        without being exercised, which is the vacuous case.

        This scans the agent's whole instance namespace for the dry tick's
        memory string rather than naming one attribute. The first version
        asserted on `self.a._script_memory` -- an attribute that exists only in
        a comment at agent.py:3041 -- so it compared the test's own value to
        itself and stayed GREEN under the real adoption mutant (reviewer's F2,
        which I reproduced: an adoption mutant left this method untouched).

        `BotRunner` has no `_memory` field at all; memory lives on the
        ScriptTick instance (script_tick.py:282) and is adopted at :387. So the
        property to pin is that the dry tick's instance dies with no reachable
        reference to its memory left on the agent.

        LIMIT, stated so a later reader does not over-read the green: this runs
        the STUB path. What it proves is that `_dry_tick` never carries the
        tick's memory onto `self` -- which is the property that matters, since
        the real `ScriptTick`'s adoption at :387 writes to its OWN instance and
        `_dry_tick`'s instance is a local that dies on return. The wire-level
        guard lives in agent-script-runner's test/dry.test.mjs ("a dry tick
        does not carry the live bot's remembered blob onto the wire"). It is
        cited rather than duplicated here because the leak can only be observed
        where the live botState lives: in the runner process.
        """
        marker = "WRITTEN BY DRY TICK"
        stub, _ = self._script_tick_stub(outcome="ok", memory=marker)

        self.a._dry_tick("api.remember('x')")

        leaked = [k for k, v in vars(self.a).items()
                  if marker in repr(v)]
        self.assertEqual(leaked, [],
                         f"the dry tick left its memory on {leaked}; the dry "
                         f"ScriptTick must die without being adopted")

    def test_dry_tick_asks_the_runner_for_dry(self):
        """The agent's only lever on the rate window is the request body.

        The window lives inside the runner process (one long-lived botState
        per cached worker), so no local bookkeeping in _dry_tick can protect
        it. If _dry_tick constructs a real ScriptTick and does not pass
        dry=True, the script runs live: it spends real do/say/log slots and a
        rejected script can rate-limit a working one.

        KILLS: _dry_tick building ScriptTick without the dry flag -- the shape
        this file had before the runner gained dry mode. The stub factory path
        is untouched by this test, so it drives the PRODUCTION branch.
        """
        seen = {}

        class Recorder:
            def __init__(_self, api, bot, source, **kw):
                seen["kw"] = kw

            def tick(_self):
                return True, [], [], "1 action(s)"

        real = sys.modules["script_tick"].ScriptTick
        sys.modules["script_tick"].ScriptTick = Recorder
        try:
            self.a._dry_script_factory = None
            self.a._dry_tick("api.do('x')")
        finally:
            sys.modules["script_tick"].ScriptTick = real
        self.assertIn("kw", seen, "the dry tick never constructed a ScriptTick")
        self.assertIs(seen["kw"].get("dry"), True,
                      "a dry tick must ask the runner for dry; without it the "
                      "script spends the bot's real rate budget")

    def test_a_say_only_script_still_binds(self):
        """F1: 'all actions refused' is a script that RAN, not a failure.

        A planner-authored script whose purpose is `api.say` emits actions the
        binding layer refuses by design (script_tick.py:386-391 returns
        handled=False, detail="all actions refused"). A dry tick that read
        `handled` as `ok` would refuse to bind every say/send/log script, which
        is most of what a planner would write.
        """
        stub, calls = self._script_tick_stub(
            outcome="all actions refused",
            actions=[{"kind": "say", "text": "hello"}],
            refusals=[{"index": 0, "reason": "not a dispatchable do"}])
        ok = self.a._dry_tick("api.say('hello')")
        self.assertIs(ok, True,
                      "a say-only script must bind; it ran cleanly")
        self.assertEqual(len(calls), 1)

    def test_dry_tick_never_touches_the_live_rate_window(self):
        """The dry tick evaluates on its own botState, so live is untouched."""
        live = {"do": [1, 2, 3], "say": [], "send": []}
        self.a._script_action_times = live
        stub, calls = self._script_tick_stub(
            outcome="ok", actions=[{"call": "do", "args": {}}])

        self.a._dry_tick("api.do('x')")

        self.assertEqual(len(calls), 1, "the script never ran, so nothing was proved")
        self.assertEqual(self.a._script_action_times,
                         {"do": [1, 2, 3], "say": [], "send": []},
                         "the dry tick spent the bot's live rate budget")

    def test_a_full_live_window_does_not_reject_the_dry_tick(self):
        """A dry tick on a throwaway window cannot be rate_limited by the bot."""
        full = {"do": list(range(30)), "say": [], "send": []}
        self.a._script_action_times = full
        stub, _ = self._script_tick_stub(outcome="ok")

        ok = self.a._dry_tick("api.do('x')")

        self.assertIs(ok, True, "the bot's spent budget wrongly rejected the dry tick")
        self.assertEqual(len(self.a._script_action_times["do"]), 30)



class PlannerScriptBindTest(unittest.TestCase):
    """M3-2 step (a): a planner-authored script becomes the bot's script.

    The script never touches disk (spec, "A Planner-Authored Script Lives In
    Memory, Not On Disk"). These pin the three ways that can go wrong silently:

      1. An emitted script that is dry-ticked and bound changes what the bot
         runs, with no file involvement.
      2. A dry tick that FAILS binds nothing, so a broken program never
         replaces a working one.
      3. A planner script does not displace a hand-written binding -- the
         condition the spec makes by-construction ("hand-written" is decided by
         bindings.json alone), but which an implementer could still break by
         letting the planner overwrite an already-loaded script.
    """

    def setUp(self):
        agent_mod = _agent_module()
        self.agent_mod = agent_mod
        self.a = agent_mod.BotRunner.__new__(agent_mod.BotRunner)
        # __init__ never ran, so supply the guard it would have created.
        self.a._script_say_guard = agent_mod.ScriptSayGuard()
        # __init__ never ran, so supply the lock the bind/tick path holds.
        # A real lock, not a Mock: the atomicity tests depend on it.
        self.a._lock = threading.Lock()
        self.a.name = "Scout"
        self.a.profile = {}
        self.a._script_tick = None
        self.a._script_loaded = False
        self.a._script_hold = None
        self.a._script_hold_seq = 0
        self.a._planner_script = None

    def test_a_planner_script_is_bound_in_memory(self):
        # KILLS: storing the planner's script behind a file path, which is the
        # model the spec explicitly rejects -- it would make the script survive
        # a restart and silently outlive the process that authored it.
        src = "api.do('mine_stone', {x:1,y:2,z:3});"
        with mock.patch.object(self.a, "_dry_tick", return_value=True), \
             mock.patch.object(self.a, "_bound_script_path", return_value=None), \
             mock.patch("builtins.open", mock.mock_open()) as fake_open:
            self.assertTrue(self.a._bind_planner_script(src))
        # No file was opened for the script: the only open() calls allowed are
        # bindings.json reads, and _bound_script_path is stubbed to None here.
        self.assertFalse(fake_open.called,
                         "binding a planner script must not touch the filesystem")
        self.assertEqual(self.a._planner_script, src)

    def test_binding_clears_a_previously_latched_tick(self):
        # KILLS: setting _planner_script without resetting the one-shot latch.
        # The reset is invisible unless the bot is ALREADY latched when the bind
        # happens, which is the real case: a prior build set _script_tick and
        # _script_loaded, and the process keeps serving that cached tick for its
        # whole lifetime. A test that starts unlatched asserts away a value its
        # own setup just wrote and cannot tell a reset from a no-op.
        stale = object()
        self.a._script_tick = stale
        self.a._script_loaded = True
        with mock.patch.object(self.a, "_dry_tick", return_value=True):
            self.assertTrue(self.a._bind_planner_script("api.say('new');"))
        self.assertIsNone(self.a._script_tick,
                          "the stale cached tick must be cleared on rebind")
        self.assertFalse(self.a._script_loaded,
                         "the latch must be reset or the next tick serves the old script")
        # Strongest form: the next tick must actually BUILD from the new source
        # rather than return the object cached before the bind.
        built = self.a._get_script_tick()
        self.assertIsNot(built, stale,
                         "the bot ran the script cached before the rebind")
        self.assertEqual(self.a._planner_script, "api.say('new');")

    def test_a_taskboard_script_answer_is_bound_not_silently_dropped(self):
        # KILLS: the task-board decompose caller assigning a script answer
        # straight to _plan_steps. A script answer carries no steps, so the bot
        # logs "Plan (0 steps)" and idles forever -- the quiet dead bot.
        src = "api.say('task board script');"
        answer = self.agent_mod.planner.PlannerResult([], script=src)
        # Drive the real method with the planner stubbed to return a script.
        self.a._plan_steps = []
        self.a._plan_step_idx = 0
        self.a._following_player = False
        self.a.squad = None
        self.a.specializations = []
        self.a.semantic_mem = None
        self.a._awaiting_taskboard = False
        self.a.model = "test-model"
        self.a._get_my_inventory_summary = lambda: ""
        fake_board = mock.Mock()
        fake_board.claim.return_value = {"id": 7, "description": "go mine"}
        with mock.patch.object(self.agent_mod, "_task_board", fake_board), \
             mock.patch.object(self.agent_mod, "planner") as fake_planner, \
             mock.patch.object(self.agent_mod.api, "system_chat", create=True), \
             mock.patch.object(self.agent_mod, "shared_state", create=True), \
             mock.patch.object(self.a, "_bind_planner_script", return_value=True) as bind:
            fake_planner.decompose.return_value = answer
            self.a._check_task_board()
        self.assertTrue(bind.called, "a task-board script answer must reach the bind path")
        self.assertEqual(self.a._plan_steps, [],
                         "a bound script must not be left as an empty plan to execute")

    def test_a_failed_dry_tick_binds_nothing(self):
        # KILLS: binding first and dry-ticking after -- or ignoring the dry
        # result -- so a script that throws on tick one replaces a working bot.
        src = "throw new Error('boom');"
        with mock.patch.object(self.a, "_dry_tick", return_value=False):
            self.assertFalse(self.a._bind_planner_script(src))
        self.assertIsNone(self.a._planner_script,
                          "a script that failed its dry tick must not be bound")
        self.assertFalse(self.a._script_loaded,
                         "a refused bind must not mark the script as loaded")

    def test_a_planner_script_does_not_displace_a_hand_written_one(self):
        # KILLS: letting the planner overwrite an already-bound script. The
        # spec decides "hand-written" by bindings.json alone; a bot named there
        # is running a human's script and the planner must not take it over.
        with mock.patch.object(self.a, "_bound_script_path",
                               return_value="/scripts/hand.js"), \
             mock.patch.object(self.a, "_dry_tick", return_value=True) as dry:
            self.assertFalse(self.a._bind_planner_script("api.say('hi');"))
        self.assertFalse(dry.called,
                         "a hand-written binding must be checked BEFORE dry-ticking")
        self.assertIsNone(self.a._planner_script)


class ScriptLifetimeTest(unittest.TestCase):
    """A planner script must not outlive the work it was written for (lead's
    live TEST report, 11-22 05:55Z/05:59Z).

    Three transitions end that work: the done close (already true and already
    tested), a failure handed back to the planner, and a player's stop. The
    live symptom was a failed script held 34 times in ~5 min and
    still ticking after a "stop" logged "plan finalized: cancelled". A fourth,
    reset(), was found by review of 1e2a789 (F-1) and is covered here too.

    Every test here drives the real method; a mutant that removes each unbind
    reds its own test, so the three paths cannot be satisfied by one shared
    happy accident.
    """

    def setUp(self):
        agent_mod = _agent_module()
        self.agent_mod = agent_mod
        self.a = agent_mod.BotRunner.__new__(agent_mod.BotRunner)
        self.a._lock = threading.Lock()
        self.a._script_say_guard = agent_mod.ScriptSayGuard()
        self.a.name = "Mystic"
        self.a.profile = {}
        self.a._script_tick = None
        self.a._script_loaded = False
        self.a._script_hold = None
        self.a._planner_script = None
        self.a._script_halted_for_stop = False
        self.a._bound_path = None
        # __init__ never ran; the stop branch touches the task board before it
        # reaches the unbind, and an AttributeError there would read as a bug
        # in the stop path rather than in this fixture.
        self.a._current_task_id = None
        self.a._awaiting_taskboard = False
        # The same for reset(), which clears every planning attribute before it
        # reaches the unbind. Give it the state __init__ would have.
        self.a._plan_steps = []
        self.a._plan_step_idx = 0
        self.a._plan_instruction = ""
        self.a._l1_failed_steps = set()
        self.a._all_failed_steps = set()
        self.a._following_player = None
        self.a.conversation_history = []
        self.a._cancel_orchestrator = mock.Mock()

    def _bind_planner(self, src="api.say('hi');"):
        with mock.patch.object(self.a, "_bound_script_path",
                               return_value=None), \
             mock.patch.object(self.a, "_dry_tick", return_value=True):
            self.assertTrue(self.a._bind_planner_script(src))

    def _bind_hand_written(self):
        self.a._bound_path = "/scripts/mystic.js"

    # ── (2) failure hand-back ───────────────────────────────────────────

    def test_a_failed_hand_back_unbinds_the_planners_script(self):
        # KILLS: leaving the bound script ticking after its failure re-planned.
        # 34 holds in five minutes is a runner call picked at every tick for a
        # script the planner has already abandoned.
        self._bind_planner()
        with mock.patch.object(self.a, "_bound_script_path",
                               return_value=None), \
             mock.patch.object(self.a, "_run_orchestrator"), \
             mock.patch("threading.Thread") as fake_thread:
            fake_thread.return_value.start.return_value = None
            self.a._plan_with_result({"reason": "no ancient_debris"},
                                     "error", "goal-A")
        self.assertIsNone(self.a._planner_script,
                          "a failure handed back to the planner must unbind "
                          "the script that reported it")

    def test_a_failed_hand_back_keeps_a_hand_written_script(self):
        # The other half, and the one that matters for owner state: the
        # player's bindings.json deployment must survive. Structural, not a
        # remembered condition -- _unbind_planner_script only clears
        # _planner_script, and a hand-written bot has none.
        self._bind_hand_written()
        with mock.patch.object(self.a, "_bound_script_path",
                               return_value="/scripts/mystic.js"), \
             mock.patch("threading.Thread"):
            self.a._plan_with_result({"reason": "no ancient_debris"},
                                     "error", "goal-A")
        # The binding survives because the path can only reach
        # _unbind_planner_script, and that clears _planner_script -- which a
        # hand-written bind never sets. Assert both halves of that, since the
        # safety is the conjunction: a hand-written bot has no in-memory
        # script AND the file binding is untouched by this call.
        self.assertIsNone(self.a._planner_script)
        self.assertFalse(self.a._unbind_planner_script(),
                         "_unbind_planner_script claimed to drop an in-memory "
                         "script for a hand-written bot; it must refuse")

    # ── (3) stop ────────────────────────────────────────────────────────

    def test_a_stop_unbinds_the_planners_script(self):
        # KILLS: a stop that cancels the orchestrator but leaves the script
        # ticking -- the lead watched it deliver "suppressed 1 repeat(s)"
        # every tick after "plan finalized: cancelled". Driven through
        # _maybe_plan, the real pre-scan that handles a "stop" message: a test
        # that calls _unbind_planner_script directly proves nothing about
        # whether the stop branch calls it, which is exactly the defect.
        self._bind_planner()
        with mock.patch.object(self.a, "_bound_script_path",
                               return_value=None), \
             mock.patch.object(self.a, "_cancel_orchestrator"), \
             mock.patch.object(self.a, "_consume_message"), \
             mock.patch.object(self.agent_mod.api, "stop"), \
             mock.patch.object(self.agent_mod.api, "cancel_directive"), \
             mock.patch.object(self.agent_mod.api, "chat"):
            self.a._maybe_plan(["Steve: stop"])
        self.assertIsNone(self.a._planner_script,
                          "a player's stop must unbind the planner's script, "
                          "not only cancel the orchestrator")

    def test_a_stop_halts_a_hand_written_script_without_unbinding_it(self):
        # The chosen shape, spec'd: a "stop" halts a ConfigMap script for the
        # stop period. It must NOT be unbound (the player deployed it), and it
        # must NOT keep dispatching (the player asked it to stop).
        self._bind_hand_written()
        with mock.patch.object(self.a, "_bound_script_path",
                               return_value="/scripts/mystic.js"), \
             mock.patch.object(self.a, "_cancel_orchestrator"), \
             mock.patch.object(self.a, "_consume_message"), \
             mock.patch.object(self.agent_mod.api, "stop"), \
             mock.patch.object(self.agent_mod.api, "cancel_directive"), \
             mock.patch.object(self.agent_mod.api, "chat"):
            self.a._maybe_plan(["Steve: stop"])
        self.assertTrue(self.a._script_halted_for_stop,
                        "a stop must halt the bound hand-written script")
        # The gate must be what returns None, so give the bot a REAL source
        # and an UNLATCHED tick: without those, _get_script_tick returns None
        # for its own reasons (no source, or an already-cached None) and the
        # gate could be deleted with this test still green -- which is exactly
        # what the first mutant proved. A sentinel tick object makes the
        # difference visible: gate removed => the sentinel comes back.
        sentinel = object()
        self.a._planner_script = "api.say('hi');"
        self.a._script_tick = sentinel
        self.a._script_loaded = True
        with mock.patch.object(self.a, "_bound_script_path",
                               return_value="/scripts/mystic.js"):
            self.assertIsNone(self.a._get_script_tick(),
                              "a halted script must not reach the runner")

    def test_a_new_goal_lifts_the_halt(self):
        # The spec's scenario: "the next goal the bot accepts MUST let it
        # dispatch again". A halt that cleared nowhere would leave the
        # player's script dead until a restart.
        self._bind_hand_written()
        self.a._script_halted_for_stop = True
        with mock.patch.object(self.a, "_bound_script_path",
                               return_value="/scripts/mystic.js"):
            self.a._begin_script_hold("goal-B", "go mine")
        self.assertFalse(self.a._script_halted_for_stop,
                         "a new goal must lift the stop halt")

    def test_the_halt_is_not_a_hold(self):
        # KILLS: reusing _script_hold for the stop. A hold is owned by a goal
        # and releases when it ends; a stop ends the work, so a hold would wait
        # for a release that never comes. The two must be separate fields.
        self._bind_hand_written()
        self.a._script_hold = None
        with mock.patch.object(self.a, "_bound_script_path",
                               return_value="/scripts/mystic.js"):
            self.a._halt_script_for_stop()
        self.assertIsNone(self.a._script_hold,
                          "a stop must not masquerade as a goal-owned hold")
        self.assertTrue(self.a._script_halted_for_stop)

    # ── (4) reset ───────────────────────────────────────────────────────

    def test_a_reset_unbinds_the_planners_script(self):
        # KILLS: a reset that clears the hold but leaves the planner script
        # bound. The hold clear RELEASES a held script, so a bound planner
        # script then resumed with no plan and no goal -- reviewer F-1 on
        # 1e2a789, which fixed stop and hand-back but not reset.
        self._bind_planner()
        with mock.patch.object(self.a, "_bound_script_path",
                               return_value=None):
            self.a.reset()
        self.assertIsNone(self.a._planner_script,
                          "a reset must unbind the planner's script, not only "
                          "clear the hold")

    def test_a_reset_halts_a_hand_written_script_without_unbinding_it(self):
        # The same two outcomes as stop, for the same reason: the player's
        # bindings.json deployment must survive a reset.
        self._bind_hand_written()
        with mock.patch.object(self.a, "_bound_script_path",
                               return_value="/scripts/mystic.js"):
            self.a.reset()
        self.assertTrue(self.a._script_halted_for_stop,
                        "a reset must halt the bound hand-written script")
        # Give the bot a REAL source and a sentinel tick, so the gate is the
        # only thing that can return None here (same reasoning as the stop
        # mutation, which stayed green until the fixture was fixed).
        sentinel = object()
        self.a._planner_script = "api.say('hi');"
        self.a._script_tick = sentinel
        self.a._script_loaded = True
        with mock.patch.object(self.a, "_bound_script_path",
                               return_value="/scripts/mystic.js"):
            self.assertIsNone(self.a._get_script_tick(),
                              "a reset-halted script must not reach the runner")


class ScriptResultReachesTheSlotTest(unittest.TestCase):
    """The script's report must arrive in the bot's result slot (task 3.4).

    Driven through `_run_script_tick`, NOT through `_hold_script_result`
    directly. The method was MISSING while the suite was green: the call site
    is `getattr(...)`-guarded, so a stub without `last_result` made the absent
    method indistinguishable from a tick that reported nothing. A test of the
    method alone would have passed against a tree where nothing called it.
    """

    def setUp(self):
        agent_mod = _agent_module()
        self.agent_mod = agent_mod
        self.a = agent_mod.BotRunner.__new__(agent_mod.BotRunner)
        # __init__ never ran, so supply the guard it would have created.
        self.a._script_say_guard = agent_mod.ScriptSayGuard()
        self.a._lock = threading.Lock()
        self.a.name = "Scout"
        self.a.profile = {}
        self.a._script_tick = None
        self.a._script_loaded = True
        self.a._l3_orchestrator_dispatch = mock.Mock(return_value="COMPLETED")
        self.a._run_directive = mock.Mock(return_value={"success": True})
        self.a._result_slot = agent_mod.ResultSlot()
        self.a._script_hold = None
        self.a._script_hold_seq = 0

    def _tick_reporting(self, result, goal_id="goal-A"):
        class Stub:
            last_result = result
            last_deliveries = ()
            last_logs = ()
            last_logs_dropped = 0

            def tick(_self):
                return (True, [], [], "ok")

        if goal_id is not None:
            self.a._script_hold = {"goal_id": goal_id, "goal_text": "t"}
        self.a._script_tick = Stub()

    def test_a_report_reaches_the_slot(self):
        # KILLS: the missing `_hold_script_result` -- a getattr-guarded call to
        # a method that does not exist, which drops every report silently.
        #
        # No hold is set, because a held script returns SCRIPT_HELD before it
        # ticks at all (`_run_script_tick`). The goal is read from the ACTIVE
        # goal (the bind released the hold), so that is what this supplies.
        self.a._active_goal_id = "goal-A"
        self._tick_reporting({"text": "a red flower", "truncated": False},
                             goal_id=None)
        with mock.patch("builtins.print"):
            self.a._run_script_tick()
        self.assertTrue(self.a._result_slot.has_pending(),
                        "a script's api.result() must be parked, not dropped")
        goal_id, value, trigger = self.a._result_slot.peek()
        self.assertEqual(goal_id, "goal-A",
                         "the result must carry the goal it was bound for")
        self.assertEqual(value["text"], "a red flower")
        self.assertEqual(trigger, "done")

    def test_a_reported_wait_is_not_a_reported_failure(self):
        # Live evidence (PTC step 4): a script that reports
        # {"done": false, "reason": "waiting for night"} came back with
        # trigger "error" and the bot re-planned over a script that was
        # working exactly as written.
        #
        # KILLS: `"error" if verdict is False else "done"` -- one ternary for
        # two different states. result_verdict() returns False for done:false
        # as well as for unparseable text, so the caller could not tell a wait
        # from a failure. The tick now carries `last_error`, and only that
        # maps to "error".
        # The fixture is the shape ScriptTick ACTUALLY produces: `text` holds
        # the JSON string the script passed to api.result(), and `ok` is
        # result_verdict(text). Passing `{"done": false}` as the whole result
        # made `text` None, so _hold_script_result returned before the
        # mapping and the test passed for the wrong reason.
        import json as _j
        self.a._active_goal_id = "goal-A"
        # Call the mapping directly. Driving it through `_run_script_tick`
        # with an empty action list sends the tick down the IDLE branch, which
        # never reaches the verdict mapping -- the test then passed with the
        # bug present (mutant M1 survived). The mapping is what changed, so the
        # mapping is what the test must call.
        out = self.a._hold_script_result(
            {"text": _j.dumps({"done": False, "reason": "waiting for night"}),
             "truncated": False, "ok": False})
        self.assertIsNone(out)
        self.assertFalse(
            self.a._result_slot.has_pending(),
            "a script waiting for dawn reports done:false every tick; "
            "delivering that as an error unbinds it and loses the goal")
        self.assertEqual(self.a._active_goal_id, "goal-A",
                         "the goal must stay bound while the script waits")

    def test_a_runtime_error_still_reports_error(self):
        # The other direction. Without this, the fix above could be satisfied
        # by mapping every reported result to "done", which would hide real
        # script crashes from the planner forever.
        #
        # KILLS: a fix that drops the "error" trigger entirely. The tick must
        # carry BOTH a result (so there is something to deliver) and
        # `error`; a throw with no result delivers nothing, which is correct
        # -- `_hold_script_result` returns early on an empty result.
        out = self.a._hold_script_result(
            {"text": "a red flower", "truncated": False,
             "ok": False, "error": True})
        self.assertIsNone(out)
        self.assertTrue(self.a._result_slot.has_pending(),
                        "a runtime error with a result must reach the planner")
        _goal_id, _value, trigger = self.a._result_slot.peek()
        self.assertEqual(trigger, "error")

    def test_a_report_carries_the_active_goal_not_the_hold(self):
        # Live evidence (lead, 03:22Z): "delivering done result for goal ''"
        # for a script bound while running `chat:dashboard:...#1`. The hold is
        # released by the bind (2a.6), so by report time it is None; the
        # active goal is the surviving record, the same one 2a.15 reads.
        #
        # KILLS: storing `_script_hold`'s id, or "", as the result's goal.
        self.a._active_goal_id = "chat:dashboard:hello#1"
        self.a._script_hold = {"goal_id": "goal-not-mine", "goal_text": "t"}
        self.a._hold_script_result({"text": "a red flower", "truncated": False})
        goal_id, _value, _trigger = self.a._result_slot.peek()
        self.assertEqual(goal_id, "chat:dashboard:hello#1",
                         "the hold names a goal the script never ran for")

    def test_with_no_active_goal_the_hold_is_the_fallback(self):
        # A goal that never reached the orchestrator has no active id, so the
        # hold is still the best record available; an empty result goal is
        # the last resort, not the default.
        self.a._active_goal_id = ""
        self.a._script_hold = {"goal_id": "goal-B", "goal_text": "t"}
        self.a._hold_script_result({"text": "a red flower", "truncated": False})
        goal_id, _value, _trigger = self.a._result_slot.peek()
        self.assertEqual(goal_id, "goal-B")

    def test_a_tick_with_no_report_stores_nothing(self):
        # KILLS: storing a placeholder for every tick, which would make the
        # planner fire on scripts that never reported.
        self._tick_reporting(None)
        with mock.patch("builtins.print"):
            self.a._run_script_tick()
        self.assertFalse(self.a._result_slot.has_pending())

    def test_a_result_from_a_superseded_goal_is_discarded_not_delivered(self):
        # Task 3.9's rule, against the slot directly. It is the rule that
        # stops a finished script steering a goal it never ran for. NOTE: a
        # ticking script currently carries no goal id (a held script does not
        # tick), so this cannot yet fire in production -- the rule is pinned
        # here so it is correct when identity reaches the store.
        # KILLS: delivering a pending result regardless of which goal it named.
        slot = self.a._result_slot
        slot.store("goal-A", {"text": "found it"}, "done")
        allowed, reason = slot.may_call(goal_id="goal-B")
        self.assertFalse(allowed)
        self.assertEqual(reason, "goal-changed")

    # -- 3.5 / 3.6: turning a pending result into exactly one call -----
    def test_a_pending_result_starts_one_planner_call_carrying_the_result(self):
        # KILLS: parking the result and never delivering it -- the defect the
        # lead found in the design, where a done script's result only reached
        # the planner if a player happened to speak.
        #
        # Trigger `escalate`: a `done` result closes its goal instead (see
        # `test_a_done_result_closes_its_goal_without_a_planner_call`).
        self.a._plan_steps = []
        self.a._result_slot.store("", {"text": "a red flower"}, "escalate")
        with mock.patch.object(self.agent_mod.threading, "Thread") as Thread:
            with mock.patch("builtins.print"):
                self.a._maybe_plan_on_result()
        Thread.assert_called_once()
        args = Thread.call_args.kwargs["args"]
        self.assertIn("a red flower", args[0],
                      "the result must reach the planner prompt, not just the log")
        self.assertFalse(self.a._result_slot.has_pending(),
                         "a delivered result must be consumed, not re-delivered")

    def test_a_done_result_closes_its_goal_without_a_planner_call(self):
        # The lead's issue 2 (03:22Z): a done result was fed to the
        # orchestrator as a new task, the planner decomposed "Script result
        # (done): ..." and declined with a clarify question, asking the player
        # whether there was a new task.
        #
        # KILLS: handing a done result to `_plan_with_result`.
        self.a._plan_steps = []
        self.a._active_goal_id = "goal-A"
        self.a._result_slot.store("goal-A", {"text": "mined 3 dirt"}, "done")
        self.a._unbind_planner_script = mock.Mock(return_value=True)
        with mock.patch.object(self.agent_mod.threading, "Thread") as Thread:
            with mock.patch("builtins.print"), \
                 mock.patch.object(self.agent_mod.api, "system_chat") as chat:
                self.a._maybe_plan_on_result()
        Thread.assert_not_called()
        chat.assert_called_once()
        self.assertIn("mined 3 dirt", str(chat.call_args),
                      "closing must report the outcome to the player")
        self.assertFalse(self.a._result_slot.has_pending(),
                         "a closed goal leaves no pending result")
        self.assertEqual(self.a._active_goal_id, "",
                         "the closed goal must not outlive its close")
        self.a._unbind_planner_script.assert_called_once()

    def test_a_failed_result_re_plans_and_leaves_the_goal_open(self):
        # The lead's report (05:15Z): a script whose result said a failure
        # closed the goal as done, so nothing ever re-planned and the bot sat
        # with the work unfinished. A failure must reach the planner AND leave
        # the goal open -- closing it is what made the wait permanent.
        #
        # KILLS: storing every result with trigger "done" -- the goal closes
        # on a failure and `_plan_with_result` is never reached.
        self.a._plan_steps = []
        self.a._active_goal_id = "goal-A"
        self.a._result_slot.store(
            "goal-A", {"text": '{"done": false}'}, "error")
        self.a._unbind_planner_script = mock.Mock(return_value=True)
        with mock.patch.object(self.agent_mod.threading, "Thread") as Thread:
            with mock.patch("builtins.print"), \
                 mock.patch.object(self.agent_mod.api, "system_chat") as chat:
                self.a._maybe_plan_on_result()
        Thread.assert_called_once()
        chat.assert_not_called()
        self.assertEqual(self.a._active_goal_id, "goal-A",
                         "a failure must keep its goal open to re-plan against")
        # Inverted on 2026-11-22: this used to assert NOT called, from when a
        # failed result merely re-planned. The requirement now says the
        # hand-back must unbind the planner script as well -- the goal stays
        # open so the planner can pick another approach, but the failing
        # script that produced this result must not keep ticking.
        self.a._unbind_planner_script.assert_called_once()

    def test_the_verdict_decides_the_trigger_the_slot_receives(self):
        # The seam between script_tick's `ok` field and the slot's trigger.
        # KILLS: hard-coding "done" at the store -- every script result then
        # closes its goal whatever the script said.
        #
        # INVERTED on 2026-11-22 (PTC step 4, TEST 12:28Z). This used to
        # assert `done: false` -> trigger "error". That was the bug: a script
        # waiting for night reports {"done": false, "reason": "waiting..."}
        # every tick, and delivering it as an error unbound the script and
        # lost the goal. A reported `done: false` now delivers NOTHING and
        # keeps the binding; only a runtime throw (`error`) reports "error".
        # The old assertion is preserved below as the no-verdict case.
        self.a._script_hold = {"goal_id": "goal-A"}
        self.a._active_goal_id = "goal-A"
        self.a._hold_script_result(
            {"text": '{"done": false}', "truncated": False, "ok": False})
        self.assertFalse(self.a._result_slot.has_pending(),
                         "a script still working must not deliver a result")

    def test_a_result_with_no_verdict_keeps_the_old_done_trigger(self):
        # Every script written before the flag existed reports a plain string.
        # Silently re-planning those would change behaviour under them, so "no
        # verdict" keeps `done` -- explicitly, not by accident.
        # KILLS: treating a missing `ok` as failure.
        self.a._script_hold = {"goal_id": "goal-A"}
        self.a._active_goal_id = "goal-A"
        self.a._hold_script_result(
            {"text": "Failed: no diamond_ore found", "truncated": False,
             "ok": None})
        _, _, trigger = self.a._result_slot.peek()
        self.assertEqual(trigger, "done")

    def test_a_done_result_closes_even_with_a_result_already_pending(self):
        # Closing makes no planner call, so it must not be gated on the slot's
        # delivery predicate: a finished goal must not stay open behind a
        # result the player is waiting on.
        #
        # KILLS: checking `may_call` before the done branch.
        slot = self.a._result_slot
        self.a._plan_steps = []
        self.a._active_goal_id = "goal-A"
        slot.store("goal-A", {"text": "mined 3 dirt"}, "done")
        self.a._unbind_planner_script = mock.Mock(return_value=True)
        with mock.patch.object(self.agent_mod.threading, "Thread") as Thread:
            with mock.patch("builtins.print"), \
                 mock.patch.object(self.agent_mod.api, "system_chat"):
                self.a._maybe_plan_on_result()
        Thread.assert_not_called()
        self.assertFalse(slot.has_pending())

    def test_a_done_result_for_a_superseded_goal_does_not_close_the_current_one(self):
        # Identity is checked before the trigger: a stale done result must not
        # close a goal it never ran for.
        #
        # KILLS: closing on `trigger == "done"` without comparing goals.
        self.a._plan_steps = []
        self.a._active_goal_id = "goal-B"
        self.a._result_slot.store("goal-A", {"text": "stale"}, "done")
        self.a._unbind_planner_script = mock.Mock(return_value=True)
        with mock.patch.object(self.agent_mod.threading, "Thread") as Thread:
            with mock.patch("builtins.print"), \
                 mock.patch.object(self.agent_mod.api, "system_chat") as chat:
                self.a._maybe_plan_on_result()
        Thread.assert_not_called()
        chat.assert_not_called()
        self.assertEqual(self.a._active_goal_id, "goal-B",
                         "goal B was running and must survive A's stale result")
        self.a._unbind_planner_script.assert_not_called()

    def test_no_pending_result_makes_no_call(self):
        # The property: a pass with nothing pending starts no call.
        #
        # NOTE (measured, 2026-11-22): the `has_pending` guard is NO LONGER
        # redundant. It used to be, because `may_call`'s `no-result` branch
        # caught the empty slot. The done-close change reads `slot.peek()`
        # before `may_call`, so removing the guard raises TypeError on a None
        # unpack -- this test errors, it does not merely fail. The guard is
        # the enforcement, not defence in depth.
        self.a._plan_steps = []
        with mock.patch.object(self.agent_mod.threading, "Thread") as Thread:
            self.a._maybe_plan_on_result()
        Thread.assert_not_called()

    def _run_pass(self, new_msgs):
        """One loop pass' planner branch, as the loop (:3521) has it.

        The REAL `_run_planner_for_pass`, `_maybe_plan` and
        `_maybe_plan_on_result` are used, so a
        change to either reds these tests. Two fakes sit below them, in
        threaded things only: the planner's Thread, whose start calls
        `_run_orchestrator`, and the HTTP api. So "a call started, with what
        text" is read off the hand-off between the two, not from the thread
        body. The local `planner.decompose` is faked so a planner path may
        finish; it starts no thread, so it shows up as no hand-off.
        """
        # The pass reaches the legacy planner branch (agent.py:938-939) after
        # the hand-off, so the planner itself is faked and only that hand-off
        # -- `Thread` made with the task -- is real and recorded.
        self.a.model = "test-model"
        self.a._get_my_inventory_summary = lambda: ""
        with mock.patch.object(self.agent_mod, "planner") as planner:
            class Answer(list):
                script = None   # no program: the step list is what follows
            planner.decompose.return_value = Answer(["look around"])
            return self._pass_body(new_msgs)

    def _pass_body(self, new_msgs):
        # Read by `_maybe_plan`: the task board (agent.py:568) and
        # consuming the message (agent.py:517).
        self.a._current_task_id = None
        self.a.chat_history = []
        self.a._following_player = None
        # Read by `_maybe_plan` (agent.py:675) and by the legacy planner
        # branch (:938), which the shadow plan write also touches.
        self.a.semantic_mem = None
        self.a._cached_inventory = []
        self.a._l4_escalations = 0
        self.a.conversation_history = []
        self.a._shadow_plan_write = mock.Mock()
        self.a._consume_message = mock.Mock()
        # The hand-off into the planner's thread is the thing measured, so it
        # is the one fake: recording `Thread(args=(prompt, role))` where the
        # task is made, instead of starting it.
        prompts = []

        def thread(**kw):
            prompts.append(kw["args"][0])
            return mock.Mock()

        with mock.patch.object(self.agent_mod, "api", mock.Mock()), \
                mock.patch.object(self.agent_mod.threading, "Thread", thread), \
                mock.patch("builtins.print"):
            self.a._run_planner_for_pass(new_msgs)
        return prompts

    def test_a_player_message_wins_the_pass(self):
        # 3.6: a player message wins a pass -- the message reaches L3 and the
        # older result waits for a pass of its own.
        #
        # HONEST LIMIT (measured): this pass shape cannot red the guard. The
        # player's message is not address-parsed (no "#" prefix, so it is not
        # "for you"), so `_maybe_plan` only decomposes it; no thread starts.
        # With the guard inverted (`if True`) the result entry still makes no
        # call, because `_maybe_plan` left a non-empty `_plan_steps` and the
        # entry returns on it. An inverted guard here is undetectable from
        # outside, so this test pins the outcome rather than a mutant: the
        # message is what reached L3, the result is still queued, and no
        # second call was made. The guard's other side is pinned by
        # `test_a_pass_with_no_message_delivers_the_result`.
        self.a._is_chat_message = lambda text: True
        self.a._reply_in_character = mock.Mock()
        self.a._plan_steps = []
        self.a._result_slot = self.agent_mod.ResultSlot()
        self.a._result_slot.store("", {"text": "a red flower"}, "escalate")
        prompts = self._run_pass(["Player: scout the hill"])
        self.assertEqual(prompts, [], "the legacy planner path hands no task "
                                      "to a thread")
        self.assertNotIn("a red flower", self.a._plan_instruction,
                         "the player's message, not the result, reached L3")
        self.assertTrue(self.a._result_slot.has_pending(),
                        "the result waits for a pass of its own")

    def test_a_pass_with_no_message_delivers_the_result(self):
        # The other branch of the same predicate: with no message, the
        # result's call is the one that starts.
        # KILLS: a guard that never lets the result entry run.
        self.a._plan_steps = []
        self.a._result_slot = self.agent_mod.ResultSlot()
        self.a._result_slot.store("", {"text": "a red flower"}, "escalate")
        prompts = self._run_pass([])
        self.assertEqual(len(prompts), 1)
        self.assertIn("a red flower", prompts[0])

    def test_consecutive_results_each_reach_the_planner(self):
        # A2 (2026-11-25): no per-bot 4/hour cap and no 15-minute cooldown on
        # result-triggered calls. Five consecutive results each start a
        # planner thread; none is held. Serialisation (a live plan) is the
        # only bound left, and that is tested separately.
        #
        # KILLS: any re-introduced rate cap or cooldown in `may_call`.
        self.a._plan_steps = []
        self.a._result_slot = self.agent_mod.ResultSlot()
        calls = []

        class Thread:
            def __init__(self, **kw):
                calls.append(kw)

            def start(self):
                pass

        with mock.patch.object(self.agent_mod.threading, "Thread", Thread):
            for _ in range(5):
                self.a._result_slot.store("", {"text": "found"}, "escalate")
                with mock.patch("builtins.print") as pr:
                    self.a._maybe_plan_on_result()
        self.assertEqual(len(calls), 5, "every result must reach the planner")
        self.assertFalse(self.a._result_slot.has_pending())
        printed = " ".join(str(c.args[0]) for c in pr.call_args_list)
        self.assertNotIn("hour-cap", printed)
        self.assertNotIn("cooldown", printed)

    def test_a_result_arriving_mid_plan_is_queued_not_injected(self):
        # KILLS: starting a second planner while one is live, which would put
        # two planners on one bot. The result must survive the wait.
        self.a._plan_steps = ["step-1"]
        self.a._result_slot.store("", {"text": "x"}, "escalate")
        with mock.patch.object(self.agent_mod.threading, "Thread") as Thread:
            self.a._maybe_plan_on_result()
        Thread.assert_not_called()
        self.assertTrue(self.a._result_slot.has_pending(),
                        "a queued result must stay parked for a later pass")


class NoPlannerPathMintsAGoalIdTest(unittest.TestCase):
    """3.9: the planner never mints a goal id; replace keeps the existing one."""

    def setUp(self):
        agent_mod = _agent_module()
        self.agent_mod = agent_mod
        self.a = agent_mod.BotRunner.__new__(agent_mod.BotRunner)
        # __init__ never ran, so supply the guard it would have created.
        self.a._script_say_guard = agent_mod.ScriptSayGuard()
        # __init__ never ran; the result hand-back now unbinds the planner
        # script, and that path takes this lock.
        self.a._lock = threading.Lock()
        self.a.name = "Scout"
        self.a._script_hold_seq = 4
        self.a._script_hold = {"goal_id": "chat:Player:mine#4", "goal_text": "mine"}
        self.a._run_orchestrator = mock.Mock()
        self.a._result_slot = agent_mod.ResultSlot()

    def test_a_result_call_carries_the_existing_goal_and_mints_none(self):
        # The result-triggered call re-enters the orchestrator with the goal
        # the hold names; the sequence counter must not move.
        #
        # KILLS: minting a fresh id for a result-triggered call (a new id
        # whose release could never match the hold, or match a later goal).
        with mock.patch.object(self.agent_mod.threading, "Thread",
                               side_effect=lambda **kw: mock.Mock()) as Thread, \
                mock.patch("builtins.print"):
            self.a._plan_with_result({"text": "x"}, "done", "chat:Player:mine#4")
        kw = Thread.call_args.kwargs
        self.assertEqual(kw["kwargs"]["goal_id"], "chat:Player:mine#4")
        self.assertEqual(self.a._script_hold_seq, 4, "no id was minted")

    def test_a_replace_outcome_keeps_the_goal_id(self):
        # "Replace" (lead's call): a second goal replaces the hold and keeps
        # the id the first one had. The minting function is called by
        # `_maybe_plan` alone, on a player message.
        #
        # KILLS: a replace that mints a new id.
        self.a._begin_script_hold("chat:Player:mine#4", "replace me")
        self.assertEqual(self.a._script_hold["goal_id"], "chat:Player:mine#4")
        self.assertEqual(self.a._script_hold_seq, 4)


class PlannerForPassDeliversItsGoalIdTest(unittest.TestCase):
    """`_run_planner_for_pass` must carry the held goal id into its call (F-1).

    The reviewer deleted the goal id from the delivery record and 81 tests
    stayed green, because every earlier test checked the slot's predicate or
    the individual helpers and none drove the entry the loop actually calls.
    This drives `_run_planner_for_pass` itself, and reads the goal off the
    boundary that consumes it: `_run_orchestrator`'s `goal_id`, whose only use
    is `_end_script_hold(goal_id or None)`.

    The rate tests that used to live here (the 4/hour cap and the 15-minute
    cooldown) went with the behaviour when owner A2 removed it on 2026-11-25.
    """

    def setUp(self):
        agent_mod = _agent_module()
        self.agent_mod = agent_mod
        self.a = agent_mod.BotRunner.__new__(agent_mod.BotRunner)
        # __init__ never ran, so supply the guard it would have created.
        self.a._script_say_guard = agent_mod.ScriptSayGuard()
        self.a._lock = threading.Lock()
        self.a.name = "Scout"
        self.a.profile = {}
        self.a._plan_steps = []
        self.a._plan_instruction = ""
        self.a._result_slot = agent_mod.ResultSlot()
        self.a._script_hold = None
        self.a._maybe_plan = mock.Mock()
        self.plan_calls = []

        def fake_orchestrator(task_text, sender="", order_id="",
                              order_kind="", goal_id=""):
            self.plan_calls.append({"text": task_text, "goal_id": goal_id})
            # A real run finishes and `_maybe_plan_on_result` refuses only
            # while `_plan_steps` is non-empty, so leave it empty for the
            # next pass.
            self.a._plan_steps = []

        self.a._run_orchestrator = fake_orchestrator

    def _pass(self, value="a red flower", goal_id=""):
        """One pass with no message and `value` pending. Returns True if it planned."""
        self.a._result_slot.store(goal_id, {"text": value, "truncated": False}, "escalate")
        before = len(self.plan_calls)
        with mock.patch("builtins.print"):
            self.a._run_planner_for_pass([])
        return len(self.plan_calls) > before

    def test_consecutive_results_are_all_delivered(self):
        """A2: no rate cap or cooldown -- record_call alone gates repeats.

        KILLS: dropping `slot.record_call()` from the delivery -- then every
        pass plans, but the result is never consumed.
        """
        for n in range(1, 6):
            self.assertTrue(self._pass(f"r{n}"),
                            f"result {n} must be delivered: {self.plan_calls!r}")
        self.assertFalse(self.a._result_slot.has_pending(),
                         "each delivered result is consumed")

    def test_the_goal_the_delivery_is_attributed_to_turns_it_red(self):
        # KILLS: passing a constant or empty goal_id to `_plan_with_result` --
        # the reviewer's exact deletion, which left 81 tests green.
        #
        # The hold is the fallback that names the goal when no active id is
        # set (a goal that never reached the orchestrator); the active id is
        # the primary record and is covered separately.
        self.a._active_goal_id = ""
        self.a._script_hold = {"goal_id": "goal-A", "goal_text": "t"}
        self.assertTrue(self._pass(goal_id="goal-A"))
        self.assertEqual(self.plan_calls[0]["goal_id"], "goal-A",
                         f"the planner call must carry the held goal: "
                         f"{self.plan_calls!r}")
        self.assertIn("Script result (escalate)", self.plan_calls[0]["text"])
        self.assertIn("a red flower", self.plan_calls[0]["text"])

    def test_two_bots_each_receive_their_own_result(self):
        # F-5, kept without the clock: with the rate bound gone there is no
        # cooldown to share, but a slot shared at module level would still be
        # wrong -- the second bot's result would overwrite or be refused by
        # the first bot's. Two real BotRunners, each with its own ResultSlot,
        # both driven through _run_planner_for_pass.
        b = self.agent_mod.BotRunner.__new__(self.agent_mod.BotRunner)
        b._script_say_guard = self.agent_mod.ScriptSayGuard()
        b._lock = threading.Lock()
        b.name = "B"
        b.profile = {}
        b._plan_steps = []
        b._plan_instruction = ""
        b._result_slot = self.agent_mod.ResultSlot()
        b._script_hold = None
        b._maybe_plan = mock.Mock()
        calls_b = []
        b._run_orchestrator = lambda *a, **k: calls_b.append(a[0])

        b._result_slot.store("", {"text": "r", "truncated": False}, "escalate")
        with mock.patch("builtins.print"):
            b._run_planner_for_pass([])
        self.assertTrue(self._pass("r"))
        self.assertEqual(len(calls_b), 1, f"bot B: {calls_b!r}")
        self.assertEqual(len(self.plan_calls), 1,
                         f"the second bot must get its own call: {self.plan_calls!r}")


class BoundScriptKeepsRunningTest(unittest.TestCase):
    """4b.1: the tick loop re-enters a bound script on every pass while its
    goal is unfinished, and never re-enters a held one.

    Spec: survive-night-reachable, "A bound script keeps running until it
    reports done". The r8s1 log (agent.log:201-213) is the shape these
    reproduce: bind, one tick, then nothing but the L1 fallback to the
    deadline.
    """

    def setUp(self):
        agent_mod = _agent_module()
        self.agent_mod = agent_mod
        self.a = agent_mod.BotRunner.__new__(agent_mod.BotRunner)
        self.a._lock = threading.Lock()
        self.a.name = "Scout"
        self.a.profile = {}
        self.a._script_say_guard = agent_mod.ScriptSayGuard()
        self.a._script_loaded = True
        self.a._script_halted_for_stop = False
        self.a._script_hold = None
        self.a._script_idle_run = 0
        self.a._script_active_run = 0
        self.a._planner_script = "while(true){}"
        self.a._active_goal_id = "goal-1"
        self.a._l3_orchestrator_dispatch = mock.Mock(
            return_value="COMPLETED IDLE {}")
        self.a._run_directive = mock.Mock(return_value={"success": True})
        self.a._plan_steps = []
        self.a._plan_instruction = ""

    def _tick_that_waits(self):
        """A script reporting done:false -- 'waiting for dawn'.

        The fixture is the shape `ScriptTick.tick()` ACTUALLY returns for a
        script that chose not to act: `handled=True` (the script ran and made
        a decision), `actions=[]`, and `last_result` carrying the raw
        `{"text","truncated"}` slot. An earlier version of this test used
        `handled=False`, which returns at the `not handled` branch well above
        the wait exemption -- it asserted a wait while exercising the
        fall-through path, and its mutant survived.
        """
        calls = []

        class Stub:
            # A REAL reported wait: the verdict is parsed from JSON with a
            # boolean `done` (script_tick.result_verdict). An earlier version
            # used the prose "waiting for night to end", which parses to None
            # -- "no verdict" -- so `_reported_a_wait` was False and the test
            # exercised the silent-tick path, not the waiting one. Its mutant
            # survived for exactly that reason.
            last_result = {"text": '{"done": false, "reason": "waiting for night"}',
                           "truncated": False}
            last_deliveries = []

            def tick(_self):
                calls.append(1)
                return (True, [], [], "ok")

        self.a._script_tick = Stub()
        return calls

    def test_a_waiting_script_survives_a_pass(self):
        """KILLS: unbinding a script that reported done:false. The wait IS
        the goal; discarding the binding here is the r8s1 failure."""
        calls = self._tick_that_waits()
        with mock.patch("builtins.print"):
            self.a._run_script_tick()
        self.assertEqual(len(calls), 1)
        # The binding must still be there for the next pass.
        self.assertTrue((getattr(self.a, "_planner_script", "") or "").strip(),
                        "a waiting script was unbound; its goal can never end")

    def test_the_script_is_called_again_on_the_next_pass(self):
        """KILLS: the r8s1 defect -- one tick then never again. Two passes
        must produce two runner calls."""
        calls = self._tick_that_waits()
        with mock.patch("builtins.print"):
            self.a._run_script_tick()
            self.a._run_script_tick()
            self.a._run_script_tick()
        self.assertEqual(len(calls), 3,
                         "the bound script was not re-entered on later "
                         "passes; the goal would sit open with nothing "
                         "evaluating it (r8s1)")

    def test_a_held_script_is_not_dispatched(self):
        """4b.3(d): a hold wins over the re-entry. Re-ticking must not become
        a second driver on a goal the planner owns."""
        calls = self._tick_that_waits()
        self.a._script_hold = {"goal_id": "goal-2", "text": "planner owns it"}
        with mock.patch("builtins.print"):
            result = self.a._run_script_tick()
        self.assertEqual(len(calls), 0,
                         "a held script was ticked: two drivers on one goal")
        self.assertIs(result, self.agent_mod.SCRIPT_HELD)

    def test_a_stopped_script_gets_no_tick(self):
        """The player's stop wins over re-entry too."""
        calls = self._tick_that_waits()
        self.a._script_halted_for_stop = True
        with mock.patch("builtins.print"):
            self.a._run_script_tick()
        self.assertEqual(len(calls), 0, "a stopped script was ticked")


class ScriptGoalCloseRecordsCompleteTest(unittest.TestCase):
    """4b.2: a script goal closing on done:true leaves a REAL plan_close
    carrying status "complete", archived, exactly like a step-list goal.

    Spec: survive-night-reachable, "A bound script keeps running until it
    reports done" + "Plan archived on completion". Two consumers grade on
    these bytes: round_trip.py:91/:290 (a missing close reads as "no
    plan_close observed" and a SUCCEEDING trial grades as failure) and
    output_evals/extract.py:310 (no_label, the call drops out of the rate).
    """

    def setUp(self):
        agent_mod = _agent_module()
        self.agent_mod = agent_mod
        self.tmp = tempfile.mkdtemp(prefix="botplans-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self._saved = {k: os.environ.get(k) for k in
                       ("AIBOT_PLANS_DIR", "AIBOT_TRAJECTORY_DIR")}
        os.environ["AIBOT_PLANS_DIR"] = os.path.join(self.tmp, "plans")
        os.environ["AIBOT_TRAJECTORY_DIR"] = os.path.join(self.tmp, "traj")
        self._reload_store_modules()
        self.addCleanup(self._restore_env)

        self.a = agent_mod.BotRunner.__new__(agent_mod.BotRunner)
        self.a.name = "Scout"
        self.a._lock = threading.Lock()
        self.a._current_task_id = None
        self.a._plan_steps = []
        self.a._plan_step_idx = 0
        self.a._plan_instruction = ""
        self.a._active_goal_id = "goal-9"
        self.a._active_goal_text = "survive the night"
        self.a._script_hold = None
        self.a._script_tick = None
        self.a._planner_script = "while(true){}"

    def _reload_store_modules(self):
        import importlib
        for mod in ("plan_store", "trajectory_log"):
            if mod in sys.modules:
                importlib.reload(sys.modules[mod])

    def _restore_env(self):
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._reload_store_modules()

    def _write_executing_plan(self):
        plan_store = sys.modules["plan_store"]
        Plan = self.agent_mod._Plan
        plan = Plan(task="survive the night", bot="Scout",
                    created_at="2026-12-10T00:00:00", status="executing",
                    subtasks=[], current_subtask_id=0)
        plan.meta["handed_to_script"] = True
        plan_store.write(plan)
        return plan

    def test_done_true_writes_a_complete_plan_close(self):
        """KILLS: deleting the recording call (the reviewer's blocker)."""
        plan_store = sys.modules["plan_store"]
        trajectory_log = sys.modules["trajectory_log"]
        plan = self._write_executing_plan()
        with mock.patch("builtins.print"):
            self.a._close_result_goal(
                "goal-9", {"done": True, "text": "survived the night"})

        records = [json.loads(ln) for ln in
                   (trajectory_log._path()).read_text().splitlines() if ln.strip()]
        closes = [r for r in records if r.get("type") == "plan_close"]
        self.assertEqual(len(closes), 1,
                         f"a script goal closed with no plan_close: {records!r}")
        self.assertEqual(closes[0]["status"], "complete",
                         f"the close must be 'complete', not "
                         f"{closes[0]['status']!r}: round_trip.py:91 and "
                         "extract.py:310 both grade on the word")
        self.assertEqual(closes[0]["plan_ref"], plan.created_at)
        self.assertEqual(closes[0]["task"], "survive the night")

    def test_the_plan_is_archived_not_left_current(self):
        """The spec's "Plan archived on completion": _current.json must not
        survive as the live plan of a finished goal."""
        plan_store = sys.modules["plan_store"]
        self._write_executing_plan()
        with mock.patch("builtins.print"):
            self.a._close_result_goal("goal-9", {"done": True, "text": "ok"})
        self.assertIsNone(plan_store.read("Scout"),
                          "the finished plan is still the bot's current plan")
        archived = list(plan_store.ARCHIVE.glob("Scout*"))
        self.assertTrue(archived, f"no archived copy in {plan_store.ARCHIVE}")

    def test_the_goal_state_is_still_cleared(self):
        """Recording must not displace the close's own cleanup."""
        self._write_executing_plan()
        with mock.patch("builtins.print"):
            self.a._close_result_goal("goal-9", {"done": True, "text": "ok"})
        self.assertEqual(self.a._active_goal_id, "")
        self.assertIsNone(self.a._planner_script)

    def test_the_plan_is_read_before_the_goal_state_is_cleared(self):
        """Ordering is load-bearing: the plan_close must be written while the
        plan it references is the one that was live when the goal closed.

        Honest scope: this is a pin, not a mutant, and it cannot be killed by
        reordering today's close. `_unbind_planner_script` clears only
        _planner_script/_script_tick under a lock and never touches plan_store,
        so moving the record after the unbind changes nothing observable. It
        guards against a FUTURE close step that rotates _current.json before
        the read, which the other tests here cannot see because they only
        check that a record exists."""
        plan_store = sys.modules["plan_store"]
        seen = {}

        trajectory_log = sys.modules["trajectory_log"]
        real_log = trajectory_log.log_plan_close

        def _spy(*a, **kw):
            seen["record"] = kw
            return real_log(*a, **kw)

        self._write_executing_plan()
        # The live plan's identity, captured before the close runs.
        live = plan_store.read("Scout")
        self.assertIsNotNone(live, "fixture did not write a live plan")
        with mock.patch.object(trajectory_log, "log_plan_close", _spy):
            with mock.patch("builtins.print"):
                self.a._close_result_goal("goal-9", {"done": True, "text": "ok"})
        rec = seen.get("record")
        self.assertIsNotNone(rec, "no plan_close was logged at all")
        self.assertEqual(
            rec.get("plan_ref"), live.created_at,
            "plan_close references a plan other than the one that was live "
            "when the goal closed: the read did not precede the unbind")
        self.assertEqual(rec.get("bot"), "Scout")
        self.assertEqual(rec.get("status"), "complete")

    def test_a_recording_failure_still_closes_the_goal(self):
        """A broken recorder must not leave the goal forever open."""
        self._write_executing_plan()
        plan_store = sys.modules["plan_store"]
        with mock.patch.object(plan_store, "write",
                               side_effect=OSError("disk gone")):
            with mock.patch("builtins.print"):
                self.a._close_result_goal("goal-9", {"done": True, "text": "ok"})
        self.assertEqual(self.a._active_goal_id, "",
                         "a recording error left the goal open")


class ScriptIdleIsSentButNotPolledTest(unittest.TestCase):
    """Task 4c (corrected): a script's IDLE is sent, never waited on.

    r10s1 (image d2a94f5, digest 142ad9c5) showed the real mechanism. The
    script's one IDLE dispatch at agent.log:168 was followed by L1's
    "Directive sent ... accepted" at :169 and then only "Standing by" lines to a
    860.3s trial death -- and no COMPLETED/FAILED dispatch result anywhere, which
    is the signature of a dispatch that never returned. `_run_directive` polls
    every directive to a terminal state and an IdleBehavior has none
    (plan_orchestrator.py:764: an IDLE directive "is 'stand by' and never
    finishes"), so the poll ran until DIRECTIVE_MAX_SECONDS.

    These tests pin both halves of the ruling: the IDLE still goes to the mod,
    and no poll happens.
    """

    def setUp(self):
        agent_mod = _agent_module()
        self.agent_mod = agent_mod
        self.a = agent_mod.BotRunner.__new__(agent_mod.BotRunner)
        self.a._lock = threading.Lock()
        self.a.name = "Scout"
        self.a.profile = {}
        self.a._stop_event = threading.Event()
        self.a._directive_missing_count = 0
        self.a.semantic_mem = None
        self.a._run_directive = agent_mod.BotRunner._run_directive.__get__(self.a)
        self.sent = []

    def _run(self, dtype, from_script=True):
        """Dispatch `dtype` through `_run_directive`.

        `from_script` defaults to True because this class is the SCRIPT path.
        The planner/L1 path passes False and is pinned by
        `PlannerIdleStillPollsTest` — the scoping flag is what keeps a
        planner-issued IDLE on its historic polled behaviour.
        """
        with mock.patch.object(self.agent_mod, "api", create=True), \
             mock.patch.object(self.agent_mod.api, "set_directive",
                               side_effect=lambda bot, dt, **kw: (
                                   self.sent.append(dt) or {"status": "accepted",
                                                            "directive": {"id": 1}})), \
             mock.patch.object(self.agent_mod.api, "system_chat"), \
             mock.patch.object(self.a, "_poll_directive") as poll, \
             mock.patch("builtins.print"):
            res = self.a._run_directive({"type": dtype},
                                        not_awaited_idle=from_script)
        return res, poll

    def test_an_idle_is_sent_and_not_polled(self):
        res, poll = self._run("IDLE")
        self.assertEqual(self.sent, ["IDLE"],
                         "the script's IDLE never reached the mod; the bot would "
                         "not actually stand idle")
        poll.assert_not_called()
        self.assertTrue(res.get("success"))

    def test_an_idle_dispatch_emits_one_line_that_is_not_completed(self):
        """The spec forbids a COMPLETED result for an IDLE before the deadline.

        Driving the real dispatch layer, not `_run_directive` alone: the second
        result line and its wording are added there, so a test that stopped at
        `_run_directive` could not see the double push or the COMPLETED word.
        """
        lines = []
        with mock.patch.object(self.agent_mod, "api", create=True), \
             mock.patch.object(self.agent_mod.api, "set_directive",
                               side_effect=lambda bot, dt, **kw: (
                                   self.sent.append(dt) or {"status": "accepted",
                                                            "directive": {"id": 1}})), \
             mock.patch.object(self.agent_mod.api, "system_chat"), \
             mock.patch.object(self.a, "_poll_directive") as poll, \
             mock.patch("telemetry.push",
                        side_effect=lambda *a, **k: lines.append(a[-1])), \
             mock.patch("builtins.print"):
            out = self.agent_mod.BotRunner._l3_orchestrator_dispatch_impl(
                self.a, {"kind": "IDLE"}, from_script=True)
            poll.assert_not_called()
        directive_lines = [ln for ln in lines if "IDLE" in str(ln)]
        self.assertEqual(len(directive_lines), 1,
                         f"one dispatch must log one result line, got {lines!r}")
        self.assertNotIn("COMPLETED", str(out),
                         "an IDLE is sent, not awaited; COMPLETED claims work "
                         "finished and contradicts the r10s1 scenario")
        self.assertNotIn("FAILED", str(out))
        self.assertIn("SENT", str(out))

    def test_the_idle_tick_returns_instead_of_blocking(self):
        """The r10s1 signature: the dispatch must return."""
        with mock.patch.object(self.agent_mod.api, "set_directive",
                               return_value={"status": "accepted",
                                             "directive": {"id": 1}}), \
             mock.patch.object(self.agent_mod.api, "system_chat"), \
             mock.patch.object(self.a, "_poll_directive") as poll, \
             mock.patch("builtins.print"):
            out = self.a._l3_orchestrator_dispatch({"kind": "IDLE"},
                                                   from_script=True)
        poll.assert_not_called()
        self.assertIsInstance(out, str)
        self.assertFalse(out.startswith("FAILED"),
                         f"the idle dispatch reported failure: {out}")

    def test_a_work_directive_is_still_polled(self):
        """Only IDLE skips the poll; real work keeps waiting for completion."""
        res, poll = self._run("GOTO")
        self.assertEqual(self.sent, ["GOTO"])
        poll.assert_called_once()

    def test_an_active_idle_is_not_re_sent(self):
        with mock.patch.object(self.a, "_idle_is_active", return_value=True), \
             mock.patch.object(self.agent_mod.api, "set_directive") as send, \
             mock.patch.object(self.agent_mod.api, "system_chat"), \
             mock.patch("builtins.print"):
            res = self.a._run_directive({"type": "IDLE"},
                                        not_awaited_idle=True)
        send.assert_not_called()
        self.assertTrue(res.get("success"))

    def test_an_active_idle_does_not_suppress_work(self):
        """A work directive replaces the idle and is sent+polled normally."""
        with mock.patch.object(self.a, "_idle_is_active", return_value=True), \
             mock.patch.object(self.agent_mod.api, "set_directive",
                               return_value={"status": "accepted",
                                             "directive": {"id": 2}}) as send, \
             mock.patch.object(self.agent_mod.api, "system_chat"), \
             mock.patch.object(self.a, "_poll_directive",
                               return_value={"success": True}) as poll, \
             mock.patch("builtins.print"):
            self.a._run_directive({"type": "GOTO"})
        send.assert_called_once()
        poll.assert_called_once()

    def test_an_unreadable_status_falls_back_to_sending(self):
        """Guard the callee: a failed read must not silently refuse to idle.

        `_idle_is_active` reads the mod; if that read raises, the caller must
        still send. Exercised through the real `_idle_is_active`, not a mock of
        it, so the guard in the callee is what is under test.
        """
        with mock.patch.object(self.agent_mod, "api", create=True), \
             mock.patch.object(self.agent_mod.api, "get_brain",
                               side_effect=RuntimeError("mod down")), \
             mock.patch.object(self.agent_mod.api, "set_directive",
                               return_value={"status": "accepted",
                                             "directive": {"id": 1}}) as send, \
             mock.patch.object(self.agent_mod.api, "system_chat"), \
             mock.patch("builtins.print"):
            res = self.a._run_directive({"type": "IDLE"},
                                        not_awaited_idle=True)
        send.assert_called_once()
        self.assertTrue(res.get("success"))


class PlannerIdleStillPollsTest(unittest.TestCase):
    """An IDLE the PLANNER or L1 sends is still polled to completion.

    The script path sends an IDLE that must not be awaited (r10s1). That is not
    true of every IDLE: `plan_orchestrator.py:932-967` guards the IDLE-only and
    trailing-IDLE shapes, but a MID-LIST IDLE (`[CHANNEL, IDLE, MINE]`) is
    deliberately dispatched because dropping it "would change when the
    remaining work is ordered after it" (plan_orchestrator.py:966). Those
    callers reach `_run_directive` at agent.py:1730 (impl) and agent.py:5090
    (L1 step) and must keep the historic behaviour: send, then poll.

    Keying the no-poll rule on the IDLE type alone silently changed both. This
    class is the regression test for that; the mutant is dropping
    `not_awaited_idle` from the two guards in `_run_directive`.
    """

    def setUp(self):
        agent_mod = _agent_module()
        self.agent_mod = agent_mod
        self.a = agent_mod.BotRunner.__new__(agent_mod.BotRunner)
        self.a._lock = threading.Lock()
        self.a.name = "Scout"
        self.a.profile = {}
        self.a._stop_event = threading.Event()
        self.a._directive_missing_count = 0
        self.a.semantic_mem = None
        self.a._run_directive = agent_mod.BotRunner._run_directive.__get__(self.a)
        self.sent = []

    def _dispatch(self, directive, **kwargs):
        with mock.patch.object(self.agent_mod, "api", create=True), \
             mock.patch.object(self.agent_mod.api, "set_directive",
                               side_effect=lambda bot, dt, **kw: (
                                   self.sent.append(dt) or {"status": "accepted",
                                                            "directive": {"id": 1}})), \
             mock.patch.object(self.agent_mod.api, "system_chat"), \
             mock.patch.object(self.a, "_poll_directive",
                               return_value={"success": True,
                                             "progress": {"counters": {}}}) as poll, \
             mock.patch.object(self.a, "_store_success_memory"), \
             mock.patch("builtins.print"):
            out = self.agent_mod.BotRunner._l3_orchestrator_dispatch_impl(
                self.a, directive, **kwargs)
        return out, poll

    def test_a_planner_idle_is_polled(self):
        """from_script=False (the planner's dispatch_fn): send, then wait."""
        out, poll = self._dispatch({"kind": "IDLE"}, from_script=False)
        self.assertEqual(self.sent, ["IDLE"])
        poll.assert_called_once()
        self.assertIn("COMPLETED", str(out),
                      "with the fix scoped to the script path, a planner IDLE "
                      "must still report the polled COMPLETED result")

    def test_the_default_is_the_planner_behaviour(self):
        """`dispatch_fn` calls with one argument; the default must not idle."""
        out, poll = self._dispatch({"kind": "IDLE"})
        self.assertEqual(self.sent, ["IDLE"])
        poll.assert_called_once()

    def test_an_l1_idle_is_polled(self):
        """The L1 step path calls `_run_directive` directly (agent.py:5090)."""
        with mock.patch.object(self.agent_mod, "api", create=True), \
             mock.patch.object(self.agent_mod.api, "set_directive",
                               side_effect=lambda bot, dt, **kw: (
                                   self.sent.append(dt) or {"status": "accepted",
                                                            "directive": {"id": 1}})), \
             mock.patch.object(self.agent_mod.api, "system_chat"), \
             mock.patch.object(self.a, "_poll_directive",
                               return_value={"success": True,
                                             "progress": {"counters": {}}}) as poll, \
             mock.patch.object(self.a, "_store_success_memory"), \
             mock.patch("builtins.print"):
            self.a._run_directive({"type": "IDLE"})
        self.assertEqual(self.sent, ["IDLE"])
        poll.assert_called_once()

    def test_a_planner_idle_is_not_subject_to_send_once(self):
        """Send-once is a script-path rule too; a planner IDLE always sends."""
        with mock.patch.object(self.a, "_idle_is_active", return_value=True), \
             mock.patch.object(self.agent_mod, "api", create=True), \
             mock.patch.object(self.agent_mod.api, "set_directive",
                               return_value={"status": "accepted",
                                             "directive": {"id": 1}}) as send, \
             mock.patch.object(self.agent_mod.api, "system_chat"), \
             mock.patch.object(self.a, "_poll_directive",
                               return_value={"success": True,
                                             "progress": {"counters": {}}}), \
             mock.patch.object(self.a, "_store_success_memory"), \
             mock.patch("builtins.print"):
            self.a._run_directive({"type": "IDLE"})
        send.assert_called_once()


class UnawaitedIdleDoesNotCountAsSpinTest(unittest.TestCase):
    """An IDLE sent but not awaited must not accrue to the spin counter.

    Spec: survive-night-reachable, "A script that keeps idling stays bound
    (r11s1 shape)". `_run_script_tick` counts every dispatch that is not
    FAILED toward SCRIPT_REPEAT_MAX (agent.py:125). Before 76f1c44 an IDLE
    blocked and never returned, so it could not reach that counter; once it
    returns at once, counting it made five correct idle ticks look exactly
    like a script spinning on one action whose completion never fires. The
    r11s1 log shows the consequence: "yielding goal (spin: the same action
    completed 5 times in a row)" at :180-199, a re-plan with zero subtasks,
    and a timeout at 865.2 s.

    The mutant is counting the unawaited IDLE again: append it to ran_keys
    unconditionally.
    """

    def setUp(self):
        agent_mod = _agent_module()
        self.agent_mod = agent_mod
        self.a = agent_mod.BotRunner.__new__(agent_mod.BotRunner)
        self.a._lock = threading.Lock()
        self.a.name = "Scout"
        self.a.profile = {}
        self.a._script_say_guard = agent_mod.ScriptSayGuard()
        self.a._script_loaded = True
        self.a._script_halted_for_stop = False
        self.a._script_hold = None
        self.a._script_idle_run = 0
        self.a._script_active_run = 0
        self.a._planner_script = "while(true){}"
        self.a._active_goal_id = "goal-1"
        # __new__ skips __init__, so the slot the tick path stores into must be
        # built here. Without it every tick raised AttributeError, was swallowed
        # by the loop's `except Exception` ("a script must never kill the
        # loop"), and returned False -- so this test passed on a tick that never
        # ran. Found by tracing _script_repeat_count, which stayed None.
        self.a._result_slot = self.agent_mod.ResultSlot()
        # The script path's honest result for an IDLE: sent, not awaited.
        self.a._l3_orchestrator_dispatch = mock.Mock(
            return_value="SENT IDLE idle (not awaited)")
        self.a._plan_steps = []
        self.a._plan_instruction = ""
        self.yields = []
        self.a._yield_script_to_planner = lambda reason: self.yields.append(reason)

    def _idle_script(self):
        """A script bound to a goal that dispatches IDLE every tick.

        `actions` carry `kind`, which is what the dispatch loop reads and what
        `_is_idle_kind` checks -- a `{"type": "IDLE"}` fixture would pass
        through the loop untouched and prove nothing.
        """
        class Stub:
            last_result = {"text": '{"done": false, "reason": "waiting for night"}',
                           "truncated": False}
            last_deliveries = []
            last_action_seqs = [1]

            def tick(_self):
                return (True, [{"kind": "IDLE"}], [], "ok")

        return Stub()

    def test_five_idle_ticks_do_not_count_as_spin(self):
        """KILLS: counting an unawaited IDLE toward the SPIN bound. Five is
        exactly SCRIPT_REPEAT_MAX, so the old behaviour spun on tick 5.

        Narrowed when the idle+wait requirement landed. This fixture's stub
        reports `{done:false, reason:"waiting for night"}` -- the r12s1 shape --
        so under "An IDLE order in flight does not take the pass from its
        script" it ALSO trips the IDLE bound at SCRIPT_IDLE_MAX and yields. That is the
        other requirement working, not this one regressing. Asserting
        `yields == []` conflated the two bounds; this test guards the SPIN
        bound, so it asserts that bound specifically.
        """
        self.a._script_tick = self._idle_script()
        with mock.patch("builtins.print"):
            for _ in range(6):
                self.a._run_script_tick()
        self.assertFalse(
            any("spin" in r for r in self.yields),
            "an unawaited IDLE was counted toward the SPIN bound -- the "
            f"r11s1 regression: {self.yields}")
        # The idle bound firing is a different requirement, and it must say so
        # in its own words so the two are never read as one.
        for r in self.yields:
            self.assertIn("idle:", r,
                          f"unexpected yield outside the idle bound: {r!r}")
        self.assertTrue((getattr(self.a, "_planner_script", "") or "").strip(),
                        "the idle script was unbound")

    def test_real_work_still_trips_the_spin_bound(self):
        """KILLS: exempting too much. A non-IDLE action repeating
        SCRIPT_REPEAT_MAX times must still yield -- the guard this change
        must not disarm."""
        class Stub:
            last_result = {"text": '{"done": false, "reason": "still going"}',
                           "truncated": False}
            last_deliveries = []
            last_action_seqs = [1]

            def tick(_self):
                return (True, [{"kind": "GOTO", "x": 1, "y": 64, "z": 2}], [], "ok")

        self.a._script_tick = Stub()
        self.a._l3_orchestrator_dispatch = mock.Mock(return_value="COMPLETED GOTO {}")
        with mock.patch("builtins.print"):
            for _ in range(6):
                self.a._run_script_tick()
        self.assertTrue(
            any("spin" in r for r in self.yields),
            "a script re-completing the SAME non-IDLE action six times was "
            f"not yielded; the spin guard was disarmed: {self.yields}")


class ScriptWorldClockIsLoggedTest(unittest.TestCase):
    """Every script tick logs the world clock it decided on.

    Spec: survive-night-reachable, "A script tick records the world clock it
    decided on". r11s1 could not be diagnosed because the only is_night in the
    log was text inside the dumped script source; nothing recorded what the
    snapshot actually held.
    """

    def _helper(self):
        from script_tick import ScriptTick
        return ScriptTick._log_world_clock.__get__(object())

    def _capture(self, envelope):
        import io, contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self._helper()(envelope)
        return buf.getvalue()

    def test_logs_day_time_and_is_night(self):
        out = self._capture({"state": {"world": {"day_time": 13024,
                                                 "is_night": True}}})
        self.assertIn("day_time=13024", out)
        self.assertIn("is_night=True", out)

    def test_null_is_night_is_not_daytime(self):
        # The trap: a snapshot that cannot report the clock must not read as
        # day. repr keeps None distinct from False in the log.
        out = self._capture({"state": {"world": {"day_time": None,
                                                 "is_night": None}}})
        self.assertIn("is_night=None", out)
        self.assertNotIn("is_night=False", out)

    def test_missing_world_says_so(self):
        out = self._capture({"state": {}})
        self.assertIn("carried no world", out)

    def test_no_envelope_prints_a_line_not_a_crash(self):
        out = self._capture(None)
        self.assertIn("is_night=None", out)

    def test_the_real_tick_calls_the_logger(self):
        # Drives the call site, not the helper: the four tests above would
        # stay green if `tick()` stopped calling it at all.
        from unittest import mock
        from script_tick import ScriptTick

        tick = ScriptTick.__new__(ScriptTick)
        tick._source = "night continues"
        tick.last_logs = []
        tick._build_snapshot = lambda: (
            {"state": {"world": {"day_time": 13024, "is_night": True}}}, [])
        tick._api = mock.Mock()
        tick._bot = "Scout"
        tick.queries = {}
        logged = mock.Mock()
        tick._log_world_clock = logged
        try:
            tick.tick()
        except Exception:
            pass  # later stages need a runner; the call site is what we check
        logged.assert_called_once()


class AnIdleOnlyTickThatReportsAWaitIsAReportedWaitTest(unittest.TestCase):
    """r12s1 shape: the script waits AND idles, so the exemption never fired.

    Script ed6f5db3 issued `api.do("IDLE")` on every daytime tick while
    returning `{done:false, reason:"Waiting for night to fall"}`. The
    reported-wait exemption sits inside `if not actions:` (agent.py:4353), and
    an IDLE makes `actions` non-empty, so a script that waited correctly still
    idle-yielded at SCRIPT_IDLE_MAX and lost the goal before dawn.

    The scenarios pinning this are under the spec requirement "An IDLE order in
    flight does not take the pass from its script". Such a tick is the silent
    reported-wait branch's shape -- reset the idle run, count once, return --
    so it never accrues and never reaches SCRIPT_IDLE_MAX. Its bound is the
    goal's per-task deadline, not five ticks.
    """

    def setUp(self):
        agent_mod = _agent_module()
        self.agent_mod = agent_mod
        self.a = agent_mod.BotRunner.__new__(agent_mod.BotRunner)
        self.a._lock = threading.Lock()
        self.a.name = "Scout"
        self.a.profile = {}
        self.a._script_say_guard = agent_mod.ScriptSayGuard()
        self.a._script_loaded = True
        self.a._script_halted_for_stop = False
        self.a._script_hold = None
        self.a._script_idle_run = 0
        self.a._script_active_run = 0
        self.a._planner_script = "while(true){}"
        self.a._active_goal_id = "goal-1"
        self.a._result_slot = self.agent_mod.ResultSlot()
        self.a._l3_orchestrator_dispatch = mock.Mock(
            return_value="SENT IDLE idle (not awaited)")
        self.a._plan_steps = []
        self.a._plan_instruction = "survive one night"
        self.yields = []
        self.a._yield_script_to_planner = lambda reason: self.yields.append(reason)

    def _idle_script(self, text='{"done": false, "reason": "Waiting for night to fall"}'):
        """A tick whose ONLY action is a script IDLE, carrying `text` as the
        script's reported result.

        The action dict is produced by the REAL translate+bind path
        (`{"seq","call","directive","args"}` -> `{"kind":"IDLE"}`) rather than
        hand-written, and asserted here: a fixture that names its own shape can
        pass while the producer emits a different one.
        """
        from script_tick import translate_runner_actions
        from action_binding import bind_actions
        pairs, refs, _ = translate_runner_actions(
            [{"seq": 1, "call": "do", "directive": "IDLE", "args": {}}])
        bound, bind_refs = bind_actions([b for b, _ in pairs])
        self.assertEqual(refs, [], "fixture: the IDLE record was refused")
        self.assertEqual(bind_refs, [], "fixture: the IDLE did not bind")
        self.assertEqual(bound, [{"kind": "IDLE"}], "fixture: not an IDLE")

        class Stub:
            last_result = {"text": text, "truncated": False}
            last_deliveries = []
            last_action_seqs = [1]

            def tick(_self):
                return (True, list(bound), [], "ok")

        return Stub()

    def _ticks(self, n):
        with mock.patch("builtins.print"):
            for _ in range(n):
                self.a._run_script_tick()

    def test_an_idle_that_reports_a_wait_never_accrues(self):
        """KILLS: making an idle+wait tick accrue toward SCRIPT_IDLE_MAX.

        The pass must reset the idle run, exactly as the silent reported-wait
        branch does, so no count of waiting passes can reach the bound. Run
        past the bound on purpose -- no count of waiting passes may reach it.

        What this pins is the RESET, not the return: with the reset intact the
        counter is 0 whether or not the pass returns early, because the
        fall-through path also zeroes it. r12s1 does not exhibit this shape --
        its script dispatched a single IDLE and was yielded by the spin bound --
        so this is a reachable-by-construction defect, not a measured one.
        """
        self.a._script_tick = self._idle_script()
        self._ticks(self.agent_mod.SCRIPT_IDLE_MAX + 2)
        self.assertEqual(self.yields, [],
                         "a script that idled AND reported a wait was yielded "
                         f"for idleness at {self.agent_mod.SCRIPT_IDLE_MAX}+ "
                         f"ticks: {self.yields}")
        # Reset-and-return: the production counter never accumulates, because
        # the pass returns before counting. This is the exemption, not a broken
        # bound -- the silent branch at agent.py:4411 behaves identically.
        self.assertEqual(
            self.a._script_idle_run, 0,
            "the idle run accrued across idle+wait ticks; such a pass must "
            "reset and return, so no count can reach the bound")

    def test_an_idle_wait_pass_does_not_dispatch_its_idle(self):
        """KILLS: deleting the early return from the idle+wait exemption.

        The return is not what exempts -- the reset is, and the fall-through
        path resets too. What the return actually skips is the DISPATCH LOOP,
        which sends each action through `_l3_orchestrator_dispatch`. A waiting
        pass that fell through would dispatch its IDLE as work every tick.

        That is the shape r10s1 measured only in part, and this test does not
        claim more than the mutant proves: r10s1's stand-still order did reach
        the mod as a directive, but nothing recorded a WAITING pass reaching
        the dispatch loop. What the mutant proves is what this asserts -- the
        fall-through path calls dispatch and the return does not.
        """
        self.a._script_tick = self._idle_script()
        with mock.patch.object(
                self.a, "_l3_orchestrator_dispatch") as dispatched:
            with mock.patch("builtins.print"):
                self.a._run_script_tick()
        self.assertEqual(
            dispatched.call_count, 0,
            "an IDLE-only pass that reports a wait fell through to the "
            "dispatch loop: its stand-still IDLE was dispatched as work, so "
            "the early return was lost")

    def test_an_idle_that_reports_a_verdict_is_not_a_wait(self):
        """The exemption must not swallow a finished or failed script. Only an
        explicit `done:false` is a reported wait (`result_verdict`); `done:true`
        is a met goal and plain text carries no verdict at all.

        Observed through ACCUMULATION, which is exactly what the exemption
        changes. Such a tick falls through to the dispatch path, and that path
        already resets the idle run ("Dispatching anything resets the idle
        run"), so it never accrues and never yields -- a pre-existing rule this
        requirement does not touch and must not claim. Asserting a yield here
        would be asserting the bound on a path that never had one. What must
        hold is the NEGATIVE of the exemption: the counter stays down, so the
        tick is treated as work rather than as a wait.
        """
        for text in ('{"done": true, "reason": "Survived the night"}',
                     "no verdict here"):
            with self.subTest(text=text):
                self.yields = []
                self.a._script_idle_run = 0
                self.a._script_tick = self._idle_script(text=text)
                self._ticks(self.agent_mod.SCRIPT_IDLE_MAX + 1)
                self.assertEqual(
                    self.a._script_idle_run, 0,
                    f"{text!r} is not a reported wait, so the exemption must "
                    "not classify it as one; the idle run accrued to "
                    f"{self.a._script_idle_run}")

    def test_a_long_wait_is_not_bounded_by_the_idle_bound(self):
        """A reported wait outlives SCRIPT_IDLE_MAX by design.

        The wait's bound is the goal's per-task deadline. A five-tick bound
        ends a script that is correctly waiting for night, which is exactly
        what r12s1 measured.
        """
        self.a._script_tick = self._idle_script()
        self._ticks(self.agent_mod.SCRIPT_IDLE_MAX * 3)
        self.assertEqual(
            self.yields, [],
            f"a script waiting for night was yielded for idleness after "
            f"{self.agent_mod.SCRIPT_IDLE_MAX * 3} ticks: {self.yields}")


class TheScriptResultIsLoggedPerTickTest(unittest.TestCase):
    """Requirement: a script tick logs the result it produced (r12s1).

    r12s1 could not be diagnosed offline because the script's own result was
    never logged: the trial printed clock lines and nothing else, so "reported
    done:false" and "reported nothing" were indistinguishable. Read-only.
    """

    def test_the_script_tick_logs_done_reason(self):
        """Driven through the REAL tick, not by calling the logger.

        Calling `_log_script_result()` directly passes with the call site
        deleted -- verified: removing `self._log_script_result()` from `tick()`
        left the direct-call version green. The requirement is that a tick
        LOGS its result, so the tick is what has to run.
        """
        script_tick = importlib.import_module("script_tick")
        wire = {"contract_version": 1, "status": "ok", "script_revision": "r",
                "actions": [], "cpu_ms": 1, "wall_ms": 2, "host_calls": 0,
                "heap_peak_bytes": 0, "memory_out": None, "logs": [],
                "logs_dropped": 0, "cold": False,
                "result": {"text": '{"done": true, "reason": "survived the night"}',
                           "truncated": False}}
        st = script_tick.ScriptTick(_Any(), "Scout", "api.log('hi')",
                                    post=lambda path, data=None, **kw: wire)
        lines = []
        with mock.patch("builtins.print",
                        side_effect=lambda *a, **k: lines.append(" ".join(map(str, a)))):
            st.tick()
        text = "\n".join(lines)
        self.assertIn("result:", text,
                      "a tick that produced a result did not log it")
        self.assertIn("done=True", text, f"the result line did not report done: {text}")
        self.assertIn("survived the night", text,
                      f"the result line did not report the reason: {text}")

    def test_a_missing_result_is_visibly_missing(self):
        """An absent result must not read as a verdict.

        r12s1's whole question was whether the script returned `done:false` at
        dawn or returned nothing. Those must differ on the log, so the absence
        gets its own word ("none") rather than a `done=` field populated with
        a null that a reader would parse as "not done".
        """
        script_tick = importlib.import_module("script_tick")
        tick = script_tick.ScriptTick.__new__(script_tick.ScriptTick)
        tick._bot = "Scout"
        tick.last_result = None
        lines = []
        with mock.patch("builtins.print",
                        side_effect=lambda *a, **k: lines.append(" ".join(map(str, a)))):
            tick._log_script_result()
        text = "\n".join(lines)
        self.assertIn("result: none", text,
                      "an absent result was not visibly absent")
        self.assertNotIn("done=false", text,
                         "an absent result must not read as a done:false "
                         f"verdict: {text!r}")


class TheResultConsumerIsNotSilentTest(unittest.TestCase):
    """Requirement: every return in the result-consumer path is observable.

    r12s1 logged ZERO `[Evaluator/result]` lines for a whole trial, so "nothing
    was ever held" could not be told from "held and consumed". The
    goal-changed line already existed; the early returns did not.
    """

    def setUp(self):
        agent_mod = _agent_module()
        self.agent_mod = agent_mod
        self.a = agent_mod.BotRunner.__new__(agent_mod.BotRunner)
        self.a.name = "Scout"
        self.a._result_slot = agent_mod.ResultSlot()
        self.a._plan_steps = []

    def _lines(self, fn):
        out = []
        with mock.patch("builtins.print",
                        side_effect=lambda *a, **k: out.append(" ".join(map(str, a)))):
            fn()
        return "\n".join(out)

    def test_an_empty_slot_says_so(self):
        text = self._lines(self.a._maybe_plan_on_result)
        self.assertIn("/result]", text,
                      f"an empty result slot returned silently: {text!r}")

    def test_a_held_result_says_so(self):
        self.a._result_slot.store("goal-1", {"text": "x"}, "continue")
        self.a._plan_steps = [{"step": 1}]
        text = self._lines(self.a._maybe_plan_on_result)
        self.assertIn("/result]", text,
                      f"a result held for a running planner returned silently: {text!r}")

    def test_a_consumed_result_names_the_goal_it_was_matched_to(self):
        """The requirement logs the goal id on the consumer's line, not on the
        per-tick result line, because `ScriptTick` does not own the goal. The done path and the delivery line each name a goal, but a
        result that is consumed and then refused by the caps -- or whose
        trigger is not `done` -- used to pass through naming none, so "held
        under a stale goal id" and "held under the right one" read the same.
        r12s1 asked that question of a dawn result and the log could not
        answer it.
        """
        self.a._active_goal_id = "goal-7"
        self.a._result_slot.store("goal-7", {"text": '{"done": false}'},
                                  "continue")
        # Assert at the point the line is printed rather than after a full
        # dispatch: this fixture models the consumer up to the decision, and
        # `_plan_with_result` needs a bound planner it does not have. Stopping
        # here keeps the test on the line it pins instead of testing the
        # dispatch machinery as a side effect.
        out = []
        with mock.patch("builtins.print",
                        side_effect=lambda *a, **k: out.append(" ".join(map(str, a)))):
            with mock.patch.object(self.a, "_plan_with_result"):
                self.a._maybe_plan_on_result()
        text = "\n".join(out)
        # Pin the `consumed` line BY NAME. The `delivering` line further down
        # also carries the goal id and predates this requirement, so a bare
        # "goal-7 appears somewhere" assertion passes with the new line
        # deleted -- mutant-tested: it survived. The consumed line is the one
        # that fires on EVERY held result, including the ones the caps then
        # refuse and the ones whose trigger is not `done`, which is exactly
        # the silence that made r12s1's missing dawn result unanswerable.
        consumed = [l for l in out if "consumed" in l]
        self.assertEqual(len(consumed), 1,
                         f"the consumed-result line did not print once: {text!r}")
        self.assertIn("goal-7", consumed[0],
                      f"the consumed-result line did not name its goal: {text!r}")

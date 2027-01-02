"""A script bot obeys a player order, then resumes its routine.

Spec: openspec/changes/script-bots-obey-chat-orders/specs/bot-coded-agents/spec.md
      (Requirement: A Script Bot Obeys A Player Order, Then Resumes Its Routine).

These do NOT run a bot or a network call. They exercise the real `BotRunner`
methods on an instance built through `__new__` (the same fixture shape as
`test_agent_script_branch.py`), with a stub ScriptTick and a mocked
`_run_orchestrator`.

Each test names the behaviour it would catch being removed, so a mutant that
deletes the hold, the ack or the bound turns the matching test red.
"""
from __future__ import annotations

import importlib
import os
import sys
import threading
import time
import types
import unittest
from unittest import mock

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

# Same module stubs as test_agent_script_branch, so the REAL agent.py loads
# here in a clean seat instead of skipping the whole suite.
from test_agent_script_branch import _Mod, _STUBS  # noqa: E402

for _m in _STUBS:
    sys.modules.setdefault(_m, _Mod(_m))
sys.modules["psycopg2"].extras = sys.modules["psycopg2.extras"]


def _agent_module():
    return importlib.import_module("agent")


def _make_runner(agent_mod, name="Forge"):
    a = agent_mod.BotRunner.__new__(agent_mod.BotRunner)
    a._lock = threading.Lock()
    a.name = name
    a.profile = {}
    a.model = "test-model"
    a._script_tick = None
    a._script_loaded = True
    a._script_say_guard = agent_mod.ScriptSayGuard()
    a._l3_orchestrator_dispatch = mock.Mock(return_value="COMPLETED")
    a._run_directive = mock.Mock(return_value={"success": True})
    a._script_hold = None
    a._script_hold_ts = 0.0
    a._script_hold_seq = 0
    a._script_halted_for_stop = False
    a._following_player = None
    a._plan_steps = []
    a._plan_step_idx = 0
    a._plan_instruction = ""
    a._l1_failed_steps = set()
    a._all_failed_steps = set()
    a._current_task_id = None
    a._awaiting_taskboard = False
    a._active_goal_id = ""
    a._active_goal_text = ""
    a._replan_goal_id = ""
    a._replan_attempts = 0
    a._orch_cancel = None
    a._orch_stop_pending = False
    a.conversation_history = []
    a.chat_history = []
    a.semantic_mem = None
    a._task_sender = ""
    a._goal_generation = 0
    a._script_repeat_key = None
    a._script_repeat_count = 0
    return a


class _StubTick:
    def __init__(self, result=(True, [{"kind": "STORE_ALL"}], [], "ok")):
        self.result = result
        self.calls = 0

    def tick(self):
        self.calls += 1
        return self.result


class ScriptOrderHoldTest(unittest.TestCase):
    """The core: an accepted order holds the script and releases it."""

    def setUp(self):
        self.agent_mod = _agent_module()
        self.a = _make_runner(self.agent_mod)
        self.stub = _StubTick()
        self.a._script_tick = self.stub

    def test_order_holds_the_script_then_resumes_when_goal_is_terminal(self):
        # Put an order on the hold the way _maybe_plan's L3 acceptance does.
        goal_id = self.a._new_goal_id("alice", "come here")
        self.a._begin_script_hold(goal_id, "come here")

        # While the goal runs the tick is held: SCRIPT_HELD, no dispatch.
        held = self.a._run_script_tick()
        self.assertIs(held, self.agent_mod.SCRIPT_HELD)
        self.assertEqual(self.stub.calls, 0)

        # The owning goal ends -> the hold releases -> next tick dispatches.
        self.assertTrue(self.a._end_script_hold(goal_id))
        self.assertTrue(self.a._run_script_tick())
        self.assertEqual(self.stub.calls, 1,
                         "the script must resume after its goal ends")

    def test_no_order_leaves_the_script_unchanged(self):
        # No hold at all: the very first tick dispatches, exactly as before.
        self.assertTrue(self.a._run_script_tick())
        self.assertEqual(self.stub.calls, 1)
        self.assertIsNone(self.a._script_hold)

    def test_second_order_owns_the_hold_and_the_first_exit_does_not_release_it(self):
        g1 = self.a._new_goal_id("alice", "mine iron")
        self.a._begin_script_hold(g1, "mine iron")
        g2 = self.a._new_goal_id("alice", "come here")
        self.a._begin_script_hold(g2, "come here")

        # The first goal's run ends late: its release must be a no-op.
        self.assertFalse(self.a._end_script_hold(g1))
        self.assertIs(self.a._run_script_tick(), self.agent_mod.SCRIPT_HELD)
        self.assertEqual(self.stub.calls, 0)

        # Only the newest goal's terminal exit resumes the script.
        self.assertTrue(self.a._end_script_hold(g2))
        self.assertTrue(self.a._run_script_tick())
        self.assertEqual(self.stub.calls, 1)

    def _accept_order(self, sender, text):
        """Drive the real L3 acceptance path of _maybe_plan for one message."""
        started = []
        with mock.patch.object(self.agent_mod, "_l3_path_enabled", return_value=True), \
             mock.patch.object(self.agent_mod, "shared_state") as ss, \
             mock.patch.object(self.agent_mod, "api") as api, \
             mock.patch.object(self.agent_mod.threading, "Thread") as T:
            api.chat = mock.Mock()
            T.side_effect = lambda *a, **k: mock.Mock(start=lambda: started.append(k.get("kwargs", {}).get("goal_id")))
            self.a._maybe_plan([f"{sender}: {text}"])
        started += [t.kwargs.get("kwargs", {}).get("goal_id") for t in T.call_args_list]
        return {"hold": self.a._script_hold, "started": started,
                "api_chat": api.chat.call_args_list}

    def test_glasses_order_takes_the_same_path_as_typed_chat(self):
        # The glasses route injects the text as sender "glasses" (system_chat
        # "[glasses] ..." then inject_chat). It reaches the same acceptance.
        # Use an order that is NOT a nav shortcut ("come here" would be caught
        # by the pre-scan's FOLLOW shortcut, which is a different path).
        typed = self._accept_order("alice", "mine some iron and bring it here")
        self.a._script_hold = None
        glasses = self._accept_order("glasses", "mine some iron and bring it here")
        self.assertIsNotNone(typed["hold"], "typed chat must hold the script")
        self.assertIsNotNone(glasses["hold"], "a glasses order must hold the script")
        self.assertEqual(glasses["hold"].get("goal_text"), typed["hold"].get("goal_text"))
        self.assertEqual(len(glasses["api_chat"]), 1, "a glasses order is acknowledged too")

    def test_accepting_an_order_acknowledges_in_chat(self):
        calls = []
        with mock.patch.object(self.agent_mod.api, "chat",
                               side_effect=lambda *a: calls.append(a)):
            self.a._ack_player_order("alice", "come here")
        self.assertEqual(len(calls), 1, "one ack line per accepted order")
        self.assertEqual(calls[0][0], "Forge")
        self.assertIn("alice", calls[0][1])

    def test_stuck_goal_cannot_hold_the_script_forever(self):
        g = self.a._new_goal_id("alice", "mine iron")
        self.a._begin_script_hold(g, "mine iron")
        # Age the hold past the bound.
        self.a._script_hold_ts = time.time() - (self.agent_mod.SCRIPT_HOLD_MAX_S + 5)
        # The backstop releases and the same tick dispatches the routine.
        self.assertTrue(self.a._run_script_tick())
        self.assertEqual(self.stub.calls, 1)
        self.assertIsNone(self.a._script_hold,
                          "the bound must release the hold")

    def test_non_script_bot_is_unchanged(self):
        # A bot with no script tick returns False from _run_script_tick and
        # never sets a hold.
        self.a._script_tick = None
        self.assertFalse(self.a._run_script_tick())
        self.assertIsNone(self.a._script_hold)


if __name__ == "__main__":
    unittest.main()

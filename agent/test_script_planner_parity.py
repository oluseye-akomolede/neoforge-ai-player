"""coded-agents task 3.3: a script action behaves like the planner's.

Both paths dispatch through the SAME function, `BotRunner._l3_orchestrator_dispatch`:

  * the PLANNER path passes it as `dispatch_fn` to `plan_orchestrator`, which
    calls `dispatch_fn(d)` with a directive dict (plan_orchestrator.py:9/545/
    572/763);
  * the SCRIPT path calls it directly at agent.py:3896 with
    `directive = dict(act)`, where `act` is a BOUND action
    `{"kind": KIND, **allowed_args}` (action_binding.py:82).

Parity is structural (one callee). What this test PROVES and what it ASSUMES
(reviewer finding on c1ff2cc, coded-agents 3.3):

PROVEN -- once a directive reaches the seam, the SAME dispatcher body runs on
both paths. `_both` hands each path the bound `_l3_orchestrator_dispatch` off a
real BotRunner with only the network/escalation/_run_directive boundary
patched, so the body's real transforms (the api.set_directive key filter, the
LOCATE share_with defaulting, the kind->type rename, the STORE_ALL->VAULT_STORE
special case) execute for both. The outcome test pins the literal body output
(`COMPLETED STORE_ALL {}`), and body mutants (short-circuit, raise, key-filter
disabled, LOCATE-default disabled) each redden it -- so it cannot pass by two
paths agreeing on a wrong answer.

PROVEN -- the SCRIPT call site at agent.py:3896 still targets this function:
that line lives inside `_run_script_tick`, which the harness runs for real, so
changing :3896 to call anything else reddens the suite (measured: mutating it
gives 4 FAIL + 1 ERROR).

ASSUMED -- the PLANNER call site at agent.py:2202
(`dispatch_fn=self._l3_orchestrator_dispatch`). It lives inside
`_run_plan_orchestrator_task`, which the harness does NOT run: it drives
`plan_orchestrator._step` and wires the dispatcher in as the `dispatcher`
argument, so substituting :2202 with a different callable would NOT redden it
(measured on c1ff2cc: a `lambda d: "COMPLETED " + ...` stub there left 5 OK).
That one line is verified by inspection. Pinning it needs a driver that runs
`_run_plan_orchestrator_task`, larger than a parity check warrants.
"""
from __future__ import annotations

import os
import sys
import threading
import types
import unittest
from unittest import mock

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)


# agent.py imports fastapi/psycopg2/uvicorn at module scope. Stub them so the
# REAL agent.py loads and the REAL methods run -- copied verbatim from
# test_agent_script_branch.py, the established pattern in this suite.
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


_STUBS = (
    "psycopg2", "psycopg2.extras", "uvicorn", "fastapi", "fastapi.responses",
    "fastapi.staticfiles", "fastapi.middleware", "fastapi.middleware.cors",
    "pydantic", "starlette.responses", "python_multipart",
)
for _m in _STUBS:
    sys.modules.setdefault(_m, _Mod(_m))
sys.modules["psycopg2"].extras = sys.modules["psycopg2.extras"]

import plan_orchestrator
import l3_planner
from plan_schema import Plan, Subtask


def _plan():
    """A minimal plan with one subtask, as the planner path expects."""
    return Plan(
        task="store the ore", bot="scout",
        created_at="2026-11-13T00:00:00", status="executing",
        subtasks=[Subtask(id=1, description="s1", criteria="",
                          status="pending", attempts=0)],
        current_subtask_id=1,
    )


def _planner_dispatched_directives(directives, dispatcher):
    """Drive the REAL planner `_step` and return (dicts_passed, results).

    `dispatcher` is the shared BotRunner._l3_orchestrator_dispatch. We record
    exactly what `_step` hands it, mirroring test_dispatch_must_start._run_step.
    """
    passed, results = [], []

    def fake_exec(**kw):
        return ([dict(d) for d in directives], "call-1")

    def recording_dispatch(d):
        passed.append(d)
        r = dispatcher(d)
        results.append(r)
        return r

    plan = _plan()
    sub = plan.subtasks[0]
    patches = [
        mock.patch.object(l3_planner, "call_exec", side_effect=fake_exec),
        mock.patch.object(plan_orchestrator.plan_store, "write"),
        mock.patch.object(plan_orchestrator.telemetry, "push"),
        mock.patch.object(plan_orchestrator, "evaluate_criteria",
                          return_value=(False, "mock", "not satisfied")),
    ]
    for p in patches:
        p.start()
    try:
        plan_orchestrator._step(
            plan, sub, "m", recording_dispatch, lambda: "world", dim_list=[],
            cancel_event=None)
    finally:
        for p in reversed(patches):
            p.stop()
    return passed, results


def _script_dispatched_directives(tick_action, dispatcher, agent_mod):
    """Drive the REAL script `_run_script_tick` and return (dicts_passed, results)."""
    a = agent_mod.BotRunner.__new__(agent_mod.BotRunner)
    a._lock = threading.Lock()
    a.name = "Scout"
    a.profile = {}
    a._script_tick = None
    a._script_say_guard = agent_mod.ScriptSayGuard()
    a._script_loaded = True
    a._script_hold = None
    a._code_time = agent_mod.CodeTimeMeter()

    passed, results = [], []
    script_kwargs = []

    def recording_dispatch(d, **kwargs):
        # The script path passes `from_script=True` -- that keyword is how a
        # script's IDLE is told apart from a planner's. A stand-in that refused
        # it made the tick raise TypeError and fall back to the planner, so the
        # harness must accept and record it or it would be testing the fallback.
        script_kwargs.append(dict(kwargs))
        passed.append(d)
        r = dispatcher(d)
        results.append(r)
        return r

    a._l3_orchestrator_dispatch = recording_dispatch
    a._run_directive = mock.Mock(return_value={"success": True})

    class Stub:
        def tick(_self):
            return (True, [dict(tick_action)], [], "ok")

    a._script_tick = Stub()
    a._run_script_tick()
    return passed, results


class ScriptPlannerParityTest(unittest.TestCase):

    def setUp(self):
        import agent as agent_mod
        self.agent_mod = agent_mod

    def _both(self, action):
        """Run one action down each path against the REAL shared dispatcher,
        and return (planner_passed, script_passed, planner_results, script_results)."""
        # Use the real dispatcher for outcome parity. It performs I/O, so stub
        # the network boundary to a deterministic COMPLETED for the same
        # directive on both paths -- parity is about the ARGUMENT and the
        # dispatcher, not the mod's reply.
        real = self.agent_mod.BotRunner._l3_orchestrator_dispatch

        def make_dispatcher():
            br = self.agent_mod.BotRunner.__new__(self.agent_mod.BotRunner)
            br.name = "Scout"
            br.profile = {}
            br._task_sender = ""
            br._run_directive = mock.Mock(return_value={"success": True, "reason": "ok"})

            def disp(d, **kwargs):
                with mock.patch.object(self.agent_mod, "api", mock.Mock()):
                    with mock.patch.dict(sys.modules, {"escalation": mock.Mock()}):
                        return real(br, d, **kwargs)
            return disp

        p_pass, p_res = _planner_dispatched_directives([action], make_dispatcher())
        s_pass, s_res = _script_dispatched_directives(
            action, make_dispatcher(), self.agent_mod)
        return p_pass, s_pass, p_res, s_res

    def _params_reaching_run_directive(self, action):
        """The params dict the REAL dispatcher body hands to _run_directive, for
        each path. Captures the body's own transforms -- the key filter and the
        LOCATE share_with defaulting -- which an outcome-only assertion cannot
        see (STORE_ALL maps to VAULT_STORE and returns before that tail)."""
        real = self.agent_mod.BotRunner._l3_orchestrator_dispatch

        def make_dispatcher(sink):
            br = self.agent_mod.BotRunner.__new__(self.agent_mod.BotRunner)
            br.name = "Scout"
            br.profile = {}
            br._task_sender = "alice"
            br._run_directive = mock.Mock(
                side_effect=lambda params, **kw: (sink.append(dict(params)),
                                            {"success": True, "reason": "ok"})[1])

            def disp(d, **kwargs):
                with mock.patch.object(self.agent_mod, "api", mock.Mock()):
                    with mock.patch.dict(sys.modules, {"escalation": mock.Mock()}):
                        return real(br, d, **kwargs)
            return disp

        p_seen, s_seen = [], []
        _planner_dispatched_directives([action], make_dispatcher(p_seen))
        _script_dispatched_directives(action, make_dispatcher(s_seen), self.agent_mod)
        return p_seen, s_seen

    def test_same_action_reaches_dispatcher_with_same_arguments(self):
        action = {"kind": "STORE_ALL"}
        p_pass, s_pass, _, _ = self._both(action)
        self.assertEqual(len(p_pass), 1, f"planner dispatched {p_pass!r}")
        self.assertEqual(len(s_pass), 1, f"script dispatched {s_pass!r}")
        self.assertEqual(
            p_pass[0], s_pass[0],
            f"paths disagree on the directive: planner={p_pass[0]!r} "
            f"script={s_pass[0]!r}")
        self.assertEqual(p_pass[0], {"kind": "STORE_ALL"})

    def test_same_action_produces_same_outcome(self):
        action = {"kind": "STORE_ALL"}
        _, _, p_res, s_res = self._both(action)
        self.assertEqual(len(p_res), 1)
        self.assertEqual(len(s_res), 1)
        self.assertEqual(
            p_res[0], s_res[0],
            f"paths disagree on outcome: planner={p_res[0]!r} script={s_res[0]!r}")
        # Pin the outcome to what the REAL dispatcher body produces, not just
        # to the two paths agreeing. Agreeing is satisfied by both returning
        # the same wrong string -- a body mutant that short-circuits to
        # "FAILED MUTANT" would keep this test green if it only compared the
        # paths to each other. STORE_ALL is special-cased to VAULT_STORE and
        # _run_directive is mocked success, so the body's tail is deterministic.
        self.assertEqual(
            p_res[0], "COMPLETED STORE_ALL {}",
            f"planner outcome is not the real dispatcher's: {p_res[0]!r}")

    def test_bound_arguments_survive_on_both_paths(self):
        # A bound action carries its allowed args beside `kind`; both paths
        # must preserve them, or a script's coordinates/counts vanish on one.
        action = {"kind": "DROP", "target": "dirt"}
        p_pass, s_pass, _, _ = self._both(action)
        self.assertEqual(p_pass[0], action)
        self.assertEqual(s_pass[0], action)

    def test_key_filter_drops_stray_key_on_both_paths(self):
        # The dispatcher body drops any key not in api.set_directive's
        # signature before _run_directive. An outcome-only test cannot see this
        # (the stray key would just reach the callee). Pin it on both paths so
        # the body's filter is exercised, not bypassed.
        action = {"kind": "MINE", "target": "iron_ore", "stray_key": "x"}
        p_seen, s_seen = self._params_reaching_run_directive(action)
        for seen in (p_seen, s_seen):
            self.assertEqual(len(seen), 1)
            self.assertNotIn("stray_key", seen[0], "stray key reached the callee")
            self.assertEqual(seen[0].get("type"), "MINE")
            self.assertEqual(seen[0].get("target"), "iron_ore")

    def test_locate_defaults_share_with_on_both_paths(self):
        # The body defaults LOCATE's share_with to _task_sender. This is a body
        # behaviour with no outcome signal, so it is only observable by reading
        # what reaches _run_directive.
        action = {"kind": "LOCATE", "target": "end_city"}
        p_seen, s_seen = self._params_reaching_run_directive(action)
        for seen in (p_seen, s_seen):
            self.assertEqual(len(seen), 1)
            self.assertEqual((seen[0].get("extra") or {}).get("share_with"), "alice")


if __name__ == "__main__":
    unittest.main()

"""The o3 prerequisite clear must be DISPATCHED before the graded order.

test_task_suite pins that o3 carries a prereq_order; that is the declaration.
This pins the wiring: that run_round_trip actually sends it, first, in the same
pod, before the order under test. Without it a mutant that leaves the declared
field unread (or reads it after the order) stays green -- the same wiring gap
that survived once on ContainerPlaceBehavior's gate.

Driven through R.main with run_one mocked, so no pod and no server: the seam
test_round_trip.py already uses for its own dispatch assertions.
"""
import contextlib
import io
import os
import sys
import types
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
AGENT_ROOT = os.path.dirname(HERE)          # tests run from agent/
for _p in (AGENT_ROOT, HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import run_round_trip as R                      # noqa: E402
import eval_world as EW                         # noqa: E402
from testing.test_round_trip import _World      # noqa: E402  (the repo's world double)
import plan_orchestrator as OP                  # noqa: E402  (the agent's order parser)

INVENTORY_STUB = {"oak_log": 0}


def _ok_round_trip(**kw):
    base = dict(passed=True, observed=True, errors=[], order_id="o",
                accepted=True, plan_found=True, plan_matched=True,
                plan_close={"type": "plan_close", "status": "complete"},
                settled=True, strategy=None, strategy_matched=True,
                settle_reason="", plan_waited_s=0, declined="",
                decline_reason="", decline_waited_s=None, close_status="complete")
    base.update(kw)
    base["as_dict"] = lambda: {}
    return types.SimpleNamespace(**base)


class PrereqDispatchTest(unittest.TestCase):
    """run_one is called twice on the o3 path: prereq first, graded order second."""

    @staticmethod
    def _install(st, calls, surface_y=118):
        """Enter every patch on `st`; run_one records into `calls`.

        surface_y is what EW.read_surface_y reports -- the value the o3 prereq
        box is built from at run_round_trip.py:795/825. It is a float in
        production (read_surface_y returns float(y+1)), so the prereq order
        renders decimal corners and the agent's order parser must accept them.
        Default 118 keeps the pre-existing integer case intact.
        """
        world = _World()
        arena = types.SimpleNamespace(ok=True, failures=[],
                                      inventory_after={}, position_after={})

        def fake_run_one(w, task, **kw):
            calls.append(task)
            return _ok_round_trip()

        def p(obj, name, value):
            st.enter_context(mock.patch.object(obj, name, value))

        p(EW, "create_eval_world", lambda *a, **k: world)
        p(EW, "capture_pod_logs", lambda w, n: {"agent": [], "mc_server": []})
        p(EW, "sweep_leftovers",
          lambda *a, **k: {"pods_found": [], "pods_deleted": [],
                           "dbs_found": [], "dbs_deleted": [], "errors": []})
        p(EW, "destroy_eval_world", lambda w: None)
        p(EW, "measure_boot",
          lambda w, timeout_s=0: {"memory_peak_bytes": 1, "memory_anon_bytes": 1,
                                  "memory_inactive_file_bytes": 1, "boot_s": 1.0})
        p(R.OP, "assert_no_oom_kill",
          lambda w, limit_bytes=None: {"memory.max": "1", "oom": 0, "oom_kill": 0})
        p(EW, "mod_set_identity", lambda w: {"count": 1})
        p(EW, "assert_scoring_flags",
          lambda w: {"L4_ENABLED": False, "SKILL_AUTHOR_ENABLED": False})
        p(EW, "assert_db_reachable", lambda w: {"db_failures": 0, "healthy_lines": 1})
        p(EW, "read_inventory_counts", lambda w: dict(INVENTORY_STUB))
        p(R, "_set_bot_model", lambda w, m: {"model": m})
        p(EW, "agent_startup_evidence", lambda w: {"found": True, "line": "x"})
        p(EW, "reset_plan_memory", lambda w, t: {"clean": True})
        p(R.RT, "world_placeholders", lambda w, t: {"spawn": {"x": 0, "y": 118, "z": 0}})
        p(EW, "reset_arena", lambda w, x, y, z, **k: arena)
        p(EW, "read_surface_y", lambda w, b, x, y, z: surface_y)
        p(EW, "read_footprint_min_surface_y", lambda w, b, x, y, z, r: surface_y)
        p(EW, "displace_for_return", lambda w, **k: {"ok": True, "failures": []})
        p(R.RT, "read_trajectory", lambda w: [])
        p(EW, "read_bot_position", lambda w, b: {"x": 0, "y": 118, "z": 0})
        p(EW, "read_night_readings", lambda w, b, t: {})
        p(R.RT, "run_one", fake_run_one)

    def _run(self, task_name, surface_y=118):
        calls = []
        argv = ["--task", task_name, "--trial", "t1", "--json"]
        buf = io.StringIO()
        # ExitStack, not a `with a, b, c, ...` chain: ~20 patches in one chain
        # trips CPython's "too many statically nested blocks" at compile time.
        with contextlib.ExitStack() as st:
            self._install(st, calls, surface_y=surface_y)
            with contextlib.redirect_stdout(buf):
                R.main(argv)
        return calls, buf.getvalue()

    def test_o3_dispatches_the_prereq_before_the_graded_order(self):
        calls, _ = self._run("o3")
        self.assertGreaterEqual(
            len(calls), 2,
            "o3 must send a prerequisite order and then the order under test; "
            "only %d call(s) to run_one means the prereq was never dispatched"
            % len(calls))
        first, second = calls[0], calls[1]
        # The prereq is the clear_area order, rendered with the box it was given.
        # Assert on THAT text (the producer's wording), not a word I guessed:
        # it says "dig out ... the 5x5x5 area", and it must carry the box.
        self.assertIn("5x5x5 area", first.order_text,
                      "the FIRST order on the o3 path must be the clear order, "
                      "not the recall order: " + first.order_text)
        self.assertIn("(-2, 116, -2)", first.order_text,
                      "the prereq box must be the one computed for this trial: "
                      + first.order_text)
        self.assertNotEqual(first.order_text, second.order_text,
                            "the graded order must not be the prereq text")

    def test_a_task_without_a_prereq_dispatches_only_the_graded_order(self):
        calls, _ = self._run("give_and_count")
        self.assertEqual(len(calls), 1,
                         "a task that declares no prereq must run run_one once; "
                         "%d calls means a stray prereq was dispatched" % len(calls))

    def test_the_o3_prereq_renders_DECIMALS_from_the_float_surface_reading(self):
        """The o3 prereq clear is the live DECIMAL producer (lead 18:02Z).

        On the o3 path the prereq box is built at run_round_trip.py:795/825 from
        cy = EW.read_surface_y(...), which returns a float in production
        (eval_world: float(y+1)). box_y0 = cy - h stays float, and :843 does
        `prereq_order.format(**box)`, so the order sent to the bot reads
        "from (-2, 116.0, -2) to (2, 120.0, 2)" -- decimals, not integers. The
        agent-side order parser must therefore accept decimals or the clear
        origin never snaps on this path.

        Driven through the real R.main with read_surface_y mocked to a float, so
        this pin comes from the producer, not a hand-typed string. Mutant: an
        integer-only regex in _ORDER_CORNERS_RE -> the snap below returns None
        and this reddens (proven M7).
        """
        calls, _ = self._run("o3", surface_y=118.0)
        self.assertGreaterEqual(len(calls), 2, "o3 must dispatch the prereq")
        pre = calls[0].order_text
        # The producer's own render, decimals intact.
        self.assertIn("(-2, 116.0, -2)", pre,
                      "the float surface reading must render decimal corners "
                      "on the o3 path; got: " + pre)
        self.assertIn("(2, 120.0, 2)", pre,
                      "the high corner renders decimal too; got: " + pre)
        self.assertNotIn("116,", pre,
                         "a whole-numbered render here means the float was "
                         "truncated before .format: " + pre)
        # And the agent's parser actually snaps that decimal order to the true
        # min corner -- the whole point of accepting decimals.
        vol = OP._order_volume_from_text(pre)
        self.assertIsNotNone(vol,
                             "the agent parser must not return None on the real "
                             "decimal o3 order: " + pre)
        self.assertEqual((vol["x"], vol["y"], vol["z"]), (-2, 116, -2),
                         f"decimal corners must floor to the block cell: {vol}")
        self.assertEqual((vol["size"], vol["height"], vol["depth"]),
                         (5, 5, 5), f"decimal extent must be intact: {vol}")



if __name__ == "__main__":
    unittest.main()

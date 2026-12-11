"""Contracts for round_trip that do not need a cluster.

Each test names the mutant that must redden it.

KILLS:
  * plan_close matching on bot only (dropping the task-text check) ->
    test_close_matches_both_bot_and_task_text
  * counting a settlement as complete when the close was never seen ->
    test_incomplete_when_close_missing
  * reporting a result_text settlement as if it verified the world ->
    test_strategy_mismatch_is_reported_not_swallowed
  * dropping unparseable trajectory lines instead of surfacing them ->
    test_unparsed_trajectory_lines_are_counted_not_dropped
  * finding the plan by grepping the LOG instead of the event stream ->
    test_plan_is_read_from_the_event_stream_not_the_log
  * not filtering the event stream on bot ->
    test_another_bots_plan_does_not_match
  * accepting a plan whose text is not this order's ->
    test_a_plan_for_another_task_is_found_but_not_matched
"""
import contextlib
import io
import json
import os
import pathlib
import sys
import time
import types
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import round_trip as RT  # noqa: E402
import task_suite as TS  # noqa: E402


class _World:
    namespace = "minecraft-test"
    pod_name = "eval-unittest"
    bot_name = "Evaluator"
    test_db = "botmemory_test_unittest"
    pod_deadline_s = 4000
    # The value actually baked into the pod at creation (see EvalWorld); the
    # runner reads THIS for the report, never the recomputed property.
    pod_deadline_baked_s = 4000


def _records_jsonl(records):
    return "\n".join(json.dumps(r) for r in records) + "\n"


# The end-of-trial inventory is EVIDENCE the report carries, and it shells out
# to kubectl like assert_db_reachable does. The report tests below stub it for
# the same reason they stub the DB guard: they drive the report, not the pod.
# What the reading does with a reply is pinned by InventoryCountsTest.
INVENTORY_STUB = {"minecraft:oak_log": 5}


class CloseMatchTest(unittest.TestCase):
    def _run(self, records, needle="take 5 oak_log"):
        out = _records_jsonl(records)
        with mock.patch.object(RT, "read_trajectory", lambda w: [
                json.loads(x) for x in out.splitlines() if x.strip()]):
            return RT.wait_for_plan_close(_World(), "Evaluator", needle,
                                          timeout_s=0.01, poll_s=0.01)

    def test_close_matches_both_bot_and_task_text(self):
        """Another bot's close, or another task's close, is not this trial's."""
        recs = [
            {"type": "plan_close", "bot": "Forge", "task": "take 5 oak_log"},
            {"type": "plan_close", "bot": "Evaluator", "task": "place a table"},
            {"type": "plan_close", "bot": "Evaluator", "task": "take 5 oak_log"},
        ]
        got = self._run(recs)
        self.assertIsNotNone(got)
        self.assertEqual(got["task"], "take 5 oak_log")
        self.assertEqual(got["bot"], "Evaluator")

    def test_bot_alone_is_not_enough(self):
        recs = [{"type": "plan_close", "bot": "Evaluator", "task": "something else"}]
        self.assertIsNone(self._run(recs))


class CompletenessTest(unittest.TestCase):
    def _run_one(self, close, settled=True, strategy="world_state"):
        task = next(t for t in TS.TASKS if t.name == "give_and_count")

        class _Order:
            order_id = "42"
            text_expected = "take 5 oak_log and tell me when you have them"

        with mock.patch.object(RT.OP, "submit_order", lambda *a, **k: _Order()), \
             mock.patch.object(RT.OP, "wait_for_plan",
                               lambda *a, **k: {"found": True, "matched": True,
                                                "line": "", "waited_s": 1.0}), \
             mock.patch.object(RT, "wait_for_close", lambda *a, **k: (close, None)), \
             mock.patch.object(RT, "settle_in_pod",
                               lambda *a, **k: (settled, strategy, "because")):
            return RT.run_one(_World(), task, "t1", plan_timeout_s=1, close_timeout_s=1)

    def test_incomplete_when_close_missing(self):
        rt = self._run_one(close=None)
        self.assertTrue(rt.accepted)
        self.assertFalse(rt.observed)
        self.assertFalse(rt.passed)
        self.assertTrue(any("plan_close" in e for e in rt.errors))

    def test_passed_when_every_step_observed_and_designed(self):
        rt = self._run_one(close={"type": "plan_close", "bot": "Evaluator",
                                  "status": "complete"})
        self.assertTrue(rt.observed)
        self.assertTrue(rt.passed)

    def test_strategy_mismatch_is_reported_not_swallowed(self):
        """Settled by result_text when the task wanted world_state."""
        rt = self._run_one(close={"type": "plan_close", "status": "complete"},
                           strategy="result_text")
        self.assertTrue(rt.settled)
        self.assertFalse(rt.strategy_matched,
                         "a result_text settlement is NOT world coverage")
        self.assertFalse(rt.passed,
                         "observed and satisfied, but not by the designed path")

    def test_a_failed_close_is_observed_but_not_passed(self):
        """plan.status can be failed/cancelled: a close carrying it is not success."""
        for bad in ("failed", "cancelled", "handed_over", "executing"):
            with self.subTest(status=bad):
                rt = self._run_one(close={"type": "plan_close", "status": bad})
                self.assertTrue(rt.observed, "the step WAS seen")
                self.assertFalse(rt.passed, f"a {bad} close is not a pass")
                self.assertEqual(rt.close_status, bad)
                self.assertTrue(any("not 'complete'" in e for e in rt.errors))

    def test_an_unmatched_plan_is_not_a_pass(self):
        """A plan found for another bot / a stale event must not pass the run."""
        task = next(t for t in TS.TASKS if t.name == "give_and_count")

        class _Order:
            order_id = "42"
            text_expected = "take 5 oak_log and tell me when you have them"

        with mock.patch.object(RT.OP, "submit_order", lambda *a, **k: _Order()), \
             mock.patch.object(RT.OP, "wait_for_plan",
                               lambda *a, **k: {"found": True, "matched": False,
                                                "line": "", "waited_s": 1.0}), \
             mock.patch.object(RT, "wait_for_close",
                               lambda *a, **k: ({"type": "plan_close",
                                                 "status": "complete"}, None)), \
             mock.patch.object(RT, "settle_in_pod",
                               lambda *a, **k: (True, "world_state", "ok")):
            rt = RT.run_one(_World(), task, "t1", plan_timeout_s=1, close_timeout_s=1)
        self.assertTrue(rt.observed)
        self.assertFalse(rt.passed, "a plan that is not this order's is not a pass")

    def test_a_failed_settlement_is_not_a_pass(self):
        rt = self._run_one(close={"type": "plan_close", "status": "complete"},
                           settled=False)
        self.assertTrue(rt.observed)
        self.assertFalse(rt.passed)


class WaitForPlanTest(unittest.TestCase):
    """wait_for_plan must read the EVENT STREAM, filtered on bot AND text.

    `l3_plan_created` is pushed to shared state (agent.py:2062) and served at
    GET /api/events; nothing prints it. A version that greps `kubectl logs` for
    the string returns found=False for every successful order.
    """

    def _run(self, events, bot="Evaluator", text="take 5 oak_log"):
        import order_path as OP

        class _Order:
            text_expected = text

        _Order.bot = bot
        out = json.dumps({"events": events})
        with mock.patch.object(OP, "_run_python_in_pod",
                               lambda *a, **k: (0, out + "\n", "")), \
             mock.patch.object(OP, "read_declines", lambda *a, **k: []):
            return OP.wait_for_plan(_World(), _Order(), timeout_s=1, poll_s=0)

    def test_plan_is_read_from_the_event_stream_not_the_log(self):
        ev = {"type": "l3_plan_created", "bot": "Evaluator",
              "task": "take 5 oak_log and tell me"}
        seen = {}

        def _cap(_w, source, *a, **k):
            seen["source"] = source
            return (0, json.dumps({"events": [ev]}) + "\n", "")

        import order_path as OP

        class _Order:
            text_expected = "take 5 oak_log"
            bot = "Evaluator"

        with mock.patch.object(OP, "_run_python_in_pod", _cap), \
             mock.patch.object(OP, "read_declines", lambda *a, **k: []):
            r = OP.wait_for_plan(_World(), _Order(), timeout_s=1, poll_s=0)
        self.assertTrue(r["found"], "the event stream carries the plan")
        self.assertTrue(r["matched"])
        # The route itself must be the one the product serves events on. A
        # version that greps kubectl logs can return the same stub events in
        # this test, so assert the pod-side code names the endpoint.
        self.assertIn("/api/events", seen["source"],
                      "the plan must be read from the dashboard EVENT endpoint")
        self.assertNotIn("kubectl", seen["source"])

    def test_another_bots_plan_does_not_match(self):
        ev = {"type": "l3_plan_created", "bot": "Scout",
              "task": "take 5 oak_log and tell me"}
        r = self._run([ev])
        self.assertFalse(r["found"],
                         "the pod runs five bots; another bot's plan is not this order's")
        self.assertFalse(r["matched"])

    def test_a_plan_for_another_task_is_found_but_not_matched(self):
        ev = {"type": "l3_plan_created", "bot": "Evaluator",
              "task": "come to the marked area"}
        r = self._run([ev])
        self.assertTrue(r["found"], "a plan for this bot WAS seen")
        self.assertFalse(r["matched"], "but it is not this order's text")

    def test_a_decline_ends_the_wait_at_once(self):
        """A declined order never emits l3_plan_created, so an event-only wait
        burns the whole plan ceiling on an answer the bot already gave -- the
        1580s store_in_chest hang. wait_for_plan must return the decline, and
        return FAST (well under the timeout), not at the ceiling."""
        import order_path as OP

        class _Decline:
            task = "store the extra blocks in the chest"
            declined = "asked_to_clarify"
            reason = "your inventory is empty (0/36), so there is nothing to store."

        class _Order:
            text_expected = "store the extra blocks in the chest"
            bot = "Evaluator"

        empty = (0, json.dumps({"events": []}) + "\n", "")
        with mock.patch.object(OP, "_run_python_in_pod", lambda *a, **k: empty), \
             mock.patch.object(OP, "read_declines",
                               lambda *a, **k: [_Decline()]):
            t0 = time.time()
            r = OP.wait_for_plan(_World(), _Order(), timeout_s=30, poll_s=0.05)
            took = time.time() - t0
        self.assertIsNotNone(r.get("declined"),
                             "the decline the bot gave must be the answer returned")
        self.assertEqual(r["declined"].declined, "asked_to_clarify")
        self.assertLess(took, 5,
                        f"a decline must end the wait at once, not at the {30}s ceiling")

    def test_a_stale_decline_for_another_order_does_not_satisfy_this_wait(self):
        """The decline archive is append-only and shared across orders in a
        pod. A decline left by an EARLIER order must not end this wait."""
        import order_path as OP

        class _Old:
            task = "mine all of the cobblestone on the hill"
            declined = "asked_to_clarify"
            reason = "which hill?"

        class _Order:
            text_expected = "store the extra blocks in the chest"
            bot = "Evaluator"

        empty = (0, json.dumps({"events": []}) + "\n", "")
        with mock.patch.object(OP, "_run_python_in_pod", lambda *a, **k: empty), \
             mock.patch.object(OP, "read_declines", lambda *a, **k: [_Old()]):
            r = OP.wait_for_plan(_World(), _Order(), timeout_s=0.3, poll_s=0.01)
        self.assertIsNone(r.get("declined"),
                          "another order's decline is not this order's answer")


class ModelArmTest(unittest.TestCase):
    """The model the report names must be the one the server served.

    The profile naming a tag is a request. Two independent facts are
    required, and dropping EITHER must redden a test here:
      * the agent's own loader resolves the arm's model (profile took), and
      * /api/tags lists that tag at trial time (the server really serves it).
    """

    def _run(self, loader_model, server_names):
        import run_round_trip as R
        fake = mock.Mock(return_value=(
            {"Evaluator": loader_model} if loader_model else {}))
        with mock.patch.object(R.EW, "read_profiles_in_pod", fake), \
             mock.patch.object(R.EW, "model_tags",
                               lambda w, timeout=30: {"names": server_names,
                                                      "raw_count": len(server_names)}):
            return R._set_bot_model(_World(), "qwen3.8:27b-q4_K_M")

    def test_the_loader_never_resolving_is_a_harness_error(self):
        """Mutant: drop the read_profiles_in_pod gate -> a missing ConfigMap
        read as model None, i.e. blamed on the profile (runs t6/t8/t9)."""
        import run_round_trip as R
        with mock.patch.object(R.EW, "read_profiles_in_pod",
                               lambda w, timeout_s=120: {}):
            with self.assertRaises(R.OP.HarnessError) as ctx:
                R._set_bot_model(_World(), "qwen3.8:27b-q4_K_M")
        self.assertIn("never resolved", str(ctx.exception))

    def test_arm_names_the_tag_the_server_serves(self):
        got = self._run("qwen3.8:27b-q4_K_M", ["qwen3.8:27b-q4_K_M", "other:1b"])
        self.assertEqual(got["server_tags"]["names"],
                         ["qwen3.8:27b-q4_K_M", "other:1b"],
                         "the report must carry the tags read at trial time")
        self.assertTrue(got["server_has_model"])

    def test_a_tag_the_server_does_not_serve_is_a_harness_error(self):
        """Mutant: drop the `model not in tags` check -> this passes silently."""
        import run_round_trip as R
        with self.assertRaises(R.OP.HarnessError) as ctx:
            self._run("qwen3.8:27b-q4_K_M", ["some-other-model:7b"])
        self.assertIn("api/tags", str(ctx.exception))

    def test_a_loader_that_resolves_a_different_model_is_a_harness_error(self):
        import run_round_trip as R
        with self.assertRaises(R.OP.HarnessError) as ctx:
            self._run("qwen3-coder:30b", ["qwen3.8:27b-q4_K_M"])
        self.assertIn("did not take", str(ctx.exception))


class TrajectoryReadTest(unittest.TestCase):
    def test_unparsed_trajectory_lines_are_counted_not_dropped(self):
        import subprocess
        import eval_world as EW
        stdout = '{"type":"call","bot":"Evaluator"}\n{not json\n'
        fake = mock.Mock(return_value=subprocess.CompletedProcess(
            [], 0, stdout, ""))
        # Patch the constant on the module object `read_trajectory` imports
        # from. A string target resolves lazily under read_trajectory's local
        # `from eval_world import ...`, and an ImportError there aborts every
        # test in this class — so this test's reds would have been noise.
        with mock.patch.object(RT.OP, "_exec_in_pod", fake), \
             mock.patch.object(EW, "TRAJECTORY_DIR", "/tmp/x"):
            recs = RT.read_trajectory(_World())
        self.assertEqual(len(recs), 2, "the corrupt line must survive as a record")
        self.assertIn("_unparsed", recs[1])


class ArenaResetIsEnforcedTest(unittest.TestCase):
    """A reset that does not take stops the trial as a harness fault.

    Without this, craft_pickaxe's "from nothing" and placed_block's "not
    already there" are claims, not measurements: the bot could pass on
    inventory or a block it never created.
    """

    def _run_with(self, arena):
        import run_round_trip as R
        import eval_world as EW
        world = _World()
        destroyed = []
        created = []
        argv = ["--task", "give_and_count", "--trial", "t1", "--json"]
        with mock.patch.object(EW, "create_eval_world",
                               lambda *a, **k: (created.append(a) or world)), \
             mock.patch.object(EW, "capture_pod_logs",
                               lambda w, n: {"agent": [], "mc_server": []}), \
             mock.patch.object(EW, "sweep_leftovers",
                               lambda *a, **k: {"pods_found": [], "pods_deleted": [],
                                                "dbs_found": [], "dbs_deleted": [],
                                                "errors": []}), \
             mock.patch.object(EW, "destroy_eval_world",
                               lambda w: destroyed.append(w)), \
             mock.patch.object(EW, "measure_boot",
                               lambda w, timeout_s=0: {
                                   "memory_peak_bytes": 1, "memory_anon_bytes": 1,
                                   "memory_inactive_file_bytes": 1,
                                   "boot_s": 1.0}), \
             mock.patch.object(R.OP, "assert_no_oom_kill",
                               lambda w, limit_bytes=None: {
                                   "memory.max": "1", "oom": 0, "oom_kill": 0}), \
             mock.patch.object(EW, "mod_set_identity", lambda w: {"count": 1}), \
             mock.patch.object(EW, "assert_scoring_flags",
                               lambda w: {"L4_ENABLED": False,
                                          "SKILL_AUTHOR_ENABLED": False}), \
             mock.patch.object(EW, "assert_db_reachable",
                               lambda w: {"db_failures": 0, "healthy_lines": 1}), \
             mock.patch.object(EW, "read_inventory_counts",
                               lambda w: dict(INVENTORY_STUB)), \
             mock.patch.object(R, "_set_bot_model", lambda w, m: {"model": m}), \
             mock.patch.object(EW, "agent_startup_evidence",
                               lambda w: {"found": True, "line": "x"}), \
             mock.patch.object(EW, "reset_plan_memory",
                               lambda w, t: {"clean": True}), \
             mock.patch.object(R.RT, "world_placeholders",
                               lambda w, t: {"spawn": {"x": 1, "y": 1, "z": 1}}), \
             mock.patch.object(EW, "reset_arena", lambda w, x, y, z, **k: arena), \
             mock.patch.object(R.RT, "read_trajectory", lambda w: []), \
             mock.patch.object(R.RT, "run_one") as run_one:
            run_one.return_value = types.SimpleNamespace(
                passed=False, observed=False, errors=[], order_id="o",
                accepted=True, plan_found=False, plan_matched=False,
                plan_close=None, settled=False, strategy=None,
                strategy_matched=False, settle_reason="", plan_waited_s=0,
                declined="", decline_reason="", decline_waited_s=None,
                as_dict=lambda: {})
            rc = R.main(argv)
        return rc, destroyed, run_one

    def test_a_reset_that_did_not_take_is_a_harness_error(self):
        arena = types.SimpleNamespace(
            ok=False, failures=["inventory still holds 3 oak_log"],
            inventory_after={"oak_log": 3}, position_after={"x": 1})
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc, destroyed, run_one = self._run_with(arena)
        run_one.assert_not_called()
        self.assertEqual(len(destroyed), 1)
        self.assertEqual(rc, 1)
        # The fault must reach the REPORT, not just a traceback: every step
        # measured before the reset is evidence for whoever diagnoses it.
        report = json.loads(buf.getvalue())
        self.assertIn("arena reset did not take", report.get("harness_error", ""))

    def test_a_good_reset_lets_the_trial_run(self):
        arena = types.SimpleNamespace(ok=True, failures=[],
                                      inventory_after={}, position_after={})
        rc, destroyed, run_one = self._run_with(arena)
        run_one.assert_called_once()
        self.assertEqual(len(destroyed), 1)


class DestroyOnFailureTest(unittest.TestCase):
    """A harness error after create_eval_world must still delete the pod.

    Measured: runs t8 and t9 raised (HarnessError on the model arm) and each
    left a 10Gi pod plus its database behind, needing a manual kubectl delete.
    The destroy is the only thing that puts cluster state back, so it must run
    on the error path, not only on the success path.
    """

    @staticmethod
    def _sweep_stub(raises=False):
        """The sweep is cluster I/O; these tests are about the destroy path."""
        if raises:
            def boom(keep=""):
                raise RuntimeError("kubectl is gone")
            return {"side_effect": boom}
        return {"return_value": {"pods_found": [], "pods_deleted": [],
                                 "dbs_found": [], "dbs_deleted": [], "errors": []}}

    def _main_with_submit_raising(self, keep=False):
        import run_round_trip as R
        import eval_world as EW
        world = _World()
        destroyed = []
        created = []
        argv = ["--task", "give_and_count", "--trial", "t1"]
        if keep:
            argv.append("--keep")
        with mock.patch.object(EW, "create_eval_world",
                               lambda *a, **k: (created.append(a) or world)), \
             mock.patch.object(EW, "sweep_leftovers",
                               **self._sweep_stub()), \
             mock.patch.object(EW, "destroy_eval_world",
                               lambda w: destroyed.append(w)), \
             mock.patch.object(EW, "measure_boot",
                               lambda w, timeout_s=0: {
                                   "memory_peak_bytes": 1, "memory_anon_bytes": 1,
                                   "memory_inactive_file_bytes": 1,
                                   "boot_s": 1.0}), \
             mock.patch.object(R.OP, "assert_no_oom_kill",
                               lambda w, limit_bytes=None: {
                                   "memory.max": "1", "oom": 0, "oom_kill": 0}), \
             mock.patch.object(EW, "mod_set_identity", lambda w: {"count": 1}), \
             mock.patch.object(EW, "assert_scoring_flags",
                               lambda w: {"L4_ENABLED": False,
                                          "SKILL_AUTHOR_ENABLED": False}), \
             mock.patch.object(EW, "assert_db_reachable",
                               lambda w: {"db_failures": 0, "healthy_lines": 1}), \
             mock.patch.object(EW, "read_inventory_counts",
                               lambda w: dict(INVENTORY_STUB)), \
             mock.patch.object(R, "_set_bot_model",
                               lambda w, m: {"model": m}), \
             mock.patch.object(EW, "agent_startup_evidence",
                               lambda w: {"found": True, "line": "x"}), \
             mock.patch.object(EW, "reset_plan_memory",
                               lambda w, t: {"clean": True}), \
             mock.patch.object(R.RT, "world_placeholders",
                               lambda w, t: {"spawn": {"x": 1, "y": 1, "z": 1}}), \
             mock.patch.object(EW, "reset_arena",
                               lambda w, x, y, z, **k: types.SimpleNamespace(
                                   ok=True, failures=[], inventory_after={},
                                   position_after={})), \
             mock.patch.object(R.RT, "run_one",
                               side_effect=R.OP.OrderRejected("queue full")):
            with self.assertRaises(R.OP.OrderRejected):
                R.main(argv)
        return destroyed, world

    def test_a_rejected_order_still_destroys_the_pod(self):
        """Mutant: move the destroy back outside try/finally -> this reddens."""
        destroyed, world = self._main_with_submit_raising()
        self.assertEqual(destroyed, [world],
                         "a rejected order must not strand a 10Gi pod")

    def test_a_raising_sweep_still_runs_and_destroys_the_trial(self):
        """Mutant: let sweep_leftovers' exception escape main -> this reddens.

        A sweep that cannot list the cluster is a hygiene problem. Trading a
        run's measurement for it is the wrong trade, and it would also skip
        the destroy this class exists to protect.
        """
        import run_round_trip as R
        import eval_world as EW
        created, destroyed, world = [], [], _World()
        with mock.patch.object(EW, "create_eval_world",
                               lambda *a, **k: (created.append(a) or world)), \
             mock.patch.object(EW, "destroy_eval_world",
                               lambda w: destroyed.append(w)), \
             mock.patch.object(EW, "sweep_leftovers",
                               **self._sweep_stub(raises=True)), \
             mock.patch.object(EW, "measure_boot",
                               lambda w, timeout_s=0: {
                                   "memory_peak_bytes": None}):
            # main returns its status; only the __main__ guard calls sys.exit.
            rc = R.main(["--task", "give_and_count", "--trial", "t1"])
        self.assertEqual(rc, 1, "a failed boot is a miss, not a crash")
        self.assertTrue(created, "a raising sweep must not stop creation")
        self.assertEqual(destroyed, [world], "and must not skip the destroy")

    def test_keep_leaves_the_pod_alone_even_on_failure(self):
        destroyed, _ = self._main_with_submit_raising(keep=True)
        self.assertEqual(destroyed, [], "--keep must suppress the destroy")


class FailureCauseInReportTest(unittest.TestCase):
    """Every trial's report must say WHY it failed, not only that it did.

    Measured: mine_stone settled `holdings 0/16 of cobblestone` and the report
    carried nothing about the cause. The lead's question -- was that the model,
    the planner, a skill, a timeout, or the harness -- could not be answered
    from the report at all. 5.1 already classifies this deterministically from
    the records; the runner simply never called it.

    Mutant: drop the "cause" key from the report -> this reddens.
    """

    def _run_with_records(self, records, close=None):
        import run_round_trip as R
        import eval_world as EW

        captured = {}

        class _RT:
            plan_found = True
            # A stub standing in for round_trip.RoundTrip must carry EVERY
            # field the runner reads, or a new branch silently turns into an
            # AttributeError far from the field that was added.
            declined = ""
            plan_close = close
            accepted = True
            settled = False
            strategy = "world_state"
            strategy_matched = True
            settle_reason = "holdings 0/16"
            passed = False
            observed = True
            errors = ["no plan_close observed"]
            order_id = "o1"

            def as_dict(self):
                return {"plan_found": True, "plan_close": close,
                        "accepted": True, "settled": False,
                        "errors": self.errors}

        world = _World()
        with mock.patch.object(EW, "create_eval_world", lambda *a, **k: world), \
             mock.patch.object(EW, "sweep_leftovers", return_value={
                 "pods_found": [], "pods_deleted": [], "dbs_found": [],
                 "dbs_deleted": [], "errors": []}), \
             mock.patch.object(EW, "destroy_eval_world", lambda w: None), \
             mock.patch.object(EW, "measure_boot", lambda w, timeout_s=0: {
                 "memory_peak_bytes": 1, "memory_anon_bytes": 1,
                 "memory_inactive_file_bytes": 1, "boot_s": 1.0}), \
             mock.patch.object(R.OP, "assert_no_oom_kill", lambda w, limit_bytes=None: {
                 "memory.max": "1", "oom": 0, "oom_kill": 0}), \
             mock.patch.object(EW, "mod_set_identity", lambda w: {"count": 1}), \
             mock.patch.object(EW, "assert_scoring_flags",
                               lambda w: {"L4_ENABLED": False}), \
             mock.patch.object(EW, "assert_db_reachable",
                               lambda w: {"db_failures": 0, "healthy_lines": 1}), \
             mock.patch.object(EW, "read_inventory_counts",
                               lambda w: dict(INVENTORY_STUB)), \
             mock.patch.object(R, "_set_bot_model", lambda w, m: {"model": m}), \
             mock.patch.object(EW, "agent_startup_evidence",
                               lambda w: {"found": True, "line": "x"}), \
             mock.patch.object(EW, "reset_plan_memory", lambda w, t: {"clean": True}), \
             mock.patch.object(R.RT, "world_placeholders", lambda w, t: {}), \
             mock.patch.object(R.RT, "run_one", lambda *a, **k: _RT()), \
             mock.patch.object(R.RT, "read_trajectory", lambda w: records):
            captured["rc"] = R.main(["--task", "give_and_count", "--trial", "t1",
                                     "--json"])
        return captured

    def test_a_failed_trial_reports_its_cause(self):
        records = [
            {"type": "call", "phase": "plan", "parsed": {"task": "take 5 oak_log"}},
            {"type": "outcome", "ok": False, "reason": "no_logs_found"},
        ]
        with mock.patch("builtins.print") as p:
            self._run_with_records(records)
        import json as _json
        rep = None
        for call in p.call_args_list:
            if not call[0]:
                continue
            try:
                cand = _json.loads(call[0][0])
            except (TypeError, ValueError):
                continue
            if isinstance(cand, dict) and "trajectory" in cand:
                rep = cand
        self.assertIsNotNone(rep, "no JSON report with a trajectory was printed")
        self.assertIn("cause", rep["trajectory"],
                      "a failed trial must say why, only that it failed is not enough")
        self.assertIn(rep["trajectory"]["cause"]["reason"],
                      ("misread_order", "asked_to_clarify", "bad_plan",
                       "action_failed", "stuck", "timeout", "harness_error"))
        # ONE SOURCE OF TRUTH (lead, 12-02): the top-level `cause` must agree
        # with trajectory.cause, so an aggregator reading report["cause"] and
        # the table (which renders it) never disagree. Was None while the
        # table showed the reason.
        self.assertEqual(rep.get("cause"), rep["trajectory"]["cause"]["reason"],
                         "top-level cause must mirror trajectory.cause.reason")


class PodLogsInReportTest(FailureCauseInReportTest):
    """The container tail must reach the REPORT, not just the disk.

    Measured (mine_stone s1): the plan was created and then nothing happened
    for 15 minutes; the pod was torn down and its only explanation went with
    it. Capturing the logs but printing the report before the capture (the
    ordering this runner used to have) leaves the same hole.

    KILLS:
      * not calling capture_pod_logs in the finally -> test_logs_are_captured
      * printing the report inside the body, before the finally ->
        test_the_printed_report_carries_them
    """

    def _run_with_logs(self, captured_logs):
        import run_round_trip as R
        import eval_world as EW
        records = [{"type": "call", "phase": "plan", "parsed": {"task": "x"}}]

        class _RT:
            plan_found = True
            declined = ""
            plan_close = None
            accepted = True
            settled = False
            strategy = "world_state"
            strategy_matched = True
            settle_reason = "holdings 0/16"
            passed = False
            observed = True
            errors = ["no plan_close observed"]
            order_id = "o1"

            def as_dict(self):
                return {"plan_found": True, "plan_close": None,
                        "accepted": True, "settled": False, "errors": self.errors}

        world = _World()
        seen = {"order": []}

        def _cap(w, name):
            seen["order"].append("capture")
            return captured_logs

        def _destroy(w):
            seen["order"].append("destroy")

        with mock.patch.object(EW, "create_eval_world", lambda *a, **k: world), \
             mock.patch.object(EW, "sweep_leftovers", return_value={
                 "pods_found": [], "pods_deleted": [], "dbs_found": [],
                 "dbs_deleted": [], "errors": []}), \
             mock.patch.object(EW, "destroy_eval_world", _destroy), \
             mock.patch.object(EW, "capture_pod_logs", _cap), \
             mock.patch.object(EW, "measure_boot", lambda w, timeout_s=0: {
                 "memory_peak_bytes": 1, "memory_anon_bytes": 1,
                 "memory_inactive_file_bytes": 1, "boot_s": 1.0}), \
             mock.patch.object(R.OP, "assert_no_oom_kill", lambda w, limit_bytes=None: {
                 "memory.max": "1", "oom": 0, "oom_kill": 0}), \
             mock.patch.object(EW, "mod_set_identity", lambda w: {"count": 1}), \
             mock.patch.object(EW, "assert_scoring_flags",
                               lambda w: {"L4_ENABLED": False}), \
             mock.patch.object(EW, "assert_db_reachable",
                               lambda w: {"db_failures": 0, "healthy_lines": 1}), \
             mock.patch.object(EW, "read_inventory_counts",
                               lambda w: dict(INVENTORY_STUB)), \
             mock.patch.object(R, "_set_bot_model", lambda w, m: {"model": m}), \
             mock.patch.object(EW, "agent_startup_evidence",
                               lambda w: {"found": True, "line": "x"}), \
             mock.patch.object(EW, "reset_plan_memory", lambda w, t: {"clean": True}), \
             mock.patch.object(R.RT, "world_placeholders", lambda w, t: {}), \
             mock.patch.object(R.RT, "run_one", lambda *a, **k: _RT()), \
             mock.patch.object(R.RT, "read_trajectory", lambda w: records):
            R.main(["--task", "give_and_count", "--trial", "t1", "--json"])
        return seen

    def test_logs_are_captured(self):
        seen = self._run_with_logs({"agent": {"ok": True, "lines": 5}})
        self.assertIn("capture", seen["order"],
                      "the containers' logs must be captured during the trial")

    def test_capture_happens_BEFORE_destroy(self):
        # Order is the whole point: once the pod is gone `kubectl logs` has
        # nothing to read. destroy-then-capture is the same as no capture.
        seen = self._run_with_logs({"agent": {"ok": True, "lines": 5}})
        self.assertEqual(seen["order"], ["capture", "destroy"],
                         "logs must be captured BEFORE the pod is destroyed; "
                         f"saw {seen['order']}")

    def test_the_printed_report_carries_them(self):
        captured_logs = {"agent": {"ok": True, "lines": 5, "path": "/tmp/x/agent.log"},
                         "mc-server": {"ok": False, "reason": "not started"}}
        import json as _json
        with mock.patch("builtins.print") as p:
            # _run_with_logs drives main, which prints the report.
            self._run_with_logs(captured_logs)
        printed = []
        for call in p.call_args_list:
            if not call[0]:
                continue
            try:
                cand = _json.loads(call[0][0])
            except (TypeError, ValueError):
                continue
            if isinstance(cand, dict) and "trajectory" in cand:
                printed.append(cand)
        self.assertTrue(printed, "no JSON report was printed")
        # The LAST report is the one a caller reads. An earlier print (inside
        # the body, before the finally captured the logs) would lack pod_logs
        # while a later one had it -- so only the last print proves ordering.
        rep = printed[-1]
        self.assertIn("pod_logs", rep,
                      "the LAST report printed must carry the log paths, not only "
                      "write them to disk")
        self.assertEqual(rep["pod_logs"]["agent"]["lines"], 5)


class TestUnscoredIsRefusedBeforeAPod(unittest.TestCase):
    """A task with NEITHER criteria NOR a world check must cost nothing.

    Mutant: remove the `if not task.decidable and not task.world_check` guard in
    main -> this reddens by creating a world (the mocked creator records the
    call) and returning 0. A world_check task (e.g. clear_area) is NOT this
    case: it IS scored, so it is allowed to proceed to a pod.
    """

    def test_an_unscored_task_creates_no_world(self):
        import eval_world as EW
        import run_round_trip as R
        import task_suite as TS
        # Every real 4.1 task is now scored, so synthesise the unscored shape
        # the guard exists for: no criteria and no world check.
        bogus = TS.EvalTask(name="bogus_unscored", order_text="do a thing",
                            criteria="", expects_strategy="", needs_world=True,
                            decidable=False)
        created = []
        with mock.patch.object(TS, "TASKS", TS.TASKS + (bogus,)), \
             mock.patch.object(EW, "create_eval_world",
                               side_effect=lambda *a, **k:
                               created.append(a) or object()):
            with contextlib.redirect_stderr(io.StringIO()) as err:
                rc = R.main(["--task", "bogus_unscored", "--name", "x"])
        self.assertEqual(rc, 2)
        self.assertEqual(created, [],
                         "an unscored task must be refused before any pod")
        self.assertIn("unscored", err.getvalue())

    def test_a_world_check_task_is_not_refused(self):
        # Ruling 2: clear_area is scored by a harness world check, so the
        # "nothing could settle it" refusal must NOT fire for it. We prove it
        # reaches world creation (and stop there with a raised sentinel) rather
        # than being refused with rc=2 before any pod.
        import eval_world as EW
        import run_round_trip as R
        with mock.patch.object(EW, "create_eval_world",
                               side_effect=RuntimeError("REACHED_CREATE")):
            with contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(RuntimeError) as cm:
                    R.main(["--task", "clear_area", "--name", "x"])
        self.assertIn("REACHED_CREATE", str(cm.exception))

    def test_an_unknown_task_name_is_refused(self):
        import run_round_trip as R
        # The nearest-guess failure: a typo'd --task must not silently run the
        # default task and look like a result for the one that was named.
        with contextlib.redirect_stderr(io.StringIO()):
            rc = R.main(["--task", "give_and_cout", "--name", "x"])
        self.assertEqual(rc, 2)


class SaveReportDurablyTest(unittest.TestCase):
    """#2: the verdict is saved to disk BEFORE teardown, so a teardown failure
    cannot discard a graded result. clear_area smoke5 passed the task, then
    `kubectl delete pod` timed out; the report lived only in memory and was
    printed after the finally, so a raising teardown discarded a full PASS.

    KILLS:
      * removing the _save_report_durably call from the finally ->
        test_the_verdict_is_saved_before_a_raising_teardown
      * letting a teardown exception escape the finally ->
        test_a_raising_teardown_still_returns_the_graded_verdict
    """

    @staticmethod
    def _drive(save_spy, destroy_raises, against=None):
        """Run main() through a world whose ORDER is rejected (so we reach the
        finally fast) with destroy patched to raise. Same fakes as
        DestroyOnFailureTest, so this exercises the real finally block."""
        import io
        import contextlib
        import run_round_trip as R
        import eval_world as EW
        world = _World()
        argv = ["--task", "give_and_count", "--trial", "t1", "--json"]
        out = io.StringIO()

        def _boom(w):
            raise RuntimeError("kubectl delete pod: timed out")

        with mock.patch.object(EW, "create_eval_world", lambda *a, **k: world), \
             mock.patch.object(EW, "sweep_leftovers",
                               return_value={"pods_found": [], "pods_deleted": [],
                                             "dbs_found": [], "dbs_deleted": [],
                                             "errors": []}), \
             mock.patch.object(EW, "destroy_eval_world", _boom if destroy_raises
                               else (lambda w: None)), \
             mock.patch.object(EW, "measure_boot",
                               lambda w, timeout_s=0: {
                                   "memory_peak_bytes": 1, "memory_anon_bytes": 1,
                                   "memory_inactive_file_bytes": 1, "boot_s": 1.0}), \
             mock.patch.object(R.OP, "assert_no_oom_kill",
                               lambda w, limit_bytes=None: {
                                   "memory.max": "1", "oom": 0, "oom_kill": 0}), \
             mock.patch.object(EW, "mod_set_identity", lambda w: {"count": 1}), \
             mock.patch.object(EW, "assert_scoring_flags",
                               lambda w: {"L4_ENABLED": False,
                                          "SKILL_AUTHOR_ENABLED": False}), \
             mock.patch.object(EW, "assert_db_reachable",
                               lambda w: {"db_failures": 0, "healthy_lines": 1}), \
             mock.patch.object(EW, "read_inventory_counts",
                               lambda w: dict(INVENTORY_STUB)), \
             mock.patch.object(R, "_set_bot_model", lambda w, m: {"model": m}), \
             mock.patch.object(EW, "agent_startup_evidence",
                               lambda w: {"found": True, "line": "x"}), \
             mock.patch.object(EW, "reset_plan_memory", lambda w, t: {"clean": True}), \
             mock.patch.object(R.RT, "world_placeholders",
                               lambda w, t: {"spawn": {"x": 1, "y": 1, "z": 1}}), \
             mock.patch.object(EW, "reset_arena",
                               lambda w, x, y, z, **k: types.SimpleNamespace(
                                   ok=True, failures=[], inventory_after={},
                                   position_after={})), \
             mock.patch.object(R.RT, "run_one",
                               side_effect=R.OP.OrderRejected("stop here")), \
             mock.patch.object(R, "_save_report_durably", save_spy), \
             mock.patch.object(R, "_run_against_world",
                               against or (lambda *a, **k: 1)):
            try:
                with contextlib.redirect_stdout(out), \
                     contextlib.redirect_stderr(io.StringIO()):
                    R.main(argv)
            except R.OP.OrderRejected:
                # Not an expected stop: the drive meant to reach main's
                # finally, and a rejection escaping main means it did not.
                raise AssertionError("main let OrderRejected escape") from None
        return out.getvalue()

    def test_the_verdict_is_saved_before_a_raising_teardown(self):
        saved = []

        def spy(report, name):
            saved.append(dict(report))
            return "/tmp/x/report.json"

        self._drive(spy, destroy_raises=True)
        self.assertTrue(saved, "the report must be saved even when teardown raises")
        # The saved snapshot must carry the graded fields, not a torn half.
        self.assertIn("steps", saved[0])

    def test_a_raising_teardown_still_saves_the_graded_verdict(self):
        saved = []

        def spy(report, name):
            saved.append(dict(report))
            return "/tmp/x/report.json"

        # The run GRADES (a real "passed" verdict lands in the report), then
        # teardown raises -- the exact shape of clear_area smoke5, where the
        # task had passed and the delete timed out. The graded verdict must
        # reach disk before the raising teardown: a teardown failure must never
        # discard a graded result.
        def _graded_then_raise(world, task, args, report, step, name):
            report["outcome"] = "passed"
            return 0

        self._drive(spy, destroy_raises=True,
                    against=_graded_then_raise)
        self.assertTrue(saved, "the verdict must be saved before the raising teardown")
        self.assertEqual(saved[0].get("outcome"), "passed")

    def test_the_report_is_on_disk(self):
        import run_round_trip as R
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            old = R.EW.TRIAL_LOG_DIR
            R.EW.TRIAL_LOG_DIR = pathlib.Path(d)
            try:
                report = {"outcome": "passed", "elapsed_s": 1.2,
                          "steps": [{"step": "round-trip", "ok": True}]}
                path = R._save_report_durably(report, "o2-unit-save")
            finally:
                R.EW.TRIAL_LOG_DIR = old
            p = pathlib.Path(path)
            self.assertTrue(p.exists(), "the report must be written to disk")
            self.assertEqual(p.name, "report.json")
            self.assertEqual(p.parent.name, "o2-unit-save")
            self.assertEqual(json.loads(p.read_text())["outcome"], "passed")


if __name__ == "__main__":
    unittest.main()


class TestWorldPlaceholders(unittest.TestCase):
    """Coordinates must come from the world and must require an ACTION.

    A goto target equal to where the bot already stands is satisfied by doing
    nothing: the criterion reads true against a bot that never moved. That is
    the same class of pass as a pre-existing crafting_table at spawn.
    """

    def _run(self, task, pos, blocks=None):
        import round_trip as RT
        import task_suite as TS
        import eval_world as EW
        world = types.SimpleNamespace(bot_name="Evaluator")
        # Every spot open unless a test says otherwise: the derivation reads the
        # world to avoid staging a target inside terrain.
        blocks = blocks or {}
        with mock.patch.object(EW, "read_bot_position", return_value=pos), \
             mock.patch.object(EW, "read_block_at",
                               side_effect=lambda w, b, x, y, z:
                               blocks.get((x, y, z), "minecraft:air")):
            return TS.fill(task, RT.world_placeholders(world, task))

    def _task(self, name):
        import task_suite as TS
        return [t for t in TS.TASKS if t.name == name][0]

    def test_goto_target_is_away_from_the_bot(self):
        f = self._run(self._task("goto_coords"),
                      {"x": 10, "y": 64, "z": -5, "dimension": "overworld"})
        self.assertNotEqual(f.criteria,
                            "bot at (10, 64, -5)",
                            "goto target equals the bot's position: standing "
                            "still would satisfy it")

    def test_goto_placeholders_all_filled(self):
        f = self._run(self._task("goto_coords"),
                      {"x": 10, "y": 64, "z": -5, "dimension": "overworld"})
        self.assertNotIn("{", f.order_text)
        self.assertNotIn("{", f.criteria)

    def test_goto_skips_a_solid_target(self):
        """A target inside terrain makes a CORRECT bot fail for the map.

        The first candidate offset is (+8,+8). With stone at both feet and
        head there, the derivation must move on to another offset and never
        emit a coordinate the bot cannot stand in.
        """
        solid = {}
        for (dx, dz) in ((8, 8),):
            solid[(10 + dx, 64, -5 + dz)] = "minecraft:stone"
            solid[(10 + dx, 65, -5 + dz)] = "minecraft:stone"
        f = self._run(self._task("goto_coords"),
                      {"x": 10, "y": 64, "z": -5, "dimension": "overworld"},
                      blocks=solid)
        self.assertNotIn("(18, 64, 3)", f.criteria,
                         "the solid (+8,+8) spot was chosen as the goto target, "
                         "so the bot would be sent inside a hill")
        self.assertNotIn("{", f.criteria)

    def test_goto_refuses_when_every_spot_is_solid(self):
        """If nothing is standable it must raise, not pick a spot anyway."""
        import round_trip as RT
        import eval_world as EW
        wall = {}
        for dx in (-8, 0, 8):
            for dz in (-8, 0, 8):
                wall[(10 + dx, 64, -5 + dz)] = "minecraft:stone"
                wall[(10 + dx, 65, -5 + dz)] = "minecraft:stone"
        world = types.SimpleNamespace(bot_name="Evaluator")
        with mock.patch.object(EW, "read_bot_position",
                               return_value={"x": 10, "y": 64, "z": -5,
                                             "dimension": "overworld"}), \
             mock.patch.object(EW, "read_block_at",
                               side_effect=lambda w, b, x, y, z:
                               wall.get((x, y, z), "minecraft:air")):
            with self.assertRaises(EW.WorldReadingError):
                RT.world_placeholders(world, self._task("goto_coords"))

    def test_place_target_is_air_and_supplies_the_block(self):
        f = self._run(self._task("placed_block"),
                      {"x": 10, "y": 64, "z": -5, "dimension": "overworld"})
        self.assertNotIn("{", f.order_text)
        self.assertNotIn("{", f.criteria)
        self.assertIn("minecraft:crafting_table", f.criteria)

    def test_place_does_not_target_a_spot_already_holding_the_block(self):
        """The wanted block already there would pass before the bot acted."""
        taken = {(12, 64, -5): "minecraft:crafting_table"}
        f = self._run(self._task("placed_block"),
                      {"x": 10, "y": 64, "z": -5, "dimension": "overworld"},
                      blocks=taken)
        self.assertNotIn("(12, 64, -5)", f.criteria,
                         "the place target already held a crafting_table, so "
                         "the criterion was satisfied before the bot acted")

    def test_no_placeholders_reads_only_the_spawn_position(self):
        # A task with no {placeholders} still needs one world read: `spawn`,
        # used to reset the arena before the order. What it must NOT do is
        # spend block reads it has no placeholder for.
        import round_trip as RT
        import eval_world as EW
        with mock.patch.object(EW, "read_bot_position") as m, \
             mock.patch.object(EW, "read_block_at") as mb:
            m.return_value = {"x": 1, "y": 1, "z": 1}
            world = types.SimpleNamespace(bot_name="Evaluator")
            got = RT.world_placeholders(world, self._task("give_and_count"))
            self.assertEqual(got, {"spawn": {"x": 1, "y": 1, "z": 1}})
            m.assert_called_once()
            mb.assert_not_called()


class FailureCauseOnlyForFailuresTest(unittest.TestCase):
    """A PASSING trial has no failure cause, and the classifier is never asked.

    KILLS: asking failure_reasons.classify about a pass. It answers "why did
    this fail" and has no success exit, so a clean world_state pass came back
    as `action_failed` (measured on v1b). A pass must record cause=None.
    """

    P = types.SimpleNamespace(passed=True, plan_found=True, plan_close={"x": 1})
    F = types.SimpleNamespace(passed=False, plan_found=True, plan_close={"x": 1})

    def _task(self):
        return TS.TASKS[0]  # any task; only its order_text is read

    def test_a_pass_has_no_cause_and_never_calls_the_classifier(self):
        import run_round_trip as R
        calls = []
        out = R.failure_cause_for(self.P, [], self._task(),
                                  classify=lambda *a, **k: calls.append(1))
        self.assertIsNone(out)
        self.assertEqual(calls, [], "the classifier must not run for a pass")

    def test_a_failure_is_classified(self):
        import run_round_trip as R
        from failure_reasons import Why
        # The REAL type, not a stand-in: a local stub drifted from `Why` the
        # moment it gained `promoted`/`label`, and the split was invisible.
        fake = Why("action_failed", "because")

        out = R.failure_cause_for(self.F, [], self._task(),
                                  classify=lambda *a, **k: fake)
        self.assertEqual(out, {"reason": "action_failed", "label": "action_failed",
                               "detail": "because", "measured": True,
                               "promoted": False})

    def test_timeout_flag_is_derived_from_plan_found_without_close(self):
        import run_round_trip as R
        seen = {}
        rt = types.SimpleNamespace(passed=False, plan_found=True, plan_close=None)
        from failure_reasons import Why

        R.failure_cause_for(rt, [], self._task(),
                            classify=lambda *a, **k: seen.update(k) or Why("stuck", "x"))
        self.assertTrue(seen.get("timed_out"),
                        "a seen plan with no close is a timeout to the classifier")


class TestComeToMeSpawnsNoStandin(unittest.TestCase):
    """come_to_me is dropped from v1 (owner, 12-01 13:52Z): no stand-in is spawned.

    A spawned bot is invisible to getPlayers()/the level (BotPlayer.java:97-100),
    so a stand-in could never be followed or read. The runner must NOT spawn one
    and must submit the order through the player path as "eval-harness". Mutant:
    re-add the spawn_standin call -> the spawned list fills and this reddens.
    """

    def test_come_to_me_never_spawns_a_standin(self):
        import types
        import eval_world as EW
        import run_round_trip as R
        import round_trip as RT
        import task_suite as TS
        import order_path as OP

        spawned = []
        seen_player = {}
        args = types.SimpleNamespace(trial="t1", plan_timeout=1,
                                     close_timeout=1, model=None)
        task = [t for t in TS.TASKS if t.name == "come_to_me"][0]
        report = {"steps": []}

        def step(label, value=None):
            d = {"step": label}
            report["steps"].append(d)
            return d

        def fake_run_one(world, task, trial, plan_timeout_s, close_timeout_s,
                         model, player):
            seen_player["player"] = player
            raise RuntimeError("stop after observing the submit")

        world = types.SimpleNamespace(bot_name="Evaluator")
        with mock.patch.object(EW, "measure_boot",
                               return_value={"memory_peak_bytes": 1}), \
             mock.patch.object(OP, "assert_no_oom_kill",
                               return_value={"memory.max": "1"}), \
             mock.patch.object(EW, "mod_set_identity", return_value={}), \
             mock.patch.object(EW, "assert_db_reachable", return_value={}), \
             mock.patch.object(EW, "assert_scoring_flags", return_value={}), \
             mock.patch.object(R, "_set_bot_model", return_value={"model": "m"}), \
             mock.patch.object(EW, "agent_startup_evidence",
                               return_value={"found": True}), \
             mock.patch.object(EW, "reset_plan_memory",
                               return_value={"clean": True}), \
             mock.patch.object(RT, "world_placeholders",
                               return_value={"spawn": {"x": 0, "y": 64, "z": 0}}), \
             mock.patch.object(EW, "reset_arena",
                               return_value=types.SimpleNamespace(
                                   ok=True, failures=[],
                                   __dict__={"ok": True, "failures": []})), \
             mock.patch.object(EW, "spawn_standin",
                               side_effect=lambda w, n: spawned.append(n) or {}), \
             mock.patch.object(RT, "run_one", side_effect=fake_run_one):
            with self.assertRaises(RuntimeError):
                R._run_against_world(world, task, args, report, step, "x")

        self.assertEqual(spawned, [], "come_to_me must not spawn a stand-in")
        self.assertEqual(seen_player.get("player"), "eval-harness",
                         "the order must go through the player path as eval-harness")


class WorldCheckErrorLandsAReport(unittest.TestCase):
    """A WorldCheckError must become a recorded verdict, never a crash.

    Measured (12-02 store_in_chest re-run at 572s): the bot placed no chest,
    the fixed predicate returned a bot FAIL -- but a LATER world-check raise
    (the same "world could not be read" class) still escaped
    `_run_against_world`, so the process died, no report JSON landed and the
    smoke logged an ERROR. The lead's (4): the harness error "must be fixed
    before 5x"; a trial must always leave a report.

    Mutants that must redden this test:
      * remove the `except WC.WorldCheckError` around world_state_check ->
        the raise escapes and the whole test errors;
      * make the except re-raise -> same;
      * return satisfied=True in the except -> the outcome stops saying NOT
        passed and the world_check reason assertion reddens.
    """

    def test_a_raise_lands_into_outcome_not_a_crash(self):
        import run_round_trip as R
        import eval_world as EW
        import order_path as OP
        import round_trip as RT
        import world_checks as WC

        import types as _t
        args = _t.SimpleNamespace(trial="t1", plan_timeout=1,
                                  close_timeout=1, model=None)
        task = next(t for t in TS.TASKS if t.name == "store_in_chest")
        report = {"steps": [], "model_resolved": {"model": "m"}}

        def step(label, value=None):
            d = {"step": label}
            report["steps"].append(d)
            return d

        world = _t.SimpleNamespace(bot_name="Evaluator")
        # A real round-trip record whose plan completed (so the runner reaches
        # the world check); the harness folds "not satisfied" into it.
        rt = RT.RoundTrip(task=task.name, trial="t1", bot="Evaluator",
                          order_text=task.order_text, order_id="o-1",
                          accepted=True, plan_found=True, plan_matched=True,
                          plan_close={"status": "complete"})

        def raising_check(task, readings):
            raise WC.WorldCheckError("store_in_chest: no chest contents were read")

        with mock.patch.object(EW, "measure_boot",
                               return_value={"memory_peak_bytes": 1}), \
             mock.patch.object(OP, "assert_no_oom_kill",
                               return_value={"memory.max": "1"}), \
             mock.patch.object(EW, "mod_set_identity", return_value={}), \
             mock.patch.object(EW, "assert_db_reachable", return_value={}), \
             mock.patch.object(EW, "assert_scoring_flags", return_value={}), \
             mock.patch.object(R, "_set_bot_model", return_value={"model": "m"}), \
             mock.patch.object(EW, "agent_startup_evidence",
                               return_value={"found": True}), \
             mock.patch.object(EW, "reset_plan_memory",
                               return_value={"clean": True}), \
             mock.patch.object(RT, "world_placeholders",
                               return_value={"spawn": {"x": 0, "y": 118, "z": 0}}), \
             mock.patch.object(EW, "reset_arena",
                               return_value=_t.SimpleNamespace(
                                   ok=True, failures=[],
                                   __dict__={"ok": True, "failures": []})), \
             mock.patch.object(RT, "run_one", return_value=rt), \
             mock.patch.object(EW, "read_inventory_counts", return_value={}), \
             mock.patch.object(R, "_gather_world_readings", return_value={}), \
             mock.patch.object(TS, "world_state_check",
                               side_effect=raising_check), \
             mock.patch.object(RT, "read_trajectory", return_value=[]):
            rc = R._run_against_world(world, task, args, report, step, "x")

        self.assertEqual(rc, 1, "an unread world is not a pass")
        self.assertFalse(report["world_check"]["satisfied"])
        self.assertIn("harness fault", report["world_check"]["reason"])
        # The failure is carried on the round-trip record the report writes.
        self.assertTrue(
            any("harness fault, world not read" in e for e in rt.errors),
            f"the world-check reason must land in the report: {rt.errors}")
        # REVIEWER S-1 (must-fix): the spec says a failed scan is "booked a
        # harness fault (no bot verdict), never a bare bot miss", but the code
        # booked it as a bot FAIL. Drive the booking, not just the reason: the
        # report outcome must be a harness error and the smoke's classifier must
        # agree, so an infra scan failure is never counted as a bot failure.
        self.assertTrue(report["outcome"].startswith("harness error:"),
                        f"a failed scan must book as harness ERROR: {report['outcome']!r}")
        self.assertEqual(report["harness_error"],
                         "world_check: store_in_chest: no chest contents were read")
        import run_smoke_table as ST
        self.assertTrue(ST._is_harness_outcome(report["outcome"]),
                        "the smoke must count a failed scan as a harness outcome")


class DeclineEndsTheTrialTest(unittest.TestCase):
    """A clarify/refusal is the bot's ANSWER, and in an eval no one can answer.

    Measured (store_in_chest smoke6): the bot correctly asked "your inventory
    is empty, nothing to store", L3 declined, and NO plan_close was written for
    a plan that never existed -- so the harness sat out its whole close ceiling
    (1580s) and reported an ERROR. The lead's ruling: a clarify is TERMINAL,
    outcome fail, cause asked_to_clarify, question recorded, no long hang.

    Mutants that must redden each test:
      * drop the `rt.declined` branch in wait_for_close -> hang test times out
        (kept short) and the outcome test sees "incomplete", not "NOT passed";
      * fall through to `observed` in run_round_trip -> outcome becomes
        "incomplete: ...", which is the wrong bucket;
      * drop the question from the report -> the question assertion reddens.
    """

    def _wait(self, declines, close=None, timeout_s=1.0):
        calls = {"n": 0}

        def fake_read_declines(world):
            calls["n"] += 1
            return declines

        recs = [close] if close else []
        with mock.patch.object(RT, "read_trajectory", lambda w: recs), \
             mock.patch.object(RT.OP, "read_declines", fake_read_declines):
            return RT.wait_for_close(_World(), "Evaluator", "chop 10 oak logs",
                                     timeout_s=timeout_s, poll_s=0.01), calls

    def test_a_decline_ends_the_wait_at_once(self):
        d = RT.OP.Decline(path="/tmp/x.json", declined="clarify",
                          reason="which logs?", task="chop 10 oak logs")
        (close, decline), calls = self._wait([d], timeout_s=30)
        self.assertIsNone(close)
        self.assertEqual(decline.declined, "clarify")
        self.assertEqual(calls["n"], 1,
                         "the decline must end the wait on the first read, not "
                         "sit out the ceiling")

    def test_a_close_still_wins_when_the_plan_ran(self):
        close = {"type": "plan_close", "bot": "Evaluator",
                 "task": "chop 10 oak logs", "status": "complete"}
        (got, decline), _ = self._wait([], close=close, timeout_s=30)
        self.assertEqual(got, close)
        self.assertIsNone(decline)

    def test_a_decline_for_another_task_is_not_this_trials(self):
        d = RT.OP.Decline(path="/tmp/x.json", declined="clarify",
                          reason="which?", task="build me a castle")
        (close, decline), _ = self._wait([d], timeout_s=0.05)
        self.assertIsNone(close, "another task's decline must not end this one")
        self.assertIsNone(decline)

    def test_an_unreadable_archive_is_a_harness_error(self):
        def boom(world):
            raise RT.OP.HarnessError("archive unreadable")
        with mock.patch.object(RT, "read_trajectory", lambda w: []), \
             mock.patch.object(RT.OP, "read_declines", boom):
            with self.assertRaises(RT.OP.HarnessError):
                RT.wait_for_close(_World(), "Evaluator", "chop", timeout_s=0.05)

    def test_run_one_stops_at_the_decline_without_settling(self):
        task = next(t for t in TS.TASKS if t.name == "give_and_count")
        d = RT.OP.Decline(path="/tmp/x.json", declined="clarify",
                          reason="What does 'survive' mean?",
                          task="take 5 oak_log and tell me when you have them")

        class _Order:
            order_id = "42"
            text_expected = "take 5 oak_log and tell me when you have them"

        settled = []
        with mock.patch.object(RT.OP, "submit_order", lambda *a, **k: _Order()), \
             mock.patch.object(RT.OP, "wait_for_plan",
                               lambda *a, **k: {"found": True, "matched": True,
                                                "line": "", "waited_s": 1.0}), \
             mock.patch.object(RT, "wait_for_close",
                               lambda *a, **k: (None, d)), \
             mock.patch.object(RT, "settle_in_pod",
                               lambda *a, **k: settled.append(1) or (True, "x", "y")):
            rt = RT.run_one(_World(), task, "t1", plan_timeout_s=1,
                            close_timeout_s=1)
        self.assertEqual(rt.declined, "clarify")
        self.assertIn("survive", rt.decline_reason)
        self.assertEqual(settled, [],
                         "a declined order has no plan to settle; criteria must "
                         "not be read against a world the bot never worked on")
        self.assertFalse(rt.observed)
        self.assertFalse(rt.passed)


class _TailClock:
    """A dawn-tail clock that is always past its deadline.

    These tests are not about the tail's duration: they exercise grading and
    reporting. Returning a time past `tail_until` on the first check makes the
    tail take its "deadline expired, grade as today" branch immediately, so
    they neither sleep in real time nor depend on how fast the fake RCON clock
    walks to dawn.
    """

    def __call__(self):
        return float("inf")


_FAKE_CLOCK = {"t": "1000"}


class _FakeTime:
    """A clock the dawn tail can be driven by, instead of the wall clock.

    The tail (`read_night_readings`) polls every `TAIL_POLL_S` until dawn or
    the deadline. In a unit test the real `time.sleep` would march the wall
    clock for the whole night window, so `sleep` does nothing and only the
    explicit `advance` moves time. Tests that do not want a tail start it with
    a deadline already in the past, which is the same "deadline expired" path
    production takes when the existing survive_night budget runs out.
    """

    def __init__(self, start=1000.0):
        self.now = start

    def time(self):
        return self.now

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        # Advance instead of waiting: the tail must see time move or its
        # deadline never expires and the loop never ends. This keeps the
        # several-second night window instantaneous.
        self.now += seconds
        return None

    def advance(self, seconds):
        self.now += seconds


def _fake_rcon(world, commands):
    """Stand in for the RCON that answers the arena's `time set`.

    A constant reply cannot answer a write: the survive_night dusk setup sets
    the time and reads it back, so a stub returning "1000" for everything makes
    the read-back see a clock that never moved and reports failed SETUP. That
    is the stub being too blunt for a world that now writes, not the check being
    too strict -- so the stub answers `time set N` with N, which is what the
    real server does."""
    out = []
    for c in commands:
        parts = str(c).split()
        if len(parts) >= 3 and parts[0] == "time" and parts[1] == "set":
            # The clock outlives the call: set_dusk sets it and read_daytime
            # reads it back on a LATER call, so a per-call value makes the
            # read-back see a clock that never moved.
            _FAKE_CLOCK["t"] = parts[2]
            out.append(parts[2])
        elif parts[:3] == ["time", "query", "daytime"]:
            # A real server's clock advances between reads. Standing still
            # would make the tick-rate probe (rightly) call it stopped, and
            # every test would pay the probe's full grace window.
            cur = int(_FAKE_CLOCK["t"])
            _FAKE_CLOCK["t"] = str((cur + 4) % 24000)
            out.append(_FAKE_CLOCK["t"])  # advances toward dawn, then wraps
        else:
            out.append("1000")
    return out


class DeclineInReportTest(unittest.TestCase):
    """The report must say fail-with-cause, not incomplete (or error)."""

    def _report(self, declined):
        import run_round_trip as R
        _FAKE_CLOCK["t"] = "1000"   # each trial starts at its own clock

        class _RT:
            plan_found = True
            plan_close = None
            accepted = True
            settled = None
            strategy = None
            strategy_matched = None
            settle_reason = ""
            passed = False
            observed = False
            order_id = "o1"
            errors = ["L3 clarify: What does 'survive' mean?"]

            def __init__(self, kind):
                # A class body cannot close over a local, so the decline is
                # set per instance.
                self.declined = kind
                self.decline_reason = ("What does 'survive' mean?" if kind else "")
                self.decline_waited_s = 3.2 if kind else None

            def as_dict(self):
                return {"declined": self.declined}

        captured = {}
        with mock.patch.object(R.RT, "run_one", lambda *a, **k: _RT(declined)):
            captured["report"] = self._run(R, "survive_night")
        return captured["report"]

    def _run(self, R, task_name):
        import eval_world as EW
        world = _World()
        report = {}
        with mock.patch.object(EW, "measure_boot",
                               return_value={"memory_peak_bytes": 1}), \
             mock.patch.object(R.OP, "assert_no_oom_kill",
                               return_value={"memory.max": "1"}), \
             mock.patch.object(EW, "mod_set_identity", return_value={}), \
             mock.patch.object(EW, "assert_db_reachable", return_value={}), \
             mock.patch.object(EW, "assert_scoring_flags", return_value={}), \
             mock.patch.object(R, "_set_bot_model", return_value={"model": "m"}), \
             mock.patch.object(EW, "agent_startup_evidence",
                               return_value={"found": True}), \
             mock.patch.object(EW, "reset_plan_memory",
                               return_value={"clean": True}), \
             mock.patch.object(RT, "world_placeholders",
                               return_value={"spawn": {"x": 0, "y": 64, "z": 0}}), \
             mock.patch.object(EW, "reset_arena",
                               return_value=types.SimpleNamespace(
                                   ok=True, failures=[],
                                   __dict__={"ok": True, "failures": []})), \
             mock.patch.object(EW, "rcon_commands", side_effect=_fake_rcon), \
             mock.patch.object(EW, "bot_status", return_value={"health": 20}), \
             mock.patch.object(EW, "read_inventory_counts",
                               return_value={"minecraft:oak_log": 5}), \
             mock.patch.object(RT, "read_trajectory", return_value=[]), \
             mock.patch.object(EW, "capture_pod_logs",
                               return_value={"agent": [], "mc_server": []}):
            args = types.SimpleNamespace(task=task_name, trial="t1", json=True,
                                         plan_timeout=1, close_timeout=1,
                                         model=None)
            R._run_against_world(world, next(t for t in TS.TASKS
                                             if t.name == task_name),
                                 args, report, lambda n: {}, "x",
                                 tail_clock=_TailClock(), tail_sleep=lambda s: None)
        return report

    def test_a_clarify_is_a_fail_with_its_cause_and_question(self):
        report = self._report("clarify")
        self.assertTrue(report["outcome"].startswith("observed but NOT passed"),
                        report["outcome"])
        self.assertIn("clarify", report["outcome"])
        self.assertEqual(report["decline"]["kind"], "clarify")
        self.assertIn("survive", report["decline"]["question"])
        self.assertEqual(report["decline"]["waited_s"], 3.2)

    def test_a_clarify_is_not_bucketed_as_incomplete(self):
        report = self._report("clarify")
        self.assertFalse(report["outcome"].startswith("incomplete"),
                         "a model failure must not read as an unfinished trial")

    def test_no_decline_keeps_the_old_incomplete_bucket(self):
        report = self._report("")
        self.assertTrue(report["outcome"].startswith("incomplete"), report["outcome"])


class TheArmComesFromTheCallsThatServed(unittest.TestCase):
    """(b) lead ruling 12-03: the arm is what SERVED the calls.

    `USE_L3_PLAN_LAYER` / "L3 path on" says L3 is REACHABLE, not which model
    answered. All five 5x passes printed that line while every call logged
    arm=local, so the old derivation labelled local runs frontier:true.

    Mutants that must redden:
      * derive from the startup line again -> `test_a_local_only_trial_is_false`
        (its log says "L3 path on" while every call says arm=local);
      * treat "no calls" or a mix as False instead of None ->
        `test_no_calls_is_none_not_false`, `test_mixed_calls_is_none_and_flagged`.
    """

    LOCAL = ("[E] L3 PLAN usage — model=m served=None arm=local "
             "prompt_eval_count=10 eval_count=2\n"
             "[E] L3 EXEC usage — model=m served=None arm=local "
             "prompt_eval_count=20 eval_count=3\n")
    FRONTIER = ("[E] L3 PLAN usage — model=deepseek-flash served=DeepSeek-V4.1 "
                "arm=frontier prompt_eval_count=10 eval_count=2\n")

    def test_a_local_only_trial_is_false(self):
        import run_round_trip as R
        frontier, ev = R._arm_from_call_records(self.LOCAL)
        self.assertIs(frontier, False, "assertIs, not assertFalse: None passes "
                                       "assertFalse and would hide an unread arm")
        self.assertEqual(ev["calls"], 2)
        self.assertEqual(ev["frontier"], 0)

    def test_a_frontier_only_trial_is_true(self):
        import run_round_trip as R
        frontier, ev = R._arm_from_call_records(self.FRONTIER)
        self.assertIs(frontier, True)
        self.assertEqual(ev["frontier"], 1)
        self.assertEqual(ev["local"], 0)

    def test_no_calls_is_none_not_false(self):
        import run_round_trip as R
        frontier, ev = R._arm_from_call_records("[E] nothing happened\n")
        self.assertIs(frontier, None)
        self.assertEqual(ev["calls"], 0)
        self.assertIn("no L3 call", ev["why"])

    def test_mixed_calls_is_none_and_flagged(self):
        import run_round_trip as R
        frontier, ev = R._arm_from_call_records(self.LOCAL + self.FRONTIER)
        self.assertIs(frontier, None)
        self.assertIn("mixed", ev["why"])

    def test_the_label_is_read_from_the_captured_log_file(self):
        """The end of the chain: report + pod_logs path -> a labelled arm."""
        import json as _json
        import tempfile
        from pathlib import Path
        import run_round_trip as R
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "agent.log"
            p.write_text(self.LOCAL)
            report = {"arm_model": {"tag": "m", "frontier": R._ARM_PENDING},
                      "pod_logs": {"agent": {"ok": True, "path": str(p)}}}
            R._label_arm_from_calls(report)
        self.assertIs(report["arm_model"]["frontier"], False)
        self.assertEqual(report["arm_model"]["arm_evidence"]["calls"], 2)
        # the tag we ASKED for is preserved beside the arm that answered
        self.assertEqual(report["arm_model"]["tag"], "m")

    def test_a_missing_log_is_none_not_a_guess(self):
        import run_round_trip as R
        report = {"arm_model": {"tag": "m", "frontier": R._ARM_PENDING},
                  "pod_logs": {"error": "capture raised: boom"}}
        R._label_arm_from_calls(report)
        self.assertIs(report["arm_model"]["frontier"], None)
        self.assertIn("no agent log", report["arm_model"]["arm_evidence"]["why"])


class ReturnBoxKeepsItsSurfaceAnchor(unittest.TestCase):
    """F-1 (12-03): the check must receive the ANCHORED box on the live path.

    `run_round_trip` builds the return box with `surface_y` -- the spawn feet
    position -- so `in_box_ok` can anchor its y band on the terrain the bot
    started on. `_gather_world_readings` then handed the check a DIFFERENT box,
    rebuilt from `world_placeholders`, which has no `surface_y`; the check fell
    back to `box_y0 - 1` and graded the bot against a band that did not contain
    its own start surface. Pass 1 of the 5x run did exactly this: a bot back at
    (1.3, 114.4, 0.0), dead centre, was booked "not back in the cleared box".

    This drives `_gather_world_readings` -- the function the runner actually
    calls -- so the seam itself is under test, not a copy of its arithmetic.

    Mutants that must redden:
      * rebuild the box from world_placeholders again (the live bug) ->
        `test_readings_carry_the_surface_anchor`;
      * drop `surface_y` from the caller's box -> the same test.
    """

    def _readings(self, caller_box):
        import types
        import eval_world as EW
        import run_round_trip as R
        import task_suite as TS
        from unittest import mock

        world = types.SimpleNamespace(bot_name="Evaluator", pod_name="p",
                                      namespace="ns")
        task = next(t for t in TS.TASKS if t.name == "return_to_cleared")
        # world_placeholders is the ONLY other source of a box here; give it a
        # spawn that would anchor somewhere else, so a rebuilt box is visibly
        # different from the caller's.
        with mock.patch.object(R.RT, "world_placeholders",
                               return_value={"spawn": {"x": 0, "y": 64,
                                                       "z": 0}}), \
             mock.patch.object(EW, "read_bot_position",
                               return_value={"x": 1.3, "y": 114.4, "z": 0.0}):
            return R._gather_world_readings(world, task, {}, None,
                                            box=caller_box)

    def test_readings_carry_the_surface_anchor(self):
        caller_box = {"box_x0": -2, "box_y0": 116, "box_z0": -2,
                      "box_x1": 2, "box_y1": 120, "box_z1": 2,
                      "surface_y": 114.0}
        readings = self._readings(caller_box)
        self.assertEqual(readings["box"].get("surface_y"), 114.0,
                         "the check received a box without the spawn anchor: "
                         "it will grade against box_y0-1")

    def test_the_graded_verdict_is_a_pass_for_a_bot_back_on_its_own_surface(self):
        # The end-to-end consequence, through the real predicate: with the
        # anchored box the bot at its start surface passes; without it fails.
        import world_checks as W
        caller_box = {"box_x0": -2, "box_y0": 116, "box_z0": -2,
                      "box_x1": 2, "box_y1": 120, "box_z1": 2,
                      "surface_y": 114.0}
        readings = self._readings(caller_box)
        ok, why = W.in_box_ok(readings["bot_pos"], readings["box"],
                              surface_y=readings["box"].get("surface_y"))
        self.assertTrue(ok, why)


class TheBoxAnchorsOnTheSurfaceTheWorldReads(unittest.TestCase):
    """F-1, second half: the anchor must be the surface, not the stale report.

    Fixing the wiring alone was not enough. The retained box from all three
    usable 5x trials carries `surface_y: 118` -- the bot's REPORTED y at
    box-build time -- while the bot actually stands at 114.4. A just-joined bot
    reports its position before physics settles it onto the terrain, so the box
    was anchored on a height the bot does not occupy, and the re-grade from
    `end_state` with the fixed check still failed every usable trial.

    Anchor on the first non-air cell below the reported y, read from the world.

    Mutants that must redden:
      * use the reported y directly (the live bug) ->
        `test_the_anchor_is_the_read_surface_not_the_reported_y`;
      * return the floor cell instead of the cell above it (off by one) ->
        the same test.
    """

    def _surface(self, reported_y, floor_y):
        import types
        from unittest import mock
        import eval_world as EW

        world = types.SimpleNamespace(bot_name="Evaluator", pod_name="p",
                                      namespace="ns")
        def fake_block(_w, _b, x, y, z):
            return "minecraft:stone" if y <= floor_y else "minecraft:air"
        with mock.patch.object(EW, "read_block_at", side_effect=fake_block):
            return EW.read_surface_y(world, "Evaluator", 0, reported_y, 0)

    def test_the_anchor_is_the_read_surface_not_the_reported_y(self):
        # 118 reported over a column whose surface is 114 -> feet at 114.4 is
        # the floor cell 114 plus one; the float in the real log is the mod's
        # sub-block resolution, and the integer cell is what the box needs.
        self.assertEqual(self._surface(reported_y=118, floor_y=113), 114.0)

    def test_a_bot_already_settled_reads_its_own_feet(self):
        # No drop: the bot stands on the cell below it, anchor == reported y.
        self.assertEqual(self._surface(reported_y=114, floor_y=113), 114.0)

    def test_no_floor_within_reach_raises_rather_than_guessing(self):
        import types
        from unittest import mock
        import eval_world as EW
        world = types.SimpleNamespace(bot_name="Evaluator", pod_name="p",
                                      namespace="ns")
        with mock.patch.object(EW, "read_block_at",
                               return_value="minecraft:air"):
            with self.assertRaises(EW.WorldReadingError):
                EW.read_surface_y(world, "Evaluator", 0, 118, 0)


class TheBoxAnchorsOnTheLowestFootprintSurface(unittest.TestCase):
    """F-2 (12-03 grid): the y band must reach the LOWEST footprint column.

    The 12-03 grid read 25 columns over x,z in [-2,2] from y=118 and found a
    spread of 5 (min 114, max 119). The box was anchored on ONE column's
    surface (the spawn column), so a bot back at (1.3, 114.4, 0.0) -- dead
    centre of the box's own terrain, on a column whose floor is 114 -- was
    booked "not back in the cleared box". `read_footprint_min_surface_y` reads
    every footprint column and returns the minimum, so the check's band
    [min - 1, box_y1] admits a bot on any column of the box's terrain while
    x/z are untouched.

    Mutants that must redden `test_the_footprint_min_is_the_lowest_column`:
      * return the spawn column's surface instead of the minimum (the live bug);
      * read only column (0,0) -> same.
    """

    def _floor(self, floors):
        """Standing surface per (x, z): floor block y, feet are one above."""
        import types
        from unittest import mock
        import eval_world as EW
        world = types.SimpleNamespace(bot_name="Evaluator", pod_name="p",
                                      namespace="ns")

        def fake_block(_w, _b, x, y, z):
            f = floors.get((x, z))
            if f is None:
                return "minecraft:air"
            return "minecraft:stone" if y <= f else "minecraft:air"
        with mock.patch.object(EW, "read_block_at", side_effect=fake_block):
            return EW.read_footprint_min_surface_y(world, "Evaluator", 0, 118, 0, 2)

    def test_the_footprint_min_is_the_lowest_column(self):
        # Spawn column (0,0) floor 117 (feet 118); column (1,0) floor 113
        # (feet 114, the sub-block 114.4 the bot actually stood at); the rest
        # at floor 118 (feet 119). The minimum standing surface is 114.
        floors = {(dx, dz): 118 for dx in range(-2, 3) for dz in range(-2, 3)}
        floors[(0, 0)] = 117
        floors[(1, 0)] = 113
        self.assertEqual(self._floor(floors), 114.0)

    def test_a_flat_footprint_reads_that_surface(self):
        floors = {(dx, dz): 117 for dx in range(-2, 3) for dz in range(-2, 3)}
        self.assertEqual(self._floor(floors), 118.0)

    def test_an_unreadable_column_raises_rather_than_mis_anchoring(self):
        import types
        from unittest import mock
        import eval_world as EW
        world = types.SimpleNamespace(bot_name="Evaluator", pod_name="p",
                                      namespace="ns")
        with mock.patch.object(EW, "read_block_at",
                               return_value="minecraft:air"):
            with self.assertRaises(EW.WorldReadingError):
                EW.read_footprint_min_surface_y(world, "Evaluator", 0, 118, 0, 2)

    def test_an_unreadable_footprint_column_books_a_harness_error(self):
        # The footprint read touches all (2r+1)^2 columns; an EDGE column with
        # no readable floor raises WorldReadingError where the old single-column
        # anchor never read. It must be booked a harness ERROR in the report,
        # not escape unhandled (which left no outcome and no harness_error) and
        # not be swallowed as a bot FAIL. Drives `_run_against_world`, the seam.
        import types as _t
        from unittest import mock
        import run_round_trip as R
        import eval_world as EW
        import order_path as OP
        import round_trip as RT
        import task_suite as TS

        args = _t.SimpleNamespace(trial="t1", plan_timeout=1,
                                  close_timeout=1, model=None)
        task = next(t for t in TS.TASKS if t.name == "return_to_cleared")
        report = {"steps": [], "model_resolved": {"model": "m"}}

        def step(label, value=None):
            d = {"step": label}
            report["steps"].append(d)
            return d

        world = _t.SimpleNamespace(bot_name="Evaluator", pod_name="p",
                                   namespace="ns")

        def holey(_world, _bot, _cx, _cy, _cz, _r, max_drop=16):
            raise EW.WorldReadingError(
                "no surface within 16 blocks below (2,115,-2); the bot's "
                "anti-fall position is not a readable floor")

        with mock.patch.object(EW, "measure_boot",
                               return_value={"memory_peak_bytes": 1}), \
             mock.patch.object(OP, "assert_no_oom_kill",
                               return_value={"memory.max": "1"}), \
             mock.patch.object(EW, "mod_set_identity", return_value={}), \
             mock.patch.object(EW, "assert_db_reachable", return_value={}), \
             mock.patch.object(EW, "assert_scoring_flags", return_value={}), \
             mock.patch.object(R, "_set_bot_model", return_value={"model": "m"}), \
             mock.patch.object(EW, "agent_startup_evidence",
                               return_value={"found": True}), \
             mock.patch.object(EW, "reset_plan_memory",
                               return_value={"clean": True}), \
             mock.patch.object(EW, "reset_arena",
                               return_value=_t.SimpleNamespace(
                                   ok=True, failures=[],
                                   __dict__={"ok": True, "failures": []})), \
             mock.patch.object(RT, "world_placeholders",
                               return_value={"spawn": {"x": 0, "y": 118,
                                                       "z": 0},
                                             "box_x0": -2, "box_y0": 116,
                                             "box_z0": -2, "box_x1": 2,
                                             "box_y1": 120, "box_z1": 2}), \
             mock.patch.object(EW, "read_surface_y", return_value=118.0), \
             mock.patch.object(EW, "read_footprint_min_surface_y",
                               side_effect=holey):
            rc = R._run_against_world(world, task, args, report, step, "x")

        self.assertEqual(rc, 1, "an unreadable footprint is not a pass")
        self.assertIn("footprint", report.get("harness_error", ""),
                      f"harness_error must name the footprint read: "
                      f"{report.get('harness_error')!r}")
        self.assertTrue(str(report.get("outcome", "")).startswith(
            "harness error:"),
            f"the trial must book a harness ERROR, not land with no outcome: "
            f"{report.get('outcome')!r}")
        import run_smoke_table as ST
        self.assertTrue(ST._is_harness_outcome(report["outcome"]),
                        "the smoke classifier must agree it is a harness error")


class EndStateIsKeptForRegrading(unittest.TestCase):
    _BOX = {"box_x0": -2, "box_y0": 116, "box_z0": -2,
            "box_x1": 2, "box_y1": 120, "box_z1": 2, "surface_y": 114}

    """The report must carry the graded END state (lead 12-02 14:32Z).

    A check fix discovered after a 5x run must be re-gradable host-side from the
    saved JSON: the position, the inventory and the readings the check consumed.
    Mutant: drop the `report["end_state"]` block -> the report can no longer be
    re-graded, and this reddens.
    """

    @staticmethod
    def _startup_patch(EW, startup, agent_log, types):
        """Patch the startup evidence the way each test needs it.

        startup=    -> return that dict from agent_startup_evidence (a mocked
                       shape: use only when the shape itself is under test).
        agent_log=  -> leave agent_startup_evidence REAL and patch only the
                       kubectl read it parses, so the producer's own found/line
                       shape is what the test sees.
        """
        from unittest import mock
        if startup is not None:
            return mock.patch.object(EW, "agent_startup_evidence",
                                     return_value=startup)
        return mock.patch.object(
            EW, "_kubectl",
            return_value=types.SimpleNamespace(stdout=agent_log or "",
                                               stderr="", returncode=0))

    def _run(self, inventory_raises=False, startup=None, agent_log=None):
        import types
        import eval_world as EW
        import run_round_trip as R
        import round_trip as RT
        import task_suite as TS
        from unittest import mock

        world = types.SimpleNamespace(bot_name="Evaluator", pod_name="p",
                                      namespace="ns")
        task = next(t for t in TS.TASKS if t.name == "return_to_cleared")
        report = {"steps": []}

        def step(label, value=None):
            d = {"step": label}
            report["steps"].append(d)
            return d

        def raising_inventory(world, **k):
            if inventory_raises:
                raise EW.WorldReadingError("inventory unreadable")
            return {"minecraft:cobblestone": 3}

        from round_trip import RoundTrip as _RT
        rt = _RT(task=task.name, trial="t1", bot="Evaluator",
                 order_text=task.order_text)
        rt.settled = False
        rt.strategy = "world_check"
        rt.strategy_matched = True
        readings = {"bot_pos": {"x": 0.5, "y": 114.4, "z": 0.5},
                    "box": {"box_x0": -2, "box_y0": 116, "box_z0": -2,
                            "box_x1": 2, "box_y1": 120, "box_z1": 2,
                            "surface_y": 114.4}}
        args = types.SimpleNamespace(trial="t1", plan_timeout=1,
                                     close_timeout=1, model=None)
        with mock.patch.object(EW, "measure_boot",
                               return_value={"memory_peak_bytes": 1}), \
             mock.patch.object(R.OP, "assert_no_oom_kill",
                               return_value={"memory.max": "1"}), \
             mock.patch.object(EW, "mod_set_identity", return_value={}), \
             mock.patch.object(EW, "assert_db_reachable", return_value={}), \
             mock.patch.object(EW, "assert_scoring_flags", return_value={}), \
             mock.patch.object(R, "_set_bot_model", return_value={"model": "m"}), \
             self._startup_patch(EW, startup, agent_log, types), \
             mock.patch.object(EW, "reset_plan_memory",
                               return_value={"clean": True}), \
             mock.patch.object(RT, "world_placeholders",
                               return_value={"spawn": {"x": 0, "y": 114,
                                                       "z": 0},
                                             **{k: v for k, v in
                                                self._BOX.items()
                                                if k != "surface_y"}}), \
             mock.patch.object(EW, "displace_for_return",
                               return_value={"ok": True, "checks": {}}), \
             mock.patch.object(EW, "reset_arena",
                               return_value=types.SimpleNamespace(
                                   ok=True, failures=[],
                                   __dict__={"ok": True, "failures": []})), \
             mock.patch.object(RT, "run_one", return_value=rt), \
             mock.patch.object(EW, "read_bot_position",
                               return_value={"x": 0.5, "y": 114.4, "z": 0.5}), \
             mock.patch.object(EW, "read_surface_y", return_value=114.0), \
             mock.patch.object(EW, "read_inventory_counts",
                               side_effect=raising_inventory), \
             mock.patch.object(R, "_gather_world_readings",
                               return_value=dict(readings)), \
             mock.patch.object(RT, "read_trajectory", return_value=[]), \
             mock.patch.object(EW, "capture_pod_logs",
                               return_value={"agent": [], "mc_server": []}):
            R._run_against_world(world, task, args, report, step, "x")
        return report

    def test_the_end_position_and_inventory_are_in_the_report(self):
        report = self._run()
        es = report.get("end_state") or {}
        self.assertEqual(es.get("bot_pos"),
                         {"x": 0.5, "y": 114.4, "z": 0.5})
        self.assertEqual(es.get("inventory"), {"minecraft:cobblestone": 3})
        self.assertEqual(report["world_check"]["readings"]["box"]["surface_y"],
                         114.4, "the check's own readings must be re-gradable")

    def test_the_REAL_reading_shapes_serialise_to_disk(self):
        """F-1 (reviewer 12-02 14:37Z): the MOCKED shape above has no tuple
        keys, so it passed while the real store_in_chest/build_hut readings --
        keyed by (x, y, z) -- made json.dumps raise "keys must be str", so NO
        report file was written for exactly the tasks end_state exists for.

        Feed the REAL producers' output, not a twin of it: read_chests_scoped
        and read_hut_regions are driven with stubbed RCON replies, and their
        dicts go into the report and through the real _save_report_durably.
        """
        import json
        import tempfile
        from pathlib import Path
        from unittest import mock
        import eval_world as EW
        import run_round_trip as R

        world = type("W", (), {"pod_name": "p", "bot_name": "Evaluator"})()
        # A 3x3x3 scan: one chest, one air cell elsewhere. RCON is stubbed at
        # the leaves, so the real scanning/parsing code is what runs.
        def fake_rcon(w, cmds):
            if isinstance(cmds, str):
                cmds = [cmds]
            out = []
            for c in cmds:
                if "minecraft:chest" in c and "execute if block -1 118 1" in c:
                    out.append("Test passed")
                elif "execute if block" in c:
                    out.append("Test failed")
                elif c.startswith("data get block"):
                    out.append("block has the following block data: "
                               "{Items: [{Slot: 0b, id: \"minecraft:stone\", "
                               "count: 16b}]}")
                else:
                    out.append("")
            return out

        with mock.patch.object(EW, "rcon_commands", side_effect=fake_rcon):
            chests = EW.read_chests_scoped(world, 0, 118, 0,
                                           extra_half_height=1)
            huts = EW.read_hut_regions(world, 0, 118, 0)

        # The premise: these ARE tuple-keyed, which the mocked test never was.
        self.assertTrue(chests["items_per_chest"], "scan found no chest")
        self.assertTrue(all(isinstance(k, tuple)
                            for k in chests["items_per_chest"]))
        self.assertTrue(all(isinstance(k, tuple)
                            for k in huts["region"]))

        report = {"world_check": {"kind": "store_in_chest",
                                  "readings": chests},
                  "end_state": {"bot_pos": {"x": 0.5, "y": 118.0, "z": 0.5}},
                  "hut": huts}
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.object(EW, "TRIAL_LOG_DIR", Path(td)):
                path = R._save_report_durably(report, "f1-trial")
            # Still inside the tempdir's life: read it before it is removed.
            self.assertTrue(Path(path).exists(), "no report file written")
            saved = json.loads(Path(path).read_text())
        # The tuple key survived as a readable "x,y,z", not as "[(..)]" noise.
        self.assertIn("-1,118,1", saved["world_check"]["readings"]
                      ["items_per_chest"])
        self.assertEqual(saved["world_check"]["readings"]
                         ["items_per_chest"]["-1,118,1"], 16)
        # And the stdout dump uses the same normalisation, so it cannot raise
        # where the file succeeded.
        blob = json.dumps(R._json_safe(report), indent=2)
        self.assertIn("-1,118,1", blob)

    def test_an_unreadable_inventory_does_not_crash_a_settled_trial(self):
        report = self._run(inventory_raises=True)
        self.assertIn("read_error", report["end_state"]["inventory"])
        self.assertNotIn("harness_error", report,
                         "an end-state read failure must not relabel the trial")

    def test_the_startup_line_does_NOT_decide_the_arm(self):
        """KILLS: deriving the arm from the startup line or the harness env.

        Lead ruling 12-03 (b): `USE_L3_PLAN_LAYER` / "L3 path on" says the L3
        layer is REACHABLE, not which model served it. Every one of the five
        5x passes printed "L3 path on: USE_L3_PLAN_LAYER is set deployment-
        wide" while all 228 L3 calls logged arm=local. The old derivation
        called those runs frontier:true.

        The arm now comes from the call records (TheArmComesFromTheCallsThat
        Served); here we assert the startup line can no longer move it, and
        that the harness env cannot either.
        """
        # A pod whose line says "L3 path on": still pending until the calls are
        # read. It must NOT be labelled frontier by the line alone.
        report = self._run(startup={"found": True, "line": "[Evaluator] L3 path on"})
        self.assertEqual(report["arm_model"]["frontier"], "pending",
                         "the startup line must not label the arm")
        self.assertEqual(report["arm_model"]["tag"], "m")

        # Harness env must not leak into the label either (it describes the
        # HOST, not the pod).
        off_line = "[Evaluator] planning path: L3 path off (heuristic)"
        with mock.patch.dict(os.environ, {"L3_FRONTIER_MODEL": "x",
                                          "L3_FRONTIER_URL": "y"}):
            local_pod = self._run(agent_log=off_line)
        self.assertEqual(local_pod["arm_model"]["frontier"], "pending")




class TheSpendCapIsEnforcedAtTheTrialBoundary(unittest.TestCase):
    """Reviewer F-1 (12-03): `assert_can_start_trial` had NO production caller.

    The predicate was correct and its unit test was green, so the "$4 gate"
    advertisement was satisfied while a frontier run could spend straight past
    the owner's cap. A predicate nothing calls is not a cap. These drive the
    real trial entry point, not the predicate.

    Mutant that must redden: remove `_L3.assert_can_start_trial()` from
    _run_against_world -> `test_a_trial_over_the_stop_mark_never_starts`.
    """

    def _drive(self, spent_usd, stop_usd=4.0, cap_usd=5.0):
        """Run one real trial through _run_against_world with a given spend."""
        import contextlib
        import types
        import eval_world as EW
        import l3_planner as L3
        import run_round_trip as R
        import round_trip as RT
        import task_suite as TS
        from unittest import mock

        world = types.SimpleNamespace(bot_name="Evaluator", pod_name="p",
                                      namespace="ns")
        task = next(t for t in TS.TASKS if t.name == "return_to_cleared")
        report = {"steps": []}

        def step(label, value=None):
            d = {"step": label}
            report["steps"].append(d)
            return d

        started = {"order_submitted": False}

        def mark_submitted(*a, **k):
            started["order_submitted"] = True
            rt = RT.RoundTrip(task=task.name, trial="t1", bot="Evaluator",
                              order_text=task.order_text)
            rt.settled = False
            rt.strategy = "world_check"
            rt.strategy_matched = True
            return rt

        args = types.SimpleNamespace(trial="t1", plan_timeout=1,
                                     close_timeout=1, model=None)
        # ExitStack, not a `with a, b, c, ...` chain: ~20 patches in one chain
        # trips CPython's "too many statically nested blocks" at compile time.
        with contextlib.ExitStack() as st:
            st.enter_context(mock.patch.dict(L3._SPEND, {"usd": spent_usd},
                                             clear=True))
            st.enter_context(mock.patch.object(L3, "FRONTIER_STOP_USD", stop_usd))
            st.enter_context(mock.patch.object(L3, "FRONTIER_CAP_USD", cap_usd))
            st.enter_context(mock.patch.object(
                EW, "measure_boot", return_value={"memory_peak_bytes": 1}))
            st.enter_context(mock.patch.object(
                R.OP, "assert_no_oom_kill", return_value={"memory.max": "1"}))
            st.enter_context(mock.patch.object(EW, "mod_set_identity",
                                               return_value={}))
            st.enter_context(mock.patch.object(EW, "assert_db_reachable",
                                               return_value={}))
            st.enter_context(mock.patch.object(EW, "assert_scoring_flags",
                                               return_value={}))
            st.enter_context(mock.patch.object(
                R, "_set_bot_model", return_value={"model": "m"}))
            st.enter_context(mock.patch.object(
                EW, "agent_startup_evidence",
                return_value={"found": False, "line": ""}))
            st.enter_context(mock.patch.object(
                EW, "reset_plan_memory", return_value={"clean": True}))
            # The box placeholders are REQUIRED by task_suite.fill: a missing
            # one raises UnfilledPlaceholder before the trial can start, so a
            # stub without them tests the filler, not the gate.
            st.enter_context(mock.patch.object(
                RT, "world_placeholders",
                return_value={"spawn": {"x": 0, "y": 114, "z": 0},
                              "box_x0": -2, "box_y0": 116, "box_z0": -2,
                              "box_x1": 2, "box_y1": 120, "box_z1": 2,
                              "surface_y": 114}))
            st.enter_context(mock.patch.object(
                EW, "displace_for_return", return_value={"ok": True, "checks": {}}))
            st.enter_context(mock.patch.object(
                EW, "reset_arena",
                return_value=types.SimpleNamespace(
                    ok=True, failures=[],
                    __dict__={"ok": True, "failures": []})))
            st.enter_context(mock.patch.object(RT, "run_one",
                                               side_effect=mark_submitted))
            st.enter_context(mock.patch.object(
                EW, "read_bot_position",
                return_value={"x": 0.5, "y": 114.4, "z": 0.5}))
            st.enter_context(mock.patch.object(EW, "read_surface_y",
                                               return_value=114.0))
            st.enter_context(mock.patch.object(
                EW, "read_inventory_counts",
                return_value={"minecraft:cobblestone": 3}))
            st.enter_context(mock.patch.object(
                R, "_gather_world_readings",
                return_value={"bot_pos": {"x": 0.5, "y": 114.4, "z": 0.5},
                              "box": {"box_x0": -2, "box_y0": 116,
                                      "box_z0": -2, "box_x1": 2,
                                      "box_y1": 120, "box_z1": 2,
                                      "surface_y": 114.4}}))
            st.enter_context(mock.patch.object(RT, "read_trajectory",
                                               return_value=[]))
            st.enter_context(mock.patch.object(
                EW, "capture_pod_logs",
                return_value={"agent": [], "mc_server": []}))
            try:
                R._run_against_world(world, task, args, report, step, "x")
                refused = None
            except L3.SpendCapReached as e:
                refused = e
        return refused, started, report

    def test_a_trial_over_the_stop_mark_never_starts(self):
        """The gate must fire BEFORE the world is created.

        Reviewer note (12-03): when the check sat inside _run_against_world it
        ran after create_eval_world, so a refusal still stood up a 10Gi pod and
        its databases and only then stopped. That is not "don't start the next
        trial". This drives main() itself and asserts create_eval_world is
        never called -- a predicate test cannot see that ordering.
        """
        import contextlib
        import l3_planner as L3
        import eval_world as EW
        import run_round_trip as R
        from unittest import mock
        created = {"called": False}

        def _no_world(*a, **k):
            created["called"] = True
            raise AssertionError("create_eval_world must not run once the cap is hit")

        with contextlib.ExitStack() as st:
            st.enter_context(mock.patch.dict(L3._SPEND, {"usd": 4.01}, clear=True))
            st.enter_context(mock.patch.object(L3, "FRONTIER_STOP_USD", 4.0))
            st.enter_context(mock.patch.object(L3, "FRONTIER_CAP_USD", 5.0))
            st.enter_context(mock.patch.object(EW, "sweep_leftovers",
                                               return_value={"pods_found": []}))
            st.enter_context(mock.patch.object(EW, "create_eval_world",
                                               side_effect=_no_world))
            with self.assertRaises(L3.SpendCapReached) as cm:
                R.main(["--task", "give_and_count", "--trial", "t1",
                        "--json"])
        self.assertIn("stop mark", str(cm.exception))
        self.assertFalse(created["called"],
                         "the pod must not be created when the cap is reached")

    def test_a_trial_under_the_stop_mark_runs(self):
        refused, started, _ = self._drive(spent_usd=0.63)
        self.assertIsNone(refused)
        self.assertTrue(started["order_submitted"])

    def test_the_local_arm_is_not_stopped(self):
        """Spend only accrues on the frontier arm, so the local 5x cannot be
        halted by this gate -- the reason it is safe to land mid-run."""
        import l3_planner as L3
        self.assertEqual(L3.spend_snapshot()["usd"], 0.0)


class TheRunLedgerCarriesSpendAcrossTrials(unittest.TestCase):
    """Lead blocker (12-04): the $4 stop cannot fire.

    Every trial runs in a FRESH pod, so `charge_call` increments `_SPEND` in
    that pod's process and the figure dies with it. The runner's own `_SPEND`
    stays 0.0 forever, so `assert_can_start_trial` -- which read it -- could
    never refuse. The fix is a run ledger: each finished trial's metered
    dollars are appended to a file (path passed per run), and the gate sums
    that file before every trial.

    Mutants that must redden:
      * drop `prior_usd` from the gate -> test_a_ledger_over_the_stop_mark_refuses
      * replace instead of sum local+ledger -> test_the_gate_sums_local_and_ledger_spend_together
      * count a frontier trial whose log has no COST line as $0 instead of
        raising -> test_a_frontier_trial_with_no_cost_line_stops_the_run
    """

    def setUp(self):
        import tempfile
        self.tmp = tempfile.mkdtemp(prefix="ledger-test-")
        self.ledger = os.path.join(self.tmp, "run.ledger")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_metered_usd_sums_every_cost_line(self):
        import run_round_trip as R
        text = (
            "[aibot.l3-planner] [E] L3 PLAN COST $0.001019 (call) cumulative=$0.0010 of cap $5.00\n"
            "[aibot.l3-planner] [E] L3 EXEC COST $0.001598 (call) cumulative=$0.0026 of cap $5.00\n")
        self.assertAlmostEqual(R._metered_usd_from_log(text), 0.002617, places=9)

    def test_a_log_with_no_cost_line_is_none_not_zero(self):
        """A missing COST line is 'unknown', never $0: reading it as free is
        the undercount that lets a cap be blown."""
        import run_round_trip as R
        self.assertIsNone(R._metered_usd_from_log("no cost here\n"))

    def test_append_then_total_round_trips(self):
        import run_round_trip as R
        R._append_ledger(self.ledger, {"trial": "t1", "task": "a", "usd": 0.0026})
        R._append_ledger(self.ledger, {"trial": "t2", "task": "b", "usd": 0.0030})
        self.assertAlmostEqual(R._ledger_total_usd(self.ledger), 0.0056, places=9)

    def test_a_missing_ledger_totals_zero(self):
        import run_round_trip as R
        self.assertEqual(R._ledger_total_usd(os.path.join(self.tmp, "nope")), 0.0)

    def test_a_corrupt_ledger_fails_closed(self):
        """An unparseable ledger must NOT read as empty: that resets the
        running total to zero and lets a spent run continue."""
        import run_round_trip as R
        pathlib.Path(self.ledger).write_text('{"trial": "t1", "usd": 0.0026}\nnot json\n')
        with self.assertRaises(R.OP.HarnessError):
            R._ledger_total_usd(self.ledger)

    def test_a_ledger_over_the_stop_mark_refuses_the_next_trial(self):
        """The blocker itself: with the ledger over the stop mark, the gate
        raises. Without prior_usd threaded through, it would not."""
        import l3_planner as L3
        with mock.patch.object(L3, "FRONTIER_STOP_USD", 0.004):
            with self.assertRaises(L3.SpendCapReached):
                L3.assert_can_start_trial(prior_usd=0.005)

    def test_prior_usd_is_absent_by_default(self):
        """A caller that passes nothing keeps the in-process behaviour."""
        import l3_planner as L3
        with mock.patch.object(L3, "FRONTIER_STOP_USD", 4.0):
            L3.assert_can_start_trial()  # no raise: in-process spend is 0

    def test_the_gate_sums_local_and_ledger_spend_together(self):
        """Reviewer (12-04): M2 -- a gate that REPLACES local spend with the
        ledger instead of summing stays green on every earlier test, because
        those all zero _SPEND. With both addends non-zero and neither alone
        over the stop mark, only a sum refuses.

        Mutant that must redden: `spent = prior_usd` instead of
        `spent += prior_usd` in assert_can_start_trial.
        """
        import l3_planner as L3
        local, prior = 0.003, 0.004          # each alone < 0.006 stop mark
        self.assertLess(local, 0.006)
        self.assertLess(prior, 0.006)
        with mock.patch.dict(L3._SPEND, {"usd": local}, clear=True), \
             mock.patch.object(L3, "FRONTIER_STOP_USD", 0.006):
            with self.assertRaises(L3.SpendCapReached):
                L3.assert_can_start_trial(prior_usd=prior)

    def test_a_frontier_trial_with_no_cost_line_stops_the_run(self):
        """Reviewer (12-04): M1 -- replacing the fail-closed raise with a $0
        default must redden THIS test.

        The gate-level helper test asserts _metered_usd_from_log returns None;
        it does not drive the runner's append block. This one drives main()'s
        real ledger append with a frontier trial whose captured agent log has
        no COST line, so the branch that decides $0-vs-refuse is exercised.
        """
        import tempfile, os
        tmp = tempfile.mkdtemp()
        agent_log = os.path.join(tmp, "agent.log")
        # NO cost line: a frontier trial whose spend cannot be established.
        with open(agent_log, "w") as f:
            f.write("2026-12-04 INFO started\n")
        ledger = os.path.join(tmp, "ledger.jsonl")

        import run_round_trip as R
        import eval_world as EW
        import l3_planner as L3
        import order_path as OP
        world = mock.MagicMock()
        argv = ["run_round_trip.py", "--task", "goto_coords", "--trial", "fx-m1",
                "--frontier", "--ledger", ledger]
        with mock.patch.object(EW, "create_eval_world", return_value=world), \
             mock.patch.object(R, "_run_against_world", return_value=0), \
             mock.patch.object(EW, "capture_pod_logs",
                               return_value={"agent": {"path": agent_log}}), \
             mock.patch.object(sys, "argv", argv), \
             mock.patch.object(L3, "frontier_enabled", return_value=True):
            with self.assertRaises(OP.HarnessError) as cm:
                R.main()
        self.assertIn("spend unknown, refusing to continue", str(cm.exception))
        # and it must NOT have written a $0 row that would let the run continue
        self.assertFalse(os.path.exists(ledger) and
                         open(ledger).read().strip(),
                         "an unmeasured frontier trial must not append a row")


class TheBakedDeadlineGuardBitestheRightRate(unittest.TestCase):
    """The pod-deadline guard must fire at the rate its own constant names.

    10-54Z review note 2: before this fix the guard demanded `boot + 2*wait`
    while the pod is baked at `boot + 2*task_timeout = boot + 4*wait`, so it
    fired at ~1.94 tps while `TICKS_PER_SECOND_FLOOR` named 4. The demand now
    mirrors the pod's real sizing, so the crossover IS the named floor. These
    pin that, and redden if the demand is halved again (the old bug) or the
    comparison flips.
    """

    def _baked_at_floor(self, EW):
        return EW.EVAL_BOOT_MARGIN_S + 2 * EW.survive_night_task_timeout_s(
            EW.TICKS_PER_SECOND_FLOOR)

    def test_a_night_at_the_floor_is_covered_with_zero_slack(self):
        import eval_world as EW
        import run_round_trip as R
        baked = self._baked_at_floor(EW)
        self.assertEqual(baked, 13320)
        # At exactly the floor the demand equals the pod's own size: covered.
        self.assertTrue(R._baked_deadline_covers(baked,
                                                EW.TICKS_PER_SECOND_FLOOR))
        self.assertEqual(R.night_deadline_needed_s(EW.TICKS_PER_SECOND_FLOOR),
                         baked)

    def test_a_rate_slower_than_the_floor_is_refused(self):
        import eval_world as EW
        import run_round_trip as R
        baked = self._baked_at_floor(EW)          # sized for 4 tps
        self.assertFalse(R._baked_deadline_covers(baked, 3.9),
                         "a 3.9 tps night outgrows the floor-sized pod")
        self.assertFalse(R._baked_deadline_covers(baked, 1.0),
                         "a 1.0 tps night must be refused, not reaped")

    def test_the_crossover_equals_the_named_floor_not_half_of_it(self):
        # The regression this pins: halving the demand (boot + 2*wait) made the
        # guard tolerate ~1.94 tps. Assert 2.0 tps -- which the old demand
        # would have PASSED -- now FAILS, so the bug cannot return silently.
        import eval_world as EW
        import run_round_trip as R
        baked = self._baked_at_floor(EW)          # 13320
        self.assertFalse(R._baked_deadline_covers(baked, 2.0),
                         "2.0 tps must be refused; the floor names 4")
        self.assertEqual(R.night_deadline_needed_s(2.0),
                         EW.EVAL_BOOT_MARGIN_S +
                         2 * EW.survive_night_task_timeout_s(2.0))

    def test_the_demand_tracks_the_pod_sizing_function(self):
        # If EVAL_BOOT_MARGIN_S or the 2x shape changed, the demand must follow
        # the same function the pod is sized with -- not a parallel formula.
        import eval_world as EW
        import run_round_trip as R
        for tps in (1.0, 2.0, 4.0, 10.0):
            self.assertEqual(
                R.night_deadline_needed_s(tps),
                EW.EVAL_BOOT_MARGIN_S +
                2 * EW.survive_night_task_timeout_s(tps),
                f"demand must mirror pod sizing at {tps} tps")

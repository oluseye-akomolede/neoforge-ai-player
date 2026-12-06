"""Tests for run_smoke_table's result extraction (_run_one).

The bug these pin: the round-trip runner records success as
report["outcome"] == "passed" and writes NO top-level "ok" boolean, so a
driver that reads report.get("ok") marks every genuine pass as "fail".
Each verdict branch is exercised by driving _run_one over a faked subprocess
(the real call path), not by rebuilding its parsing here.

Run: python3 -m unittest testing.test_run_smoke_table -v   (from agent/)
  or python3 -m unittest discover -s testing -t .           (with testing/ on path)
"""
import json
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import run_smoke_table as RST  # noqa: E402


class _Proc:
    def __init__(self, stdout, stderr="", returncode=0):
        self.stdout = stdout
        self.stderr = stderr
        self.returncode = returncode


def _run_with(stdout, stderr="", rc=0):
    """Drive the real _run_one with a faked subprocess.run."""
    orig = RST.subprocess.run
    RST.subprocess.run = lambda *a, **k: _Proc(stdout, stderr, rc)
    try:
        with tempfile.TemporaryDirectory() as d:
            return RST._run_one("t", "tag", 10, 10, pathlib.Path(d))
    finally:
        RST.subprocess.run = orig


class VerdictTests(unittest.TestCase):
    def test_outcome_passed_and_no_ok_field_is_pass(self):
        # Exactly what the real runner emits: outcome passed, no "ok".
        rep = {"task": "t", "outcome": "passed", "elapsed_s": 12.5,
               "trajectory": {"cause": "passed"}}
        row = _run_with(json.dumps(rep))
        self.assertEqual(row["verdict"], "pass", row)

    def test_outcome_not_passed_is_fail(self):
        rep = {"task": "t", "outcome": "observed but NOT passed: reason",
               "elapsed_s": 9.0}
        row = _run_with(json.dumps(rep))
        self.assertEqual(row["verdict"], "fail", row)
        self.assertIn("NOT passed", row["cause"])

    def test_outcome_passed_prefixed_by_log_lines_still_pass(self):
        # The real stdout carries "[test-world] ..." lines before the JSON.
        rep = {"task": "t", "outcome": "passed", "elapsed_s": 1.0}
        out = "[test-world] Created temp database: x\n" + json.dumps(rep)
        row = _run_with(out)
        self.assertEqual(row["verdict"], "pass", row)

    def test_no_json_is_error_not_fail(self):
        row = _run_with("", stderr="boom traceback", rc=1)
        self.assertEqual(row["verdict"], "ERROR", row)
        self.assertEqual(row["rc"], 1)

    def test_needs_world_refusal_is_not_an_error(self):
        # The runner refuses needs_world=False with rc=2 and this stderr.
        err = ("task 'talk_and_report' needs_world=False; a round-trip is "
               "pointless for it — run it with task_suite directly")
        row = _run_with("", stderr=err, rc=2)
        self.assertEqual(row["verdict"], "not round-trippable", row)

    def test_other_rc2_is_still_an_error(self):
        # A genuine rc=2 refusal (unscored task) must stay ERROR.
        err = "task 'x' is unscored (no criteria_eval criterion and no harness world check)"
        row = _run_with("", stderr=err, rc=2)
        self.assertEqual(row["verdict"], "ERROR", row)


class RecoverVerdictFromDiskTest(unittest.TestCase):
    """#2: a teardown failure (kubectl delete timed out, rc!=0, no stdout JSON)
    after a graded PASS must read as pass, recovered from the durable
    report.json the runner wrote before teardown. clear_area smoke5 lost a
    full PASS this way.

    KILLS: removing the disk fallback -> this row flips to ERROR.
    """

    def test_a_teardown_error_recovers_the_passed_verdict(self):
        from unittest import mock
        orig_run = RST.subprocess.run
        RST.subprocess.run = lambda *a, **k: _Proc(
            stdout="", stderr="ERROR: kubectl delete pod: timed out", returncode=1)
        try:
            with tempfile.TemporaryDirectory() as d:
                # The runner saved the verdict before the teardown blew up.
                logdir = pathlib.Path(d) / "logs"
                trial = "t1-t"  # _run_one builds tag = f"{trial}-{task}"
                trial_dir = logdir / trial
                trial_dir.mkdir(parents=True)
                (trial_dir / "report.json").write_text(json.dumps(
                    {"outcome": "passed", "elapsed_s": 414.5,
                     "steps": [{"step": "round-trip", "ok": True}]}))
                with mock.patch.object(RST.EW, "TRIAL_LOG_DIR", logdir):
                    row = RST._run_one("t", "t1", 10, 10, pathlib.Path(d))
        finally:
            RST.subprocess.run = orig_run
        self.assertEqual(row["verdict"], "pass",
                         "a graded pass must survive a teardown error")
        self.assertIn("recovered from disk", row.get("cause_extra", ""))

    def test_a_teardown_error_with_no_saved_report_is_still_error(self):
        from unittest import mock
        orig_run = RST.subprocess.run
        RST.subprocess.run = lambda *a, **k: _Proc(
            stdout="", stderr="boom", returncode=1)
        try:
            with tempfile.TemporaryDirectory() as d:
                logdir = pathlib.Path(d) / "logs"
                logdir.mkdir()
                with mock.patch.object(RST.EW, "TRIAL_LOG_DIR", logdir):
                    row = RST._run_one("t", "t1", 10, 10, pathlib.Path(d))
        finally:
            RST.subprocess.run = orig_run
        self.assertEqual(row["verdict"], "ERROR")


class NotMeasuredExcludesFromRunTest(unittest.TestCase):
    """A --not-measured task must get ONE row, not two.

    2026-12-02: build_hut passed --not-measured, but the run loop still ran it,
    so the table listed build_hut as both "not measured" and "pass" and the
    footer said 17 tasks for 16. The stub must be the only row.
    """

    def test_excluded_task_is_removed_from_the_order(self):
        order = ["mine_stone", "build_hut", "clear_area"]
        got = RST._exclude_not_measured(order, ["build_hut:check unproven"])
        self.assertEqual(got, ["mine_stone", "clear_area"])

    def test_other_tasks_are_untouched(self):
        order = ["mine_stone", "build_hut", "clear_area"]
        got = RST._exclude_not_measured(order, ["build_hut:x"])
        self.assertIn("mine_stone", got)
        self.assertIn("clear_area", got)

    def test_no_not_measured_keeps_the_whole_order(self):
        order = ["a", "b"]
        self.assertEqual(RST._exclude_not_measured(order, []), ["a", "b"])


class RecoveredReportWithoutOutcomeTest(unittest.TestCase):
    """A recovered report with NO outcome must name the teardown cause, not "-".

    2026-12-02 store_in_chest: the subprocess died mid-teardown, report.json on
    disk had no "outcome", so the row was correctly ERROR (harness) but the
    cause printed a bare "-", hiding why. The cause_extra must surface.
    """

    def test_no_outcome_with_teardown_note_surfaces_the_cause(self):
        from unittest import mock
        orig_run = RST.subprocess.run
        RST.subprocess.run = lambda *a, **k: _Proc(
            stdout="", stderr="timed out", returncode=1)
        try:
            with tempfile.TemporaryDirectory() as d:
                logdir = pathlib.Path(d) / "logs"
                trial_dir = logdir / "t1-t"
                trial_dir.mkdir(parents=True)
                # A partial report: inventory read, but no outcome/grade.
                (trial_dir / "report.json").write_text(json.dumps(
                    {"task": "t", "inventory": {"minecraft:cobblestone": 16}}))
                with mock.patch.object(RST.EW, "TRIAL_LOG_DIR", logdir):
                    row = RST._run_one("t", "t1", 10, 10, pathlib.Path(d))
        finally:
            RST.subprocess.run = orig_run
        self.assertEqual(row["verdict"], "ERROR", row)
        self.assertEqual(row["cause"],
                         "verdict recovered from disk after teardown error",
                         "a bare '-' hides why the row needed disk recovery")


class HarnessOutcomeIsNotAFailTest(unittest.TestCase):
    """F-1 (reviewer, 12-01 18:25Z): a harness/infra failure is not a bot
    failure. run_round_trip emits "harness error: <msg>" (harness broke, no
    grade exists) and "boot failed" (pod never produced a memory peak).
    Counting either as "fail" corrupts the arm comparison -- the
    grading-integrity requirement excludes harness errors from success rates.

    KILLS: reverting the mapping to `fail` for any outcome != "passed"
    reddens every assertion here.
    """

    def test_harness_error_on_stdout_is_error_not_fail(self):
        rep = {"task": "t", "outcome": "harness error: DB password rejected",
               "elapsed_s": 3.1}
        row = _run_with(json.dumps(rep))
        self.assertEqual(row["verdict"], "ERROR", row)

    def test_boot_failed_on_stdout_is_error_not_fail(self):
        rep = {"task": "t", "outcome": "boot failed", "elapsed_s": 259.9}
        row = _run_with(json.dumps(rep))
        self.assertEqual(row["verdict"], "ERROR", row)

    def test_setup_clear_failed_is_error_with_its_own_cause(self):
        # A two-order trial whose SETUP order did not complete (lead 21:14Z):
        # it must read ERROR -- no grade of the order under test exists -- and
        # the cause column must name the setup fault, not an o3 behaviour
        # failure. KILLS: dropping "setup_clear_failed" from
        # _is_harness_outcome (row becomes "fail") or letting the cause fall
        # back to the outcome string (cause becomes the long message).
        rep = {"task": "o3",
               "outcome": "setup_clear_failed: prerequisite order did not "
                          "complete (close_status='failed')",
               "cause": "setup_clear_failed", "elapsed_s": 412.0}
        row = _run_with(json.dumps(rep))
        self.assertEqual(row["verdict"], "ERROR", row)
        self.assertEqual(row["cause"], "setup_clear_failed", row)

    def test_harness_error_recovered_from_disk_is_error_not_fail(self):
        # A teardown error (no stdout JSON) whose disk report carries a
        # harness-error outcome must still be ERROR, not a recovered "fail".
        from unittest import mock
        orig_run = RST.subprocess.run
        RST.subprocess.run = lambda *a, **k: _Proc(
            stdout="", stderr="ERROR: kubectl delete pod: timed out",
            returncode=1)
        try:
            with tempfile.TemporaryDirectory() as d:
                logdir = pathlib.Path(d) / "logs"
                tdir = logdir / "t1-t"
                tdir.mkdir(parents=True)
                (tdir / "report.json").write_text(json.dumps(
                    {"outcome": "harness error: DB password rejected",
                     "elapsed_s": 3.1}))
                with mock.patch.object(RST.EW, "TRIAL_LOG_DIR", logdir):
                    row = RST._run_one("t", "t1", 10, 10, pathlib.Path(d))
        finally:
            RST.subprocess.run = orig_run
        self.assertEqual(row["verdict"], "ERROR", row)


class HarnessRefusalBucketsAsErrorTest(unittest.TestCase):
    """G-1 (reviewer 12-01 23:42Z): the 4.6 displacement safety refusal must
    bucket ERROR (harness), never a bot task-fail. The producer string is
    "harness refusal: ..." (run_round_trip.py:484). Without matching it in
    _is_harness_outcome, a refused trial would corrupt the arm comparison as a
    bot fail -- contradicting the grading-integrity spec and F-1."""

    REFUSAL = ("harness refusal: bot could not be placed outside the return "
               "box before the order: displace: bot still inside the box")

    def test_refusal_on_stdout_is_error_not_fail(self):
        rep = {"task": "return_to_cleared", "outcome": self.REFUSAL,
               "elapsed_s": 2.0}
        row = _run_with(json.dumps(rep))
        self.assertEqual(row["verdict"], "ERROR", row)

    def test_refusal_recovered_from_disk_is_error_not_fail(self):
        # A teardown error (no stdout JSON) whose disk report carries the
        # refusal outcome must still be ERROR, not a recovered "fail".
        from unittest import mock
        orig_run = RST.subprocess.run
        RST.subprocess.run = lambda *a, **k: _Proc(
            stdout="", stderr="ERROR: kubectl delete pod: timed out",
            returncode=1)
        try:
            with tempfile.TemporaryDirectory() as d:
                logdir = pathlib.Path(d) / "logs"
                tdir = logdir / "t1-t"
                tdir.mkdir(parents=True)
                (tdir / "report.json").write_text(json.dumps(
                    {"outcome": self.REFUSAL, "elapsed_s": 2.0}))
                with mock.patch.object(RST.EW, "TRIAL_LOG_DIR", logdir):
                    row = RST._run_one("t", "t", 10, 10, pathlib.Path(d))
        finally:
            RST.subprocess.run = orig_run
        self.assertEqual(row["verdict"], "ERROR", row)

    def test_a_real_bot_incomplete_stays_fail(self):
        # Contrast guard: the classifier must not over-match. A genuine bot
        # outcome is still "fail", so ERROR did not swallow bot results.
        rep = {"task": "t", "outcome": "incomplete: no plan_close"}
        row = _run_with(json.dumps(rep))
        self.assertEqual(row["verdict"], "fail", row)
    """A report with outcome 'passed' and a stale 'ok': False must read pass.

    This is the exact shape that fooled the old reader only if the old reader
    used 'ok'. It passed real reports (no 'ok') while marking them fail.
    """

    def test_stale_ok_false_does_not_mask_a_pass(self):
        rep = {"task": "t", "outcome": "passed", "ok": False}
        row = _run_with(json.dumps(rep))
        self.assertEqual(row["verdict"], "pass", row)


class InventoryCauseTest(unittest.TestCase):
    """F (lead 12-01 20:41Z): the bot's own item count decides mine_stone.

    The bot's self-grade is not ground truth, its inventory is. So the row
    must carry the criterion item count; a fail with cobblestone>=16 is a
    grade bug, a fail with <16 is a real bot fail.
    """

    def test_row_keeps_the_inventory_read(self):
        rep = {"task": "mine_stone", "outcome": "observed but NOT passed: x",
               "inventory": {"items": {"minecraft:cobblestone": 18}}}
        row = _run_with(json.dumps(rep))
        self.assertEqual(row["inventory"]["items"]["minecraft:cobblestone"], 18)

    def test_cause_names_the_cobblestone_count(self):
        from run_smoke_table import _inventory_cause
        s = _inventory_cause({"items": {"minecraft:cobblestone": 18,
                                        "minecraft:dirt": 3}})
        self.assertIn("cobblestone=18", s)
        self.assertNotIn("dirt", s)          # only criterion items surface

    def test_absent_count_says_so_rather_than_zero(self):
        from run_smoke_table import _inventory_cause
        s = _inventory_cause({"items": {"minecraft:cobblestone": 0}})
        self.assertIn("no criterion item", s)  # absence is stated, not a false 0


class GoalVsPlanFieldsTest(unittest.TestCase):
    """E (lead 12-01 22:48Z): world_state tasks show goal-in-world NEXT TO
    plan-closed, so smelt_iron's met-goal/never-closed case is legible and the
    arms stay comparable without folding the two into one pass."""

    def test_goal_met_but_plan_not_closed_is_recorded(self):
        rep = {"task": "smelt_iron", "outcome": "incomplete: no plan_close",
               "trajectory": {"strategy": "world_state", "settled": True,
                              "close_status": "declined"}}
        row = _run_with(json.dumps(rep))
        self.assertIs(row["goal_met_in_world"], True)
        self.assertIs(row["plan_closed"], False)
        # And the verdict stays fail: the plan did not close.
        self.assertEqual(row["verdict"], "fail")

    def test_both_fields_render_in_the_table(self):
        from run_smoke_table import _fmt_table
        txt = _fmt_table([{
            "task": "smelt_iron", "verdict": "fail", "seconds": 632,
            "cause": "no plan_close",
            "goal_met_in_world": True, "plan_closed": False}])
        self.assertIn("goal met in world: yes", txt)
        self.assertIn("plan closed: no", txt)

    def test_no_trajectory_fields_for_result_text_task(self):
        # A task with no world_state settlement must not sprout the two fields.
        rep = {"task": "talk_and_report", "outcome": "incomplete", "trajectory": {}}
        row = _run_with(json.dumps(rep))
        self.assertNotIn("goal_met_in_world", row)


class SpawnGuardTest(unittest.TestCase):
    """Lead 12-02 10:33Z: record each trial's start spawn and flag any trial
    whose spawn differs from the reference (0,118,0). This is an annotation, not
    a verdict change: a pass at a different spawn still reads pass, but the row
    and the tail say the start world differed, so trials are never silently
    compared across worlds."""

    def test_reference_spawn_is_not_flagged(self):
        rep = {"task": "t", "outcome": "passed", "elapsed_s": 1.0,
               "start_spawn": {"x": 0, "y": 118, "z": 0}}
        row = _run_with(json.dumps(rep))
        self.assertEqual(row["start_spawn"], [0, 118, 0])
        self.assertTrue(row["spawn_ok"])
        self.assertNotIn("spawn_note", row)

    def test_a_different_spawn_is_flagged_but_keeps_the_verdict(self):
        rep = {"task": "t", "outcome": "passed", "elapsed_s": 1.0,
               "start_spawn": {"x": 7, "y": 118, "z": -3}}
        row = _run_with(json.dumps(rep))
        self.assertEqual(row["verdict"], "pass")
        self.assertFalse(row["spawn_ok"])
        self.assertIn("[7, 118, -3]", row["spawn_note"])

    def test_absent_start_spawn_sets_no_flag(self):
        # Older reports (before this change) carry no start_spawn: do not invent
        # a divergence and do not claim spawn_ok True from a missing reading.
        rep = {"task": "t", "outcome": "passed", "elapsed_s": 1.0}
        row = _run_with(json.dumps(rep))
        self.assertNotIn("spawn_ok", row)
        self.assertNotIn("spawn_note", row)

    def test_table_surfaces_a_diverged_spawn_in_the_row(self):
        from run_smoke_table import _fmt_table
        txt = _fmt_table([{"task": "x", "verdict": "pass", "seconds": 1,
                           "cause": "-", "spawn_ok": False,
                           "spawn_note": "spawn [7, 118, -3] != reference"}])
        self.assertIn("SPAWN DIVERGED", txt)


class DigestHeaderTest(unittest.TestCase):
    """The table names the exact image it ran against (lead: include the digest)."""

    def test_digest_is_read_from_the_template_not_typed(self):
        from run_smoke_table import _agent_digest
        d = _agent_digest()
        # The real template pins a digest; a hand-typed one in a doc could drift.
        self.assertIn("/agent@sha256:", d)

    def test_digest_line_is_in_the_rendered_table(self):
        from run_smoke_table import _fmt_table
        txt = _fmt_table([{"task": "x", "verdict": "pass",
                           "seconds": 1, "cause": "-"}])
        self.assertIn("agent image:", txt)


if __name__ == "__main__":
    unittest.main()

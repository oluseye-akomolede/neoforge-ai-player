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


class MutantProofOutputReading(unittest.TestCase):
    """A report with outcome 'passed' and a stale 'ok': False must read pass.

    This is the exact shape that fooled the old reader only if the old reader
    used 'ok'. It passed real reports (no 'ok') while marking them fail.
    """

    def test_stale_ok_false_does_not_mask_a_pass(self):
        rep = {"task": "t", "outcome": "passed", "ok": False}
        row = _run_with(json.dumps(rep))
        self.assertEqual(row["verdict"], "pass", row)


if __name__ == "__main__":
    unittest.main()

"""The phase gate must be able to PASS a complete run and REFUSE a partial one.

The gate exists to stop a smoke that never reached EXEC or REPLAN. Twice it was
shipped with the opposite defect -- a gate that could never PASS anything (all
default smokes carry talk_and_report, and later come_to_me, neither of which
writes an agent.log) -- and once with a hole that would have PASSed over a
trial it never measured. These tests pin both directions.
"""
import contextlib
import io
import json
import os
import tempfile
import unittest

import smoke_phase_gate as G


def _report(tmp, rows):
    """Write a report dir: table.json plus one empty json per trial."""
    os.makedirs(tmp, exist_ok=True)
    for r in rows:
        name = r.get("trial") or r.get("task")
        with open(os.path.join(tmp, name + ".json"), "w") as f:
            f.write("{}")
    with open(os.path.join(tmp, "table.json"), "w") as f:
        json.dump(rows, f)
    return tmp


def _log(log_root, trial, text=None):
    d = os.path.join(log_root, trial)
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "agent.log"), "w") as f:
        f.write(text if text is not None else
                "L3 EXEC call\nL3 EXEC usage\nL3 REPLAN call\nL3 REPLAN usage\n")


BASE = [
    {"task": "talk_and_report", "trial": "p1-talk_and_report", "verdict": "not round-trippable"},
    {"task": "give_and_count", "trial": "p1-give_and_count", "verdict": "pass"},
    {"task": "come_to_me", "trial": "p1-come_to_me", "verdict": "not measured",
     "cause": "no real player"},
]


class TheGateCanPassACompleteRunTest(unittest.TestCase):
    def test_env_limited_trial_is_excluded_and_names_its_cause(self):
        with tempfile.TemporaryDirectory() as tmp:
            rep = _report(os.path.join(tmp, "rep"), BASE)
            logs = os.path.join(tmp, "logs")
            _log(logs, "p1-give_and_count")
            # t-come deliberately has NO agent.log; its verdict says why.
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = G.main([rep, "d" * 12, "--log-root", logs])
            out = buf.getvalue()
            self.assertEqual(rc, 0, out)
            # The denominator counts only trials this server could run: the
            # excluded one is OUT of "N of N", not merely noted beside it.
            self.assertIn("PASS: 1 of 1 trials measured", out)
            self.assertIn("p1-come_to_me", out)
            self.assertIn("no real player", out)


class AMissingLogWithoutItsOwnVerdictStillRefusesTest(unittest.TestCase):
    def test_partial_run_is_not_graded(self):
        """The hole: a trial with no log must NOT be dropped just because some
        other row mentions its task name, or the run PASSes unmeasured."""
        rows = [dict(r) for r in BASE]
        for r in rows:
            if r["trial"] == "p1-come_to_me":
                r["verdict"] = "fail"      # its own verdict no longer excuses it
                r["cause"] = "stub"
        with tempfile.TemporaryDirectory() as tmp:
            rep = _report(os.path.join(tmp, "rep"), rows)
            logs = os.path.join(tmp, "logs")
            _log(logs, "p1-give_and_count")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = G.main([rep, "d" * 12, "--log-root", logs])
            out = buf.getvalue()
            self.assertEqual(rc, 2, out)
            self.assertIn("PARTIAL", out)
            self.assertIn("p1-come_to_me", out)

    def test_a_task_name_in_another_rows_verdict_cannot_exclude_this_trial(self):
        """The runner can emit a not-measured row keyed by TASK, with no trial
        id. A trial whose own record is missing must not be excused by that
        row: the lookup is per-trial, never per-task."""
        rows = [
            {"task": "give_and_count", "trial": "p1-give_and_count", "verdict": "pass"},
            # A second pass's come_to_me is what the server could not measure.
            {"task": "come_to_me", "trial": "p2-come_to_me", "verdict": "not measured",
             "cause": "no real player"},
            # p1-come_to_me has an ERROR verdict and therefore no usable log.
            {"task": "come_to_me", "trial": "p1-come_to_me", "verdict": "ERROR"},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            rep = _report(os.path.join(tmp, "rep"), rows)
            logs = os.path.join(tmp, "logs")
            _log(logs, "p1-give_and_count")
            _log(logs, "p2-come_to_me")
            # p1-come_to_me crashed, so its log is absent: must refuse.
            filename = os.path.join(logs, "p1-come_to_me", "agent.log")
            os.makedirs(os.path.dirname(filename), exist_ok=True)
            with open(filename, "w") as f:
                f.write("")                    # zero-byte log, not measured
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = G.main([rep, "d" * 12, "--log-root", logs])
            out = buf.getvalue()
            self.assertEqual(rc, 2, out)
            self.assertIn("PARTIAL", out)

    def test_a_crashed_trial_cannot_be_excluded_as_not_measured(self):
        """No crashing trial carries verdict 'not measured', so the exclusion
        must never quiet a crash: this one must reach FAIL, not PASS."""
        rows = [
            {"task": "give_and_count", "trial": "p1-give_and_count", "verdict": "fail"},
            {"task": "come_to_me", "trial": "p1-come_to_me", "verdict": "ERROR"},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            rep = _report(os.path.join(tmp, "rep"), rows)
            logs = os.path.join(tmp, "logs")
            _log(logs, "p1-give_and_count", "L3 EXEC call\nL3 EXEC usage\n")   # no REPLAN
            _log(logs, "p1-come_to_me", "L3 EXEC call\nL3 EXEC usage\n"
                                 "unexpected keyword argument 'phase'\n")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = G.main([rep, "d" * 12, "--log-root", logs])
            out = buf.getvalue()
            self.assertNotEqual(rc, 0, out)
            self.assertIn("crashes", out)


if __name__ == "__main__":
    unittest.main()

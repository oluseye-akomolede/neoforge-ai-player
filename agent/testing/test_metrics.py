"""Tests for eval metrics, built from the REAL trajectory_log record shapes.

Run from the repo root:
    python3 -m pytest agent/testing/test_metrics.py -q
or without pytest:
    python3 -m unittest agent/testing/test_metrics.py

Each kill names the defect it catches. A green run that would also pass with
the defect present is not a test; the mutant list in `KILLS` is the contract.
"""
import json
import pathlib
import tempfile
import unittest

import metrics

# Producer shapes copied from agent/trajectory_log.py log_call/log_outcome/
# log_plan_close (fields, not invented). A test that invents a shape can pass
# while the real producer's records score as unreadable.
KILLS = {
    "M1 status-only completion": (
        "counting a plan as completed on a non-empty `status` alone reddens "
        "test_plan_that_closed_failed_is_not_completed"),
    "M2 none-for-missing-dir": (
        "returning 0.0 instead of None for an empty eval reddens "
        "test_no_records_gives_none_not_zero_rate"),
    "M3 bad-line not counted": (
        "letting a JSONDecodeError propagate or silently skipping it without "
        "counting reddens test_half_written_line_is_counted_not_fatal"),
    "M4 outcome-not-joined": (
        "reading outcomes without joining on call_id reddens "
        "test_outcomes_attribute_to_their_plan_only"),
}


def _call(call_id, bot, plan_ref, parse_error=None):
    return {
        "type": "call", "call_id": call_id, "ts": "2026-11-30T12:00:00",
        "phase": "plan", "bot": bot, "model": "m", "plan_ref": plan_ref,
        "subtask_id": 0, "prompt_system": "s", "prompt_user": "u",
        "response_raw": "done!", "parsed": {}, "parse_error": parse_error,
        "world_state_summary": "",
    }


def _outcome(call_id, bot, plan_ref, satisfied):
    return {
        "type": "outcome", "call_id": call_id, "ts": "2026-11-30T12:01:00",
        "phase": "exec", "bot": bot, "plan_ref": plan_ref, "subtask_id": 0,
        "satisfied": satisfied, "strategy": "block_at", "reason": "r",
    }


def _close(bot, plan_ref, status, total, complete, task="collect"):
    return {
        "type": "plan_close", "ts": "2026-11-30T12:02:00", "bot": bot,
        "plan_ref": plan_ref, "status": status, "task": task,
        "subtasks_total": total, "subtasks_complete": complete,
    }


class MetricsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = pathlib.Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, records, name="trajectory-2026-11-30.jsonl", extra_raw=""):
        p = self.dir / name
        with open(p, "w", encoding="utf-8") as f:
            for r in records:
                f.write(json.dumps(r) + "\n")
            if extra_raw:
                f.write(extra_raw)
        return p

    def test_complete_plan_counts_as_completed(self):
        self.write([
            _call("c1", "Scout", "p1"),
            _outcome("c1", "Scout", "p1", True),
            _close("Scout", "p1", "done", 2, 2),
        ])
        m = metrics.compute(self.dir)
        self.assertEqual(m.plans, 1)
        self.assertEqual(m.completed, 1)
        self.assertEqual(m.completion_rate, 1.0)
        self.assertEqual(m.subtask_satisfaction, 1.0)

    def test_plan_that_closed_failed_is_not_completed(self):
        """KILLS M1: a non-empty status is not completion.

        The plan closes with 1 of 3 subtasks done. Counting it on `status`
        alone reports 100% completion for a failed task.
        """
        self.write([
            _call("c1", "Scout", "p1"),
            _outcome("c1", "Scout", "p1", False),
            _close("Scout", "p1", "failed", 3, 1),
        ])
        m = metrics.compute(self.dir)
        self.assertEqual(m.finished, 1)      # it did close
        self.assertEqual(m.completed, 0)     # but it did not complete
        self.assertEqual(m.completion_rate, 0.0)

    def test_no_records_gives_none_not_zero_rate(self):
        """KILLS M2: absence must not look like total failure."""
        m = metrics.compute(self.dir)
        self.assertEqual(m.plans, 0)
        self.assertIsNone(m.completion_rate)
        self.assertIsNone(m.subtask_satisfaction)

    def test_missing_directory_gives_none_rate(self):
        m = metrics.compute(self.dir / "does-not-exist")
        self.assertEqual(m.files_read, 0)
        self.assertIsNone(m.completion_rate)

    def test_half_written_line_is_counted_not_fatal(self):
        """KILLS M3: a running bot holds the file open; the last line can tear."""
        self.write([
            _call("c1", "Scout", "p1"),
            _outcome("c1", "Scout", "p1", True),
            _close("Scout", "p1", "done", 1, 1),
        ], extra_raw='{"type": "call", "call_id": "c2", "bot": "Sco')
        m = metrics.compute(self.dir)
        self.assertEqual(m.bad_lines, 1)
        self.assertEqual(m.plans, 1)
        self.assertEqual(m.completed, 1)

    def test_outcomes_attribute_to_their_plan_only(self):
        """KILLS M4: a satisfied outcome for another plan must not lift this one."""
        self.write([
            _call("c1", "Scout", "p1"),
            _call("c2", "Scout", "p2"),
            _outcome("c2", "Scout", "p2", True),
            _close("Scout", "p1", "failed", 1, 0),
            _close("Scout", "p2", "done", 1, 1),
        ])
        m = metrics.compute(self.dir)
        by_ref = {r.plan_ref: r for r in m.runs}
        self.assertEqual(by_ref["p1"].outcomes_satisfied, 0)
        self.assertEqual(by_ref["p2"].outcomes_satisfied, 1)
        self.assertEqual(m.completed, 1)

    def test_unreadable_record_is_counted(self):
        bad = _close("Scout", "p1", "done", 1, 1)
        del bad["subtasks_total"]          # producer field missing
        self.write([bad])
        m = metrics.compute(self.dir)
        self.assertEqual(m.unreadable, 1)
        self.assertEqual(m.plans, 0)

    def test_parse_error_counted(self):
        self.write([
            _call("c1", "Scout", "p1", parse_error="bad json"),
            _close("Scout", "p1", "done", 1, 1),
        ])
        m = metrics.compute(self.dir)
        self.assertEqual(m.parse_errors, 1)


if __name__ == "__main__":
    unittest.main()
